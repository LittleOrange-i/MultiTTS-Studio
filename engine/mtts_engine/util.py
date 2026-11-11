"""公共工具：JSONL 进度协议、外部工具定位、哈希。

所有子进程输出都走 stdout 的 **一行一个 JSON**，Rust 侧逐行解析后转成 Tauri Channel 事件。
日志一律走 stderr，避免污染协议流。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

_FFMPEG_CANDIDATES = [
    "MTTS_FFMPEG",
    "ffmpeg",
    "C:/Users/LY/Desktop/LosslessCut-win-x64/resources/ffmpeg.exe",
    "C:/Users/LY/AppData/Roaming/bilibili/ffmpeg/ffmpeg.exe",
    "C:/Users/LY/Desktop/Topaz Video AI/App/Topaz Video AI/ffmpeg.exe",
]


def emit(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")
    sys.stdout.flush()


def stage(name: str, message: str, **extra: Any) -> None:
    emit({"type": "stage", "stage": name, "message": message, **extra})


def progress(done: int, total: int, message: str = "", **extra: Any) -> None:
    total = max(1, int(total))
    emit({
        "type": "progress",
        "done": int(done),
        "total": total,
        "percent": round(100.0 * done / total, 1),
        "message": message,
        **extra,
    })


def log(level: str, message: str, **extra: Any) -> None:
    emit({"type": "log", "level": level, "message": message, **extra})


def done(**payload: Any) -> None:
    emit({"type": "done", **payload})


def fail(message: str, **extra: Any) -> None:
    emit({"type": "error", "message": message, **extra})


def warn_stderr(message: str) -> None:
    sys.stderr.write(str(message) + "\n")
    sys.stderr.flush()


def find_ffmpeg() -> str:
    for candidate in _FFMPEG_CANDIDATES:
        if candidate.startswith("MTTS_"):
            v = os.environ.get(candidate)
            if v and Path(v).is_file():
                return v
            continue
        if "/" in candidate or "\\" in candidate:
            if Path(candidate).is_file():
                return candidate
        else:
            found = shutil.which(candidate)
            if found:
                return found
    raise RuntimeError(
        "找不到 ffmpeg。请设置环境变量 MTTS_FFMPEG 指向 ffmpeg.exe，或安装 ffmpeg 到 PATH。"
    )


def run(cmd: list[str], *, capture: bool = True, check: bool = True, text: bool = False):
    """运行外部命令，Windows 下隐藏控制台窗口。"""
    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(
        cmd,
        capture_output=capture,
        check=check,
        text=text,
        creationflags=creationflags,
    )


def sha256_file(path: str | Path, limit: int | None = None) -> str:
    """流式计算文件哈希（用于缓存键）。

    默认全文件；`limit` 仅用于确实只需要头部特征且能接受碰撞风险的场景。
    旧实现只读头 1MB，模型中部权重变化而大小不变时会错误复用旧声纹库。
    """
    h = hashlib.sha256()
    remaining = limit
    with open(path, "rb") as f:
        while remaining is None or remaining > 0:
            n = 1 << 20 if remaining is None else min(1 << 20, remaining)
            chunk = f.read(n)
            if not chunk:
                break
            h.update(chunk)
            if remaining is not None:
                remaining -= len(chunk)
    h.update(str(Path(path).stat().st_size).encode())
    return h.hexdigest()[:24]


def as_path(value: str | Path | None) -> Path | None:
    if value is None or value == "":
        return None
    return Path(str(value)).expanduser()
