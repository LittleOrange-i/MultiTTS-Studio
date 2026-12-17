# -*- coding: utf-8 -*-
"""音频素材预处理/筛选：音质、背景音/音乐嫌疑、说话人聚类/目标说话人、文本清洗与去重。

这是 `dataset.prepare_real_voice_dataset` 的「提纯层」，面向真实场景：
一段音频里可能同时有目标说话人、其他人声、背景音乐、环境噪声。原则是：

    能净化则净化（立体声中置/自适应谱门/可选外部人声分离）
    不能净化则拦截（音质/SNR/噪声底/谱平坦度/说话人校验/文本异常/重复）

所有阈值都可通过 spec 覆盖；默认阈值以 CAM++ 声纹与项目现有真声切片标定。
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

from .denoise import noise_metrics

DEFAULT_FILTERS: dict[str, Any] = {
    "min_duration_s": 0.8,
    "max_duration_s": 10.0,
    "min_text_chars": 2,
    "min_chars_per_sec": 0.6,
    "max_chars_per_sec": 9.0,
    "min_snr_db": 12.0,
    "max_noise_floor_dbfs": -40.0,
    "max_clip_pct": 1.0,
    "max_silence_ratio": 0.85,
    "max_spectral_flatness_db": -8.0,
    "max_char_ratio": 0.45,
    "max_repeat_run": 3,
    "min_unique_char_ratio": 0.30,
    "banned_phrases": [
        "字幕", "请不吝点赞", "订阅", "打赏", "明镜", "感谢观看",
        "谢谢观看", "Amara", "字幕由", "校对", "翻译",
    ],
}

DEFAULT_SPEAKER: dict[str, Any] = {
    "mode": "dominant",          # dominant | target_ref | multi | all
    "target_ref": None,          # target_ref 模式：目标说话人短参考音频路径
    "cluster_threshold": None,   # None → 按编码器类型取默认
    "min_target_cos": None,
    "min_centroid_cos": None,
    "min_self_consistency": None,
    "min_speaker_segments": 5,   # multi 模式：每个说话人成包最少合格片段数
    "min_speaker_seconds": 30.0, # multi 模式：每个说话人成包最少合格秒数
}

# 按声纹编码器标定的默认阈值（campplus 同人≥0.64/异人≤0.18；cepstral 同人≈0.987/异人≈0.936）
_SPEAKER_DEFAULTS = {
    "campplus": {"cluster": 0.50, "target": 0.45, "centroid": 0.45, "consistency": 0.35},
    "cepstral": {"cluster": 0.970, "target": 0.960, "centroid": 0.960, "consistency": 0.930},
    "wavlm": {"cluster": 0.80, "target": 0.75, "centroid": 0.75, "consistency": 0.65},
    "mel": {"cluster": 0.90, "target": 0.85, "centroid": 0.85, "consistency": 0.80},
}


def _norm(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float32).reshape(-1)
    return v / (float(np.linalg.norm(v)) + 1e-9)


def spectral_flatness_db(wav: np.ndarray, sr: int) -> float:
    """帧级谱平坦度中位数（dB）：语音约 -20 dB，白噪/宽带噪声趋近 0 dB。"""
    x = np.asarray(wav, dtype=np.float32).reshape(-1)
    n = max(64, int(0.03 * sr))
    hop = max(1, int(0.01 * sr))
    if x.size < n:
        return -120.0
    fr = np.lib.stride_tricks.sliding_window_view(x, n)[::hop] * np.hanning(n)
    mag = np.abs(np.fft.rfft(fr, axis=1)) + 1e-12
    flat = 10.0 * np.log10(
        np.exp(np.mean(np.log(mag), axis=1)) / (np.mean(mag, axis=1) + 1e-12) + 1e-12)
    return float(np.median(flat))


def audio_quality(wav: np.ndarray, sr: int, filters: dict | None = None) -> tuple[list[str], dict]:
    """计算音质指标并返回拒绝原因。不跑 VAD（切片阶段已跑）。"""
    f = {**DEFAULT_FILTERS, **(filters or {})}
    x = np.asarray(wav, dtype=np.float32).reshape(-1)
    dur = x.size / max(1, sr)
    nm = noise_metrics(x)
    flat = spectral_flatness_db(x, sr)
    silence = float(np.mean(np.abs(x) < 10 ** (-38 / 20))) if x.size else 1.0
    metrics = {
        "duration_s": round(dur, 3),
        "rms": nm.get("rms"),
        "peak": nm.get("peak"),
        "snr_db": nm.get("snr_db"),
        "noise_floor_dbfs": nm.get("noise_floor_dbfs"),
        "clip_pct": nm.get("clip_pct"),
        "silence_ratio": round(silence, 4),
        "spectral_flatness_db": round(flat, 2),
        # 背景音乐/持续噪声嫌疑：低 SNR + 高噪声底 + 噪声样谱（仅作可解释提示）
        "bgm_suspicion": round(
            max(0.0, (float(f["min_snr_db"]) - float(nm.get("snr_db") or 0.0))
                / max(1.0, float(f["min_snr_db"])))
            + max(0.0, (float(nm.get("noise_floor_dbfs") or -120.0)
                        - float(f["max_noise_floor_dbfs"])) / 20.0)
            + max(0.0, (flat - float(f["max_spectral_flatness_db"])) / 20.0), 3),
    }
    reasons: list[str] = []
    if dur < float(f["min_duration_s"]):
        reasons.append("too_short_duration")
    if dur > float(f["max_duration_s"]):
        reasons.append("too_long_duration")
    if float(nm.get("rms") or 0.0) < 1e-4:
        reasons.append("near_silent")
    if float(nm.get("clip_pct") or 0.0) > float(f["max_clip_pct"]):
        reasons.append("clipping")
    if silence > float(f["max_silence_ratio"]):
        reasons.append("too_much_silence")
    if float(nm.get("snr_db") or 0.0) < float(f["min_snr_db"]):
        reasons.append("low_snr_or_bgm")
    if float(nm.get("noise_floor_dbfs") or -120.0) > float(f["max_noise_floor_dbfs"]):
        reasons.append("noise_floor_high")
    if flat > float(f["max_spectral_flatness_db"]):
        reasons.append("music_or_noise_like")
    return reasons, metrics


def _longest_run(text: str) -> int:
    best = cur = 1 if text else 0
    for a, b in zip(text, text[1:]):
        if a == b:
            cur += 1
            best = max(best, cur)
        else:
            cur = 1
    return best


def text_sanity(text: str, duration_s: float, filters: dict | None = None) -> tuple[list[str], dict]:
    """ASR 文本质量检查：长度、语速、重复、幻觉/字幕口播短语。"""
    f = {**DEFAULT_FILTERS, **(filters or {})}
    t = (text or "").strip()
    chars = len(t)
    cps = chars / max(0.1, float(duration_s or 0.0))
    counts = Counter(t.replace(" ", ""))
    max_char_ratio = (max(counts.values()) / chars) if chars else 1.0
    unique_ratio = (len(counts) / chars) if chars else 0.0
    run = _longest_run(t.replace(" ", ""))
    banned_hits = [p for p in f.get("banned_phrases", []) if p and p.lower() in t.lower()]
    metrics = {
        "chars": chars,
        "chars_per_sec": round(cps, 2),
        "max_char_ratio": round(max_char_ratio, 3),
        "unique_char_ratio": round(unique_ratio, 3),
        "max_repeat_run": run,
        "banned_hits": banned_hits,
    }
    reasons: list[str] = []
    if chars < int(f["min_text_chars"]):
        reasons.append("too_short_text")
    if chars > 0 and cps < float(f["min_chars_per_sec"]):
        reasons.append("text_too_slow")
    if cps > float(f["max_chars_per_sec"]):
        reasons.append("text_too_fast")
    if chars > 0 and max_char_ratio > float(f["max_char_ratio"]):
        reasons.append("text_repetition")
    if run >= int(f["max_repeat_run"]):
        reasons.append("text_repetition")
    if chars >= 4 and unique_ratio < float(f["min_unique_char_ratio"]):
        reasons.append("text_repetition")
    if banned_hits:
        reasons.append("banned_phrase")
    return reasons, metrics


def _embed_file(enc, path: str) -> tuple[np.ndarray, float, float, np.ndarray | None]:
    import soundfile as sf

    x, sr = sf.read(path, always_2d=True)
    x = x.mean(axis=1).astype(np.float32)
    e = _norm(enc.embed(x, sr))
    half_cos = None
    mid = x.size // 2
    if mid >= int(sr * 0.4) and (x.size - mid) >= int(sr * 0.4):
        try:
            a = _norm(enc.embed(x[:mid], sr))
            b = _norm(enc.embed(x[mid:], sr))
            half_cos = float(a @ b)
        except Exception:
            half_cos = None
    return x, sr, e, half_cos


def _cluster(embs: list[np.ndarray], durations: list[float], threshold: float) -> tuple[list[int], list[dict]]:
    """按时长从大到小的贪心余弦聚类；返回 (每条标签, 簇信息按总时长降序)。"""
    n = len(embs)
    order = sorted(range(n), key=lambda i: durations[i], reverse=True)
    clusters: list[dict] = []
    labels = [-1] * n
    for i in order:
        best_j, best_cos = -1, -1.0
        for j, cl in enumerate(clusters):
            c = float(embs[i] @ cl["centroid"])
            if c > best_cos:
                best_cos, best_j = c, j
        if best_j >= 0 and best_cos >= threshold:
            cl = clusters[best_j]
            labels[i] = best_j
            cl["members"].append(i)
            cl["seconds"] += durations[i]
            # 时长加权更新质心
            w = durations[i] / max(1e-6, cl["seconds"])
            cl["centroid"] = _norm((1 - w) * cl["centroid"] + w * embs[i])
        else:
            clusters.append({"members": [i], "seconds": durations[i],
                             "centroid": embs[i].copy()})
            labels[i] = len(clusters) - 1
    order_idx = sorted(range(len(clusters)), key=lambda j: clusters[j]["seconds"], reverse=True)
    remap = {old: new for new, old in enumerate(order_idx)}
    labels = [remap[l] if l >= 0 else -1 for l in labels]
    clusters = [clusters[j] for j in order_idx]
    for new_j, cl in enumerate(clusters):
        cl["id"] = new_j
        cl["count"] = len(cl["members"])
        cl["seconds"] = round(float(cl["seconds"]), 2)
        cl["centroid"] = cl["centroid"]
    return labels, clusters


def curate_speakers(records: list[dict], spec_speaker: dict | None,
                    enc, base_dir: Path | None = None) -> dict:
    """对通过音质筛选的记录做说话人聚类/目标说话人校验，就地写入 reject_reasons。

    records 每项需含：wav, duration_s, reject_reasons（list）。
    返回 speaker_summary（编码器、阈值、簇信息、模式等）。
    """
    sp = {**DEFAULT_SPEAKER, **(spec_speaker or {})}
    kind = getattr(enc, "kind", "unknown")
    defaults = _SPEAKER_DEFAULTS.get(kind, _SPEAKER_DEFAULTS["campplus"])
    thr_cluster = float(sp["cluster_threshold"] if sp["cluster_threshold"] is not None else defaults["cluster"])
    thr_target = float(sp["min_target_cos"] if sp["min_target_cos"] is not None else defaults["target"])
    thr_centroid = float(sp["min_centroid_cos"] if sp["min_centroid_cos"] is not None else defaults["centroid"])
    thr_cons = float(sp["min_self_consistency"] if sp["min_self_consistency"] is not None else defaults["consistency"])
    mode = str(sp.get("mode") or "dominant")

    eligible = [i for i, r in enumerate(records) if not r.get("reject_reasons")]
    embs: list[np.ndarray] = []
    halfs: list[float | None] = []
    dur: list[float] = []
    ok_idx: list[int] = []
    for i in eligible:
        r = records[i]
        try:
            _, _, e, hc = _embed_file(enc, r["wav"])
            embs.append(e)
            halfs.append(hc)
            dur.append(float(r.get("duration_s") or 0.0))
            ok_idx.append(i)
        except Exception as e:  # noqa: BLE001
            r.setdefault("reject_reasons", []).append("speaker_embed_failed")
            r.setdefault("speaker", {})["error"] = f"{type(e).__name__}: {e}"

    summary: dict[str, Any] = {
        "mode": mode, "encoder_kind": kind,
        "thresholds": {"cluster": thr_cluster, "target": thr_target,
                       "centroid": thr_centroid, "consistency": thr_cons},
        "eligible": len(ok_idx), "clusters": [], "target_ref": None,
    }
    if not ok_idx:
        return summary

    target_emb = None
    target_path = sp.get("target_ref")
    if mode == "target_ref":
        if target_path:
            p = Path(str(target_path))
            if not p.is_absolute() and base_dir is not None:
                p = base_dir / p
            if p.is_file():
                try:
                    _, _, target_emb, _ = _embed_file(enc, str(p))
                    summary["target_ref"] = str(p.resolve())
                except Exception as e:  # noqa: BLE001
                    summary["target_ref_error"] = f"{type(e).__name__}: {e}"
            else:
                summary["target_ref_error"] = f"文件不存在：{p}"
        if target_emb is None:
            summary["warning"] = "target_ref 不可用，退回 dominant 聚类"
            mode = "dominant"
            summary["mode"] = mode

    if mode == "target_ref" and target_emb is not None:
        labels = [0] * len(ok_idx)
        clusters = [{"id": 0, "count": len(ok_idx), "seconds": round(sum(dur), 2),
                     "centroid": target_emb}]
        for k, i in enumerate(ok_idx):
            r = records[i]
            cos = float(embs[k] @ target_emb)
            r.setdefault("speaker", {}).update({
                "cluster": 0, "cos_target": round(cos, 4),
                "half_consistency": None if halfs[k] is None else round(halfs[k], 4),
            })
            if cos < thr_target:
                r.setdefault("reject_reasons", []).append("speaker_other")
            if halfs[k] is not None and halfs[k] < thr_cons:
                r.setdefault("reject_reasons", []).append("speaker_inconsistent")
        summary["clusters"] = [{"id": 0, "count": len(ok_idx),
                                "seconds": round(sum(dur), 2), "kept": True}]
        return summary

    labels, clusters = _cluster(embs, dur, thr_cluster)
    dominant = 0
    for k, i in enumerate(ok_idx):
        r = records[i]
        cl_id = labels[k]
        cl = clusters[cl_id] if 0 <= cl_id < len(clusters) else None
        centroid = cl["centroid"] if cl else embs[k]
        cos_c = float(embs[k] @ centroid)
        r.setdefault("speaker", {}).update({
            "cluster": cl_id,
            "cos_centroid": round(cos_c, 4),
            "half_consistency": None if halfs[k] is None else round(halfs[k], 4),
        })
        if mode == "dominant":
            if cl_id != dominant:
                r.setdefault("reject_reasons", []).append("speaker_other")
            elif cos_c < thr_centroid:
                r.setdefault("reject_reasons", []).append("speaker_uncertain")
        elif mode == "multi":
            # 多说话人分拣：保留全部簇，交给上层按簇拆分为多个 speaker 数据集
            if cos_c < thr_centroid:
                r.setdefault("reject_reasons", []).append("speaker_uncertain")
        if halfs[k] is not None and halfs[k] < thr_cons:
            r.setdefault("reject_reasons", []).append("speaker_inconsistent")
    summary["clusters"] = [{
        "id": cl["id"], "count": cl["count"], "seconds": cl["seconds"],
        "kept": bool(mode != "dominant" or cl["id"] == dominant),
        "sources": sorted({records[ok_idx[m]]["source"] for m in cl["members"]}),
    } for cl in clusters]
    return summary


def dedupe_text(records: list[dict], *, group_by_speaker: bool = False) -> dict:
    """相同 normalized 文本只保留质量最高的一条（按 SNR、时长排序）。

    group_by_speaker=True 时按 (说话人簇, 文本) 分组，避免不同说话人同句误杀。
    """
    groups: dict[Any, list[int]] = {}
    for i, r in enumerate(records):
        if r.get("reject_reasons"):
            continue
        txt = (r.get("text_normalized") or r.get("text") or "").strip()
        if txt:
            if group_by_speaker:
                cl = (r.get("speaker") or {}).get("cluster")
                key: Any = (cl, txt)
            else:
                key = txt
            groups.setdefault(key, []).append(i)
    dropped = 0
    for txt, idxs in groups.items():
        if len(idxs) <= 1:
            continue
        idxs_sorted = sorted(
            idxs,
            key=lambda i: (float((records[i].get("audio") or {}).get("snr_db") or 0.0),
                           float(records[i].get("duration_s") or 0.0)),
            reverse=True)
        for i in idxs_sorted[1:]:
            records[i].setdefault("reject_reasons", []).append("duplicate_text")
            dropped += 1
    return {"duplicate_groups": sum(1 for v in groups.values() if len(v) > 1),
            "dropped": dropped}
