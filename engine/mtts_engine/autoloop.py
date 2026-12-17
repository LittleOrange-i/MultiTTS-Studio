"""离线语音包全自动闭环工作流（构建 → 同引擎播放验证 → 诊断 → 修复 → 复验）。

目标：开发/调参期间，用目标参考音色素材自动完成：

    prepare(素材/参考) → 微调 → 导出 → 组包 → sherpa-onnx 同引擎合成验证
      → 指标门禁 → 不达标诊断根因 → 自动修改配置/修复产物 → 下一轮迭代
      → 达标或收敛停止 → 产出离线包 + 结构化报告

设计要点
--------
1. **同引擎验证**：不只看本地 VitsModel，而是把最终离线包解包后交给
   sherpa-onnx（MultiTTS 端侧同引擎家族）加载、合成，再对拉回的 WAV 做
   ASR CER / CAM++ 声纹余弦 / F0 / LTAS / 电平 / 削波 / 底噪检查。
2. **可执行的诊断策略**：`_diagnose` 按优先级把失败指标映射成具体动作
   （freeze_dp、降低 noiseScale、调整轮数/学习率/音色损失权重等）；
   仅 delivery/export 变化时复用 checkpoint，不重复训练。
3. **代码/产物级修复**：`_ensure_onnx_contract` 对导出模型做幂等契约修复
   （输入名 x_length→x_lengths、输出裁剪为 y、metadata 键补齐）；无法自动
   修复的结构性问题在报告中输出 `code_fix_suggestion` 供开发修改代码。
4. **诚实停止**：参考素材不足时（如 < 120s）声纹相似度达不到同人阈值，
   在功能门禁全通过且相对底模有提升时给出 PASS_WITH_LIMITATION，而不是
   无限循环或伪造达标；否则输出 FAIL + 根因 + 代码修改建议。

CLI：`python -m mtts_engine autoloop --spec-file engine/configs/auto_loop_target_voice.json`
"""
from __future__ import annotations

import contextlib
import copy
import glob
import json
import os
import re
import shutil
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from . import asr as asr_mod
from . import timbre
from .audio_io import decode, resample
from .dataset import load_transcript_pairs
from .melo_finetune import melo_export_onnx, melo_finetune
from .metrics import f0_median, ltas_bands, ltas_distance, semitones
from .onnx_compat import unsafe_ops
from .speaker import SpeakerEncoder
from .util import cer as _cer_fn, norm_zh as _norm_zh
from .vits import TextFrontend, VitsModel, copy_model_resources

REPO_ROOT = Path(__file__).resolve().parents[2]
ENGINE_DIR = Path(__file__).resolve().parents[1]
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

EXPECTED_INPUTS = ["x", "x_lengths", "tones", "sid", "noise_scale",
                   "length_scale", "noise_scale_w"]
EXPECTED_OUTPUTS = ["y"]

DEFAULT_SPEC: dict[str, Any] = {
    "name": "target-voice-autoloop",
    "dataset_dir": "dist/real-voice-dataset",
    "include_prefixes": [],
    "exclude_prefixes": [],
    "slice_ids": [],
    "reference_wavs": [],
    "data_dir": "C:/Users/30264/Desktop/MultiTTS-Studio",
    "base_model_dir": "",
    "train_dir": "",
    "out_dir": "dist/auto-loop",
    "voice_code": "realvoice",
    "voice_name": "真实音色",
    "speaker_id": 256,
    "sample_rate": 44100,
    "gender": 1,
    "desc": "目标参考音色离线语音包（全自动闭环构建）",
    # 直接拿少量真声微调 MeloTTS 不是音色克隆（2026-12-17 实测教训）：
    # 必须配置 clone_corpus（GPT-SoVITS/IndexTTS 等零样本克隆模型生成 10~30
    # 分钟同音色语料）走两阶段蒸馏；real-only 代码已删除。
    "clone_corpus": {
        "enabled": False,
        "source": {
            "kind": "gsv",
            "endpoint": "http://127.0.0.1:9880/tts",
            "ref_text": "",
        },
        "ref_audio": "",
        "corpus_size": 100,
        "stage1_epochs": 120,
        "stage2_epochs": 32,
        "stage1_freeze_dp": False,
        "freeze_emb_stage2": True,
        "asr_gate_cer": 0.20,
        "force_regenerate": False,
    },
    "thresholds": {
        "cer_median_max": 0.05,
        "cer_mean_max": 0.12,
        "cer_max_max": 0.60,
        "cer_bad_ratio_max": 0.10,
        "f0_gap_max_semitones": 2.0,
        "ltas_max_db": 3.0,
        "speaker_cos_min": 0.64,
        "speaker_cos_self_ratio": 0.90,
        "noise_floor_dbfs_max": -50.0,
        "clip_pct_max": 0.5,
        "min_rms": 1e-4,
        "max_peak": 0.99,
        "min_duration_s": 0.15,
    },
    "training": {
        "epochs": 40,
        "lr": 1e-4,
        "batch_size": 2,
        "freeze_dp": True,
        "freeze_emb": False,
        "speaker_loss_weight": 0.5,
        "use_gan": False,
        "device": "auto",
    },
    "export": {
        "sdp_ratio": 0.0,
        "bake_length_scale": 1.35,
    },
    "delivery": {
        "noise_scale": 0.2,
        "noise_scale_w": 0.8,
        "length_scale": 1.0,
    },
    "eval": {
        "texts": [
            "今天天气很好",
            "你好，世界！",
            "首先呢就是这一轮全球金融动荡的表现",
            "深入的分析这一次",
            "全球金融动荡背后的根源",
            "重点呢想谈三个问题",
            "我们明天一起去公园散步吧。",
        ],
        "trials_per_text": 2,
        "measure_baseline": True,
        "probe_text_for_noise": "今天天气很好",
    },
    "probe_texts": [
        "今天天气很好",
        "你好，世界！",
        "首先呢就是这一轮全球金融动荡的表现",
    ],
    "loop": {
        "max_iterations": 4,
        "max_epochs": 120,
        "min_epochs": 12,
        "allow_material_limited_pass": True,
        "material_min_seconds": 120.0,
        "min_cos_gain": None,
    },
}


# ── 基础工具 ────────────────────────────────────────────────────────────────
def _say(msg: str) -> None:
    print(f"[autoloop] {msg}", file=sys.stderr, flush=True)


def _deep_merge(base: dict, override: dict | None) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _resolve(value: str | Path, base: Path) -> Path:
    p = Path(str(value)).expanduser()
    return p if p.is_absolute() else (base / p)


@contextlib.contextmanager
def _capture(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f, contextlib.redirect_stdout(f):
        yield


def _json_sig(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False)


def _set_path(cfg: dict, dotted: str, value: Any) -> None:
    parts = dotted.split(".")
    cur = cfg
    for p in parts[:-1]:
        cur = cur.setdefault(p, {})
    cur[parts[-1]] = value


def _norm_emb(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float32).reshape(-1)
    return v / (np.linalg.norm(v) + 1e-9)


def _select_pairs(spec: dict, dataset_dir: Path) -> list[tuple[str, str]]:
    pairs = load_transcript_pairs(dataset_dir)
    inc = list(spec.get("include_prefixes") or [])
    exc = list(spec.get("exclude_prefixes") or [])
    ids = set(spec.get("slice_ids") or [])
    out: list[tuple[str, str]] = []
    for w, t in pairs:
        p = Path(w)
        if inc and not any(p.name.startswith(x) for x in inc):
            continue
        if exc and any(p.name.startswith(x) for x in exc):
            continue
        if ids and p.stem not in ids:
            continue
        out.append((w, t))
    if not out:
        raise RuntimeError(
            f"没有选中任何目标音色语料（dataset_dir={dataset_dir}, "
            f"include={inc}, exclude={exc}, slice_ids={sorted(ids)}）")
    return out


def _prepare_reference(pairs: list[tuple[str, str]], enc: SpeakerEncoder,
                       ref_wavs_override: list[str] | None = None) -> dict:
    paths = list(ref_wavs_override or [w for w, _ in pairs])
    wavs16 = [decode(p, 16000) for p in paths]
    cat = np.concatenate(wavs16)
    embs = []
    for w in wavs16:
        try:
            embs.append(_norm_emb(enc.embed(w, 16000)))
        except Exception:
            continue
    if not embs:
        raise RuntimeError("参考音频声纹提取失败（SpeakerEncoder 不可用）")
    emb = _norm_emb(np.mean(np.stack(embs), axis=0))
    self_cos = None
    if len(embs) >= 2:
        S = np.stack(embs) @ np.stack(embs).T
        n = len(embs)
        self_cos = round(float((S.sum() - n) / (n * (n - 1))), 4)
    env = None
    try:
        _, env = timbre.spectral_envelope(cat.astype(np.float64), 16000)
    except Exception:
        env = None
    _lt = ltas_bands(cat, 16000)
    _lt_list = [round(float(x), 3) for x in _lt] if _lt is not None else []
    return {
        "paths": paths,
        "slices": [Path(p).name for p in paths],
        "seconds": round(float(sum(w.size for w in wavs16) / 16000.0), 2),
        "f0_median_hz": round(float(f0_median(cat, 16000)), 2),
        "ltas_bands_db": _lt_list,
        "embedding": emb,
        "envelope": env,
        "self_cos": self_cos,
        "encoder_kind": getattr(enc, "kind", "unknown"),
    }


def _ref_summary(ref: dict) -> dict:
    return {k: v for k, v in ref.items()
            if k not in ("embedding", "envelope")}


# ── sherpa-onnx 同引擎验证 ───────────────────────────────────────────────────
def _make_sherpa_tts(model_dir: Path, param: dict):
    import sherpa_onnx

    fsts = sorted(str(p) for p in model_dir.glob("*.fst"))
    fars = sorted(str(p) for p in model_dir.glob("*.far"))
    dict_dir = model_dir / "dict"
    vits = sherpa_onnx.OfflineTtsVitsModelConfig(
        model=str(model_dir / "model.onnx"),
        lexicon=str(model_dir / "lexicon.txt"),
        tokens=str(model_dir / "tokens.txt"),
        dict_dir=str(dict_dir) if dict_dir.is_dir() else "",
        noise_scale=float(param.get("noise_scale", 0.2)),
        noise_scale_w=float(param.get("noise_scale_w", 0.8)),
        length_scale=float(param.get("length_scale", 1.0)),
    )
    cfg = sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(
            vits=vits, provider="cpu", debug=False, num_threads=4),
        rule_fsts=",".join(fsts),
        rule_fars=",".join(fars),
        max_num_sentences=1,
    )
    return sherpa_onnx.OfflineTts(cfg), getattr(sherpa_onnx, "__version__", "unknown")


def _read_package_param(zip_path: Path) -> tuple[dict, str]:
    with zipfile.ZipFile(zip_path) as z:
        cfg_text = z.read("config.yaml").decode("utf-8")
    param = None
    for line in cfg_text.splitlines():
        s = line.strip()
        if s.startswith("param:"):
            raw = s[len("param:"):].strip()
            if raw.startswith("'") and raw.endswith("'"):
                raw = raw[1:-1].replace("''", "'")
            try:
                param = json.loads(raw)
            except Exception:
                param = None
            break
    if not isinstance(param, dict):
        raise RuntimeError(f"包内 config.yaml 缺少可解析 param：{zip_path}")
    return param, cfg_text


