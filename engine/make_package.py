#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一条命令：参考音频 → 离线语音包 zip（不依赖 GUI，可直接双击/命令行运行）。

    python engine/make_package.py --audio "C:/path/to/voice.mp3" --name 沙拉 --code shala

做四件事：
1. 调用 `mtts_engine` 生成专属音色模型（声纹适配，约 3–5 分钟）；
2. 生成 config.yaml / engines.yaml（UTF-8、无 BOM、仅 LF）；
3. 按 MultiTTS 1.8.3 真机解压逻辑打包：
   **写入显式目录条目**（`h7.d.a()` 只对目录条目调 mkdirs，否则报
   `IOException: No such file or directory`），且每个文件的每一级父目录都有条目；
4. 自检产出 zip（目录条目 / 首层 config.yaml / .onnx / tokens / 无残留文件）。

输出目录默认 `数据目录/packages/<音色名>.zip`。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from mtts_engine.build import run_build  # noqa: E402
from mtts_engine.util import done, fail, log, stage  # noqa: E402

SPEAKER_TAG = "!!org.nobody.multitts.tts.speaker.Speaker"
ENGINE_TAG = "!!org.nobody.multitts.tts.engine.EngineConfig"
ENGINE_NAMES = {"sherpa": "Sherpa ONNX", "bdetts": "BDeTTS", "xiaomi": "小米语音", "sougou": "搜狗TTS"}


def verdict_ok(verdict: str | None, *, pitch: dict | None = None,
               similarity_z: float | None = None,
               calibration: dict | None = None,
               spectral_ok: bool | None = None,
               quality_ok: bool | None = None) -> bool:
    """构建成功的数值判定（与 build.py 的统一质量门禁同源）。

    2026-12-12 Phase 0：
    - `quality_ok` 是 build.py 写进 meta 的**唯一权威**门禁（音区 + 相似度
      + 绝对谱形 + 噪声底）。给了它就只认它。
    - `spectral_ok` 不再一票放行：旧实现只要「LTAS 比底模近 0.6 dB」就返回
      成功，实测 cos 0.9455 < 底模 0.9560 仍导出。参数保留仅为兼容旧调用方。
    - 旧 meta（无 quality_ok）回退到「音区 + z」判定；n_pairs=0 的单行
      声纹库仍用裁定字符串，避免 z≥2.5 数学不可达导致误拦。
    """
    if quality_ok is not None:
        return bool(quality_ok)
    if calibration is not None and int(calibration.get("n_pairs") or 0) == 0:
        return bool(verdict) and ("匹配良好" in verdict or "均已达目标" in verdict)
    if pitch is not None or similarity_z is not None:
        pitch_ok = bool(pitch.get("reachable")) if pitch else True
        sim_ok = (similarity_z is None) or (float(similarity_z) >= 2.5)
        return pitch_ok and sim_ok
    return bool(verdict) and ("匹配良好" in verdict or "均已达目标" in verdict)


def yaml_str(v: str) -> str:
    """YAML 单引号标量（内部单引号需成对转义）。"""
    return "'" + v.replace("'", "''") + "'"


def yaml_float(v: float) -> str:
    """浮点标量：**始终带小数点**（`1.0` 而非 `1`）。

    真实样本（fixtures/larktts.config.yaml）在这些字段上写 `speed: 1.0` /
    `volume: 1.0`；且 MultiTTS 侧按 `((Double)…)` 强转，写成整数 `1` 会被
    SnakeYAML 解析为 Integer，存在 ClassCastException 风险。
    """
    if v == int(v) and abs(v) < 1e15:
        return f"{int(v)}.0"
    return f"{v}".rstrip("0").rstrip(".") if "." in f"{v}" else f"{v}"


