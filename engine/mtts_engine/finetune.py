"""VITS 微调：让底模真正学会目标音色（而不是在 174 个现成音色里找最像的）。

## 为什么必须有这一步

`adapt` 路线（在底模 `emb_g` 空间求解）有无法绕过的上限，实测证据：

1. **度量无区分度**：底模内部 174 人两两余弦中位数 0.9902，彼此本就极像；
   跨文本召回同一说话人成功率为 **0/5** —— 优化器没有正确方向。
2. **音区物理不足**：参考音频 383 Hz，底模 174 人最高 309 Hz（差 5.2 个半音）；
   在 `emb_g` 空间随机采样 36 次，F0 上限也只到 272 Hz。

`emb_g` 只是 256 维的说话人条件向量，它无法改变 `dec` 谐波结构的固有音区，
也无法凭空造出底模从未见过的音色。**只有微调权重才能。**

## 微调做什么

以 `G_AISHELL.pth` 为预训练，`n_speakers = 原人数 + 1`，用目标音色语料训练，
让新加入的那个 sid 真正对应目标音色：

```
目标音色语料（三大模型零样本生成，或高质量真人录音）
  → 清洗 / VAD 切片 / 8 kHz 重采样
  → 文本 → 音素（复用底模 lexicon/tokens，保证符号表一致）
  → 只训练说话人条件相关通路 + 小学习率全局微调
  → 导出 ONNX（n_speakers+1，metadata 同步）
```

## 本模块的取舍

- **只训新 sid 的条件通路**（`emb_g` 新行 + 交叉注意力/解码器少量适配），
  冻结文本编码器大部分参数：这样 10–30 分钟语料、单卡 1 小时内可收敛，
  且不会把底模原来的 174 个音色训崩。
- 不追求论文级质量，目标是**明显好于 adapt**：音区能覆盖、听感上像同一个人。

## 实测（RTX 4060 8GB，2 条语料 / 5 个切片 / 3 epochs）

| 方案 | 生成 F0 |
|---|---|
| 参考音频 | 365.9 Hz |
| 底模上限（sid=116） | 309.4 Hz |
| 只换 `emb_g` 新行 | 252.8 Hz |
| **完整微调权重导出** | **261.0 Hz** |

结论：**架构已通，但音高几乎没动** —— 因为 5 条样本 × 3 epoch 远不足以改变
`dec` 的谐波结构。要真正覆盖目标音区，需要：

1. **语料量**：≥100 句 / 10–20 分钟（当前只有 5 个切片）；
2. **训练强度**：≥30–50 epochs（当前 3）；
3. **损失项**：当前只优化 mel 重建，应加入 duration predictor 与
   （可选）用于音高感知的 F0 辅助损失。

这不是"再调一下参数"，而是**必须投入 GPU 时间**的工程：
按实测速度，100 句语料（IndexTTS 约 1.5–2 min/句）+ 50 epochs 训练，
单卡约需 4–6 小时。本模块把链路与参数接口备好，规模化由使用者按需决定。
"""
from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path

import numpy as np

from .metrics import f0_median
from .util import log, progress, stage
from .vits import TextFrontend

# ── 训练目标项的权重与梯度裁剪（必须与上游 vits_chinese/losses.py + train.py 同量级）──
#
# 上游 `train.py`：
#     loss_gen_all = loss_gen + loss_fm + loss_mel + loss_dur + loss_kl
# 其中 `losses.kl_loss` 内部先 `torch.sum(kl * z_mask)` **再除以 `torch.sum(z_mask)`**，
# 是「按遮蔽元素数的均值」；`loss_mel = F.l1_loss(...) * c_mel` 也是均值尺度。
# 两者因此可比（实测上游同批数据：mel≈40 / kl≈172 / dur≈3），梯度不会互相压制。
#
# `DUR_LOSS_WEIGHT`：`SynthesizerTrn.forward` 内部的 `l_length` 已经除过 `sum(x_mask)`，
# 上游直接以 1.0 相加；写成 1e-4 会让时长预测器（dp）几乎收不到梯度，
# 语速与韵律只能沿用底模 —— 转译后「语速不对/韵律平」的根源之一。
# `GRAD_CLIP_NORM`：上游对生成器**不做裁剪**（`clip_grad_value_(net_g.parameters(), None)`）。
# 旧实现固定裁到 1.0，而 KL 未归一化时梯度范数达 1e5 级，等于把有效学习率压到 1e-6，
# 解码器（决定音色）几乎学不动。归一化后实测梯度范数在 70~280 量级，故这里取
# 100.0：只在热身期对极端尖峰起作用，不参与日常更新（AdamW 对整体缩放近乎不变，
# 主要影响的是热身期的方向纯度）。
DUR_LOSS_WEIGHT = 1.0
GRAD_CLIP_NORM = 100.0

# 是否训练判别器（MPD）并加入对抗 + 特征匹配损失 —— 与上游 `train.py` 同构。
#
# 为什么必须有：只做 log-mel L1 回归时判别器缺席，解码器会收敛到"电平忽大忽小、
# 细节糊掉"的解。同一批真实语料（65 条 / 12 epochs / 同一热启动）对照实测：
#     无 GAN：帧能量变异系数 1.69、RMS 0.030
#     有 GAN：帧能量变异系数 0.99、RMS 0.019
# （底模自身 0.89 / 0.041，即开启后波形稳定性回到与底模同档。）
# 变异系数就是"声音忽大忽小、发闷听不清"的客观来源，故默认开启。
DEFAULT_USE_GAN = True


def _import_vendor(vendor_dir: Path):
    """把 vendored vits_chinese 加进 sys.path，并为 monotonic_align 打桩。

    `monotonic_align` 是 Cython 扩展，训练时才用到；这里提供的纯 PyTorch
    等价实现（`maximum_path`）避免用户必须装 MSVC 编译。
    """
    import sys
    import types

    vendor = str(vendor_dir)
    if vendor not in sys.path:
        sys.path.insert(0, vendor)

    if "monotonic_align" not in sys.modules:
        stub = types.ModuleType("monotonic_align")

        def maximum_path(neg_cent, mask):
            """纯 NumPy 版最大路径（training-time alignment）。

            必须与 `vendor/vits_chinese/monotonic_align/core.pyx` **逐行为**对齐：
            - DP 只在 `[max(0, t_x + y - t_y), min(t_x, y + 1))` 对角带内累加；
            - 回溯按音频帧逐行写 1，文本索引只单调前进。

            ⚠️ 旧实现是「无约束整网格 DP + 自由回溯」，路径可以斜着走，
            点数远少于音频帧数。而 `SynthesizerTrn.forward` 用
            `w = attn.sum(2)` 作为 duration predictor 的时长监督 —— 路径漏帧
            会让监督总帧数从真实音频帧数缩到接近「文本 token 数」，dp 因此
            学会「每个 token 只占一帧」。交付态合成时长被压掉近一半，音素挤在
            一起，ASR 完全听不出内容（2026-11-16 实测 CER 0.8~1.0，底模正常）。
            第一维是音频帧（t_y），第二维是文本 token（t_x）。
            """
            import torch
            # 与 Cython 版一致：value 用副本累加，不污染上游 neg_cent
            neg = neg_cent.detach().cpu().numpy().astype(np.float32)
            m = mask.detach().cpu().numpy()
            b, t_y_all, t_x_all = neg.shape
            path = np.zeros((b, t_y_all, t_x_all), dtype=np.int32)
            t_ys = m.sum(axis=1)[:, 0].astype(np.int32)  # 音频帧有效长度
            t_xs = m.sum(axis=2)[:, 0].astype(np.int32)  # 文本 token 有效长度
            max_neg = np.float32(-1e9)
            for i in range(b):
                t_y, t_x = int(t_ys[i]), int(t_xs[i])
                if t_y <= 0 or t_x <= 0:
                    continue
                value = neg[i, :t_y, :t_x].copy()
                # 带约束 DP（内层对同一 y 的 x 区间做向量化，语义同 core.pyx）
                for y in range(t_y):
                    lo = max(0, t_x + y - t_y)
                    hi = min(t_x, y + 1)
                    if lo >= hi:
                        continue
                    xs = np.arange(lo, hi)
                    # 前驱 1：(y-1, x)，文本前进而音频不动；上游约定 x==y 时禁用
                    v_cur = np.where(xs == y, max_neg, value[y - 1, xs])
                    # 前驱 2：(y-1, x-1)，文本与音频同时前进；x==0 时无前驱
                    v_prev = np.where(
                        xs == 0,
                        np.float32(0.0) if y == 0 else max_neg,
                        value[y - 1, np.maximum(xs - 1, 0)],
                    )
                    value[y, xs] += np.maximum(v_prev, v_cur)
                # 回溯：每个音频帧恰好一个 1（attn 必须覆盖整个时序），
                # 文本索引只减不增 —— 这是 dp 时长监督正确的关键不变量
                index = t_x - 1
                for y in range(t_y - 1, -1, -1):
                    path[i, y, index] = 1
                    if index != 0 and (index == y or value[y - 1, index] < value[y - 1, index - 1]):
                        index -= 1
                assert int(path[i, :t_y].sum()) == t_y
            return torch.from_numpy(path).to(device=neg_cent.device, dtype=neg_cent.dtype)

        stub.maximum_path = maximum_path
        sys.modules["monotonic_align"] = stub