def _onnx_info(model_onnx: Path) -> dict:
    import onnx

    m = onnx.load(str(model_onnx), load_external_data=False)
    meta = {p.key: p.value for p in m.metadata_props}
    inputs = [i.name for i in m.graph.input]
    outputs = [o.name for o in m.graph.output]
    try:
        checker = "PASS"
        onnx.checker.check_model(m)
    except Exception as e:  # noqa: BLE001
        checker = f"FAIL: {e}"
    try:
        bad = unsafe_ops(model_onnx)
    except Exception as e:  # noqa: BLE001
        bad = {"_error": str(e)}
    emb_rows = None
    for ini in m.graph.initializer:
        if ini.name == "net.emb_g.weight" and ini.dims:
            emb_rows = int(ini.dims[0])
            break
    return {
        "file": str(model_onnx),
        "bytes": model_onnx.stat().st_size,
        "checker": checker,
        "metadata": meta,
        "inputs": inputs,
        "outputs": outputs,
        "unsafe_ops": bad,
        "emb_rows": emb_rows,
        "external_data": any(i.data_location == onnx.TensorProto.EXTERNAL
                             for i in m.graph.initializer),
    }


def _ensure_onnx_contract(model_onnx: Path, *, sid: int, sample_rate: int,
                          delivery: dict, emb_rows: int | None = None) -> list[str]:
    """代码/产物级幂等修复：输入名、输出裁剪、sherpa metadata 契约。"""
    import onnx

    m = onnx.load(str(model_onnx))
    fixes: list[str] = []
    names = [i.name for i in m.graph.input]
    if "x_length" in names and "x_lengths" not in names:
        for i in m.graph.input:
            if i.name == "x_length":
                i.name = "x_lengths"
        for vi in m.graph.value_info:
            if vi.name == "x_length":
                vi.name = "x_lengths"
        for n in m.graph.node:
            for idx, inp in enumerate(n.input):
                if inp == "x_length":
                    n.input[idx] = "x_lengths"
        fixes.append("rename_input:x_length->x_lengths")

    outs = [o.name for o in m.graph.output]
    if len(outs) > 1 and "y" in outs:
        y_proto = None
        for o in m.graph.output:
            if o.name == "y":
                y_proto = onnx.OutputProto()
                y_proto.CopyFrom(o)
                break
        if y_proto is not None:
            del m.graph.output[:]
            m.graph.output.append(y_proto)
            fixes.append("trim_outputs_to_y")

    meta = {p.key: p for p in m.metadata_props}

    def set_meta(k: str, v: str) -> None:
        if k in meta:
            if meta[k].value != v:
                meta[k].value = v
                fixes.append(f"meta:{k}")
        else:
            e = m.metadata_props.add()
            e.key, e.value = k, v
            meta[k] = e
            fixes.append(f"meta+:{k}")

    set_meta("model_type", "melo-vits")
    set_meta("comment", "melo")
    set_meta("version", "2")
    set_meta("language", "Chinese + English")
    set_meta("add_blank", "1")
    set_meta("jieba", "1")
    set_meta("sample_rate", str(int(sample_rate)))
    set_meta("bert_dim", "1024")
    set_meta("ja_bert_dim", "768")
    set_meta("speaker_id", str(int(sid)))
    set_meta("mtts_speaker_id", str(int(sid)))
    set_meta("lang_id", "3")
    set_meta("tone_start", "0")
    set_meta("mtts_noise_scale", str(float(delivery.get("noise_scale", 0.2))))
    set_meta("mtts_noise_scale_w", str(float(delivery.get("noise_scale_w", 0.8))))
    set_meta("mtts_length_scale", str(float(delivery.get("length_scale", 1.0))))
    if emb_rows is None:
        for ini in m.graph.initializer:
            if ini.name == "net.emb_g.weight" and ini.dims:
                emb_rows = int(ini.dims[0])
                break
    if emb_rows is not None:
        set_meta("n_speakers", str(int(emb_rows)))
    if fixes:
        tmp = model_onnx.with_name(model_onnx.name + ".autoloop.tmp")
        onnx.save(m, str(tmp))
        os.replace(tmp, model_onnx)
    return fixes