def build_config(engine: str, code: str, name: str, sid: int, sample_rate: int,
                 gender: int, desc: str | None, avatar: str | None,
                 synth_params: dict | None = None) -> str:
    """生成 config.yaml。

    `synth_params`（P0-1，2026-11-21）：**必须传** run_build 标定结果
    （`meta["synth_params"]`）。此前写死 0.667/0.8/1.0 —— CLI 打的包在手机上
    永远用未标定的底模缺省参数，而构建期判定/本地试听用的是标定值，即
    「本地像、手机不像」的直接根因之一。缺省（理论上不该发生）才回退通用值。
    """
    sp = synth_params or {}
    param = json.dumps({
        "modelDir": code,
        "noiseScale": float(sp.get("noise_scale", 0.667)),
        "noiseScaleW": float(sp.get("noise_scale_w", 0.8)),
        "lengthScale": float(sp.get("length_scale", 1.0)),
        "threadNumber": 4,
        "provider": "cpu",
        "speakerId": str(sid),
    }, ensure_ascii=False, separators=(",", ":"))
    lines = [
        f"{engine}:",
        f"- {SPEAKER_TAG}",
        f"  avatar: {yaml_str(avatar) if avatar else 'null'}",
        f"  code: {yaml_str(code)}",
        f"  desc: {yaml_str(desc) if desc else 'null'}",
        "  extendUI: ''",
        f"  gender: {gender}",
        "  locale: zh-CN",
        f"  name: {yaml_str(name)}",
        "  note: null",
        f"  param: {yaml_str(param)}",
        f"  sampleRate: {sample_rate}",
        f"  speed: {yaml_float(1.0)}",
        "  type: 0",
        f"  volume: {yaml_float(1.0)}",
    ]
    return "\n".join(lines) + "\n"


def build_engines(engine: str) -> str:
    return (f"{ENGINE_TAG}\n"
            f"engines:\n"
            f"- code: {engine}\n"
            f"  name: {ENGINE_NAMES.get(engine, engine)}\n"
            f"  note: null\n")


README = """「{name}」离线语音包
================================

装进手机只需三步：

1) 打开 MultiTTS → 右上角 ⋮ → 导入数据
   → 选择本压缩包（不要先解压）

2) 等待提示「新增发音人」

3) 打开听书 App → 朗读引擎选 MultiTTS
   → 发音人选「{name}」

--------------------------------
若没有声音，请检查：
· 是否解压后再导入（须直接导入 zip）
· MultiTTS 的电池优化是否已关闭（避免朗读被中断）
· 在 MultiTTS 里长按该发音人可调节语速与音量
"""


