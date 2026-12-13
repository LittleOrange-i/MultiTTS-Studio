#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""交付态采样参数 A/B 扫描：用实测数据回答两个悬而未决的标定问题。

    python engine/ab_synth_params.py --model build/<code>/models/<code>/model.onnx \
        --base-dir build/<code>/models/<code> --sid 174 \
        [--ref ref.wav] [--out-csv ab.csv] [--save-wavs outdir]

回答的问题（P2-1 / P2-D，2026-11-21 审查遗留的 A/B 验证）：

1. **length_scale 是否系统性改变 F0？** build.calibrate_synth_params 在
   "合成 F0 低于目标"时增大 length_scale（最高 1.2）来"补偿音区"。VITS 中
   length_scale 只缩放时长预测器输出（语速），机理上**不改基频**。本脚本对
   同一模型扫 length_scale ∈ {1.0, 1.1, 1.15, 1.2}，逐档测句间 F0 中位数：
   若 F0 不随 length_scale 单调上升（预期如此），该补偿分支应删除；
   若实测确有系统性抬升，则保留并把注释改为"韵律/节奏调整"。

2. **noise_scale 对 F0 方差/音区覆盖的真实方向？** 标定在高音目标时把
   noise_scale 0.667 → 0.8（放大先验采样方差）。扫描 noise_scale ∈
   {0.5, 0.667, 0.8, 1.0}，逐档测句间 F0 中位数与标准差、帧能量变异系数、
   高频占比 —— 用分布统计（而非单点听感）确认"放大方差是否真的带来更高
   /更稳的音区覆盖"，为标定方向提供数据锚点。

输出：每档一行的统计表（stdout / 可选 CSV），`--save-wavs` 时把每档合成
音频落盘供盲听 A/B。所有测量都来自真实合成，不猜。

判读指引：
- length_scale 行的 f0_median 列若在 ±0.3 半音内抖动（与单句探针方差同量级）
  → F0 与 length_scale 无关，补偿无效；
- noise_scale 行的 f0_std 随档位单调上升 → "放大方差"方向被证实；
  f0_median 同时上移 → 高音目标取 0.8 的实测收益有了机理解释。
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from mtts_engine.metrics import f0_median, semitones  # noqa: E402
from mtts_engine.vits import TextFrontend, VitsModel  # noqa: E402

PROBE_TEXTS = [
    "百川东到海，何时复西归，少壮不努力，老大徒伤悲。",
    "今天天气很好，我们一起去公园散步，顺便买点水果。",
    "科学技术是第一生产力，学习让我们不断进步。",
    "你吃晚饭了没有？明天要不要一起去爬山？",
    "从北京到上海的高铁大约需要四个半小时。",
]


def frame_energy_cv(wav: np.ndarray, sr: int, frame_ms: int = 30) -> float:
    """帧能量变异系数：>1.5 说明"忽大忽小"（11-13 实测坏模型 1.69 / 底模 0.89）。"""
    x = np.asarray(wav, np.float32).reshape(-1)
    frame = max(1, int(sr * frame_ms / 1000))
    n = x.size // frame
    if n < 10:
        return 0.0
    rms = np.sqrt((x[: n * frame].reshape(n, frame) ** 2).mean(axis=1) + 1e-12)
    return float(rms.std() / (rms.mean() + 1e-12))


def hf_ratio(wav: np.ndarray, sr: int, lo_hz: float = 3000.0) -> float:
    x = np.asarray(wav, np.float32).reshape(-1)
    if x.size < 512:
        return 0.0
    spec = np.abs(np.fft.rfft(x)) ** 2
    freqs = np.fft.rfftfreq(x.size, 1.0 / sr)
    total = float(spec.sum())
    return float(spec[freqs >= lo_hz].sum() / total) if total > 0 else 0.0


