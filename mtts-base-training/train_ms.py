#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多说话人 VITS 底模训练入口（AISHELL-3 系，NVIDIA / AMD 单卡零差异）。

## 为什么不用 vendor 原版 train.py

1. 原版是**单说话人（baker）**版：TextAudioLoader 两列 filelist、
   SynthesizerTrn 不传 n_speakers —— 直接跑多说话人语料会缺 embedding；
2. 原版固定 DDP（dist.init_process_group('nccl')）：魔搭实例单卡时多余，
   且在 AMD/ROCm 上引入 rccl 兼容面。本脚本单卡走纯进程内训练
   （不碰任何分布式后端），只有 torch.cuda.device_count() ≥ 2 才启用 DDP；
3. 原版 checkpoint 无限累积（每 eval_interval 一份，一份 ~0.5~1GB），
   免费实例磁盘会被写满 —— 本脚本只保留最近 N 份（默认 3），自动清理；
4. torch.amp 新签名优先（torch ≥ 2.3），旧版 torch.cuda.amp 自动回退。

## 用法（在包根目录）

    python train_ms.py -c configs/aishell3_22050.json -m aishell3_22050

断点续训：中断/额度用尽后重跑同一条命令 —— 自动从 ./logs/<m>/ 下最新
G_*.pth 恢复（optimizer/scheduler 状态一并恢复），无需任何额外参数。
多卡（≥2 可见 GPU）：同一命令，脚本自动切换 DDP。

## 监控

- 控制台/train.log：每 log_interval 步打印各损失与 步/秒；
- tensorboard --logdir logs/<m>：mel 谱图对比 + 损失曲线；
- 每 eval_interval 步在 logs/<m>/sample_<step>.wav 落一份试听样
  （含说话人 sid，下载即可听，不必装 tensorboard）。