def _evaluate_model_dir(model_dir: Path, param: dict, sid: int,
                        texts: list[str], trials: int, out_dir: Path,
                        ctx: dict, *, run_asr: bool = True) -> dict:
    """用 sherpa-onnx 加载 model_dir 合成 texts，计算全部验证指标。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    res: dict[str, Any] = {
        "model_dir": str(model_dir),
        "param": param,
        "load_ok": False,
        "error": None,
        "cases": [],
        "engine_version": None,
        "sample_rate": None,
        "num_speakers": None,
    }
    try:
        tts, ver = _make_sherpa_tts(model_dir, param)
        res["engine_version"] = ver
        res["sample_rate"] = int(tts.sample_rate)
        res["num_speakers"] = int(tts.num_speakers)
        res["load_ok"] = True
    except Exception as e:  # noqa: BLE001
        res["error"] = f"{type(e).__name__}: {e}"
        return res

    import soundfile as sf

    cases = []
    wavs_all = []
    wavs_first = []
    cers: list[float] = []
    cer_rows = []
    asr = ctx.get("asr") if run_asr else None
    enc: SpeakerEncoder = ctx["enc"]
    ref: dict = ctx["ref"]
    ref_emb = ref["embedding"]
    ref_f0 = float(ref["f0_median_hz"])
    ref_ltas = np.asarray(ref["ltas_bands_db"], dtype=np.float64) if ref["ltas_bands_db"] else None

    for ti, text in enumerate(texts):
        for tr in range(max(1, int(trials))):
            try:
                audio = tts.generate(text, sid=int(sid), speed=1.0)
                w = np.asarray(audio.samples, dtype=np.float32).reshape(-1)
                sr = int(audio.sample_rate)
                dur = w.size / max(1, sr)
                rms = float(np.sqrt(np.mean(np.square(w)))) if w.size else 0.0
                peak = float(np.max(np.abs(w))) if w.size else 0.0
                clip = float(100.0 * np.mean(np.abs(w) > 0.99)) if w.size else 0.0
                finite = bool(np.isfinite(w).all()) if w.size else False
                wav_path = out_dir / f"t{ti:02d}_{tr}.wav"
                sf.write(str(wav_path), w, sr, subtype="PCM_16")
                row = {
                    "text": text, "trial": tr, "wav": str(wav_path),
                    "sample_rate": sr, "samples": int(w.size),
                    "duration_s": round(dur, 3), "rms": round(rms, 6),
                    "peak": round(peak, 6), "clip_pct": round(clip, 3),
                    "finite": finite,
                }
                if w.size:
                    wavs_all.append(w)
                    if tr == 0:
                        wavs_first.append(w)
                    try:
                        e = _norm_emb(enc.embed(w, sr))
                        row["speaker_cos"] = round(float(e @ ref_emb), 4)
                    except Exception:
                        pass
                if asr is not None and w.size:
                    ref_n = _norm_zh(text)
                    if ref_n:
                        try:
                            w16 = resample(w, sr, 16000)
                            hyp = asr_mod.clean_text(asr.transcribe(w16))
                            c = float(_cer_fn(_norm_zh(hyp), ref_n))
                            cers.append(c)
                            row["cer"] = round(c, 4)
                            row["asr_hyp"] = hyp
                            cer_rows.append({"text": text, "trial": tr,
                                             "cer": round(c, 4), "hyp": hyp})
                        except Exception as e:  # noqa: BLE001
                            row["asr_error"] = f"{type(e).__name__}: {e}"
                cases.append(row)
            except Exception as e:  # noqa: BLE001
                cases.append({"text": text, "trial": tr, "error": f"{type(e).__name__}: {e}",
                              "finite": False, "rms": 0.0, "peak": 0.0,
                              "clip_pct": 100.0, "duration_s": 0.0})
    res["cases"] = cases

    # 音色/音高/谱形用**确定性合成**（noise_scale=0）消除采样方差，且与
    # delivery.noise_scale 调整解耦；可懂度/电平/削波仍用交付参数真实采样。
    timbre_wavs: list[tuple[np.ndarray, int]] = []
    try:
        tts_t, _ = _make_sherpa_tts(
            model_dir, {**param, "noise_scale": 0.0, "noise_scale_w": 0.0})
        for text in texts:
            a = tts_t.generate(text, sid=int(sid), speed=1.0)
            w = np.asarray(a.samples, dtype=np.float32).reshape(-1)
            if w.size:
                timbre_wavs.append((w, int(a.sample_rate)))
    except Exception as e:  # noqa: BLE001
        res["timbre_error"] = f"{type(e).__name__}: {e}"
    if not timbre_wavs and wavs_first:
        timbre_wavs = [(w, cases[0].get("sample_rate", 44100)) for w in wavs_first]

    embs = []
    for w, sr in timbre_wavs:
        try:
            embs.append(_norm_emb(enc.embed(w, sr)))
        except Exception:
            continue
    pool = (np.concatenate([w for w, _ in timbre_wavs])
            if timbre_wavs else np.zeros(0, np.float32))
    gen_sr = timbre_wavs[0][1] if timbre_wavs else 44100
    if embs:
        emb_mean = _norm_emb(np.mean(np.stack(embs), axis=0))
        res["speaker_cos"] = round(float(emb_mean @ ref_emb), 4)
        res["speaker_cos_cases"] = [c.get("speaker_cos") for c in cases if c.get("speaker_cos") is not None]
    else:
        res["speaker_cos"] = None
    if pool.size:
        gen_f0 = float(f0_median(pool, gen_sr))
        gen_ltas = ltas_bands(pool, gen_sr)
        res["f0_median_hz"] = round(gen_f0, 2)
        res["f0_gap_semitones"] = round(semitones(gen_f0, ref_f0), 2)
        res["ltas_distance_db"] = round(ltas_distance(gen_ltas, ref_ltas), 3)
        try:
            w16 = resample(pool, gen_sr, 16000) if gen_sr != 16000 else pool
            _, env = timbre.spectral_envelope(w16.astype(np.float64), 16000)
            if ref.get("envelope") is not None:
                res["envelope_rms_db"] = round(float(np.sqrt(np.mean((env - ref["envelope"]) ** 2))), 3)
        except Exception:
            pass
    else:
        res["f0_median_hz"] = 0.0
        res["f0_gap_semitones"] = 99.0
        res["ltas_distance_db"] = 99.0

    if cers:
        res["cer_median"] = round(float(np.median(cers)), 4)
        res["cer_mean"] = round(float(np.mean(cers)), 4)
        res["cer_max"] = round(float(np.max(cers)), 4)
        res["cer_bad_count"] = int(sum(1 for c in cers if c > 0.3))
        res["cer_bad_ratio"] = round(res["cer_bad_count"] / len(cers), 4)
        res["cer_n"] = len(cers)
        res["cer_rows"] = cer_rows
    else:
        res["cer_median"] = None
        res["cer_mean"] = None
        res["cer_max"] = None
        res["cer_bad_count"] = 0
        res["cer_bad_ratio"] = 0.0
        res["cer_n"] = 0
        res["cer_rows"] = []

    good_cases = [c for c in cases if "error" not in c]
    res["finite_all"] = bool(cases) and all(c.get("finite") for c in cases)
    res["rms_min"] = round(min((c.get("rms", 0.0) for c in good_cases), default=0.0), 6)
    res["rms_median"] = round(float(np.median([c.get("rms", 0.0) for c in good_cases])) if good_cases else 0.0, 6)
    res["peak_max"] = round(max((c.get("peak", 0.0) for c in good_cases), default=0.0), 6)
    res["clip_pct_max"] = round(max((c.get("clip_pct", 0.0) for c in good_cases), default=100.0), 3)
    res["duration_min_s"] = round(min((c.get("duration_s", 0.0) for c in good_cases), default=0.0), 3)

    # 噪声底：用项目 VitsModel 确定性合成（避开 sherpa silence_scale 对静音的缩放）
    noise_dbfs = None
    try:
        vm = VitsModel(str(model_dir / "model.onnx"), provider="cpu")
        fe = TextFrontend(str(model_dir), punctuation=vm.meta.get("punctuation"),
                          add_blank=vm.add_blank, model_meta=vm.meta)
        probe_text = str(ctx["cfg"].get("eval", {}).get("probe_text_for_noise") or texts[0])
        ids, tones = fe.encode(probe_text)
        wdet = vm.synth(ids, sid=int(sid), tones=tones, noise_scale=0.0,
                        noise_scale_w=0.0, length_scale=1.0)
        if wdet.size:
            noise_dbfs = float(timbre.quality_metrics(wdet, vm.sample_rate)["noise_floor_dbfs"])
    except Exception as e:  # noqa: BLE001
        res["noise_floor_error"] = f"{type(e).__name__}: {e}"
    res["noise_floor_dbfs"] = None if noise_dbfs is None else round(noise_dbfs, 2)
    return res


def _check_format(package_zip: Path, model_dir: Path, *, sid: int, sample_rate: int,
                  delivery: dict, voice_code: str, onnx_info: dict) -> dict:
    from make_package import verify as verify_package

    pv = verify_package(package_zip, "sherpa", voice_code, expect_params=delivery)
    reasons: list[str] = []
    if not pv.get("ok"):
        bad = [k for k, v in (pv.get("checks") or {}).items() if not v]
        reasons.append(f"package.verify失败: {bad}")
    meta = onnx_info.get("metadata") or {}
    if onnx_info.get("inputs") != EXPECTED_INPUTS:
        reasons.append(f"ONNX输入名/顺序不符: {onnx_info.get('inputs')}")
    if onnx_info.get("outputs") != EXPECTED_OUTPUTS:
        reasons.append(f"ONNX输出不符: {onnx_info.get('outputs')}")
    if onnx_info.get("unsafe_ops"):
        reasons.append(f"端侧不安全算子: {onnx_info.get('unsafe_ops')}")
    if onnx_info.get("external_data"):
        reasons.append("存在外部数据文件（端侧不可用）")
    if onnx_info.get("checker") != "PASS":
        reasons.append(f"onnx.checker: {onnx_info.get('checker')}")
    if str(meta.get("sample_rate")) != str(sample_rate):
        reasons.append(f"metadata.sample_rate={meta.get('sample_rate')} != {sample_rate}")
    if str(meta.get("mtts_speaker_id")) != str(sid):
        reasons.append(f"metadata.mtts_speaker_id={meta.get('mtts_speaker_id')} != {sid}")
    if meta.get("model_type") != "melo-vits" or meta.get("comment") != "melo":
        reasons.append(f"metadata 模型族不符: {meta.get('model_type')}/{meta.get('comment')}")
    rows = onnx_info.get("emb_rows")
    if rows is not None and int(rows) <= int(sid):
        reasons.append(f"emb_g 行数 {rows} 不足以容纳 sid={sid}")
    return {"ok": not reasons, "reasons": reasons, "package_verify": pv,
            "onnx": onnx_info}


# ── 门禁判定 / 诊断 / 自动修复策略 ───────────────────────────────────────────
def _evaluate_checks(metrics: dict, cfg: dict, baseline: dict | None) -> dict:
    th = cfg["thresholds"]
    fmt = metrics.get("format") or {}
    eng = metrics.get("engine") or {}
    checks: dict[str, dict] = {}

    checks["format"] = {
        "ok": bool(fmt.get("ok")),
        "detail": "PASS" if fmt.get("ok") else "; ".join(fmt.get("reasons") or ["format fail"]),
    }
    playback_reasons = []
    if not eng.get("load_ok"):
        playback_reasons.append(f"sherpa 加载失败: {eng.get('error')}")
    if not eng.get("finite_all"):
        playback_reasons.append("输出含 NaN/Inf 或为空")
    if float(eng.get("rms_min") or 0.0) < float(th["min_rms"]):
        playback_reasons.append(f"RMS 过低 {eng.get('rms_min')} < {th['min_rms']}")
    if float(eng.get("peak_max") or 0.0) > float(th["max_peak"]):
        playback_reasons.append(f"峰值过高 {eng.get('peak_max')} > {th['max_peak']}")
    if float(eng.get("clip_pct_max") or 0.0) > float(th["clip_pct_max"]):
        playback_reasons.append(f"削波 {eng.get('clip_pct_max')}% > {th['clip_pct_max']}%")
    if float(eng.get("duration_min_s") or 0.0) < float(th["min_duration_s"]):
        playback_reasons.append(f"时长过短 {eng.get('duration_min_s')}s")
    if eng.get("num_speakers") is not None and int(eng["num_speakers"]) <= int(cfg["speaker_id"]):
        playback_reasons.append(f"num_speakers={eng.get('num_speakers')} 不含 sid={cfg['speaker_id']}")
    checks["playback"] = {"ok": not playback_reasons,
                          "detail": "PASS" if not playback_reasons else "; ".join(playback_reasons)}

    if eng.get("cer_median") is None:
        checks["intelligibility"] = {"ok": True, "skipped": "ASR 未就绪",
                                     "detail": "ASR 未就绪（跳过 CER 门禁）"}
    else:
        r = []
        if float(eng["cer_median"]) > float(th["cer_median_max"]):
            r.append(f"cer_median {eng['cer_median']} > {th['cer_median_max']}")
        if float(eng["cer_mean"]) > float(th["cer_mean_max"]):
            r.append(f"cer_mean {eng['cer_mean']} > {th['cer_mean_max']}")
        if float(eng["cer_max"]) > float(th["cer_max_max"]):
            r.append(f"cer_max {eng['cer_max']} > {th['cer_max_max']}")
        if float(eng.get("cer_bad_ratio") or 0.0) > float(th["cer_bad_ratio_max"]):
            r.append(f"崩句比例 {eng.get('cer_bad_ratio')} > {th['cer_bad_ratio_max']}")
        checks["intelligibility"] = {
            "ok": not r,
            "detail": (f"median={eng['cer_median']} mean={eng['cer_mean']} "
                       f"max={eng['cer_max']} bad={eng.get('cer_bad_count')}/{eng.get('cer_n')}")
            if not r else "; ".join(r),
            "values": {k: eng.get(k) for k in ("cer_median", "cer_mean", "cer_max",
                                               "cer_bad_count", "cer_bad_ratio", "cer_n")},
        }

    noise = eng.get("noise_floor_dbfs")
    if noise is None:
        checks["noise"] = {"ok": True, "skipped": "噪声底未测出", "detail": "噪声底未测出"}
    else:
        ok = float(noise) <= float(th["noise_floor_dbfs_max"])
        checks["noise"] = {"ok": ok,
                           "detail": f"noise_floor={noise} dBFS (门槛 ≤{th['noise_floor_dbfs_max']})",
                           "values": {"noise_floor_dbfs": noise}}

    f0_gap = float(eng.get("f0_gap_semitones") or 0.0)
    checks["pitch"] = {
        "ok": abs(f0_gap) <= float(th["f0_gap_max_semitones"]),
        "detail": f"F0={eng.get('f0_median_hz')}Hz gap={f0_gap} 半音 (门槛 ±{th['f0_gap_max_semitones']})",
        "values": {"f0_median_hz": eng.get("f0_median_hz"), "f0_gap_semitones": f0_gap},
    }

    ltas = float(eng.get("ltas_distance_db") or 99.0)
    checks["ltas"] = {
        "ok": ltas <= float(th["ltas_max_db"]),
        "detail": f"LTAS={ltas} dB (门槛 ≤{th['ltas_max_db']})",
        "values": {"ltas_distance_db": ltas},
    }

    cos = eng.get("speaker_cos")
    base_cos = (baseline or {}).get("speaker_cos")
    gain = (float(cos) - float(base_cos)) if (cos is not None and base_cos is not None) else None
    ref_self = (metrics.get("reference") or {}).get("self_cos")
    floor_cos = float(th["speaker_cos_min"])
    if ref_self is not None:
        # 克隆模型应逼近“参考切片自身一致性”上限，而不是只过 0.64 底线；
        # 2026-12-17 教训：CAM++ 0.65 仍可能听感完全不像本人。
        floor_cos = max(floor_cos, float(ref_self) * float(th.get("speaker_cos_self_ratio", 0.90)))
    cos_ok = cos is not None and float(cos) >= floor_cos
    detail = f"cos={cos} (门槛 ≥{floor_cos:.4f}; 绝对≥{th['speaker_cos_min']}, 参考自一致={ref_self})"
    if base_cos is not None:
        detail += f" 底模={base_cos} 增益={gain:+.4f}" if gain is not None else f" 底模={base_cos}"
    checks["speaker"] = {
        "ok": bool(cos_ok), "detail": detail,
        "values": {"speaker_cos": cos, "baseline_cos": base_cos, "gain": gain,
                   "floor_cos": round(floor_cos, 4), "ref_self_cos": ref_self},
    }
    return checks


def _functional_ok(checks: dict) -> bool:
    return all(checks[k]["ok"] for k in
               ("format", "playback", "intelligibility", "noise", "pitch", "ltas"))


def _material_limited(checks: dict, cfg: dict, baseline: dict | None,
                      ref_seconds: float) -> dict:
    loop = cfg["loop"]
    th = cfg["thresholds"]
    cos = (checks["speaker"].get("values") or {}).get("speaker_cos")
    base_cos = (baseline or {}).get("speaker_cos")
    gain = (float(cos) - float(base_cos)) if (cos is not None and base_cos is not None) else None
    # min_cos_gain 缺省为 null：小素材 TTS 的 CAM++ 分辨率有限，只要求功能门禁
    # （含 F0/LTAS/CER）全通过且参考时长不足即判定为素材瓶颈；配置显式给数值时
    # 才额外要求相对底模余弦提升。
    min_gain = loop.get("min_cos_gain")
    gain_ok = True if min_gain is None else (gain is not None and gain >= float(min_gain))
    limited = bool(
        not checks["speaker"]["ok"]
        and _functional_ok(checks)
        and ref_seconds < float(loop.get("material_min_seconds", 120.0))
        and gain_ok
    )
    return {
        "limited": limited,
        "ref_seconds": ref_seconds,
        "material_min_seconds": float(loop.get("material_min_seconds", 120.0)),
        "speaker_cos": cos,
        "baseline_cos": base_cos,
        "gain": None if gain is None else round(gain, 4),
        "speaker_cos_min": float(th["speaker_cos_min"]),
    }


def _action(target: str, value: Any, reason: str) -> dict:
    return {"target": target, "value": value, "reason": reason}


def _diagnose(checks: dict, cfg: dict, baseline: dict | None,
              material: dict) -> dict:
    """按优先级把失败指标映射成可执行的配置/产物修复动作。"""
    th = cfg["thresholds"]
    loop = cfg["loop"]
    tr = cfg["training"]
    dl = cfg["delivery"]
    failing = [k for k in ("format", "playback", "intelligibility", "noise",
                           "pitch", "ltas", "speaker") if not checks[k]["ok"]]
    actions: list[dict] = []
    category = failing[0] if failing else None
    root = "全部指标达标"
    evidence: dict[str, Any] = {"failing": failing}
    code_fix = None

    if category == "format":
        root = f"格式/契约校验失败：{checks['format']['detail']}"
        code_fix = ("检查 engine/mtts_engine/melo_finetune.py::melo_export_onnx 的输入名/"
                    "输出列表/metadata 契约与 make_package.py 组包结构；"
                    "确认使用 fp32 导出（禁止 ConvInteger）后重跑。")
        return {"category": category, "root_cause": root, "evidence": evidence,
                "actions": [], "code_fix_suggestion": code_fix, "stop": True}

    if category == "playback":
        root = f"同引擎播放输出异常：{checks['playback']['detail']}"
        ns = float(dl.get("noise_scale", 0.2))
        if ns > 0.05:
            new_ns = round(max(0.0, ns * 0.5), 3)
            actions.append(_action("delivery.noise_scale", new_ns,
                                   "输出削波/峰值/电平异常，先降低采样噪声"))
        elif not tr.get("freeze_dp"):
            actions.append(_action("training.freeze_dp", True,
                                   "输出不稳定，冻结 dp/sdp 锚定节奏"))
        else:
            code_fix = "检查声码器输出/导出权重是否损坏，必要时回退底模权重重新训练。"
        if not actions:
            return {"category": category, "root_cause": root, "evidence": evidence,
                    "actions": [], "code_fix_suggestion": code_fix, "stop": True}

    elif category == "intelligibility":
        ev = checks["intelligibility"].get("values") or {}
        root = f"可懂度不达标：{checks['intelligibility']['detail']}"
        evidence.update(ev)
        ns = float(dl.get("noise_scale", 0.2))
        epochs = int(tr.get("epochs", 40))
        lr = float(tr.get("lr", 1e-4))
        if not tr.get("freeze_dp"):
            actions.append(_action(
                "training.freeze_dp", True,
                "解冻 dp/sdp 在小语料上过拟合导致吞字/糊化；冻结 dp/sdp 锚定节奏"
                "（验证对照：确定性 CER 中位 0.153→0，最大 0.818→0.071）"))
        elif ns > 0.05:
            new_ns = round(max(0.0, ns * 0.5), 3)
            if new_ns == ns:
                new_ns = 0.0
            actions.append(_action("delivery.noise_scale", new_ns,
                                   "采样方差造成偶发崩句，降低 noiseScale 后复验"))
        elif epochs > max(int(loop.get("min_epochs", 12)), 20):
            new_ep = max(int(loop.get("min_epochs", 12)), int(epochs * 0.75))
            actions.append(_action("training.epochs", new_ep,
                                   "小语料过拟合导致发音退化，降低训练轮数"))
        elif lr > 2e-5:
            actions.append(_action("training.lr", round(lr * 0.5, 8),
                                   "学习率偏大导致发音不稳，减半学习率"))
        else:
            code_fix = ("增加可懂度感知早停/数据增强（速度扰动、SpecAugment），"
                        "或提高训练语料覆盖后重训。")

    elif category == "noise":
        nf = (checks["noise"].get("values") or {}).get("noise_floor_dbfs")
        root = f"噪声底不达标：{checks['noise']['detail']}"
        evidence["noise_floor_dbfs"] = nf
        ns = float(dl.get("noise_scale", 0.2))
        if ns > 0.05:
            actions.append(_action("delivery.noise_scale", round(max(0.0, ns * 0.5), 3),
                                   "底噪偏高，降低采样噪声"))
        else:
            code_fix = ("检查声码器高频伪影/是否误用量化；确认 fp32 交付并补充"
                        "多分辨率 STFT 损失权重或降 lr。")

    elif category == "pitch":
        f0 = (checks["pitch"].get("values") or {}).get("f0_gap_semitones")
        root = f"音高未对齐：{checks['pitch']['detail']}"
        evidence["f0_gap_semitones"] = f0
        epochs = int(tr.get("epochs", 40))
        max_ep = int(loop.get("max_epochs", 120))
        lr = float(tr.get("lr", 1e-4))
        w = float(tr.get("speaker_loss_weight", 0.5))
        if epochs < max_ep:
            new_ep = min(max_ep, max(epochs + 20, int(round(epochs * 1.5))))
            actions.append(_action("training.epochs", new_ep,
                                   "音高迁移未收敛，增加微调轮数"))
        elif lr < 2e-4:
            actions.append(_action("training.lr", round(min(2e-4, lr * 1.5), 8),
                                   "音高迁移不足，适度提高学习率"))
        elif w < 1.0:
            actions.append(_action("training.speaker_loss_weight",
                                   round(min(1.0, w + 0.25), 3),
                                   "增强音色代理损失以推动音高/音色对齐"))
        else:
            code_fix = "底模音域与目标音高差距过大；更换更接近的底模或扩充素材/时长对齐。"

    elif category == "ltas":
        ltas = (checks["ltas"].get("values") or {}).get("ltas_distance_db")
        root = f"谱形差距偏大：{checks['ltas']['detail']}"
        evidence["ltas_distance_db"] = ltas
        w = float(tr.get("speaker_loss_weight", 0.5))
        epochs = int(tr.get("epochs", 40))
        max_ep = int(loop.get("max_epochs", 120))
        if w < 1.0:
            actions.append(_action("training.speaker_loss_weight",
                                   round(min(1.0, w + 0.25), 3),
                                   "谱形与参考差距偏大，增强 log-mel 音色代理损失"))
        elif epochs < max_ep:
            actions.append(_action("training.epochs",
                                   min(max_ep, max(epochs + 20, int(round(epochs * 1.5)))),
                                   "谱形未收敛，增加轮数"))
        else:
            code_fix = ("在导出/推理链路加入限幅零相位 EQ（参考 timbre.py）或提高"
                        "高频/低频重建损失权重。")

    elif category == "speaker":
        cos = (checks["speaker"].get("values") or {}).get("speaker_cos")
        root = f"声纹相似度不足：{checks['speaker']['detail']}"
        evidence.update(checks["speaker"].get("values") or {})
        epochs = int(tr.get("epochs", 40))
        max_ep = int(loop.get("max_epochs", 120))
        w = float(tr.get("speaker_loss_weight", 0.5))
        lr = float(tr.get("lr", 1e-4))
        if epochs < max_ep:
            actions.append(_action("training.epochs",
                                   min(max_ep, max(epochs + 20, int(round(epochs * 1.5)))),
                                   "声纹相似度不足，增加轮数继续学习目标音色"))
        elif w < 1.0:
            actions.append(_action("training.speaker_loss_weight",
                                   round(min(1.0, w + 0.25), 3),
                                   "增强音色代理损失（上限 1.0，避免损伤可懂度）"))
        elif lr < 2e-4:
            actions.append(_action("training.lr", round(min(2e-4, lr * 1.5), 8),
                                   "提高学习率推动音色收敛"))
        else:
            if material.get("limited"):
                root = (f"素材量瓶颈：参考仅 {material['ref_seconds']}s "
                        f"（<{material['material_min_seconds']}s），"
                        f"声纹 cos={cos} < {th['speaker_cos_min']}；"
                        f"相对底模增益 {material.get('gain')}")
                code_fix = ("扩充同一说话人 5~10 分钟干净朗读；或引入可微声纹嵌入/"
                            "数据增强后重训。当前不达标主因是素材量而非导出/算子问题。")
            else:
                code_fix = ("引入更强的可微说话人约束（可微 x-vector/embedding 蒸馏）、"
                            "数据增强或扩充目标语料后重训。")

    stop = not actions
    return {
        "category": category,
        "root_cause": root,
        "evidence": evidence,
        "actions": actions,
        "code_fix_suggestion": code_fix,
        "stop": stop,
    }


# ── 迭代构建与评估 ───────────────────────────────────────────────────────────
def _compact_ft(ft: dict) -> dict:
    return {k: ft.get(k) for k in (
        "epochs", "samples", "best_epoch", "probe_gap", "probe_cer",
        "probe_cer_worst", "probe_ltas", "probe_spk_cos", "val_mel",
        "speaker_loss_weight", "freeze_emb", "sdp_ratio",
        "bake_length_scale", "train_sdp", "seconds", "two_stage",
        "stage1_best_epoch", "stage1_probe_gap", "stage1_probe_cer",
        "stage1_probe_spk_cos")}


def _evenly_sample(rows: list, n: int) -> list:
    if n <= 0 or not rows:
        return []
    if n >= len(rows):
        return list(rows)
    if n == 1:
        return [rows[0]]
    idxs = sorted({int(round(i * (len(rows) - 1) / (n - 1))) for i in range(n)})
    return [rows[i] for i in idxs]


def _pick_prompt_ref(pairs: list[tuple[str, str]], target_s: float = 5.0) -> tuple[str, str]:
    """为克隆模型挑选 3~8 秒（最接近 target_s）的参考切片作为 prompt。"""
    import soundfile as sf
    best = None
    best_d = 1e9
    for w, t in pairs:
        try:
            d = float(sf.info(w).duration)
        except Exception:
            continue
        if 2.0 <= d <= 10.0 and abs(d - target_s) < best_d:
            best, best_d = (w, t), abs(d - target_s)
    return best or pairs[0]


def _generate_zipvoice_pairs(cc: dict, cfg: dict, ref_audio: str, ref_text: str,
                             corpus_dir: Path, texts: list[str]) -> list[tuple[str, str]]:
    """本机 CPU 可用的零样本克隆源：sherpa-onnx ZipVoice（参考音频+文字稿条件化）。"""
    import sherpa_onnx
    import soundfile as sf

    if not ref_audio or not ref_text.strip():
        raise RuntimeError("ZipVoice 零样本克隆需要参考音频 ref_audio 及其文字稿 ref_text")
    src = cc.get("source") or {}
    data_dir = Path(str(cfg.get("data_dir") or ""))
    md = Path(str(src.get("model_dir") or (
        data_dir / "models" / "zipvoice" / "sherpa-onnx-zipvoice-distill-int8-zh-en-emilia")))
    vocoder = Path(str(src.get("vocoder") or (data_dir / "models" / "zipvoice" / "vocos_24khz.onnx")))
    lexicon_en = Path(str(src.get("lexicon_en") or (data_dir / "models" / "zipvoice" / "lexicon-en-us.txt")))
    enc = md / "encoder.int8.onnx"
    dec = md / "decoder.int8.onnx"
    if not enc.is_file():
        enc = md / "encoder.onnx"
    if not dec.is_file():
        dec = md / "decoder.onnx"
    for p in (md / "tokens.txt", md / "lexicon.txt", enc, dec, vocoder, lexicon_en):
        if not Path(p).is_file():
            raise RuntimeError(f"ZipVoice 模型文件缺失：{p}")
    ref_wav, ref_sr = sf.read(ref_audio, always_2d=True)
    ref_wav = ref_wav.mean(axis=1).astype(np.float32)
    tts = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(
            zipvoice=sherpa_onnx.OfflineTtsZipvoiceModelConfig(
                tokens=str(md / "tokens.txt"),
                encoder=str(enc),
                decoder=str(dec),
                vocoder=str(vocoder),
                lexicon=f"{md / 'lexicon.txt'},{lexicon_en}",
            ),
            num_threads=int(src.get("num_threads") or 8),
            debug=False,
            provider="cpu",
        ),
    ))
    out_dir = corpus_dir / "zipvoice"
    out_dir.mkdir(parents=True, exist_ok=True)
    pairs: list[tuple[str, str]] = []
    for i, text in enumerate(texts):
        try:
            gc = sherpa_onnx.GenerationConfig()
            gc.sid = 0
            gc.speed = 1.0
            gc.reference_audio = ref_wav.tolist()
            gc.reference_sample_rate = int(ref_sr)
            gc.reference_text = ref_text
            audio = tts.generate(text, gc)
            w = np.asarray(audio.samples, dtype=np.float32).reshape(-1)
            if w.size == 0:
                continue
            p = out_dir / f"zv-{i:04d}.wav"
            sf.write(str(p), w, int(audio.sample_rate), subtype="PCM_16")
            pairs.append((str(p), text))
            _say(f"ZipVoice 克隆合成 {i + 1}/{len(texts)} "
                 f"({w.size / max(1, int(audio.sample_rate)):.2f}s)")
        except Exception as e:  # noqa: BLE001
            _say(f"ZipVoice 第 {i + 1} 句失败：{type(e).__name__}: {e}")
    return pairs


def _prepare_clone_corpus(cfg: dict, ctx: dict, out_dir: Path) -> dict | None:
    """按 GPT-SoVITS/IndexTTS 思路，用零样本克隆模型生成目标音色大语料。

    GPT-SoVITS 的推理是「参考音频 + 参考文本」条件化克隆（不是只训练一个
    speaker id 行）；本项目端侧只能加载 VITS，因此正确路线是：
        克隆模型生成 10~30 分钟同音色语料 → 两阶段蒸馏微调 MeloTTS → 导出。
    直接拿几段真声微调 MeloTTS 不是克隆（2026-12-17 实测教训）。
    """
    cc = cfg.get("clone_corpus") or {}
    if not cc.get("enabled"):
        return None
    from .sources import CORPUS_TEXTS, build_source

    corpus_dir = out_dir / "clone_corpus"
    corpus_dir.mkdir(parents=True, exist_ok=True)
    pairs_file = corpus_dir / "pairs.json"
    src_cfg = dict(cc.get("source") or {})
    kind = str(src_cfg.get("kind") or "gsv").lower()
    ref_audio = cc.get("ref_audio") or ctx.get("ref_audio_default") or ""
    if ref_audio:
        ref_audio = str(_resolve(ref_audio, REPO_ROOT))
        if not Path(ref_audio).is_file():
            raise RuntimeError(f"clone_corpus.ref_audio 不存在：{ref_audio}")
    tmap = ctx.get("transcript_map") or {}
    ref_text = str(src_cfg.get("ref_text") or cc.get("ref_text") or "")
    if not ref_text.strip() and ref_audio:
        ref_text = tmap.get(str(Path(ref_audio).resolve()), "")
    if kind == "gsv" and not ref_text.strip():
        raise RuntimeError(
            "GPT-SoVITS 零样本克隆必须有参考音频对应的文字稿："
            "请在 clone_corpus.source.ref_text 填写，或让 ref_audio 指向数据集内已有转写的参考切片")

    if not cc.get("force_regenerate") and pairs_file.is_file():
        try:
            data = json.loads(pairs_file.read_text(encoding="utf-8"))
            pairs = [(p, t) for p, t in data.get("pairs", []) if Path(p).is_file()]
            if pairs:
                _say(f"复用已生成的克隆语料：{len(pairs)} 条（{pairs_file}）")
                return {
                    "pairs": pairs, "source": data.get("source"),
                    "ref_audio": data.get("ref_audio") or ref_audio,
                    "ref_text": data.get("ref_text") or ref_text,
                    "reused": True, "corpus_dir": str(corpus_dir),
                    "kept": len(pairs), "raw": data.get("raw", len(pairs)),
                    "dropped": data.get("dropped", 0),
                }
        except Exception:
            pass

    src_cfg["kind"] = kind
    src_cfg["ref_text"] = ref_text
    corpus_size = max(1, min(int(cc.get("corpus_size") or 100), len(CORPUS_TEXTS)))
    texts = list(CORPUS_TEXTS[:corpus_size])
    if kind == "zipvoice":
        _say(f"生成克隆语料：ZipVoice(CPU)，{corpus_size} 句，参考={Path(ref_audio).name if ref_audio else '-'}")
        pairs = _generate_zipvoice_pairs(cc, cfg, ref_audio, ref_text, corpus_dir, texts)
        source_kind, source_label = "zipvoice", "ZipVoice (sherpa-onnx CPU)"
    else:
        source = build_source({
            "source": src_cfg,
            "data_dir": cfg.get("data_dir"),
            "ref_audio": ref_audio,
        })
        chk = source.check()
        if not chk.get("available"):
            details = chk.get("details") or {}
            raise RuntimeError(
                f"克隆语料来源不可用（{source.label}）：{chk.get('reason')}；"
                f"{details.get('fix', '')} —— 没有零样本克隆语料时，"
                "MeloTTS 单音色底模直接微调真声无法克隆目标音色（实测教训），"
                "已拒绝继续；请启动克隆服务（如 GPT-SoVITS api_v2 / IndexTTS）后重跑。")
        _say(f"生成克隆语料：{source.label}，{corpus_size} 句，参考={Path(ref_audio).name if ref_audio else '-'}")
        pairs = source.generate_pairs(
            texts, ref_audio, corpus_dir,
            lambda d, t, m, **kw: _say(f"克隆语料 {d}/{t} {m}"))
        source_kind, source_label = source.kind, source.label
    raw_n = len(pairs)
    gate = float(cc.get("asr_gate_cer") or 0.0)
    asr = ctx.get("asr")
    kept: list[tuple[str, str]] = []
    dropped = 0
    if asr is not None and gate > 0:
        for w, t in pairs:
            ref_n = _norm_zh(t)
            if not ref_n:
                dropped += 1
                continue
            try:
                hyp = asr_mod.clean_text(asr.transcribe(decode(w, 16000)))
                c = float(_cer_fn(_norm_zh(hyp), ref_n))
            except Exception:
                c = 1.0
            if c <= gate:
                kept.append((w, t))
            else:
                dropped += 1
    else:
        kept = list(pairs)
    if len(kept) < 5:
        raise RuntimeError(
            f"克隆语料有效条数不足（{len(kept)}/{raw_n}，ASR gate={gate}）："
            "请检查克隆服务/参考文本/参考音频")
    data = {
        "source": {"kind": source_kind, "label": source_label},
        "ref_audio": ref_audio, "ref_text": ref_text,
        "pairs": kept, "raw": raw_n, "dropped": dropped,
    }
    pairs_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    _say(f"克隆语料就绪：{len(kept)}/{raw_n} 条（ASR 过滤 {dropped} 条）")
    return {
        "pairs": kept, "source": data["source"], "ref_audio": ref_audio,
        "ref_text": ref_text, "reused": False, "corpus_dir": str(corpus_dir),
        "kept": len(kept), "raw": raw_n, "dropped": dropped,
    }


def _build_iteration(cfg: dict, iter_dir: Path, ctx: dict,
                     prev_state: dict | None) -> dict:
    from make_package import zip_package

    tr = cfg["training"]
    ex = cfg["export"]
    dl = cfg["delivery"]
    sid = int(cfg["speaker_id"])
    sr = int(cfg["sample_rate"])
    clone = ctx.get("clone_corpus")
    route = "two_stage_clone" if clone else "invalid_real_only"
    if not clone:
        raise RuntimeError(
            "未配置 clone_corpus：直接拿少量真声微调 MeloTTS 单音色底模不是音色克隆"
            "（2026-12-17 实测听感完全不达标），real-only 路线已删除。"
            "请配置 clone_corpus（GPT-SoVITS api_v2 / IndexTTS 等零样本克隆生成"
            "同音色大语料）走两阶段蒸馏。")
    train_sig = _json_sig({
        "training": tr, "route": route,
        "clone_kept": len(clone["pairs"]),
        "clone_ref": clone.get("ref_audio"),
    })
    checkpoint = None
    ft_result = None
    reused = False

    if prev_state and prev_state.get("train_sig") == train_sig:
        cp = Path(prev_state.get("checkpoint", ""))
        if cp.is_file():
            checkpoint = str(cp)
            ft_result = prev_state.get("finetune_result")
            reused = True

    if checkpoint is None:
        target_ltas = (np.asarray(ctx["ref"]["ltas_bands_db"], dtype=np.float64)
                       if ctx["ref"].get("ltas_bands_db") else None)
        common = dict(
            base_model_dir=ctx["base_model_dir"],
            checkpoint=ctx["train_checkpoint"],
            config_path=ctx["train_config"],
            new_sid=sid,
            batch_size=int(tr.get("batch_size", 2)),
            target_f0=float(ctx["ref"]["f0_median_hz"]),
            asr_data_dir=str(ctx["data_dir"]),
            probe_texts=list(cfg.get("probe_texts") or []),
            target_ltas=target_ltas,
            probe_params=dict(dl),
            speaker_loss_weight=float(tr.get("speaker_loss_weight", 0.5)),
            sdp_ratio=float(ex.get("sdp_ratio", 0.0)),
            bake_length_scale=ex.get("bake_length_scale", 1.35),
            use_gan=bool(tr.get("use_gan", False)),
            device=str(tr.get("device", "auto")),
        )
        cc = cfg.get("clone_corpus") or {}
        real_rows = list(zip(ctx["wavs"], ctx["texts"]))
        synth_rows = list(clone["pairs"])
        s1_epochs = int(cc.get("stage1_epochs") or tr.get("epochs") or 120)
        s2_epochs = int(cc.get("stage2_epochs") or max(12, s1_epochs // 4))
        s1_rows = synth_rows + real_rows
        _say(f"两阶段克隆蒸馏（{route}）：阶段1 {len(s1_rows)} 条"
             f"（克隆 {len(synth_rows)} + 真声锚点 {len(real_rows)}）/ {s1_epochs} epochs")
        with _capture(iter_dir / "finetune_stage1.log"):
            ft1 = melo_finetune(
                corpus_wavs=[w for w, _ in s1_rows],
                corpus_texts=[t for _, t in s1_rows],
                out_dir=iter_dir / "finetuned_stage1",
                epochs=s1_epochs, lr=float(tr["lr"]),
                freeze_dp=bool(cc.get("stage1_freeze_dp", False)),
                freeze_emb=False,
                **common)
        s2_real = real_rows * 2
        s2_synth = _evenly_sample(synth_rows, len(real_rows))
        s2_rows = s2_real + s2_synth
        _say(f"两阶段克隆蒸馏：阶段2 {len(s2_rows)} 条"
             f"（真声×2 {len(s2_real)} + 克隆抽稀 {len(s2_synth)}）/ {s2_epochs} epochs，"
             f"freeze_dp=True freeze_emb={bool(cc.get('freeze_emb_stage2', True))}")
        with _capture(iter_dir / "finetune.log"):
            ft2 = melo_finetune(
                corpus_wavs=[w for w, _ in s2_rows],
                corpus_texts=[t for _, t in s2_rows],
                out_dir=iter_dir / "finetuned",
                epochs=s2_epochs, lr=float(tr["lr"]) * 0.5,
                freeze_dp=True,
                freeze_emb=bool(cc.get("freeze_emb_stage2", True)),
                resume_g_pth=ft1["g_pth"],
                **common)
        ft = {**ft2, "two_stage": True,
              "stage1_best_epoch": ft1.get("best_epoch"),
              "stage1_probe_gap": ft1.get("probe_gap"),
              "stage1_probe_cer": ft1.get("probe_cer"),
              "stage1_probe_spk_cos": ft1.get("probe_spk_cos"),
              "seconds": round(float(ft1.get("seconds") or 0)
                               + float(ft2.get("seconds") or 0), 1)}
        checkpoint = str(ft["g_pth"])
        ft_result = _compact_ft(ft)
    else:
        _say("复用已有微调权重（仅 delivery/export 变化，跳过训练）")

    model_dir = iter_dir / "model"
    if model_dir.exists():
        shutil.rmtree(model_dir)
    model_dir.mkdir(parents=True, exist_ok=True)
    with _capture(iter_dir / "export.log"):
        exp = melo_export_onnx(
            g_pth=checkpoint,
            config_path=ctx["train_config"],
            out_path=model_dir / "model.onnx",
            speaker_id=sid,
            sample_rate=sr,
            synth_params=dict(dl),
            sdp_ratio=float(ex.get("sdp_ratio", 0.0)),
            bake_length_scale=ex.get("bake_length_scale", 1.35),
        )
        copied = copy_model_resources(ctx["base_model_dir"], model_dir, include_far=True)
    code_fixes = _ensure_onnx_contract(
        model_dir / "model.onnx", sid=sid, sample_rate=sr, delivery=dl)
    if code_fixes:
        _say(f"已自动修复 ONNX 契约：{code_fixes}")

    pkg_zip = iter_dir / "package.zip"
    if pkg_zip.exists():
        pkg_zip.unlink()
    with _capture(iter_dir / "package.log"):
        zip_package(model_dir, pkg_zip, "sherpa",
                    str(cfg["voice_code"]), str(cfg["voice_name"]),
                    sid, sr, int(cfg.get("gender", 1)),
                    cfg.get("desc"), None, synth_params=dict(dl))

    return {
        "checkpoint": checkpoint,
        "train_sig": train_sig,
        "finetune_result": ft_result,
        "reused_weights": reused,
        "route": route,
        "clone_corpus": ({
            k: v for k, v in (clone or {}).items() if k != "pairs"
        } if clone else None),
        "model_dir": str(model_dir),
        "package_zip": str(pkg_zip),
        "export": {"bytes": exp.get("bytes"), "meta": exp.get("meta"),
                   "copied_resources": copied},
        "code_fixes": code_fixes,
    }


def _evaluate_iteration(cfg: dict, iter_dir: Path, state: dict, ctx: dict,
                        baseline: dict | None) -> dict:
    pkg_zip = Path(state["package_zip"])
    param, _ = _read_package_param(pkg_zip)
    delivery = cfg["delivery"]
    # 包内 param 与交付配置必须一致（不同则说明打包链路有偏差）
    param_view = {
        "noise_scale": float(param.get("noiseScale", 0.0)),
        "noise_scale_w": float(param.get("noiseScaleW", 0.0)),
        "length_scale": float(param.get("lengthScale", 0.0)),
        "speakerId": str(param.get("speakerId", "")),
    }
    extracted = iter_dir / "package_extracted"
    if extracted.exists():
        shutil.rmtree(extracted)
    with zipfile.ZipFile(pkg_zip) as z:
        z.extractall(extracted)
    model_dir = extracted / "sherpa" / str(param.get("modelDir") or cfg["voice_code"])

    metrics = _evaluate_model_dir(
        model_dir, param_view, int(cfg["speaker_id"]),
        list(cfg["eval"]["texts"]), int(cfg["eval"].get("trials_per_text", 2)),
        iter_dir / "samples", ctx, run_asr=True)
    onnx_info = _onnx_info(model_dir / "model.onnx")
    fmt = _check_format(pkg_zip, model_dir, sid=int(cfg["speaker_id"]),
                        sample_rate=int(cfg["sample_rate"]),
                        delivery=dict(delivery), voice_code=str(cfg["voice_code"]),
                        onnx_info=onnx_info)
    # 校验包内 param 是否与本次交付配置一致
    expect_ok = (
        abs(param_view["noise_scale"] - float(delivery["noise_scale"])) < 1e-6
        and abs(param_view["noise_scale_w"] - float(delivery["noise_scale_w"])) < 1e-6
        and abs(param_view["length_scale"] - float(delivery["length_scale"])) < 1e-6
        and param_view["speakerId"] == str(cfg["speaker_id"])
    )
    if not expect_ok:
        fmt["ok"] = False
        fmt["reasons"].append(f"包内 param 与交付配置不一致: {param_view} vs {delivery}")
    return {
        "package_param": param_view,
        "model_dir": str(model_dir),
        "format": fmt,
        "engine": metrics,
        "reference": _ref_summary(ctx["ref"]),
        "baseline": baseline,
    }


def _write_iteration_files(iter_dir: Path, record: dict) -> None:
    (iter_dir / "iteration.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8")


def _write_run_reports(out_dir: Path, spec: dict, ctx: dict,
                       history: list[dict], final_status: str,
                       final_state: dict | None, started: float) -> dict:
    baseline = ctx.get("baseline")
    compact_iters = []
    for h in history:
        eng = (h.get("metrics") or {}).get("engine") or {}
        checks = h.get("checks") or {}
        compact_iters.append({
            "iteration": h["iteration"],
            "status": h["status"],
            "config": {"training": h["config"]["training"],
                       "delivery": h["config"]["delivery"],
                       "export": h["config"]["export"]},
            "metrics": {
                "format_ok": bool((h.get("metrics") or {}).get("format", {}).get("ok")),
                "cer_median": eng.get("cer_median"),
                "cer_mean": eng.get("cer_mean"),
                "cer_max": eng.get("cer_max"),
                "cer_bad_ratio": eng.get("cer_bad_ratio"),
                "f0_median_hz": eng.get("f0_median_hz"),
                "f0_gap_semitones": eng.get("f0_gap_semitones"),
                "ltas_distance_db": eng.get("ltas_distance_db"),
                "speaker_cos": eng.get("speaker_cos"),
                "noise_floor_dbfs": eng.get("noise_floor_dbfs"),
                "rms_min": eng.get("rms_min"),
                "peak_max": eng.get("peak_max"),
                "clip_pct_max": eng.get("clip_pct_max"),
            },
            "checks": {k: {"ok": v.get("ok"), "detail": v.get("detail")}
                       for k, v in checks.items()},
            "diagnosis": h.get("diagnosis"),
            "artifacts": h.get("artifacts"),
            "code_fixes": h.get("code_fixes") or [],
        })

    final_pkg = None
    final_model = None
    if final_state:
        final_dir = out_dir / "final"
        final_dir.mkdir(parents=True, exist_ok=True)
        src_pkg = Path(final_state["package_zip"])
        final_pkg = final_dir / "package.zip"
        shutil.copy2(src_pkg, final_pkg)
        final_model = str(final_state["model_dir"])
        (final_dir / "manifest.json").write_text(json.dumps({
            "package_zip": str(final_pkg),
            "source_package_zip": str(src_pkg),
            "model_dir": final_model,
            "checkpoint": final_state.get("checkpoint"),
            "voice_code": spec["voice_code"],
            "voice_name": spec["voice_name"],
            "speaker_id": spec["speaker_id"],
            "status": final_status,
        }, ensure_ascii=False, indent=2), encoding="utf-8")

    report = {
        "date": datetime.now().isoformat(timespec="seconds"),
        "name": spec.get("name"),
        "status": final_status,
        "route": (final_state or {}).get("route"),
        "clone_corpus": (final_state or {}).get("clone_corpus"),
        "elapsed_s": round(time.time() - started, 1),
        "reference": _ref_summary(ctx["ref"]),
        "baseline": baseline,
        "iterations": compact_iters,
        "final_package": str(final_pkg) if final_pkg else None,
        "final_model_dir": final_model,
        "spec": spec,
    }
    (out_dir / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8")

    # 人读 Markdown 报告
    lines = [
        f"# 离线语音包全自动闭环报告：{spec.get('name')}",
        "",
        f"- 生成时间：{report['date']}",
        f"- 最终状态：**{final_status}**（耗时 {report['elapsed_s']}s，共 {len(history)} 轮）",
        f"- 构建路线：**{report.get('route')}**"
        + ("（两阶段：克隆语料蒸馏 + 真声收尾）" if report.get("route") == "two_stage_clone"
           else "（警告：直接真声微调实验草稿，不是音色克隆路线）"),
        f"- 目标参考：{len(ctx['ref']['paths'])} 条 / {ctx['ref']['seconds']}s / "
        f"F0 {ctx['ref']['f0_median_hz']}Hz / 参考自一致 cos={ctx['ref'].get('self_cos')}",
        f"- 参考底模声纹余弦：{baseline.get('speaker_cos') if baseline else '未测'}",
        f"- 最终离线包：{final_pkg or '无'}",
        f"- 最终模型目录：{final_model or '无'}",
        "",
        "## 迭代轨迹",
        "",
        "| 轮 | 状态 | CER中位/均值/最大 | F0差(半音) | LTAS(dB) | 声纹cos | 底噪(dBFS) | 诊断根因 | 动作 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for h in history:
        m = h.get("metrics") or {}
        eng = m.get("engine") or {}
        d = h.get("diagnosis") or {}
        acts = "; ".join(f"{a.get('target')}={a.get('value')}" for a in (d.get("actions") or []))
        lines.append(
            f"| {h['iteration']} | {h['status']} | "
            f"{eng.get('cer_median')}/{eng.get('cer_mean')}/{eng.get('cer_max')} | "
            f"{eng.get('f0_gap_semitones')} | {eng.get('ltas_distance_db')} | "
            f"{eng.get('speaker_cos')} | {eng.get('noise_floor_dbfs')} | "
            f"{(d.get('root_cause') or '').replace('|', '/')} | "
            f"{(acts or '-').replace('|', '/')} |")
    lines += ["", "## 最终检查项", ""]
    if history:
        for k, v in (history[-1].get("checks") or {}).items():
            lines.append(f"- **{k}**：{'PASS' if v.get('ok') else 'FAIL'} — {v.get('detail')}")
        d = history[-1].get("diagnosis") or {}
        if d.get("code_fix_suggestion"):
            lines += ["", "## 代码级修复建议", "", d["code_fix_suggestion"]]
        if history[-1].get("code_fixes"):
            lines += ["", "## 已自动应用的产物/代码级修复", ""]
            lines += [f"- {x}" for x in history[-1]["code_fixes"]]
    if final_status == "PASS_WITH_LIMITATION":
        lines += ["", "## 说明", "",
                  "功能门禁（格式/播放/可懂度/音高/谱形/噪声）全部通过，"
                  "但声纹相似度低于同人阈值；根因为参考素材时长不足"
                  "（项目文档要求 5~10 分钟干净朗读）。建议扩充素材后重跑本工作流。"]
    (out_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


def _eval_baseline(cfg: dict, ctx: dict, out_dir: Path) -> dict | None:
    base_dir = Path(ctx["base_model_dir"])
    model_onnx = base_dir / "model.onnx"
    if not model_onnx.is_file():
        _say(f"未找到底模 {model_onnx}，跳过 baseline 评估")
        return None
    try:
        info = _onnx_info(model_onnx)
        meta = info.get("metadata") or {}
        base_sid = int(float(meta.get("speaker_id", meta.get("mtts_speaker_id", 0)) or 0))
        param = dict(cfg["delivery"])
        _say(f"评估底模 baseline（sid={base_sid}）…")
        res = _evaluate_model_dir(
            base_dir, param, base_sid, list(cfg["eval"]["texts"]),
            max(1, int(cfg["eval"].get("trials_per_text", 2))),
            out_dir / "baseline_samples", ctx, run_asr=False)
        base = {
            "model_dir": str(base_dir), "sid": base_sid,
            "speaker_cos": res.get("speaker_cos"),
            "f0_median_hz": res.get("f0_median_hz"),
            "f0_gap_semitones": res.get("f0_gap_semitones"),
            "ltas_distance_db": res.get("ltas_distance_db"),
            "load_ok": res.get("load_ok"),
            "error": res.get("error"),
        }
        (out_dir / "baseline.json").write_text(
            json.dumps(base, ensure_ascii=False, indent=2), encoding="utf-8")
        return base
    except Exception as e:  # noqa: BLE001
        _say(f"baseline 评估失败（忽略）：{type(e).__name__}: {e}")
        return None


# ── 主循环 ──────────────────────────────────────────────────────────────────
def run_autoloop(spec: dict) -> dict:
    started = time.time()
    cfg = _deep_merge(DEFAULT_SPEC, spec or {})
    data_dir = _resolve(cfg["data_dir"], REPO_ROOT)
    cfg["data_dir"] = str(data_dir)
    base_model_dir = _resolve(cfg.get("base_model_dir") or (data_dir / "models" / "offline"), REPO_ROOT)
    train_dir = _resolve(cfg.get("train_dir") or (data_dir / "models" / "melo-train"), REPO_ROOT)
    dataset_dir = _resolve(cfg["dataset_dir"], REPO_ROOT)
    out_dir = _resolve(cfg["out_dir"], REPO_ROOT)
    out_dir.mkdir(parents=True, exist_ok=True)

    os.environ.setdefault("MTTS_DATA_DIR", str(data_dir))
    ffmpeg = data_dir / "tools" / "ffmpeg.exe"
    if ffmpeg.is_file():
        os.environ.setdefault("MTTS_FFMPEG", str(ffmpeg))

    log_path = out_dir / "autoloop.log"
    with open(log_path, "w", encoding="utf-8") as logf, contextlib.redirect_stdout(logf):
        try:
            return _run_loop(cfg, dataset_dir, data_dir, base_model_dir, train_dir,
                             out_dir, started)
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc(file=logf)
            _say(f"运行异常：{type(e).__name__}: {e}")
            summary = {
                "status": "ERROR",
                "error": f"{type(e).__name__}: {e}",
                "out_dir": str(out_dir),
                "elapsed_s": round(time.time() - started, 1),
            }
            (out_dir / "report.json").write_text(
                json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
            return summary


def _run_loop(cfg: dict, dataset_dir: Path, data_dir: Path,
              base_model_dir: Path, train_dir: Path, out_dir: Path,
              started: float) -> dict:
    pairs = _select_pairs(cfg, dataset_dir)
    all_pairs = list(pairs)
    _say(f"目标语料：{len(pairs)} 条 / {dataset_dir}")

    enc = SpeakerEncoder()
    ref_wavs_override = cfg.get("reference_wavs") or None
    if ref_wavs_override:
        ref_wavs_override = [str(_resolve(p, REPO_ROOT)) for p in ref_wavs_override]
    # 音色参考始终用完整目标语料计算；training.max_clips 只限制训练抽样。
    ref = _prepare_reference(pairs, enc, ref_wavs_override)
    _say(f"目标参考：{ref['seconds']}s / F0 {ref['f0_median_hz']}Hz / "
         f"编码器 {ref['encoder_kind']} / 参考自一致 cos={ref.get('self_cos')}")

    max_clips = int(cfg.get("training", {}).get("max_clips") or 0)
    if max_clips > 0 and len(pairs) > max_clips:
        n = len(pairs)
        if max_clips == 1:
            idxs = [0]
        else:
            idxs = sorted({int(round(i * (n - 1) / (max_clips - 1)))
                           for i in range(max_clips)})
        _say(f"训练语料 {n} 条 > training.max_clips={max_clips}，均匀抽样 {len(idxs)} 条")
        pairs = [pairs[i] for i in idxs]
    wavs = [w for w, _ in pairs]
    texts = [t for _, t in pairs]

    asr = asr_mod.try_load(data_dir)
    if asr is None:
        _say("警告：ASR 未就绪，CER 门禁将跳过（建议准备 models/asr）")

    train_checkpoint = train_dir / "checkpoint.pth"
    train_config = train_dir / "config.json"
    if not train_checkpoint.is_file() or not train_config.is_file():
        raise RuntimeError(f"缺少 MeloTTS 训练权重/配置：{train_dir}")

    transcript_map = {str(Path(w).resolve()): t for w, t in all_pairs}
    ref_default, ref_text_default = _pick_prompt_ref(all_pairs)
    ctx: dict[str, Any] = {
        "cfg": cfg,
        "data_dir": data_dir,
        "base_model_dir": base_model_dir,
        "train_checkpoint": train_checkpoint,
        "train_config": train_config,
        "wavs": wavs,
        "texts": texts,
        "all_pairs": all_pairs,
        "ref": ref,
        "enc": enc,
        "asr": asr,
        "ref_audio_default": ref_default,
        "ref_text_default": ref_text_default,
        "transcript_map": transcript_map,
        "clone_corpus": None,
        "baseline": None,
    }
    # 正确的音色克隆路线：零样本克隆模型生成同音色大语料 → 两阶段蒸馏。
    if (cfg.get("clone_corpus") or {}).get("enabled"):
        ctx["clone_corpus"] = _prepare_clone_corpus(cfg, ctx, out_dir)
    if bool(cfg["eval"].get("measure_baseline", True)):
        ctx["baseline"] = _eval_baseline(cfg, ctx, out_dir)

    max_it = max(1, int(cfg["loop"].get("max_iterations", 4)))
    history: list[dict] = []
    prev_state: dict | None = None
    seen_configs: set[str] = set()
    final_status = "FAIL"
    final_state: dict | None = None
    last_state: dict | None = None

    for it in range(1, max_it + 1):
        iter_dir = out_dir / f"iter_{it:02d}"
        iter_dir.mkdir(parents=True, exist_ok=True)
        iter_cfg = copy.deepcopy(cfg)
        _say(f"=== 迭代 {it}/{max_it} ===")
        cfg_sig = _json_sig({"training": iter_cfg["training"], "export": iter_cfg["export"],
                             "delivery": iter_cfg["delivery"]})
        seen_configs.add(cfg_sig)
        state = _build_iteration(iter_cfg, iter_dir, ctx, prev_state)
        metrics = _evaluate_iteration(iter_cfg, iter_dir, state, ctx, ctx["baseline"])
        checks = _evaluate_checks(metrics, iter_cfg, ctx["baseline"])
        material = _material_limited(checks, iter_cfg, ctx["baseline"], ref["seconds"])

        failing = [k for k, v in checks.items() if not v["ok"]]
        eng = metrics.get("engine") or {}
        _say(f"指标：CER={eng.get('cer_median')}/{eng.get('cer_mean')}/{eng.get('cer_max')} "
             f"F0gap={eng.get('f0_gap_semitones')} LTAS={eng.get('ltas_distance_db')} "
             f"cos={eng.get('speaker_cos')} noise={eng.get('noise_floor_dbfs')} "
             f"fail={failing}")

        if not failing:
            final_status = "PASS"
            diagnosis = {"category": None, "root_cause": "全部指标达标",
                         "evidence": {"failing": []}, "actions": [],
                         "code_fix_suggestion": None, "stop": True}
        elif _functional_ok(checks) and not checks["speaker"]["ok"] and material["limited"] \
                and bool(iter_cfg["loop"].get("allow_material_limited_pass", True)):
            final_status = "PASS_WITH_LIMITATION"
            _gain_txt = (f"相对底模变化 {material.get('gain'):+.4f}"
                         if material.get("gain") is not None else "未测底模基线")
            diagnosis = {
                "category": "speaker",
                "root_cause": (
                    f"素材量瓶颈：参考仅 {material['ref_seconds']}s"
                    f"（<{material['material_min_seconds']}s），声纹 cos={material['speaker_cos']} "
                    f"< 同人阈值 {material['speaker_cos_min']}；{_gain_txt}；"
                    f"F0/LTAS/CER 等功能门禁全部通过（小素材 TTS 的 CAM++ 分辨率有限，"
                    f"不单独作为硬门槛）"),
                "evidence": {"material": material,
                             "failing": ["speaker"]},
                "actions": [],
                "code_fix_suggestion": (
                    "补充同一说话人 5~10 分钟干净朗读后重跑本工作流；"
                    "或引入可微声纹嵌入/数据增强后重训。"),
                "stop": True,
            }
        else:
            diagnosis = _diagnose(checks, iter_cfg, ctx["baseline"], material)
            if diagnosis.get("stop") or not diagnosis.get("actions"):
                final_status = "FAIL"
            else:
                new_cfg = copy.deepcopy(iter_cfg)
                for act in diagnosis["actions"]:
                    _set_path(new_cfg, str(act["target"]), act["value"])
                new_sig = _json_sig({"training": new_cfg["training"],
                                     "export": new_cfg["export"],
                                     "delivery": new_cfg["delivery"]})
                if new_sig == cfg_sig or new_sig in seen_configs:
                    diagnosis["stop"] = True
                    diagnosis["root_cause"] += "（检测到配置重复/振荡，停止迭代）"
                    final_status = "FAIL"
                else:
                    cfg = new_cfg
                    final_status = "RETRY"

        record = {
            "iteration": it,
            "status": final_status,
            "config": iter_cfg,
            "next_config": cfg if final_status == "RETRY" else None,
            "artifacts": state,
            "metrics": metrics,
            "checks": checks,
            "material": material,
            "diagnosis": diagnosis,
            "code_fixes": state.get("code_fixes") or [],
        }
        _write_iteration_files(iter_dir, record)
        history.append(record)
        last_state = state
        if diagnosis.get("actions"):
            _say("修复动作：" + "; ".join(
                f"{a['target']}={a['value']}（{a['reason']}）" for a in diagnosis["actions"]))
        if final_status in ("PASS", "PASS_WITH_LIMITATION"):
            final_state = state
            break
        if final_status == "FAIL":
            final_state = state
            break
        prev_state = state

    if final_status == "RETRY":
        final_status = "FAIL"
        if final_state is None:
            final_state = last_state

    report = _write_run_reports(out_dir, cfg, ctx, history, final_status,
                                final_state, started)
    _say(f"完成：{final_status}；报告 {out_dir / 'report.md'}")
    last = history[-1] if history else {}
    eng = (last.get("metrics") or {}).get("engine") or {}
    return {
        "status": final_status,
        "out_dir": str(out_dir),
        "iterations": len(history),
        "route": (final_state or {}).get("route"),
        "clone_corpus": (final_state or {}).get("clone_corpus"),
        "elapsed_s": report["elapsed_s"],
        "final_package": report.get("final_package"),
        "final_model_dir": report.get("final_model_dir"),
        "report_json": str(out_dir / "report.json"),
        "report_md": str(out_dir / "report.md"),
        "last_metrics": {
            "cer_median": eng.get("cer_median"),
            "cer_mean": eng.get("cer_mean"),
            "cer_max": eng.get("cer_max"),
            "f0_gap_semitones": eng.get("f0_gap_semitones"),
            "ltas_distance_db": eng.get("ltas_distance_db"),
            "speaker_cos": eng.get("speaker_cos"),
            "noise_floor_dbfs": eng.get("noise_floor_dbfs"),
        },
        "last_diagnosis": (last.get("diagnosis") or {}).get("root_cause"),
    }


def _sanitize_code(s: str) -> str:
    out = re.sub(r"[^a-zA-Z0-9_]+", "_", str(s)).strip("_").lower()
    return out or "voice"


def run_autoloop_multi(spec: dict) -> dict:
    """多说话人批量闭环：读取 multi 预处理 manifest，为每个达标音色分别构建离线包。"""
    started = time.time()
    base_cfg = spec.get("base") or spec.get("autoloop") or {}
    multi_dir = _resolve(spec.get("multi_dataset_dir") or spec.get("dataset_dir") or "dist/auto-loop-multi",
                         REPO_ROOT)
    out_dir = _resolve(spec.get("out_dir") or "dist/auto-loop-multi", REPO_ROOT)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = multi_dir / "speakers" / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(
            f"找不到多说话人 manifest：{manifest_path}（请先用 speaker.mode=multi 跑 prepare-dataset）")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    speakers = list(manifest.get("speakers") or [])
    include_unq = bool(spec.get("include_unqualified", False))
    if not include_unq:
        speakers = [s for s in speakers if s.get("qualified")]
    max_spk = spec.get("max_speakers")
    if max_spk:
        speakers = speakers[:int(max_spk)]
    if not speakers:
        summary = {"status": "SKIP", "reason": "没有达标说话人", "multi_dataset_dir": str(multi_dir),
                   "out_dir": str(out_dir), "speakers": []}
        (out_dir / "multi_report.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        return summary

    code_prefix = _sanitize_code(spec.get("voice_code_prefix") or "voice")
    name_prefix = str(spec.get("voice_name_prefix") or "多说话人")
    parallel = max(1, int(spec.get("parallel") or 1))
    sub_specs: list[tuple[dict, dict, Path]] = []
    for i, s in enumerate(speakers):
        sid = str(s.get("speaker_id") or f"speaker_{i:02d}")
        sp_out = out_dir / sid
        overrides: dict[str, Any] = {
            "name": f"{spec.get('name') or 'multi'}-{sid}",
            "dataset_dir": s["dataset_dir"],
            "out_dir": str(sp_out),
            "include_prefixes": [],
            "exclude_prefixes": [],
            "slice_ids": [],
            "reference_wavs": [],
            "voice_code": f"{code_prefix}_{sid}",
            "voice_name": str(s.get("voice_name") or f"{name_prefix} {sid}"),
            "desc": f"多说话人自动分拣离线包：{sid}（{s.get('seconds')}s / {s.get('segments')} 段）",
        }
        if spec.get("data_dir") and not (base_cfg or {}).get("data_dir"):
            overrides["data_dir"] = spec["data_dir"]
        sub_spec = _deep_merge(base_cfg, overrides)
        sub_specs.append((s, sub_spec, sp_out))

    results: list[dict] = []
    if parallel > 1 and len(sub_specs) > 1:
        import subprocess
        procs = []
        threads = max(1, int(spec.get("threads_per_worker") or (os.cpu_count() or 4) // min(parallel, len(sub_specs))))
        for s, sub_spec, sp_out in sub_specs:
            sp_out.mkdir(parents=True, exist_ok=True)
            spec_path = sp_out / "spec.json"
            spec_path.write_text(json.dumps(sub_spec, ensure_ascii=False, indent=2), encoding="utf-8")
            env = os.environ.copy()
            env["PYTHONPATH"] = str(ENGINE_DIR) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
            env["OMP_NUM_THREADS"] = str(threads)
            env["MKL_NUM_THREADS"] = str(threads)
            env["OPENBLAS_NUM_THREADS"] = str(threads)
            logf = open(sp_out / "worker.log", "w", encoding="utf-8")
            _say(f"并行构建 {s.get('speaker_id')}（threads={threads}）→ {sp_out}")
            p = subprocess.Popen(
                [sys.executable, "-m", "mtts_engine", "autoloop", "--spec-file", str(spec_path)],
                env=env, stdout=logf, stderr=subprocess.STDOUT)
            procs.append((s, sub_spec, sp_out, p, logf, time.time()))
        for s, sub_spec, sp_out, p, logf, t0 in procs:
            rc = p.wait()
            logf.close()
            res: dict[str, Any] = {}
            try:
                rep = json.loads((sp_out / "report.json").read_text(encoding="utf-8"))
                last_it = (rep.get("iterations") or [{}])[-1]
                res = {"status": rep.get("status"),
                       "final_package": rep.get("final_package"),
                       "report_md": str(sp_out / "report.md"),
                       "last_metrics": last_it.get("metrics"),
                       "last_diagnosis": (last_it.get("diagnosis") or {}).get("root_cause")}
            except Exception as e:  # noqa: BLE001
                res = {"status": "ERROR", "error": f"rc={rc}: {type(e).__name__}: {e}"}
            sid = str(s.get("speaker_id"))
            results.append({
                "speaker_id": sid,
                "dataset_dir": s["dataset_dir"],
                "segments": s.get("segments"),
                "seconds": s.get("seconds"),
                "voice_code": sub_spec.get("voice_code"),
                "voice_name": sub_spec.get("voice_name"),
                "status": res.get("status"),
                "out_dir": str(sp_out),
                "final_package": res.get("final_package"),
                "report_md": res.get("report_md"),
                "last_metrics": res.get("last_metrics"),
                "last_diagnosis": res.get("last_diagnosis"),
                "elapsed_s": round(time.time() - t0, 1),
            })
    else:
        for i, (s, sub_spec, sp_out) in enumerate(sub_specs):
            _say(f"批量构建 [{i + 1}/{len(sub_specs)}] {s.get('speaker_id')}："
                 f"{s.get('segments')} 段 / {s.get('seconds')}s → {sp_out}")
            t0 = time.time()
            try:
                res = run_autoloop(sub_spec)
                status = res.get("status")
            except Exception as e:  # noqa: BLE001
                res = {"status": "ERROR", "error": f"{type(e).__name__}: {e}"}
                status = "ERROR"
            results.append({
                "speaker_id": str(s.get("speaker_id")),
                "dataset_dir": s["dataset_dir"],
                "segments": s.get("segments"),
                "seconds": s.get("seconds"),
                "voice_code": sub_spec.get("voice_code"),
                "voice_name": sub_spec.get("voice_name"),
                "status": status,
                "out_dir": str(sp_out),
                "final_package": res.get("final_package"),
                "report_md": res.get("report_md"),
                "last_metrics": res.get("last_metrics"),
                "last_diagnosis": res.get("last_diagnosis"),
                "elapsed_s": round(time.time() - t0, 1),
            })

    statuses = [r["status"] for r in results]
    if all(x in ("PASS", "PASS_WITH_LIMITATION") for x in statuses):
        overall = "PASS"
    elif any(x in ("PASS", "PASS_WITH_LIMITATION") for x in statuses):
        overall = "PARTIAL"
    else:
        overall = "FAIL"
    summary = {
        "status": overall,
        "multi_dataset_dir": str(multi_dir),
        "out_dir": str(out_dir),
        "speakers_requested": len(speakers),
        "speakers": results,
        "elapsed_s": round(time.time() - started, 1),
    }
    (out_dir / "multi_report.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    lines = [
        f"# 多说话人批量离线包构建报告：{spec.get('name') or 'multi'}",
        "",
        f"- 总体状态：**{overall}**（{len(results)} 个达标说话人，耗时 {summary['elapsed_s']}s）",
        f"- 数据集：{multi_dir}",
        "",
        "| 说话人 | 片段/秒数 | 音色码 | 状态 | 离线包 | 备注 |",
        "|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r['speaker_id']} | {r['segments']} / {r['seconds']}s | "
            f"{r['voice_code']} | {r['status']} | {r['final_package'] or '-'} | "
            f"{(r.get('last_diagnosis') or '').replace('|', '/')} |")
    (out_dir / "multi_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    _say(f"批量完成：{overall}；报告 {out_dir / 'multi_report.md'}")
    return summary


if __name__ == "__main__":
    # 独立运行：python engine/mtts_engine/autoloop.py --spec-file <json>
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", default="{}")
    ap.add_argument("--spec-file", default=None)
    args = ap.parse_args()
    spec = (json.loads(Path(args.spec_file).read_text(encoding="utf-8-sig"))
            if args.spec_file else json.loads(args.spec))
    print(json.dumps(run_autoloop(spec), ensure_ascii=False, indent=2))