def main() -> int:
    ap = argparse.ArgumentParser(description="交付态采样参数 A/B 扫描")
    ap.add_argument("--model", required=True, help="交付态 model.onnx")
    ap.add_argument("--base-dir", required=True, help="tokens.txt / lexicon.txt 所在目录")
    ap.add_argument("--sid", type=int, required=True, help="目标说话人 id")
    ap.add_argument("--ref", default=None, help="参考音频（可选，算与目标的 F0 半音差）")
    ap.add_argument("--noise-scales", default="0.5,0.667,0.8,1.0")
    ap.add_argument("--length-scales", default="1.0,1.1,1.15,1.2")
    ap.add_argument("--noise-scale-w", type=float, default=0.8)
    ap.add_argument("--out-csv", default=None, help="统计结果落盘路径（CSV）")
    ap.add_argument("--save-wavs", default=None, help="每档合成音频落盘目录（盲听用）")
    args = ap.parse_args()

    model = VitsModel(args.model)
    fe = TextFrontend(args.base_dir,
                      punctuation=model.meta.get("punctuation"),
                      add_blank=model.add_blank, model_meta=model.meta)
    nss = [float(x) for x in args.noise_scales.split(",") if x.strip()]
    lss = [float(x) for x in args.length_scales.split(",") if x.strip()]

    ref_f0 = 0.0
    if args.ref:
        from mtts_engine.audio_io import decode
        ref_f0 = f0_median(decode(args.ref, 16000), 16000)
        if ref_f0 > 0:
            print(f"# 参考 F0：{ref_f0:.1f} Hz")

    wavs_dir = Path(args.save_wavs) if args.save_wavs else None
    if wavs_dir:
        wavs_dir.mkdir(parents=True, exist_ok=True)

    rows: list[dict] = []
    for ns in nss:
        for ls in lss:
            f0s, hfs, cvs = [], [], []
            for ti, text in enumerate(PROBE_TEXTS):
                ids = fe(text)
                wav = model.synth(ids, args.sid, noise_scale=ns,
                                  noise_scale_w=args.noise_scale_w,
                                  length_scale=ls)
                f0 = f0_median(wav, model.sample_rate)
                if f0 > 0:
                    f0s.append(f0)
                hfs.append(hf_ratio(wav, model.sample_rate))
                cvs.append(frame_energy_cv(wav, model.sample_rate))
                if wavs_dir:
                    from mtts_engine.audio_io import save_wav
                    save_wav(wavs_dir / f"ns{ns}_ls{ls}_{ti}.wav", wav, model.sample_rate)
            if not f0s:
                rows.append({"noise_scale": ns, "length_scale": ls,
                             "f0_median": 0.0, "f0_std": 0.0,
                             "gap_semitones": 0.0, "energy_cv": 0.0,
                             "hf_ratio": 0.0, "valid": 0})
                continue
            med = float(np.median(f0s))
            rows.append({
                "noise_scale": ns,
                "length_scale": ls,
                "f0_median": round(med, 1),
                "f0_std": round(float(np.std(f0s)), 2),
                "gap_semitones": round(abs(semitones(med, ref_f0)), 2) if ref_f0 > 0 else "",
                "energy_cv": round(float(np.mean(cvs)), 3),
                "hf_ratio": round(float(np.mean(hfs)), 5),
                "valid": len(f0s),
            })

    cols = ["noise_scale", "length_scale", "f0_median", "f0_std",
            "gap_semitones", "energy_cv", "hf_ratio", "valid"]
    print("\t".join(cols))
    for r in rows:
        print("\t".join(str(r[c]) for c in cols))

    if args.out_csv:
        with open(args.out_csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            w.writerows(rows)
        print(f"# 已写 {args.out_csv}", file=sys.stderr)

    # ── 自动判读（同样的结论人工也能从表里读出，这里给出直接答案）──
    print("\n# 判读", file=sys.stderr)
    by_ls = {}
    for r in rows:
        by_ls.setdefault(r["length_scale"], []).append(r["f0_median"])
    ls_meds = {ls: float(np.median(v)) for ls, v in by_ls.items() if v}
    if len(ls_meds) >= 3:
        vals = list(ls_meds.values())
        span = (max(vals) - min(vals)) / max(min(vals), 1e-9)
        monotonic = all(ls_meds[a] <= ls_meds[b] + 1e-6
                        for a, b in zip(sorted(ls_meds), sorted(ls_meds)[1:]))
        if span < 0.02:
            print(f"# length_scale：F0 变化 {span:.2%}（噪声级）→ 补偿分支无效，建议删除（P2-1）",
                  file=sys.stderr)
        elif monotonic and span >= 0.05:
            print(f"# length_scale：F0 随档位单调上升 {span:.2%} → 存在系统性抬升，"
                  "保留补偿并改注释为韵律调整", file=sys.stderr)
        else:
            print(f"# length_scale：F0 变化 {span:.2%}、非单调 → 在单句探针方差内，"
                  "无系统性抬升，建议删除补偿", file=sys.stderr)
    by_ns = {}
    for r in rows:
        by_ns.setdefault(r["noise_scale"], []).append(r["f0_std"])
    ns_stds = {ns: float(np.median(v)) for ns, v in by_ns.items() if v}
    if len(ns_stds) >= 3:
        trend = [ns_stds[k] for k in sorted(ns_stds)]
        if all(a <= b + 1e-6 for a, b in zip(trend, trend[1:])):
            print(f"# noise_scale：句间 F0 标准差随档位单调上升 {trend} → "
                  "'放大方差'方向被证实", file=sys.stderr)
        else:
            print(f"# noise_scale：句间 F0 标准差 {trend} 无单调趋势 → "
                  "标定收益需靠盲听确认", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
