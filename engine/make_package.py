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
               similarity_z: float | None = None) -> bool:
    """构建成功的数值判定（与 build.py 的双门槛同源，不再靠子串匹配）。

    达标 = 音区可达（pitch.reachable）且（有相似度分数时 z ≥ 2.5）。
    `verdict` 字符串仅作为缺省回退（旧调用方只传 verdict 时保留原行为），
    但只要传了 pitch / similarity_z 就以数值为准 —— 上游措辞变化不再影响判定。
    """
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
                 gender: int, desc: str | None, avatar: str | None) -> str:
    param = json.dumps({
        "modelDir": code,
        "noiseScale": 0.667,
        "noiseScaleW": 0.8,
        "lengthScale": 1.0,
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
                avatar: Path | None) -> dict:
    """按真机解压逻辑打包：先写所有目录条目，再写文件。"""
    cfg = build_config(engine, code, voice_name, sid, sample_rate, gender, desc,
                       f"{code}{avatar.suffix}" if avatar else None)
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


def verify(out_zip: Path, engine: str, code: str) -> dict:
    """自检：真机导入的四条硬性条件。"""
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
        checks = {
            "top_config": "config.yaml" in files,
            "config_first": names[:1] == ["config.yaml"],
            "engines_second": len(names) > 1 and names[1] == "engines.yaml",
            "has_onnx": any(n.endswith(".onnx") for n in files),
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
        return {"ok": all(checks.values()), "checks": checks,
                "missing_dirs": sorted(missing), "entries": len(infos),
                "dirs": sorted(dirs), "files": files, "order": names[:4]}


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
    ap.add_argument("--epochs", type=int, default=12, help="微调轮数")
    ap.add_argument("--batch-size", type=int, default=4)
    ap.add_argument("--iterations", type=int, default=200)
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
        "batch_size": args.batch_size,
        "data_dir": str(data),
        "work_dir": str(work),
        "encoder_cache": str(data / "models" / "spkrec"),
        "ref_audio": str(audio),
        "source": {"kind": args.source},
        "iterations": args.iterations,
        "top_k": 8,
        "include_rule_far": True,
    })

    stage("pack", "正在按真机解压规则打包…")
    avatar = Path(args.avatar) if args.avatar and Path(args.avatar).is_file() else None
    info = zip_package(Path(meta["model_dir"]), out_zip, args.engine, code, args.name,
                       int(meta["speaker_id"]), int(meta["sample_rate"]), args.gender,
                       args.desc, avatar)

    stage("verify", "正在自检产出包…")
    v = verify(out_zip, args.engine, code)
    if not v["ok"]:
        fail(f"自检未通过：{v}")
        return 2

    log("info", f"包体积：{out_zip.stat().st_size / 2**20:.1f} MiB")
    log("info", f"目录条目 {len(v['dirs'])} 个：{v['dirs']}")

    opt = meta.get("optimization") or {}
    verdict = meta.get("verdict") or opt.get("verdict") or ""
    pitch = meta.get("pitch")
    similarity_z = meta.get("similarity_z")
    # 如实告警：音区或相似度不达标时不能让用户以为"做得很好"。
    # 判定改用数值门槛（与 build.py 双门槛同源），verdict 子串仅作回退。
    if not verdict_ok(verdict, pitch=pitch, similarity_z=similarity_z):
        log("warn", f"音色质量裁定：{verdict}")
        if pitch and not pitch.get("reachable", True):
            log("warn", pitch.get("verdict", ""))
            log("warn", "建议：换用音区更接近的参考音频，或改用 finetune 微调路线（见文档 §6.1）")

    done(out_zip=str(out_zip), model_dir=meta["model_dir"], speaker_id=meta["speaker_id"],
         sample_rate=meta["sample_rate"], n_speakers=meta["n_speakers"],
         score=opt.get("score", 0.0), seconds=meta.get("seconds", 0.0), verify=v,
         preview_wav=meta.get("preview_wav"),
         verdict=verdict, pitch=pitch, calibration=meta.get("calibration"),
         target_f0=meta.get("target_f0"), verification=meta.get("verification"))
    print(f"\n✅ 离线语音包已生成：{out_zip}", file=sys.stderr)
    if not verdict_ok(verdict, pitch=pitch, similarity_z=similarity_z):
        print(f"⚠️  但音色质量不达标：{verdict}", file=sys.stderr)
    print("   传到手机 → MultiTTS「⋮ → 导入数据」选这个 zip（不要解压）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())