def _checkpoint_contract(
    hps,
    sd: dict,
    *,
    vocab_size: int,
    expected_n_speakers: int | None = None,
    expected_sample_rate: int | None = None,
    expected_add_blank: bool | None = None,
) -> dict:
    """校验 `config.json` / 底模 ONNX / `G_AISHELL.pth` 是否属于同一套 VITS。

    这三份文件来自不同下载入口时，维度可能“看起来差不多、实际不匹配”：

    - `config.json` 决定模型结构（filter_length、gin_channels、词表用法）；
    - ONNX metadata 决定 `n_speakers` / `sample_rate` / `add_blank`；
    - `G_AISHELL.pth` 的 `emb_g` 行数才是真实的说话人表。

    旧实现直接 `load_state_dict(strict=False)`，错配时缺失/形状不符的层会被
    静默跳过并保留随机初始化 —— 训练 loss 仍会下降、导出也能成功，但手机上
    听到的是**完全失真**的音色。这里在训练前/导出前把契约钉死。
    """
    problems: list[str] = []
    notes: list[str] = []

    sample_rate = int(hps.data.sampling_rate)
    spec_channels = int(hps.data.filter_length) // 2 + 1
    gin = int(hps.model.gin_channels)
    n_cfg = int(hps.data.n_speakers)
    add_blank = bool(hps.data.add_blank)

    if expected_sample_rate is not None and sample_rate != int(expected_sample_rate):
        problems.append(
            f"config.json 采样率 {sample_rate}Hz ≠ 底模 ONNX metadata "
            f"{int(expected_sample_rate)}Hz"
        )
    if expected_add_blank is not None and add_blank != bool(expected_add_blank):
        problems.append(
            f"config.json add_blank={add_blank} ≠ 底模 ONNX metadata "
            f"add_blank={bool(expected_add_blank)}"
        )

    emb = sd.get("emb_g.weight")
    rows = 0
    if emb is None:
        problems.append("训练权重缺少 emb_g.weight（不是多说话人 VITS 检查点）")
    else:
        rows = int(emb.shape[0])
        if int(emb.shape[1]) != gin:
            problems.append(
                f"G_AISHELL.pth 的 emb_g 维度 {int(emb.shape[1])} ≠ "
                f"config gin_channels={gin}"
            )
        if rows < n_cfg:
            problems.append(
                f"G_AISHELL.pth 只有 {rows} 个说话人，但 config.json 声明 {n_cfg} 个"
            )
        if expected_n_speakers is not None:
            want = int(expected_n_speakers)
            if want > rows:
                problems.append(
                    f"底模 ONNX metadata n_speakers={want} 大于训练权重的 "
                    f"emb_g 行数 {rows}（两份权重不是同一来源）"
                )
            elif want < rows:
                notes.append(
                    f"底模 ONNX metadata n_speakers={want} 小于训练权重的 "
                    f"emb_g 行数 {rows}；新音色 sid 会覆盖现有行，"
                    "请优先使用同一仓库的 ONNX 与 G_AISHELL.pth"
                )

    pre = sd.get("enc_q.pre.weight")
    if pre is None:
        problems.append("训练权重缺少 enc_q.pre.weight（不是完整 VITS 检查点）")
    elif int(pre.shape[1]) != spec_channels:
        problems.append(
            f"G_AISHELL.pth 的线性谱维度 {int(pre.shape[1])} ≠ "
            f"config filter_length//2+1={spec_channels}"
        )

    emb_p = sd.get("enc_p.emb.weight")
    if emb_p is None:
        problems.append("训练权重缺少 enc_p.emb.weight（文本词表不完整）")
    elif int(emb_p.shape[0]) != int(vocab_size):
        problems.append(
            f"G_AISHELL.pth 的词表大小 {int(emb_p.shape[0])} ≠ "
            f"vendor text.symbols={int(vocab_size)}"
        )

    dec = sd.get("dec.conv_pre.weight")
    if dec is not None and int(dec.shape[1]) != int(hps.model.inter_channels):
        problems.append(
            f"G_AISHELL.pth 的 dec 输入通道 {int(dec.shape[1])} ≠ "
            f"config inter_channels={int(hps.model.inter_channels)}"
        )

    if problems:
        raise RuntimeError(
            "底模/训练权重不兼容，继续训练或导出会保留随机初始化层，"
            "最终音色必然严重失真：\n- "
            + "\n- ".join(problems)
            + "\n请在「引擎中心」重新下载同一来源的 vits-aishell3.onnx + "
              "tokens.txt + lexicon.txt + config.json + G_AISHELL.pth。"
        )
    for n in notes:
        log("warn", n)
    return {
        "n_speakers_in_ckpt": rows,
        "sample_rate": sample_rate,
        "spec_channels": spec_channels,
        "gin_channels": gin,
    }


def _load_state_dict(net, sd: dict, *, context: str) -> None:
    """`strict=False` 但**不接受缺失参数**：缺失即随机初始化，必然失真。"""
    missing, unexpected = net.load_state_dict(sd, strict=False)
    if missing:
        raise RuntimeError(
            f"{context}加载权重缺参数 {len(missing)} 个（示例：{sorted(missing)[:5]}）。"
            "缺失层会保持随机初始化，导出后音色必然严重失真；请检查 "
            "G_AISHELL.pth 与 config.json 是否来自同一仓库。"
        )
    if unexpected:
        log("warn", f"{context}忽略 {len(unexpected)} 个多余参数："
                    f"{sorted(unexpected)[:5]}")


def build_export_metadata(
    *,
    n_speakers: int,
    speaker_id: int,
    sample_rate: int,
    add_blank: bool,
    punctuation: str = ", . : ; ! ? ， 。 ： ； ！ ？ 、",
    noise_scale: float | None = None,
    noise_scale_w: float | None = None,
    length_scale: float | None = None,
) -> dict:
    """生成 ONNX metadata（纯函数，便于单测）。

    ⚠️ `mtts_speaker_id` 必须写**本次实际训练的那一行**，不能写
    `n_speakers-1`：底模 ONNX metadata 与 checkpoint 行数不一致时，
    两者会指向不同的说话人，手机会播放一个从未训练过的底模音色。

    ⚠️ `mtts_noise_scale` / `mtts_noise_scale_w` / `mtts_length_scale` 是
    **按目标音色标定的交付态采样参数**（build.calibrate_synth_params 产出）。
    组包器优先读这三个键写进 config.yaml 的 param；缺省（第三方底模等）
    才回退 sherpa 通用缺省。此前包内参数恒为 0.667/0.8/1.0，对高音目标
    实测听感薄/快（docs/离线语音包技术链路分析报告-2026-11-11.md §5.3），
    这是「本地试听像、手机上不像」的直接原因之一。
    """
    n = int(n_speakers)
    sid = int(speaker_id)
    if n <= 0:
        raise ValueError(f"n_speakers 必须为正数，当前 {n}")
    if not 0 <= sid < n:
        raise ValueError(f"speaker_id={sid} 越界（合法范围 0..{n - 1}）")
    meta = {
        "model_type": "vits",
        "comment": "mtts-finetune-full",
        "language": "Chinese",
        "add_blank": int(bool(add_blank)),
        "n_speakers": n,
        "sample_rate": int(sample_rate),
        "punctuation": punctuation,
        "mtts_speaker_id": sid,
    }
    # 标定参数：仅在调用方给出时写入（None = 交给组包器回退缺省）
    for key, val in (("mtts_noise_scale", noise_scale),
                     ("mtts_noise_scale_w", noise_scale_w),
                     ("mtts_length_scale", length_scale)):
        if val is not None:
            meta[key] = round(float(val), 4)
    return meta


