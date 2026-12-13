# -*- coding: utf-8 -*-
"""MultiTTS Studio 音色对齐（2026-11-12）：让生成语音更贴近参考音频的音色。

## 问题

IndexTTS-2.5 的零样本克隆只把参考音频编码成条件向量（wav2vec2-BERT /
CAMPPlus / ref_mel），生成段的频谱包络仍会向模型先验回归。实测同一参考、
同一文本、仅采样随机性不同，两次产物 F0 相差 247 vs 283 Hz（约 2.4 半音），
且相对参考音频 300–1600 Hz 的「厚度」普遍少 3~5 dB、高频偏亮、
频谱质心高出约 500 Hz —— 听感就是「薄、亮、不像本人」。

## 方案（两级，都不改动参考音频本身）

1. **候选择优**：连续合成 N 个候选（不显式设随机种子 —— 实测固定种子会
   系统性偏离参考音色），按「1/3 倍频程包络 RMS 差 + F0 半音差」打分取最优，
   消除采样随机性带来的音区漂移；
2. **零相位静态 EQ**：以参考音频有声帧的长期平均谱（LTAS）为目标，
   对**每个候选先对齐再评分**，做**限幅 ±4 dB**、1/3 倍频程平滑、
   80 Hz 以下与 9 kHz 以上收敛到 0 dB 的频响校正，补齐 300–1600 Hz 的厚度、
   压掉过亮的高频，还原共振特征。用整段 FFT 乘实增益实现（零相位、
   无分块拼接伪影、不改变时长与基频），因此不会引入新的失真。

音色目标仍用**谱门净化后的副本**（背景声已去掉而音色包络保持，实测相关
0.9969）。曾用「未谱门取净段」做 A/B，带噪参照的噪声谱会被 LTAS 一起学进
EQ，产物噪声底反而恶化 21 dB —— 参照必须干净。净化副本两端失真的补偿由
`equalize()` 把 <300 Hz 与 >3 kHz 增益锁死为 0 dB 解决（2026-11-13）。

开关：环境变量 `MTTS_TIMBRE_MATCH=0/false/off/no` 可关闭（默认开启）；
`MTTS_TIMBRE_CANDIDATES` 控制候选数（默认 3，最小 1）。
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal as sig
from scipy.ndimage import gaussian_filter1d

_DISABLE_VALUES = {"0", "false", "off", "no", "disabled"}
F_LO, F_HI = 100.0, 8000.0
# 1/3 倍频程中心频率（等权重）—— 与听觉的厚度/明亮度/共振口径一致；
# 用等权重对数频带而非 FFT 线性频点，避免低频或高频被过度加权。
# 2026-12-12 Phase 1（P1-4）：从 100–8000 扩到 **63–12500 Hz**。旧表最高
# 8 kHz，全带宽 EQ 没有 8–12.5k 的落点，高频只能靠插值外推；扩表后 10k/
# 12.5k 有真实测量值，`g[f>12000]=0` 再把 12k 以上硬归零。
BAND_CENTERS = np.array([63, 80, 100, 125, 160, 200, 250, 315, 400, 500,
                         630, 800, 1000, 1250, 1600, 2000, 2500, 3150,
                         4000, 5000, 6300, 8000, 10000, 12500],
                        dtype=np.float64)
NORM_LO, NORM_HI = 200.0, 5000.0
# 条件式全带宽 EQ 与窄带共用同一张 1/3 倍频程表；是否启用由参考质量决定。
FULL_BAND_CENTERS = BAND_CENTERS


def enabled() -> bool:
    return os.environ.get("MTTS_TIMBRE_MATCH", "1").strip().lower() not in _DISABLE_VALUES


def candidates(default: int = 3) -> int:
    try:
        return max(1, min(5, int(os.environ.get("MTTS_TIMBRE_CANDIDATES", default))))
    except ValueError:
        return default


def load(path: str | Path, sr: int = 22050) -> np.ndarray:
    x, s = sf.read(str(path), always_2d=True)
    x = x.mean(axis=1).astype(np.float64)
    return sig.resample_poly(x, sr, s) if s != sr else x


def _voiced_frames(x: np.ndarray, sr: int, n: int = 1024, hop: int = 256) -> np.ndarray:
    if len(x) < n:
        return np.empty((0, n))
    fr = np.lib.stride_tricks.sliding_window_view(x, n)[::hop]
    rms = np.sqrt(np.mean(fr ** 2, axis=1))
    return fr[rms > max(float(np.median(rms)) * 0.8, 1e-5)]


def spectral_envelope(x: np.ndarray, sr: int,
                      centers: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """有声帧长期平均谱 → 1/3 倍频程带能量（dB，去总体增益，等权重）。

    `centers` 缺省用 63–12500 Hz 的 1/3 倍频程中心（P1-4 扩表）；窄带/全带宽
    两条路径共用同一张表，差异只体现在 `equalize` 的增益限制与两端 taper。
    """
    cs = BAND_CENTERS if centers is None else np.asarray(centers, dtype=np.float64)
    fr = _voiced_frames(x, sr)
    if len(fr) == 0:
        return cs, np.zeros(len(cs))
    f, p = sig.welch(fr * np.hanning(fr.shape[1]), fs=sr,
                     nperseg=fr.shape[1], scaling="spectrum", axis=1)
    p = p.mean(axis=0)
    db_list: list[float] = []
    for c in cs:
        m = (f >= c / 2 ** (1 / 6)) & (f < c * 2 ** (1 / 6))
        if m.any():
            val = float(np.mean(p[m]))
        else:
            # 低频 1/3 倍频程可能窄于 FFT 分辨率（63 Hz @ 44.1k/1024），
            # 取最近频点，避免空切片 mean → NaN 把整段 EQ 变成 NaN。
            val = float(p[int(np.argmin(np.abs(f - c)))])
        db_list.append(10 * np.log10(val + 1e-18))
    db = np.asarray(db_list, dtype=np.float64)
    m = (cs >= NORM_LO) & (cs <= NORM_HI)
    db -= float(np.mean(db[m]))
    return cs, gaussian_filter1d(db, sigma=0.8, mode="nearest")


def f0_median(x: np.ndarray, sr: int) -> float:
    """自相关 + 抛物线插值的中位基频（只统计有声帧）。"""
    n, hop = 1024, 256
    fr = _voiced_frames(x, sr, n, hop)
    lo, hi = int(sr / 500), int(sr / 80)
    out = []
    for seg in fr:
        v = seg - seg.mean()
        if np.sqrt(np.mean(v ** 2)) < 1e-4:
            continue
        ac = np.correlate(v, v, mode="full")[len(v) - 1:]
        ac = ac / (ac[0] + 1e-12)
        k = int(np.argmax(ac[lo:hi]))
        if ac[lo + k] < 0.35:
            continue
        a, b, c = ac[lo + k - 1], ac[lo + k], ac[lo + k + 1]
        d = 0.5 * (a - c) / (a - 2 * b + c + 1e-12)
        out.append(sr / (lo + k + d))
    return float(np.median(out)) if out else 0.0


_REF_CACHE: dict[tuple, tuple[np.ndarray, np.ndarray, float]] = {}


def _ref_features(ref_path: str | Path, sr: int):
    key = (str(ref_path), sr, os.path.getmtime(ref_path) if os.path.exists(ref_path) else 0.0)
    if key not in _REF_CACHE:
        r = load(ref_path, sr)
        grid, db = spectral_envelope(r, sr)
        feat = (grid, db, f0_median(r, sr))
        if len(_REF_CACHE) > 8:
            _REF_CACHE.clear()
        _REF_CACHE[key] = feat
    return _REF_CACHE[key]


def quality_metrics(sample: np.ndarray, sr: int) -> dict:
    """候选「干净度」：噪声底 / 削波 / 高频清晰度 / 时长。

    原来 `score()` 只量音色包络与 F0，噪声把频谱「填平」的候选反而可能
    因为包络差更小而胜出 —— 试听会稳定挑中最脏的一条（2026-11-13 定位）。
    这里给出可解释、量纲与包络 dB 相当的惩罚项。
    """
    x = np.asarray(sample, dtype=np.float64)
    if x.ndim > 1:
        x = x.mean(axis=1)
    n, hop = 1024, 256
    if len(x) >= n:
        fr = np.lib.stride_tricks.sliding_window_view(x, n)[::hop]
        rms = np.sqrt(np.mean(fr ** 2, axis=1) + 1e-12)
        k = max(1, int(0.10 * rms.size))
        nf = 20 * np.log10(float(np.sqrt(np.mean(np.sort(rms)[:k] ** 2))) + 1e-12)
    else:
        nf = -120.0
    clip = 100 * float(np.mean(np.abs(x) > 0.99))
    f, P = sig.welch(x, sr, nperseg=min(2048, max(256, len(x) // 4)))
    hf = float(P[f >= 3000].sum() / (P.sum() + 1e-18))
    hf8 = float(P[f >= 8000].sum() / (P.sum() + 1e-18))
    # 噪声底高于 -62 dBFS 起罚；削波与高频缺失另计
    noise_pen = 1.5 * max(0.0, (nf + 62.0) / 12.0)
    clip_pen = 0.35 * clip
    hf_pen = 8.0 * max(0.0, 0.035 - hf)
    return {
        "noise_floor_dbfs": round(float(nf), 2),
        "clip_pct": round(clip, 3),
        "hf_3k_ratio": round(hf, 4),
        "hf_8k_ratio": round(hf8, 5),
        "noise_penalty": round(noise_pen, 3),
        "clip_penalty": round(clip_pen, 3),
        "hf_penalty": round(hf_pen, 3),
        "penalty": round(noise_pen + clip_pen + hf_pen, 3),
    }


# ── 声纹相似度（2026-11-22）：候选择优的第三个度量 ──────────────────
# 编码器/参考嵌入都惰性加载并缓存：pick_best 一次要评 2~3 个候选，
# 编码器（CMN 倒谱，无模型下载）与参考嵌入各加载/计算一次即可。
# 导入采用「相对优先、绝对兜底」：build 主进程走包导入；语料/试听脚本
# 按文件路径加载本模块时没有包上下文，回退到 mtts_engine 绝对导入
#（调用方已把 engine/ 目录放进 sys.path）。
_SIM_WEIGHT = 20.0
_SPK_ENC = None
_REF_EMB: dict[str, np.ndarray] = {}


def _speaker_encoder():
    global _SPK_ENC
    if _SPK_ENC is None:
        try:
            from .speaker import SpeakerEncoder
        except ImportError:
            from mtts_engine.speaker import SpeakerEncoder
        _SPK_ENC = SpeakerEncoder(prefer="cepstral")
    return _SPK_ENC


def _ref_speaker_embedding(ref_path: str | Path) -> np.ndarray:
    """参考音频的声纹嵌入（按路径缓存；同一参考在一次 pick_best 内不变）。"""
    key = str(ref_path)
    if key not in _REF_EMB:
        x, sr = sf.read(key, always_2d=True)
        emb = _speaker_encoder().embed(x.mean(axis=1).astype(np.float64), sr,
                                       model_sr=8000)
        _REF_EMB[key] = emb
    return _REF_EMB[key]


def score(sample: np.ndarray, sr: int, ref_path: str | Path) -> dict:
    """越小越像参考音色：包络 RMS 差(dB) + 0.8×|F0 半音差| + 声纹相似度惩罚
    + 干净度惩罚。

    2026-11-22 新增**声纹相似度**项：包络/F0 都是内容相关的粗粒度度量，
    候选间"像不像本人"的细微差异抓不到（wr 实测 3 个候选包络分接近但用户
    听感明显不同）。CMN 倒谱声纹（与验收同口径）直接度量说话人相似度，
    权重使候选间 0.01 的余弦差 ≈ 0.2 分——与包络项同量级、可参与排序。
    声纹编码器不可用（引擎目录不在 sys.path）时该项为 0，退回旧口径。
    """
    grid, ref_db, ref_f0 = _ref_features(ref_path, sr)
    _, sdb = spectral_envelope(sample, sr)
    env_rms = float(np.sqrt(np.mean((sdb - ref_db) ** 2)))
    f0 = f0_median(sample, sr)
    semi = 12 * math.log2(f0 / ref_f0) if f0 > 0 and ref_f0 > 0 else 0.0
    q = quality_metrics(sample, sr)
    cos = None
    try:
        enc = _speaker_encoder()
        ref_emb = _ref_speaker_embedding(ref_path)
        emb = enc.embed(sample, sr, model_sr=8000)
        cos = float(np.dot(emb, ref_emb)
                    / (np.linalg.norm(emb) * np.linalg.norm(ref_emb) + 1e-9))
    except Exception:  # noqa: BLE001 —— 声纹不可用是评分增强项，不阻塞择优
        cos = None
    sim_penalty = (1.0 - cos) * _SIM_WEIGHT if cos is not None else 0.0
    base = env_rms + 0.8 * abs(semi) + sim_penalty
    return {
        "envelope_rms_db": round(env_rms, 3),
        "f0_hz": round(f0, 1), "ref_f0_hz": round(ref_f0, 1),
        "f0_semitones": round(semi, 2),
        "noise_floor_dbfs": q["noise_floor_dbfs"],
        "hf_3k_ratio": q["hf_3k_ratio"],
        "quality_penalty": q["penalty"],
        "speaker_cos": round(cos, 4) if cos is not None else None,
        "score": round(base + q["penalty"], 3),
    }


def pick_best(paths: list[str | Path], ref_path: str | Path) -> tuple[str, list[dict]]:
    """在候选中挑音色最接近参考音频的一个；异常候选给最差分，不中断流程。"""
    scored: list[dict] = []
    for i, p in enumerate(paths):
        try:
            x, sr = sf.read(str(p), always_2d=True)
            x = x.mean(axis=1).astype(np.float64)
            s = score(x, sr, ref_path)
            s.update({"i": i, "path": str(p)})
        except Exception as e:  # noqa: BLE001
            s = {"i": i, "path": str(p), "score": 999.0, "error": str(e)}
        scored.append(s)
    best = min(scored, key=lambda s: s["score"])
    return best["path"], scored


def _reference_is_clean(ref_path: str | Path, sr: int) -> bool:
    """参考是否「干净且未低通」：决定 EQ 是否允许全带宽。

    P1-4 判据与报告一致：噪声底 < −55 dBFS、且 3 kHz 以上有正常能量
    （`hf_3k_ratio ≥ 0.03`，低通/闷素材会被判 False）。测量失败按带噪处理，
    退回 300–3000 Hz 的保守口径。
    """
    try:
        q = quality_metrics(load(ref_path, sr), sr)
        return bool(q["noise_floor_dbfs"] < -55.0
                    and q["hf_3k_ratio"] >= 0.03
                    and q["hf_8k_ratio"] >= 0.002)
    except Exception:  # noqa: BLE001 —— 判不出来就保守
        return False


def equalize(sample: np.ndarray, sr: int, ref_path: str | Path, *,
             strength: float = 1.0, max_gain_db: float = 4.0,
             full_band: bool | None = None) -> tuple[np.ndarray, dict]:
    """零相位静态 EQ：把 sample 的 1/3 倍频程包络拉向参考音频。

    2026-12-12 Phase 1（P1-4）：`full_band=None` 时按参考质量自动判定 ——
    参考干净且未低通时允许 **80 Hz–9 kHz、±6 dB**（修低频厚度与高频明亮度）；
    带噪/低通参考仍锁 300–3000 Hz（避免把噪声或闷感学进产物）。
    """
    if full_band is None:
        full_band = _reference_is_clean(ref_path, sr)
    if full_band:
        centers = FULL_BAND_CENTERS
        ref = load(ref_path, sr)
        _, ref_db = spectral_envelope(ref, sr, centers=centers)
        limit_db = 6.0
    else:
        centers = BAND_CENTERS
        _, ref_db, _ = _ref_features(ref_path, sr)
        limit_db = float(max_gain_db)
    _, sdb = spectral_envelope(sample, sr, centers=centers)
    bands = centers
    diff = np.clip(strength * (ref_db - sdb), -limit_db, limit_db)
    # 高频正增益限幅（P1 复审）：上游 TTS（22.05k/24k）在 6–10 kHz 常带
    # 声码器毛刺底噪，全带宽 EQ 的 +6 dB 会把这些合成噪声一起放大送进微调
    # 训练。≥6 kHz 的正增益限到 +2 dB（负增益=压噪，保留）。窄带模式 ≥3 kHz
    # 已归零，无需处理。
    hf_capped = False
    if full_band:
        _m_hf = (bands >= 6000.0) & (diff > 2.0)
        hf_capped = bool(_m_hf.any())
        diff[_m_hf] = 2.0
    if not full_band:
        # 带噪/低通参考：只保留 300~3000 Hz 的共振/厚度修正；
        # 高频不砍（清晰度）、低频不抬（轰鸣），两端增益一律归零。
        diff[bands >= 3000.0] = 0.0
        diff[bands < 300.0] = 0.0
    # 源带宽锁定（P1 复审）：sample 自身采样率 ≤30k（22.05k/24k 上游产物）
    # 时，奈奎斯特 −700 Hz 以上没有任何真实内容，EQ 增益全部归零 ——
    # 防止把上采样后的「空白带」当成可调频带（避免拿 22.05k 参考充当
    # 44.1k 全带锚点的另一面：上采样参考在 >11 kHz 的谱形是假的）。
    src_cut = (sr / 2.0 - 700.0) if sr <= 30000 else None
    if src_cut is not None:
        diff[bands > src_cut] = 0.0
    # 低频/高频两端收敛：全带宽模式的有效平台是 **80 Hz–9.5 kHz**（P1 复审
    # 从 10k 收到 9.5k：6 kHz 以上限幅 + 更早滚降，双重压制声码器高频底噪），
    # 80 Hz 以下、9.5 kHz 以上逐步收到 0 dB（不放大次声/嘶声）；12 kHz 以上
    # 硬归零（P1-4：`g[f>12000]=0`）。窄带模式保持 2026-11-13 的
    # 90–9kHz 锥形（避免改变既有 300–3000 Hz 的标定行为）。
    if full_band:
        taper = np.minimum(np.clip((bands - 70.0) / 10.0, 0.0, 1.0),
                           np.clip((9500.0 - bands) / 1000.0, 0.0, 1.0))
    else:
        taper = np.minimum(np.clip((bands - 90.0) / 40.0, 0.0, 1.0),
                           np.clip((9000.0 - bands) / 1500.0, 0.0, 1.0))
    diff *= taper

    pad = min(8192, max(1024, int(0.1 * sr)))
    xp = np.pad(sample, (pad, pad))
    n = len(xp)
    X = np.fft.rfft(xp)
    f = np.fft.rfftfreq(n, 1 / sr)
    # 在对数频率轴上插值，得到平滑频响；带外一律 0 dB
    g = np.interp(np.log(np.maximum(f, 1.0)), np.log(bands), diff,
                  left=0.0, right=0.0)
    g[f > 12000.0] = 0.0
    g[f < 80.0] = 0.0
    y = np.fft.irfft(X * 10 ** (g / 20.0), n=n)[pad:pad + len(sample)]
    # 峰值保护（不允许 EQ 后削波）
    peak = float(np.max(np.abs(y)))
    if peak > 0.97:
        y *= 0.97 / peak
    band_gain = {}
    for lo, hi in [(100, 300), (300, 800), (800, 1600), (1600, 3000),
                   (3000, 6000), (6000, 8000), (8000, 12500)]:
        m = (bands >= lo) & (bands < hi)
        if m.any():
            band_gain[f"{lo}-{hi}Hz"] = round(float(np.mean(diff[m])), 2)
    # 验收口径（P1-4）：语料 LTAS 在 100–8000 Hz 与参考的平均绝对差。
    # `sdb + diff` 是 EQ 后的近似包络（静态 EQ 在带内是加法）。
    _m = (bands >= 100.0) & (bands <= 8000.0)
    ltas_before = float(np.mean(np.abs(sdb[_m] - ref_db[_m]))) if _m.any() else None
    ltas_after = (float(np.mean(np.abs((sdb[_m] + diff[_m]) - ref_db[_m])))
                  if _m.any() else None)
    info = {"eq_bands_db": band_gain, "max_gain_db": round(float(np.max(np.abs(diff))), 2),
            "strength": strength, "limit_db": limit_db, "full_band": bool(full_band),
            "hf_positive_capped": hf_capped,
            "src_band_cut_hz": (round(float(src_cut), 1) if src_cut is not None else None),
            "ltas_100_8000_before_db": (round(ltas_before, 3)
                                        if ltas_before is not None else None),
            "ltas_100_8000_after_db": (round(ltas_after, 3)
                                       if ltas_after is not None else None),
            "peak_before": round(float(np.max(np.abs(sample))), 4),
            "peak_after": round(float(np.max(np.abs(y))), 4)}
    return y, info


def match_file(sample_path: str | Path, ref_path: str | Path, *,
               strength: float = 1.0, max_gain_db: float = 4.0,
               full_band: bool | None = None) -> dict:
    """文件级：原地原子替换（先写 .tm.tmp.wav 再 os.replace）。"""
    p = Path(sample_path)
    x, sr = sf.read(str(p), always_2d=True)
    x = x.mean(axis=1).astype(np.float64)
    y, info = equalize(x, sr, ref_path, strength=strength,
                       max_gain_db=max_gain_db, full_band=full_band)
    tmp = p.with_name(p.name + ".tm.tmp.wav")
    sf.write(str(tmp), y, sr, subtype="PCM_16")
    os.replace(tmp, p)
    info.update({"dst": str(p), "ref": str(ref_path), "sr": sr})
    return info


def main() -> None:
    ap = argparse.ArgumentParser(description="以参考音频音色为目标对齐生成语音")
    ap.add_argument("sample")
    ap.add_argument("ref")
    ap.add_argument("--strength", type=float, default=1.0)
    ap.add_argument("--max-gain-db", type=float, default=4.0)
    ap.add_argument("--score-only", action="store_true", help="只评分不写文件")
    a = ap.parse_args()
    if a.score_only:
        x, sr = sf.read(a.sample, always_2d=True)
        print(json.dumps(score(x.mean(axis=1), sr, a.ref), ensure_ascii=False))
        return
    if not enabled():
        print(json.dumps({"skipped": True, "reason": "MTTS_TIMBRE_MATCH disabled"}))
        return
    print(json.dumps(match_file(a.sample, a.ref, strength=a.strength,
                                max_gain_db=a.max_gain_db), ensure_ascii=False))


if __name__ == "__main__":
    main()