def zip_package(model_dir: Path, out_zip: Path, engine: str, code: str, voice_name: str,
                sid: int, sample_rate: int, gender: int, desc: str | None,
                avatar: Path | None, synth_params: dict | None = None) -> dict:
    """按真机解压逻辑打包：先写所有目录条目，再写文件。

    `synth_params`：构建标定的交付态采样参数（P0-1），写进 config.yaml 的
    param —— 与 Rust 组包器读 ONNX metadata `mtts_*` 键同源。
    """
    cfg = build_config(engine, code, voice_name, sid, sample_rate, gender, desc,
                       f"{code}{avatar.suffix}" if avatar else None,
                       synth_params=synth_params)
    eng = build_engines(engine)

    files: list[tuple[str, Path]] = []
    for p in sorted(model_dir.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(model_dir)
        if any(part.startswith(".") for part in rel.parts):
            continue
        if p.suffix.lower() in (".md", ".gitattributes"):
            continue
        # 试听产物不进包（MultiTTS 只认模型与 G2P 资源）。
        # README* 同样排除：sherpa 加载器会读模型目录里的 README 判定
        # Kokoro/Kitten/Matcha 分支，无关说明可能让 VITS 走错分支。
        if p.name.lower().startswith("preview") or p.name.lower().startswith("readme"):
            continue
        # 过小的 .onnx（Git LFS 指针 133 字节 / 下载中断残片）不能进包：
        # 手机端若扫描到这份「模型」会直接加载失败。与 Rust 组包器同口径。
        if p.suffix.lower() == ".onnx" and p.stat().st_size <= 1024 * 1024:
            log("warn", f"跳过过小的 ONNX（疑似 LFS 指针或截断）：{rel}")
            continue
        files.append((f"{engine}/{code}/{rel.as_posix()}", p))

    inner_files = [n for n, _ in files]
    if avatar:
        inner_files.append(f"{engine}/avatar/{code}{avatar.suffix}")
        inner_files.append(f"{code}{avatar.suffix}")

    dirs: set[str] = {f"{engine}/", f"{engine}/avatar/"}
    for n in inner_files:
        parts = n.split("/")
        for k in range(1, len(parts)):
            dirs.add("/".join(parts[:k]) + "/")

    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        # 顺序与真实可导入包逐条一致：
        #   0) config.yaml   ← h7.d.p() 顺序扫描首条判定包类型
        #   1) engines.yaml
        #   2) 目录条目      ← h7.d.a() 只对目录条目调 mkdirs()
        #   3) 资源文件
        z.writestr("config.yaml", cfg.encode("utf-8"))
        z.writestr("engines.yaml", eng.encode("utf-8"))
        for d in sorted(dirs, key=lambda s: (s.count("/"), s)):
            z.writestr(zipfile.ZipInfo(d), b"")
        for name, p in files:
            z.write(p, name)
        if avatar:
            z.write(avatar, f"{engine}/avatar/{code}{avatar.suffix}")
            z.write(avatar, f"{code}{avatar.suffix}")
        z.writestr("README.txt", README.format(name=voice_name).encode("utf-8"))
    return {"files": len(files), "dirs": len(dirs)}


def _parse_param_from_config(cfg_text: str) -> dict | None:
    """从 config.yaml 提取 param JSON（单引号 YAML 标量包 JSON，无内部单引号）。"""
    for line in cfg_text.splitlines():
        s = line.strip()
        if s.startswith("param:"):
            raw = s[len("param:"):].strip()
            if raw.startswith("'") and raw.endswith("'"):
                raw = raw[1:-1].replace("''", "'")
            try:
                return json.loads(raw)
            except Exception:  # noqa: BLE001
                return None
    return None


def _param_close(got, want, tol: float = 1e-6) -> bool:
    """包内 param 与标定值的浮点一致性（None/非法值一律算不一致）。"""
    try:
        return got is not None and abs(float(got) - float(want)) <= tol
    except (TypeError, ValueError):
        return False


def verify(out_zip: Path, engine: str, code: str,
           expect_params: dict | None = None) -> dict:
    """自检：真机导入的四条硬性条件 + 标定参数一致性（P0-1 防回归）。

    `expect_params` 给定时（run_build 标定结果），逐键核对包内
    config.yaml 的 noiseScale/noiseScaleW/lengthScale 与标定值一致 ——
    此前 CLI 打包路径曾整段绕过标定，靠本自检确保「标定 → 包内 param」
    贯穿不再断链。
    """
    with zipfile.ZipFile(out_zip) as z:
        infos = z.infolist()
        dirs = {i.filename.rstrip("/") for i in infos if i.is_dir()}
        files = [i.filename for i in infos if not i.is_dir()]
        missing = set()
        for n in files:
            parts = n.split("/")[:-1]
            for k in range(1, len(parts) + 1):
                if "/".join(parts[:k]) not in dirs:
                    missing.add("/".join(parts[:k]))
        names = [i.filename for i in infos]
        sizes = {i.filename: i.file_size for i in infos if not i.is_dir()}
        checks = {
            "top_config": "config.yaml" in files,
            "config_first": names[:1] == ["config.yaml"],
            "engines_second": len(names) > 1 and names[1] == "engines.yaml",
            "has_onnx": any(n.endswith(".onnx") for n in files),
            # 主模型必须是真模型（>1 MiB）：只有 .onnx 后缀的 133 字节 LFS
            # 指针也能让 has_onnx 为真，但手机加载必失败。
            "model_size_ok": any(
                n.startswith(f"{engine}/{code}/") and n.endswith("model.onnx")
                and sizes.get(n, 0) > 1024 * 1024
                for n in files
            ),
            "has_tokens": any(n.endswith("tokens.txt") for n in files),
            "dir_entries_complete": not missing and bool(dirs),
            # 目录条目 = 以 "/" 结尾；带路径的文件 = 不以 "/" 结尾且含 "/"
            "dirs_before_files": (
                (lambda first_file, last_dir: last_dir is None
                 or first_file is None or last_dir < first_file)(
                    next((i for i, n in enumerate(names)
                          if not n.endswith("/") and "/" in n), None),
                    max((i for i, n in enumerate(names) if n.endswith("/")), default=None),
                )
            ),
            "no_noise": not any(".download_complete" in n or "__MACOSX" in n for n in files),
            "model_under_engine": any(n.startswith(f"{engine}/{code}/") and n.endswith(".onnx") for n in files),
        }
        # 端侧算子兼容（2026-12-12 真机 ConvInteger 崩溃）：本地 ORT 有该
        # kernel、手机 sherpa-onnx 1.12.10 没有，光看「本地能合成」不够。
        unsafe_detail = ""
        main_onnx = next((n for n in files
                          if n.startswith(f"{engine}/{code}/")
                          and n.endswith("model.onnx")), None)
        if main_onnx:
            from mtts_engine.onnx_compat import describe, unsafe_ops_from_bytes
            bad = unsafe_ops_from_bytes(z.read(main_onnx))
            checks["no_unsafe_ops"] = not bad
            if bad:
                unsafe_detail = describe(bad)
        if expect_params:
            cfg_text = z.read("config.yaml").decode("utf-8") if "config.yaml" in files else ""
            got = _parse_param_from_config(cfg_text) or {}
            checks["param_matches_calibration"] = all(
                _param_close(got.get(k), float(v))
                for k, v in (("noiseScale", expect_params.get("noise_scale")),
                             ("noiseScaleW", expect_params.get("noise_scale_w")),
                             ("lengthScale", expect_params.get("length_scale")))
            )
        return {"ok": all(checks.values()), "checks": checks,
                "missing_dirs": sorted(missing), "entries": len(infos),
                "dirs": sorted(dirs), "files": files, "order": names[:4],
                "unsafe_detail": unsafe_detail}


def main() -> int:
    ap = argparse.ArgumentParser(description="参考音频 → MultiTTS 离线语音包")
    ap.add_argument("--audio", required=True, help="参考音频路径（10 秒以上清晰人声）")
    ap.add_argument("--name", required=True, help="音色显示名，如 沙拉")
    ap.add_argument("--code", default=None, help="音色代号（默认同 name 的 ASCII 化）")
    ap.add_argument("--data-dir", default=None, help="数据目录（默认 C:/Users/<你>/Desktop/MultiTTS-Studio）")
    ap.add_argument("--gender", type=int, default=0, choices=[0, 1], help="0 女 / 1 男")
    ap.add_argument("--desc", default=None, help="音色描述")
    ap.add_argument("--avatar", default=None, help="头像图片路径（可选）")
    ap.add_argument("--engine", default="sherpa")
    ap.add_argument("--mode", default="finetune",
                    choices=["finetune", "adapt", "match"],
                    help="finetune=用三大模型生成语料后微调（推荐）；adapt=在底模里求解音色；match=直接选最像的")
    ap.add_argument("--source", default="index",
                    choices=["index", "gsv", "breeze", "reference"],
                    help="音色来源；finetune 需要带文本的 TTS 语料，故默认 index")
    ap.add_argument("--source-mode", default="real_first",
                    choices=["auto", "tts_first", "real_first", "real_only"],
                    help="素材策略（默认 real_first）：auto/tts_first=平台 TTS 语料+"
                         "真声混训；real_first=真声≥real-min-seconds 时只用真声，"
                         "否则 TTS 补齐；real_only=只用真声切片（需 ASR）")
    ap.add_argument("--real-ratio", type=float, default=0.7,
                    help="真声在微调集中的目标占比（0.1~0.9，默认 0.7）")
    ap.add_argument("--real-min-seconds", type=float, default=180.0,
                    help="real_first 判定为「真声足够」的有效时长（秒，默认 180）")
    ap.add_argument("--provider", default="auto",
                    choices=["auto", "cuda", "dml", "coreml", "cpu"],
                    help="ONNX Runtime 执行提供器：auto 优先 GPU；cpu 强制 CPU（排障用）")
    ap.add_argument("--epochs", type=int, default=0,
                    help="微调轮数；0（默认）= 按语料量与音区难度自适应（推荐，"
                         "高音目标实测需 30~50 轮）。显式指定时作为下限，实测不足仍会上调并告警")
    ap.add_argument("--corpus-size", type=int, default=100,
                    help="转译语料句数（默认 100，实测高音目标音区达标需 ≥100 句；"
                         "30 句只够『初步成形』）")
    ap.add_argument("--batch-size", type=int, default=4)
    ap.add_argument("--iterations", type=int, default=200)
    ap.add_argument("--allow-degrade", action="store_true",
                    help="允许 finetune 在底模不支持时降级为 adapt（产物只会是底模本人，"
                         "不是目标音色；默认拒绝，避免误以为做成了克隆）")
    ap.add_argument("--force", action="store_true",
                    help="音色质量裁定不达标时仍导出（不推荐；默认停止导出）")
    ap.add_argument("--quantize", action="store_true",
                    help="体积优先：交付静态 int8（约 39 MB）。默认 fp32（约 157 MB，"
                         "噪声底更好）；int8 会先过噪声底质量门，不达标自动回退 fp32")
    ap.add_argument("--out", default=None, help="输出 zip 路径")
    args = ap.parse_args()

    audio = Path(args.audio)
    if not audio.is_file():
        fail(f"参考音频不存在：{audio}")
        return 1
    if not re.fullmatch(r"[A-Za-z0-9_]+", args.engine):
        fail(f"引擎代号「{args.engine}」非法：只允许字母、数字、下划线")
        return 1
    code = args.code or "".join(c for c in args.name.lower() if c.isalnum() and c.isascii()) or "voice"
    code = "".join(c for c in code if c.isalnum() or c in "_-") or "voice"
    data = Path(args.data_dir) if args.data_dir else Path.home() / "Desktop" / "MultiTTS-Studio"
    work = data / "build" / code
    out_zip = Path(args.out) if args.out else data / "packages" / f"{args.name}.zip"

    log("info", f"参考音频：{audio}")
    log("info", f"数据目录：{data}")
    log("info", f"音色代号：{code}")

    stage("build", f"正在为「{args.name}」生成专属音色模型（{args.mode}）…")
    meta = run_build({
        "mode": args.mode,
        "voice_code": code,
        "epochs": args.epochs,
        "corpus_size": max(1, int(args.corpus_size)),
        "batch_size": args.batch_size,
        "data_dir": str(data),
        "work_dir": str(work),
        "encoder_cache": str(data / "models" / "spkrec"),
        "ref_audio": str(audio),
        "source": {"kind": args.source},
        "source_mode": args.source_mode,
        "real_ratio": args.real_ratio,
        "real_min_seconds": args.real_min_seconds,
        "provider": args.provider,
        "iterations": args.iterations,
        "top_k": 8,
        "include_rule_far": True,
        "allow_degrade": bool(args.allow_degrade),
        # 2026-12-12 Phase 0：默认 fp32；int8 必须显式开启并过质量门。
        "quantize": bool(args.quantize),
    })

    opt = meta.get("optimization") or {}
    verdict = meta.get("verdict") or opt.get("verdict") or ""
    pitch = meta.get("pitch")
    similarity_z = meta.get("similarity_z")
    # 质量门禁前移（2026-12-11）：旧实现先打包再告警，用户拿到的是一个
    # 「已生成」的底模原声包。现在不达标默认**不导出**，避免把错误产物
    # 发到手机上；确有需要（诊断/对比）才用 --force。
    if not verdict_ok(verdict, pitch=pitch, similarity_z=similarity_z,
                      calibration=meta.get("calibration"),
                      spectral_ok=meta.get("spectral_ok"),
                      quality_ok=meta.get("quality_ok")):
        msg = f"音色质量不达标：{verdict or '（无裁定）'}"
        if pitch and not pitch.get("reachable", True):
            msg += f"；{pitch.get('verdict', '')}"
        if not args.force:
            fail(msg + "。已停止导出（避免产出与目标无关的包）；"
                      "确需诊断请加 --force")
            return 3
        log("warn", msg + "；已按 --force 继续导出")

    stage("pack", "正在按真机解压规则打包…")
    synth_params = meta.get("synth_params") or {}
    avatar = Path(args.avatar) if args.avatar and Path(args.avatar).is_file() else None
    info = zip_package(Path(meta["model_dir"]), out_zip, args.engine, code, args.name,
                       int(meta["speaker_id"]), int(meta["sample_rate"]), args.gender,
                       args.desc, avatar, synth_params=synth_params or None)

    stage("verify", "正在自检产出包…")
    v = verify(out_zip, args.engine, code, expect_params=synth_params or None)
    if not v["ok"]:
        # 端侧算子不兼容时，整段 checks dump 会淹没真正原因，优先单独说。
        fail(v.get("unsafe_detail") or f"自检未通过：{v}")
        return 2
    if synth_params:
        log("info", f"包内 param 与标定值一致：noiseScale={synth_params['noise_scale']} / "
                    f"noiseScaleW={synth_params['noise_scale_w']} / "
                    f"lengthScale={synth_params['length_scale']}")

    log("info", f"包体积：{out_zip.stat().st_size / 2**20:.1f} MiB")
    log("info", f"目录条目 {len(v['dirs'])} 个：{v['dirs']}")

    done(out_zip=str(out_zip), model_dir=meta["model_dir"], speaker_id=meta["speaker_id"],
         sample_rate=meta["sample_rate"], n_speakers=meta["n_speakers"],
         score=opt.get("score", 0.0), seconds=meta.get("seconds", 0.0), verify=v,
         preview_wav=meta.get("preview_wav"),
         verdict=verdict, pitch=pitch, calibration=meta.get("calibration"),
         target_f0=meta.get("target_f0"), verification=meta.get("verification"))
    print(f"\n✅ 离线语音包已生成：{out_zip}", file=sys.stderr)
    if not verdict_ok(verdict, pitch=pitch, similarity_z=similarity_z,
                      calibration=meta.get("calibration"),
                      spectral_ok=meta.get("spectral_ok"),
                      quality_ok=meta.get("quality_ok")):
        print(f"⚠️  但音色质量不达标：{verdict}", file=sys.stderr)
    print("   传到手机 → MultiTTS「⋮ → 导入数据」选这个 zip（不要解压）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())