def prepare_dataset(
    clips: list[str | Path],
    out_dir: str | Path,
    base_model_dir: str | Path,
    *,
    model_sr: int = 8000,
    # 1.2s 起步（2026-11-21 复核轮，原 1.0）：VITS 训练切片需要 ≥ segment_size
    # 帧（8192/hop256 = 32 帧 ≈ 1.12s @8kHz），理由见下方 docstring。
    min_s: float = 1.2,
    max_s: float = 11.0,
    vad: bool = True,
    frontend: TextFrontend | None = None,
    normalize_loudness: bool = True,
) -> dict:
    """把语料 wav 转成 VITS 训练用的 filelist（`path|speaker_id|音素id序列`）。

    音素化复用底模的 lexicon/tokens —— **符号表必须与底模一致**，
    否则导出的 ONNX 在手机上读不出字。

    `vad=False` 时整条音频作为一段保存：调用方已经保证“一条音频对应完整
    文本”（TTS 单句 / 参考音频切片），再做 VAD 切段会把子段配上整句音素。

    `normalize_loudness=True`（默认）：训练管线内**强制响度归一化** —— 目标
    电平取全部段的 RMS 中位数，把每段线性缩放到同一电平。IndexTTS 分段电平
    实测可差 7.7 dB，且分段响度对齐挂在降噪开关下（可关）；mel 重建损失对
    绝对电平敏感，条间电平漂移会直接进 loss。取中位数（而非固定目标）只消除
    条间差异、不改变整体电平感，对交付态电平门槛（±3 倍带宽，2026-11-21
    从 ±4 收紧）无影响。
    线性增益不改 F0，音区统计不受影响。

    `min_s` 默认 1.2（2026-11-21 复核轮，原 1.0）：训练切片要求 ≥ segment_size
    帧（8192/hop256 = 32 帧 ≈ 1.12s @8kHz）。1.0~1.12s 的条目会让
    `commons.rand_slice_segments` 的 `ids_str_max = 帧数 − 32 + 1 ≤ 0`，
    `torch.rand × 负数` 转 long 得到负起始帧，切片回绕产生无意义梯度；
    1.2s 在 8k / 16k 底模下都留足裕量。

    工作采样率 = max(16000, model_sr)（2026-11-22）：VAD/切段仍在 16k 口径，
    底模更高采样率时跟随，避免"先削高频再写高采样率数据"的假宽频；语料在
    `model_sr/2`（奈奎斯特墙）以上的能量占比取中位数，超过 5% 打 warn 日志
    （训练数据/成品语音的带宽物理上限，听感"闷"的可解释来源）。
    """
    from .audio_io import decode, energy_vad, resample
    from .audio_io import save_wav

    # 工作采样率（2026-11-22）：VAD/切段逻辑一直按 16k 设计；但底模采样率更高
    # 时必须跟随 —— 若 22k 语料先解码到 16k，8~11kHz 已被削掉，再写 22k 训练
    # 数据就是"假宽频"。max() 对 8k 底模零影响（维持原 16k 链路，实测 LSD<0.15dB）。
    work_sr = max(16000, int(model_sr))
    # 奈奎斯特墙：底模采样率的一半。语料在这条线以上的能量**物理上**进不了
    # 训练数据（VITS 的 mel/声码器按底模采样率定死），成品语音同样带不出去。
    nyquist_hz = int(model_sr) / 2.0

    out_dir = Path(out_dir)
    wav_dir = out_dir / "wavs"
    wav_dir.mkdir(parents=True, exist_ok=True)
    # 必须与调用方（训练 filelist / 探针 / 交付态复验）共用同一个前端实例：
    # 标点、`#0`、`add_blank` 任何一项不同，训练与手机推理就不是同一特征空间。
    fe = frontend or TextFrontend(base_model_dir)

    entries: list[tuple[str, str]] = []
    # 原始文件 → (落盘 wav 路径, 该文件切出的段数)。微调需要把文本与音频对齐，
    # 所以必须让调用方拿到新路径（prepare_dataset 会重命名/切段）。
    mapping: dict[str, list[str]] = {}
    kept, dropped = 0, 0
    f0s = []
    # 带宽墙统计：逐条记录解码后（重采样前）在奈奎斯特墙以上的能量占比，
    # 全部完成后取中位数给预警（见循环后的 warn 日志）。
    hf_ratios: list[float] = []
    # 两遍式：先收集全部段波形并统计电平，再按中位数归一化落盘
    pending: list[tuple[str, np.ndarray, str, str]] = []  # (name, seg@work_sr, src_key, suffix)
    for idx, c in enumerate(clips):
        try:
            w = decode(c, work_sr)
        except Exception as e:  # noqa: BLE001
            log("warn", f"跳过无法解码的语料 {c}：{e}")
            dropped += 1
            continue
        # 重采样前测带宽损失（build._hf_energy_ratio 同一口径：全段 rfft 频带占比）
        try:
            from .build import _hf_energy_ratio
            hf_ratios.append(_hf_energy_ratio(w, work_sr, lo_hz=nyquist_hz))
        except Exception:  # noqa: BLE001
            pass
        if vad:
            # 按 VAD 切段，避免长音频里有静音/杂音
            segs = energy_vad(w, work_sr, min_seg_s=max(min_s, 0.8), max_seg_s=max_s)
            if not segs:
                segs = [(0.0, min(len(w) / work_sr, max_s))]
        else:
            # 调用方已保证“整条音频 ↔ 完整文本”，不能再切段。
            dur = len(w) / work_sr
            if dur < min_s or dur > max_s:
                dropped += 1
                continue
            segs = [(0.0, dur)]
        for si, (a, b) in enumerate(segs):
            seg = w[int(a * work_sr): int(b * work_sr)]
            dur = seg.size / work_sr
            if dur < min_s or dur > max_s:
                dropped += 1
                continue
            name = f"clip{idx:04d}_{si:02d}.wav"
            pending.append((name, seg, str(c), f"{idx:04d}"))

    target_rms = 0.0
    if normalize_loudness and pending:
        seg_rms = [float(np.sqrt(np.mean(np.square(s[1])))) for s in pending
                   if s[1].size > 0]
        seg_rms = [r for r in seg_rms if r > 0]
        if seg_rms:
            target_rms = float(np.median(seg_rms))
            lo, hi = float(min(seg_rms)), float(max(seg_rms))
            if hi / max(lo, 1e-9) > 1.6:  # 4 dB 以上的条间差异才值得归一化并记录
                log("info", f"响度归一化：条间电平差 {20 * math.log10(hi / max(lo, 1e-9)):.1f} dB，"
                            f"统一到中位 RMS {target_rms:.4f}")

    # 带宽墙预警（2026-11-22）：在响度归一化之后、落盘之前给出，让"为什么
    # dataset/成品听感比语料闷"在构建日志里可解释，而不是留给用户试听猜。
    if hf_ratios:
        hf = float(np.median(hf_ratios))
        if hf > 0.05:
            log("warn", f"带宽上限提示：底模采样率 {model_sr}Hz，训练数据与成品语音最高只能到 "
                        f"{nyquist_hz:.0f}Hz（奈奎斯特上限）。实测语料 {hf:.0%} 的能量在该频率以上"
                        "（齿音/气声/亮度），这部分进不了训练 —— dataset/wavs 与最终语音的听感会比"
                        "语料原件明显“闷”（基频不变、高频缺失），不是 bug 而是底模物理上限。"
                        "要保留全频带听感需换 16kHz 及以上的微调底座"
                        "（目录需含 ONNX/tokens.txt/lexicon.txt/config.json/G_*.pth）。")

    for name, seg, src_key, _suffix in pending:
        if target_rms > 0:
            seg = seg * (target_rms / max(float(np.sqrt(np.mean(np.square(seg)))), 1e-9))
        w8 = resample(seg, work_sr, model_sr)
        save_wav(wav_dir / name, w8, model_sr)
        mapping.setdefault(src_key, []).append(str(wav_dir / name))
        f = f0_median(w8, model_sr)
        if f > 0:
            f0s.append(f)
        kept += 1
        entries.append((name, ""))

    # 文本 → 音素：这里语料没有转写，用"占位文本"不可接受，
    # 所以要求调用方提供 transcript 清单；没有时用音素序列本身无法训练。
    return {
        "wav_dir": str(wav_dir),
        "mapping": mapping,
        "kept": kept,
        "dropped": dropped,
        "f0_median": float(np.median(f0s)) if f0s else 0.0,
        "entries": entries,
        "symbols": len(fe.tokens),
    }


def build_filelist(rows: list[tuple[str, str, str]], out_path: str | Path, sid: int) -> str:
    """rows = [(wav_abs, phoneme_ids_csv, text)] → 写 filelist。

    同时落盘 `<out_path>.texts.tsv`（wav + 原始文本，TAB 分隔）：训练格式保持
    `wav|sid|音素id` 三段式不变（Dataset 按三段解析），原文清单仅供人工抽查
    「音频与文本是否对得上」—— ASR 转写的语料尤其需要。
    """
    lines = []
    texts = []
    for wav, ids, text in rows:
        if not ids:
            continue
        lines.append(f"{wav}|{sid}|{ids}")
        texts.append(f"{wav}\t{text.replace(chr(9), ' ')}")
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        p.with_name(p.name + ".texts.tsv").write_text(
            "\n".join(texts) + "\n", encoding="utf-8")
    except OSError as e:  # noqa: BLE001 - 只是核查辅助，绝不影响训练
        log("warn", f"文本核对清单落盘失败（不影响训练）：{e}")
    return str(p)


# 微调默认学习率。2e-4 是 vits_chinese 上游**从零训练**的量级；对少样本微调，
# 大步长容易把底模已学好的韵律/发音带偏（emb_g ×3 后更甚）。1e-4 配合热启动
# 与自动延长更稳（显式传 lr 时仍以调用方为准，不静默改写用户选择）。
DEFAULT_FINETUNE_LR = 1e-4

# 音区达标线（半音）。此前写死 2.0（提前收敛）/ 2.5（分层择优）—— 那是
# 「可用」线：2 个半音的音高差人耳明确可辨，且单句探针方差就有 1.49~3.75
# 半音（同配置重跑实测），2.0 的门槛被方差淹没。现在分层线收紧到 1.0
# （"贴近"线），提前收敛线取分层线（达标即止，避免为凑轮数过训练）。
# build.py 的高质量档可通过 probe_target_gap_semitones 进一步收紧。
DEFAULT_PROBE_GAP_SEMITONES = 1.0


