# -*- coding: utf-8 -*-
"""MultiTTS Studio 参考音频 / 合成音频降噪（默认开启，零新增依赖）。

## 为什么需要这一层

IndexTTS-2.5 **没有**内置降噪：官方 `infer_v2_5.py` 的
`_load_and_cut_audio()` 只做 `librosa.load` + 15 秒截断，参考音频会被直接送进
wav2vec2-BERT（音色条件）、CAMPPlus（全局 style）、ref_mel 与情感编码器。
也就是说，参考音频里的背景音乐 / 环境噪声会被当作「音色的一部分」克隆进结果。

实测（2026-11-12，用户样例）：

| 文件 | 噪声底 | SNR | 削波 |
|---|---|---|---|
| `御姐 (1).wav`（原始参考，含持续背景声） | -40.8 dBFS | 32.0 dB | 0% |
| 用它合成的试听样例 | **-26.8 dBFS** | **23.4 dB** | **3.4%** |
| 换成干净参考后合成的样例 | -90.4 dBFS | 71.8 dB | 0% |

因此噪声是**参考音频带入并被模型放大**的，不是声码器的固有缺陷；
只在输出端补救为时已晚 —— 必须**在克隆前先净化参考音频**，
再对产物做轻量后处理（去直流 / 去低频轰鸣 / 去削波 / 轻度谱门）。

## 算法（纯 numpy + scipy + soundfile）

1. 去直流、插值修复削波、70 Hz 高通（去掉次声轰鸣与直流漂移）；
2. STFT 后按「每个频点、每 0.8 秒窗口的 20 分位数」估计**时变噪声谱**
   —— 对持续背景音乐比「固定取最安静 10% 帧」更稳，也不会把语音谐波当成噪声；
3. Wiener 型软增益 `1 - strength * (noise/mag)^2`，频域/时域高斯平滑，
   避免谱减法常见的「音乐噪声」；
4. ISTFT 后保持原有响度、峰值限幅，写回 PCM_16 WAV。

`strength` 默认：参考音频 0.85（激进，因为噪声会进入音色条件）、
输出音频 0.55（保守，避免损伤合成语音的齿音与尾音）。

## 默认启用方式

模块只认一个开关：环境变量 `MTTS_DENOISE`（**未设置 = 开启**）。
置 `0 / false / off / no` 才关闭。应用设置页的「参考音频自动降噪」
开关最终也是写这个值；命令行可单独用 `--no-denoise` 覆盖。

作为脚本直接调用（也可被 `mt_synth.py` / `mt_corpus.py` 按文件路径 import）：

    python denoise.py input.wav output.wav --stage reference
    python denoise.py input.wav output.wav --stage output --strength 0.55
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal as sig
from scipy.ndimage import gaussian_filter

# 未显式关闭即开启（settings.json 的 denoise_enabled 默认 true）
_DISABLE_VALUES = {"0", "false", "off", "no", "disabled"}
# 参数网格实测（analysis/denoise_grid_20261112.py，2026-11-12，用户样例）：
# 参考音频用 2.5 倍噪声谱 / 40 分位 / floor 0.03 → 噪声底 -40.8 → -62.0 dBFS
# （+21 dB），活跃语音段 100~4000Hz 谱形状相关 0.9978；
# 输出音频更保守，避免在干净样例上反而引入门限抖动。
DEFAULT_STRENGTH = {"reference": 0.90, "output": 0.55}
DEFAULT_FLOOR = {"reference": 0.03, "output": 0.15}
DEFAULT_NOISE_SCALE = {"reference": 2.5, "output": 1.8}
DEFAULT_PROFILE_PCT = {"reference": 40.0, "output": 35.0}


def enabled() -> bool:
    """`MTTS_DENOISE` 未设置或为其它值 → 开启；显式置 0/false/off/no → 关闭。"""
    return os.environ.get("MTTS_DENOISE", "1").strip().lower() not in _DISABLE_VALUES


def _frame_rms(x: np.ndarray, n: int = 1024, hop: int = 256) -> np.ndarray:
    if len(x) < n:
        return np.array([np.sqrt(np.mean(x ** 2))])
    fr = np.lib.stride_tricks.sliding_window_view(x, n)[::hop]
    return np.sqrt(np.mean(fr ** 2, axis=1))


def noise_metrics(x: np.ndarray) -> dict:
    """噪声底 / SNR / 削波率。口径与 analysis/noise_audit_20261112.py 一致。"""
    rms = _frame_rms(x)
    if rms.size == 0:
        return {"noise_floor_dbfs": -240.0, "snr_db": 0.0}
    k = max(1, int(0.10 * rms.size))
    nf = float(np.sqrt(np.mean(np.sort(rms)[:k] ** 2)))
    act = float(np.sqrt(np.mean(np.sort(rms)[int(0.75 * rms.size):] ** 2)))
    return {
        "noise_floor_dbfs": float(round(20 * np.log10(nf + 1e-12), 2)),
        "snr_db": float(round(20 * np.log10((act + 1e-12) / (nf + 1e-12)), 2)),
        "clip_pct": float(round(100 * float(np.mean(np.abs(x) > 0.99)), 3)),
        "rms": float(round(float(np.sqrt(np.mean(x ** 2))), 5)),
        "peak": float(round(float(np.max(np.abs(x))), 4)),
    }


def _declip(x: np.ndarray, thr: float = 0.985, max_run: int = 96) -> int:
    """把「削平」的短平台插值还原成波形，返回修复的采样点数。

    只对 <= max_run 的连续平台动手；长平台（真方波/严重过载）不猜，
    交由后面的峰值归一化处理，避免造出虚假的低频。
    """
    bad = np.abs(x) >= thr
    if not bad.any():
        return 0
    padded = np.concatenate(([False], bad, [False]))
    edges = np.flatnonzero(padded[1:] != padded[:-1])
    fixed = 0
    for s, e in zip(edges[::2], edges[1::2]):
        if e - s > max_run or s == 0 or e >= len(x):
            continue
        x[s:e] = np.interp(np.arange(s, e), [s - 1, e], [x[s - 1], x[e]])
        fixed += e - s
    return fixed


def _noise_profile(mag: np.ndarray, sr: int, hop: int,
                   win_s: float = 0.8, pct: float = 20.0) -> np.ndarray:
    """每个频点、每个时间窗取低分位数 → 时变背景噪声谱，再插值回每帧。"""
    n_bins, n_frames = mag.shape
    win = max(6, int(win_s * sr / hop))
    step = max(1, win // 2)
    starts = list(range(0, n_frames, step))
    if starts[-1] + step < n_frames:
        starts.append(n_frames - win if n_frames > win else 0)
    starts = sorted(set(max(0, min(s, max(0, n_frames - 1))) for s in starts))
    blocks = []
    centers = []
    for s in starts:
        blk = mag[:, s:s + win]
        if blk.shape[1] == 0:
            continue
        blocks.append(np.percentile(blk, pct, axis=1))
        centers.append(min(s + (blk.shape[1] - 1) / 2, n_frames - 1))
    if not blocks:
        return np.percentile(mag, pct, axis=1, keepdims=True) * np.ones((1, n_frames))
    prof = np.stack(blocks, axis=1)
    prof = gaussian_filter(prof, sigma=(1.0, 0.8), mode="nearest")
    centers = np.asarray(centers, dtype=np.float64)
    # 逐频点线性插值（n_bins ≈ 1~2k，几十毫秒内完成）
    idx = np.arange(n_frames)
    out = np.empty_like(mag)
    for k in range(n_bins):
        out[k] = np.interp(idx, centers, prof[k])
    return out


def denoise_array(x: np.ndarray, sr: int, *, stage: str = "reference",
                  strength: float | None = None, floor: float | None = None,
                  declip: bool = True, noise_scale: float | None = None,
                  exponent: float = 2.0, profile_pct: float | None = None) -> tuple[np.ndarray, dict]:
    """降噪核心；输入输出均为 float64 单声道，长度不变。

    `noise_scale` / `exponent` / `profile_pct` 用于按素材调强度：
    gain = 1 - strength * ((noise_scale * noise) / mag) ** exponent。
    参数缺省时按 stage 取 `DEFAULT_*`（默认开启路径只传 stage）。
    """
    if stage not in DEFAULT_STRENGTH:
        raise ValueError(f"stage 必须是 reference/output，当前 {stage!r}")
    strength = float(DEFAULT_STRENGTH[stage] if strength is None else strength)
    floor = float(DEFAULT_FLOOR[stage] if floor is None else floor)
    noise_scale = float(DEFAULT_NOISE_SCALE[stage] if noise_scale is None else noise_scale)
    profile_pct = float(DEFAULT_PROFILE_PCT[stage] if profile_pct is None else profile_pct)
    x = np.asarray(x, dtype=np.float64).copy()
    before = noise_metrics(x)
    info: dict = {"stage": stage, "strength": strength, "before": before,
                  "noise_scale": noise_scale, "exponent": exponent,
                  "profile_pct": profile_pct}

    # 1) 时域修复：直流 / 削波 / 次声
    x -= float(np.mean(x))
    if declip:
        info["declip_samples"] = int(_declip(x))
    if sr >= 16000:
        sos = sig.butter(4, 70.0, btype="highpass", fs=sr, output="sos")
        x = sig.sosfiltfilt(sos, x)

    # 2) STFT + 时变噪声谱 + Wiener 软增益
    nper = 1024 if sr <= 24000 else 2048
    hop = nper // 4
    f, t, Z = sig.stft(x, fs=sr, window="hann", nperseg=nper,
                       noverlap=nper - hop, boundary="zeros", padded=True)
    mag = np.abs(Z)
    noise = _noise_profile(mag, sr, hop, pct=profile_pct) * noise_scale
    ratio = np.minimum(noise / (mag + 1e-9), 1.5)
    gain = np.clip(1.0 - strength * ratio ** exponent, floor, 1.0)
    # 频域 + 时域平滑：抑制谱减的「叮叮」音乐噪声，同时保护共振峰
    gain = gaussian_filter(gain, sigma=(0.8, 1.0), mode="nearest")
    Z_clean = Z * gain
    _, y = sig.istft(Z_clean, fs=sr, window="hann", nperseg=nper,
                     noverlap=nper - hop, boundary=True)
    y = y[:len(x)]
    if len(y) < len(x):
        y = np.pad(y, (0, len(x) - len(y)))

    # 3) 保持原有响度（只补回被增益压掉的语音部分，不整体放大）
    rms_b = _frame_rms(x)
    rms_a = _frame_rms(y)
    if rms_b.size and rms_a.size:
        k = max(1, int(0.75 * rms_b.size))
        act_b = float(np.sqrt(np.mean(np.sort(rms_b)[k:] ** 2)))
        act_a = float(np.sqrt(np.mean(np.sort(rms_a)[k:] ** 2)))
        if act_a > 1e-6:
            y *= float(np.clip(act_b / act_a, 0.75, 1.35))
    # 4) 峰值保护：产物不再出现 0 dBFS 硬削波
    peak = float(np.max(np.abs(y)))
    if peak > 0.97:
        y *= 0.97 / peak
    # 非语音的极短首尾留一点淡入淡出，避免 ISTFT 边界「咔哒」
    fade = min(int(0.008 * sr), len(y) // 8)
    if fade > 1:
        y[:fade] *= np.linspace(0, 1, fade)
        y[-fade:] *= np.linspace(1, 0, fade)

    info["after"] = noise_metrics(y)
    info["noise_floor_gain_db"] = round(
        info["before"]["noise_floor_dbfs"] - info["after"]["noise_floor_dbfs"], 2)
    return y, info


def denoise_wav(src: str | Path, dst: str | Path | None = None, *,
                stage: str = "reference", strength: float | None = None,
                floor: float | None = None, declip: bool = True,
                noise_scale: float | None = None, exponent: float = 2.0,
                profile_pct: float | None = None) -> dict:
    """读 wav/mp3 → 降噪 → 写 PCM_16 wav；`dst=None` 表示原地覆盖（原子替换）。"""
    src = Path(src)
    x, sr = sf.read(str(src), always_2d=True)
    mono = x.mean(axis=1).astype(np.float64)
    y, info = denoise_array(mono, sr, stage=stage, strength=strength,
                            floor=floor, declip=declip, noise_scale=noise_scale,
                            exponent=exponent, profile_pct=profile_pct)
    out = Path(dst) if dst else src
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".dn.tmp.wav")
    sf.write(str(tmp), y, sr, subtype="PCM_16")
    os.replace(tmp, out)
    info.update({"src": str(src), "dst": str(out), "sr": sr,
                 "duration_s": round(len(y) / sr, 3)})
    return info


def main() -> None:
    ap = argparse.ArgumentParser(description="MultiTTS Studio 音频降噪")
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--stage", choices=("reference", "output"), default="reference")
    ap.add_argument("--strength", type=float, default=None)
    ap.add_argument("--floor", type=float, default=None)
    ap.add_argument("--noise-scale", type=float, default=None)
    ap.add_argument("--exponent", type=float, default=2.0)
    ap.add_argument("--profile-pct", type=float, default=None)
    ap.add_argument("--no-denoise", action="store_true", help="只做格式转换，不降噪")
    a = ap.parse_args()
    if a.no_denoise or not enabled():
        x, sr = sf.read(a.src, always_2d=True)
        sf.write(a.dst, x.mean(axis=1), sr, subtype="PCM_16")
        print(json.dumps({"skipped": True, "reason": "denoise disabled"}))
        return
    print(json.dumps(denoise_wav(a.src, a.dst, stage=a.stage,
                                 strength=a.strength, floor=a.floor,
                                 noise_scale=a.noise_scale, exponent=a.exponent,
                                 profile_pct=a.profile_pct),
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
