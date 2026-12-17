"""音频解码、重采样、质检与 VAD 切片。

设计要点：
- 统一用 ffmpeg 解成 f32le / 单声道，避免引入 pydub 的隐式依赖；
- 参考音频可能是 48kHz 立体声、VITS 底模是 8kHz，两端必须**同带宽比较**，
  否则声纹相似度会被高频能量差主导（见 speaker.bandlimit_to）。
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import soundfile as sf

from .util import find_ffmpeg, run


def decode(path: str | Path, sr: int = 16000) -> np.ndarray:
    """解码任意音频为 float32 单声道波形。"""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"音频不存在：{p}")
    ffmpeg = find_ffmpeg()
    out = run([
        ffmpeg, "-v", "error", "-nostdin", "-i", str(p),
        "-map", "0:a:0", "-ac", "1", "-ar", str(sr),
        "-f", "f32le", "-acodec", "pcm_f32le", "-",
    ], capture=True)
    wav = np.frombuffer(out.stdout, dtype="<f4").astype(np.float32)
    if wav.size == 0:
        raise RuntimeError(f"ffmpeg 未能解码音频：{p}")
    return wav


def resample(wav: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    if src_sr == dst_sr:
        return np.asarray(wav, dtype=np.float32)
    from scipy.signal import resample_poly
    g = math.gcd(int(src_sr), int(dst_sr))
    return resample_poly(np.asarray(wav, np.float32), dst_sr // g, src_sr // g).astype(np.float32)


def bandlimit(wav: np.ndarray, src_sr: int, cutoff_sr: int = 8000, work_sr: int = 16000) -> np.ndarray:
    """把参考音频降到模型带宽（8k）再升到声纹编码器工作采样率（16k）。

    这样参考音频与 8k 合成语音在频带上可比，声纹余弦相似度才有意义。
    """
    # 只有模型带宽不低于源采样率时才无需重采样。模型 8k、源 16k 时
    # cutoff=8000 并不代表“已经 8k 带宽”——必须降到 8k 再升回 16k。
    if src_sr == work_sr and cutoff_sr >= src_sr:
        return np.asarray(wav, np.float32)
    low = resample(np.asarray(wav, np.float32), src_sr, cutoff_sr)
    return resample(low, cutoff_sr, work_sr)


def save_wav(path: str | Path, wav: np.ndarray, sr: int) -> str:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    w = np.asarray(wav, dtype=np.float32).reshape(-1)
    peak = float(np.max(np.abs(w))) if w.size else 0.0
    if peak > 0.999:
        w = w / peak * 0.98
    # PCM_16 落盘（2026-11-22）：此前 subtype="FLOAT" 写出的是 32-bit IEEE float
    # WAV（WAVE_FORMAT_IEEE_FLOAT + PEAK 块），资源管理器预览/部分播放器/IM 传输
    # 链路对它的支持参差，个别按 PCM 硬解的播放器会变调，试听体验差且体积翻倍。
    # 16-bit 的 -96dB 量化底噪远低于正常语音电平；训练端 librosa.load 读回仍是
    # 归一化 float32，mel 数值无可闻差异。
    sf.write(str(p), w, sr, subtype="PCM_16")
    return str(p)


def energy_vad(
    wav: np.ndarray,
    sr: int,
    *,
    frame_ms: int = 30,
    min_seg_s: float = 1.2,
    max_seg_s: float = 9.0,
    pad_s: float = 0.12,
    silence_db: float = -38.0,
) -> list[tuple[float, float]]:
    """基于短时能量的轻量 VAD：返回 [(start_sec, end_sec), ...]。

    不依赖 silero/onnx 模型，保证离线可用；够用于「切出可用参考片段 / 语料质检」。
    """
    w = np.asarray(wav, np.float32)
    if w.size < sr * 0.3:
        return []
    hop = max(1, int(sr * frame_ms / 1000))
    n = w.size // hop
    frames = w[: n * hop].reshape(n, hop)
    rms = np.sqrt((frames * frames).mean(axis=1) + 1e-12)
    db = 20 * np.log10(rms + 1e-9)
    # 自适应阈值：以本段最响 10% 的均值为基准，向下取 silence_db
    ref = float(np.percentile(db, 90))
    thr = ref + silence_db
    voiced = db > thr
    # 3 帧闭运算填小空隙
    k = 3
    ext = np.convolve(voiced.astype(np.int8), np.ones(k, np.int8), mode="same") > 0
    segs: list[tuple[float, float]] = []
    start = None
    for i, v in enumerate(list(ext) + [False]):
        if v and start is None:
            start = i
        elif not v and start is not None:
            a = start * hop / sr
            b = i * hop / sr
            start = None
            a = max(0.0, a - pad_s)
            b = min(w.size / sr, b + pad_s)
            if b - a >= min_seg_s:
                # 过长片段按 max_seg_s 切开
                while b - a > max_seg_s:
                    segs.append((a, a + max_seg_s))
                    a += max_seg_s
                if b - a >= 0.6:
                    segs.append((a, b))
    return segs


def quick_quality_check(wav: np.ndarray, sr: int) -> tuple[bool, str]:
    """轻量语料质检（用于合成语料的质量门槛，不合格整条丢弃）。

    与 `quality_report` 同一套客观口径，但只做四查、不跑 VAD（够快，
    可对每条语料执行）：
    1. 电平：近静音（RMS < 1e-4 ≈ -80 dBFS）—— 带着整句文本进训练就是毒样本；
    2. 削波：>2% 采样点贴顶（与 quality_report.usable 的 clipping<0.02 同阈值）；
    3. 静音占比：以本条 90 分位帧电平为基准、低 38 dB 的帧占比 >85%
       （energy_vad 的相对口径 —— 不用绝对阈值，避免误杀整体电平偏低的语料）；
    4. SNR：最响 25% 帧对最静 10% 帧的电平差 < 8 dB（denoise.noise_metrics
       同一口径）—— 2026-11-21 补的第二道闸：静音占比是**相对**判定，纯噪声
       片段"自比"永远通过（噪声就是它的 90 分位），只有 SNR 能拦住它。
       8 dB 极保守：干净 TTS 产物实测 40+ dB、降噪后的真声切片 15~35 dB，
       只有近乎"噪声里说话"的毒样本才会落进来。

    注意这不是"修"而是"拦"：能被 denoise 修好的问题不在此拦截
    （后处理在落盘前已完成），这里拦的是修不好的（串词/近静音/大面积削波）。
    """
    w = np.asarray(wav, np.float32).reshape(-1)
    if w.size < sr // 2:  # <0.5s：与编排层旧口径一致
        return False, "时长不足 0.5s"
    rms = float(np.sqrt((w * w).mean()))
    if rms < 1e-4:
        return False, f"电平过低（RMS {rms:.2e}，近静音）"
    clipping = float(np.mean(np.abs(w) > 0.99))
    if clipping > 0.02:
        return False, f"削波 {clipping:.1%}"
    frame = max(1, int(sr * 0.03))
    n = w.size // frame
    if n >= 10:
        frames = w[: n * frame].reshape(n, frame)
        db = 20 * np.log10(np.sqrt((frames * frames).mean(axis=1)) + 1e-9)
        ref = float(np.percentile(db, 90))
        silence = float(np.mean(db < ref - 38.0))
        if silence > 0.85:
            return False, f"静音占比 {silence:.0%}"
    # SNR 闸（第四查）：denoise 缺失/异常时跳过，绝不因可选检查阻断质检
    try:
        from .denoise import noise_metrics
        m = noise_metrics(w)
        snr = float(m.get("snr_db") or 0.0)
        if snr < 8.0:
            return False, f"SNR 过低（{snr:.1f} dB < 8 dB，噪声里说话/纯噪声）"
    except Exception:  # noqa: BLE001
        pass
    return True, ""


def quality_report(wav: np.ndarray, sr: int) -> dict:
    """给出可解释的客观质检结果（不臆造 MOS 分）。"""
    w = np.asarray(wav, np.float32)
    dur = w.size / max(1, sr)
    rms = float(np.sqrt((w * w).mean())) if w.size else 0.0
    peak = float(np.max(np.abs(w))) if w.size else 0.0
    clipping = float(np.mean(np.abs(w) > 0.99)) if w.size else 0.0
    silence = float(np.mean(np.abs(w) < 10 ** (-38 / 20))) if w.size else 1.0
    segs = energy_vad(w, sr)
    voiced = sum(b - a for a, b in segs)
    return {
        "duration_s": round(dur, 2),
        "sample_rate": int(sr),
        "rms": round(rms, 6),
        "peak": round(peak, 4),
        "clipping_ratio": round(clipping, 5),
        "silence_ratio": round(silence, 4),
        "voiced_s": round(voiced, 2),
        "voiced_segments": len(segs),
        "usable": bool(dur >= 3.0 and voiced >= 2.0 and clipping < 0.02),
        "hint": (
            "素材可用" if dur >= 3.0 and voiced >= 2.0 and clipping < 0.02
            else "有效人声偏少或削波过多：建议换一段 10 秒以上、无背景音乐的清晰人声"
        ),
    }


def _split_long_clip(seg: np.ndarray, sr: int, *,
                     max_s: float = 10.0, min_s: float = 1.2) -> list[np.ndarray]:
    """把超长 VAD 片段在低能量点切成 ≤max_s 的块（P1-10）。

    旧实现让 `melo_finetune` 直接丢弃 >11 s 的真声切片 —— 5~10 分钟长录音
    里常有 12~20 s 的整段，白丢。这里在 `[max_s-2, max_s]` 内找 32 ms 帧
    RMS 最低点下刀（优先落在停顿上），每块 ≥min_s；切完由调用方逐块 ASR，
    文本仍与音频一一对应。
    """
    dur = float(len(seg)) / max(1, sr)
    if dur <= max_s:
        return [seg]
    n = max(1, int(0.032 * sr))
    hop = max(1, int(0.010 * sr))
    if len(seg) < n * 2:
        return [seg]
    fr = np.lib.stride_tricks.sliding_window_view(seg, n)[::hop]
    rms = np.sqrt(np.mean(fr ** 2, axis=1) + 1e-12)
    parts: list[np.ndarray] = []
    start = 0
    total = len(seg)
    guard = 0
    while (total - start) / sr > max_s and guard < 64:
        guard += 1
        lo = start + int(max(min_s, max_s - 2.0) * sr)
        hi = start + int(max_s * sr)
        lo = max(start + int(min_s * sr), min(lo, total - 1))
        hi = min(total - int(min_s * sr), max(hi, lo + 1))
        fi_lo = max(0, lo // hop)
        fi_hi = min(len(rms), max(fi_lo + 1, hi // hop))
        if fi_hi > fi_lo:
            cut = (fi_lo + int(np.argmin(rms[fi_lo:fi_hi]))) * hop
        else:
            cut = start + int(max_s * sr)
        cut = max(start + int(min_s * sr), min(cut, total - int(min_s * sr)))
        if cut <= start:
            break
        parts.append(seg[start:cut])
        start = cut
    tail = seg[start:]
    if len(tail) / sr >= min_s:
        parts.append(tail)
    return [p for p in parts if len(p) / sr >= min_s] or [seg]


def slice_reference(path: str | Path, sr: int = 44100,
                    max_segments: int | None = None,
                    max_clip_s: float = 10.0,
                    max_clips: int = 300):
    """解码并按 VAD 切成若干片段，返回 (片段波形列表, 质检报告)。

    ⚠️ 默认采样率 **44100**（2026-12-12 Phase 1）：melo 底模是 44.1 kHz，
    旧默认 16000/22050 会让 8~11 kHz 以上空白，训练高频只能由 HiFiGAN 猜，
    产物有明显颗粒感/沙沙声。ASR 侧自己会重采样到 16k
    （`recognizer.transcribe(decode(p, 16000))`），不需要在这里降采样。

    `max_clip_s`（P1-10）：单个 VAD 片段超过它时在低能量点切块，不再让
    `melo_finetune` 整条丢弃 >11 s 的真声；每块由调用方单独 ASR。

    一个有效片段都没切出时**直接失败**（2026-11-21 修复）：旧实现把 ≤30s 的
    整段音频原样当参考样本 —— 纯音乐/纯噪声会一路污染目标声纹、target_f0、
    电平基准与 ×3 加权的真声切片，构建"成功"但产物与目标无关。混合来源
    调用方（build._reference_asr_pairs）会捕获此异常降级为纯仿音路线；
    纯 reference 来源则如实构建失败，让用户换素材。

    ⚠️ energy_vad 是**相对**阈值，纯噪声/纯音乐也能"切出片段"（噪声的帧间
    起伏天然超过 p90−38dB）。因此每个切片还要过 `quick_quality_check`
    （含 SNR 闸）：噪声对自身的帧起伏比 < 8 dB，必然被拒；全部切片不合格
    时同样 raise。
    """
    wav = decode(path, sr)
    # 上限按素材时长自适应（2026-12-11）：旧默认 12 段会把 10 分钟长参考
    # 截成 ~1 分钟，真声微调路线永远吃不饱。短素材（<48s）仍是 12 段；
    # 长素材按每 4 秒一段放宽，硬上限 300 段（ASR/训练成本可控）。
    if max_segments is None:
        _dur = float(np.asarray(wav).size) / max(1, sr)
        max_segments = max(12, min(300, int(_dur / 4.0)))
    report = quality_report(wav, sr)
    segs = energy_vad(wav, sr)
    clips = []
    dropped = 0
    max_clips = max(1, int(max_clips))
    for a, b in segs[:max_segments]:
        seg = wav[int(a * sr): int(b * sr)]
        if seg.size < sr * 0.8:
            continue
        for part in _split_long_clip(seg, sr, max_s=max_clip_s):
            if part.size < sr * 0.8:
                continue
            ok, reason = quick_quality_check(part, sr)
            if not ok:
                dropped += 1
                continue
            clips.append(part)
            if len(clips) >= max_clips:
                break
        if len(clips) >= max_clips:
            break
    if not clips:
        detail = f"（{dropped} 个候选片段均未通过质检：噪声/近静音/削波）" if dropped else ""
        raise RuntimeError(
            "未检测到有效人声片段" + detail +
            "（音频可能为纯音乐/噪声/静音）；请换一段 10 秒以上、无背景音乐的清晰人声"
        )
    if dropped:
        report = dict(report)
        report["hint"] = report["hint"] + f"；{dropped} 个片段因质检不合格被丢弃"
    return clips, report
