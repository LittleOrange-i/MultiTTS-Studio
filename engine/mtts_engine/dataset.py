"""真实人声音频数据集：净化/分离 → VAD 切片 → 音质筛选 → 说话人聚类/目标校验 → ASR 转写 → 文本清洗 → 去重。

面向真实场景：一段音频里可能有目标说话人、其他人声、背景音乐、环境噪声。
流水线原则是「能净化则净化，不能净化则拦截」：

    原始音频
      → 可选人声分离（spec.separation：demucs / 外部命令；缺省不启用）
      → 立体声中置下混（-ac 1 即 (L+R)/2，抑制反相/宽声场背景音乐；记录 side/mid 比）
      → 自适应谱门降噪（sources.cleaned_reference_wav；仅稳态噪声，干净素材自动关闭）
      → slice_reference(energy VAD + quick_quality_check)
      → 音质筛选（时长/静音/削波/SNR/噪声底/谱平坦度/背景音乐嫌疑）
      → 说话人筛选（CAM++ 聚类保留主说话人，或用 target_ref 校验目标说话人；
                   半窗一致性拦截多人/重叠/音色不稳片段）
      → ASR 打标（Paraformer-zh；仅对通过音质+说话人筛选的片段转写）
      → 文本清洗（长度/语速/重复/口播幻觉短语）
      → 文本去重
      → accepted 落 reference/ 与 transcripts.tsv；rejected 落 rejected/ 并记录原因

产物：
- `reference/*.wav` 合格切片（PCM_16 / sr / mono）
- `transcripts.jsonl` 全部候选（含 accepted/status/reject_reasons/各项指标）
- `transcripts.tsv` 仅合格样本（wav\\ttext，供训练）
- `rejected.jsonl` 被拦截样本及原因
- `review.tsv` 人工抽检表
- `report.json` 汇总（通过/拦截计数、原因分布、簇信息、阈值）
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from . import asr as asr_mod
from .audio_io import decode, save_wav, slice_reference
from .curate import (
    DEFAULT_FILTERS,
    DEFAULT_SPEAKER,
    audio_quality,
    curate_speakers,
    dedupe_text,
    text_sanity,
)
from .sources import _log_slice_quality, cleaned_reference_wav
from .util import log, normalize_cn_numbers, progress

REPO_ROOT = Path(__file__).resolve().parents[2]
_AUDIO_EXTS = {".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma"}


def _resolve(value: str | Path | None, base: Path) -> Path | None:
    if value is None or str(value).strip() == "":
        return None
    p = Path(str(value)).expanduser()
    return p if p.is_absolute() else (base / p)


def _audio_info(path: Path) -> dict:
    """读取音频元信息；libsndfile 不支持时退回 ffmpeg 解码测时长。"""
    try:
        with sf.SoundFile(str(path)) as f:
            return {"sample_rate": int(f.samplerate), "channels": int(f.channels),
                    "frames": int(f.frames), "subtype": f.subtype,
                    "duration_s": round(f.frames / max(1, f.samplerate), 3)}
    except Exception:  # noqa: BLE001 —— m4a/aac 等走 ffmpeg
        w = decode(path, 16000)
        return {"sample_rate": None, "channels": 1, "frames": int(w.size),
                "subtype": None, "duration_s": round(w.size / 16000.0, 3)}


def _collect_inputs(spec: dict, base: Path) -> list[Path]:
    files: list[Path] = []
    for item in (spec.get("inputs") or []):
        p = _resolve(item, base)
        if p is None:
            continue
        if p.is_dir():
            files.extend(sorted(q for q in p.iterdir()
                                if q.is_file() and q.suffix.lower() in _AUDIO_EXTS))
        elif p.is_file():
            files.append(p)
    raw_dir = _resolve(spec.get("raw_dir"), base)
    if raw_dir and raw_dir.is_dir():
        files.extend(sorted(q for q in raw_dir.iterdir()
                            if q.is_file() and q.suffix.lower() in _AUDIO_EXTS))
    seen: set[str] = set()
    out: list[Path] = []
    for p in files:
        key = str(p.resolve())
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def _stereo_info(path: Path) -> dict:
    """检测立体声宽声场（背景音乐/环境声常见）；单声道 downmix 即 mid。"""
    try:
        x, sr = sf.read(str(path), always_2d=True)
        ch = int(x.shape[1])
        if ch >= 2:
            l, r = x[:, 0].astype(np.float64), x[:, 1].astype(np.float64)
            mid = (l + r) / 2.0
            side = (l - r) / 2.0
            mr = float(np.sqrt(np.mean(mid ** 2)) + 1e-9)
            srms = float(np.sqrt(np.mean(side ** 2)))
            return {"channels": ch, "side_mid_ratio": round(srms / mr, 3),
                    "center_extract": "mid_downmix",
                    "note": "side/mid 高说明宽声场背景音乐/环境声较多，mid 下混可抑制部分反相成分"}
        return {"channels": ch, "side_mid_ratio": None, "center_extract": "mono"}
    except Exception as e:  # noqa: BLE001
        return {"channels": None, "side_mid_ratio": None,
                "error": f"{type(e).__name__}: {e}"}


def _run_separation(raw: Path, clean_dir: Path, spec: dict) -> tuple[str, dict]:
    """可选人声分离：demucs 或自定义命令；失败/未启用时退回原音频。"""
    sep = spec.get("separation") or {}
    engine = str(sep.get("engine") or "none").strip().lower()
    info: dict[str, Any] = {"engine": engine, "applied": False}
    if engine in ("", "none", "off", "false"):
        return str(raw), info
    dst = clean_dir / f"{raw.stem}.vocals.wav"
    try:
        if engine == "command":
            tpl = sep.get("command")
            if not tpl:
                raise RuntimeError("separation.command 为空")
            cmd = str(tpl).format(inp=str(raw), out=str(dst), stem=raw.stem,
                                  outdir=str(clean_dir), python=sys.executable)
            r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
            info["returncode"] = r.returncode
            if r.returncode != 0 or not dst.is_file():
                raise RuntimeError(f"command rc={r.returncode}: {r.stderr[-300:]}")
        elif engine == "demucs":
            model = str(sep.get("model") or "htdemucs")
            tmp = clean_dir / f".sep_{raw.stem}"
            if tmp.exists():
                shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True, exist_ok=True)
            r = subprocess.run(
                [sys.executable, "-m", "demucs", "--two-stems", "vocals",
                 "-n", model, "-o", str(tmp), str(raw)],
                capture_output=True, text=True)
            info["returncode"] = r.returncode
            cand = tmp / model / raw.stem / "vocals.wav"
            if r.returncode != 0 or not cand.is_file():
                raise RuntimeError(f"demucs rc={r.returncode}: {r.stderr[-300:]}")
            shutil.copy2(cand, dst)
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            raise RuntimeError(f"未知 separation.engine={engine}")
        info.update({"applied": True, "path": str(dst.resolve())})
        log("info", f"人声分离完成（{raw.name}，engine={engine}）")
        return str(dst), info
    except Exception as e:  # noqa: BLE001 —— 分离失败不阻断，后续靠筛选拦截
        info["error"] = f"{type(e).__name__}: {e}"
        log("warn", f"人声分离不可用/失败（{raw.name}，退回原音频）：{info['error']}")
        return str(raw), info


def prepare_real_voice_dataset(spec: dict[str, Any]) -> dict:
    """执行真实人声数据集预处理、筛选、转写；返回 report（同时落盘 report.json）。"""
    t0 = time.time()
    base = _resolve(spec.get("base_dir"), REPO_ROOT) or REPO_ROOT
    out_dir = _resolve(spec.get("out_dir") or "dist/real-voice-dataset", base)
    assert out_dir is not None
    out_dir.mkdir(parents=True, exist_ok=True)
    clean_dir = out_dir / "clean"
    ref_dir = out_dir / "reference"
    rej_dir = out_dir / "rejected"
    for d in (clean_dir, ref_dir, rej_dir):
        d.mkdir(parents=True, exist_ok=True)

    sr = int(spec.get("sr") or 44100)
    max_clip_s = float(spec.get("max_clip_s") or 10.0)
    max_segments = spec.get("max_segments")
    max_segments = int(max_segments) if max_segments is not None else None
    use_denoise = bool(spec.get("denoise", True))
    use_asr = bool(spec.get("asr", True))
    asr_threads = max(1, int(spec.get("asr_threads") or 2))
    normalize_numbers = bool(spec.get("normalize_numbers", True))
    filters = {**DEFAULT_FILTERS, **(spec.get("filters") or {})}
    if "min_text_chars" in spec and "min_text_chars" not in (spec.get("filters") or {}):
        filters["min_text_chars"] = int(spec["min_text_chars"])
    speaker_cfg = {**DEFAULT_SPEAKER, **(spec.get("speaker") or {})}
    is_multi = str(speaker_cfg.get("mode") or "dominant").lower() == "multi"
    max_clips = int(spec.get("max_clips") or 300)
    keep_rejected = bool(spec.get("keep_rejected_wavs", True))
    do_dedupe = bool(spec.get("dedupe_text", True))
    asr_all = bool(spec.get("asr_all_candidates", False))
    data_dir = (spec.get("data_dir") or os.environ.get("MTTS_DATA_DIR") or "")
    if use_asr and not data_dir:
        raise RuntimeError("启用 ASR 转写需要 data_dir（--data-dir 或 spec.data_dir）")
    if data_dir:
        os.environ.setdefault("MTTS_DATA_DIR", str(data_dir))
        _ff = Path(str(data_dir)) / "tools" / "ffmpeg.exe"
        if _ff.is_file():
            os.environ.setdefault("MTTS_FFMPEG", str(_ff))

    raw_files = _collect_inputs(spec, base)
    if not raw_files:
        raise RuntimeError(f"没有找到输入音频（raw_dir={spec.get('raw_dir')}）")

    # 清理本流程负责的旧产物（保留 raw/ 与用户其它文件）
    for p in list(ref_dir.glob("ref-*.wav")) + list(rej_dir.glob("ref-*.wav")) \
            + list(clean_dir.glob("*.wav")):
        try:
            p.unlink()
        except OSError:
            pass
    for d in clean_dir.glob(".sep_*"):
        if d.is_dir():
            shutil.rmtree(d, ignore_errors=True)

    report: dict[str, Any] = {
        "dataset": spec.get("name") or out_dir.name,
        "out_dir": str(out_dir),
        "source_repo": spec.get("source_repo"),
        "source_url": spec.get("source_url"),
        "asr_model": spec.get("asr_model_label")
                      or "sherpa-onnx-paraformer-zh-2023-09-14 (int8)",
        "config": {k: v for k, v in spec.items() if k != "inputs"},
        "preprocess": {
            "separation": spec.get("separation") or {"engine": "none"},
            "stereo": "ffmpeg -ac 1 = (L+R)/2 mid downmix；记录 side/mid 比",
            "denoise": use_denoise,
            "clean": "mtts_engine.sources.cleaned_reference_wav"
                     "(stage=reference, ref_select=False)",
            "slice": f"mtts_engine.audio_io.slice_reference(sr={sr}, "
                     f"max_clip_s={max_clip_s}, max_segments={max_segments})",
            "slice_format": f"PCM_16 / {sr} Hz / mono",
            "filters": filters,
            "speaker": speaker_cfg,
            "asr_input": "mtts_engine.audio_io.decode(wav, 16000) -> ParaformerAsr.transcribe",
            "text": "asr.clean_text"
                    + (" + util.normalize_cn_numbers" if normalize_numbers else ""),
            "dedupe_text": do_dedupe,
            "keep_rejected_wavs": keep_rejected,
        },
        "raw": [],
        "slices": [],
        "failures": [],
        "sources": {},
    }

    # ── 1. 净化/分离 + VAD 切片 + 音质筛选 ────────────────────────────────
    candidates: list[dict] = []
    for raw in raw_files:
        try:
            info = _audio_info(raw)
            stereo = _stereo_info(raw)
            sep_path, sep_info = _run_separation(raw, clean_dir, spec)
            clean_path = (cleaned_reference_wav(sep_path, clean_dir / f"{raw.stem}.wav")
                          if use_denoise else sep_path)
            clips, qreport = slice_reference(
                clean_path, sr=sr, max_segments=max_segments,
                max_clip_s=max_clip_s, max_clips=max_clips)
            _log_slice_quality(qreport, len(clips), clips=clips, sr=sr)
            made = 0
            for i, clip in enumerate(clips):
                name = f"ref-{raw.stem}-{i:03d}.wav"
                p = save_wav(ref_dir / name, clip, sr)
                reasons, aq = audio_quality(clip, sr, filters)
                rec = {
                    "id": Path(p).stem,
                    "wav": str(Path(p).resolve()),
                    "relpath": f"reference/{name}",
                    "source": raw.name,
                    "sample_rate": sr, "channels": 1,
                    "frames": int(len(clip)), "subtype": "PCM_16",
                    "duration_s": round(len(clip) / max(1, sr), 3),
                    "audio": aq,
                    "reject_reasons": list(reasons),
                    "text": "", "text_normalized": "", "chars": 0,
                    "accepted": False, "status": "rejected",
                }
                candidates.append(rec)
                made += 1
            report["raw"].append({
                "file": raw.name,
                "path": str(raw.resolve()),
                "bytes": raw.stat().st_size,
                "sha256": hashlib.sha256(raw.read_bytes()).hexdigest(),
                **info,
                "stereo": stereo,
                "separation": sep_info,
                "clean": (str(Path(clean_path).resolve())
                          if use_denoise or sep_info.get("applied") else None),
                "slices": made,
                "quality": qreport,
            })
            report["sources"][raw.name] = made
            log("info", f"预处理 {raw.name}：{made} 段候选切片")
        except Exception as e:  # noqa: BLE001 —— 单个源失败记录后继续
            report["failures"].append(
                {"file": raw.name, "error": f"{type(e).__name__}: {e}"})
            log("warn", f"预处理失败 {raw.name}：{type(e).__name__}: {e}")

    if not candidates:
        raise RuntimeError("预处理后没有任何候选切片（详见 report.failures）")

    # ── 2. 说话人筛选（聚类主说话人 / target_ref 校验 / 半窗一致性） ──────
    speaker_summary: dict[str, Any] = {"mode": speaker_cfg.get("mode"), "disabled": True}
    try:
        from .speaker import SpeakerEncoder
        enc = SpeakerEncoder()
        speaker_summary = curate_speakers(candidates, speaker_cfg, enc, base)
    except Exception as e:  # noqa: BLE001
        speaker_summary = {"mode": speaker_cfg.get("mode"),
                           "error": f"{type(e).__name__}: {e}"}
        log("warn", f"说话人筛选不可用（跳过该层）：{speaker_summary['error']}")
    report["speaker"] = speaker_summary

    # ── 3. ASR 打标 + 文本质量筛选（只转写已通过音质+说话人的片段） ───────
    recognizer = None
    if use_asr:
        recognizer = asr_mod.try_load(data_dir, num_threads=asr_threads)
        if recognizer is None:
            log("warn", "ASR 未就绪（models/asr 缺模型或 sherpa-onnx 未安装）："
                        "候选切片将标记 asr_unavailable 并拦截")
    to_transcribe = [r for r in candidates if asr_all or not r["reject_reasons"]]
    for i, rec in enumerate(to_transcribe):
        progress(i + 1, len(to_transcribe), f"转写 {i + 1}/{len(to_transcribe)}")
        if recognizer is None:
            rec["reject_reasons"].append("asr_unavailable")
            continue
        try:
            raw_text = recognizer.transcribe(decode(rec["wav"], 16000))
            text = asr_mod.clean_text(raw_text)
        except Exception as e:  # noqa: BLE001
            log("warn", f"切片 {rec['id']} 转写失败：{type(e).__name__}: {e}")
            rec["reject_reasons"].append("asr_failed")
            continue
        norm = normalize_cn_numbers(text) if normalize_numbers else text
        rec["text"] = text
        rec["text_normalized"] = norm
        rec["chars"] = len(text)
        treasons, tq = text_sanity(text, rec["duration_s"], filters)
        rec["text_quality"] = tq
        rec["reject_reasons"].extend(treasons)

    # ── 4. 文本去重（多说话人模式按簇内去重，避免不同人同句误杀） ────────
    dedupe_summary = dedupe_text(candidates, group_by_speaker=is_multi) if do_dedupe else {
        "duplicate_groups": 0, "dropped": 0}

    # ── 5. 落盘：单说话人 → reference/；多说话人 → speakers/speaker_XX/reference/ ──
    speakers_root = out_dir / "speakers"
    if is_multi:
        if speakers_root.exists():
            shutil.rmtree(speakers_root, ignore_errors=True)
        speakers_root.mkdir(parents=True, exist_ok=True)
    jsonl_lines: list[str] = []
    tsv_lines: list[str] = []
    rejected_lines: list[str] = []
    review_lines = [
        "id\tsource\tduration_s\taccepted\treject_reasons\ttext\tsnr_db\t"
        "noise_floor_dbfs\tspectral_flatness_db\tbgm_suspicion\tspeaker_cluster\t"
        "speaker_cos\tcluster_cos\thalf_consistency\tchars_per_sec"
    ]
    accepted_n = 0
    rejected_n = 0
    reason_counts: dict[str, int] = {}
    for rec in candidates:
        # 去重原因统一；空文本也视为不合格（训练需要音频-文本对）
        reasons = list(dict.fromkeys(rec.get("reject_reasons") or []))
        rec["reject_reasons"] = reasons
        ok = not reasons
        rec["accepted"] = bool(ok)
        rec["status"] = "ok" if ok else "rejected"
        p = Path(rec["wav"])
        if not ok:
            rejected_n += 1
            for r in reasons:
                reason_counts[r] = reason_counts.get(r, 0) + 1
            if keep_rejected:
                rp = rej_dir / p.name
                try:
                    if p.is_file():
                        shutil.move(str(p), str(rp))
                    rec["wav"] = str(rp.resolve())
                    rec["relpath"] = f"rejected/{rp.name}"
                    rec["rejected_wav_kept"] = True
                except Exception:  # noqa: BLE001
                    rec["rejected_wav_kept"] = p.is_file()
            else:
                try:
                    if p.is_file():
                        p.unlink()
                except OSError:
                    pass
                rec["rejected_wav_kept"] = False
        else:
            accepted_n += 1
            if is_multi:
                cl = (rec.get("speaker") or {}).get("cluster")
                spk_name = f"speaker_{int(cl) if cl is not None else 0:02d}"
                spk_ref = speakers_root / spk_name / "reference"
                spk_ref.mkdir(parents=True, exist_ok=True)
                rp = spk_ref / p.name
                try:
                    if p.is_file() and p.resolve() != rp.resolve():
                        shutil.move(str(p), str(rp))
                except Exception:  # noqa: BLE001
                    pass
                rec["wav"] = str(rp.resolve())
                rec["relpath"] = f"speakers/{spk_name}/reference/{rp.name}"
                rec["speaker_id"] = spk_name
            else:
                tsv_lines.append(f"{p.resolve()}\t{rec['text_normalized']}")

        line = json.dumps(rec, ensure_ascii=False)
        jsonl_lines.append(line)
        if not ok:
            rejected_lines.append(line)
        sp = rec.get("speaker") or {}
        aq = rec.get("audio") or {}
        tq = rec.get("text_quality") or {}
        review_lines.append("\t".join(str(x) for x in [
            rec["id"], rec["source"], rec["duration_s"],
            "1" if ok else "0", ",".join(reasons) or "-",
            (rec.get("text") or "").replace("\t", " ").replace("\n", " "),
            aq.get("snr_db"), aq.get("noise_floor_dbfs"),
            aq.get("spectral_flatness_db"), aq.get("bgm_suspicion"),
            sp.get("cluster"), sp.get("cos_target", sp.get("cos_centroid")),
            sp.get("cos_centroid"), sp.get("half_consistency"),
            tq.get("chars_per_sec"),
        ]))

    manifest: dict[str, Any] | None = None
    if is_multi:
        # 多说话人：全局仅保留审计文件，训练集按 speaker 拆分到 speakers/speaker_XX/
        for old in ("transcripts.jsonl", "transcripts.tsv"):
            try:
                (out_dir / old).unlink()
            except OSError:
                pass
        (out_dir / "all_records.jsonl").write_text(
            "\n".join(jsonl_lines) + ("\n" if jsonl_lines else ""), encoding="utf-8")
        min_seg = int(speaker_cfg.get("min_speaker_segments") or 5)
        min_sec = float(speaker_cfg.get("min_speaker_seconds") or 30.0)
        code_prefix = str(spec.get("voice_code_prefix") or "speaker")
        name_prefix = str(spec.get("voice_name_prefix") or (spec.get("name") or out_dir.name))
        clusters = (speaker_summary.get("clusters") or [])
        manifest_speakers: list[dict] = []
        cluster_ids = sorted(
            {int(c.get("id", 0)) for c in clusters}
            | {int((r.get("speaker") or {}).get("cluster"))
               for r in candidates
               if r.get("accepted") and (r.get("speaker") or {}).get("cluster") is not None})
        for cid in cluster_ids:
            spk_name = f"speaker_{cid:02d}"
            spk_dir = speakers_root / spk_name
            recs = [r for r in candidates
                    if r.get("accepted") and int((r.get("speaker") or {}).get("cluster", -1)) == cid]
            segs = len(recs)
            secs = round(sum(float(r.get("duration_s") or 0.0) for r in recs), 2)
            reasons_q: list[str] = []
            if segs < min_seg:
                reasons_q.append("too_few_segments")
            if secs < min_sec:
                reasons_q.append("too_short_seconds")
            qualified = not reasons_q
            spk_rep = {
                "speaker_id": spk_name,
                "dataset": f"{spec.get('name') or out_dir.name}-{spk_name}",
                "cluster": cid,
                "dataset_dir": str(spk_dir.resolve()),
                "segments": segs,
                "seconds": secs,
                "qualified": qualified,
                "reasons": reasons_q,
                "min_required": {"segments": min_seg, "seconds": min_sec},
                "voice_code": f"{code_prefix}_{cid:02d}",
                "voice_name": f"{name_prefix} 说话人{cid + 1}",
                "sources": sorted({r.get("source") for r in recs}),
                "sample_texts": [r.get("text") for r in recs[:3]],
                "mean_cluster_cos": round(
                    float(np.mean([(r.get("speaker") or {}).get("cos_centroid", 0.0)
                                   for r in recs])) if recs else 0.0, 4),
            }
            manifest_speakers.append(spk_rep)
            if segs > 0:
                (spk_dir / "reference").mkdir(parents=True, exist_ok=True)
                (spk_dir / "transcripts.jsonl").write_text(
                    "\n".join(json.dumps(r, ensure_ascii=False) for r in recs) + "\n",
                    encoding="utf-8")
                (spk_dir / "transcripts.tsv").write_text(
                    "\n".join(f"{Path(r['wav']).resolve()}\t{r['text_normalized']}" for r in recs) + "\n",
                    encoding="utf-8")
                (spk_dir / "report.json").write_text(
                    json.dumps({
                        "speaker_id": spk_name,
                        "cluster": cid,
                        "segments": segs,
                        "seconds": secs,
                        "qualified": qualified,
                        "reasons": reasons_q,
                        "voice_code": spk_rep["voice_code"],
                        "voice_name": spk_rep["voice_name"],
                        "slices": recs,
                    }, ensure_ascii=False, indent=2), encoding="utf-8")
        manifest = {
            "dataset": spec.get("name") or out_dir.name,
            "mode": "multi",
            "speaker_encoder": speaker_summary.get("encoder_kind"),
            "thresholds": {"min_speaker_segments": min_seg,
                           "min_speaker_seconds": min_sec},
            "speakers": manifest_speakers,
            "qualified_speakers": [s["speaker_id"] for s in manifest_speakers if s["qualified"]],
        }
        (speakers_root / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        (out_dir / "transcripts.jsonl").write_text(
            "\n".join(jsonl_lines) + ("\n" if jsonl_lines else ""), encoding="utf-8")
        (out_dir / "transcripts.tsv").write_text(
            "\n".join(tsv_lines) + ("\n" if tsv_lines else ""), encoding="utf-8")
    (out_dir / "rejected.jsonl").write_text(
        "\n".join(rejected_lines) + ("\n" if rejected_lines else ""), encoding="utf-8")
    (out_dir / "review.tsv").write_text(
        "\n".join(review_lines) + "\n", encoding="utf-8")

    bad: list[str] = []
    for rec in candidates:
        if not rec["accepted"]:
            continue
        p = Path(rec["wav"])
        if not p.is_file():
            bad.append(f"missing:{p}")
        elif rec.get("sample_rate") != sr or rec.get("channels") != 1:
            bad.append(f"format:{p}")
        if use_asr and not rec.get("text"):
            bad.append(f"empty_text:{p}")

    report["slices"] = candidates
    report["speaker"] = speaker_summary
    report["dedupe"] = dedupe_summary
    if manifest is not None:
        report["manifest"] = str((speakers_root / "manifest.json").resolve())
        report["speakers"] = manifest["speakers"]
        report["qualified_speakers"] = manifest["qualified_speakers"]
    report["summary"] = {
        "raw_files": len(raw_files),
        "raw_ok": len(report["raw"]),
        "candidates": len(candidates),
        "accepted": accepted_n,
        "rejected": rejected_n,
        "accepted_seconds": round(sum(r["duration_s"] for r in candidates if r["accepted"]), 2),
        "rejected_seconds": round(sum(r["duration_s"] for r in candidates if not r["accepted"]), 2),
        "reject_reason_counts": dict(sorted(reason_counts.items(), key=lambda kv: -kv[1])),
        "speaker_encoder": speaker_summary.get("encoder_kind"),
        "speaker_mode": speaker_summary.get("mode"),
        "qualified_speakers": (manifest or {}).get("qualified_speakers", []),
        "asr_model_dir": str(asr_mod.find_asr_model(data_dir)) if use_asr else None,
        "asr_loaded": recognizer is not None,
        "format_errors": bad,
        "elapsed_s": round(time.time() - t0, 1),
    }
    report["ok"] = bool(accepted_n > 0 and not bad)
    (out_dir / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    log("info", f"数据集就绪：{report['summary']}")
    return report


def load_transcript_pairs(out_dir: str | Path, *,
                          min_chars: int = 2) -> list[tuple[str, str]]:
    """读取预处理产物，返回训练用的 [(wav_abs, text)]（优先 normalized 文本）。

    只返回 accepted/status=ok 且未被拦截的样本；兼容旧版 transcripts.jsonl
    （无 accepted 字段时按 status == "ok" 判断）。
    """
    d = Path(out_dir)
    jl = d / "transcripts.jsonl"
    if jl.is_file():
        rows = [json.loads(line) for line in
                jl.read_text(encoding="utf-8").splitlines() if line.strip()]
        pairs: list[tuple[str, str]] = []
        for r in rows:
            if r.get("accepted") is False:
                continue
            if r.get("reject_reasons"):
                continue
            status = r.get("status")
            if status and status not in ("ok", "accepted"):
                continue
            text = (r.get("text_normalized") or r.get("text") or "").strip()
            wav = r.get("wav")
            if wav and len(text) >= min_chars and Path(wav).is_file():
                pairs.append((str(wav), text))
        return pairs
    tsv = d / "transcripts.tsv"
    if tsv.is_file():
        pairs = []
        for line in tsv.read_text(encoding="utf-8").splitlines():
            if "\t" not in line:
                continue
            wav, text = line.split("\t", 1)
            if wav.strip() and len(text.strip()) >= min_chars:
                pairs.append((wav.strip(), text.strip()))
        return pairs
    raise FileNotFoundError(f"找不到 transcripts.jsonl / transcripts.tsv：{d}")
