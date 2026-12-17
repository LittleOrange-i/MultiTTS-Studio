#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Host-side helper for scripts/android_sherpa_device_test.sh.

子命令：
  prep-package <zip> <out_dir>   解包离线包、解析 config.yaml/param、校验模型目录，
                                  输出 shell 赋值行（供主脚本 eval）。
  verify-wav <wav> [--expect-sr N]  校验拉回主机的 WAV（采样率/时长/RMS/峰值/削波）。
  build-report <out_dir> <results.tsv> <device.tsv>  汇总真机测试报告 JSON。
"""
from __future__ import annotations

import hashlib
import json
import shlex
import sys
import wave
import zipfile
from pathlib import Path


def _parse_config_yaml(text: str) -> dict:
    engine = None
    fields: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        if not line[0].isspace() and line.rstrip().endswith(":"):
            engine = line.rstrip()[:-1].strip()
            continue
        s = line.strip()
        if s.startswith("- "):
            continue
        if ":" not in s:
            continue
        k, v = s.split(":", 1)
        k, v = k.strip(), v.strip()
        if v.startswith("'") and v.endswith("'"):
            v = v[1:-1].replace("''", "'")
        elif v == "null":
            v = ""
        fields[k] = v
    param = {}
    if fields.get("param"):
        try:
            param = json.loads(fields["param"])
        except Exception:
            param = {}
    return {"engine": engine or "sherpa", "fields": fields, "param": param}


def prep_package(zip_path: str, out_dir: str) -> int:
    zp = Path(zip_path)
    od = Path(out_dir)
    od.mkdir(parents=True, exist_ok=True)
    extracted = od / "package_extracted"
    if extracted.exists():
        import shutil
        shutil.rmtree(extracted)
    with zipfile.ZipFile(zp) as z:
        names = z.namelist()
        cfg_bytes = z.read("config.yaml") if "config.yaml" in names else b""
        eng_bytes = z.read("engines.yaml") if "engines.yaml" in names else b""
        z.extractall(extracted)
    cfg_text = cfg_bytes.decode("utf-8", errors="replace")
    parsed = _parse_config_yaml(cfg_text)
    fields = parsed["fields"]
    param = parsed["param"]
    engine = parsed["engine"]
    code = fields.get("code") or param.get("modelDir") or "voice"
    name = fields.get("name") or code
    model_rel = param.get("modelDir") or code
    model_dir = extracted / engine / model_rel
    model_onnx = model_dir / "model.onnx"
    required = ["model.onnx", "tokens.txt", "lexicon.txt", "phone.fst",
                "date.fst", "number.fst", "new_heteronym.fst",
                "dict/jieba.dict.utf8"]
    missing = [f for f in required if not (model_dir / f).is_file()]
    model_bytes = model_onnx.stat().st_size if model_onnx.is_file() else 0
    model_sha = ""
    if model_onnx.is_file():
        h = hashlib.sha256()
        with open(model_onnx, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        model_sha = h.hexdigest()
    conv_integer = None
    op_types = None
    try:
        import onnx
        from collections import Counter
        mod = onnx.load(str(model_onnx), load_external_data=False)
        cnt = Counter(n.op_type for n in mod.graph.node)
        conv_integer = int(cnt.get("ConvInteger", 0))
        op_types = len(cnt)
    except Exception:
        pass
    info = {
        "zip": str(zp.resolve()),
        "zip_basename": zp.name,
        "zip_bytes": zp.stat().st_size,
        "zip_entries": len(names),
        "engine": engine,
        "voice_code": code,
        "voice_name": name,
        "model_dir_rel": model_rel,
        "model_dir": str(model_dir.resolve()),
        "model_sha256": model_sha,
        "model_bytes": model_bytes,
        "required_missing": missing,
        "sample_rate": int(param.get("sampleRate") or fields.get("sampleRate") or 0),
        "locale": fields.get("locale", ""),
        "sid": str(param.get("speakerId", "")),
        "noise_scale": float(param.get("noiseScale", 0.2)),
        "noise_scale_w": float(param.get("noiseScaleW", 0.8)),
        "length_scale": float(param.get("lengthScale", 1.0)),
        "param": param,
        "config_first": bool(names and names[0] == "config.yaml"),
        "engines_second": bool(len(names) > 1 and names[1] == "engines.yaml"),
        "has_engines_yaml": bool(eng_bytes),
        "conv_integer": conv_integer,
        "op_types": op_types,
        "ok": not missing and model_bytes > 1024 * 1024 and conv_integer in (0, None),
    }
    (od / "package_info.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    # shell-eval 行（供主脚本读取）
    kv = {
        "PKG_ENGINE": engine,
        "VOICE_CODE": code,
        "VOICE_NAME": name,
        "MODEL_DIR_REL": model_rel,
        "MODEL_DIR": str(model_dir.resolve()),
        "MODEL_SHA256": model_sha,
        "MODEL_BYTES": str(model_bytes),
        "SID": str(info["sid"]),
        "NS": str(info["noise_scale"]),
        "NSW": str(info["noise_scale_w"]),
        "LS": str(info["length_scale"]),
        "SR": str(info["sample_rate"]),
        "LOCALE": info["locale"],
        "ZIP_BASENAME": zp.name,
        "ZIP_ABS": str(zp.resolve()),
        "PKG_OK": "1" if info["ok"] else "0",
        "REQUIRED_MISSING": ",".join(missing),
        "CONV_INTEGER": "" if conv_integer is None else str(conv_integer),
        "OP_TYPES": "" if op_types is None else str(op_types),
    }
    for k, v in kv.items():
        print(f"{k}={shlex.quote(v)}")
    if not info["ok"]:
        print(f"prep-package failed: missing={missing} model_bytes={model_bytes} "
              f"conv_integer={conv_integer}", file=sys.stderr)
        return 1
    return 0


def verify_wav(wav_path: str, expect_sr: int | None = None) -> int:
    p = Path(wav_path)
    try:
        with wave.open(str(p), "rb") as w:
            nch = w.getnchannels()
            sw = w.getsampwidth()
            sr = w.getframerate()
            n = w.getnframes()
            raw = w.readframes(n)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"},
                         ensure_ascii=False))
        return 1
    import array
    samples = []
    finite = True
    rms = peak = 0.0
    clip_pct = 0.0
    if sw == 2:
        a = array.array("h")
        a.frombytes(raw)
        if sys.byteorder == "big":
            a.byteswap()
        if a:
            peak_i = max(abs(min(a)), abs(max(a)))
            peak = peak_i / 32768.0
            rms = (sum(float(v) * v for v in a) / len(a)) ** 0.5 / 32768.0
            clip_pct = 100.0 * sum(1 for v in a if abs(v) >= 32440) / len(a)
        n_samples = len(a)
    else:
        n_samples = 0
    dur = n / sr if sr else 0.0
    ok = bool(
        nch in (1, 2) and sw == 2 and n_samples > 0 and finite
        and (expect_sr is None or sr == expect_sr)
        and dur > 0.15 and rms > 1e-4 and peak <= 0.999
    )
    print(json.dumps({
        "ok": ok, "file": str(p), "channels": nch, "sampwidth": sw,
        "sample_rate": sr, "frames": n, "duration_s": round(dur, 3),
        "rms": round(rms, 6), "peak": round(peak, 6),
        "clip_pct": round(clip_pct, 3), "finite": finite,
    }, ensure_ascii=False))
    return 0 if ok else 1


def build_report(out_dir: str, results_tsv: str, device_tsv: str) -> int:
    od = Path(out_dir)
    stages = []
    tsv = Path(results_tsv)
    if tsv.is_file():
        for line in tsv.read_text(encoding="utf-8").splitlines():
            parts = line.split("\t")
            if len(parts) >= 2:
                stages.append({
                    "stage": parts[0],
                    "status": parts[1],
                    "detail": parts[2] if len(parts) > 2 else "",
                })
    device = {}
    dt = Path(device_tsv)
    if dt.is_file():
        for line in dt.read_text(encoding="utf-8").splitlines():
            if "\t" in line:
                k, v = line.split("\t", 1)
                device[k] = v
    statuses = [s["status"] for s in stages]
    if any(x == "FAIL" for x in statuses):
        overall = "FAIL"
    elif not stages or all(x == "SKIP" for x in statuses):
        overall = "SKIP"
    else:
        overall = "PASS"
    report = {
        "out_dir": str(od.resolve()),
        "device": device,
        "stages": stages,
        "overall": overall,
        "counts": {k: statuses.count(k) for k in ("PASS", "WARN", "SKIP", "FAIL")},
    }
    (od / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n================ Android sherpa-onnx 真机测试汇总 ================")
    for s in stages:
        print(f"  [{s['status']:4s}] {s['stage']}: {s['detail']}")
    print(f"  overall: {overall}  counts={report['counts']}")
    print(f"  report: {od / 'report.json'}")
    return 0 if overall == "PASS" else 1


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    cmd = sys.argv[1]
    if cmd == "prep-package" and len(sys.argv) >= 4:
        return prep_package(sys.argv[2], sys.argv[3])
    if cmd == "verify-wav" and len(sys.argv) >= 3:
        expect = None
        if "--expect-sr" in sys.argv:
            expect = int(sys.argv[sys.argv.index("--expect-sr") + 1])
        return verify_wav(sys.argv[2], expect)
    if cmd == "build-report" and len(sys.argv) >= 5:
        return build_report(sys.argv[2], sys.argv[3], sys.argv[4])
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
