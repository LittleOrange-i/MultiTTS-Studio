#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MeloTTS 中文底模微调：让 ZH 女声真正变成目标音色。

## 为什么要有这个模块（与 finetune.py 的关系）

底模换成 melo（sherpa 官方 vits-melo-tts-zh_en / myshell MeloTTS-Chinese
checkpoint）后，现有 finetune.py 无法使用：
1. melo 的模型结构不同（TextEncoder7 带 tone/language embedding、flow 是
   transformer 耦合层、dp+sdp 双时长器）；
2. myshell checkpoint 只有 G 权重、无 discriminator；
3. 音素序列多一个 tones 声调维度，filelist/训练/导出全部要带声调。

本模块自持训练与导出，全程 torch 域（checkpoint → 微调 → torch 导出 ONNX），
交付形态与端侧 sherpa 同 schema（7 输入 / tones / bert 零旁路 / lang 常量 3）。
模型定义直接 vendor 官方代码（engine/vendor/melo/），checkpoint 键位零偏差。

## 防自训底模覆辙的三条铁律（教训来自 multitts 自训审计）

1. **KL 不许清零/不许去 z_p**：melo 官方 kl_loss 天然含 z_p（flow 梯度来源），
   直接用 vendor melo.losses.kl_loss；
2. **探针与交付同源**：训练内探针用交付参数合成，F0 与 ASR CER 双指标，
   CER 连续越线熔断（发音糊化止损）；
3. **解码器不许被练哑**：enc_p/dp/sdp/enc_q 冻结，只动 emb_g 新行 + flow/dec，
   学习率小（默认 1e-4），GAN 开（判别器随机初始化随 D 链保存）。
