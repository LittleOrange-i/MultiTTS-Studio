#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""音色匹配能力自检：回答「这个底模能不能表达这段参考音频」以及「度量可不可信」。

    python engine/diagnose_voice_match.py --audio "ref.mp3" --base-dir "path/to/model_dir"

做四件事，全部基于真实合成与真实测量，不猜：
1. 参考音频的真实音高（pyin + 自相关双验证）；
2. 底模全部说话人的音高分布 → 判定音区是否可达；
3. **度量有效性检验**：用底模自己的一句话合成、换另一句话查询，
   看能否召回同一个 sid —— 召回失败则说明度量在此场景不可用；
4. 给出结论与建议（换素材 / 换底模 / 必须微调）。

这个脚本的存在意义：上一轮我们用了一个**没有区分度**的度量（WavLM 在 8k 窄带下），
导致系统一直报告"余弦 0.9274 匹配良好"，而用户听到的是"完全无关"。
本脚本把这类错误在打包前就暴露出来。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def f0_dual(w, sr):
    """两种方法交叉验证基频，避免单一算法的倍频/半频误判。"""
    import librosa
    f0, _, _ = librosa.pyin(np.asarray(w, np.float32), fmin=60, fmax=600, sr=sr, frame_length=1024)
    v = f0[~np.isnan(f0)]
    pyin = float(np.median(v)) if v.size > 20 else 0.0

    # 自相关
    w2 = np.asarray(w, np.float32)
    frame, hop = 2048, 1024
    out = []
    for i in range(0, max(1, len(w2) - frame), hop):
        x = w2[i:i + frame] * np.hanning(frame)
        ac = np.correlate(x, x, "full")[frame - 1:]
        ac = ac / (ac[0] + 1e-9)
        lo, hi = int(sr / 600), int(sr / 60)
        seg = ac[lo:hi]
        if len(seg) == 0:
            continue
        p = int(np.argmax(seg)) + lo
        if ac[p] > 0.3:
            out.append(sr / p)
    acf = float(np.median(out)) if len(out) > 20 else 0.0
    return pyin, acf


