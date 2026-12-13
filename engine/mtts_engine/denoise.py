# -*- coding: utf-8 -*-
"""MultiTTS Studio 参考音频 / 合成音频净化（默认开启，零新增依赖）。

四层处理，全部默认开启，共用同一个 `MTTS_DENOISE` 开关：

0. **参考音频准入**（仅 reference，2026-11-13 新增）：谱门压不掉笑声 /
   掌声 / BGM / 多人声这类**非稳态**异常声，它们会被音色与情感编码器一起
   克隆进产物。因此克隆前先按帧级「浊音 / 爆发 / 高频 / 噪声底」打分，
   滑动窗口自动裁出 3~8 秒最干净的单人语音段。见 `prepare_reference_array`；
1. **降噪**：抑制参考音频/产物里的稳态背景声（谱门；按素材自适应，干净音频
   不谱门，见 `denoise_adaptive`）；
2. **气声抑制**：识别「换气/喘息/娇喘」这类长时非周期气声事件并平滑衰减，
   避免 IndexTTS 把它们当作音色与韵律克隆进试听样例；
3. **分段响度对齐**：IndexTTS 按标点分段合成后拼接，各段电平能差 10 dB 以上
   （用户听感=「声音忽高忽低」），按语音段做限幅增益对齐，段内自然起伏不动。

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

**2026-12-05 修正**：上表的放大主要来自情感通道（官方在未传 `emo_audio_prompt`
时把参考全强度当情感参考，11-13 已隔离），并不全是「没净化」；表里御姐的
「噪声底 -40.8」是最安静 10% 帧的 RMS，实际落在首尾静音与句间短间隙上（有声
区间内约 -36 dBFS、只占 4.8% 帧），并没有连成片的背景声。用 IndexTTS
自带的说话人编码器重做 A/B 后发现：谱门对**本来干净的音频**是净损失 —— 语音
留言（m4a）净化后与本人的声纹相似度只剩 0.61~0.72，产物也不像本人；产物阶段
同理，模型直出已经干净时谱门只让音色更偏。因此谱门改为按素材自适应
（`denoise_adaptive`）：噪声够响且连成片才开（参考档倍率 1.0），不然不谱门。

同日连带修正两处：一是爆发抑制在干净语音上约每 4 秒误判一处（185 个干净语音
文件 / 824 秒上旧判据 201 处，全是词内辅音），压出的 30 dB 凹陷会被模型当成本人
的录音特征复现成噪声（产物噪声底 -68 → -37 dBFS）—— 现在还要求候选区间比两侧
紧邻的语音都响 ≥ 8 dB、或持续 ≥ 0.18 s（`suppress_bursts`）；二是参考告警不再
跟档位走，只认实际喂给模型的参考里的证据（`reference_warning`）。

## 算法（纯 numpy + scipy + soundfile）

1. 去直流、插值修复削波、70 Hz 高通（去掉次声轰鸣与直流漂移）；
2. STFT 后按「每个频点、每 0.8 秒窗口的 20 分位数」估计**时变噪声谱**
   —— 对持续背景音乐比「固定取最安静 10% 帧」更稳，也不会把语音谐波当成噪声；
3. Wiener 型软增益 `1 - strength * (noise/mag)^2`，频域/时域高斯平滑，
   避免谱减法常见的「音乐噪声」；
4. **气声抑制**：帧级特征（谱平坦度 / 过零率 / 自相关周期性 / 谱质心）判定
   「长时、非周期、低过零率」的气声事件，-24 dB 平滑衰减；句首句尾的气声
   连同前后静音一起裁掉。判据里 `zcr < 0.30` 专门用来放过 /s/ /sh/ /x/
   这类擦音（实测擦音 zcr 0.31~0.60、时长 < 0.13 s）；
5. **分段响度对齐**（仅 output）：按语音段取 75 分位电平，对齐到各段中位数，
   限幅 ±6 dB、60 ms 平滑，段内音节起伏与句末自然衰减都保留；
6. ISTFT 后保持原有响度、首尾静音裁剪、峰值限幅，写回 PCM_16 WAV。

`strength` 默认：参考音频 0.90（激进，因为噪声会进入音色条件）、
输出音频 0.55（保守，避免损伤合成语音的齿音与尾音）。两者都只在该音频
被判为带稳态噪声时才生效（见 `denoise_adaptive`）。

## 默认启用方式

模块只认一个开关：环境变量 `MTTS_DENOISE`（**未设置 = 开启**）。
置 `0 / false / off / no` 才关闭。应用设置页的「参考音频自动降噪」
开关最终也是写这个值；命令行可单独用 `--no-denoise` 覆盖。

细项可单独关闭（排障用）：`MTTS_BREATH=0` 关气声抑制、
`MTTS_LEVEL_EVEN=0` 关分段响度对齐、`MTTS_GATE_ADAPT=0` 关谱门自适应
（恢复固定谱门）、`MTTS_BURST_GUARD=0` 关爆发抑制的防误判护栏
（恢复 2026-12-05 之前的判据），后两者都用来做 A/B。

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
# 低于此电平的帧视为数字静音（剪辑留下的真零段）：不代表底噪，统计底噪时不计
DIGITAL_SILENCE_DBFS = -90.0
# 爆发抑制：爆发帧的电平至少要接近本素材最响的语音（p90）这么多 dB 以内
BURST_LEVEL_DB = 6.0
# 爆发抑制的上下文条件（2026-12-05）：候选区间要比两侧紧邻的语音（前后各
# BURST_CONTEXT_S 窗口内的中位电平）都至少响 BURST_JUMP_DB，或者自己持续
# 至少 BURST_LONG_S。标定：185 个干净语音文件 / 824 秒（ASR 测试音 + IndexTTS
# 模型直出 + 历史合成音）上，仅电平条件误检 43 处，加上下文条件后只剩 1 处
# （前接静音、比后面响 21 dB，像真杂质）；真实素材里唯一的疑似笑声（比前后
# 响 10.4 dB、持续 0.15 s）仍被检出。
BURST_JUMP_DB = 8.0
BURST_LONG_S = 0.18
BURST_CONTEXT_S = 0.15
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


def breath_enabled() -> bool:
    """气声抑制开关（默认开启，`MTTS_BREATH=0` 可关）。"""
    return os.environ.get("MTTS_BREATH", "1").strip().lower() not in _DISABLE_VALUES


def level_even_enabled() -> bool:
    """分段响度对齐开关（默认开启，`MTTS_LEVEL_EVEN=0` 可关）。"""
    return os.environ.get("MTTS_LEVEL_EVEN", "1").strip().lower() not in _DISABLE_VALUES


def burst_guard_enabled() -> bool:
    """爆发抑制的防误判护栏开关（默认开启）。

    `MTTS_BURST_GUARD=0` 关掉「接近最响语音」的电平条件与上下文条件，恢复
    2026-12-05 之前的判据（做 A/B 用）。
    """
    return os.environ.get("MTTS_BURST_GUARD", "1").strip().lower() not in _DISABLE_VALUES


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


def _feats(x: np.ndarray, sr: int, win_s: float = 0.030,
           hop_s: float = 0.010) -> dict:
    """帧级特征：电平 / 谱平坦度 / 过零率 / 周期性 / 谱质心。

    这些量正好把「气声」和「语音」分开：
    - 气声：谱平坦度高（噪声状）、周期性低、过零率中等、质心 2~4 kHz；
    - 擦音 /s/ /sh/：过零率与质心明显更高（实测 zcr>0.30、质心>4.5 kHz）；
    - 浊音：周期性 > 0.6。
    """
    n = max(64, int(win_s * sr) | 1)  # 奇数窗，避免 FFT 相位对称
    hop = max(1, int(hop_s * sr))
    x = np.asarray(x, dtype=np.float64)
    if x.ndim > 1:  # 立体声直接分析会被 sliding_window_view 拒绝
        x = x.mean(axis=1)
    if len(x) < n:
        x = np.pad(x, (0, n - len(x)))
    fr = np.lib.stride_tricks.sliding_window_view(x, n)[::hop]
    w = np.hanning(n)
    rms = np.sqrt(np.mean(fr ** 2, axis=1))
    db = 20 * np.log10(rms + 1e-12)

    mag = np.abs(np.fft.rfft(fr * w, axis=1)) + 1e-12
    flat = 10 * np.log10(np.exp(np.mean(np.log(mag), axis=1)) / np.mean(mag, axis=1) + 1e-12)
    zcr = np.mean(np.abs(np.diff(np.signbit(fr), axis=1)), axis=1)
    freqs = np.fft.rfftfreq(n, 1 / sr)
    cen = (mag * freqs).sum(axis=1) / mag.sum(axis=1)
    # 3 kHz 以上能量占比：清晰度指标，也用于参考音频「取净段」打分
    hf = mag[:, freqs >= 3000.0].sum(axis=1) / (mag.sum(axis=1) + 1e-18)

    # 自相关周期性（70~400 Hz）：浊音高，气声/噪声低
    f = fr - fr.mean(axis=1, keepdims=True)
    ac = np.fft.irfft(np.abs(np.fft.rfft(f, 2 * n, axis=1)) ** 2, axis=1)[:, :n]
    ac = ac / (ac[:, :1] + 1e-12)
    lo, hi = max(1, int(sr / 400)), max(2, int(sr / 70))
    per = np.max(ac[:, lo:hi], axis=1)

    return {"db": db, "flat": flat, "zcr": zcr, "per": per, "cen": cen,
            "hf": hf, "hop": hop, "n": n, "win_s": n / sr,
            "t": (np.arange(len(db)) * hop + n / 2) / sr}


def _runs(mask: np.ndarray, min_frames: int) -> list[tuple[int, int]]:
    """布尔帧序列 → 连续区间 [start, end]（闭区间），短于 min_frames 的丢弃。"""
    idx = np.flatnonzero(mask)
    out: list[tuple[int, int]] = []
    if idx.size == 0:
        return out
    s = prev = int(idx[0])
    for i in idx[1:]:
        i = int(i)
        if i - prev > 1:
            if prev - s + 1 >= min_frames:
                out.append((s, prev))
            s = i
        prev = i
    if prev - s + 1 >= min_frames:
        out.append((s, prev))
    return out


def _gate_db(ft: dict) -> float:
    """语音活动门限：噪声底 + 12 dB，且不低于峰值 -32 dB。"""
    db = ft["db"]
    nf = float(np.percentile(db, 15))
    if nf <= DIGITAL_SILENCE_DBFS:
        # 剪辑留下的数字静音占到 15% 以上时，分位数落在真零上，门限塌到 -240 dB：
        # 之后所有帧都算「活跃」，噪声帧与齿音被当成爆发 / 气声压掉（2026-12-05
        # 实测：首尾各 1 秒静音 + 白噪的素材，55% 的活跃帧被误判成爆发）。
        # 只在这种情况下改按非静音帧统计 —— 分位数本来就是真实电平的素材不受影响。
        live = db[db > DIGITAL_SILENCE_DBFS]
        if live.size:
            nf = float(np.percentile(live, 15))
    peak = float(np.percentile(db, 99))
    return max(nf + 12.0, peak - 32.0)


def detect_breaths(x: np.ndarray, sr: int, ft: dict | None = None) -> list[dict]:
    """检出「换气 / 喘息」这类独立气声事件（不做任何修改）。

    判据（实测于 2026-11-12 用户样例）：
    - 时长 >= 0.13 s（擦音通常 < 0.13 s）；
    - 谱平坦度 > -8.5 dB（噪声状；语气声/耳语约 -10 ~ -16 dB，不会被误杀）；
    - 过零率 < 0.30（/s/ /sh/ /x/ 实测 0.31~0.60，气声 0.15~0.26）；
    - 周期性 < 0.45（浊音 > 0.6）；
    - 谱质心 < 4.5 kHz（齿音更高）；
    - 电平不低于门限 -8 dB（太弱的不管）。
    句首/句尾的短气声（>=0.08 s）也收，因为它们最容易被听成「喘气」。
    """
    ft = ft or _feats(x, sr)
    db, flat, zcr, per, cen = ft["db"], ft["flat"], ft["zcr"], ft["per"], ft["cen"]
    hop, sr_ = ft["hop"], sr
    gate = _gate_db(ft)

    # 电平门限放到 gate-18：句尾那口轻气声实测只比门限低 8 dB，
    # 用 gate-8 会漏（残留成「嘶」）；擦音/耳语由 zcr 与平坦度拦住，不会误杀。
    cand = (db > gate - 18) & (flat > -8.5) & (zcr < 0.30) & (per < 0.45) & (cen < 4500)
    speech = db > gate
    speech_idx = np.flatnonzero(speech)
    first, last = (int(speech_idx[0]), int(speech_idx[-1])) if speech_idx.size else (0, len(db) - 1)

    events = []
    min_frames = max(4, int(0.05 * sr_ / hop))
    edge_zone = int(0.05 * sr_ / hop)
    # 同一口气声可能被爆破/换气切成几段：先合并间隔 <= 80 ms 的候选
    merged: list[list[int]] = []
    join = max(2, int(0.08 * sr_ / hop))
    for s, e in _runs(cand, min_frames=min_frames):
        if merged and s - merged[-1][1] <= join:
            merged[-1][1] = e
        else:
            merged.append([s, e])

    for s, e in merged:
        dur = (e - s + 1) * hop / sr_
        at_edge = (s <= first + edge_zone) or (e >= last - edge_zone)
        if dur < (0.08 if at_edge else 0.13):
            continue
        sl = slice(s, e + 1)
        events.append({
            "start": round(float(ft["t"][s]), 3),
            "end": round(float(ft["t"][e]), 3),
            "dur": round(float(dur), 3),
            "level_db": round(float(np.median(db[sl])), 1),
            "flat_db": round(float(np.median(flat[sl])), 1),
            "zcr": round(float(np.median(zcr[sl])), 3),
            "periodicity": round(float(np.median(per[sl])), 2),
            "centroid_hz": round(float(np.median(cen[sl])), 0),
            "edge": bool(at_edge),
        })
    return events


def suppress_breaths(x: np.ndarray, sr: int, *, ft: dict | None = None,
                     atten_db: float = -24.0) -> tuple[np.ndarray, dict]:
    """把检出的气声事件平滑衰减（不改时长、不动语音帧）。"""
    ft = ft or _feats(x, sr)
    events = detect_breaths(x, sr, ft)
    info = {"events": events, "count": len(events), "atten_db": atten_db}
    if not events:
        return x, info

    n_frames = len(ft["db"])
    gain_db = np.zeros(n_frames)
    for ev in events:
        i0 = int(ev["start"] * sr / ft["hop"])
        i1 = int(ev["end"] * sr / ft["hop"])
        gain_db[max(0, i0):min(n_frames, i1)] = atten_db
    # 帧间平滑 → 40 ms 余弦斜坡，避免开关门「咔哒」
    k = max(3, int(0.040 * sr / ft["hop"]))
    kernel = np.hanning(k)
    kernel /= kernel.sum()
    gain_db = np.convolve(gain_db, kernel, mode="same")

    t = ft["t"]
    g = np.interp(np.arange(len(x)) / sr, t, gain_db, left=gain_db[0], right=gain_db[-1])
    y = x * (10.0 ** (g / 20.0))
    info["removed_ratio_pct"] = round(
        100 * float(np.sum(10 ** (gain_db / 10) - 1) / max(1, n_frames) * -1), 2)
    return y, info


def level_even(x: np.ndarray, sr: int, *, ft: dict | None = None,
               max_gain_db: float = 6.0, min_gain_db: float = 1.0) -> tuple[np.ndarray, dict]:
    """按语音段对齐响度：修掉 IndexTTS 分段合成拼接造成的「忽高忽低」。

    只调「段与段之间」的增益，段内音节起伏、句末自然衰减都保留：
    - VAD 分段（间隙 <= 0.18 s 视为同一段，避免把字间停顿切开）；
    - 每段取 75 分位电平（抗气声/爆破音的瞬时尖峰）；
    - 目标 = 各段电平中位数；增益限幅 ±6 dB，小于 1 dB 不动；
    - 帧级增益做 60 ms 平滑后再上采样到采样点，边界自然过渡。
    """
    ft = ft or _feats(x, sr)
    db = ft["db"]
    hop, sr_ = ft["hop"], sr
    gate = _gate_db(ft)
    # 分段时要求「有周期性」：气声/噪声段不参与，否则会把两句话并成一段，
    # 偏差被平均掉（实测样例 B 因此只对齐到 2 段，句尾仍偏低 6 dB）
    speech = (db > gate) & (ft["per"] > 0.45)
    n_frames = len(db)

    # 合并近邻语音帧 → 语音段
    segs: list[list[int]] = []
    gap = max(1, int(0.15 * sr_ / hop))
    for s, e in _runs(speech, min_frames=max(4, int(0.06 * sr_ / hop))):
        if segs and s - segs[-1][1] <= gap:
            segs[-1][1] = e
        else:
            segs.append([s, e])

    measured = []
    for s, e in segs:
        sl = slice(s, e + 1)
        lvl = float(np.percentile(db[sl], 75))
        if e - s + 1 >= max(4, int(0.08 * sr_ / hop)) and lvl > gate:
            measured.append((s, e, lvl))
    info: dict = {"segments": [], "max_gain_db": max_gain_db}
    if len(measured) < 2:
        info["skipped"] = "语音段不足 2 个"
        return x, info

    target = float(np.median([m[2] for m in measured]))
    gain_db = np.zeros(n_frames)
    applied = []
    for s, e, lvl in measured:
        g = float(np.clip(target - lvl, -max_gain_db, max_gain_db))
        if abs(g) < min_gain_db:
            g = 0.0
        # 段落增益覆盖到段边界外 20 ms（保住字头/字尾的辅音）
        pad = max(1, int(0.020 * sr_ / hop))
        gain_db[max(0, s - pad):min(n_frames, e + pad + 1)] = g
        applied.append({"start": round(float(ft["t"][s]), 2),
                        "end": round(float(ft["t"][e]), 2),
                        "level_db": round(lvl, 1), "gain_db": round(g, 1)})

    k = max(3, int(0.060 * sr_ / hop))
    kernel = np.hanning(k)
    kernel /= kernel.sum()
    gain_db = np.convolve(gain_db, kernel, mode="same")

    g = np.interp(np.arange(len(x)) / sr, ft["t"], gain_db,
                  left=0.0, right=0.0)
    y = x * (10.0 ** (g / 20.0))
    info.update({"target_db": round(target, 1), "segments": applied,
                 "spread_before_db": round(float(max(m[2] for m in measured)
                                                - min(m[2] for m in measured)), 1),
                 "spread_after_db": round(float(max(m[2] + np.clip(target - m[2], -max_gain_db, max_gain_db)
                                                     for m in measured)
                                                - min(m[2] + np.clip(target - m[2], -max_gain_db, max_gain_db)
                                                      for m in measured)), 1)})
    return y, info


def trim_edges(x: np.ndarray, sr: int, *, keep_s: float = 0.08,
               ft: dict | None = None,
               exclude: list[tuple[float, float]] | None = None) -> tuple[np.ndarray, dict]:
    """裁掉首尾过长的静音/气声（气声被衰减后常留下 0.4 s 空白）。

    判「有内容」时要求**有周期性**，并且把已检出的气声区间排除：
    纯换气不算内容，否则句首那口 0.4 s 的气声会被留在开头，
    听感上仍是「先喘一口再说话」。
    """
    ft = ft or _feats(x, sr)
    gate = _gate_db(ft)
    active = (ft["db"] > gate) & (ft["per"] > 0.45)
    for a, b in exclude or []:
        active[(ft["t"] >= a) & (ft["t"] <= b)] = False
    # 要求连续 3 帧（30 ms）才算「内容」，避免个别噪声帧把边界钉住
    runs = _runs(active, min_frames=3)
    if not runs:
        return x, {"trimmed": False}
    s = max(0, int(ft["t"][runs[0][0]] * sr) - int(keep_s * sr))
    e = min(len(x), int(ft["t"][runs[-1][1]] * sr) + int(keep_s * sr))
    if e - s >= len(x) - int(0.05 * sr):
        return x, {"trimmed": False}
    return x[s:e], {"trimmed": True, "removed_head_s": round(s / sr, 3),
                    "removed_tail_s": round((len(x) - e) / sr, 3)}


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
                  exponent: float = 2.0, profile_pct: float | None = None,
                  preserve_prosody: bool = False) -> tuple[np.ndarray, dict]:
    """降噪核心；输入输出均为 float64 单声道，长度不变。

    `noise_scale` / `exponent` / `profile_pct` 用于按素材调强度：
    gain = 1 - strength * ((noise_scale * noise) / mag) ** exponent。
    参数缺省时按 stage 取 `DEFAULT_*`（默认开启路径只传 stage）。

    2026-12-12 Phase 1（P1-5）：`preserve_prosody=True` 跳过气声抑制、
    分段响度对齐与首尾裁剪 —— 训练语料需要保留自然停顿/换气/动态，
    否则模型学到的是「一口气、等音量、无停顿」。谱门/高通/削波修复仍执行。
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
    # strength=0 表示「不谱门」（见 denoise_adaptive：素材本来干净时自适应跳过）。
    # 此时原样通过，不做 STFT/ISTFT 往返 —— 往返本身会改写首尾几毫秒的波形。
    if strength > 0.0:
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
    else:
        y = x

    # 3) 气声抑制：换气/喘息/娇喘会被模型当成音色与韵律克隆，先在源头压掉
    #    P1-5：训练语料保留自然换气（preserve_prosody），试听/克隆参考仍压。
    if breath_enabled() and not preserve_prosody:
        y, binfo = suppress_breaths(y, sr)
        info["breath"] = binfo
    # 4) 分段响度对齐：只针对合成产物（参考音频要保持自然动态）
    if stage == "output" and level_even_enabled() and not preserve_prosody:
        y, linfo = level_even(y, sr)
        info["level"] = linfo

    # 5) 保持原有响度（只补回被增益压掉的语音部分，不整体放大）
    rms_b = _frame_rms(x)
    rms_a = _frame_rms(y)
    if rms_b.size and rms_a.size:
        k = max(1, int(0.75 * rms_b.size))
        act_b = float(np.sqrt(np.mean(np.sort(rms_b)[k:] ** 2)))
        act_a = float(np.sqrt(np.mean(np.sort(rms_a)[k:] ** 2)))
        if act_a > 1e-6:
            y *= float(np.clip(act_b / act_a, 0.75, 1.35))
    # 6) 峰值保护：产物不再出现 0 dBFS 硬削波（指标也按限幅后的算）
    peak = float(np.max(np.abs(y)))
    if peak > 0.97:
        y *= 0.97 / peak
    # 指标在裁剪前统计 —— 否则数字反映的是「还剩多少气声残余」而不是降噪量
    info["after"] = noise_metrics(y)
    info["noise_floor_gain_db"] = round(
        info["before"]["noise_floor_dbfs"] - info["after"]["noise_floor_dbfs"], 2)
    # 7) 首尾静音/换气裁剪：气声压掉后常留下 0.4 s 空白，试听会显得「迟迟不说话」
    #    P1-5：训练语料保留首尾停顿（preserve_prosody），让 dp 学到自然停顿。
    if preserve_prosody:
        info["trim"] = {"skipped": True, "reason": "preserve_prosody"}
    else:
        y, tinfo = trim_edges(
            y, sr, exclude=[(e["start"], e["end"])
                            for e in info.get("breath", {}).get("events", [])])
        info["trim"] = tinfo
    # 非语音的极短首尾留一点淡入淡出，避免 ISTFT 边界「咔哒」
    fade = min(int(0.008 * sr), len(y) // 8)
    if fade > 1:
        y[:fade] *= np.linspace(0, 1, fade)
        y[-fade:] *= np.linspace(1, 0, fade)

    return y, info


def post_clean_array(x: np.ndarray, sr: int, *, level: bool = True,
                     preserve_prosody: bool = False) -> tuple[np.ndarray, dict]:
    """音色 EQ **之后**的收尾清理：再查一遍残余气声 + 重新对齐段电平。

    为什么需要第二遍：
    - EQ 是静态滤波，各段频谱成分不同 → 增益后段间电平会重新拉开（实测残留 5.8 dB）；
    - 个别气声在 EQ 前低于门限、EQ 后进入可闻区（实测残留 0.26 s 换气）。
    这一遍只做「气声 + 电平」，不再跑谱门，避免二次降噪损伤音色。

    P1-5：训练语料传 `preserve_prosody=True`，跳过气声/电平，仅保留峰值保护。
    """
    x = np.asarray(x, dtype=np.float64).copy()
    info: dict = {}
    y = x
    if preserve_prosody:
        info["skipped"] = "preserve_prosody"
    else:
        if breath_enabled():
            y, binfo = suppress_breaths(y, sr)
            info["breath"] = binfo
        if level and level_even_enabled():
            y, linfo = level_even(y, sr)
            info["level"] = linfo
    peak = float(np.max(np.abs(y)))
    if peak > 0.97:
        y *= 0.97 / peak
    return y, info


def post_clean_wav(path: str | Path, *, level: bool = True,
                   preserve_prosody: bool = False) -> dict:
    """原地收尾清理（原子写）；返回检出/对齐信息。"""
    p = Path(path)
    x, sr = sf.read(str(p), always_2d=True)
    mono = x.mean(axis=1).astype(np.float64)
    y, info = post_clean_array(mono, sr, level=level,
                               preserve_prosody=preserve_prosody)
    tmp = p.with_name(p.name + ".pc.tmp.wav")
    sf.write(str(tmp), y, sr, subtype="PCM_16")
    os.replace(tmp, p)
    info["sr"] = sr
    info["duration_s"] = round(len(y) / sr, 3)
    return info


# ── 参考音频准入：克隆前自动挑「最干净的单人语音段」 ──────────────────
#
# 谱门只能压**稳态**背景声。参考音频里的笑声 / 掌声 / BGM / 多人声 / 撞击声
# 属于非稳态高能事件，落在 `_noise_profile` 的高分位上，会被完整当成「语音」
# 保留；IndexTTS-2.5 又把同一份参考同时送进音色编码器（wav2vec2-BERT /
# CAMPPlus / ref_mel）与情感编码器（emo_cond_emb），异常声于是被当作情绪和
# 韵律复现到产物里（实测 2026-11-13 用户样例：参考噪声底 -40.8 dBFS、
# 含周期性宽带脉冲串，产物模糊并夹带笑声）。
#
# 因此 `stage="reference"` 默认路径改为：统一采样率 → 质量诊断 → 滑动窗口
# 选 3~8 秒「浊音占比最高、异常爆发最少、噪声底最低、高频最足」的单人
# 语音段 → 谱门净化（按素材自适应，见下方 `denoise_adaptive`）。所有下游
# （试听 / 语料）调用 `denoise_wav` 自动生效。

REF_TARGET_SR = 22050
REF_MIN_S = 3.0
REF_MAX_S = 8.0
REF_WIN_HOP_S = 0.25
# 只有明显超长的素材才裁段。3~12 秒素材整段保留：裁成 2~3 秒会丢掉
# 大量音色信息，实测让产物从 5.3 s / -66 dBFS 退化到 3.1 s / -41 dBFS
# （2026-11-13 A/B）。IndexTTS 自身也会把参考截到 15 秒。
REF_LONG_S = 12.0


# ── 谱门按素材自适应（2026-12-05）────────────────────────────────────────
# 谱门（维纳软增益）是为「带稳态背景噪声的音频」设计的：素材本来干净时它没有噪声
# 可压，噪声谱估计（每频点 40 分位 × 倍率）落到语音自己的谱谷与弱成分上，把齿音、
# 气声、共振峰尾部一并削掉。用 IndexTTS 自带的说话人编码器（CAMPPlus）做逐步消融、
# 四轮真实合成 A/B 与产物阶段拆解得到的结论：
#   - 参考侧：净化后参考与原始素材的声纹相似度，强谱门（倍率 2.5）只剩 0.61~0.89，
#     高通 / 削波修复 / 气声裁剪各步的影响都不超过 0.09。产物与真人的相似度，在
#     7 种素材条件下（语音留言 m4a、真实带噪 wav、人为叠加白噪 SNR8~15）没有一种
#     是强谱门最优 —— 干净素材不净化最高（0.82 对 0.56），带噪素材倍率 1.0 最高；
#   - 产物侧：模型直出本来干净、或只有谱门压不掉的非稳态成分时，谱门不降噪声底，
#     只让产物更不像本人（困冬实测 -0.11）；只有产物确带连成片的稳态噪声才有收益。
# 所以两个阶段都只在音频确有「响且连成片」的稳态噪声时才谱门；参考档启用时倍率取 1.0。
REF_GATE_NOISE_DBFS = -50.0    # 参考：有声区间最安静 10% 帧不高于此电平 → 素材本来安静，不谱门
REF_GATE_FLOOR_RATIO = 0.14    # 参考：贴着底噪电平 ±2 dB 的帧占比不到它 → 底噪只是零星间隙，不谱门
REF_GATE_NOISE_SCALE = 1.0     # 参考启用谱门时的噪声谱倍率（2.5 实测明显伤音色）
OUT_GATE_NOISE_DBFS = -60.0    # 产物：IndexTTS 干净产物的噪声底在 -80 dBFS 以下，高于 -60 才值得谱门
OUT_GATE_FLOOR_RATIO = 0.10    # 产物：贴底帧占比下限（低于它说明是气声 / 伪影这类非稳态成分，谱门无效）
OUT_GATE_LOUD_DBFS = -30.0     # 产物：噪声底响到这个程度时不论形状都谱门
# 参考告警：轻谱门之后最安静 10% 帧仍在这一电平以上 → 密集语音（间隙少，贴底帧
# 比例上不去）里背景声并没有压下去，要提醒换素材（见 reference_warning）
REF_WARN_FED_DBFS = -40.0


def gate_adapt_enabled() -> bool:
    """谱门自适应开关（默认开启，`MTTS_GATE_ADAPT=0` 恢复固定谱门，供 A/B）。"""
    return os.environ.get("MTTS_GATE_ADAPT", "1").strip().lower() not in _DISABLE_VALUES


def stationary_floor(x: np.ndarray, sr: int) -> dict:
    """稳态底噪检测：区分「连成片的背景底噪」与「安静的语音成分」。

    `noise_metrics` 的噪声底取「最安静 10% 帧」，分不清底噪与气声 / 弱音节 /
    字尾：响而密的气声录音也会读出 -35 dBFS 的「噪声底」（实测御姐.wav），而它
    并没有背景噪声。真底噪会在帧电平分布的低端堆出一个「底」—— 大量帧贴着
    同一电平；随语音起伏的弱成分则堆不出来。

    只统计有声区间（首、末个响亮帧之间），避开首尾的数字静音；区间内低于
    `DIGITAL_SILENCE_DBFS` 的帧同样不计（剪辑留下的真零间隙不代表底噪）。
    返回 `level_db`（最安静 10% 帧的 RMS 电平）、`floor_ratio`（落在该电平
    ±2 dB 内的帧占有声帧的比例）与参与统计的帧数。
    """
    db = _feats(x, sr)["db"]
    loud = np.flatnonzero(db >= np.percentile(db, 95) - 35.0)
    if loud.size == 0:
        return {"level_db": -240.0, "floor_ratio": 0.0, "frames": 0}
    q = db[loud[0]:loud[-1] + 1]
    q = q[q > DIGITAL_SILENCE_DBFS]
    if q.size == 0:
        return {"level_db": -240.0, "floor_ratio": 0.0, "frames": 0}
    k = max(1, int(0.10 * q.size))
    low = np.sort(q)[:k]
    level = float(20 * np.log10(np.sqrt(np.mean(10 ** (low / 10))) + 1e-12))
    return {"level_db": round(level, 1),
            "floor_ratio": round(float(np.mean(np.abs(q - level) <= 2.0)), 3),
            "frames": int(q.size)}


def gate_needed(stage: str, fl: dict) -> bool:
    """底噪检测结果 → 这段音频该不该谱门。"""
    if stage == "output" and fl["level_db"] > OUT_GATE_LOUD_DBFS:
        return True
    min_db, min_ratio = ((REF_GATE_NOISE_DBFS, REF_GATE_FLOOR_RATIO) if stage == "reference"
                         else (OUT_GATE_NOISE_DBFS, OUT_GATE_FLOOR_RATIO))
    return fl["level_db"] > min_db and fl["floor_ratio"] >= min_ratio


def denoise_adaptive(x: np.ndarray, sr: int, stage: str = "reference", *,
                     strength: float | None = None, noise_scale: float | None = None,
                     **kw) -> tuple[np.ndarray, dict]:
    """谱门按素材自适应的降噪入口；其余步骤（高通 / 削波修复 / 气声抑制 /
    分段响度 / 裁剪）照常，两个阶段（reference / output）通用。

    - 显式传入 `strength` / `noise_scale` → 按传入值固定（A/B 工具与旧调用方口径不变）；
    - 否则由 `stationary_floor` + `gate_needed` 判定：噪声够响且连成片 → 谱门开
      （参考档倍率取 `REF_GATE_NOISE_SCALE`）；不然关（`strength=0`，语音原样保留）。

    `info["gate"]` 记录判定依据：`mode`（fixed / on / off）、`floor`（底噪检测）、
    实际生效的 `strength` / `noise_scale`。`info["before"] / ["after"]` 是实际
    输出的噪声度量。
    """
    explicit = strength is not None or noise_scale is not None
    gate = {"mode": "fixed",
            "strength": float(DEFAULT_STRENGTH[stage] if strength is None else strength),
            "noise_scale": float(DEFAULT_NOISE_SCALE[stage] if noise_scale is None else noise_scale),
            "floor": None}
    if not explicit and gate_adapt_enabled():
        fl = stationary_floor(x, sr)
        gate["floor"] = fl
        noisy = gate_needed(stage, fl)
        gate["mode"] = "on" if noisy else "off"
        gate["strength"] = DEFAULT_STRENGTH[stage] if noisy else 0.0
        if noisy and stage == "reference":
            gate["noise_scale"] = REF_GATE_NOISE_SCALE
    y, info = denoise_array(x, sr, stage=stage,
                            strength=gate["strength"], noise_scale=gate["noise_scale"], **kw)
    info["gate"] = gate
    return y, info


def ref_select_enabled() -> bool:
    """参考音频取净段开关（默认开启，`MTTS_REF_SELECT=0` 可关做 A/B）。"""
    return os.environ.get("MTTS_REF_SELECT", "1").strip().lower() not in _DISABLE_VALUES


def _ref_frame_flags(ft: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """帧级：活跃 / 干净浊音 / 异常爆发（笑声、掌声、宽带冲击）。"""
    gate = _gate_db(ft)
    active = ft["db"] > gate
    voiced = active & (ft["per"] > 0.55) & (ft["flat"] < -8.0)
    # 笑声每次「哈」都是一次宽带爆发：电平高、周期性弱、谱平坦度高。
    # 稳态背景声电平贴近门限，用 gate+4 排除，交给谱门处理。
    burst = active & (ft["flat"] > -8.5) & (ft["per"] < 0.45) & (ft["db"] > gate + 4.0)
    return active, voiced, burst


def reference_quality(x: np.ndarray, sr: int, ft: dict | None = None) -> dict:
    """参考音频质量诊断 + 情感强度建议。

    `emo_alpha` 是给 `IndexTTS2.infer` 的建议值：官方在
    `emo_audio_prompt is None` 时会**强制**回退到 `spk_audio_prompt` 并把
    `emo_alpha` 置 1.0，即 `out = base_vec + 1.0*(emo_vec-base_vec) = emo_vec`
    —— GPT 条件完全由情感通道决定。参考越脏，越要压低这个权重（但不能
    到 0，会让韵律跑飞，见下方分级处的 A/B 记录）。
    """
    ft = ft or _feats(x, sr)
    active, voiced, burst = _ref_frame_flags(ft)
    n_act = max(1, int(active.sum()))
    m = noise_metrics(x)
    hf = float(np.median(ft["hf"][active])) if active.any() else 0.0
    v_ratio = round(float(voiced.sum() / n_act), 4)
    b_ratio = round(float(burst.sum() / n_act), 4)
    nf, snr = m["noise_floor_dbfs"], m["snr_db"]
    # 分级判据（口径同 analysis/noise_audit_20261112）：干净 IndexTTS 产物约
    # -90 dBFS；噪声底高于 -40 dBFS 基本可判定参考带噪。
    # 注意：安静素材（大量数字静音）会让 `_ref_frame_flags` 的 gate 偏低，
    # 把静音边缘误标成「爆发」，b_ratio 虚高。因此爆发比例只在噪声底确实
    # 偏高时才有定罪力；噪声底极低 / SNR 极高的一律判 clean。
    # （2026-11-22：谱门净化后此伪影更严重——温柔.wav b_ratio 6.7% → 17.8%
    # 而噪声底 -88.9 dBFS，把明明干净的净化结果卡在 noisy 档。帧级标志本身
    # 不改（怕误伤 2026-11-13 笑声样例的检出），改由 prepare_reference_array
    # 用**事件级**爆发检测器做档位修正，见该函数注释。）
    #
    # emo_alpha 不能压到 0：2026-11-13 三组 A/B（0 / 0.5 / 1，同一脏参考）
    # 显示 alpha=0 会让 GPT 韵律跑飞，句尾生成 1.4 s 静音被裁、产物噪声底
    # -44 dBFS；alpha=0.5 则 -74 dBFS / SNR 63 / 时长 5.17 s 正常。
    # 目标是**削弱**情感通道对脏参考的放大，不是彻底切断它。
    if (nf > -46.0 or snr < 38.0) or (b_ratio > 0.12 and nf > -60.0):
        grade, emo_alpha = "dirty", 0.5
    elif ((nf <= -58.0 and snr >= 48.0 and b_ratio < 0.04)
          or (nf <= -70.0 and snr >= 60.0)):
        grade, emo_alpha = "clean", 0.9
    else:
        grade, emo_alpha = "noisy", 0.7
    return {
        "noise_floor_dbfs": nf, "snr_db": snr, "clip_pct": m["clip_pct"],
        "voiced_ratio": v_ratio, "burst_ratio": b_ratio,
        "hf_3k_ratio": round(hf, 4), "grade": grade,
        "emo_alpha": emo_alpha, "duration_s": round(len(x) / sr, 3), "sr": int(sr),
    }


def select_reference_segment(x: np.ndarray, sr: int, *,
                             min_s: float = REF_MIN_S,
                             max_s: float = REF_MAX_S) -> tuple[np.ndarray, dict]:
    """多窗长滑动打分，挑最干净的单人语音段（不写文件，不改采样率）。

    不能用固定 8 秒长窗：10 秒素材里若笑声出现在 0.5~2 s 与 5~6.5 s，
    任何 8 秒窗都必然把至少一串笑声整个包进来（2026-11-13 实测踩过）。
    因此同时评估 3/4/5/6/8 秒窗，先按「爆发帧比例 <= 0.10」硬过滤，
    再在幸存窗口里挑浊音最足、噪声底最低、高频最多的那个，并轻微偏好短窗。
    """
    dur = len(x) / sr
    ft = _feats(x, sr)
    active, voiced, burst = _ref_frame_flags(ft)
    hop_s = ft["hop"] / sr
    n_frames = len(ft["db"])
    lengths = [w for w in (3.0, 4.0, 5.0, 6.0, 8.0) if w <= dur + 1e-3]
    if not lengths:
        lengths = [max(min_s, dur)]
    cands: list[dict] = []
    for win_s in lengths:
        if win_s > dur + 1e-3:
            continue
        starts = np.arange(0.0, dur - win_s + 1e-3, REF_WIN_HOP_S)
        if starts.size == 0:
            starts = np.array([0.0])
        for s in starts:
            i0 = max(0, int(s / hop_s))
            i1 = min(n_frames, int((s + win_s) / hop_s))
            if i1 - i0 < 8:
                continue
            sl = slice(i0, i1)
            a = active[sl]
            if a.sum() < 8:
                continue
            v = float(voiced[sl].sum() / a.sum())
            b = float(burst[sl].sum() / a.sum())
            db_w = ft["db"][sl]
            nf_w = float(np.percentile(db_w, 10))
            hf_w = float(np.median(ft["hf"][sl][a]))
            lvl_w = float(np.std(db_w[a]))
            score = (2.5 * v - 8.0 * b + 1.0 * hf_w
                     - 0.02 * max(0.0, nf_w + 60.0) - 0.01 * lvl_w
                     - 0.06 * win_s)
            cands.append({"score": score, "start": float(s), "win_s": win_s,
                          "voiced_ratio": v, "burst_ratio": b,
                          "noise_floor_dbfs": nf_w, "hf_3k_ratio": hf_w})
    if not cands:
        return x, {"selected": False, "start_s": 0.0, "end_s": round(dur, 3),
                   "reason": "无有效窗口"}
    clean = [c for c in cands if c["burst_ratio"] <= 0.10]
    best = max(clean or cands, key=lambda c: c["score"])
    from_clean = bool(clean)
    s, win_s = best["start"], best["win_s"]
    i0, i1 = int(s * sr), min(len(x), int((s + win_s) * sr))
    if win_s >= dur - 1e-3 and i0 == 0:
        return x, {"selected": False, "start_s": 0.0, "end_s": round(dur, 3),
                   "reason": "窗口覆盖全长，无需裁剪",
                   "burst_ratio": round(best["burst_ratio"], 4)}
    seg = x[i0:i1].copy()
    # 15 ms 淡入淡出：裁切边界的「咔哒」会被编码器当成冲击声学进去
    fade = min(int(0.015 * sr), len(seg) // 8)
    if fade > 1:
        seg[:fade] *= np.linspace(0.0, 1.0, fade)
        seg[-fade:] *= np.linspace(1.0, 0.0, fade)
    return seg, {
        "selected": True, "start_s": round(s, 3),
        "end_s": round(s + len(seg) / sr, 3), "window_s": round(win_s, 3),
        "voiced_ratio": round(best["voiced_ratio"], 4),
        "burst_ratio": round(best["burst_ratio"], 4),
        "noise_floor_dbfs": round(best["noise_floor_dbfs"], 2),
        "hf_3k_ratio": round(best["hf_3k_ratio"], 4),
        "score": round(best["score"], 4),
        "burst_gate_passed": from_clean,
    }


def _burst_is_anomaly(db: np.ndarray, s: int, e: int, hop: int, sr: int) -> tuple[bool, float | None]:
    """候选区间是不是「异常响」的爆发；返回 (是否保留, 比两侧邻近语音高出的 dB)。

    真爆发（笑声、喷麦、冲击）要么比两侧紧邻的语音都响出一截，要么自己持续
    足够久；词内辅音两头都挨着同样响的元音，两条都不满足。按「持续够久」
    保留、或上下文窗口取不到（候选区间占满全片）时第二个返回值为 None，
    后一种情况保守按爆发处理。
    """
    n = len(db)
    if (e - s + 1) * hop / sr >= BURST_LONG_S:
        return True, None
    ctx = max(1, int(BURST_CONTEXT_S * sr / hop))
    sides = [float(np.median(w)) for w in (db[max(0, s - ctx):s], db[e + 1:min(n, e + 1 + ctx)])
             if w.size]
    if not sides:
        return True, None
    jump = float(np.median(db[s:e + 1])) - max(sides)
    return jump >= BURST_JUMP_DB, jump


def suppress_bursts(x: np.ndarray, sr: int, *, ft: dict | None = None,
                    atten_db: float = -30.0) -> tuple[np.ndarray, dict]:
    """压掉参考音频里的笑声 / 喷麦 / 宽带冲击（不改时长、不动浊音帧）。

    `detect_breaths` 抓的是低电平长气声，笑声是**高电平宽带爆发**，判据不同，
    谱门又会把它们当成高分位「语音」保留 —— 因此必须单独处理。
    `zcr < 0.35` 专门放过 /s/ /sh/ 这类擦音，避免把齿音一起压掉。

    电平条件是「相对语音响度」的：爆发必须接近本素材最响的语音（见函数内注释），
    否则干净素材上的辅音会被误判。再叠一层**上下文条件**（`_burst_is_anomaly`）：
    只凭「响 + 宽带 + 不周期」仍会把词内的塞擦音 / 过渡段判成爆发（实测御姐
    素材 3 处里 2 处是词内辅音、语音留言 1 处是词首辅音），压出的 30 dB 凹陷
    会被模型当成本人的录音特征复现成噪声。两道护栏可用 `MTTS_BURST_GUARD=0`
    一起关掉，恢复 2026-12-05 之前的判据（A/B 用）。
    """
    ft = ft or _feats(x, sr)
    gate = _gate_db(ft)
    # 「高电平」要相对本素材的语音响度来定（2026-12-05）：活动门限 = 噪声底 +
    # 12 dB，干净素材上门限极低，任何比底噪高 4 dB 的帧都算「高电平」。实测两个
    # 真实样本（语音留言、气声录音）里被压掉的 7 处全是辅音（齿音、塞擦音、
    # 送气段），没有一处笑声 / 掌声：窄带语音留言里擦音的过零率低，
    # `zcr < 0.35` 的豁免失效；压出的 30 dB 凹陷还会被 IndexTTS 当成本人的
    # 录音特征复现成噪声（产物噪声底 -68 → -37 dBFS）。爆发至少要接近最响的语音。
    guard = burst_guard_enabled()
    speech_db = float(np.percentile(ft["db"], 90))
    level_gate = max(gate + 4.0, speech_db - BURST_LEVEL_DB) if guard else gate + 4.0
    burst = ((ft["db"] > level_gate) & (ft["flat"] > -8.5)
             & (ft["per"] < 0.45) & (ft["zcr"] < 0.35))
    hop = ft["hop"]
    min_frames = max(3, int(0.04 * sr / hop))
    events: list[tuple[int, int]] = []
    jumps: list[float | None] = []
    dropped = 0
    for s, e in _runs(burst, min_frames=min_frames):
        keep, jump = _burst_is_anomaly(ft["db"], s, e, hop, sr) if guard else (True, None)
        if keep:
            events.append((s, e))
            jumps.append(jump)
        else:
            dropped += 1
    info: dict = {"count": len(events), "atten_db": atten_db,
                  "speech_p90_db": round(speech_db, 1),
                  "level_gate_db": round(level_gate, 1),
                  # 过了帧级 + 电平条件、但被上下文条件放过的候选数（词内辅音等）
                  "context_dropped": dropped,
                  "events": [{"start": round(float(ft["t"][s]), 3),
                              "end": round(float(ft["t"][e]), 3),
                              "dur": round((e - s + 1) * hop / sr, 3),
                              "jump_db": None if j is None else round(float(j), 1)}
                             for (s, e), j in zip(events, jumps)]}
    if not events:
        return x, info
    gain_db = np.zeros(len(ft["db"]))
    for s, e in events:
        gain_db[s:e + 1] = atten_db
    # 30 ms 余弦斜坡，避免开关门「咔哒」
    k = max(3, int(0.030 * sr / hop))
    kernel = np.hanning(k)
    kernel /= kernel.sum()
    gain_db = np.convolve(gain_db, kernel, mode="same")
    g = np.interp(np.arange(len(x)) / sr, ft["t"], gain_db,
                  left=gain_db[0], right=gain_db[-1])
    y = x * (10.0 ** (g / 20.0))
    info["suppressed_s"] = round(float(np.sum(
        np.array([e["dur"] for e in info["events"]]))), 3)
    return y, info


def prepare_reference_array(x: np.ndarray, sr: int, **kw) -> tuple[np.ndarray, dict]:
    """参考音频准入总入口：统一 22.05 kHz → 质量诊断 → 取净段 → 谱门净化（按素材自适应）。

    返回 `(y, info)`；`info` 保留 `before/after`（老调用方打日志用），
    新增 `reference`：原始质量、选段信息、净化后质量与建议 `emo_alpha`、
    实际输出参考的噪声度量 `fed` 与谱门判定 `gate`。
    """
    x = np.asarray(x, dtype=np.float64).copy()
    if x.ndim > 1:
        x = x.mean(axis=1)
    # 先统一到 22.05 kHz 再做质量诊断：帧级谱平坦度 / 高频占比对采样率敏感，
    # 之前在 44.1 kHz 上算 raw、在 22.05 kHz 上算 clean，两个口径不可比。
    if sr != REF_TARGET_SR:
        x = sig.resample_poly(x, REF_TARGET_SR, sr)
        sr = REF_TARGET_SR
    peak = float(np.max(np.abs(x)))
    if peak > 0.97:
        x *= 0.97 / peak
    raw_q = reference_quality(x, sr)
    # 爆发抑制**始终执行**：谱门压不掉笑声/掌声，而它们会被情感编码器放大。
    # 取净段则只在超长素材上做，避免把正常长度的参考裁成信息不足的短片段。
    x, binfo = suppress_bursts(x, sr)
    if raw_q["duration_s"] > REF_LONG_S:
        seg, sel = select_reference_segment(x, sr)
    else:
        seg = x
        sel = {"selected": False, "start_s": 0.0,
               "end_s": round(len(x) / sr, 3),
               "reason": "素材长度在可用范围，整段保留（裁短会丢失音色信息）",
               "burst_ratio": raw_q["burst_ratio"]}
    # 谱门按素材自适应（见 denoise_adaptive）：干净素材不谱门 —— 强谱门会把
    # 齿音 / 气声当噪声削掉，模型克隆出来的就不是本人（2026-12-05 实测）。
    # EQ 目标随之是这同一份参考：素材若有连成片的底噪，谱门已经开过；干净
    # 素材剩下的房间声在 -50 dBFS 以下，而 timbre.equalize 只动 300~3000 Hz、
    # 限幅 ±4 dB，进不了包络。2026-11-13「未净化参照让产物噪声底恶化 21 dB」
    # 是带噪素材（噪声底 -40.8 dBFS）且 EQ 尚未锁高频时的情况，这里不适用。
    y, info = denoise_adaptive(seg, sr, **kw)
    # 档位（现在只决定 emo_alpha）按**最强净化**的结果判，与谱门是否启用无关：
    # 它判的是「稳态噪声全压掉之后还剩什么」。若按实际输出判，不谱门的干净素材
    # 会因原始 SNR 被判成 dirty。档位保持与旧实现逐素材一致（用户 11-22 实测
    # 抬高 emo_alpha 会走样）；「要不要警告换素材」另走 reference_warning ——
    # 这个档位的噪声底量到的是裁边后的淡入淡出斜坡，对它定罪素材是假警报。
    graded = y
    if info["gate"]["mode"] != "fixed":
        graded, _ = denoise_array(seg, sr, stage="reference")
    seg_q = reference_quality(graded, sr)
    # ── 帧级爆发标志在净化后虚高，但**不做档位提升**（2026-11-22 撤销）──
    # 谱门把房间声压掉后，活动门限贴着数字静音走，擦音/轻声字尾被成批误标
    # 「爆发」（温柔.wav 实测 b_ratio 6.7% → 17.8% 而噪声底 -88.9 dBFS），
    # 档位因此落在 noisy。曾用事件级检测器（count==0 且 nf≤-75 且 snr≥48）
    # 把档位提升到 clean —— 但提升会把 emo_alpha 从 0.7 抬到 0.9，**用户
    # 实测 3/3 试听样例音色走样**（情感通道 ≈ 全强度主导 GPT 条件向量，
    # 与 11-13 A/B 的 alpha=1.0 失败同机理）。教训：档位影响的不只是警告
    # 文案，还有 emo_alpha 这个听感强敏感参数；在没有按参考分层的 alpha
    # A/B 数据之前，保守档（0.7）优先。raw 档"dirty"的定罪力不受影响。
    fed_m = noise_metrics(y)
    fed_fl = stationary_floor(y, sr)
    info["reference"] = {
        "raw": raw_q, "bursts": binfo, "segment": sel, "clean": seg_q,
        "sr": int(sr), "duration_s": round(len(y) / sr, 3),
        "emo_alpha": seg_q["emo_alpha"],
        # 实际喂给模型这份参考的噪声度量，以及谱门判定依据
        "fed": {"noise_floor_dbfs": fed_m["noise_floor_dbfs"], "snr_db": fed_m["snr_db"]},
        "gate": info["gate"],
        "fed_floor": {"level_db": round(fed_fl["level_db"], 1),
                      "floor_ratio": round(fed_fl["floor_ratio"], 3)},
        "warning": reference_warning(info["gate"], fed_fl, binfo),
    }
    return y, info


def reference_warning(gate: dict, fed_floor: dict, bursts: dict) -> dict | None:
    """参考准入的告警依据（给入口脚本写结论用）。

    返回 `{"noise": …, "bursts": …, "floor": …}`，各项为 None 表示没有这毛病；
    固定谱门（对照模式）或调用方没带谱门判定时整体返回 None，由调用方沿用旧结论。

    只认**实际喂给模型的这份参考**里的证据，不跟档位 `grade` 走。档位是在
    「最强净化副本」上按 `noise_metrics` 算的，而它的「噪声底」= 最安静 10% 帧
    的 RMS：裁掉首尾静音后这 10% 帧落在片头片尾的淡入淡出斜坡上，几乎没有句间
    停顿的密集素材因此被判 dirty（语音留言 m4a：噪声底 -45 / SNR 21.6 dB），谱门
    本身还把这份副本的语音削掉了约 5 dB —— 拿它定罪素材是假警报（真实模型 A/B
    里这份素材原样喂给模型，声纹相似度反而最高）。档位只保留给 emo_alpha。

    - noise：轻谱门之后仍留有背景声。与谱门启用同一判据；另加一条兜底 —— 语音
      密集时几乎没有间隙、贴底帧比例上不去，但最安静的一成帧仍然很响，同样算；
    - bursts：压掉了比周围响得多的爆发（笑声 / 喷麦一类），谱门对它无能为力；
    - floor：句间底噪偏响、但没连成片，所以没谱门 —— 只提示不告警，没有
      证据说它伤音色。
    """
    if gate.get("mode") not in ("on", "off"):
        return None
    out = {"noise": None, "bursts": None, "floor": None}
    noisy = gate_needed("reference", fed_floor)
    if not noisy and gate["mode"] == "on" and fed_floor["level_db"] > REF_WARN_FED_DBFS:
        noisy = True
    if noisy:
        out["noise"] = {"level_db": round(fed_floor["level_db"], 1),
                        "floor_ratio": round(fed_floor["floor_ratio"], 3)}
    n_burst = int(bursts.get("count", 0))
    if n_burst > 0:
        jumps = [e["jump_db"] for e in bursts.get("events", []) if e.get("jump_db") is not None]
        out["bursts"] = {"count": n_burst,
                         "suppressed_s": round(float(bursts.get("suppressed_s", 0.0)), 3),
                         "max_jump_db": round(max(jumps), 1) if jumps else None}
    pre = gate.get("floor") or {}
    if gate["mode"] == "off" and float(pre.get("level_db", -240.0)) > REF_GATE_NOISE_DBFS:
        out["floor"] = {"level_db": round(float(pre["level_db"]), 1),
                        "floor_ratio": round(float(pre["floor_ratio"]), 3)}
    return out


def denoise_wav(src: str | Path, dst: str | Path | None = None, *,
                stage: str = "reference", strength: float | None = None,
                floor: float | None = None, declip: bool = True,
                noise_scale: float | None = None, exponent: float = 2.0,
                profile_pct: float | None = None,
                ref_select: bool | None = None,
                preserve_prosody: bool = False) -> dict:
    """读 wav/mp3 → 降噪 → 写 PCM_16 wav；`dst=None` 表示原地覆盖（原子替换）。

    `stage="reference"` 默认额外做「取净段」（`MTTS_REF_SELECT=0` 可关）：
    谱门压不掉笑声 / BGM / 多人声，必须在克隆前把它们从参考音频里裁掉。

    `preserve_prosody=True`（P1-5）：训练语料/真声切片保留换气、动态与首尾
    停顿；谱门/高通/削波修复仍执行。试听与克隆参考不要打开。
    """
    src = Path(src)
    x, sr = sf.read(str(src), always_2d=True)
    mono = x.mean(axis=1).astype(np.float64)
    kw = dict(strength=strength, floor=floor, declip=declip,
              noise_scale=noise_scale, exponent=exponent, profile_pct=profile_pct,
              preserve_prosody=preserve_prosody)
    use_select = stage == "reference" and (
        ref_select_enabled() if ref_select is None else bool(ref_select))
    if use_select:
        y, info = prepare_reference_array(mono, sr, **kw)
        sr = REF_TARGET_SR
    else:
        # 全时间线净化（真声切片 / 声纹锚点）与产物降噪：谱门同样按素材自适应
        y, info = denoise_adaptive(mono, sr, stage=stage, **kw)
    out = Path(dst) if dst else src
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".dn.tmp.wav")
    sf.write(str(tmp), y, sr, subtype="PCM_16")
    os.replace(tmp, out)
    info.update({"src": str(src), "dst": str(out), "sr": sr,
                 "duration_s": round(len(y) / sr, 3),
                 "ref_select": use_select})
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
    ap.add_argument("--no-breath", action="store_true", help="关闭气声（喘息）抑制")
    ap.add_argument("--no-level", action="store_true", help="关闭分段响度对齐")
    ap.add_argument("--no-ref-select", action="store_true",
                    help="关闭参考音频取净段（回归/对照用）")
    ap.add_argument("--no-gate-adapt", action="store_true",
                    help="关闭谱门自适应，固定用默认强度（回归/对照用）")
    ap.add_argument("--no-burst-guard", action="store_true",
                    help="关闭爆发抑制的防误判护栏，恢复 2026-12-05 之前的判据（回归/对照用）")
    a = ap.parse_args()
    if a.no_breath:
        os.environ["MTTS_BREATH"] = "0"
    if a.no_level:
        os.environ["MTTS_LEVEL_EVEN"] = "0"
    if a.no_ref_select:
        os.environ["MTTS_REF_SELECT"] = "0"
    if a.no_gate_adapt:
        os.environ["MTTS_GATE_ADAPT"] = "0"
    if a.no_burst_guard:
        os.environ["MTTS_BURST_GUARD"] = "0"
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
