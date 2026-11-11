"""命令行入口：JSONL 进度协议，供 Tauri 子进程调用，也可独立使用。

    python -m mtts_engine probe  --data-dir <dir>
    python -m mtts_engine sources --spec '<json>'
    python -m mtts_engine build  --spec '<json>' | --spec-file <path>
    python -m mtts_engine synth  --spec '<json>'
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
import traceback
from pathlib import Path

from .util import done, emit, fail, find_ffmpeg


def _parse_spec(args) -> dict:
    if getattr(args, "spec_file", None):
        return json.loads(Path(args.spec_file).read_text(encoding="utf-8"))
    raw = getattr(args, "spec", None) or "{}"
    if raw.startswith("@"):
        return json.loads(Path(raw[1:]).read_text(encoding="utf-8"))
    return json.loads(raw)


def cmd_probe(args) -> None:
    info: dict = {"python": sys.version.split()[0], "executable": sys.executable, "deps": {}}
    for m in ("numpy", "scipy", "soundfile", "librosa", "onnx", "onnxruntime", "transformers", "torch"):
        try:
            mod = importlib.import_module(m)
            info["deps"][m] = getattr(mod, "__version__", "ok")
        except Exception as e:  # noqa: BLE001
            info["deps"][m] = f"MISSING ({type(e).__name__})"
    try:
        import torch
        info["gpu"] = {"available": bool(torch.cuda.is_available()),
                       "name": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None}
    except Exception:
        info["gpu"] = {"available": False, "name": None}
    try:
        info["ffmpeg"] = find_ffmpeg()
    except Exception as e:  # noqa: BLE001
        info["ffmpeg"] = f"MISSING: {e}"
    try:
        from .build import _find_base_model
        d, p = _find_base_model({"data_dir": args.data_dir, "base_model_dir": args.base_model_dir})
        import onnxruntime as ort
        s = ort.InferenceSession(str(p), providers=["CPUExecutionProvider"])
        # 顺带报告微调所需训练权重是否就位（finetune 路线的前置；缺则只能走 adapt/match）
        g_pth = d / "G_AISHELL.pth"
        info["base_model"] = {
            "dir": str(d), "onnx": p.name,
            "train_weight": g_pth.is_file(),
            "train_weight_mb": round(g_pth.stat().st_size / 2**20, 1) if g_pth.is_file() else 0.0,
            "meta": dict(s.get_modelmeta().custom_metadata_map),
        }
    except Exception as e:  # noqa: BLE001
        info["base_model"] = {"ok": False, "error": str(e)}
    done(probe=info)


def cmd_sources(args) -> None:
    from .sources import source_catalog
    spec = _parse_spec(args)
    done(sources=source_catalog(spec))


def cmd_build(args) -> None:
    from .build import run_build
    spec = _parse_spec(args)
    if args.data_dir and not spec.get("data_dir"):
        spec["data_dir"] = args.data_dir
    run_build(spec)


def cmd_synth(args) -> None:
    from .audio_io import save_wav
    from .vits import TextFrontend, VitsModel
    spec = _parse_spec(args)
    model = VitsModel(spec["model"])
    base = Path(spec["model"]).parent
    frontend = TextFrontend(
        spec.get("model_dir") or base,
        punctuation=model.meta.get("punctuation"),
        add_blank=model.add_blank,
    )
    ids = frontend(spec.get("text") or "今天天气很好，我们一起去公园散步吧。")
    wav = model.synth(ids, int(spec.get("sid", 0)))
    out = save_wav(spec["out"], wav, model.sample_rate)
    done(out=out, sample_rate=model.sample_rate, samples=int(wav.size), n_speakers=model.n_speakers)


def main(argv=None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data-dir", default=os.environ.get("MTTS_DATA_DIR"))
    common.add_argument("--base-model-dir", default=os.environ.get("MTTS_BASE_MODEL_DIR"))
    ap = argparse.ArgumentParser(prog="mtts_engine", parents=[common])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("probe", parents=[common])
    p = sub.add_parser("sources", parents=[common]); p.add_argument("--spec", default="{}"); p.add_argument("--spec-file")
    p = sub.add_parser("build", parents=[common]); p.add_argument("--spec", default="{}"); p.add_argument("--spec-file")
    p = sub.add_parser("synth", parents=[common]); p.add_argument("--spec", default="{}"); p.add_argument("--spec-file")
    args = ap.parse_args(argv)
    try:
        {"probe": cmd_probe, "sources": cmd_sources, "build": cmd_build, "synth": cmd_synth}[args.cmd](args)
        return 0
    except Exception as e:  # noqa: BLE001
        fail(f"{type(e).__name__}: {e}", traceback=traceback.format_exc(limit=6))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