def cepstral_feat(w, sr, model_sr=8000, n_mfcc=20):
    """CMN 倒谱特征（与 mtts_engine.metrics.cepstral_embedding 一致）。"""
    import librosa
    w = np.asarray(w, np.float32).reshape(-1)
    if sr != model_sr:
        w = librosa.resample(w, orig_sr=sr, target_sr=model_sr)
    n_fft = 512 if model_sr >= 8000 else 256
    m = librosa.feature.mfcc(y=w, sr=model_sr, n_mfcc=n_mfcc, n_fft=n_fft,
                             hop_length=max(1, n_fft // 4),
                             fmin=60, fmax=min(3800, model_sr // 2 - 100))
    m = m - m.mean(axis=1, keepdims=True)
    d = librosa.feature.delta(m)
    # 与 metrics.cepstral_embedding 完全一致：CMN 后 m.mean(1) 恒为 0，
    # 保留它只会引入 20 个无效维度，让诊断与生产度量产生偏差。
    v = np.concatenate([m.std(1), d.mean(1)]).astype(np.float32)
    v = (v - v.mean()) / (v.std() + 1e-9)
    return v / (np.linalg.norm(v) + 1e-8)


def main() -> int:
    ap = argparse.ArgumentParser(description="音色匹配能力自检")
    ap.add_argument("--audio", required=True)
    ap.add_argument("--base-dir", required=True, help="底模目录（含 model.onnx/tokens.txt/lexicon.txt）")
    ap.add_argument("--encoder", default="cepstral", choices=["cepstral", "wavlm", "mel"])
    args = ap.parse_args()

    from mtts_engine.audio_io import decode
    from mtts_engine.vits import VitsModel, TextFrontend

    base = Path(args.base_dir)
    # 底模目录里的 onnx 名字不固定（vits-aishell3.onnx / model.onnx / *_int8.onnx），
    # 优先未量化的那个（量化模型的 emb_g 不便做图手术）
    onnx_files = sorted(base.glob("*.onnx"),
                        key=lambda p: ("int8" in p.name.lower(), -p.stat().st_size))
    if not onnx_files:
        print(f"✗ 目录里没有 .onnx：{base}")
        return 1
    onnx_path = onnx_files[0]
    print(f"使用模型：{onnx_path.name}")
    m = VitsModel(onnx_path)
    fe = TextFrontend(base, punctuation=m.meta.get("punctuation"),
                      add_blank=m.add_blank, model_meta=m.meta)
    print(f"底模：{m.n_speakers} 说话人 / {m.sample_rate} Hz / add_blank={m.add_blank}")

    # ── 1. 参考音频音高 ──
    print("\n[1] 参考音频音高（双方法交叉验证）")
    ref = decode(args.audio, 16000)
    pyin, acf = f0_dual(ref, 16000)
    print(f"    pyin={pyin:.1f} Hz   ACF={acf:.1f} Hz   "
          f"{'一致' if abs(pyin-acf) < max(10, pyin*0.08) else '⚠️ 不一致，需人工确认'}")
    ref_f0 = pyin or acf

    # ── 2. 底模音区 ──
    print("\n[2] 底模音区（全部说话人实测）")
    ids_a = fe("今天天气很好，我们一起去公园散步吧。")
    f0s = []
    for sid in range(m.n_speakers):
        w = m.synth(ids_a, sid, noise_scale=0.0, noise_scale_w=0.0)
        f = f0_dual(w, m.sample_rate)[0]
        if f > 0:
            f0s.append(f)
    f0s_arr = np.array(f0s)
    print(f"    F0: min={f0s_arr.min():.1f}  p50={np.median(f0s_arr):.1f}  max={f0s_arr.max():.1f} Hz")
    print(f"    ≥{ref_f0:.0f}Hz 的说话人数：{(f0s_arr >= ref_f0).sum()} / {len(f0s_arr)}")
    gap = 12 * np.log2(ref_f0 / f0s_arr.max()) if ref_f0 > 0 else 0
    reachable = abs(gap) <= 2.0
    print(f"    音区差 {gap:+.1f} 半音 → {'可达' if reachable else '⚠️ 超出底模能力'}")

    # ── 3. 度量有效性（关键）──
    print("\n[3] 度量有效性检验（能否召回同一个说话人）")
    print("    做法：用句子 A 建库，用句子 B 查询同一个 sid，看能否排到第一")
    from mtts_engine.speaker import SpeakerEncoder
    enc = SpeakerEncoder(prefer=args.encoder)
    print(f"    编码器：{enc.describe()}")
    W = np.stack([enc.embed(m.synth(ids_a, s, noise_scale=0.0, noise_scale_w=0.0),
                            m.sample_rate, model_sr=m.sample_rate)
                  for s in range(m.n_speakers)])
    S = W @ W.T
    iu = np.triu_indices(len(W), 1)
    mu, sd = float(S[iu].mean()), float(S[iu].std())
    print(f"    底模内部配对：mu={mu:.4f} sd={sd:.4f}")

    ids_b = fe("科学技术是第一生产力，学习让我们不断进步。")
    probes = list(range(0, m.n_speakers, max(1, m.n_speakers // 5)))[:5]
    hits = 0
    for true_sid in probes:
        q = enc.embed(m.synth(ids_b, true_sid, noise_scale=0.0, noise_scale_w=0.0),
                      m.sample_rate, model_sr=m.sample_rate)
        s = W @ q
        z_self = (s[true_sid] - mu) / sd
        s2 = s.copy()
        s2[true_sid] = -9
        top = int(np.argmax(s2))
        z_best = (s2[top] - mu) / sd
        ok = z_self > z_best + 1.0
        hits += ok
        print(f"      sid={true_sid:3d}: 自身z={z_self:5.2f}  次优(sid={top:3d})z={z_best:5.2f}  "
              f"{'✓ 可辨识' if ok else '✗ 无法辨识'}")
    metric_ok = hits >= max(1, len(probes) // 2)
    print(f"    召回 {hits}/{len(probes)} → 度量{'有效' if metric_ok else '⚠️ 在此场景无效'}")

    # ── 4. 结论 ──
    print("\n" + "=" * 64)
    print("[4] 结论")
    if not metric_ok:
        print("  ✗ 度量无效：无法可靠区分同人与异人。")
        print("    → 优化器没有正确方向，adapt 路线在此底模上不可靠。")
        print("    → 建议换 16kHz 底模，或直接走 finetune 微调。")
    elif not reachable:
        print("  ⚠️ 度量有效，但音区超出底模能力：")
        print(f"     参考 {ref_f0:.1f}Hz vs 底模上限 {f0s_arr.max():.1f}Hz（差 {gap:.1f} 半音）")
        print("    → 即使匹配到最像的音色，音高仍不对，听感会明显不像。")
        print("    → 建议换音区接近的参考音频，或走 finetune。")
    else:
        print("  ✓ 度量有效且音区可达 —— adapt 路线可以使用。")
        print("    请用 make_package.py 打包，并检查 verdict 是否为「匹配良好」")
    print("=" * 64)
    return 0 if (metric_ok and reachable) else 2


if __name__ == "__main__":
    raise SystemExit(main())