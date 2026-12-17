"""命令行入口：JSONL 进度协议，供 Tauri 子进程调用，也可独立使用。

    python -m mtts_engine probe  --data-dir <dir>
    python -m mtts_engine gpu-check [--json]
    python -m mtts_engine sources --spec '<json>'
    python -m mtts_engine build  --spec '<json>' | --spec-file <path>
    python -m mtts_engine synth  --spec '<json>'
    python -m mtts_engine prepare-dataset --data-dir <dir> --spec-file <path>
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
    # utf-8-sig：容忍 UTF-8 BOM（Windows 记事本/PowerShell 5.1 保存的 JSON 常带
    # BOM，旧实现直接 JSONDecodeError：Unexpected UTF-8 BOM，CLI 手写 spec 的
    # 用户会踩坑）；对无 BOM 文件与 utf-8 读法完全等价
    if getattr(args, "spec_file", None):
        return json.loads(Path(args.spec_file).read_text(encoding="utf-8-sig"))
    raw = getattr(args, "spec", None) or "{}"
    if raw.startswith("@"):
        return json.loads(Path(raw[1:]).read_text(encoding="utf-8-sig"))
    return json.loads(raw)


def _delivery_synth_params(model) -> dict:
    """交付态采样参数：优先 ONNX metadata 的 `mtts_*` 标定键。

    P0-1（2026-11-21）：这是**第 5 个采样参数出口**（UI 交互试听走本命令）。
    此前写死 VitsModel.synth 缺省 0.667/0.8/1.0，而手机端用标定值 —— 用户
    制作全程耳朵听到的参数与交付参数无关，即「本地试听像、手机不像」。
    现与 Rust 组包器（packager.rs::resolve_speaker_params）同源：读同一组
    metadata 键，缺省回退同一组通用值。
    """

    def _f(key: str, default: float) -> float:
        try:
            v = model.meta.get(key)
            return float(v) if v is not None and str(v).strip() != "" else default
        except (TypeError, ValueError):
            return default

    return {
        "noise_scale": _f("mtts_noise_scale", 0.667),
        "noise_scale_w": _f("mtts_noise_scale_w", 0.8),
        "length_scale": _f("mtts_length_scale", 1.0),
    }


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
        # 设备探测按可用后端如实上报（2026-11-21 设备适配）：此前只认 CUDA，
        # Apple Silicon（MPS）/ Intel XPU 机器在探测报告里永远显示
        # available: false，诊断信息失真。
        if torch.cuda.is_available():
            info["gpu"] = {"available": True, "backend": "cuda",
                           "name": torch.cuda.get_device_name(0)}
        elif getattr(torch, "xpu", None) is not None and torch.xpu.is_available():
            info["gpu"] = {"available": True, "backend": "xpu",
                           "name": torch.xpu.get_device_name(0)}
        elif getattr(torch.backends, "mps", None) is not None and torch.backends.mps.is_available():
            info["gpu"] = {"available": True, "backend": "mps",
                           "name": "Apple Silicon (MPS)"}
        else:
            info["gpu"] = {"available": False, "backend": "cpu", "name": None}
    except Exception:
        info["gpu"] = {"available": False, "backend": "cpu", "name": None}
    try:
        info["ffmpeg"] = find_ffmpeg()
    except Exception as e:
        info["ffmpeg"] = f"MISSING: {e}"
    # ORT 执行提供器（2026-12-12：CUDA 目标升到 13）。旧实现只报「有没有 GPU
    # EP」，用户看到 available 却仍在跑 CPU 时无从下手。这里把版本、驱动、
    # DLL、torch 主版本与下载链接一并上报，诊断口径与 `gpu-check` 完全同源。
    try:
        from . import gpu as _gpu
        _d = _gpu.diagnose(probe_ep=False)
        _prov = _d["onnxruntime"]["providers"]
        info["ort"] = {
            "version": _d["onnxruntime"]["version"],
            "providers": _prov,
            "gpu": any(p in _prov for p in (
                "CUDAExecutionProvider", "DmlExecutionProvider",
                "CoreMLExecutionProvider")),
            "cuda_required": _d["cuda_required"],
            "cudnn_required": _d["cudnn_required"],
            "packages": _d["packages"],
            "provider_dll": _d["provider_dll"],
            "driver": _d["driver"],
            "torch": _d["torch"],
            "dlls": {"found": _d["dlls"]["found"],
                     "missing": _d["dlls"]["missing"],
                     "suspect": _d["dlls"].get("suspect") or {}},
            "issues": _d["issues"],
            "links": _d["links"],
            "install": _d["install"],
        }
    except Exception as e:  # noqa: BLE001
        info["ort"] = {"error": f"{type(e).__name__}: {e}", "gpu": False}
    try:
        from .build import _find_base_model, _train_weight_file
        d, p = _find_base_model({"data_dir": args.data_dir, "base_model_dir": args.base_model_dir})
        import onnxruntime as ort
        from .vits import _pick_providers
        _provs, _ = _pick_providers("auto")
        s = ort.InferenceSession(str(p), providers=_provs)
        # 顺带报告微调所需训练权重是否就位（finetune 路线的前置；缺则只能走
        # adapt/match）。vendor 系 G_*.pth / melo 系 checkpoint.pth 统一发现。
        g_pth = _train_weight_file(d, args.data_dir)
        info["base_model"] = {
            "dir": str(d), "onnx": p.name,
            "train_weight": g_pth is not None,
            "train_weight_file": g_pth.name if g_pth else None,
            "train_weight_mb": round(g_pth.stat().st_size / 2**20, 1) if g_pth else 0.0,
            "meta": dict(s.get_modelmeta().custom_metadata_map),
            # 实际启用的 EP（available ≠ usable：CUDA/cuDNN 不匹配会回退 CPU）
            "ort_providers": s.get_providers(),
        }
        if "ort" in info and isinstance(info["ort"], dict):
            info["ort"]["active"] = (s.get_providers() or ["CPUExecutionProvider"])[0]
            info["ort"]["gpu"] = info["ort"]["active"] != "CPUExecutionProvider"
    except Exception as e:  # noqa: BLE001
        info["base_model"] = {"ok": False, "error": str(e)}
    done(probe=info)


def cmd_gpu_check(args) -> None:
    """GPU 推理链路诊断：版本、驱动、DLL、torch 主版本 + 下载链接。

    默认输出人读报告；`--json` 输出与 probe 同源的 JSONL（供前端/脚本消费）。
    会真实创建一个 1 节点 CUDA 会话，确认「CUDA EP 能不能用」而不是「包里有」。
    """
    from . import gpu
    d = gpu.diagnose(probe_ep=True)
    if getattr(args, "json", False):
        done(gpu=d)
        return
    print(gpu.format_report(d))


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


def cmd_prepare_dataset(args) -> None:
    from .dataset import prepare_real_voice_dataset
    spec = _parse_spec(args)
    if args.data_dir and not spec.get("data_dir"):
        spec["data_dir"] = args.data_dir
    report = prepare_real_voice_dataset(spec)
    extra = {}
    if report.get("manifest"):
        extra = {"manifest": report["manifest"], "speakers": report.get("speakers")}
    else:
        extra = {
            "transcripts_jsonl": str(Path(report["out_dir"]) / "transcripts.jsonl"),
            "transcripts_tsv": str(Path(report["out_dir"]) / "transcripts.tsv"),
        }
    done(out_dir=report["out_dir"], summary=report["summary"], **extra)


def cmd_autoloop(args) -> None:
    from .autoloop import run_autoloop
    spec = _parse_spec(args)
    if args.data_dir and not spec.get("data_dir"):
        spec["data_dir"] = args.data_dir
    summary = run_autoloop(spec)
    done(autoloop=summary)


def cmd_autoloop_multi(args) -> None:
    from .autoloop import run_autoloop_multi
    spec = _parse_spec(args)
    if args.data_dir and not spec.get("data_dir"):
        spec["data_dir"] = args.data_dir
    summary = run_autoloop_multi(spec)
    done(autoloop_multi=summary)


def cmd_synth(args) -> None:
    from .audio_io import save_wav
    from .vits import TextFrontend, VitsModel
    spec = _parse_spec(args)
    model = VitsModel(spec["model"], provider=spec.get("provider", "auto"))
    base = Path(spec["model"]).parent
    frontend = TextFrontend(
        spec.get("model_dir") or base,
        punctuation=model.meta.get("punctuation"),
        add_blank=model.add_blank,
        model_meta=model.meta,
    )
    # encode 同时产出音素与声调序列（melo 系 7 输入底模需要 tones；
    # theresa/aishell3 系 tones=None，行为与旧前端一致）
    ids, tones = frontend.encode(spec.get("text") or "今天天气很好，我们一起去公园散步吧。")
    # 交付标定参数优先（P0-1）；spec 显式给定的键仍可覆盖（开发调试用）
    p = _delivery_synth_params(model)
    if spec.get("noise_scale") is not None:
        p["noise_scale"] = float(spec["noise_scale"])
    if spec.get("noise_scale_w") is not None:
        p["noise_scale_w"] = float(spec["noise_scale_w"])
    if spec.get("length_scale") is not None:
        p["length_scale"] = float(spec["length_scale"])
    # sid 与交付标定参数同源（2026-11-21 复核轮，P3-2）：显式传入以调用方为准
    # （0 也是合法 sid，不能用 truthiness 判断）；未传入时读交付态 metadata 的
    # mtts_speaker_id —— 与 packager.rs::resolve_speaker_params 同源，避免脚本/
    # 未来功能忘传 sid 时试听到底模第 0 号音色、误判「音色不一致」。
    sid_spec = spec.get("sid")
    if sid_spec is None:
        # 缺省链：交付态 metadata 的 mtts_speaker_id（自家导出流程写入）→
        # 底模 metadata 的 speaker_id（sherpa 官方键，melo zh_en=1：ZH 音色
        # 在 emb_g 训练表第 1 行，喂 0 是未训练行，合成静音/噪声）→ 0
        sid = None
        for key in ("mtts_speaker_id", "speaker_id"):
            try:
                sid = int(float(model.meta.get(key, "")))
                break
            except (TypeError, ValueError):
                continue
        if sid is None:
            sid = 0
    else:
        sid = int(sid_spec)
    wav = model.synth(ids, sid,
                      noise_scale=p["noise_scale"],
                      noise_scale_w=p["noise_scale_w"],
                      length_scale=p["length_scale"],
                      tones=tones)
    out = save_wav(spec["out"], wav, model.sample_rate)
    done(out=out, sample_rate=model.sample_rate, samples=int(wav.size),
         n_speakers=model.n_speakers, synth_params=p, sid=sid)


def main(argv=None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data-dir", default=os.environ.get("MTTS_DATA_DIR"))
    common.add_argument("--base-model-dir", default=os.environ.get("MTTS_BASE_MODEL_DIR"))
    ap = argparse.ArgumentParser(prog="mtts_engine", parents=[common])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("probe", parents=[common])
    p = sub.add_parser("gpu-check", parents=[common])
    p.add_argument("--json", action="store_true",
                   help="输出 JSONL（默认人读报告）；含 CUDA EP 真实初始化结果")
    p = sub.add_parser("sources", parents=[common]); p.add_argument("--spec", default="{}"); p.add_argument("--spec-file")
    p = sub.add_parser("build", parents=[common]); p.add_argument("--spec", default="{}"); p.add_argument("--spec-file")
    p = sub.add_parser("synth", parents=[common]); p.add_argument("--spec", default="{}"); p.add_argument("--spec-file")
    p = sub.add_parser("prepare-dataset", parents=[common]); p.add_argument("--spec", default="{}"); p.add_argument("--spec-file")
    p = sub.add_parser("autoloop", parents=[common]); p.add_argument("--spec", default="{}"); p.add_argument("--spec-file")
    p = sub.add_parser("autoloop-multi", parents=[common]); p.add_argument("--spec", default="{}"); p.add_argument("--spec-file")
    args = ap.parse_args(argv)
    try:
        {"probe": cmd_probe, "gpu-check": cmd_gpu_check, "sources": cmd_sources,
         "build": cmd_build, "synth": cmd_synth,
         "prepare-dataset": cmd_prepare_dataset,
         "autoloop": cmd_autoloop,
         "autoloop-multi": cmd_autoloop_multi}[args.cmd](args)
        return 0
    except Exception as e:  # noqa: BLE001
        fail(f"{type(e).__name__}: {e}", traceback=traceback.format_exc(limit=6))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