"""
from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import torch  # 训练/导出全程依赖；_ExportWrap 等模块级类定义需要

# 训练超参（对齐 myshell 官方 configs/config.json 的 train/data 段）
SR = 44100
N_FFT, HOP, WIN = 2048, 512, 2048
N_MEL = 128
SEGMENT = 16384
C_MEL = 45.0
C_KL = 1.0
C_MRSTFT = 2.0    # 多分辨率 STFT 损失权重（仅 noGAN 路线参与，P1 复审）
BETAS = (0.8, 0.99)
EPS = 1e-9
LANG_ID = 3            # ZH_MIX_EN（与 sherpa 官方图 lang 常量一致）
DEFAULT_LR = 1e-4
DEFAULT_EPOCHS = 40


def _env_flag(name: str, default: str) -> bool:
    v = str(__import__("os").environ.get(name, default)).strip().lower()
    return v not in ("0", "false", "off", "no", "disabled")


def _env_float(name: str, default: float) -> float:
    try:
        return float(__import__("os").environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _plateau(vals: list[float], *, lower_is_better: bool, eps: float,
             need: int = 3) -> bool:
    """最近 need 个探针点是否已无实质改善（早停用，避免音色仍在上升时停训）。

    - `lower_is_better=False`（如 spk_cos，越大越好）：最近两个点相对此前
      最佳值的提升都不超过 eps；
    - `lower_is_better=True`（如 score / val_mel，越小越好）：最近两个点
      相对此前最佳值的下降都不超过 eps。

    要求连续两次不改善，滤掉单点探针抖动；点数不足直接返回 False（宁可不早停）。
    """
    if len(vals) < need:
        return False
    for idx in (-1, -2):
        cur = float(vals[idx])
        prev = vals[:idx]
        if not prev:
            return False
        best_prev = min(prev) if lower_is_better else max(prev)
        gain = (best_prev - cur) if lower_is_better else (cur - best_prev)
        if gain > eps:
            return False
    return True


def inference_sdp_ratio() -> float:
    """推理/导出用的 sdp_ratio（P1 复审）。

    旧实现探针与 `_ExportWrap` 一律写死 `sdp_ratio=0.0`：melo 的时长公式是
    `logw = sdp(...) * sdp_ratio + dp(...) * (1 - sdp_ratio)`，而
    `noise_scale_w` **只**喂给 sdp 分支 —— sdp_ratio=0 时 noiseScaleW 输入
    变成死输入，交付配置里的 0.8/0.9 完全不生效，每句时长都由确定性 dp
    决定，听感死板机械（重音拖长、停顿弹性全无）。

    端侧 sherpa 官方 melo 图内嵌 sdp_ratio≈0.2，这里默认恢复 0.2；可用
    环境变量 MTTS_MELO_SDP_RATIO 调整（0 = 回到旧行为）。
    """
    return max(0.0, min(1.0, _env_float("MTTS_MELO_SDP_RATIO", 0.2)))


def train_note(use_gan: bool, d_pth: str | Path | None = None,
               *, sdp_ratio: float | None = None) -> str:
    """训练口径说明（P2-6）。

    旧实现是常量且写死「GAN=MPD 随机初始化」：`use_gan=False`（本项目 melo
    默认）时日志仍在说 GAN，`D.pth` 成功加载时也不是随机初始化 —— 用户看
    日志无法判断这次到底训了什么。改为按实际开关生成。
    """
    if use_gan:
        gan = ("GAN=MPD（官方 D.pth 初始化）"
               if d_pth and Path(d_pth).is_file()
               else "GAN=MPD（随机初始化）")
    else:
        gan = "无 GAN（noGAN，抑制小语料高频沙声）"
    sdp = inference_sdp_ratio() if sdp_ratio is None else float(sdp_ratio)
    return ("melo 微调口径：44100Hz / 线性谱(2048/512/2048) / segment 16384 / "
            f"lang=3(ZH_MIX_EN) / bert 零旁路 / sdp_ratio={sdp:.2f} / "
            f"{gan}")


def _log(msg, **kw):
    print(json.dumps({"type": "log", "level": "info", "message": msg, **kw},
                     ensure_ascii=False), flush=True)


def _warn(msg):
    print(json.dumps({"type": "log", "level": "warn", "message": msg},
                     ensure_ascii=False), flush=True)


def _semitones(f1: float, f2: float) -> float:
    return 12.0 * math.log2(max(f1, 1e-6) / max(f2, 1e-6))


def _source_speaker_row(config_path: str | Path, n_rows: int) -> tuple[int, str]:
    """新说话人初始化的源行（P2-1）：`spk2id['ZH']` → 首个 spk2id → 1。

    旧实现写死 `src=1`。单语种 melo 的 ZH 恰好是 1，所以「看起来对」；
    多说话人 melo（ZH 可能是 0/3/…）会把别的语言音色当初始化，微调起点
    就错了。返回 (行号, 来源说明)，行号越界时回退 0 并告警。
    """
    src, origin = 1, "缺省 ZH=1"
    try:
        cfg = json.loads(Path(config_path).read_text(encoding="utf-8"))
        spk2id = (cfg.get("data") or {}).get("spk2id") or {}
        if isinstance(spk2id, dict) and spk2id:
            key = "ZH" if "ZH" in spk2id else next(iter(spk2id))
            src = int(spk2id[key])
            origin = f"spk2id[{key}]"
    except Exception as e:  # noqa: BLE001 —— 配置异常时退回 1，不阻断
        _warn(f"读取 spk2id 失败（新说话人起点回退 1）：{e}")
    if not 0 <= src < n_rows:
        _warn(f"spk2id 指向的行 {src} 超出说话人表 0..{n_rows - 1}，"
              "回退 0 行（未训练行风险，请检查底模 config）")
        src = 0
    return src, origin


def _set_train_mode(net, freeze_dp: bool, train_sdp: bool = False) -> None:
    """切训练模式，但冻结模块保持 eval（P2-3）。

    `net.train()` 会递归打开**所有**子模块的 dropout，包括已冻结的
    enc_p / enc_q。冻结参数不再更新，但 dropout 仍在随机丢特征 ——
    文本编码器输出的均值/方差带噪，小语料下 KL 与重建损失都被扰动，
    表现为音色抖动。冻结模块必须保持 eval。

    P1 复审：`train_sdp=True` 时 sdp 参与训练（train 模式，含 dropout）——
    sdp 分支是推理时长随机性的来源（见 inference_sdp_ratio），冻结它会让
    新音色的停顿/重音分布停留在底模 ZH 女声上。
    """
    net.train()
    net.enc_p.eval()
    net.enc_q.eval()
    if not train_sdp:
        net.sdp.eval()
    if freeze_dp:
        net.dp.eval()


def _mrstft_loss(y: "torch.Tensor", y_hat: "torch.Tensor",
                 cut_hz: float) -> "torch.Tensor":
    """多分辨率 STFT 幅度/对数幅度 L1（HiFi-GAN 论文外的通用补强项）。

    三组 (FFT, hop) 覆盖 64 Hz~（帧分辨率）到全带的谱结构；`cut_hz > 0` 时
    线性频轴上高于截止的频点不参与损失（与 mel 掩蔽同口径：空白高频不造
    监督，避免逼声码器在无信息带「编」能量）。y / y_hat 形状 [B, T]。
    """
    total = None
    for n_fft, hop in ((512, 128), (1024, 256), (2048, 512)):
        win = torch.hann_window(n_fft, device=y.device)
        Y = torch.stft(y, n_fft=n_fft, hop_length=hop, win_length=n_fft,
                       window=win, return_complex=True, center=True).abs()
        Yh = torch.stft(y_hat, n_fft=n_fft, hop_length=hop, win_length=n_fft,
                        window=win, return_complex=True, center=True).abs()
        if cut_hz and cut_hz > 0:
            freqs = torch.fft.rfftfreq(n_fft, 1.0 / SR).to(y.device)
            m = (freqs <= cut_hz).float()[None, :, None]
            Y = Y * m
            Yh = Yh * m
        part = (torch.nn.functional.l1_loss(Y, Yh)
                + torch.nn.functional.l1_loss(torch.log(Y + 1e-7),
                                              torch.log(Yh + 1e-7)))
        total = part if total is None else total + part
    return total / 3.0


def _content_band_cut(w: np.ndarray, sr: int, orig_sr: int) -> float | None:
    """语料**有效带宽**的实测截止频率（P1 复审·沙沙/崩字根因修复）。

    容器采样率不可信：22.05k 源转码成 44.1k mp3 后 `sf.info` 仍报 44100，
    旧的 `orig_sr` 判定因此漏触发（uuu 实测：容器 44.1k、内容 11–16 kHz
    能量仅 0.018%，掩蔽没跑，vocoder 在空白高频外推 → 沙沙 + 发音崩）。

    - 容器 < 32 kHz：按容器奈奎斯特 − 400 Hz 判（无歧义）；
    - 容器 ≥ 32 kHz：全带 FFT 实测 **11–16 kHz 能量占比**，< 0.1% 判为
      「内容带宽 ≤ 11 kHz」→ 按 cutoff=10500 掩蔽（与 sources._log_slice_quality
      的诊断口径一致，那次实测 0.0180% 远低于阈值）。
    """
    if sr < 32000:
        return None if orig_sr <= 0 or orig_sr >= 40000 else float(
            min(10500.0, orig_sr / 2.0 - 400.0))
    x = np.asarray(w, np.float32).reshape(-1)
    if x.size < sr * 2:  # <2s：测不出稳定谱形，保守不掩蔽
        return None
    spec = np.abs(np.fft.rfft(x * np.hanning(x.size))) ** 2
    freqs = np.fft.rfftfreq(x.size, 1.0 / sr)
    total = float(spec.sum()) + 1e-18
    hf = float(spec[(freqs >= 11000.0) & (freqs < 16000.0)].sum()) / total
    return 10500.0 if hf < 0.001 else None


def _expand_long_clip(w: np.ndarray, text: str, *, sr: int = SR,
                      max_s: float = 11.0, min_s: float = 1.2,
                      asr=None, asr_mod=None) -> list[tuple[str, np.ndarray]]:
    """>max_s 的语料切成 8–10 s 段，并逐段 ASR 重新对齐文本（P1 规格）。

    返回 [(text, wav)]；无法切分 / ASR 未就绪 / 转写为空时返回 []（调用方
    按「跳过」计数）。不能拿原文本硬切：音素序列会比音频长，训练直接错位。
    """
    if len(w) / max(1, sr) <= max_s:
        return [(text, w)]
    from mtts_engine.audio_io import resample, _split_long_clip
    chunks = _split_long_clip(w, sr, max_s=min(10.0, max_s), min_s=min_s)
    if len(chunks) <= 1:
        return []
    out: list[tuple[str, np.ndarray]] = []
    for ch in chunks:
        ch_text = ""
        if asr is not None and asr_mod is not None:
            try:
                ch_text = asr_mod.clean_text(asr.transcribe(resample(ch, sr, 16000)))
            except Exception:  # noqa: BLE001 —— 单段失败只丢该段
                ch_text = ""
        if ch_text.strip():
            out.append((ch_text, ch))
    return out


def _build_net(config_path: Path, n_vocab: int) -> "object":
    """按 myshell 官方 config 装配 SynthesizerTrn（vendor 官方定义，零改写）。"""
    import torch  # noqa: F401 —— 调用方域内已导入，这里保持惰性风格统一
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "vendor"))
    from melo.models import SynthesizerTrn

    cfg = json.loads(Path(config_path).read_text(encoding="utf-8"))
    m = cfg["model"]
    return SynthesizerTrn(
        n_vocab=n_vocab,
        spec_channels=cfg["data"]["filter_length"] // 2 + 1,
        segment_size=cfg["train"]["segment_size"] // cfg["data"]["hop_length"],
        inter_channels=m["inter_channels"], hidden_channels=m["hidden_channels"],
        filter_channels=m["filter_channels"], n_heads=m["n_heads"],
        n_layers=m["n_layers"], kernel_size=m["kernel_size"],
        p_dropout=m["p_dropout"], resblock=m["resblock"],
        resblock_kernel_sizes=m["resblock_kernel_sizes"],
        resblock_dilation_sizes=m["resblock_dilation_sizes"],
        upsample_rates=m["upsample_rates"],
        upsample_initial_channel=m["upsample_initial_channel"],
        upsample_kernel_sizes=m["upsample_kernel_sizes"],
        n_speakers=cfg["data"]["n_speakers"], gin_channels=m["gin_channels"],
        n_layers_trans_flow=m.get("n_layers_trans_flow", 6),
        num_languages=cfg.get("num_languages"), num_tones=cfg.get("num_tones"))


def _load_checkpoint_sd(checkpoint: str | Path):
    import torch
    ck = torch.load(str(checkpoint), map_location="cpu", weights_only=False)
    return ck.get("model", ck)


def melo_finetune(
    corpus_wavs: list[str | Path],
    corpus_texts: list[str],
    base_model_dir: str | Path,
    checkpoint: str | Path,
    config_path: str | Path,
    out_dir: str | Path,
    *,
    new_sid: int = 256,
    epochs: int = DEFAULT_EPOCHS,
    batch_size: int = 2,
    lr: float = DEFAULT_LR,
    target_f0: float = 0.0,
    asr_data_dir: str | Path | None = None,
    min_s: float = 1.2,
    max_s: float = 11.0,
    device: str = "auto",
    freeze_dp: bool = False,
    use_gan: bool = False,
    d_pth: str | Path | None = None,
    probe_texts: list[str] | None = None,
    target_ltas=None,
    probe_params: dict | None = None,
    train_sdp: bool | None = None,
    resume_g_pth: str | Path | None = None,
    freeze_emb: bool = False,
    speaker_loss_weight: float | None = None,
    early_stop_min_spk: float | None = None,
    sdp_ratio: float | None = None,
    bake_length_scale: float | None = None,
) -> dict:
    """微调 melo ZH 底模（checkpoint 的 G 权重）→ 新说话人行。

    `probe_params`（P1-11）：训练内探针的采样参数，应由调用方用
    `calibrate_synth_params` 先做一次**训练前估计**（target F0 vs 底模
    F0 分布），与交付参数同源；旧实现写死 0.667/0.8/1.0，探针节奏
    ≠ 手机节奏。ls 在 P1-6 后恒 1.0。

    `speaker_loss_weight`：可微音色代理损失（log-mel 包络均值/标准差余弦）
    权重；仅在语料里带真声切片（`corpus/reference/`）时生效，默认 0.5，
    可用 env `MTTS_MELO_SPK_LOSS_W` 或 spec 覆盖（0 关闭）。
    `early_stop_min_spk`：提前收敛允许的最低声纹余弦（默认 0，仅要求平台）；
    `sdp_ratio` / `bake_length_scale`：探针与导出共用同一口径（None 时
    分别回退 env 默认 / 不烤速）。
    """
    import torch
    from torch.nn import functional as F
    from torch.utils.data import DataLoader, Dataset

    from mtts_engine.vits import TextFrontend
    from mtts_engine.audio_io import decode
    from mtts_engine.metrics import f0_median
    from mtts_engine.util import normalize_cn_numbers

    dev = ("cuda" if torch.cuda.is_available() else "cpu") if device == "auto" else device
    if speaker_loss_weight is None:
        speaker_loss_weight = max(0.0, _env_float("MTTS_MELO_SPK_LOSS_W", 0.5))
    speaker_loss_weight = max(0.0, float(speaker_loss_weight))
    if sdp_ratio is None:
        sdp_ratio = inference_sdp_ratio()
    sdp_ratio = max(0.0, min(0.5, float(sdp_ratio)))
    if bake_length_scale is not None:
        bake_length_scale = max(0.5, min(3.0, float(bake_length_scale)))
    if early_stop_min_spk is None:
        early_stop_min_spk = max(0.0, _env_float("MTTS_EARLY_STOP_MIN_SPK", 0.0))
    early_stop_min_spk = max(0.0, float(early_stop_min_spk))
    _log(f"微调设备：{dev}；{train_note(use_gan, d_pth, sdp_ratio=sdp_ratio)}")
    _log(f"训练目标：音色损失权重={speaker_loss_weight:.2f}；早停最低声纹cos="
         f"{early_stop_min_spk:.3f}；bake_length_scale="
         f"{'None' if bake_length_scale is None else f'{bake_length_scale:.3f}'}")

    # ── 模型装配：n_vocab 必须来自 checkpoint（embedding 行数在构造期定死）──
    sd = _load_checkpoint_sd(checkpoint)
    n_vocab = int(sd["enc_p.emb.weight"].shape[0])
    net = _build_net(config_path, n_vocab)
    missing, unexpected = net.load_state_dict(sd, strict=False)
    if unexpected:
        raise RuntimeError(f"checkpoint 多出参数 {unexpected[:3]}——结构不匹配")
    net = net.eval().to(dev)
    real_missing = [k for k in missing if not k.startswith("discriminator")]
    if real_missing:
        raise RuntimeError(f"checkpoint 缺失非判别器参数 {real_missing[:5]}——"
                           "训练会保留随机初始化层，音色必然失真")
    _log(f"checkpoint 加载：missing={len(missing)}（含判别器类） unexpected=0")

    n_old = int(net.emb_g.weight.shape[0])
    if not 0 <= new_sid <= n_old:
        raise ValueError(f"new_sid={new_sid} 非法（表 {n_old} 行，0..{n_old}）")
    n_new = max(n_old, new_sid + 1)
    if net.emb_g.weight.shape[0] < n_new:
        # P2-1：新行起点从底模 spk2id 读，不能写死 1（详见 _source_speaker_row）。
        src, _src_from = _source_speaker_row(config_path, n_old)
        pad = net.emb_g.weight[src:src + 1].repeat(n_new - n_old, 1)
        net.emb_g.weight = torch.nn.Parameter(
            torch.cat([net.emb_g.weight.data, pad], 0))
        _log(f"说话人表 {n_old} → {n_new} 行（新行复制自 {_src_from} = {src}）")
    net = net.to(dev)

    # 续训（P2 机制，两阶段微调的基础）：在**表扩展之后**叠续训态 ——
    # resume 的 G_melo_ft.pth 已含扩展后的 emb_g 行数，此时骨架行数一致，
    # strict=False 只豁免判别器键、形状不匹配仍会显式报错（不会静默错位）。
    if resume_g_pth:
        rsd = _load_checkpoint_sd(resume_g_pth)
        rsd_body = rsd.get("model", rsd)
        _r_missing, _r_unexpected = net.load_state_dict(rsd_body, strict=False)
        if _r_unexpected:
            raise RuntimeError(f"续训权重多出参数 {_r_unexpected[:3]}——与底模结构不匹配")
        _r_real = [k for k in _r_missing if not k.startswith("discriminator")]
        if _r_real:
            raise RuntimeError(f"续训权重缺非判别器参数 {_r_real[:5]}")
        if int(rsd_body["emb_g.weight"].shape[0]) != int(net.emb_g.weight.shape[0]):
            raise RuntimeError(
                "续训权重 emb_g 行数与当前表不一致"
                f"（{int(rsd_body['emb_g.weight'].shape[0])} vs "
                f"{int(net.emb_g.weight.shape[0])}）——new_sid 需与上一场一致")
        _log(f"续训权重已恢复：{resume_g_pth}"
             f"（emb_g {int(rsd_body['emb_g.weight'].shape[0])} 行）")

    # ── 冻结策略 ──
    # 2026-12-11：默认**解冻 dp**（时长预测器）——目标音色的节奏/停顿只能
    # 由 dp 学，不能靠全局 length_scale 把整句拖慢（旧版冻结 dp + ls 1.49
    # 是「机械感」的直接来源）。enc_p/enc_q 仍冻结。
    # 2026-12-12 P1 复审：默认**解冻 sdp**（随机时长预测器，lr ×0.25）——
    # 导出/推理的 sdp_ratio 不再恒 0（见 inference_sdp_ratio），sdp 分支
    # 重新参与推理，冻结它会让新音色的停顿/重音随机性停留在底模 ZH 女声上。
    # 需要旧行为时 train_sdp=False（env MTTS_MELO_TRAIN_SDP=0）。
    if train_sdp is None:
        train_sdp = _env_flag("MTTS_MELO_TRAIN_SDP", "1")
    _frozen = ["enc_p.", "enc_q."]
    if freeze_dp:
        _frozen += ["dp.", "sdp."]
    elif not train_sdp:
        _frozen += ["sdp."]
    _frozen_prefix = tuple(_frozen)
    for name, p in net.named_parameters():
        if name.startswith(_frozen_prefix):
            p.requires_grad = False
    emb_params = [] if freeze_emb else [net.emb_g.weight]
    if freeze_emb:
        # 冻结 emb_g（P2·时长适配专用）：适配「时长分布」时说话人嵌入必须
        # 纹丝不动 —— emb_g 是音色的主承载（项目审计：说话人专属参数仅此
        # 一行），纯合成语料适配轮会把真声收尾积累的音色洗回克隆腔
        # （realvoice adapt 实测 0.57→0.42）。net.eval() 前先置 requires_grad。
        net.emb_g.weight.requires_grad = False
    _sdp_params = ([p for n, p in net.named_parameters()
                    if p.requires_grad and n.startswith("sdp.")]
                   if train_sdp else [])
    other_params = [p for n, p in net.named_parameters()
                    if p.requires_grad and n != "emb_g.weight"
                    and not (train_sdp and n.startswith("sdp."))]
    _groups = []
    if emb_params:
        _groups.append({"params": emb_params, "lr": lr * 3.0})
    if _sdp_params:
        _groups.append({"params": _sdp_params, "lr": lr * 0.25})
    if other_params:
        _groups.append({"params": other_params, "lr": lr})
    if not _groups:
        raise RuntimeError("没有可训练参数：请检查 freeze_emb/freeze_dp/train_sdp 组合")
    opt = torch.optim.AdamW(_groups, betas=BETAS, eps=EPS)
    trainable = sum(p.numel() for p in emb_params + _sdp_params + other_params) / 1e6
    total = sum(p.numel() for p in net.parameters()) / 1e6
    _log(f"可训练 {trainable:.1f}M / 总 {total:.1f}M"
         f"（{'emb_g 冻结' if freeze_emb else 'emb_g ×3lr'}；"
         f"{'冻结' if freeze_dp else '解冻'} dp；"
         f"{'解冻 sdp ×0.25lr' if train_sdp else '冻结 sdp'}；冻结 enc_p/enc_q）")

    # ── 判别器（MPD）：优先加载 MeloTTS 官方 D.pth，缺省随机初始化 ──
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "vendor"))
    from melo.models import MultiPeriodDiscriminator
    _use_sn = bool(json.loads(Path(config_path).read_text(encoding="utf-8"))
                   ["model"].get("use_spectral_norm", False))
    net_d = MultiPeriodDiscriminator(_use_sn).to(dev)
    _d_loaded = False
    if use_gan and d_pth and Path(d_pth).is_file():
        try:
            d_sd = torch.load(str(d_pth), map_location="cpu", weights_only=False)
            d_sd = d_sd.get("discriminator", d_sd.get("model", d_sd))
            miss_d, unexp_d = net_d.load_state_dict(d_sd, strict=False)
            if len(miss_d) <= max(2, len(d_sd) // 20) and not unexp_d:
                _d_loaded = True
                _log(f"判别器已加载官方 D.pth：{Path(d_pth).name}"
                     f"（missing={len(miss_d)} unexpected={len(unexp_d)}）")
            else:
                _warn(f"D.pth 与 MPD 结构不完全匹配（missing={len(miss_d)} "
                      f"unexpected={len(unexp_d)}），改用随机初始化")
        except Exception as e:  # noqa: BLE001 —— D 只是增强项，失败不阻断
            _warn(f"D.pth 加载失败（改用随机初始化）：{e}")
    net_d.train()
    opt_d = torch.optim.AdamW(net_d.parameters(), lr=lr, betas=BETAS, eps=EPS)
    _log(f"判别器（MPD {'官方预训练' if _d_loaded else '随机初始化'}）："
         f"{sum(p.numel() for p in net_d.parameters())/1e6:.1f}M")

    # ── 前端 ──
    # melo 底模固定走 jieba 分词（官方 metadata jieba=1）；这里显式传 True，
    # 避免 TextFrontend 为判断开关再去加载 170MB ONNX（训练期内存/耗时）。
    fe = TextFrontend(base_model_dir, punctuation=None, add_blank=True, jieba=True)
    _log(f"前端：mode={fe.mode} tokens={len(fe.tokens)}")

    # ── 语料 → 训练行（音频与文本按原始顺序一一对应，任何一侧失败同弃）──
    from melo.mel_processing import spectrogram_torch, mel_spectrogram_torch
    from melo import commons as mcommon
    from melo.losses import (kl_loss, feature_loss, generator_loss,
                             discriminator_loss)

    rows: list[dict] = []
    kept = dropped = 0
    rms_vals: list[float] = []
    # staged 行携带来源路径与原始采样率：前者供验证集按「同一条源音频整体
    # 归侧」分组，后者供频带掩蔽损失（P1 复审）。
    staged: list[dict] = []
    # P1 规格：>max_s 的超长语料切成 8–10 s 段，**逐段 ASR 重新对齐文本**，
    # 不再整条丢弃。ASR 未就绪时只能跳过 —— 用原文本硬切会让音素序列
    # 与音频内容错位，比丢弃更伤训练。
    asr = None
    asr_mod = None
    if asr_data_dir:
        try:
            from mtts_engine import asr as asr_mod
            asr = asr_mod.try_load(asr_data_dir)
        except Exception as e:  # noqa: BLE001
            _warn(f"ASR 加载失败，超长语料切分与可懂度探针跳过：{e}")

    for wv, text in zip(corpus_wavs, corpus_texts):
        try:
            w = decode(wv, SR)
        except Exception as e:  # noqa: BLE001
            _warn(f"跳过无法解码语料 {wv}：{e}")
            dropped += 1
            continue
        # 原始采样率（P1 复审）：22.05k/24k 的上游 TTS 语料被 decode 硬上采样到
        # 44.1k 后，11 kHz 以上能量为 0 —— 全带宽 mel L1 会逼声码器在空白高频
        # 强行拟合，产出沙沙伪影。带内掩蔽损失按这个值屏蔽奈奎斯特以上的 mel 带。
        # 2026-12-12 uuu 实测补充：容器采样率不可信（22.05k 源转 44.1k mp3 后
        # sf.info 仍报 44100）—— 有效带宽按 _content_band_cut 实测频谱判定。
        orig_sr = SR
        try:
            import soundfile as _sfinfo
            orig_sr = int(_sfinfo.info(str(wv)).samplerate)
        except Exception:  # noqa: BLE001 —— 读不出按模型采样率（不掩蔽）
            orig_sr = SR
        cut = _content_band_cut(w, SR, orig_sr)
        dur = len(w) / SR
        if dur < min_s:
            dropped += 1
            continue
        pieces: list[tuple[str, np.ndarray]] = [(text, w)]
        if dur > max_s:
            pieces = _expand_long_clip(w, text, sr=SR, max_s=max_s,
                                       min_s=min_s, asr=asr, asr_mod=asr_mod)
            _log(f"超长语料 {dur:.1f}s → {len(pieces)} 段"
                 "（8~10s，逐段 ASR 对齐）")
            if not pieces:
                _warn("超长语料无可用分段（ASR 未就绪或转写为空），已跳过")
                dropped += 1
                continue
        for piece_text, piece_w in pieces:
            # OOV 校验（2026-12-11）：ASR 常把数字/英文原样输出，而底模
            # lexicon 只有汉字/拼音音素；静默跳过 OOV 会让音频内容与音素
            # 序列错位。
            # P1 复审：先做中文数字/百分号转写（音频里念的是「三件」而
            # ASR 文本常是「3件」），能救回一批纯数字 OOV 语料。
            piece_text = normalize_cn_numbers(piece_text)
            _oov = fe.oov_chars(piece_text)
            if _oov:
                dropped += 1
                _warn(f"跳过含底模词表外字符 {''.join(sorted(_oov))[:12]} 的语料："
                      f"{piece_text[:18]}…")
                continue
            ids, tones = fe.encode(piece_text)
            if not ids or len(ids) < 4:
                dropped += 1
                continue
            staged.append({"text": piece_text, "wav": piece_w,
                           "src": str(wv), "cut": cut})
            rms_vals.append(float(np.sqrt(np.mean(np.square(piece_w)))))
    if len(staged) < 5:
        raise RuntimeError(f"有效语料仅 {len(staged)} 条（≥5 才可训练）")
    target_rms = float(np.median(rms_vals))
    f0s: list[float] = []
    for item in staged:
        text, w = item["text"], item["wav"]
        w = w * (target_rms / max(float(np.sqrt(np.mean(np.square(w)))), 1e-9))
        # 响度归一后做峰值保护：个别素材归一后会削波，削波会被当成音色学进去
        _peak = float(np.max(np.abs(w)))
        if _peak > 0.99:
            w = w * (0.99 / _peak)
        ids, tones = fe.encode(text)
        rows.append({"wav": w.astype(np.float32), "ids": ids, "tones": tones,
                     "src": item["src"], "cut": item["cut"]})
        f = f0_median(w, SR)
        if f > 0:
            f0s.append(f)
        kept += 1
    median_f0 = float(np.median(f0s)) if f0s else 0.0
    _log(f"语料：{kept} 条 / 剔除 {dropped}；F0 中位 {median_f0:.1f}Hz"
         + (f"（参考 {target_f0:.1f}Hz，Δ{abs(_semitones(median_f0, target_f0)):.2f} 半音）"
            if f0s and target_f0 > 0 else ""))

    # ── 频带掩蔽（P1 复审：沙沙声主因的源头治理）────────────────────
    # 每条语料的掩蔽截止在 staging 时由 _content_band_cut **实测**得出
    # （低采样率容器按奈奎斯特；44.1k 容器看 11–16 kHz 实际能量——容器
    # 采样率会被转码骗过，uuu 实测 0.018% 高频能量的素材容器就是 44.1k）。
    _cutoffs = sorted({float(r["cut"]) for r in rows if r["cut"]})
    _mel_masks: dict[float, np.ndarray] = {}
    if _cutoffs:
        try:
            import librosa as _librosa
            _mel_centers = _librosa.mel_frequencies(n_mels=N_MEL, fmin=0.0,
                                                    fmax=SR / 2.0)
            for _c in _cutoffs:
                keep = (_mel_centers <= _c).astype(np.float32)
                _mel_masks[float(_c)] = keep
            _n_masked = int(sum(1 for r in rows if r["cut"]))
            _hi = max(_cutoffs)
            _log(f"频带掩蔽：{_n_masked}/{len(rows)} 条有效带宽 ≤{_hi:.0f}Hz"
                 f"（实测），{N_MEL - int(_mel_masks[_hi].sum())}/{N_MEL} 个高频"
                 " mel 带不参与重建损失")
        except Exception as e:  # noqa: BLE001 —— 掩蔽计算失败退回全带监督
            _warn(f"频带掩蔽计算失败（退回全带监督）：{e}")
            _mel_masks = {}
    _default_mask = np.ones(N_MEL, np.float32)

    class MeloDS(Dataset):
        def __init__(self, items: list[dict]):
            self.items = items

        def __len__(self):
            return len(self.items)

        def __getitem__(self, i):
            r = self.items[i]
            w = torch.from_numpy(r["wav"]).unsqueeze(0)
            spec = spectrogram_torch(w, N_FFT, SR, HOP, WIN, center=False).squeeze(0)
            _cut = r.get("cut")
            mask = _mel_masks.get(float(_cut)) if _cut else None
            return {"spec": spec, "wav": w.squeeze(0),
                    "ids": torch.LongTensor(r["ids"]),
                    "tones": torch.LongTensor(r["tones"]),
                    "mel_mask": torch.from_numpy(
                        mask if mask is not None else _default_mask),
                    # STFT 域掩蔽截止频率（None→-1 哨兵，collate 取 batch 最小值：
                    # 混合带宽 batch 内按最严的带掩，绝不在空白带外造监督）
                    "cut_hz": torch.tensor(
                        float(_cut) if _cut else -1.0,
                        dtype=torch.float32)}

    def collate(batch):
        max_spec = max(b["spec"].shape[-1] for b in batch)
        max_len = max(b["ids"].shape[0] for b in batch)
        _cuts = [float(b["cut_hz"]) for b in batch if float(b["cut_hz"]) > 0]
        out = {"spec": torch.zeros(len(batch), N_FFT // 2 + 1, max_spec),
               "wav": torch.zeros(len(batch), max(b["wav"].shape[-1] for b in batch)),
               "sid": torch.LongTensor([new_sid] * len(batch)),
               "text": torch.zeros(len(batch), max_len, dtype=torch.long),
               "tones": torch.zeros(len(batch), max_len, dtype=torch.long),
               "text_len": torch.LongTensor([b["ids"].shape[0] for b in batch]),
               "spec_len": torch.LongTensor([b["spec"].shape[-1] for b in batch]),
               "mel_mask": torch.stack([b["mel_mask"] for b in batch]),
               "cut_hz": (torch.tensor(float(min(_cuts))) if _cuts
                          else torch.tensor(-1.0))}
        for i, b in enumerate(batch):
            out["spec"][i, :, : b["spec"].shape[-1]] = b["spec"]
            out["wav"][i, : b["wav"].shape[-1]] = b["wav"]
            out["text"][i, : b["ids"].shape[0]] = b["ids"]
            out["tones"][i, : b["tones"].shape[0]] = b["tones"]
        return out

    # ── 训练/验证切分（按源音频分组，防泄漏；与 finetune.py 同策略）──
    # 同一条源音频的所有行必须整体归同一侧，否则同段音频既训又验，val mel
    # 虚低。之前 melo 路线没有验证集，best 择优只看交付探针（gap+CER+LTAS），
    # 过拟合轮次抓不到 —— 探针文本是固定的 3~4 句，练熟这几句就能刷分。
    _groups: dict[str, list[dict]] = {}
    for r in rows:
        _groups.setdefault(r["src"], []).append(r)
    _keys = list(_groups)
    _n_val = min(max(1, round(len(_keys) * 0.1)), 12)
    if len(_keys) - _n_val < 3 or sum(len(_groups[k]) for k in _keys[_n_val:]) < 5:
        _n_val = 0
    if 0 < _n_val < len(_keys):
        _perm = np.random.default_rng(20261106).permutation(len(_keys))
        _val_keys = [_keys[i] for i in _perm[:_n_val]]
        _train_keys = [_keys[i] for i in _perm[_n_val:]]
        _train_rows = [r for k in _train_keys for r in _groups[k]]
        _val_rows = [r for k in _val_keys for r in _groups[k]]
    else:
        _n_val = 0
        _train_rows = rows
        _val_rows = []
    dl = DataLoader(MeloDS(_train_rows), batch_size=batch_size, shuffle=True,
                    collate_fn=collate, drop_last=False)
    val_dl = (DataLoader(MeloDS(_val_rows), batch_size=batch_size, shuffle=False,
                         collate_fn=collate, drop_last=False)
              if _val_rows else None)
    _log(f"训练样本 {len(_train_rows)} 条"
         + (f"（验证集 {_n_val} 组 / {len(_val_rows)} 条不参与训练，"
            "供 val mel 联合择优）" if val_dl else "（语料过少，未切验证集）"))

    # ── 探针（交付参数合成 → F0 gap / ASR CER，与手机口径同源）──
    # 2026-12-11：单句探针方差大（项目自证 1.49~3.75 半音），改为 3~4 句
    # 固定文本取中位；调用方可传 probe_texts（校准句 + 首条语料）。
    _probe_texts = [t for t in (probe_texts or []) if t and t.strip()]
    if not _probe_texts:
        _probe_texts = [staged[0]["text"]]
    probe_items: list[tuple[str, list[int], list[int]]] = []
    for _t in _probe_texts[:4]:
        _ids, _tones = fe.encode(_t)
        if _ids and _tones is not None and len(_ids) >= 4:
            probe_items.append((_t, list(_ids), list(_tones)))
    if not probe_items:
        _t = staged[0]["text"]
        _ids, _tones = fe.encode(_t)
        probe_items = [(_t, list(_ids), list(_tones or [0] * len(_ids)))]
    probe_sid = torch.LongTensor([new_sid])
    # P1-11：探针采样参数与交付估计同源（调用方用训练前 F0 分布标定）。
    _pp = probe_params or {}
    _p_ns = float(_pp.get("noise_scale", 0.667))
    _p_nsw = float(_pp.get("noise_scale_w", 0.8))
    _p_ls = (float(bake_length_scale) if bake_length_scale is not None
             else float(_pp.get("length_scale", 1.0)))
    # P1 复审：探针与导出共用同一个 sdp_ratio（旧版恒 0 → noiseScaleW 死输入）
    _p_sdp = sdp_ratio
    _log(f"探针采样参数：ns={_p_ns} nsw={_p_nsw} ls={_p_ls} sdp_ratio={_p_sdp:.2f}"
         "（训练前标定估计，与交付同源）")
    cer_strikes: list[float] = []
    # ASR 已在语料循环前加载（超长切分也要用），这里不再重复 try_load。
    from mtts_engine.audio_io import resample as _rs
    from mtts_engine.util import cer as _cer_fn, norm_zh as _norm_zh

    # ── 声纹联合择优（P1 复审）────────────────────────────────────
    # 语料里带真声切片（corpus/reference/）时，用声纹编码器从真声提取目标
    # 嵌入；每次探针对合成句算余弦。余弦「看得见」音色贴合度，堵住「只把
    # F0 对上、音色没跟上」的轮次被误选为 best 的口子（旧 _combined_score
    # 只含 gap + CER + LTAS，对音色盲）。编码器不可用时整项退化为 0。
    _spk = None
    _spk_target: np.ndarray | None = None
    _spk_w = 8.0
    _ref_paths = [p for p in corpus_wavs if Path(str(p)).parent.name == "reference"]
    if _ref_paths:
        try:
            import soundfile as _sf
            from mtts_engine.speaker import SpeakerEncoder as _SpkEnc
            _spk = _SpkEnc(prefer="auto")
            _embs: list[np.ndarray] = []
            for rp in _ref_paths[:12]:
                try:
                    _ax, _asr_sr = _sf.read(str(rp), dtype="float32", always_2d=True)
                    _embs.append(_spk.embed(_ax.mean(axis=1), int(_asr_sr)))
                except Exception:  # noqa: BLE001 —— 单条真声失败不拖垮
                    continue
            if _embs:
                _v = np.mean(np.stack(_embs, 0), axis=0)
                _spk_target = (_v / max(float(np.linalg.norm(_v)), 1e-9)).astype(np.float32)
                _spk_w = 8.0 if _spk.kind == "cepstral" else 3.0
                _log(f"声纹联合择优：{len(_embs)} 条真声 → 目标嵌入"
                     f"（{_spk.kind}，权重 {_spk_w}）")
        except Exception as e:  # noqa: BLE001 —— 声纹不可用不影响训练
            _log(f"声纹联合择优不可用（退回 gap+CER+LTAS 择优）：{e}")
            _spk = None
            _spk_target = None

    # ── 可微音色损失（speaker_loss_weight > 0 且存在真声切片时启用）──
    # 说明：不是 CAM++ ONNX 反传（ONNX 不可微），而是对生成波形与真声锚点
    # 计算 log-mel 包络（时间均值 + 标准差，去整体电平后余弦）的可微代理；
    # 与探针侧 CAM++/cepstral 声纹余弦互补：训练期提供梯度，探针侧负责选模。
    def _logmel_feat(mel: torch.Tensor) -> torch.Tensor:
        logmel = torch.log(torch.clamp(mel, min=1e-5))
        logmel = logmel - logmel.mean(dim=(1, 2), keepdim=True)
        mean = logmel.mean(dim=2)
        std = logmel.std(dim=2, unbiased=False)
        return F.normalize(torch.cat([mean, std], dim=1), dim=1, eps=1e-6)

    _spk_feat_target: torch.Tensor | None = None
    if speaker_loss_weight > 0.0 and _ref_paths:
        try:
            import soundfile as _sf2
            _feats: list[torch.Tensor] = []
            with torch.no_grad():
                for rp in _ref_paths[:12]:
                    try:
                        _w, _sr = _sf2.read(str(rp), dtype="float32", always_2d=True)
                        _w = _w.mean(axis=1)
                        if int(_sr) != SR:
                            _w = _rs(_w, int(_sr), SR)
                        if _w.size < N_FFT:
                            continue
                        _wt = torch.from_numpy(
                            np.asarray(_w, dtype=np.float32)).unsqueeze(0).to(dev)
                        _mel_t = mel_spectrogram_torch(
                            _wt, N_FFT, N_MEL, SR, HOP, WIN, 0.0, None,
                            center=False)
                        _feats.append(_logmel_feat(_mel_t).squeeze(0).cpu())
                    except Exception:  # noqa: BLE001 —— 单条真声失败不拖垮
                        continue
            if _feats:
                _stack = torch.stack(_feats, 0)
                _spk_feat_target = F.normalize(
                    _stack.mean(0, keepdim=True), dim=1, eps=1e-6).to(dev)
                _log(f"音色损失：真声目标 {len(_feats)} 条，权重 "
                     f"{speaker_loss_weight:.2f}（log-mel 包络余弦）")
            else:
                _log("音色损失：真声切片读取失败，本次跳过")
        except Exception as e:  # noqa: BLE001 —— 音色损失不可用不影响训练
            _log(f"音色损失不可用（本次跳过）：{e}")
    elif speaker_loss_weight > 0.0:
        _log("音色损失：未发现真声切片（corpus/reference），本次跳过")

    def _train_mode() -> None:
        _set_train_mode(net, freeze_dp, train_sdp)

    @torch.no_grad()
    def _probe(tag: str) -> tuple[float, float | None, float | None,
                                  float | None, float | None]:
        net.eval()
        gaps: list[float] = []
        cers: list[float] = []
        f0_log: list[float] = []
        ltas_log: list[float] = []
        spk_log: list[float] = []
        cer_lines: list[str] = []
        _lt_fn = None
        _ld_fn = None
        if target_ltas is not None:
            try:
                from mtts_engine.metrics import ltas_bands as _lt_fn, ltas_distance as _ld_fn
            except Exception:  # noqa: BLE001
                _lt_fn = _ld_fn = None
        for _text, _ids, _tones in probe_items:
            x = torch.LongTensor([_ids]).to(dev)
            xl = torch.LongTensor([len(_ids)]).to(dev)
            tn = torch.LongTensor([_tones]).to(dev)
            lg = torch.full_like(tn, LANG_ID)
            o = net.infer(x, xl, probe_sid.to(dev), tn, lg,
                          torch.zeros(1, 1024, L_ := x.shape[1], device=dev),
                          torch.zeros(1, 768, L_, device=dev),
                          noise_scale=_p_ns, length_scale=_p_ls,
                          noise_scale_w=_p_nsw,
                          max_len=None, sdp_ratio=_p_sdp)
            if isinstance(o, tuple):  # 官方 infer 返回 (o, attn, y_mask, stats)
                o = o[0]
            w = o[0, 0].float().cpu().numpy()
            f0 = f0_median(w, SR)
            if f0 > 0:
                f0_log.append(float(f0))
                if target_f0 > 0:
                    gaps.append(abs(_semitones(f0, target_f0)))
            if _lt_fn is not None and _ld_fn is not None:
                try:
                    _d = _ld_fn(_lt_fn(w, SR), target_ltas)
                    if np.isfinite(_d):
                        ltas_log.append(float(_d))
                except Exception:  # noqa: BLE001
                    pass
            if _spk is not None and _spk_target is not None:
                try:
                    _e = _spk.embed(w, SR)
                    _den = float(np.linalg.norm(_e) * np.linalg.norm(_spk_target) + 1e-9)
                    spk_log.append(float(np.dot(_e, _spk_target) / _den))
                except Exception:  # noqa: BLE001
                    pass
            if asr is not None and w.size > 1600:
                try:
                    w16 = _rs(w, SR, 16000)
                    hyp = asr_mod.clean_text(asr.transcribe(w16))
                    _c = _cer_fn(_norm_zh(hyp), _norm_zh(_text))
                    cers.append(_c)
                    cer_lines.append(f"「{_text[:8]}…」{_c:.2f}")
                except Exception:  # noqa: BLE001 —— 单句探针失败不阻断
                    continue
        gap = float(np.median(gaps)) if gaps else 999.0
        cer = float(np.median(cers)) if cers else None
        # 最差句（P1 复审）：交付回验按**单句**阻断（任一句 CER 超线即拦），
        # 探针只报中位会把「3 句好 + 1 句崩」藏起来 —— uuu 实测探针中位
        # 0.29、交付回验同一句 0.89 直接整场报废。最差句与中位一起进日志
        # 与熔断判定，场内就能看见「某句一直崩」。
        cer_worst = float(np.max(cers)) if cers else None
        ltas_db = float(np.median(ltas_log)) if ltas_log else None
        spk_cos = float(np.median(spk_log)) if spk_log else None
        _log(f"探针[{tag}] F0 中位 {np.median(f0_log):.1f}Hz gap {gap:.2f} 半音"
             f"（{len(probe_items)} 句）"
             + (f" CER 中位 {cer:.3f} / 最差 {cer_worst:.2f}"
                if cer is not None else "")
             + (f" LTAS {ltas_db:.2f}dB" if ltas_db is not None else "")
             + (f" 声纹cos {spk_cos:.4f}" if spk_cos is not None else "")
             + ("；逐句 " + " ".join(cer_lines) if cer_lines else ""),
             metrics={"probe_f0": round(float(np.median(f0_log)), 1) if f0_log else 0.0,
                      "probe_gap": round(gap, 3),
                      "probe_cer": round(float(cer), 4) if cer is not None else None,
                      "probe_cer_worst": (round(cer_worst, 4)
                                          if cer_worst is not None else None),
                      "probe_ltas": round(float(ltas_db), 3) if ltas_db is not None else None,
                      "probe_spk_cos": round(spk_cos, 4) if spk_cos is not None else None})
        _train_mode()
        return gap, cer, ltas_db, spk_cos, cer_worst

    @torch.no_grad()
    def _val_mel() -> float | None:
        """验证集 mel L1（不参与训练，供 best 联合择优；最多 8 个 batch）。"""
        if val_dl is None:
            return None
        net.eval()
        vals: list[float] = []
        for _i, batch in enumerate(val_dl):
            if _i >= 8:
                break
            batch = {k: (v.to(dev) if torch.is_tensor(v) else v)
                     for k, v in batch.items()}
            lang = torch.full_like(batch["tones"], LANG_ID)
            bzero = torch.zeros(batch["text"].shape[0], 1024,
                                batch["text"].shape[1], device=dev)
            jzero = torch.zeros(batch["text"].shape[0], 768,
                                batch["text"].shape[1], device=dev)
            o, _l_length, _attn, ids_slice, _x_mask, _y_mask, _stats, _xw = net(
                batch["text"].long(), batch["text_len"].long(),
                batch["spec"], batch["spec_len"].long(),
                batch["sid"].long(), batch["tones"].long(), lang, bzero, jzero)
            y_slice = mcommon.slice_segments(
                batch["wav"].unsqueeze(1), ids_slice * HOP, SEGMENT)
            y_mel = mel_spectrogram_torch(
                y_slice.squeeze(1), N_FFT, N_MEL, SR, HOP, WIN, 0.0, None, center=False)
            y_hat_mel = mel_spectrogram_torch(
                o.squeeze(1), N_FFT, N_MEL, SR, HOP, WIN, 0.0, None, center=False)
            _m = batch["mel_mask"][:, :, None]
            raw = F.l1_loss(y_mel, y_hat_mel, reduction="none")
            vals.append(float((raw * _m).sum() / (_m.sum() * y_mel.shape[-1] + 1e-9)))
        _train_mode()
        return float(np.mean(vals)) if vals else None

    # ── 训练循环（官方损失口径）──
    _train_mode()
    probe_every = max(4, epochs // 8)
    best = {"gap": None, "cer": None, "ltas": None, "spk": None, "val_mel": None,
            "cer_worst": None, "score": 1e9, "state": None, "d_state": None,
            "ep": 0}
    probe_hist: list[dict] = []
    _early_spk_eps = max(0.0, _env_float("MTTS_EARLY_STOP_SPK_EPS", 0.003))
    _early_score_eps = max(0.0, _env_float("MTTS_EARLY_STOP_SCORE_EPS", 0.02))
    losses_hist: list[float] = []
    t0 = time.time()
    g_path = Path(out_dir) / "G_melo_ft.pth"
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    max_gap = 1.0      # 音区达标线（半音）
    cer_block = 0.6    # 可懂度熔断线
    ep = 0

    def _combined_score(gap: float, cer: float | None,
                        ltas_db: float | None = None,
                        val_mel: float | None = None,
                        spk_cos: float | None = None) -> float:
        """组合分：gap + 3*CER + 0.5*LTAS + 2*val_mel + W_spk*(1-cos)。

        CER 只做熔断门，不再「CER=0 即最优」；LTAS 项让 best 选择看得见
        「谱形更像」的轮次（余弦在 0.97~0.99 饱和，不能当唯一判据）。
        P1 复审新增两项：
        - `val_mel`：未见过的语料上的重建误差，专抓「探针句背熟了、
          泛化没跟上」的过拟合轮次；
        - 声纹余弦项：gap/CER/LTAS 都对音色贴合度有盲区（F0 对、谱形对、
          字念对，音色仍可能不像），直接量「像不像本人」。
        权重量级：健康产物各项典型值 gap≈0~1 / 3*CER≈0~0.45 / 0.5*LTAS≈1~2.5
        / 2*val_mel≈0.3~0.7 / 声纹项≈0.1~2（cepstral 0.01~0.03×8，
        campplus 0.35~0.65×3）—— 没有一项能独裁。
        """
        if cer is not None and cer >= cer_block:
            return 1e6
        g = float(gap) if gap < 999 else 99.0
        c = float(cer) if cer is not None else 0.0
        l = float(ltas_db) if ltas_db is not None else 0.0
        v = float(val_mel) if val_mel is not None else 0.0
        s = (1.0 - float(spk_cos)) if spk_cos is not None else 0.0
        return g + 3.0 * c + 0.5 * l + 2.0 * v + _spk_w * s

    for ep in range(1, epochs + 1):
        _train_mode()
        run = 0.0
        run_spk = 0.0
        nb = 0
        for batch in dl:
            batch = {k: (v.to(dev) if torch.is_tensor(v) else v)
                     for k, v in batch.items()}
            lang = torch.full_like(batch["tones"], LANG_ID)
            bzero = torch.zeros(batch["text"].shape[0], 1024,
                                batch["text"].shape[1], device=dev)
            jzero = torch.zeros(batch["text"].shape[0], 768,
                                batch["text"].shape[1], device=dev)
            o, l_length, attn, ids_slice, x_mask, y_mask, stats, _xw = net(
                batch["text"].long(), batch["text_len"].long(),
                batch["spec"], batch["spec_len"].long(),
                batch["sid"].long(), batch["tones"].long(), lang, bzero, jzero)
            z, z_p, m_p, logs_p, m_q, logs_q = stats
            y_slice = mcommon.slice_segments(
                batch["wav"].unsqueeze(1), ids_slice * HOP, SEGMENT)
            y_mel = mel_spectrogram_torch(
                y_slice.squeeze(1), N_FFT, N_MEL, SR, HOP, WIN, 0.0, None,
                center=False)
            o_wave = o.squeeze(1)
            y_hat_mel = mel_spectrogram_torch(
                o_wave, N_FFT, N_MEL, SR, HOP, WIN, 0.0, None, center=False)
            # 频带掩蔽 mel L1（P1 复审）：源奈奎斯特以上的空白高频带不参与
            # 重建损失 —— 掩蔽全 1（44.1k 真声）时数值与旧全带口径完全一致。
            _mb = batch["mel_mask"][:, :, None]
            _raw_mel = F.l1_loss(y_mel, y_hat_mel, reduction="none")
            loss_mel = (_raw_mel * _mb).sum() / (_mb.sum() * y_mel.shape[-1] + 1e-9) * C_MEL
            loss_kl = kl_loss(z_p, logs_q, m_p, logs_p, y_mask) * C_KL
            loss_dur = torch.sum(l_length.float())
            loss = loss_mel + loss_kl + loss_dur

            # 多分辨率 STFT 损失（P1 复审，仅 noGAN 路线）：纯 mel L1 缺相位
            # 与谐波细节监督，是「电子颗粒感/空气沙声」的来源之一；GAN 关闭时
            # 用它补齐波形域监督。GAN 开启时对抗 + 特征匹配已覆盖该职责，不再
            # 叠加以免梯度互相拉扯。频带掩蔽同样生效（空白高频不强行造）。
            if not use_gan:
                loss = loss + _mrstft_loss(y_slice.squeeze(1), o_wave,
                                           float(batch["cut_hz"])) * C_MRSTFT

            if use_gan:
                y_gen_det = o.detach() if o.dim() == 3 else o.detach().unsqueeze(1)
                d_r, d_g, _, _ = net_d(y_slice, y_gen_det)
                loss_disc, _, _ = discriminator_loss(d_r, d_g)
                opt_d.zero_grad(set_to_none=True)
                loss_disc.backward()
                opt_d.step()

                d_r2, d_g2, fmap_r, fmap_g = net_d(
                    y_slice, o if o.dim() == 3 else o.unsqueeze(1))
                loss_fm = feature_loss(fmap_r, fmap_g)
                loss_gen, _ = generator_loss(d_g2)
                loss = loss + loss_fm + loss_gen

            # 可微音色代理损失：生成波形 vs 真声锚点的 log-mel 包络余弦
            # （speaker_loss_weight=0 或无真声切片时完全跳过，不改变旧行为）。
            if _spk_feat_target is not None and speaker_loss_weight > 0.0:
                _feat = _logmel_feat(y_hat_mel)
                _cos = (_feat * _spk_feat_target).sum(dim=1)
                _spk_term = (1.0 - _cos).mean()
                loss = loss + speaker_loss_weight * _spk_term
                run_spk += float(_spk_term.item())

            opt.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(
                [p for g_ in opt.param_groups for p in g_["params"]], 100.0)
            opt.step()
            run += float(loss.item())
            nb += 1
        losses_hist.append(round(run / max(nb, 1), 3))
        if ep == 1 or ep % 2 == 0:
            _spk_note = (f" spk {run_spk / max(nb, 1):.4f}"
                         if _spk_feat_target is not None else "")
            _log(f"epoch {ep}/{epochs} loss {losses_hist[-1]:.3f}{_spk_note} "
                 f"({time.time() - t0:.0f}s)")
        if ep % probe_every == 0 or ep == epochs:
            gap, cer, ltas_db, spk_cos, cer_worst = _probe(f"ep{ep}")
            val_mel = _val_mel()
            score = _combined_score(gap, cer, ltas_db, val_mel, spk_cos)
            probe_hist.append({"ep": ep, "gap": gap, "cer": cer,
                               "ltas": ltas_db, "val_mel": val_mel,
                               "spk_cos": spk_cos, "score": score})
            if best["state"] is None or score < float(best["score"]) - 1e-6:
                best = {"gap": gap, "cer": cer, "ltas": ltas_db,
                        "spk": spk_cos, "val_mel": val_mel, "score": score,
                        "cer_worst": cer_worst, "ep": ep,
                        "state": {k: v.detach().cpu().clone()
                                  for k, v in net.state_dict().items()},
                        "d_state": {k: v.detach().cpu().clone()
                                    for k, v in net_d.state_dict().items()}}
                _log(f"best 更新：ep{ep} score={score:.2f}"
                     f"（gap {gap:.2f} 半音，CER "
                     f"{'—' if cer is None else f'{cer:.3f}'}，LTAS "
                     f"{'—' if ltas_db is None else f'{ltas_db:.2f}dB'}，"
                     f"valMEL {'—' if val_mel is None else f'{val_mel:.3f}'}，"
                     f"cos {'—' if spk_cos is None else f'{spk_cos:.4f}'}）")
            if cer is not None:
                # 熔断（P1 复审扩为双口径）：①中位连续 2 次 ≥ cer_block
                #（原有，整批糊化）；②最差句连续 2 次 ≥ 0.85（新增）——
                # 单句崩坏与交付回验同判（回验任一句 ≥ 阻断线即拦），场内
                # 提前止损，不再等 15 分钟训练 + 导出后才炸。
                _bad = cer >= cer_block or (
                    cer_worst is not None and cer_worst >= 0.85)
                if _bad:
                    cer_strikes.append(max(cer,
                                           cer_worst if cer_worst is not None else 0.0))
                    if (len(cer_strikes) >= 2
                            and all(c >= cer_block for c in cer_strikes[-2:])):
                        _worst_txt = (f"{cer_worst:.2f}"
                                      if cer_worst is not None else "—")
                        raise RuntimeError(
                            f"可懂度熔断：探针 CER 连续越线"
                            f"（中位 {cer:.3f} / 最差 {_worst_txt}）——发音糊化，"
                            "请减少轮数或降低学习率后重试；若使用纯真声模式，"
                            "建议改用「真声优先」补齐 TTS 语料")
                elif cer_strikes:
                    cer_strikes.clear()
            # 提前收敛：至少跑够 40 轮，且 F0/CER 达标 **同时** 音色相似度 /
            # 验证集已进入平台期 —— 旧实现只看 F0/CER，40 轮后可能音色还没
            # 学稳就 break。现在若声纹仍在上升会继续训练，避免提前停训。
            if (target_f0 > 0 and gap <= max_gap
                    and (cer is None or cer <= 0.15)
                    and ep >= min(epochs, 40)):
                _spk_vals = [float(h["spk_cos"]) for h in probe_hist
                             if h.get("spk_cos") is not None]
                _score_vals = [float(h["score"]) for h in probe_hist]
                _val_vals = [float(h["val_mel"]) for h in probe_hist
                             if h.get("val_mel") is not None]
                _score_ok = _plateau(_score_vals, lower_is_better=True,
                                     eps=_early_score_eps)
                if _spk_vals:
                    _spk_ok = (_spk_vals[-1] >= early_stop_min_spk
                               and _plateau(_spk_vals, lower_is_better=False,
                                            eps=_early_spk_eps))
                    _timbre_note = (f"声纹cos {_spk_vals[-1]:.4f} ≥ "
                                    f"{early_stop_min_spk:.3f} 且平台"
                                    f"（±{_early_spk_eps:.3f}）")
                else:
                    _spk_ok = (_plateau(_val_vals, lower_is_better=True,
                                        eps=0.003) if _val_vals else _score_ok)
                    _timbre_note = ("声纹不可用，改判验证集 mel 平台"
                                    if _val_vals else "声纹不可用，改判综合分平台")
                if _spk_ok and _score_ok:
                    _log(f"音区/可懂度达标且{_timbre_note}"
                         f"（gap {gap:.2f} ≤ {max_gap}，"
                         f"CER {'—' if cer is None else f'{cer:.3f}'}）"
                         f"于 epoch {ep}，提前收敛")
                    break
                _cos_txt = f"{_spk_vals[-1]:.4f}" if _spk_vals else "—"
                _log(f"音区/可懂度已达标但音色/验证集仍在改善或未达最低声纹线"
                     f"（cos {_cos_txt}，score {score:.2f}），继续训练")

    if best["state"] is not None and best["ep"] != ep:
        net.load_state_dict({k: v.to(dev) for k, v in best["state"].items()})
        if best.get("d_state") is not None:
            net_d.load_state_dict({k: v.to(dev) for k, v in best["d_state"].items()})
        _bg = best["gap"] if best["gap"] is not None else 999.0
        _bc = best["cer"] if best["cer"] is not None else "—"
        _log(f"已恢复最优权重（epoch {best['ep']} gap {_bg:.2f} cer {_bc}）")

    torch.save({"model": net.state_dict(), "discriminator": net_d.state_dict(),
                "iteration": ep, "new_sid": new_sid}, str(g_path))
    _log(f"微调权重已保存：{g_path}")
    # 训练结束释放显存缓存：紧接着的 ONNX 验收若走 GPU，CUDA caching
    # allocator 不释放会让 ORT 申请失败/被迫回退 CPU（2026-12-11 P0）。
    try:
        if str(dev).startswith("cuda") and torch.cuda.is_available():
            torch.cuda.empty_cache()
            _log("已释放训练显存缓存（torch.cuda.empty_cache）")
    except Exception:  # noqa: BLE001
        pass
    return {
        "g_pth": str(g_path), "new_sid": new_sid,
        "n_speakers": int(net.emb_g.weight.shape[0]),
        "epochs": ep, "losses": losses_hist, "best_epoch": best["ep"],
        "probe_gap": best["gap"], "probe_cer": best["cer"],
        "probe_cer_worst": best.get("cer_worst"),
        "probe_ltas": best.get("ltas"),
        "probe_spk_cos": best.get("spk"),
        "val_mel": best.get("val_mel"),
        "train_sdp": bool(train_sdp),
        "sdp_ratio": sdp_ratio,
        "bake_length_scale": bake_length_scale,
        "speaker_loss_weight": speaker_loss_weight,
        "freeze_emb": bool(freeze_emb),
        "samples": kept, "device": dev,
        "seconds": round(time.time() - t0, 1),
    }


class _ExportWrap(torch.nn.Module):
    """infer 包装：language 固定、bert 零旁路 —— 与端侧 sherpa 加载口径一致。

    P1 复审：`sdp_ratio` 不再恒 0 —— melo 时长公式
    `logw = sdp(...)*sdp_ratio + dp(...)*(1-sdp_ratio)`，且 `noise_scale_w`
    只喂 sdp 分支；写死 0 等于把 noiseScaleW 输入变死输入，交付配置的
    0.8/0.9 全部失效、时长毫无随机弹性（「机械感」直接来源）。
    导出图把 ratio 烤成常量（与 sherpa 官方 melo 图 ≈0.2 同构），手机端
    的 noiseScaleW 输入恢复实际作用。仅放开 0~0.5，防手滑改成纯随机。
    """

    def __init__(self, net, lang_id=LANG_ID, sdp_ratio: float | None = None,
                 bake_length_scale: float | None = None):
        super().__init__()
        self.net = net
        self.lang_id = lang_id
        self.sdp_ratio = float(max(0.0, min(0.5, inference_sdp_ratio()
                                            if sdp_ratio is None else sdp_ratio)))
        # 图内烤速（P2·realvoice 端侧排查）：MultiTTS 端 param.lengthScale
        # 实测被静默忽略（双音色对照包 ls 1.6/2.2 端侧语速无差），dp 偏快
        # 无法靠端侧参数补偿 —— bake_length_scale 给定时忽略输入、用图内
        # 常量（端侧传什么都不影响，语速完全由包决定）。None=保留输入。
        self.bake_ls = (float(max(0.5, min(3.0, bake_length_scale)))
                        if bake_length_scale is not None else None)

    def forward(self, x, x_lengths, tones, sid, noise_scale, length_scale,
                noise_scale_w):
        lang = torch.full_like(tones, self.lang_id)
        if self.bake_ls is not None:
            # ×0+常量 技巧：length_scale 输入保留在图签名里（端侧 sherpa 按
            # 7 输入硬编码喂参，输入消失会让手机端合成直接 InvalidArgument），
            # 但数值不再影响输出 —— 语速完全由包内常量决定。
            ls = length_scale * 0.0 + float(self.bake_ls)
        else:
            ls = length_scale
        # infer 返回 (o, attn, y_mask, (z, z_p, m_p, logs_p))：只取首元素 o（波形）。
        # 返回整个元组会把 6 个中间张量暴露为 graph 输出，端侧可用包口径仅 y，
        # 多输出 + 输入名不符曾导致手机端导入闪退（2026-12-07 排查）。
        return self.net.infer(
            x, x_lengths, sid, tones, lang,
            torch.zeros(x.shape[0], 1024, x.shape[1]),
            torch.zeros(x.shape[0], 768, x.shape[1]),
            noise_scale=noise_scale, length_scale=ls,
            noise_scale_w=noise_scale_w, max_len=None,
            sdp_ratio=self.sdp_ratio)[0]


def melo_export_onnx(
    g_pth: str | Path,
    config_path: str | Path,
    out_path: str | Path,
    *,
    speaker_id: int,
    sample_rate: int = SR,
    opset: int = 13,
    synth_params: dict | None = None,
    sdp_ratio: float | None = None,
    bake_length_scale: float | None = None,
) -> dict:
    """微调权重 → sherpa 同 schema ONNX。metadata 全套随写（组包器直接可用）。"""
    import onnx
    import torch
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "vendor"))
    from melo.models import SynthesizerTrn

    cfg = json.loads(Path(config_path).read_text(encoding="utf-8"))
    m = cfg["model"]
    sd = _load_checkpoint_sd(g_pth)
    body = sd.get("model", sd)
    n_vocab = int(body["enc_p.emb.weight"].shape[0])
    n_rows = int(body["emb_g.weight"].shape[0])   # 微调后 = 256 表 + 1 新行
    net = SynthesizerTrn(
        n_vocab=n_vocab, spec_channels=N_FFT // 2 + 1,
        segment_size=SEGMENT // HOP,
        inter_channels=m["inter_channels"], hidden_channels=m["hidden_channels"],
        filter_channels=m["filter_channels"], n_heads=m["n_heads"],
        n_layers=m["n_layers"], kernel_size=m["kernel_size"],
        p_dropout=m["p_dropout"], resblock=m["resblock"],
        resblock_kernel_sizes=m["resblock_kernel_sizes"],
        resblock_dilation_sizes=m["resblock_dilation_sizes"],
        upsample_rates=m["upsample_rates"],
        upsample_initial_channel=m["upsample_initial_channel"],
        upsample_kernel_sizes=m["upsample_kernel_sizes"],
        n_speakers=n_rows, gin_channels=m["gin_channels"],
        n_layers_trans_flow=m.get("n_layers_trans_flow", 6),
        num_languages=cfg.get("num_languages"), num_tones=cfg.get("num_tones"))
    missing, unexpected = net.load_state_dict(body, strict=False)
    if unexpected:
        raise RuntimeError(f"权重多出参数 {unexpected[:3]}")
    real_missing = [k for k in missing if not k.startswith("discriminator")]
    if real_missing:
        raise RuntimeError(f"权重缺非判别器参数 {real_missing[:5]}")
    rows = int(net.emb_g.weight.shape[0])
    net = net.eval()

    # ⚠️ 只传 net：第二个位置参数是 lang_id，误传 speaker_id 会让 language
    # 序列全部变成 256（4 行 language_emb 直接越界——踩过）
    wrap = _ExportWrap(net, sdp_ratio=sdp_ratio,
                       bake_length_scale=bake_length_scale)
    _log(f"导出：sdp_ratio={wrap.sdp_ratio:.2f}（noiseScaleW 输入恢复生效）；"
         f"bake_length_scale="
         f"{'None（保留 length_scale 输入）' if wrap.bake_ls is None else f'{wrap.bake_ls:.3f}（图内锁速）'}")
    x = torch.randint(0, 100, (1, 50), dtype=torch.int64)
    xl = torch.tensor([50], dtype=torch.int64)
    tn = torch.randint(0, 11, (1, 50), dtype=torch.int64)
    sid = torch.tensor([speaker_id], dtype=torch.int64)
    ns = torch.tensor([0.667]); ls = torch.tensor([1.0]); nsw = torch.tensor([0.8])
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    torch.onnx.export(
        wrap, (x, xl, tn, sid, ns, ls, nsw), str(out), opset_version=opset,
        # 输入名必须与 sherpa 官方 melo 图逐字一致（x_lengths 带 s）：
        # 端侧按硬编码名喂输入，名字不符会在 Run() 抛 C++ 异常导致手机闪退
        input_names=["x", "x_lengths", "tones", "sid", "noise_scale",
                     "length_scale", "noise_scale_w"],
        output_names=["y"],
        dynamic_axes={"x": {0: "N", 1: "L"}, "x_lengths": {0: "N"},
                      "tones": {0: "N", 1: "L"}, "y": {0: "N", 2: "L"}},
        do_constant_folding=True, dynamo=False)
    mo = onnx.load(str(out))
    # metadata 逐键对齐 sherpa 官方图（models/offline/model.onnx）键集与取值，
    # 另加本项目组包器消费的 mtts_* 键：
    # - mtts_speaker_id：组包器 req.speaker_id 缺省时的兜底（否则回退 "0"，
    #   melo 的 0 行是未训练行 → 手机播静音/噪声）；
    # - mtts_noise_scale 等：交付标定参数（导出后由 build 侧补写，见
    #   build._patch_synth_meta）；此处给定 synth_params 时一并写入。
    # 2026-12-07 的闪退根因是输入名 x_length 与 7 输出，不是这些自定义
    # metadata 键；packager.rs 明确消费它们，不能省。
    meta = {
        "model_type": "melo-vits", "comment": "melo", "version": "2",
        "language": "Chinese + English", "add_blank": "1",
        "n_speakers": str(rows), "jieba": "1",
        "sample_rate": str(sample_rate), "bert_dim": "1024",
        "ja_bert_dim": "768", "speaker_id": str(speaker_id),
        "mtts_speaker_id": str(speaker_id),
        "lang_id": str(LANG_ID), "tone_start": "0",
        "mtts_sdp_ratio": f"{wrap.sdp_ratio:.3f}",
        # 图内烤速标注（bake_length_scale 非空时）：端侧 lengthScale 输入已
        # 被图忽略，组包器/用户从 metadata 如实得知真实语速口径
        **({"mtts_baked_length_scale": f"{wrap.bake_ls:.3f}"}
           if wrap.bake_ls is not None else {}),
        "url": "https://github.com/myshell-ai/MeloTTS", "license": "MIT license",
        "description": "MeloTTS is a high-quality multi-lingual "
                       "text-to-speech library by MyShell.ai",
    }
    if synth_params:
        for _k, _v in (("mtts_noise_scale", "noise_scale"),
                       ("mtts_noise_scale_w", "noise_scale_w"),
                       ("mtts_length_scale", "length_scale")):
            if synth_params.get(_v) is not None:
                meta[_k] = str(synth_params[_v])
    for k, v in meta.items():
        e = mo.metadata_props.add()
        e.key, e.value = k, v
    onnx.save(mo, str(out))
    return {"onnx": str(out), "bytes": out.stat().st_size,
            "meta": meta, "n_speakers": rows,
            "sdp_ratio": wrap.sdp_ratio, "bake_length_scale": wrap.bake_ls}


def quantize_melo_onnx(
    src: str | Path,
    dst: str | Path,
    *,
    op_types: tuple[str, ...] = ("Conv",),
) -> dict:
    """Conv-only 动态量化，产出**端侧可加载**的小体积模型。

    ⚠️ 2026-12-12 真机崩溃：ORT 1.31 的 ``quantize_dynamic`` 产出 QOperator
    格式，把 Conv 换成 ``ConvInteger``；而 MultiTTS 1.8.3 的 sherpa-onnx
    1.12.10 **没有 ConvInteger kernel**，手机一加载就
    ``OfflineTts_newFromFile: Could not find an implementation for ConvInteger``。
    桌面 ORT 有这个 kernel，所以本地 CPU 烟测全绿也说明不了端侧可用。

    现在量化后必须过 ``onnx_compat`` 检查；不通过就删产物并抛错，由调用方
    回退 fp32（见 build.py 的 try/except）。
    """
    from onnxruntime.quantization import quantize_dynamic, QuantType

    from .onnx_compat import describe, unsafe_ops

    out = Path(dst)
    out.parent.mkdir(parents=True, exist_ok=True)
    quantize_dynamic(
        str(src), str(out),
        weight_type=QuantType.QInt8,
        op_types_to_quantize=list(op_types),
        per_channel=False,
        reduce_range=False,
        use_external_data_format=False,
    )
    bad = unsafe_ops(out)
    if bad:
        out.unlink(missing_ok=True)
        raise RuntimeError("量化产物不可用于手机端：" + describe(bad))
    return {"onnx": str(out), "bytes": out.stat().st_size,
            "src_bytes": Path(src).stat().st_size,
            "op_types": list(op_types)}


def quantize_melo_onnx_static(
    src: str | Path,
    dst: str | Path,
    *,
    model_dir: str | Path,
    speaker_id: int,
    sentences: list[str],
    op_types: tuple[str, ...] = ("Conv",),
    per_channel: bool = False,
    config_path: str | Path | None = None,
    exclude_dec_tail: bool = True,
    exclude_prefixes: tuple[str, ...] = (),
) -> dict:
    """静态量化（QOperator → ``QLinearConv``）：端侧真正可加载的小体积模型。

    2026-12-12 真机对照实证（同一底模、同一微调权重）：

    ==========================  ==========================  ==============
    量化方式                     产出算子                      MultiTTS 1.8.3
    ==========================  ==========================  ==============
    ``quantize_dynamic``        ``ConvInteger``               ✗ 加载即闪退
    ``quantize_static(QOperator)``  ``QLinearConv``           ✓ 历史包已验证
    ==========================  ==========================  ==============

    旧的 ``盐放多了-melo-ft-修复.zip``（38.8 MiB，2026-12-07）就是这个形态：
    ``QLinearConv`` ×249 + ``QuantizeLinear`` ×200，真机可导入出声。后来换成
    ``quantize_dynamic`` 才引入 ``ConvInteger`` —— 桌面 ORT 有这个 kernel，
    手机没有，本地烟测全绿也发现不了。

    P1 复审两处加强：

    - **解码器尾部保护**（``exclude_dec_tail``）：``dec.conv_post`` 与最后
      两级上采样 ResBlock 不量化 —— 输出级卷积的量化误差直接变成波形上的
      量化台阶（持续沙沙底噪的直因），前端/中间层量化仍拿到大部分体积收益；
    - **校准集补静音/弱音帧**：旧校准集全是正常响度句，低电平激活的
      scale 偏大，弱音段直接落进量化台阶。这里追加标点短句（合成近静音）
      覆盖低电平分布。

    校准集只影响 Conv 激活的 scale/zero_point，用不同长度的真实文本即可；
    ``noise_scale=0`` 让校准推理确定化。
    """
    import re as _re
    import numpy as np
    import onnx as _onnx
    from onnxruntime.quantization import (
        CalibrationDataReader,
        QuantFormat,
        QuantType,
        quantize_static,
    )

    from .vits import TextFrontend, TonedIds, VitsModel

    model = VitsModel(str(src), provider="cpu")
    fe = TextFrontend(str(model_dir), add_blank=model.add_blank,
                      punctuation=model.meta.get("punctuation"),
                      model_meta=model.meta)
    # 只喂会话**真实**输入：melo 图的 net.emb_g.weight 是 initializer，
    # 虽然 VitsModel.in_names 里也有它，但 ORT 会报 Invalid input name。
    real_in = {i.name for i in model.session.get_inputs()}

    def _feed_for(text: str) -> dict | None:
        seq = fe(text)
        ids = [int(v) for v in seq]
        if not ids:
            return None
        x = np.asarray([ids], dtype=np.int64)
        feed: dict = {
            "x": x,
            "x_lengths": np.array([x.shape[1]], dtype=np.int64),
            "noise_scale": np.array([0.0], dtype=np.float32),
            "length_scale": np.array([1.0], dtype=np.float32),
            "noise_scale_w": np.array([0.8], dtype=np.float32),
        }
        if "tones" in real_in:
            tones = list(seq.tones) if isinstance(seq, TonedIds) and seq.tones else None
            if tones is None or len(tones) != len(ids):
                return None
            feed["tones"] = np.asarray([tones], dtype=np.int64)
        if "sid" in real_in:
            feed["sid"] = np.array([int(speaker_id)], dtype=np.int64)
        # 刻意不喂 net.emb_g.weight：它在 melo 图里是 initializer（微调后的
        # 257 行已烘焙进图），虽然 session.get_inputs() 会把它列成可覆盖输入，
        # 但 quantize_static 的内部会话不接受覆盖（Invalid input name）。
        # sid=speaker_id 直接选中内置行，校准结果一致。
        return {k: v for k, v in feed.items() if k in real_in}

    data: list[dict] = []
    seen_keys: set[tuple] = set()
    for sent in sentences:
        feed = _feed_for(sent)
        if feed is None:
            continue
        key = tuple(int(v) for v in feed["x"].reshape(-1)[:32])
        if key in seen_keys:
            continue
        seen_keys.add(key)
        data.append(feed)
    # 弱音/静音校准帧（P1 复审）：标点短句经声码器输出近静音波形，
    # 覆盖低电平激活分布。
    _n_weak = 0
    for weak in (",", "。", "，。", "…"):
        feed = _feed_for(weak)
        if feed is None:
            continue
        key = ("weak",) + tuple(int(v) for v in feed["x"].reshape(-1)[:32])
        if key in seen_keys:
            continue
        seen_keys.add(key)
        data.append(feed)
        _n_weak += 1
    if len(data) < 3:
        raise RuntimeError(f"校准样本不足（{len(data)} 条，至少 3 条）")
    if _n_weak:
        _log(f"校准集补弱音帧 {_n_weak} 条（标点短句 → 近静音激活分布）")

    # ── 量化保护：解码器尾部（P1 复审）＋ 模块级（P2）──────────
    # 尾部 = conv_post + 最后两级上采样 ResBlock（波形保真）；模块级 =
    # dp/sdp/enc_p/enc_q 整体排除（节奏与文本编码承载，int8 量化 dp =
    # 时长损伤——realvoice 快载版实测「吞字更狠、音色偏」的根因）。
    # 两开关独立：exclude_dec_tail 保尾部；exclude_prefixes 保模块。
    nodes_to_exclude: list[str] = []
    try:
        mo = _onnx.load(str(src))
        convs = [n for n in mo.graph.node if n.op_type in op_types]
        tail = [n.name for n in convs if "conv_post" in n.name.lower()]
        idx_re = _re.compile(r"resblocks[./](\d+)")
        tail_from = None
        try:
            cfg = json.loads(Path(config_path).read_text(encoding="utf-8"))
            _m = cfg["model"]
            per_up = len(_m.get("resblock_kernel_sizes") or [])
            n_up = len(_m.get("upsample_rates") or [])
            if per_up > 0 and n_up >= 2:
                tail_from = (n_up - 2) * per_up
        except Exception:  # noqa: BLE001 —— 无 config 按序号分布保守估计
            idxs = sorted({int(m.group(1)) for n in convs
                           for m in [idx_re.search(n.name)] if m})
            if len(idxs) >= 3:
                tail_from = int(idxs[-1] * 2 // 3) + 1
        if tail_from is not None:
            tail += [n.name for n in convs
                     if (m := idx_re.search(n.name))
                     and int(m.group(1)) >= tail_from]
        if exclude_prefixes:
            prot = [n.name for n in convs
                    if any("/" + pref + "/" in n.name.replace(chr(92), "/")
                           or n.name.lower().startswith(pref.lower())
                           for pref in exclude_prefixes)]
            tail += prot
            if prot:
                _log(f"量化保护（模块级）：{', '.join(exclude_prefixes)} "
                     f"{len(prot)} 个节点不量化")
        nodes_to_exclude = sorted({t for t in tail if t})
        if nodes_to_exclude and exclude_dec_tail:
            _log(f"量化保护：排除 {len(nodes_to_exclude)} 个 Conv 节点"
                 "（解码器尾部 + 模块级保护不量化）")
    except Exception as e:  # noqa: BLE001 —— 保护失败退回全图量化
        _log(f"量化保护计算失败（退回全图量化）：{e}")
        nodes_to_exclude = []

    class _Reader(CalibrationDataReader):
        def __init__(self, rows: list[dict]) -> None:
            self._rows = rows
            self._i = 0

        def get_next(self):  # noqa: ANN201 —— ORT 的鸭子类型接口
            if self._i >= len(self._rows):
                return None
            row = self._rows[self._i]
            self._i += 1
            return row

        def rewind(self) -> None:
            self._i = 0

    out = Path(dst)
    out.parent.mkdir(parents=True, exist_ok=True)
    quantize_static(
        str(src), str(out), _Reader(data),
        quant_format=QuantFormat.QOperator,
        activation_type=QuantType.QUInt8,
        weight_type=QuantType.QInt8,
        op_types_to_quantize=list(op_types),
        per_channel=per_channel,
        reduce_range=False,
        nodes_to_exclude=(nodes_to_exclude or None),
        use_external_data_format=False,
    )
    from .onnx_compat import describe, unsafe_ops

    bad = unsafe_ops(out)
    if bad:
        out.unlink(missing_ok=True)
        raise RuntimeError("静态量化产物仍不可用于手机端：" + describe(bad))
    return {"onnx": str(out), "bytes": out.stat().st_size,
            "src_bytes": Path(src).stat().st_size,
            "op_types": list(op_types), "calib": len(data),
            "excluded_nodes": len(nodes_to_exclude)}