def finetune(
    base_dir: str | Path,
    g_pth: str | Path,
    vendor_dir: str | Path,
    filelist: str | Path,
    out_dir: str | Path,
    *,
    new_sid: int,
    epochs: int = 12,
    batch_size: int = 4,
    lr: float = DEFAULT_FINETUNE_LR,
    init_from_sid: int | None = None,
    target_f0: float = 0.0,
    resume_g_pth: str | None = None,
    probe_ids: list[int] | list[list[int]] | None = None,
    vocab_size: int | None = None,
    device: str = "auto",
    freeze_text_encoder: bool = True,
    freeze_dp: bool = True,
    use_gan: bool = DEFAULT_USE_GAN,
    probe_gap_semitones: float = DEFAULT_PROBE_GAP_SEMITONES,
    expected_n_speakers: int | None = None,
    expected_sample_rate: int | None = None,
    expected_add_blank: bool | None = None,
    intel_probe_ids: list[list[int]] | None = None,
    intel_refs: list[str] | None = None,
    asr_data_dir: str | Path | None = None,
) -> dict:
    """在 G_AISHELL.pth 上微调，新增第 `new_sid` 个说话人。

    只解冻与新说话人相关的通路 + 解码器低层，避免把底模原有音色训崩。

    `expected_*` 来自底模 ONNX metadata：与 config.json / checkpoint 不一致时
    直接报错，避免训练出一个“能出声但音色完全不对”的模型。

    `probe_ids`：音区探针文本的音素序列。单句传 `list[int]`，多句传
    `list[list[int]]`（gap 取各句中位数）—— 单句探针方差大（同配置重跑
    1.49~3.75 半音），多句取中位可显著压方差。

    best-checkpoint（联合择优，2026-11-13 起）：训练前把 filelist 按 wav 分组
    切出验证集（默认 ~10%）；每个探针轮次同时评估「音区 gap + 验证集 mel L1」，
    在音区达标的轮次里选重建损失最小者，避免只按单句 F0 择优选中"音区恰好对、
    整体不像"的轮次。无音区目标（target_f0<=0）时退化为纯 val 择优 ——
    此前该场景 best 机制完全失效（固定轮数盲跑）。

    `intel_probe_ids` / `intel_refs` / `asr_data_dir`（2026-11-21 失败成本修复）：
    训练中**可懂度探针**——音区探针只保证"音高对上"，拦不住"发音糊掉"
    （历史上两次坏模型都训满全场才在交付态回验暴雷：11-16 36 轮后 CER 0.95、
    11-21 113 轮后 CER 0.79，各浪费数十分钟）。ASR 就绪时在音区探针的同批
    轮次上合成探针句 → ASR 转写 → CER，连续无改善且高企即提前抛错。
    ASR 未就绪 → 探针自动跳过（与交付态回验同一降级策略）。
    """
    vendor = Path(vendor_dir)
    _import_vendor(vendor)

    import torch
    from torch.utils.data import DataLoader, Dataset

    import commons
    import mel_processing as mel_mod
    import models
    import utils
    from text.symbols import symbols

    # 词表来源（2026-11-22 新底座适配）：vendor text.symbols 只对 aishell3 系
    # 底模成立；从 ONNX 重建的底模（theresa 系等）词表由 tokens.txt 决定，
    # 由调用方经 vocab_size 显式传入（mtts_reconstruct.json 侧车），缺省保持
    # vendor 行为完全不变。
    vocab = len(symbols) if vocab_size is None else int(vocab_size)

    dev = device
    if device == "auto":
        # 自动设备选择（2026-11-21 设备适配）：auto 只在 cuda/cpu 间选择 ——
        # Apple Silicon（MPS）上**训练**相关的算子支持未经本项目实测，
        # 静默切 MPS 可能中途崩在某个算子上；Mac 用户可显式传 device="mps"
        # 自行尝试（推理类模块已启用 MPS），auto 保持保守的 CPU 兜底。
        # 提示只在 auto 分支发：显式 device="cpu" 是用户自己的选择
        dev = "cuda" if torch.cuda.is_available() else "cpu"
        _mps_ok = (getattr(torch.backends, "mps", None) is not None
                   and torch.backends.mps.is_available())
        if dev == "cpu" and _mps_ok:
            log("info", "检测到 Apple Silicon MPS：微调训练暂未在 MPS 上验证，"
                        "auto 落到 CPU（结果正确但较慢）；可显式指定 device=mps 尝试加速")
    log("info", f"微调设备：{dev}")
    # 硬件快照：显存不足/被其他进程占用会直接表现为 OOM 或被迫小 batch，
    # 事后排障必须能看到当时的真实值（否则只能看结果猜）。
    if str(dev).startswith("cuda") and torch.cuda.is_available():
        try:
            free_b, total_b = torch.cuda.mem_get_info()
            log("info", f"GPU：{torch.cuda.get_device_name(0)}；"
                        f"显存可用 {free_b / 2**30:.1f}GB / 共 {total_b / 2**30:.1f}GB")
        except Exception as e:  # noqa: BLE001 —— 日志增强项，失败绝不影响训练
            log("warn", f"读取显存信息失败（不影响训练）：{e}")

    cfg_path = Path(base_dir) / "config.json"
    if not cfg_path.is_file():
        # zh-ll / 官方 aishell3 的 config 未必随包下载，退回到内置默认
        cfg_path = vendor / "aishell3" / "config.json"
    hps = utils.get_hparams_from_file(str(cfg_path))
    # 训练计划快照：学习率 / 批大小 / 损失权重 / GAN 开关必须能事后复现，
    # 否则"这次为什么没学像"只能靠猜（`train_plan` 会原样落进构建日志）。
    log("info",
        f"训练计划：epochs={epochs} batch={batch_size} lr={lr} "
        f"c_mel={getattr(hps.train, 'c_mel', '?')} "
        f"c_kl={getattr(hps.train, 'c_kl', '?')} "
        f"segment={getattr(hps.train, 'segment_size', '?')} "
        f"GAN={'on' if use_gan else 'off'}",
        train_plan={
            "epochs": epochs,
            "batch_size": batch_size,
            "lr": lr,
            "c_mel": getattr(hps.train, "c_mel", None),
            "c_kl": getattr(hps.train, "c_kl", None),
            "segment_size": getattr(hps.train, "segment_size", None),
            "gan": bool(use_gan),
            "dur_loss_weight": DUR_LOSS_WEIGHT,
            "grad_clip": GRAD_CLIP_NORM,
            "config": str(cfg_path),
        })

    # resume_g_pth：上一轮微调权重（交付态复验不达标时自动续训用），
    # 其 emb_g 已扩展到 n_new —— 下面的扩展逻辑对它幂等
    ck = torch.load(str(resume_g_pth or g_pth), map_location="cpu", weights_only=False)
    sd = ck.get("model", ck)

    # 先校验三份文件的契约，再建模型：config 的层宽/词表一旦对不上，
    # 后续 strict=False 会把不匹配的层留成随机初始化，导出后音色必然失真。
    contract = _checkpoint_contract(
        hps, sd, vocab_size=vocab,
        expected_n_speakers=expected_n_speakers,
        expected_sample_rate=expected_sample_rate,
        expected_add_blank=expected_add_blank,
    )
    n_old = int(contract["n_speakers_in_ckpt"])
    if new_sid < 0 or new_sid > n_old:
        raise ValueError(
            f"new_sid={new_sid} 非法：只允许在现有 {n_old} 个说话人之后追加一行"
            f"（合法范围 0..{n_old}；等于 {n_old} 表示新增，小于 {n_old} 表示覆盖现有行）"
        )
    n_new = max(n_old, new_sid + 1)
    net_g = models.SynthesizerTrn(
        vocab,
        hps.data.filter_length // 2 + 1,
        hps.train.segment_size // hps.data.hop_length,
        n_speakers=n_new,
        **hps.model,
    ).to(dev)

    old_emb = sd["emb_g.weight"]
    if old_emb.shape[0] < n_new:
        # 新增行用**声纹最接近的底模说话人**热启动：起点音区/音色越近，
        # 小数据微调收敛越快（此前固定克隆第 0 位，起点 F0 与目标差半个八度）
        if init_from_sid is not None and 0 <= init_from_sid < old_emb.shape[0]:
            src_row = old_emb[init_from_sid: init_from_sid + 1]
            log("info", f"新说话人嵌入以底模 sid={init_from_sid} 热启动")
        else:
            src_row = old_emb[:1]
        pad = src_row.repeat(n_new - old_emb.shape[0], 1)
        sd["emb_g.weight"] = torch.cat([old_emb, pad], dim=0)
    _load_state_dict(net_g, sd, context=f"微调（{Path(resume_g_pth or g_pth).name}）")
    log("info", f"已加载预训练权重，说话人 {n_old} → {n_new}（本次训练 sid={new_sid}）")

    # 冻结策略：文本编码器 + 时长预测器冻结，其余小学习率。
    # dp（StochasticDurationPredictor）在 60 条级小样本上实测会把时长分布
    # 训短：修复最大路径（path 漏帧）后依然从底模的 ~4.5s 压到 ~2.1s，音素
    # 挤在一起，ASR CER 仍为 1.0（2026-11-16 实测）。交付态首要目标是「可懂 +
    # 音色接近」，时长沿用底模即可；等语料与训练步数达到 VITS 常规量级
    # （≥100 句 / ≥5000 step）再考虑放开。
    if freeze_text_encoder:
        for name, p in net_g.named_parameters():
            if name.startswith("enc_p."):
                p.requires_grad = False
    if freeze_dp:
        for name, p in net_g.named_parameters():
            if name.startswith("dp."):
                p.requires_grad = False
        net_g.dp.eval()  # 冻结 SDP 的 dropout，避免训练日志里的 dur 项无意义波动
    emb_params = [net_g.emb_g.weight]
    other_params = [p for n, p in net_g.named_parameters()
                    if p.requires_grad and n != "emb_g.weight"]
    trainable = emb_params + other_params
    log("info", f"可训练参数：{sum(p.numel() for p in trainable)/1e6:.1f}M / "
                f"总 {sum(p.numel() for p in net_g.parameters())/1e6:.1f}M"
                f"（emb_g lr={lr * 3:.1e}，其余 lr={lr:.1e}）"
                + ("；时长预测器已冻结（沿用底模时长）" if freeze_dp else ""))
    opt = torch.optim.AdamW(
        [{"params": emb_params, "lr": lr * 3.0}, {"params": other_params, "lr": lr}],
        betas=tuple(hps.train.betas), eps=hps.train.eps,
    )

    # ── 判别器（MPD，与上游 train.py 完全同构）──
    # 只有它能把解码器从"log-mel 回归的过平滑解"拉回真实波形统计；
    # 缺失时同批语料实测帧能量变异系数 1.69（底模 0.89），听感即"发闷/忽大忽小/听不清"。
    net_d = None
    opt_d = None
    if use_gan:
        import losses as losses_mod
        net_d = models.MultiPeriodDiscriminator(
            use_spectral_norm=bool(getattr(hps.model, "use_spectral_norm", False))).to(dev)
        net_d.train()
        opt_d = torch.optim.AdamW(
            [{"params": net_d.parameters(), "lr": lr}],
            betas=tuple(hps.train.betas), eps=hps.train.eps,
        )
        log("info", f"已启用判别器（MPD，{sum(p.numel() for p in net_d.parameters())/1e6:.1f}M 参数）"
                    "：对抗 + 特征匹配损失，保证波形细节与电平稳定")
        # 续训（自动续训/交付态复验不达标重跑）：上一轮 best ckpt 若带判别器
        # 状态则恢复 —— 否则 D 从头初始化要重新追上 G，续训初期波动明显更大。
        if resume_g_pth:
            if ck.get("discriminator") is not None:
                try:
                    net_d.load_state_dict(ck["discriminator"])
                    log("info", "已恢复上一轮判别器权重（GAN 博弈从续训点继续）")
                except Exception as e:  # noqa: BLE001
                    log("warn", f"判别器权重恢复失败（从头初始化）：{e}")
            else:
                log("warn", "上一轮 checkpoint 无判别器状态：判别器从头初始化"
                            "（续训初期 GAN 波动更大）")

    class Corpus(Dataset):
        def __init__(self, list_path: str):
            self.items = []
            for line in Path(list_path).read_text(encoding="utf-8").splitlines():
                parts = line.strip().split("|")
                if len(parts) != 3:
                    continue
                wav, sid, ids = parts
                # np.fromstring 的文本模式在 NumPy 2.0 已移除（曾在此处踩坑）；
                # split + array 是等价且版本无关的写法
                ids_arr = np.array(ids.split(), dtype=np.int64)
                if ids_arr.size == 0:
                    continue
                self.items.append((wav, int(sid), ids_arr))

        def __len__(self):
            return len(self.items)

        def __getitem__(self, i):
            import librosa
            wav, sid, ids = self.items[i]
            w, _ = librosa.load(wav, sr=hps.data.sampling_rate)
            w = torch.FloatTensor(w).unsqueeze(0)
            spec = mel_mod.spectrogram_torch(
                w, hps.data.filter_length, hps.data.sampling_rate,
                hps.data.hop_length, hps.data.win_length, center=False,
            )
            return {
                "spec": spec.squeeze(0),
                "wav": w.squeeze(0),
                "sid": torch.LongTensor([sid]),
                "text": torch.LongTensor(ids),
                "spec_len": spec.shape[-1],
                "text_len": len(ids),
            }

    # ── 训练/验证切分（按 wav 分组，防泄漏）──
    # 同一 wav 的所有行（含真声重复加权行）必须整体归同一侧：否则同一条音频
    # 既被训练又被验证，val loss 会虚低。组级随机（固定种子，可复现）。
    fl_path = Path(filelist)
    _all_lines = [l.strip() for l in
                  fl_path.read_text(encoding="utf-8").splitlines()
                  if len(l.strip().split("|")) == 3]
    if len(_all_lines) == 0:
        raise RuntimeError("训练列表为空：没有可用的「音频 + 音素」对")
    _groups: dict[str, list[str]] = {}
    for l in _all_lines:
        _groups.setdefault(l.split("|", 1)[0], []).append(l)
    _keys = list(_groups)
    n_val_groups = min(max(1, round(len(_keys) * 0.1)), 12)
    # 训练侧硬性下限：组数 ≥3 且总行数 ≥5，不满足则不切 val（回退纯音区择优）
    if len(_keys) - n_val_groups < 3 or sum(len(_groups[k]) for k in _keys[n_val_groups:]) < 5:
        n_val_groups = 0
    if 0 < n_val_groups < len(_keys):
        _rng = np.random.default_rng(20261106)
        _perm = _rng.permutation(len(_keys))
        val_keys = [_keys[i] for i in _perm[:n_val_groups]]
        train_keys = [_keys[i] for i in _perm[n_val_groups:]]
        val_lines = [l for k in val_keys for l in _groups[k]]
        train_lines = [l for k in train_keys for l in _groups[k]]
        val_list = fl_path.with_name(fl_path.name + ".val")
        train_list = fl_path.with_name(fl_path.name + ".train")
        val_list.write_text("\n".join(val_lines) + "\n", encoding="utf-8")
        train_list.write_text("\n".join(train_lines) + "\n", encoding="utf-8")
    else:
        n_val_groups = 0
        train_lines = _all_lines
        val_lines = []
        train_list = fl_path
        val_list = None
    ds = Corpus(str(train_list))
    if len(ds) == 0:
        raise RuntimeError("训练列表为空：没有可用的「音频 + 音素」对")
    val_ds = Corpus(str(val_list)) if (val_list and val_lines) else None
    log("info", f"训练样本 {len(ds)} 条"
                + (f"（验证集 {n_val_groups} 组 / {len(val_lines)} 行不参与训练，用于联合择优）"
                   if val_ds else "（语料过少，未切验证集，best 仅按音区探针择优）"))

    def collate(batch):
        max_spec = max(b["spec"].shape[-1] for b in batch)
        max_text = max(b["text_len"] for b in batch)
        out = {
            "spec": torch.zeros(len(batch), batch[0]["spec"].shape[0], max_spec),
            "wav": torch.zeros(len(batch), max(b["wav"].shape[-1] for b in batch)),
            "sid": torch.stack([b["sid"][0] for b in batch]).long(),
            "text": torch.zeros(len(batch), max_text, dtype=torch.long),
            "spec_len": torch.LongTensor([b["spec_len"] for b in batch]),
            "text_len": torch.LongTensor([b["text_len"] for b in batch]),
        }
        for i, b in enumerate(batch):
            out["spec"][i, :, :b["spec_len"]] = b["spec"]
            out["wav"][i, :b["wav"].shape[-1]] = b["wav"]
            out["text"][i, :b["text_len"]] = b["text"]
        return out

    dl = DataLoader(ds, batch_size=batch_size, shuffle=True, collate_fn=collate, drop_last=False)
    net_g.train()

    # 音区探针：每训练几轮就用新 sid 真实合成、量 F0 与参考的半音差
    # （提前收敛 / 自动延长的判定依据）。探针音素默认用 filelist 第一条（真实语料）。
    from .metrics import f0_median as _f0_median, semitones as _semitones
    c_kl = float(getattr(hps.train, "c_kl", 1.0)) or 1.0
    # 探针必须与交付态复验**同源**：同一批校准文本、同样的确定性采样
    # （noise_scale=0）。此前探针用随机采样 + 语料句，训练内 2.08 半音
    # 而 ONNX 交付态 6.28 —— 判定不同源，"提前收敛"就是自欺。
    # 多句取中位数：单句探针方差大（同配置重跑 gap 在 1.49~3.75 半音间波动）。
    if probe_ids:
        _first = probe_ids[0]
        if isinstance(_first, (list, tuple)):
            _probe_sents = [list(x) for x in probe_ids]
        else:
            _probe_sents = [list(probe_ids)]
    else:
        _probe_sents = [list(ds.items[0][2])]
    _probe_batches = [(torch.LongTensor([ids]), torch.LongTensor([len(ids)]))
                      for ids in _probe_sents]
    _probe_sid = torch.LongTensor([new_sid])

    @torch.no_grad()
    def _probe_gap() -> float:
        """按交付态口径合成探针句，返回与参考 F0 的半音差（多句取中位数）。"""
        was_training = net_g.training
        net_g.eval()
        try:
            gaps = []
            for x, xl in _probe_batches:
                out = net_g.infer(x.to(dev), xl.to(dev),
                                  sid=_probe_sid.to(dev),
                                  noise_scale=0.0, length_scale=1.0, noise_scale_w=0.0)
                o = out[0] if isinstance(out, tuple) else out
                f0 = _f0_median(o.squeeze(0).cpu().numpy(), hps.data.sampling_rate)
                if f0 > 0 and target_f0 > 0:
                    gaps.append(abs(_semitones(f0, target_f0)))
            if not gaps or target_f0 <= 0:
                # 测不出 F0 不等于“差 0 半音”。返回一个大哨兵值，避免触发
                # “音区达标”提前收敛（静音/纯噪声模型也会走这条路径）。
                return 999.0
            return float(np.median(gaps))
        finally:
            if was_training:
                net_g.train()

    # ── 验证集 mel 重建损失（联合择优的重建项）──
    # 与训练 loss_mel 同口径（L1 均值，不含 c_mel 系数）：只用于同一 val 集
    # 不同 epoch 的**相对**比较，绝对值不与训练日志可比（无 GAN 项、切片随机）。
    val_dl = None
    if val_ds is not None:
        val_dl = DataLoader(val_ds, batch_size=min(batch_size, max(1, len(val_ds))),
                            shuffle=False, collate_fn=collate, drop_last=False)

    @torch.no_grad()
    def _val_mel() -> float | None:
        if val_dl is None:
            return None
        was_training = net_g.training
        net_g.eval()
        try:
            tot, nb = 0.0, 0
            for batch in val_dl:
                batch = {k: (v.to(dev) if torch.is_tensor(v) else v) for k, v in batch.items()}
                o, _l_len, _attn, ids_slice, _xm, _ym, _st = net_g(
                    batch["text"].long(), batch["text_len"].long(),
                    batch["spec"], batch["spec_len"].long(),
                    batch["sid"].long(),
                )
                y_slice = commons.slice_segments(
                    batch["wav"].unsqueeze(1),
                    ids_slice * hps.data.hop_length,
                    hps.train.segment_size,
                )
                spec_y = mel_mod.spectrogram_torch(
                    y_slice.squeeze(1), hps.data.filter_length, hps.data.sampling_rate,
                    hps.data.hop_length, hps.data.win_length, center=False,
                )
                mel_y = mel_mod.spec_to_mel_torch(
                    spec_y, hps.data.filter_length, hps.data.n_mel_channels,
                    hps.data.sampling_rate, hps.data.mel_fmin, hps.data.mel_fmax,
                )
                o_wave = o.squeeze(1) if o.dim() == 3 else o
                spec_o = mel_mod.spectrogram_torch(
                    o_wave, hps.data.filter_length, hps.data.sampling_rate,
                    hps.data.hop_length, hps.data.win_length, center=False,
                )
                mel_o = mel_mod.spec_to_mel_torch(
                    spec_o, hps.data.filter_length, hps.data.n_mel_channels,
                    hps.data.sampling_rate, hps.data.mel_fmin, hps.data.mel_fmax,
                )
                n = min(mel_o.shape[-1], mel_y.shape[-1])
                tot += float(torch.abs(mel_o[..., :n] - mel_y[..., :n]).mean())
                nb += 1
            return tot / nb if nb else None
        finally:
            if was_training:
                net_g.train()

    # ── 训练中可懂度探针（2026-11-21 失败成本修复）─────────────────
    # 音区探针只保证"音高对上"，拦不住"发音糊掉/说不出字"。历史上两次坏
    # 模型都训满全场才在交付态回验暴雷（11-16：36 轮后 CER 0.95；11-21：
    # 113 轮后 CER 0.79），各浪费数十分钟。这里在音区探针的同批轮次上，
    # 用当前权重合成探针句 → ASR 转写 → CER：连续两次无改善且高企即
    # **提前抛错**，把失败成本从"整场训练"压到前半场。
    # 阈值刻意远宽于交付态（0.75/两次 vs 交付 ~0.35-0.4）：torch 域与 ONNX
    # 交付态存在系统性偏差（见 build.py 交付态闭环注释），这里只拦"彻底
    # 学废"，精判仍交给交付态回验。阈值可用环境变量覆盖（误杀时放宽）。
    def _env_float(name: str, default: float) -> float:
        try:
            v = float(os.environ.get(name, ""))
            return v if v > 0 else default
        except ValueError:
            return default

    _INTEL_STUCK_CER = _env_float("MTTS_INTEL_STUCK_CER", 0.75)
    _INTEL_MIN_DELTA = _env_float("MTTS_INTEL_MIN_DELTA", 0.05)
    _INTEL_HOPELESS_CER = _env_float("MTTS_INTEL_HOPELESS_CER", 0.85)
    _intel_rec = None
    if intel_probe_ids and intel_refs:
        from . import asr as _asr_mod
        _intel_rec = _asr_mod.try_load(asr_data_dir)
        if _intel_rec is None:
            log("info", "ASR 未就绪：跳过训练中可懂度探针（交付态回验仍会兜底，"
                        "建议在引擎中心下载「语音识别」模型以便提前止损）")
    _intel_batches = [(torch.LongTensor([ids]), torch.LongTensor([len(ids)]))
                      for ids in intel_probe_ids or []]

    @torch.no_grad()
    def _intel_cer() -> float | None:
        """按探针口径（确定性采样）合成 → 16k 重采样 → ASR → CER 中位数。"""
        if _intel_rec is None or not _intel_batches:
            return None
        was_training = net_g.training
        net_g.eval()
        try:
            from .audio_io import resample as _resample
            from .util import cer as _cer_fn, norm_zh as _norm_fn
            from . import asr as _asr_mod
            cers = []
            for (x, xl), ref in zip(_intel_batches, intel_refs or []):
                out = net_g.infer(x.to(dev), xl.to(dev),
                                  sid=_probe_sid.to(dev),
                                  noise_scale=0.0, length_scale=1.0, noise_scale_w=0.0)
                o = out[0] if isinstance(out, tuple) else out
                wav = o.squeeze(0).cpu().numpy()
                if wav.size == 0:
                    cers.append(1.0)
                    continue
                wav16 = _resample(np.asarray(wav, np.float32),
                                  hps.data.sampling_rate, 16000)
                hyp = _asr_mod.clean_text(_intel_rec.transcribe(wav16))
                cers.append(_cer_fn(_norm_fn(hyp), ref))
            return float(np.median(cers)) if cers else None
        except Exception as e:  # noqa: BLE001
            # 探针自身故障不阻断训练（增强项）：记日志后跳过本轮
            log("warn", f"可懂度探针执行失败（跳过本轮）：{e}")
            return None
        finally:
            if was_training:
                net_g.train()

    intel_history: list[float] = []

    def _intel_gate(ep_now: int, gap_now: float | None) -> None:
        """可懂度止损判定（2026-11-22 修正裁定权）：只在两处有生杀权——

        1. **计划轮数结束且音区不达标**（即将进入延训）：垃圾模型延训也修
           不好构音，单次 CER ≥ HOPELESS 直接终止，不白跑延训段；
        2. **延训段内**连续两次 CER ≥ STUCK 且无改善 —— 延训方向无望，止损。

        计划预算内的训练**不做可懂度裁决**：热启动惯性下前半场 torch 域
        CER 天然高企（wr 冒烟实测 ep6→ep9 CER 0.75→1.25，旧条件在此误杀
        正常训练），与音区判据同理，预算神圣不可砍；音区达标的正常收敛
        交由交付态回验终审。
        """
        if gap_now is None or gap_now <= probe_gap_semitones:
            return  # 音区已达标 / 无音区目标：本轮将正常收敛或已达标，不裁决
        cer = _intel_cer()
        if cer is None:
            return
        intel_history.append(cer)
        log("info", f"可懂度探针：CER {cer:.2f}（torch 域口径偏乐观，"
                    f"止损裁定权仅在延训段与延训前哨；精判以交付态回验为准）")
        if ep_now == epochs:
            # 计划轮数结束且音区不达标（走到这里必然 gap > 阈值）→ 即将延训：
            # 构音糊化（CER 高企）不是轮数能修的，延训前一次裁定
            if cer >= _INTEL_HOPELESS_CER:
                raise RuntimeError(
                    f"可懂度探针：计划 {epochs} 轮结束时 CER 仍达 {cer:.2f}（≥"
                    f"{_INTEL_HOPELESS_CER:.2f}）且音区不达标 —— 发音糊化，延长训练"
                    "也难以修复，提前终止以节省时间。建议：检查语料质量（是否混入"
                    "噪声/静音句）、降低学习率或减少轮数后重试")
            return  # 未到 hopeless：允许延训，历史留作延训段的连续性判据
        if ep_now <= epochs:
            return  # 计划预算内不裁决
        # ── 延训段：连续无改善即止损 ──
        if (len(intel_history) >= 2
                and intel_history[-1] >= _INTEL_STUCK_CER
                and intel_history[-2] >= _INTEL_STUCK_CER
                and (intel_history[-2] - intel_history[-1]) < _INTEL_MIN_DELTA):
            raise RuntimeError(
                f"可懂度探针：延训段连续两次 CER 无改善且 ≥{_INTEL_STUCK_CER:.2f}"
                f"（{intel_history[-2]:.2f} → {intel_history[-1]:.2f}，"
                f"epoch {ep_now}）—— 训练方向无望，提前终止以节省时间。"
                "建议：检查语料质量、降低学习率或减少轮数后重试")

    t0 = time.time()
    losses = []
    # 只有存在有效目标 F0 时才需要“自动延长”；否则双倍轮数只是白跑。
    # 延长上限不再是写死的 ×2：默认 ×3（epochs=12 → 最多 36 轮，覆盖实测
    # 30~50 轮的下沿）；显式 max_epochs 可再放宽。
    max_epochs = epochs * 3 if target_f0 > 0 else epochs
    probe_every = max(3, epochs // 4)
    final_gap: float | None = None
    final_vmel: float | None = None
    extended = False
    ep = 0
    # best-checkpoint（联合择优）：训练震荡时防止"越练越差"还把最差状态交付出去
    # （实测 ep24 差 2.08，延长到 ep48 反而 5.92）。判据：音区达标的轮次里选
    # 验证集重建损失最小者；音区从不达标则选 val 最小；val 不可用回退纯音区。
    # 同时保存判别器状态：续训时 GAN 博弈从续训点继续，否则 D 从头初始化要
    # 重新追上 G，续训初期波动明显更大。
    best = {"gap": None, "vmel": None, "ep": 0, "state": None, "d_state": None}

    def _tier(gap: float | None) -> int:
        """音区分层：达标（≤probe_gap_semitones 半音）=0，未达标/测不出/无目标 =1。

        达标线不再写死 2.5 半音（人耳可辨），默认 1.0；调用方可按档位收紧。
        """
        if gap is None or target_f0 <= 0:
            return 1
        return 0 if gap <= probe_gap_semitones else 1

    def _is_better(gap: float | None, vmel: float | None) -> bool:
        """联合择优判据（返回 True 表示当前轮次优于 best）。"""
        if best["state"] is None:
            return True
        if vmel is None and best["vmel"] is None:
            # val 全程不可用：回退旧口径（纯 gap）
            return gap is not None and (best["gap"] is None or gap < best["gap"])
        if _tier(gap) != _tier(best["gap"]):
            return _tier(gap) < _tier(best["gap"])
        if vmel is not None and best["vmel"] is not None:
            return vmel < best["vmel"]
        if vmel is not None and best["vmel"] is None:
            return True
        if vmel is None and best["vmel"] is not None:
            return False
        return (gap is not None and best["gap"] is not None and gap < best["gap"])
    while ep < max_epochs:
        ep += 1
        run = 0.0
        nb = 0
        # 分项累计：只用于日志。
        # 排查"音色不符"时必须看到各损失项的占比与梯度量级，而不是只有一个总 loss
        # —— 上一轮定位「KL 占 99.98%、解码器只拿到 0.03% 梯度」正是靠这组数据。
        acc = {"mel": 0.0, "kl": 0.0, "dur": 0.0, "gen": 0.0, "fm": 0.0, "grad": 0.0}
        net_g.train()
        if net_d is not None:
            net_d.train()
        if freeze_dp:
            # net_g.train() 会把子模块递归切回 train；dp 参数已冻结，
            # 这里保持 eval 只为关掉 SDP 的 dropout，让 dur 日志稳定可比
            net_g.dp.eval()
        for batch in dl:
            batch = {k: (v.to(dev) if torch.is_tensor(v) else v) for k, v in batch.items()}
            # SynthesizerTrn.forward 的真实签名（vendor/vits_chinese/models.py:459-497）：
            #   forward(x, x_lengths, y, y_lengths, sid)
            #   -> o, l_length, attn, ids_slice, x_mask, y_mask,
            #      (z, z_p, m_p, logs_p, m_q, logs_q)
            # ⚠️ 是 7 个返回值，不是 8 个（踩过：按 8 个解包直接 ValueError）。
            # ⚠️ 第 3 个参数 y 必须是**线性谱**（[B, n_fft//2+1, T]），不是波形。
            # 传波形会报 "weight of size [192,513,1] expected input to have 513 channels"。
            o, l_length, attn, ids_slice, x_mask, y_mask, (z, z_p, m_p, logs_p, m_q, logs_q) = net_g(
                batch["text"].long(), batch["text_len"].long(),
                batch["spec"], batch["spec_len"].long(),
                batch["sid"].long(),
            )
            # 切片后的真实波形，用来算 mel 重建损失
            # ⚠️ ids_slice 是**帧**索引，slice_segments 要**采样点**索引
            #    （VITS 原文：slice_segments(y, ids_slice * hop_length, segment_size)）
            #    漏乘 hop_length 会把 32 帧当成 32 个采样点，随后的 padding 直接越界。
            y_slice = commons.slice_segments(
                batch["wav"].unsqueeze(1),
                ids_slice * hps.data.hop_length,
                hps.train.segment_size,
            )
            spec_y = mel_mod.spectrogram_torch(
                y_slice.squeeze(1), hps.data.filter_length, hps.data.sampling_rate,
                hps.data.hop_length, hps.data.win_length, center=False,
            )
            mel_y = mel_mod.spec_to_mel_torch(
                spec_y, hps.data.filter_length, hps.data.n_mel_channels,
                hps.data.sampling_rate, hps.data.mel_fmin, hps.data.mel_fmax,
            )
            # o 是解码器输出（时间域），其 mel 与目标 mel 的 L1
            if o.dim() == 3:
                o_wave = o.squeeze(1)
            else:
                o_wave = o
            spec_o = mel_mod.spectrogram_torch(
                o_wave, hps.data.filter_length, hps.data.sampling_rate,
                hps.data.hop_length, hps.data.win_length, center=False,
            )
            mel_o = mel_mod.spec_to_mel_torch(
                spec_o, hps.data.filter_length, hps.data.n_mel_channels,
                hps.data.sampling_rate, hps.data.mel_fmin, hps.data.mel_fmax,
            )
            n = min(mel_o.shape[-1], mel_y.shape[-1])
            loss_mel = torch.abs(mel_o[..., :n] - mel_y[..., :n]).mean() * hps.train.c_mel
            # 时长损失：让 dp 学会目标音色的语速
            loss_dur = torch.sum(l_length.float())
            # ⚠️ 关键修复：KL 曾被硬性清零（×0.0）—— 推理时音高来自先验通路
            # （flow/dp/dec 均以说话人嵌入 g 为条件），KL 是训练该通路对齐目标
            # 音色的唯一梯度来源；清零后 emb_g 新行学不到音区，合成 F0 钉在
            # 热启动说话人附近（实测 40 epochs 仍差 6.7 半音）。
            # 且不能用官方 VITS 的截断代理式 Σ(logs_q−logs_p)：它**缺均值对齐项
            # 且无下界**，小数据微调被"先验变宽"无限制利用（实测 6 个 epoch
            # loss 从 -3k 冲到 -64 万）。这里用对角高斯闭式真 KL —— 均值对齐
            # 正是音区/韵律学习的关键；logs 钳制防 exp 溢出，y_mask 掩掉 padding。
            _lp = torch.clamp(logs_p, -8.0, 8.0)
            _lq = torch.clamp(logs_q, -8.0, 8.0)
            kl_elem = (
                _lp - _lq
                + 0.5 * (torch.exp(2 * _lq) + (m_q - m_p) ** 2) * torch.exp(-2 * _lp)
                - 0.5
            )
            # 个别帧的均差×窄先验会把元素推到 1e6 级、主导整个 batch —— 限幅保梯度方向
            kl_elem = torch.clamp(kl_elem, max=100.0)
            # ⚠️ 关键修复：必须按「遮蔽元素数」归一化。
            # 旧实现是裸 `torch.sum(kl_elem * y_mask)`（= B×H×T 全量求和），
            # 与同样是均值尺度的 mel 项差了 3~4 个数量级。实测同一批数据：
            #   loss_mel≈40，loss_kl≈1.7e5（占比 99.98%），KL 梯度是 mel 的 3369 倍。
            # 后果：整个优化方向由 KL 主导（只训 enc_q/emb_g），而决定**音色**的
            # 解码器 dec 只拿到 0.03% 的梯度，再叠加固定裁剪到 1.0，等于完全学不动
            # —— 这正是「音区勉强对上、音色与目标完全不符、听感发闷发抖」的根因。
            # 上游 `losses.kl_loss` 的写法是 `sum(kl * z_mask) / sum(z_mask)`，
            # 这里与其对齐（同样以 y_mask 的帧数做分母）。
            loss_kl = torch.sum(kl_elem * y_mask) / (y_mask.sum() + 1e-6) * c_kl
            loss = loss_mel + loss_dur * DUR_LOSS_WEIGHT + loss_kl

            # ── 判别器步骤：真实切片 vs 生成切片（生成侧 detach，不污染 dec 梯度）──
            # 切片形状对齐上游 train.py：y_real/y_gen 均为 [B, 1, segment_size]。
            if net_d is not None:
                y_real = y_slice
                y_gen_det = o.detach() if o.dim() == 3 else o.detach().unsqueeze(1)
                d_r, d_g, _, _ = net_d(y_real, y_gen_det)
                loss_disc, _, _ = losses_mod.discriminator_loss(d_r, d_g)
                opt_d.zero_grad()
                loss_disc.backward()
                opt_d.step()
                # ── 生成器步骤：对抗 + 特征匹配（本次前向带梯度，回传到 dec）──
                d_r, d_g, fmap_r, fmap_g = net_d(y_real, o)
                loss_fm = losses_mod.feature_loss(fmap_r, fmap_g)
                loss_gen, _ = losses_mod.generator_loss(d_g)
                loss = loss + loss_gen + loss_fm

            opt.zero_grad()
            loss.backward()
            # 记录裁剪前的总梯度范数：它是"解码器是否真的被更新"的直接证据
            grad_norm = torch.nn.utils.clip_grad_norm_(trainable, GRAD_CLIP_NORM)
            opt.step()
            run += float(loss.item())
            nb += 1
            acc["mel"] += float(loss_mel.item())
            acc["kl"] += float(loss_kl.item())
            acc["dur"] += float(loss_dur.item())
            acc["grad"] += float(grad_norm)
            if net_d is not None:
                acc["gen"] += float(loss_gen.item())
                acc["fm"] += float(loss_fm.item())
        denom = max(1, nb)
        avg = run / denom
        metrics = {k: round(v / denom, 4) for k, v in acc.items()}
        losses.append(round(avg, 4))
        progress(ep, max_epochs,
                 f"微调 epoch {ep}/{max_epochs}（目标 {epochs}，音区达标即止）  loss={avg:.4f}")
        # 结构化指标随日志一起落盘（`metrics` 字段），供「构建日志」页筛选与对比
        log("info",
            f"epoch {ep}/{max_epochs}  loss={avg:.4f}"
            f"（mel {metrics['mel']:.2f} / kl {metrics['kl']:.2f} / dur {metrics['dur']:.3f}"
            f" / gan {metrics['gen']:.3f}+fm {metrics['fm']:.3f} / grad {metrics['grad']:.1f}）"
            f"  用时 {time.time()-t0:.0f}s",
            metrics=metrics)
        # 探针 + 验证集评估（epoch 边界）：达标提前收敛；到目标轮数仍不达标
        # 则自动延长一次（用轮数补数据）。
        if (ep % probe_every == 0 or ep == epochs) and (target_f0 > 0 or val_ds is not None):
            final_gap = _probe_gap() if target_f0 > 0 else None
            final_vmel = _val_mel()
            _parts = []
            if final_gap is not None:
                _parts.append(f"音区差 {final_gap:.2f} 半音（参考 {target_f0:.0f}Hz）")
            if final_vmel is not None:
                _parts.append(f"val mel L1 {final_vmel:.3f}")
            log("info", "探针评估：" + "；".join(_parts) if _parts else "探针评估：无可用指标")
            if _is_better(final_gap, final_vmel):
                best = {
                    "gap": final_gap, "vmel": final_vmel, "ep": ep,
                    "state": {k: v.detach().cpu().clone()
                              for k, v in net_g.state_dict().items()},
                    "d_state": ({k: v.detach().cpu().clone()
                                 for k, v in net_d.state_dict().items()}
                                if net_d is not None else None),
                }
        # 可懂度止损（2026-11-22 修正执行时机）：放在音区评估**之后**，且只在
        # 「计划轮数结束且音区不达标（即将延训）」或「延训段」才有裁定权——
        # 计划预算内的训练不做可懂度裁决：热启动惯性下前半场 torch 域 CER
        # 天然高企（wr 冒烟实测 ep6→ep9 CER 0.75→1.25，旧条件在此误杀正常
        # 训练），与音区判据同理，预算神圣不可砍；音区达标的正常收敛交由
        # 交付态回验终审。
        if _intel_rec is not None and (ep % probe_every == 0 or ep == epochs):
            _intel_gate(ep, final_gap)
        # 音区达标即止（2026-11-22 修复）：提前收敛只在**计划轮数跑满后**允许。
        # 音区有热启动惯性——wr 实测：热启动 sid=147 与目标音区仅差 0.77 半音，
        # 第 6 轮探针即"达标"提前收敛，而 KL 还在 22.5（收敛水平 ≈8.5）、
        # 交付态相似度 z=-0.21（随机水平）——产出音色 ≈ 热启动说话人，与
        # 目标毫无关系（用户实测"完全不是一个音色"）。自适应预算（epochs）
        # 是为**音色**定的训练量：音区判据只用于延长训练（不达标时），
        # 不允许把预算砍掉。语料余弦实测 0.981 ≈ 同人自相似 0.988，
        # 语料没问题，问题全在训练量被提前终止。
        if (ep >= epochs and final_gap is not None
                and final_gap <= probe_gap_semitones):
            log("info", f"音区达标（差 {final_gap:.2f} 半音 ≤ {probe_gap_semitones}），"
                        f"计划轮数已满，epoch {ep} 收敛")
            break
        if ep == epochs and not extended and target_f0 > 0:
            extended = True
            log("warn", f"{epochs} 轮后音区缺口仍有 {final_gap:.2f} 半音："
                        f"自动延长训练到 {max_epochs} 轮（数据少时用轮数补）")
        elif (target_f0 > 0 and extended and ep > epochs and final_gap is not None
              and best["gap"] is not None and final_gap > best["gap"] + 1.0):
            log("warn", f"延长训练后探针劣化（{final_gap:.2f} vs 最优 "
                        f"{best['gap']:.2f}）：早停，恢复最优权重")
            break

    # 恢复联合最优权重再落盘（best-checkpoint 早停保护）：G 之外连同判别器
    # 一起恢复，保证落盘 ckpt 里 G 与 D 来自同一轮次（续训的 GAN 状态一致）。
    if best["state"] is not None and best["ep"] != ep:
        net_g.load_state_dict({k: v.to(dev) for k, v in best["state"].items()})
        if net_d is not None and best.get("d_state") is not None:
            net_d.load_state_dict({k: v.to(dev) for k, v in best["d_state"].items()})
        final_gap = best["gap"] if best["gap"] is not None else final_gap
        final_vmel = best.get("vmel", final_vmel)
        _b = (f"epoch {best['ep']}，"
              + (f"音区差 {best['gap']:.2f} 半音" if best["gap"] is not None else "无音区探针")
              + (f"，val mel {best['vmel']:.3f}" if best.get("vmel") is not None else ""))
        log("info", f"已恢复联合最优权重（{_b}）")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    g_path = out / f"G_{Path(g_pth).stem}_ft.pth"
    _ckpt = {"model": net_g.state_dict(), "iteration": ep, "learning_rate": lr}
    if net_d is not None:
        # 判别器随 best 一并落盘：续训时恢复，避免 D 从头初始化重新追 G
        _ckpt["discriminator"] = net_d.state_dict()
    torch.save(_ckpt, str(g_path))
    log("info", f"微调权重已保存：{g_path}（实际 {ep} 轮"
                + ("，含判别器状态" if net_d is not None else "") + "）")
    # 训练结束释放显存缓存，给后续 ONNX 验收（GPU）让路（2026-12-11 P0）
    try:
        if str(dev).startswith("cuda") and torch.cuda.is_available():
            torch.cuda.empty_cache()
            log("info", "已释放训练显存缓存（torch.cuda.empty_cache）")
    except Exception:  # noqa: BLE001
        pass
    return {
        "g_pth": str(g_path),
        "n_speakers": n_new,
        "new_sid": new_sid,
        "epochs": ep,
        "gap_semitones": final_gap,
        "val_mel": final_vmel,
        "val_size": (len(val_ds) if val_ds else 0),
        "best_epoch": best["ep"] if best["state"] is not None else None,
        "probe_sentences": len(_probe_sents),
        "extended": extended,
        "losses": losses,
        "use_gan": bool(use_gan),
        "dur_weight": DUR_LOSS_WEIGHT,
        "device": dev,
        "seconds": round(time.time() - t0, 1),
        "samples": len(ds),
    }

def export_full_onnx(
    g_pth: str | Path,
    base_dir: str | Path,
    vendor_dir: str | Path,
    out_onnx: str | Path,
    *,
    n_speakers: int,
    speaker_id: int | None = None,
    opset: int = 13,
    noise_scale: float | None = None,
    noise_scale_w: float | None = None,
    length_scale: float | None = None,
    vocab_size: int | None = None,
) -> dict:
    """把**完整微调权重**（dec/dp/flow 全在内）导出成 sherpa-onnx 可加载的 ONNX。

    区别于 `vits.py::VitsModel.bake`（只替换 emb_g 一行）：
    bake 能保证契约不变，但**音色改善几乎为零**，因为音高/音质由 dec/dp/flow 决定。
    本函数才是让"微调"真正生效的出口。

    `noise_scale` / `noise_scale_w` / `length_scale`：按目标音色标定的交付态
    采样参数（build.calibrate_synth_params 产出），写入 ONNX metadata
    `mtts_noise_scale` 等键；组包器优先采用，缺省回退 sherpa 通用缺省。
    不再让包内参数恒为底模缺省 0.667/0.8/1.0。

    ## torch 2.9 的两个坑（已处理）

    1. 默认走 `torch.export`（dynamo），会在 `transforms.rational_quadratic_spline`
       的 `torch.min/max` 分支上失败 → 显式 `dynamo=False` 走 TorchScript；
    2. 需要 `onnxscript` 包（新导出器的依赖）。
    """
    vendor = Path(vendor_dir)
    _import_vendor(vendor)

    import onnx
    import torch

    import models
    import utils
    from text.symbols import symbols

    # 词表来源：与 finetune() 同规则 —— 重建底座由调用方显式传入
    # （mtts_reconstruct.json 侧车），aishell3 系底模缺省走 vendor text.symbols。
    vocab = len(symbols) if vocab_size is None else int(vocab_size)

    base = Path(base_dir)
    cfg = base / "config.json"
    if not cfg.is_file():
        cfg = vendor / "aishell3" / "config.json"
    hps = utils.get_hparams_from_file(str(cfg))

    # 这里加载的就是调用方指定的 g_pth（闭环续训时已是最新微调权重）
    ck = torch.load(str(g_pth), map_location="cpu", weights_only=False)
    sd = ck.get("model", ck)
    contract = _checkpoint_contract(hps, sd, vocab_size=vocab)
    rows = int(contract["n_speakers_in_ckpt"])
    n = int(n_speakers)
    if rows != n:
        raise RuntimeError(
            f"导出说话人数 {n} ≠ 微调权重 emb_g 行数 {rows}："
            "导出会丢行或保留随机行，手机端音色必然错位/失真"
        )
    # ⚠️ 必须显式记录本次训练的实际 sid。旧实现写死 `n_speakers-1`：
    # 当底模 ONNX metadata 的说话人数少于 checkpoint 行数时，训练的是
    # new_sid（如 172），metadata 却指向 174 —— 本地复验用 172（正常），
    # 手机按 174 播放一个从未训练过的底模音色，表现为“音色完全偏离”。
    sid_val = int(speaker_id if speaker_id is not None else n - 1)
    if not 0 <= sid_val < n:
        raise ValueError(f"speaker_id={sid_val} 越界（合法范围 0..{n - 1}）")

    net = models.SynthesizerTrn(
        vocab,
        hps.data.filter_length // 2 + 1,
        hps.train.segment_size // hps.data.hop_length,
        n_speakers=n,
        **hps.model,
    ).eval()
    _load_state_dict(net, sd, context=f"ONNX 导出（{Path(g_pth).name}）")
    log("info", f"导出前权重契约通过：{n} 说话人，本次 sid={sid_val}")

    class _Wrap(torch.nn.Module):
        def __init__(self, m):
            super().__init__()
            self.m = m

        def forward(self, x, x_lengths, noise_scale, length_scale, noise_scale_w, sid):
            return self.m.infer(
                x=x, x_lengths=x_lengths, sid=sid,
                noise_scale=noise_scale, length_scale=length_scale,
                noise_scale_w=noise_scale_w, max_len=None,
            )[0]

    m = _Wrap(net)
    x = torch.randint(0, 100, (1, 50), dtype=torch.int64)
    xl = torch.tensor([50], dtype=torch.int64)
    ns = torch.tensor([1.0])
    ls = torch.tensor([1.0])
    nw = torch.tensor([1.0])
    sid = torch.tensor([sid_val], dtype=torch.int64)

    out = Path(out_onnx)
    out.parent.mkdir(parents=True, exist_ok=True)
    torch.onnx.export(
        m, (x, xl, ns, ls, nw, sid), str(out), opset_version=opset,
        input_names=["x", "x_length", "noise_scale", "length_scale", "noise_scale_w", "sid"],
        output_names=["y"],
        dynamic_axes={"x": {0: "N", 1: "L"}, "x_length": {0: "N"}, "y": {0: "N", 2: "L"}},
        do_constant_folding=True, dynamo=False,
    )

    mo = onnx.load(str(out))
    # 组包器据此自动填 speakerId。必须写**实际训练行** sid_val，不能写
    # n_speakers-1（见本函数上方注释）。
    meta = build_export_metadata(
        n_speakers=n,
        speaker_id=sid_val,
        sample_rate=int(hps.data.sampling_rate),
        add_blank=bool(hps.data.add_blank),
        noise_scale=noise_scale,
        noise_scale_w=noise_scale_w,
        length_scale=length_scale,
    )
    for k, v in meta.items():
        e = mo.metadata_props.add()
        e.key = k
        e.value = str(v)
    onnx.save(mo, str(out))
    # model_out 里的 config.json 是底模原文件复制来的（n_speakers 仍是 174）。
    # 它不参与 sherpa 推理，但会被组包器原样打进 zip；下次把它当底模复用时会
    # 触发“config 与 checkpoint 说话人数不一致”。这里同步成交付态。
    _sync_config_json(
        base, out.parent,
        n_speakers=n,
        sample_rate=int(hps.data.sampling_rate),
        add_blank=bool(hps.data.add_blank),
    )
    return {"onnx": str(out), "bytes": out.stat().st_size, "meta": meta}


def _sync_config_json(
    base: Path,
    out_dir: Path,
    *,
    n_speakers: int,
    sample_rate: int,
    add_blank: bool,
) -> None:
    """把导出目录的 config.json 同步为交付态（保留其余超参数）。"""
    src = Path(base) / "config.json"
    if not src.is_file():
        return
    dst = Path(out_dir) / "config.json"
    if not dst.is_file():
        return
    try:
        cfg = json.loads(dst.read_text(encoding="utf-8"))
        data = cfg.setdefault("data", {})
        data["n_speakers"] = int(n_speakers)
        data["sampling_rate"] = int(sample_rate)
        data["add_blank"] = bool(add_blank)
        tmp = dst.with_name(dst.name + ".tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, dst)
    except Exception as e:  # noqa: BLE001 - 只是元数据一致性，不该阻断导出
        log("warn", f"同步 config.json 失败（不影响 ONNX 推理）：{e}")