"""
import faulthandler
import glob
import logging
import os
import shutil
import subprocess
import sys
import time

# ── 日志静音：必须放在 import 训练模块之前 ──
# utils.py 在 import 时执行 basicConfig(level=DEBUG)，而 import 链
# data_utils → mel_processing → librosa → numba 的首次 jit 编译会刷出
# 数百行 DEBUG（bytecode dump）；compile 阶段的 filelock 锁日志同理。
# 放在 import 之后设置等于没设——时序上日志已经打完了。
for _noisy in ("numba", "numba.core", "librosa", "matplotlib", "filelock",
               "torch._dynamo", "torch._inductor"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)
logging.getLogger().setLevel(logging.INFO)  # root 兜底（train.log 的 DEBUG 由 get_logger 自设）

# ── 原生崩溃取证：ROCm 上的 SIGSEGV 不走 Python 异常链 ──
# 不注册信号处理器时进程只会打印一行 "Segmentation fault"，崩在哪个算子、
# 哪个 Python 调用点完全不可见（2026-12-04 AMD 首个训练 step 段错误实况）。
# faulthandler 在信号发生时立即打印所有线程的 Python 栈，栈顶就是崩溃点；
# 开销仅为安装信号处理器，常开无影响。
faulthandler.enable(all_threads=True)

# ── AMD/ROCm 启动优化（NVIDIA 环境完全无影响：根本没加载 MIOpen）──
# MIOPEN_FIND_MODE=FAST：卷积选算法只走内置启发式/缓存库，不做现场全量
# benchmark。默认模式下 ConvTranspose1d 首次调用实测 25s（MI300X/ROCm7.2），
# decoder+判别器几十种 conv shape 累积会把第一个 batch 拖成十几分钟——
# 这正是 AMD 上 "Epoch x: 0%" 长卡的主因（2026-12-03 探针实测）。
# 缓存目录（FindDb / 编译 kernel / 谱图）由下方 _setup_cache_env() 自动
# 选到持久盘/本地盘，不需要再手动 export。
os.environ.setdefault("MIOPEN_FIND_MODE", "FAST")
# MIOPEN_LOG_LEVEL=1：只保留 ERROR。1.x/2.x 默认级别会把每种 conv 的
# solver 回退警告（IsEnoughWorkspace，torch nightly 与 MIOpen 7.2 的
# workspace 大小计算差几个百分点导致）每步刷屏，纯噪音不影响数值；
# 想看回退细节时启动前 export MIOPEN_LOG_LEVEL=2 即可恢复。
os.environ.setdefault("MIOPEN_LOG_LEVEL", "1")

import torch
import torch.multiprocessing as mp
import torch.distributed as dist
from torch import nn, optim
from torch.nn import functional as F
from torch.nn.parallel import DistributedDataParallel as DDP
from torch.utils.data import DataLoader
from torch.utils.tensorboard import SummaryWriter
from tqdm import tqdm

import commons
import monotonic_align
import utils
from data_utils import (
    TextAudioSpeakerLoader,
    TextAudioSpeakerCollate,
    DistributedBucketSampler,
)
from models import SynthesizerTrn, MultiPeriodDiscriminator
from losses import generator_loss, discriminator_loss, feature_loss, kl_loss
from mel_processing import mel_spectrogram_torch, spec_to_mel_torch
from text.symbols import symbols

# ── 后端自动识别：NVIDIA(CUDA) / AMD(ROCm)，无需手工开关 ──
# torch.version.hip 非 None 即 ROCm 构建；NVIDIA 构建下为 None。
_IS_ROCM = getattr(torch.version, "hip", None) is not None


def _ensure_writable_dir(path):
    """创建目录并做一次写测试；不可写返回 False（自动缓存布局用）。"""
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".write_probe")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("")
        os.remove(probe)
        return True
    except OSError:
        return False


def _setup_cache_env():
    """自动缓存布局：只补未显式 export 的项，最终路径启动时打印。

    - ROCm：MIOpen FindDb（MIOPEN_USER_DB_PATH）与编译后 kernel 缓存
      （MIOPEN_CACHE_DIR）放 /mnt/workspace（DSW 持久盘，实例 8 小时
      自动释放后不丢），第二次开训不再冷编译、也不会因 FAST 选错解崩溃；
    - 数据在 /mnt/workspace（NAS）时，谱图缓存放实例本地盘
      （/root/spec_cache 或 /tmp），NAS 每个文件只读一次。
    用户显式 export 的值优先，不会被覆盖。
    """
    if _IS_ROCM:
        base = ("/mnt/workspace" if os.path.isdir("/mnt/workspace")
                else os.path.expanduser("~"))
        for var, sub in (("MIOPEN_USER_DB_PATH", ".miopen"),
                         ("MIOPEN_CACHE_DIR", ".miopen_cache")):
            if not os.environ.get(var):
                p = os.path.join(base, sub)
                if _ensure_writable_dir(p):
                    os.environ[var] = p
        print("[env ] ROCm 缓存: " + " | ".join(
            f"{k}={os.environ.get(k, '(默认)')}" for k in
            ("MIOPEN_FIND_MODE", "MIOPEN_USER_DB_PATH", "MIOPEN_CACHE_DIR")),
            flush=True)
    if not os.environ.get("MTTS_SPEC_CACHE_DIR") and os.path.isdir("/mnt/workspace"):
        for p in ("/root/spec_cache", "/tmp/mtts_spec_cache"):
            if not _ensure_writable_dir(p):
                continue
            try:
                free_gb = shutil.disk_usage(p).free / 2**30
            except OSError:
                free_gb = 0
            # AISHELL-3 全量谱图缓存约 25G；本地盘不够就宁可慢，别把盘写满
            if free_gb < 30:
                print(f"[env ] 谱图缓存跳过：{p} 仅剩 {free_gb:.0f}G（需 ≥30G）",
                      flush=True)
                continue
            os.environ["MTTS_SPEC_CACHE_DIR"] = p
            print(f"[env ] 谱图缓存: {p}（本地盘，NAS 只读一次）", flush=True)
            break


_setup_cache_env()

# cudnn.benchmark：NVIDIA 下让 cuDNN 对每种 conv shape 现场测速选最快算法
# （首次几秒，之后走缓存）。ROCm 下等价开关是 MIOpen 的 exhaustive 算法
# 搜索：decoder/判别器有几十种 conv shape，每种都要把候选解全跑一遍，
# 表现为 GPU 100% busy、进度条停在 "Epoch x: 0%" 几十分钟且不报错
# （2026-12-03 AMD 实例实测）。ROCm 关闭，走 MIOpen 默认启发式，
# NVIDIA 行为不变。
torch.backends.cudnn.benchmark = not _IS_ROCM
if not _IS_ROCM:
    # TF32（Ampere 及以上 NVIDIA GPU 免费加速：matmul/cudnn 用 TF32 替代
    # FP32，精度损失可忽略但吞吐接近翻倍；fp16 已开时是额外免费加速）。
    # ROCm 无此概念，跳过以免误导。
    torch.backends.cuda.matmul.allow_tf32 = True
    torch.backends.cudnn.allow_tf32 = True
global_step = 0

# ── 段错误逐段定位（默认关闭，export MTTS_TRACE_STEP=1 开启）──
# ROCm 原生崩溃只会让进程直接消失，日志停在 "Epoch x: 0%"。开启后每个阶段
# 结束都 synchronize 并打印 [trace]，崩溃时最后一行就是命中的阶段/子模块；
# 同时 synchronize 会把异步的 HIP 错误归位到真正出错的调用点。
_TRACE_STEP = os.environ.get("MTTS_TRACE_STEP", "0") == "1"

# ── 判别器单独走 fp32（export MTTS_D_FP32=1）──
# 2026-12-04 AMD 实测：D 的 fp16 卷积反向（分组 Conv1d / 窄宽 Conv2d）在
# ROCm 7.2 + MIOpen 下会 SIGSEGV；而 D 只占单步算力的小头，G（decoder/
# encoder/flow）才是大头。fp16_run 全开时用本开关只把两个 net_d 调用切到
# fp32：既绕开崩溃，又保住 G 的 fp16 速度（相比全 fp32 通常快 2 倍以上）。
# 梯度经 y_hat.float() 正常回传到 fp16 的 G 图上，训练语义不变。
_D_FP32 = os.environ.get("MTTS_D_FP32", "0") == "1"


def _trace(tag):
    if _TRACE_STEP:
        torch.cuda.synchronize()
        print(f"[trace] {tag}", flush=True)


def _install_forward_trace(model, tag, max_depth=2):
    """给一、二级子模块挂 forward 完成钩子（仅 MTTS_TRACE_STEP=1 时调用）。"""
    for name, child in model.named_modules():
        if not name or name.count(".") >= max_depth:
            continue

        def _hook(module, inputs, output, _n=f"{tag}.{name}"):
            torch.cuda.synchronize()
            print(f"[trace] fwd done {_n}", flush=True)

        child.register_forward_hook(_hook)


# ── AMP 兼容层：torch≥2.3 用 torch.amp 新签名，旧版回退 torch.cuda.amp ──
try:
    from torch.amp import autocast as _amp_autocast, GradScaler as _amp_scaler
    _AMP_NEW = True
except ImportError:  # torch < 2.3
    from torch.cuda.amp import autocast as _amp_autocast, GradScaler as _amp_scaler
    _AMP_NEW = False


def _autocast(enabled: bool):
    if _AMP_NEW:
        return _amp_autocast("cuda", enabled=enabled)
    return _amp_autocast(enabled=enabled)


def _grad_scaler(enabled: bool):
    if _AMP_NEW:
        return _amp_scaler("cuda", enabled=enabled)
    return _amp_scaler(enabled=enabled)


def _unwrap(m):
    """DDP / torch.compile 包裹与否都能取到裸模型（保存 checkpoint、
    eval 推理都要裸模型：compile 包装层的 state_dict 会带 _orig_mod
    前缀，不剥掉会导致下次断点续训全部权重 miss）。"""
    m = m.module if hasattr(m, "module") else m
    while hasattr(m, "_orig_mod"):  # torch.compile 的 OptimizedModule 包装层
        m = m._orig_mod
    return m


def _make_adamw(params, lr, betas, eps, fused=False):
    """AdamW 构造：默认 foreach 批量实现。

    fused=True（CUDA 单 kernel step）在 torch ≥2.10 的新 Adam 分发下与
    「GradScaler + 断点续训恢复的 optimizer state」组合会触发
    `Expected grad_scale and found_inf to be None` 断言（2026-11-28
    A10/torch2.13 实测崩）：GradScaler 按 fused 协议传入 grad_scale/
    found_inf，而 maybe_fallback 让实际执行走了 foreach 路径。
    收益差也小（foreach 本身已是批量 kernel，fused 相对它只快 ~2~5%），
    默认关闭；确要试验：config train.fused_optimizer=true 或
    export MTTS_FUSED=1（不支持的环境构造时抛错自动回退）。
    """
    if fused or os.environ.get("MTTS_FUSED", "0") == "1":
        try:
            return torch.optim.AdamW(params, lr, betas=betas, eps=eps, fused=True)
        except (ValueError, RuntimeError, TypeError):
            pass
    return torch.optim.AdamW(params, lr, betas=betas, eps=eps)


def _compile_enabled(hps):
    """torch.compile 开关：config train.use_compile（默认 true）
    与环境变量 MTTS_COMPILE=0 任一可关。

    AMD/ROCm 下默认关闭（2026-12-03 AMD 实例实测）：ROCm 的 inductor
    后端首次编译 decoder + 判别器要逐 kernel 现场编 HIP/Triton 代码并
    autotune，第一个 batch 会卡几十分钟且不报错；NVIDIA 上仅 1~2 分钟。
    config 仍写 use_compile=true 也不影响——ROCm 跳过即可，想试验强制
    开启：export MTTS_COMPILE=1。
    """
    _env = os.environ.get("MTTS_COMPILE", "")
    if _env == "0":
        return False
    if _env == "1":  # 显式强制（含 ROCm 想要试验 compile 的场景）
        return True
    if _IS_ROCM:
        return False
    return bool(getattr(hps.train, "use_compile", True))


def _startup_sanity_check(rank):
    """开机自检：GPU 上用合成数据校验 monotonic_align（约 2 秒，跑在训练前）。

    「路径总帧 == 每样本音频帧数」是 DP 的硬性不变量（traceback 每行恰好
    写一个 1）。2026-11-30 事故：monotonic_align 的 pinned 缓冲池键冲突让
    t_s_max 覆盖 t_t_max，对齐塌缩成对角线，而 mel/kl/disc 指标全程"正常"，
    11.5 万步（约 30 GPU 时）全部报废——这类静默错误用合成数据开机就能拦住。
    """
    if rank != 0:
        return
    torch.manual_seed(1234)
    for b, t_y, t_x in ((2, 354, 42), (4, 226, 27)):
        neg = torch.randn(b, t_y, t_x).cuda(rank)
        mask = torch.ones(b, t_y, t_x).cuda(rank)
        path = monotonic_align.maximum_path(neg, mask)
        tot = int(path.sum())
        expect = b * t_y
        if tot != expect:
            raise RuntimeError(
                f"[开机自检] monotonic_align 输出异常：路径总帧 {tot} ≠ 期望 "
                f"{expect}。时长监督将被教坏（每 token 一帧），训练已拒绝启动。"
                f"请核对 monotonic_align/__init__.py（2026-11-30 修复版指纹 "
                f"cdd75f3c7b054804a531b2fbf0932788）与编译产物后重试。")


# 时长哨兵连续失败计数（见 evaluate 末尾）
_dur_fail_streak = 0


def _ensure_d_probe(hps):
    """ROCm：确保判别器 fp16 反向的 solver 已进 FindDb；缺了就自动补一次。

    2026-12-04 实测：D 的 fp16 卷积反向（分组 Conv1d / 窄宽 Conv2d）在
    MIOPEN_FIND_MODE=FAST 的 immediate 回退下可能选到会 SIGSEGV 的解；
    而 D 的输入 shape 是固定的（batch_size + segment_size 来自 config），
    用 NORMAL 全量找解一次并持久化到 MIOPEN_USER_DB_PATH 后，训练用 FAST
    即可直接命中、全 fp16 不崩。
    只在新机器/新缓存（目录为空）时跑一次；构建失败会自动退回 D fp32，
    不需要手工加 MTTS_D_FP32=1。想重试构建：删掉 .miopen 目录即可。
    """
    global _D_FP32
    if not _IS_ROCM or _D_FP32 or not getattr(hps.train, "fp16_run", True):
        return
    db_dir = os.environ.get("MIOPEN_USER_DB_PATH", "")
    if not db_dir:
        return
    batch = int(getattr(hps.train, "batch_size", 128))
    seg = int(getattr(hps.train, "segment_size", 8192))
    ok = os.path.join(db_dir, f".d_probe_ok_b{batch}_s{seg}")
    bad = os.path.join(db_dir, f".d_probe_failed_b{batch}_s{seg}")
    if os.path.exists(bad):
        os.environ["MTTS_D_FP32"] = "1"
        _D_FP32 = True
        print("[setup] D 的 FindDb 之前构建失败过 → 本次自动用 D fp32", flush=True)
        return
    if os.path.exists(ok):
        return
    # 目录里已有 FindDb（例如手工跑过 probe）→ 直接沿用并打标记
    try:
        if any(os.scandir(db_dir)):
            open(ok, "w", encoding="utf-8").close()
            print("[setup] 检测到已有 MIOpen FindDb，跳过 D 预热", flush=True)
            return
    except OSError:
        pass

    print("[setup] AMD 首次运行：自动构建判别器反向的 MIOpen FindDb"
          "（NORMAL 全量找解，仅一次，约几分钟）", flush=True)
    here = os.path.dirname(os.path.abspath(__file__))
    env = dict(os.environ)
    env.update({
        "MIOPEN_FIND_MODE": "NORMAL",
        "MTTS_PROBE_ONLY_D": "1",
        "MTTS_PROBE_BATCH": str(batch),
        "MTTS_PROBE_SEGMENT": str(seg),
    })
    try:
        rc = subprocess.run(
            [sys.executable, os.path.join(here, "probe_amd_perf.py")],
            cwd=here, env=env).returncode
    except OSError as e:  # noqa: BLE001
        rc = -1
        print(f"[setup] 无法启动 probe：{e}", flush=True)
    if rc == 0:
        try:
            open(ok, "w", encoding="utf-8").close()
        except OSError:
            pass
        print("[setup] D FindDb 已就绪，训练使用 FAST + 全 fp16", flush=True)
    else:
        try:
            open(bad, "w", encoding="utf-8").close()
        except OSError:
            pass
        os.environ["MTTS_D_FP32"] = "1"
        _D_FP32 = True
        print("[setup] D FindDb 构建失败 → 本次自动改用 D fp32，训练继续", flush=True)


def main():
    assert torch.cuda.is_available(), (
        "未检测到可用 GPU。AMD/ROCm 环境请检查是否选了 AMD GPU 实例（"
        "ROCm 下 torch.cuda.is_available() 同样应为 True）；CPU 实例不能训练。")
    n_gpus = torch.cuda.device_count()
    print(f"[gpu] {torch.cuda.get_device_name(0)} x {n_gpus}")
    print(f"[torch] {torch.__version__} | hip={getattr(torch.version, 'hip', None)} | "
          f"backend={'ROCm' if _IS_ROCM else 'CUDA'} | "
          f"find_mode={os.environ.get('MIOPEN_FIND_MODE', '(默认)')} | "
          f"MTTS_TRACE_STEP={os.environ.get('MTTS_TRACE_STEP', '0')}")
    hps = utils.get_hparams()
    _ensure_d_probe(hps)
    if n_gpus > 1:
        os.environ["MASTER_ADDR"] = "localhost"
        os.environ["MASTER_PORT"] = "80000"
        mp.spawn(run, nprocs=n_gpus, args=(n_gpus, hps))
    else:
        run(0, 1, hps)


def run(rank, n_gpus, hps):
    """rank=0 且 n_gpus=1 时为纯单卡路径：不初始化任何分布式后端。"""
    global global_step
    use_ddp = n_gpus > 1
    if use_ddp:
        dist.init_process_group(backend="nccl", init_method="env://",
                                world_size=n_gpus, rank=rank)
    torch.manual_seed(hps.train.seed)
    torch.cuda.set_device(rank)

    if rank == 0:
        logger = utils.get_logger(hps.model_dir)
        logger.info(hps)
        writer = SummaryWriter(log_dir=hps.model_dir)
        writer_eval = SummaryWriter(log_dir=os.path.join(hps.model_dir, "eval"))
        _startup_sanity_check(rank)
        logger.info("[开机自检] monotonic_align GPU 路径通过（路径总帧 = 音频帧数）")

    # ── 数据：多说话人加载器（3 列 filelist：wav|sid|音素）+ 按谱长分桶 ──
    train_dataset = TextAudioSpeakerLoader(hps.data.training_files, hps.data)
    train_sampler = DistributedBucketSampler(
        train_dataset, hps.train.batch_size,
        [32, 300, 400, 500, 600, 700, 800, 900, 1000],
        num_replicas=n_gpus, rank=rank, shuffle=True)
    # num_workers 可在 config.train 里覆盖；A10/8 核 CPU 建议 8。
    # persistent_workers + prefetch_factor 消除每 epoch 的 worker 重启开销，
    # 并预取更多 batch 让 GPU 不等数据（实测 GPU 利用率 30% → 70%+）。
    n_workers = int(getattr(hps.train, "num_workers", 8))
    _dl_kwargs = {"num_workers": n_workers, "pin_memory": True,
                  "collate_fn": TextAudioSpeakerCollate(),
                  "batch_sampler": train_sampler}
    if n_workers > 0:
        _dl_kwargs["persistent_workers"] = True
        _dl_kwargs["prefetch_factor"] = 4
    train_loader = DataLoader(train_dataset, **_dl_kwargs)
    if rank == 0:
        eval_dataset = TextAudioSpeakerLoader(hps.data.validation_files, hps.data)
        # evaluate 每次只取第 1 个 batch 就 break：开 worker 纯属冷启动开销
        eval_loader = DataLoader(eval_dataset, num_workers=0, shuffle=False,
                                 batch_size=hps.train.batch_size, pin_memory=True,
                                 drop_last=False, collate_fn=TextAudioSpeakerCollate())

    # ── 模型：多说话人（n_speakers 从 config 读，emb_g 行数即说话人数）──
    net_g = SynthesizerTrn(
        len(symbols),
        hps.data.filter_length // 2 + 1,
        hps.train.segment_size // hps.data.hop_length,
        n_speakers=hps.data.n_speakers,
        **hps.model,
    ).cuda(rank)
    net_d = MultiPeriodDiscriminator(hps.model.use_spectral_norm).cuda(rank)
    optim_g = _make_adamw(net_g.parameters(), hps.train.learning_rate,
                          hps.train.betas, hps.train.eps,
                          fused=bool(getattr(hps.train, "fused_optimizer", False)))
    optim_d = _make_adamw(net_d.parameters(), hps.train.learning_rate,
                          hps.train.betas, hps.train.eps,
                          fused=bool(getattr(hps.train, "fused_optimizer", False)))
    if use_ddp:
        net_g = DDP(net_g, device_ids=[rank])
        net_d = DDP(net_d, device_ids=[rank])

    # ── 断点续训：自动找最新 G_*/D_* 恢复（含 optimizer/scheduler）──
    epoch_str = 1
    global_step = 0
    try:
        _, _, _, epoch_str = utils.load_checkpoint(
            utils.latest_checkpoint_path(hps.model_dir, "G_*.pth"), net_g, optim_g)
        _, _, _, epoch_str = utils.load_checkpoint(
            utils.latest_checkpoint_path(hps.model_dir, "D_*.pth"), net_d, optim_d)
        global_step = (epoch_str - 1) * len(train_loader)
        if rank == 0:
            logger.info(f"从 epoch {epoch_str}（global_step≈{global_step}）续训")
    except Exception:  # noqa: BLE001 —— 首训无 checkpoint，正常路径
        epoch_str = 1
        global_step = 0

    # ── torch.compile（PyTorch 2.x）——只编译纯卷积大模块 ──
    # HiFi-GAN decoder + 判别器 ≈ 训练算力的大头，且是零全局状态、零数据
    # 依赖的纯 conv 栈，dynamo/inductor 对它们稳定。encoder/flow/dp 含
    # 样条（data-dependent 分支）、numpy DP、全局缓冲池、jit-scripted WN，
    # dynamo 对这类函数的 codegen 反复出坑（2026-11-28 两轮 A10 实测：
    # UnboundLocalError 坏 wrapper / 半小时编译还 shapes 重编译），一律
    # 保持 eager——monotonic_align 与 transforms 里另有 compiler.disable
    # 双保险。
    # 必须放在 load_checkpoint 之后（compile 前加载，key 才不带 _orig_mod
    # 前缀；保存/加载时 utils 会剥离该前缀，两种历史 checkpoint 都兼容）。
    if rank == 0 and _IS_ROCM:
        logger.info(f"AMD/ROCm 自动配置：find_mode="
                    f"{os.environ.get('MIOPEN_FIND_MODE', '(默认)')}，"
                    f"D_fp32={'开' if _D_FP32 else '关'}，"
                    f"FindDb={os.environ.get('MIOPEN_USER_DB_PATH', '(默认)')}，"
                    f"kernel_cache={os.environ.get('MIOPEN_CACHE_DIR', '(默认)')}")
    if _compile_enabled(hps) and not use_ddp and hasattr(torch, "compile"):
        try:
            import torch._dynamo as _dynamo
            _dynamo.config.cache_size_limit = 64
            _dynamo.config.suppress_errors = True  # 编译期失败自动回退 eager
            net_g.dec = torch.compile(net_g.dec)
            net_d = torch.compile(net_d)
            logger.info("torch.compile 已启用（仅 decoder/判别器）：首次进训练循环"
                        "编译 1~2 分钟（一次性），之后该部分加速 15%~30%。关闭方式："
                        "config train.use_compile=false 或 export MTTS_COMPILE=0")
        except Exception as _e:  # noqa: BLE001
            logger.info(f"torch.compile 不可用（{_e}），继续 eager 训练")

    # ── 段错误定位：挂子模块 forward 钩子（仅 MTTS_TRACE_STEP=1）──
    if _TRACE_STEP:
        _install_forward_trace(_unwrap(net_g), "G")
        _install_forward_trace(_unwrap(net_d), "D")
        if rank == 0:
            print("[trace] 已启用逐段追踪（MTTS_TRACE_STEP=1）", flush=True)

    scheduler_g = torch.optim.lr_scheduler.ExponentialLR(
        optim_g, gamma=hps.train.lr_decay, last_epoch=epoch_str - 2)
    scheduler_d = torch.optim.lr_scheduler.ExponentialLR(
        optim_d, gamma=hps.train.lr_decay, last_epoch=epoch_str - 2)
    scaler = _grad_scaler(enabled=hps.train.fp16_run)

    for epoch in range(epoch_str, hps.train.epochs + 1):
        train_and_evaluate(rank, epoch, hps,
                           [net_g, net_d], [optim_g, optim_d],
                           [scheduler_g, scheduler_d], scaler,
                           [train_loader, eval_loader if rank == 0 else None],
                           logger if rank == 0 else None,
                           (writer, writer_eval) if rank == 0 else None,
                           use_ddp)
        scheduler_g.step()
        scheduler_d.step()


def train_and_evaluate(rank, epoch, hps, nets, optims, schedulers, scaler,
                       loaders, logger, writers, use_ddp):
    """一个 epoch 的训练（判别器先行 → 生成器，与上游 train.py 同构）。

    与上游的唯一差别是每个 batch 多解一个 `speakers`（sid），并传给
    net_g 的 forward / infer —— 这是多说话人训练能起作用的全部关键。
    """
    global global_step
    net_g, net_d = nets
    optim_g, optim_d = optims
    _, _ = schedulers
    train_loader, eval_loader = loaders
    if writers is not None:
        writer, writer_eval = writers

    train_loader.batch_sampler.set_epoch(epoch)
    net_g.train()
    net_d.train()

    # tqdm 进度条：每个 epoch 一条，实时显示 batch 进度/步速/损失
    _t_beg = time.time()
    _t_step = time.time()  # 逐 step 计速（tqdm postfix 用）
    _pbar = tqdm(enumerate(train_loader), total=len(train_loader),
                 desc=f"Epoch {epoch}", unit="batch", ncols=120,
                 disable=rank != 0)  # 多卡时只 rank 0 显示
    for batch_idx, (x, x_lengths, spec, spec_lengths, y, y_lengths, speakers) \
            in _pbar:
        x = x.cuda(rank, non_blocking=True)
        x_lengths = x_lengths.cuda(rank, non_blocking=True)
        spec = spec.cuda(rank, non_blocking=True)
        spec_lengths = spec_lengths.cuda(rank, non_blocking=True)
        y = y.cuda(rank, non_blocking=True)
        y_lengths = y_lengths.cuda(rank, non_blocking=True)
        speakers = speakers.cuda(rank, non_blocking=True)
        _trace(f"batch {batch_idx} H2D 完成 x={tuple(x.shape)} "
               f"spec={tuple(spec.shape)} y={tuple(y.shape)}")

        with _autocast(enabled=hps.train.fp16_run):
            y_hat, l_length, attn, ids_slice, x_mask, y_mask, \
                (z, z_p, m_p, logs_p, m_q, logs_q) = net_g(
                    x, x_lengths, spec, spec_lengths, sid=speakers)
            _trace("net_g forward + monotonic_align 完成")
            mel = spec_to_mel_torch(
                spec, hps.data.filter_length, hps.data.n_mel_channels,
                hps.data.sampling_rate, hps.data.mel_fmin, hps.data.mel_fmax)
            y_mel = commons.slice_segments(
                mel, ids_slice, hps.train.segment_size // hps.data.hop_length)
            y_hat_mel = mel_spectrogram_torch(
                y_hat.squeeze(1), hps.data.filter_length, hps.data.n_mel_channels,
                hps.data.sampling_rate, hps.data.hop_length, hps.data.win_length,
                hps.data.mel_fmin, hps.data.mel_fmax)
            y_seg = commons.slice_segments(
                y, ids_slice * hps.data.hop_length, hps.train.segment_size)
            _trace("mel(stft) 与切片完成")

            # ── 判别器 ──
            if _D_FP32:
                # 定点绕过 AMD fp16 卷积反向崩溃：D 整段 fp32，G 保持 fp16
                with _autocast(enabled=False):
                    y_d_hat_r, y_d_hat_g, _, _ = net_d(
                        y_seg.float(), y_hat.detach().float())
            else:
                y_d_hat_r, y_d_hat_g, _, _ = net_d(y_seg, y_hat.detach())
            _trace("net_d 判别器 forward 完成（真实/生成）")
            with _autocast(enabled=False):
                loss_disc, losses_disc_r, losses_disc_g = discriminator_loss(
                    y_d_hat_r, y_d_hat_g)
                loss_disc_all = loss_disc
        optim_d.zero_grad(set_to_none=True)
        scaler.scale(loss_disc_all).backward()
        _trace("判别器 backward 完成")
        scaler.unscale_(optim_d)
        grad_norm_d = commons.clip_grad_value_(net_d.parameters(), None)
        _trace("判别器 unscale + 梯度范数完成")
        scaler.step(optim_d)
        _trace("判别器 optimizer.step 完成")

        with _autocast(enabled=hps.train.fp16_run):
            # ── 生成器 ──
            if _D_FP32:
                with _autocast(enabled=False):
                    y_d_hat_r, y_d_hat_g, fmap_r, fmap_g = net_d(
                        y_seg.float(), y_hat.float())
            else:
                y_d_hat_r, y_d_hat_g, fmap_r, fmap_g = net_d(y_seg, y_hat)
            _trace("net_d 第二遍 forward（生成器路径）完成")
            with _autocast(enabled=False):
                loss_dur = torch.sum(l_length.float())
                loss_mel = F.l1_loss(y_mel, y_hat_mel) * hps.train.c_mel
                loss_kl = kl_loss(z_p, logs_q, m_p, logs_p, y_mask) * hps.train.c_kl
                loss_fm = feature_loss(fmap_r, fmap_g)
                loss_gen, losses_gen = generator_loss(y_d_hat_g)
                loss_gen_all = loss_gen + loss_fm + loss_mel + loss_dur + loss_kl
            _trace("生成器各项 loss 计算完成")
        optim_g.zero_grad(set_to_none=True)
        scaler.scale(loss_gen_all).backward()
        _trace("生成器 backward 完成")
        scaler.unscale_(optim_g)
        grad_norm_g = commons.clip_grad_value_(net_g.parameters(), None)
        _trace("生成器 unscale + 梯度范数完成")
        scaler.step(optim_g)
        scaler.update()
        _trace("生成器 optimizer.step 完成")

        # tqdm 进度条：每 50 步才取一次 .item()（每步取会强制 GPU 同步等待，
        # 实测可拖慢训练 ~15%——v7 教训）；普通步只推进度条本身（零开销）
        if global_step % 50 == 0:
            _pbar.set_postfix({
                "step": global_step,
                "mel": f"{loss_mel.item():.2f}",
                "disc": f"{loss_disc.item():.2f}",
            })
        _t_step = time.time()

        if rank == 0 and global_step % hps.train.log_interval == 0:
            dt = time.time() - _t_beg
            sps = hps.train.log_interval / max(dt, 1e-6)
            _t_beg = time.time()
            lr = optim_g.param_groups[0]["lr"]
            logger.info(f"Epoch {epoch} [{100.0 * batch_idx / len(train_loader):.0f}%] "
                        f"step={global_step} lr={lr:.2e} sps={sps:.1f}")
            logger.info(f"loss_disc={loss_disc:.3f} loss_gen={loss_gen:.3f} "
                        f"loss_fm={loss_fm:.3f} loss_mel={loss_mel:.3f} "
                        f"loss_dur={loss_dur:.3f} loss_kl={loss_kl:.3f}")
            scalar_dict = {"loss/g/total": loss_gen_all, "loss/d/total": loss_disc_all,
                           "learning_rate": lr, "grad_norm_g": float(grad_norm_g),
                           "loss/g/fm": loss_fm, "loss/g/mel": loss_mel,
                           "loss/g/dur": loss_dur, "loss/g/kl": loss_kl,
                           "steps_per_sec": sps}
            image_dict = {
                "slice/mel_org": utils.plot_spectrogram_to_numpy(y_mel[0].data.cpu().numpy()),
                "slice/mel_gen": utils.plot_spectrogram_to_numpy(y_hat_mel[0].data.cpu().numpy()),
                "all/attn": utils.plot_alignment_to_numpy(attn[0, 0].data.cpu().numpy()),
            }
            utils.summarize(writer=writer, global_step=global_step,
                            images=image_dict, scalars=scalar_dict)

        if rank == 0 and global_step % hps.train.eval_interval == 0:
            evaluate(hps, _unwrap(net_g), eval_loader, writer_eval, rank)
            # 保存必须传 _unwrap 后的裸模型：compile 包装层的 state_dict
            # 带 _orig_mod 前缀，会让断点续训的 load 全部 key miss
            utils.save_checkpoint(_unwrap(net_g), optim_g, hps.train.learning_rate, epoch,
                                  os.path.join(hps.model_dir, f"G_{global_step}.pth"))
            utils.save_checkpoint(_unwrap(net_d), optim_d, hps.train.learning_rate, epoch,
                                  os.path.join(hps.model_dir, f"D_{global_step}.pth"))
            # ── checkpoint 留存策略：只留最近 K 份，防止磁盘被写满 ──
            _keep = int(getattr(hps.train, "keep_checkpoints", 3))
            for _tag in ("G_*.pth", "D_*.pth"):
                _cks = sorted(glob.glob(os.path.join(hps.model_dir, _tag)),
                              key=lambda f: int("".join(filter(str.isdigit, f))))
                for _f in _cks[:-_keep]:
                    try:
                        os.remove(_f)
                    except OSError:
                        pass
        global_step += 1

    if rank == 0:
        logger.info(f"====> Epoch {epoch} 结束，global_step={global_step}")


def evaluate(hps, generator, eval_loader, writer_eval, device):
    """抽 1 条验证样本做推理，落 tensorboard 音频 + logs/<m>/sample_*.wav。

    试听样带 sid —— 多说话人训练最怕"个别 sid 崩溃/哑火"，每 eval_interval
    下载听一耳朵是最便宜的质量门（见 README 监控一节）。
    """
    generator.eval()
    with torch.no_grad():
        for (x, x_lengths, spec, spec_lengths, y, y_lengths, speakers) in eval_loader:
            x = x[:1].cuda(device)
            x_lengths = x_lengths[:1].cuda(device)
            speakers = speakers[:1].cuda(device)
            break
        y_hat, attn, mask, *_ = generator.infer(
            x, x_lengths, sid=speakers, noise_scale=0.667,
            length_scale=1.0, noise_scale_w=0.8, max_len=1000)
        audio = y_hat[0, 0, : mask.sum([1, 2])[0].long() * hps.data.hop_length]
        audio = audio.detach().cpu().numpy()
        import soundfile as sf
        out_wav = os.path.join(hps.model_dir, f"sample_{global_step}.wav")
        sf.write(out_wav, (audio * 32768.0).astype("int16"), hps.data.sampling_rate)

        # ── 时长哨兵：试听样时长应与句子真实时长同量级。比值 <60% 连续 4 次
        # （即 2 万步）直接中止训练——2026-11-30 缓冲别名事故里指标全程"正常"，
        # 唯独时长塌缩，靠这里能在 5 千步内报警、2 万步内止损。
        # 训练早期 dp 尚未学会时长、比值偏低属正常，故先警告后中止。
        real_frames = int(spec_lengths[0])
        pred_frames = int(mask.sum([1, 2])[0])
        ratio = pred_frames / max(real_frames, 1)
        global _dur_fail_streak
        if global_step == 0:
            # 第 0 步 dp 未训练，预测 ≈ 每 token 一帧，比值偏低是正常基线，
            # 不计入哨兵（真正有意义的观察从第一次 eval_interval 起）
            _dur_fail_streak = 0
        elif ratio < 0.6:
            _dur_fail_streak += 1
            print(f"\n[时长哨兵] ⚠️ 第 {global_step} 步试听样时长仅达真实句子的 "
                  f"{ratio:.0%}（预测 {pred_frames} 帧 / 真实 {real_frames} 帧），"
                  f"连续失败 {_dur_fail_streak}/4——对齐或时长监督链路可能异常")
            if _dur_fail_streak >= 4:
                raise RuntimeError(
                    "[时长哨兵] 连续 4 次试听样时长 < 真实句子的 60%："
                    "对齐/时长监督链路确认异常（参考 2026-11-30 monotonic_align "
                    "缓冲别名事故）。训练已中止，请核对 monotonic_align/__init__.py"
                    "（修复版指纹 cdd75f3c7b054804a531b2fbf0932788）后重新训练。")
        else:
            _dur_fail_streak = 0

        if writer_eval is not None:
            utils.summarize(writer=writer_eval, global_step=global_step,
                            audios={"eval/audio": torch.FloatTensor(audio).unsqueeze(0)},
                            audio_sampling_rate=hps.data.sampling_rate)
        # 试听样留存策略同 checkpoint（防磁盘被写满）
        _keep = int(getattr(hps.train, "keep_checkpoints", 3))
        _samples = sorted(glob.glob(os.path.join(hps.model_dir, "sample_*.wav")),
                          key=lambda f: int("".join(filter(str.isdigit, f))))
        for _f in _samples[:-_keep]:
            try:
                os.remove(_f)
            except OSError:
                pass
    generator.train()


if __name__ == "__main__":
    main()
