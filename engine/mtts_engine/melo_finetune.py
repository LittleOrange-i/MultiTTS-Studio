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
BETAS = (0.8, 0.99)
EPS = 1e-9
LANG_ID = 3            # ZH_MIX_EN（与 sherpa 官方图 lang 常量一致）
DEFAULT_LR = 1e-4
DEFAULT_EPOCHS = 40
TRAIN_NOTE = ("melo 微调口径：44100Hz / 线性谱(2048/512/2048) / segment 16384 / "
              "lang=3(ZH_MIX_EN) / bert 零旁路 / GAN=MPD 随机初始化")


def _log(msg, **kw):
    print(json.dumps({"type": "log", "level": "info", "message": msg, **kw},
                     ensure_ascii=False), flush=True)


def _warn(msg):
    print(json.dumps({"type": "log", "level": "warn", "message": msg},
                     ensure_ascii=False), flush=True)


def _semitones(f1: float, f2: float) -> float:
    return 12.0 * math.log2(max(f1, 1e-6) / max(f2, 1e-6))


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
) -> dict:
    """微调 melo ZH 底模（checkpoint 的 G 权重）→ 新说话人行。"""
    import torch
    from torch.nn import functional as F
    from torch.utils.data import DataLoader, Dataset

    from mtts_engine.vits import TextFrontend
    from mtts_engine.audio_io import decode
    from mtts_engine.metrics import f0_median

    dev = ("cuda" if torch.cuda.is_available() else "cpu") if device == "auto" else device
    _log(f"微调设备：{dev}；{TRAIN_NOTE}")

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
        src = 1  # ZH 真身行（spk2id ZH=1）：新音色从最接近的现有音色出发
        pad = net.emb_g.weight[src:src + 1].repeat(n_new - n_old, 1)
        net.emb_g.weight = torch.nn.Parameter(
            torch.cat([net.emb_g.weight.data, pad], 0))
        _log(f"说话人表 {n_old} → {n_new} 行（新行复制自 ZH 行 {src}）")
    net = net.to(dev)

    # ── 冻结策略 ──
    for name, p in net.named_parameters():
        if name.startswith(("enc_p.", "dp.", "sdp.", "enc_q.")):
            p.requires_grad = False
    emb_params = [net.emb_g.weight]
    other_params = [p for n, p in net.named_parameters()
                    if p.requires_grad and n != "emb_g.weight"]
    opt = torch.optim.AdamW(
        [{"params": emb_params, "lr": lr * 3.0}, {"params": other_params, "lr": lr}],
        betas=BETAS, eps=EPS)
    trainable = sum(p.numel() for p in emb_params + other_params) / 1e6
    total = sum(p.numel() for p in net.parameters()) / 1e6
    _log(f"可训练 {trainable:.1f}M / 总 {total:.1f}M（emb_g ×3lr；冻结 enc_p/dp/sdp/enc_q）")

    # ── 判别器（MPD）随机初始化（checkpoint 无 D；use_spectral_norm 按官方 config）──
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "vendor"))
    from melo.models import MultiPeriodDiscriminator
    _use_sn = bool(json.loads(Path(config_path).read_text(encoding="utf-8"))
                   ["model"].get("use_spectral_norm", False))
    net_d = MultiPeriodDiscriminator(_use_sn).to(dev)
    net_d.train()
    opt_d = torch.optim.AdamW(net_d.parameters(), lr=lr, betas=BETAS, eps=EPS)
    _log(f"判别器（MPD 随机初始化）："
         f"{sum(p.numel() for p in net_d.parameters())/1e6:.1f}M")

    # ── 前端 ──
    fe = TextFrontend(base_model_dir, punctuation=None, add_blank=True)
    _log(f"前端：mode={fe.mode} tokens={len(fe.tokens)}")

    # ── 语料 → 训练行（音频与文本按原始顺序一一对应，任何一侧失败同弃）──
    from melo.mel_processing import spectrogram_torch, mel_spectrogram_torch
    from melo import commons as mcommon
    from melo.losses import (kl_loss, feature_loss, generator_loss,
                             discriminator_loss)

    rows: list[dict] = []
    kept = dropped = 0
    rms_vals: list[float] = []
    staged: list[tuple[str, np.ndarray]] = []
    for wv, text in zip(corpus_wavs, corpus_texts):
        try:
            w = decode(wv, SR)
        except Exception as e:  # noqa: BLE001
            _warn(f"跳过无法解码语料 {wv}：{e}")
            dropped += 1
            continue
        if not (min_s <= len(w) / SR <= max_s):
            dropped += 1
            continue
        ids, tones = fe.encode(text)
        if not ids or len(ids) < 4:
            dropped += 1
            continue
        staged.append((text, w))
        rms_vals.append(float(np.sqrt(np.mean(np.square(w)))))
    if len(staged) < 5:
        raise RuntimeError(f"有效语料仅 {len(staged)} 条（≥5 才可训练）")
    target_rms = float(np.median(rms_vals))
    f0s: list[float] = []
    for text, w in staged:
        w = w * (target_rms / max(float(np.sqrt(np.mean(np.square(w)))), 1e-9))
        ids, tones = fe.encode(text)
        rows.append({"wav": w.astype(np.float32), "ids": ids, "tones": tones})
        f = f0_median(w, SR)
        if f > 0:
            f0s.append(f)
        kept += 1
    median_f0 = float(np.median(f0s)) if f0s else 0.0
    _log(f"语料：{kept} 条 / 剔除 {dropped}；F0 中位 {median_f0:.1f}Hz"
         + (f"（参考 {target_f0:.1f}Hz，Δ{abs(_semitones(median_f0, target_f0)):.2f} 半音）"
            if f0s and target_f0 > 0 else ""))

    class MeloDS(Dataset):
        def __len__(self):
            return len(rows)

        def __getitem__(self, i):
            r = rows[i]
            w = torch.from_numpy(r["wav"]).unsqueeze(0)
            spec = spectrogram_torch(w, N_FFT, SR, HOP, WIN, center=False).squeeze(0)
            return {"spec": spec, "wav": w.squeeze(0),
                    "ids": torch.LongTensor(r["ids"]),
                    "tones": torch.LongTensor(r["tones"])}

    def collate(batch):
        max_spec = max(b["spec"].shape[-1] for b in batch)
        max_len = max(b["ids"].shape[0] for b in batch)
        out = {"spec": torch.zeros(len(batch), N_FFT // 2 + 1, max_spec),
               "wav": torch.zeros(len(batch), max(b["wav"].shape[-1] for b in batch)),
               "sid": torch.LongTensor([new_sid] * len(batch)),
               "text": torch.zeros(len(batch), max_len, dtype=torch.long),
               "tones": torch.zeros(len(batch), max_len, dtype=torch.long),
               "text_len": torch.LongTensor([b["ids"].shape[0] for b in batch]),
               "spec_len": torch.LongTensor([b["spec"].shape[-1] for b in batch])}
        for i, b in enumerate(batch):
            out["spec"][i, :, : b["spec"].shape[-1]] = b["spec"]
            out["wav"][i, : b["wav"].shape[-1]] = b["wav"]
            out["text"][i, : b["ids"].shape[0]] = b["ids"]
            out["tones"][i, : b["tones"].shape[0]] = b["tones"]
        return out

    dl = DataLoader(MeloDS(), batch_size=batch_size, shuffle=True,
                    collate_fn=collate, drop_last=False)

    # ── 探针（交付参数合成 → F0 gap / ASR CER，与手机口径同源）──
    probe_text, _probe_w = staged[0]
    probe_ids, probe_tones = fe.encode(probe_text)
    probe_sid = torch.LongTensor([new_sid])
    cer_strikes: list[float] = []
    asr = None
    if asr_data_dir:
        try:
            from mtts_engine import asr as asr_mod
            asr = asr_mod.try_load(asr_data_dir)
        except Exception as e:  # noqa: BLE001
            _warn(f"ASR 加载失败，可懂度探针跳过：{e}")
    from mtts_engine.audio_io import resample as _rs
    from mtts_engine.util import cer as _cer_fn, norm_zh as _norm_zh

    @torch.no_grad()
    def _probe(tag: str) -> tuple[float, float | None]:
        net.eval()
        x = torch.LongTensor([probe_ids]).to(dev)
        xl = torch.LongTensor([len(probe_ids)]).to(dev)
        tn = torch.LongTensor([probe_tones]).to(dev)
        lg = torch.full_like(tn, LANG_ID)
        o = net.infer(x, xl, probe_sid.to(dev), tn, lg,
                      torch.zeros(1, 1024, L_ := x.shape[1], device=dev),
                      torch.zeros(1, 768, L_, device=dev),
                      noise_scale=0.667, length_scale=1.0, noise_scale_w=0.8,
                      max_len=None, sdp_ratio=0.0)
        if isinstance(o, tuple):  # 官方 infer 返回 (o, attn, y_mask, stats)
            o = o[0]
        w = o[0, 0].float().cpu().numpy()
        f0 = f0_median(w, SR)
        gap = (abs(_semitones(f0, target_f0))
               if (f0 > 0 and target_f0 > 0) else 999.0)
        cer = None
        if asr is not None and w.size > 1600:
            w16 = _rs(w, SR, 16000)
            hyp = asr_mod.clean_text(asr.transcribe(w16))
            cer = _cer_fn(_norm_zh(hyp), _norm_zh(probe_text))
        _log(f"探针[{tag}] F0 {f0:.1f}Hz gap {gap:.2f} 半音"
             + (f" CER {cer:.3f}" if cer is not None else ""),
             metrics={"probe_f0": round(float(f0), 1), "probe_gap": round(gap, 3),
                      "probe_cer": round(float(cer), 4) if cer is not None else None})
        net.train()
        return gap, cer

    # ── 训练循环（官方损失口径）──
    net.train()
    probe_every = max(4, epochs // 6)
    best = {"gap": None, "cer": None, "state": None, "d_state": None, "ep": 0}
    losses_hist: list[float] = []
    t0 = time.time()
    g_path = Path(out_dir) / "G_melo_ft.pth"
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    max_gap = 1.0      # 音区达标线（半音）
    cer_block = 0.6    # 可懂度熔断线
    ep = 0

    for ep in range(1, epochs + 1):
        net.train()
        run = 0.0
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
            loss_mel = F.l1_loss(y_mel, y_hat_mel) * C_MEL
            loss_kl = kl_loss(z_p, logs_q, m_p, logs_p, y_mask) * C_KL
            loss_dur = torch.sum(l_length.float())
            loss = loss_mel + loss_kl + loss_dur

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

            opt.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(
                [p for g_ in opt.param_groups for p in g_["params"]], 100.0)
            opt.step()
            run += float(loss.item())
            nb += 1
        losses_hist.append(round(run / max(nb, 1), 3))
        if ep == 1 or ep % 2 == 0:
            _log(f"epoch {ep}/{epochs} loss {losses_hist[-1]:.3f} "
                 f"({time.time() - t0:.0f}s)")
        if ep % probe_every == 0 or ep == epochs:
            gap, cer = _probe(f"ep{ep}")
            better = (
                best["state"] is None
                or (cer is not None and (best["cer"] is None or cer < best["cer"]))
                or (cer is None and target_f0 > 0 and gap < (best["gap"] or 999)))
            if better:
                best = {"gap": gap, "cer": cer, "ep": ep,
                        "state": {k: v.detach().cpu().clone()
                                  for k, v in net.state_dict().items()},
                        "d_state": {k: v.detach().cpu().clone()
                                    for k, v in net_d.state_dict().items()}}
            if cer is not None:
                if cer >= cer_block:
                    cer_strikes.append(cer)
                    if (len(cer_strikes) >= 2
                            and all(c >= cer_block for c in cer_strikes[-2:])):
                        raise RuntimeError(
                            f"可懂度熔断：探针 CER 连续 ≥{cer_block}"
                            f"（{cer_strikes[-2:]}）——发音糊化，"
                            "请减少轮数或降低学习率后重试")
                elif cer_strikes:
                    cer_strikes.clear()
            if (target_f0 > 0 and gap <= max_gap and ep >= min(epochs, 12)):
                _log(f"音区达标（gap {gap:.2f} ≤ {max_gap}）于 epoch {ep}，提前收敛")
                break

    if best["state"] is not None and best["ep"] != ep:
        net.load_state_dict({k: v.to(dev) for k, v in best["state"].items()})
        if best.get("d_state") is not None:
            net_d.load_state_dict({k: v.to(dev) for k, v in best["d_state"].items()})
        _log(f"已恢复最优权重（epoch {best['ep']} gap {best['gap']:.2f} "
             f"cer {best['cer']}）")

    torch.save({"model": net.state_dict(), "discriminator": net_d.state_dict(),
                "iteration": ep, "new_sid": new_sid}, str(g_path))
    _log(f"微调权重已保存：{g_path}")
    return {
        "g_pth": str(g_path), "new_sid": new_sid,
        "n_speakers": int(net.emb_g.weight.shape[0]),
        "epochs": ep, "losses": losses_hist, "best_epoch": best["ep"],
        "probe_gap": best["gap"], "probe_cer": best["cer"],
        "samples": kept, "device": dev,
        "seconds": round(time.time() - t0, 1),
    }


class _ExportWrap(torch.nn.Module):
    """infer 包装：language 固定、bert 零旁路 —— 与端侧 sherpa 加载口径一致。"""

    def __init__(self, net, lang_id=LANG_ID):
        super().__init__()
        self.net = net
        self.lang_id = lang_id

    def forward(self, x, x_lengths, tones, sid, noise_scale, length_scale,
                noise_scale_w):
        lang = torch.full_like(tones, self.lang_id)
        # infer 返回 (o, attn, y_mask, (z, z_p, m_p, logs_p))：只取首元素 o（波形）。
        # 返回整个元组会把 6 个中间张量暴露为 graph 输出，端侧可用包口径仅 y，
        # 多输出 + 输入名不符曾导致手机端导入闪退（2026-12-07 排查）。
        return self.net.infer(
            x, x_lengths, sid, tones, lang,
            torch.zeros(x.shape[0], 1024, x.shape[1]),
            torch.zeros(x.shape[0], 768, x.shape[1]),
            noise_scale=noise_scale, length_scale=length_scale,
            noise_scale_w=noise_scale_w, max_len=None,
            sdp_ratio=0.0)[0]


def melo_export_onnx(
    g_pth: str | Path,
    config_path: str | Path,
    out_path: str | Path,
    *,
    speaker_id: int,
    sample_rate: int = SR,
    opset: int = 13,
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
    wrap = _ExportWrap(net)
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
    # 仅 n_speakers / speaker_id 按微调包实际行数与目标音色填写——
    # 应用层按 model_type/comment 分发引擎路径，自造键（mtts_speaker_id 等）
    # 无消费方且曾伴随导入闪退，勿再加回
    meta = {
        "model_type": "melo-vits", "comment": "melo", "version": "2",
        "language": "Chinese + English", "add_blank": "1",
        "n_speakers": str(rows), "jieba": "1",
        "sample_rate": str(sample_rate), "bert_dim": "1024",
        "ja_bert_dim": "768", "speaker_id": str(speaker_id),
        "lang_id": str(LANG_ID), "tone_start": "0",
        "url": "https://github.com/myshell-ai/MeloTTS", "license": "MIT license",
        "description": "MeloTTS is a high-quality multi-lingual "
                       "text-to-speech library by MyShell.ai",
    }
    for k, v in meta.items():
        e = mo.metadata_props.add()
        e.key, e.value = k, v
    onnx.save(mo, str(out))
    return {"onnx": str(out), "bytes": out.stat().st_size,
            "meta": meta, "n_speakers": rows}
