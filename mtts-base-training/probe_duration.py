#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""试听样 <1s 诊断探针：在训练机包根目录运行 `python probe_duration.py`。

四步定位「loss 正常但 sample 不满 1 秒」：
  1. logs/<m>/sample_*.wav 的真实时长与峰值幅度（先排除"听感误判/音量低"）；
  2. 验证集前几条句子的真实时长（对照组）；
  3. 用最新 G checkpoint 对第 1 条验证句做推理：打印 token 数、预测帧数
     （换算秒）、真实时长，noise_scale_w 取 0 与 0.8 各跑一次
     （w=0 看学到的均值时长，w=0.8 看随机采样路径）；
  4. 对一小批验证样本跑一次训练态 forward，检查对齐质量：
     sum(attn) 是否 ≈ 真实音频帧数（若 ≈ token 数 = 对齐塌缩，dp 被教坏）。
"""
import glob
import os
import sys

import torch
import soundfile as sf

import utils
from data_utils import TextAudioSpeakerLoader, TextAudioSpeakerCollate
from models import SynthesizerTrn
from text.symbols import symbols
from torch.utils.data import DataLoader

MODEL_DIR = sys.argv[1] if len(sys.argv) > 1 else "logs/aishell3_22050"
CONFIG = sys.argv[2] if len(sys.argv) > 2 else "configs/aishell3_22050.json"
SR, HOP = 22050, 256


def frames_to_sec(n):
    return n * HOP / SR


def main():
    hps = utils.get_hparams_from_file(CONFIG)

    # ── 1) 试听样实况 ──────────────────────────────────────────────
    print("=" * 60)
    print("[1] 试听样时长/峰值")
    for f in sorted(glob.glob(os.path.join(MODEL_DIR, "sample_*.wav"))):
        info = sf.info(f)
        x, _ = sf.read(f)
        print(f"  {os.path.basename(f)}: {info.duration:.2f}s, "
              f"峰值 {abs(x).max():.4f}, RMS {x.std():.4f}")

    # ── 2) 验证集真实时长 ─────────────────────────────────────────
    print("=" * 60)
    print("[2] 验证集前 5 句真实时长")
    val_lines = open(hps.data.validation_files, encoding="utf-8").read().splitlines()[:5]
    for line in val_lines:
        wav, sid, text = line.split("|")[0], line.split("|")[1], line.split("|")[2]
        d = sf.info(wav).duration
        n_tok = len(text.split())
        print(f"  {os.path.basename(wav)} sid={sid}: {d:.2f}s, {n_tok} tokens")
        print(f"    音素: {text[:60]}…")

    # ── 建模型 ────────────────────────────────────────────────────
    ckpts = sorted(glob.glob(os.path.join(MODEL_DIR, "G_*.pth")),
                   key=lambda f: int("".join(filter(str.isdigit, os.path.basename(f)))))
    assert ckpts, f"{MODEL_DIR} 下没有 G_*.pth"
    latest = ckpts[-1]
    print("=" * 60)
    print(f"[加载] {latest}")
    net_g = SynthesizerTrn(len(symbols), hps.data.filter_length // 2 + 1,
                           hps.train.segment_size // hps.data.hop_length,
                           n_speakers=hps.data.n_speakers, **hps.model).cuda()
    utils.load_checkpoint(latest, net_g)
    net_g.eval()

    ds = TextAudioSpeakerLoader(hps.data.validation_files, hps.data)
    loader = DataLoader(ds, batch_size=4, shuffle=False, num_workers=0,
                        collate_fn=TextAudioSpeakerCollate())

    # ── 3) 推理时长对比 ───────────────────────────────────────────
    print("=" * 60)
    print("[3] 推理时长（第 1 条验证句）")
    for (x, x_lengths, spec, spec_lengths, y, y_lengths, speakers) in loader:
        x1 = x[:1].cuda(); xl1 = x_lengths[:1].cuda(); spk1 = speakers[:1].cuda()
        with torch.no_grad():
            for nsw in (0.0, 0.8):
                y_hat, _, mask, *_ = net_g.infer(
                    x1, xl1, sid=spk1, noise_scale=0.667,
                    length_scale=1.0, noise_scale_w=nsw, max_len=None)
                frames = int(mask.sum([1, 2])[0])
                peak = float(y_hat.abs().max())
                print(f"  noise_scale_w={nsw}: {x1.shape[1]} tokens → "
                      f"预测 {frames} 帧 = {frames_to_sec(frames):.2f}s, 峰值 {peak:.3f}")
        break

    # ── 4) 对齐质量（训练态 forward）──────────────────────────────
    print("=" * 60)
    print("[4] 对齐检查：对齐总帧应 ≈ spec 帧数；若 == token 数 = 塌缩")
    for (x, x_lengths, spec, spec_lengths, y, y_lengths, speakers) in loader:
        (x, x_lengths, spec, spec_lengths,
         y, y_lengths, speakers) = (x.cuda(), x_lengths.cuda(), spec.cuda(),
                                    spec_lengths.cuda(), y.cuda(),
                                    y_lengths.cuda(), speakers.cuda())
        with torch.no_grad():
            _, _, attn, _, _, y_mask, _ = net_g(
                x, x_lengths, spec, spec_lengths, sid=speakers)
        w = attn.sum(2).squeeze(1)          # [b, t_x] 每 token 对齐帧数
        for i in range(w.shape[0]):
            t_x = int(x_lengths[i]); frames = int(spec_lengths[i])
            tot = int(w[i].sum()); mean = float(w[i].mean()); mx = int(w[i].max())
            print(f"  样本{i}: tokens={t_x}, spec帧数={frames} "
                  f"({frames_to_sec(frames):.2f}s), 对齐总帧={tot}, "
                  f"每token均值={mean:.1f}, 最大={mx}")
        break
    print("=" * 60)
    print("[判读] [4] 对齐总帧 ≈ spec 帧数 → 对齐健康，问题在 dp 推理路径；")
    print("       [4] 对齐总帧 == token 数 → 时长监督塌缩（spec 帧数==token 数时")
    print("       约束 DP 唯一可行解就是对角线，见 [5] 定位 spec 为什么这么短）。")

    # ── 5) spec 缓存取证 ──────────────────────────────────────────
    print("=" * 60)
    print("[5] spec 缓存取证（对比 缓存 spec vs 现场重算 STFT vs 音频真实帧数）")
    from mel_processing import spectrogram_torch
    cache_on = os.environ.get("MTTS_SPEC_CACHE", "1")
    print(f"  MTTS_SPEC_CACHE={cache_on}, MTTS_SPEC_DTYPE="
          f"{os.environ.get('MTTS_SPEC_DTYPE', 'fp16(默认)')}")
    checked = 0
    for line in open(hps.data.validation_files, encoding="utf-8").read().splitlines():
        if checked >= 4:
            break
        parts = line.split("|")
        wav_path, text = parts[0], parts[2]
        n_tok = len(text.split())
        cache_f = wav_path.replace(".wav", ".spec.pt")
        audio, sr = sf.read(wav_path, dtype="float32")
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        real_frames = 1 + int(len(audio)) // HOP
        if os.path.exists(cache_f):
            cached = torch.load(cache_f, map_location="cpu").float()
            kb = os.path.getsize(cache_f) / 1024
            print(f"  {os.path.basename(wav_path)}: 音频 {len(audio)/SR:.2f}s "
                  f"→ 真实帧 ≈{real_frames}, token={n_tok}")
            print(f"    缓存 {kb:.0f}KB shape={tuple(cached.shape)}  "
                  f"{'⚠️ 帧数≠真实帧数!' if cached.shape[1] != real_frames else '✓ 帧数一致'}")
            fresh = spectrogram_torch(torch.from_numpy(audio).unsqueeze(0),
                                      1024, SR, 256, 1024, center=False).squeeze(0)
            same_shape = fresh.shape == cached.shape
            diff = float((fresh - cached).abs().max()) if same_shape else float("nan")
            print(f"    现场重算 shape={tuple(fresh.shape)}, 与缓存逐点最大差={diff:.4g}")
        else:
            print(f"  {os.path.basename(wav_path)}: 无缓存文件（会现场算）")
        checked += 1


if __name__ == "__main__":
    main()
