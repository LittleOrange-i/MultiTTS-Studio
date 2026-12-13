"""CUDA 13 / ONNX Runtime GPU 支持：版本、下载链接与诊断的唯一事实来源。

## 为什么是 CUDA 13

`onnxruntime-gpu` 自 **1.27** 起，PyPI 默认包就是 **CUDA 13.0 + cuDNN 9.x** 构建
（官方兼容表：1.27~1.31 的 CUDA 13 行）。本机实测：1.31/1.24 在 CUDA 12.6 驱动下
创建 CUDA EP 失败并静默回退 CPU；1.22 虽支持 CUDA 12，但不支持本项目的 int8 图
（`ConvInteger`）。因此 GPU 路线的正确目标就是 **CUDA 13**。

CUDA 13 要求驱动 **>= 580**（13.x 全系），且与 CUDA 12 二进制向后兼容：
IndexTTS 环境里的 torch 2.8+cu128 仍可正常跑（独立进程，互不影响）。

## 同进程的 CUDA 主版本必须一致（关键）

mtts 引擎在**同一个进程**里 import torch（声纹 / 微调）与 onnxruntime（VITS 推理）。
两者都带 `cudnn64_9.dll`，Windows 按模块基名去重：先加载的那个会一直生效。
torch cu126 + ORT CUDA 13 会互相抢 DLL，表现为 CUDA EP 初始化失败，或 torch 报
`DLL load failed`。所以引擎侧推荐 **torch +cu130 与 ORT CUDA 13 同主版本**
（见 `TORCH_CUDA13_SPEC`）；IndexTTS 的 py310 环境是独立进程，继续用 cu128 不动。

## 两种安装路线

1. **推荐：pip 自带运行时**（无需系统 CUDA Toolkit）
   `pip uninstall -y onnxruntime onnxruntime-gpu`
   `pip install "onnxruntime-gpu[cuda,cudnn]==1.31.0"`
   extras 会拉 `nvidia-cuda-runtime~=13.0` / `nvidia-cudnn-cu13~=9.0`（均有
   Windows x64 轮子），再由 `onnxruntime.preload_dlls()` 加载。
2. **系统级**：CUDA Toolkit 13.0 + cuDNN 9.x（链接见下方常量），装完把 bin 加入
   `PATH`（或由本模块自动 `os.add_dll_directory`）。
"""
from __future__ import annotations

import glob
import importlib.metadata as md
import os
import re
import site
import subprocess
import sysconfig
import sys
from pathlib import Path

import onnxruntime as ort

from .util import log

# ── 版本与下载链接（改版本只改这里；CLI / 构建日志 / 文档同源）────────────
CUDA_VERSION = "13.0"
CUDA_MAJOR = 13
CUDA_TOOLKIT_URL = (
    "https://developer.nvidia.com/cuda-13-0-0-download-archive"
    "?target_os=Windows&target_arch=x86_64&target_version=11&target_type=exe_local"
)
# 官方直链（2.3 GB，校验过 HTTP 200；国内会 301 到 developer.download.nvidia.cn）
CUDA_TOOLKIT_DIRECT_URL = (
    "https://developer.download.nvidia.com/compute/cuda/13.0.0/local_installers/"
    "cuda_13.0.0_windows.exe"
)
CUDNN_VERSION = "9.29.0.40"
CUDNN_URL = "https://developer.nvidia.com/cudnn-downloads"
# cuDNN 9.x for CUDA 13（zip 解压后把 bin 加入 PATH）
CUDNN_DIRECT_URL = (
    "https://developer.download.nvidia.com/compute/cudnn/redist/cudnn/"
    f"windows-x86_64/cudnn-windows-x86_64-{CUDNN_VERSION}_cuda13-archive.zip"
)
ORT_GPU_VERSION = "1.31.0"
ORT_GPU_SPEC = f"onnxruntime-gpu[cuda,cudnn]=={ORT_GPU_VERSION}"
ORT_GPU_URL = f"https://pypi.org/project/onnxruntime-gpu/{ORT_GPU_VERSION}/"
ORT_GPU_INSTALL_CMD = (
    "pip uninstall -y onnxruntime onnxruntime-gpu && "
    f'pip install "{ORT_GPU_SPEC}"'
)
TORCH_CUDA13_INDEX = "https://download.pytorch.org/whl/cu130"
TORCH_CUDA13_VERSION = "2.9.1+cu130"
TORCH_CUDA13_SPEC = (f"torch=={TORCH_CUDA13_VERSION} "
                    f"torchaudio=={TORCH_CUDA13_VERSION}")
TORCH_CUDA13_INSTALL_CMD = (
    f"pip install --index-url {TORCH_CUDA13_INDEX} "
    f"torch=={TORCH_CUDA13_VERSION} torchaudio=={TORCH_CUDA13_VERSION}"
)
NVIDIA_DRIVER_URL = "https://www.nvidia.cn/Download/index.aspx?lang=cn"
NVIDIA_DRIVER_MIN = 580

# CUDA 13 运行时库（缺任一都可能让 CUDA EP 初始化失败）。
# Windows 是 DLL，Linux 是带 soname 的 .so；macOS 无 CUDA。
_IS_WINDOWS = sys.platform == "win32"
REQUIRED_LIBS = (
    (
        "cudart64_13.dll",
        "cublas64_13.dll",
        "cublasLt64_13.dll",
        "cufft64_12.dll",
        "curand64_10.dll",
        "cudnn64_9.dll",
    )
    if _IS_WINDOWS
    else (
        "libcudart.so.13",
        "libcublas.so.13",
        "libcublasLt.so.13",
        "libcufft.so.12",
        "libcurand.so.10",
        "libcudnn.so.9",
    )
)
# 兼容旧引用名（本模块外没有消费方，保留别名避免诊断脚本失效）
REQUIRED_DLLS = REQUIRED_LIBS

_NO_WINDOW = 0x0800_0000 if sys.platform == "win32" else 0
_PRELOAD_STATE: dict = {"done": False, "notes": []}


def links() -> dict:
    """所有下载入口（CLI / 文档 / UI 共用同一组键）。"""
    return {
        "driver": NVIDIA_DRIVER_URL,
        "cuda_toolkit": CUDA_TOOLKIT_URL,
        "cuda_toolkit_direct": CUDA_TOOLKIT_DIRECT_URL,
        "cudnn": CUDNN_URL,
        "cudnn_direct": CUDNN_DIRECT_URL,
        "onnxruntime_gpu": ORT_GPU_URL,
        "torch_cu130": TORCH_CUDA13_INDEX,
    }


def packages() -> dict:
    """onnxruntime 与 onnxruntime-gpu 两个发行包的安装版本（可同时存在）。

    两个包都往 `site-packages/onnxruntime` 写文件，后装的覆盖先装的：
    同时存在时 `import onnxruntime` 到底是 CPU 还是 GPU 构建无法从包名判断，
    必须看 `onnxruntime_providers_cuda.dll` 是否真的在。
    """
    out: dict[str, str | None] = {}
    for name in ("onnxruntime", "onnxruntime-gpu"):
        try:
            out[name] = md.version(name)
        except md.PackageNotFoundError:
            out[name] = None
    return out


def provider_dll() -> str | None:
    """onnxruntime 目录里的 CUDA EP 动态库；不存在 = 装的是 CPU 包。"""
    root = Path(ort.__file__).resolve().parent
    for cand in (root / "capi" / "onnxruntime_providers_cuda.dll",
                 root / "onnxruntime_providers_cuda.dll",
                 root / "capi" / "libonnxruntime_providers_cuda.so",
                 root / "libonnxruntime_providers_cuda.so"):
        if cand.is_file():
            return str(cand)
    return None


def driver_version() -> str | None:
    """nvidia-smi 的驱动版本；无 N 卡 / 命令不可用时 None。"""
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=8, creationflags=_NO_WINDOW,
        )
        for line in (r.stdout or "").splitlines():
            line = line.strip()
            if line:
                return line
    except Exception:  # noqa: BLE001 —— 诊断函数不允许抛
        pass
    return None


def torch_build() -> dict:
    """torch 的版本与 CUDA 主版本（读 metadata，不 import torch）。

    不 import 是有意的：import torch 会加载它自带的 CUDA/cuDNN DLL，反而污染
    后续 ORT 的 DLL 解析（本模块就是用来诊断这种冲突的）。
    """
    try:
        ver = md.version("torch")
    except md.PackageNotFoundError:
        return {"version": None, "cuda": None, "major": None}
    m = re.search(r"\+cu(\d+)", ver)
    major = None
    cuda = None
    if m:
        digits = m.group(1)
        major = int(digits[:2])
        cuda = f"{digits[:2]}.{digits[2:]}" if len(digits) > 2 else digits
    return {"version": ver, "cuda": cuda, "major": major}


def python_env() -> dict:
    """当前引擎跑在哪个 Python 环境里。

    **关键陷阱**：`voice_builder.rs::resolve_python` 会优先尝试
    `runtimes/envs/pytorch-tts-py310`（IndexTTS 的 venv）。该环境的 torch 被
    官方 pyproject 钉死 `2.8.*+cu128`，不能升 cu130（torch 2.8 没有 cu130 轮子）。
    一旦用户往这个 venv 里装了 onnx/onnxruntime，引擎就会切过去，出现
    「torch cu128 + ORT CUDA 13」的同进程 DLL 冲突 —— 此时绝不能建议用户
    升级这个 venv 的 torch，否则 IndexTTS 直接坏掉。
    """
    blob = f"{sys.executable} {sys.prefix}".lower()
    return {
        "executable": sys.executable,
        "prefix": sys.prefix,
        "is_index_env": "pytorch-tts-py310" in blob,
    }


def _dll_dirs() -> list[Path]:
    """候选 DLL 目录：系统 CUDA/cuDNN → pip 的 nvidia 运行时 → torch/lib。"""
    dirs: list[Path] = []
    for env in ("CUDA_PATH", "CUDA_HOME", "CUDNN_PATH"):
        raw = os.environ.get(env)
        if not raw:
            continue
        for sub in ("bin", "lib/x64", "lib", "lib64"):
            p = Path(raw) / sub
            if p.is_dir():
                dirs.append(p)
    for pat in (r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v13.*\bin",
                r"C:\Program Files\NVIDIA\CUDNN\v9*\bin",
                "/usr/local/cuda*/lib64"):
        dirs.extend(Path(p) for p in glob.glob(pat))
    # pip install "onnxruntime-gpu[cuda,cudnn]" 把 DLL 放在 site-packages/nvidia/*/bin
    roots: list[Path] = []
    try:
        # site.getsitepackages() 在部分 Windows 安装上会返回 prefix 本身
        # （如 C://Python312），而不是 Lib\site-packages；sysconfig 更可靠。
        purelib = sysconfig.get_paths().get("purelib")
        if purelib:
            roots.append(Path(purelib))
        roots.extend(Path(p) for p in site.getsitepackages())
        user = site.getusersitepackages()
        if user:
            roots.append(Path(user))
    except Exception:  # noqa: BLE001
        pass
    for root in roots:
        nv = root / "nvidia"
        if not nv.is_dir():
            continue
        # 实测布局：nvidia/cu13/bin/x86_64/cudart64_13.dll、
        # nvidia/cudnn/bin/cudnn64_9.dll、nvidia/cufft/bin/x86_64/...
        # 只 glob */bin 会漏掉 bin/x86_64。
        for p in nv.rglob("*"):
            if p.is_dir() and p.name in ("bin", "x86_64", "lib", "lib64"):
                dirs.append(p)
    # torch 自带的 CUDA 运行时（cu130 时与 ORT 同主版本，可复用）
    try:
        torch_lib = Path(md.distribution("torch").locate_file("torch/lib"))
        if torch_lib.is_dir():
            dirs.append(torch_lib)
    except Exception:  # noqa: BLE001
        pass
    # 去重且保序
    seen: set[str] = set()
    out: list[Path] = []
    for d in dirs:
        key = str(d).lower()
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


def dll_report() -> dict:
    dirs = _dll_dirs()
    found: dict[str, str] = {}
    for name in REQUIRED_DLLS:
        for d in dirs:
            if (d / name).is_file():
                found[name] = str(d)
                break
    # torch cu12 的 cudnn64_9/curand64_10 名字与 CUDA 13 一样，但构建目标不同，
    # 不能给 ORT 13 用。单独标出来，避免「运行时库只缺 4 个」的误判。
    suspect: dict[str, str] = {}
    tb = torch_build()["major"]
    if tb not in (None, CUDA_MAJOR):
        for name, where in found.items():
            if "torch" in where.lower():
                suspect[name] = where
    return {
        "found": found,
        "missing": [n for n in REQUIRED_DLLS if n not in found],
        "suspect": suspect,
        "dirs": [str(d) for d in dirs],
    }


def preload_dlls() -> dict:
    """把 CUDA 13 运行时 DLL 预加载进进程（只做一次，可重复调用）。

    顺序：`preload_dlls()` 默认（torch/lib 优先，torch cu130 时最稳）→
    `directory=""`（pip 的 nvidia site-packages）→ 手动 `os.add_dll_directory`。
    任何一步失败都只记录，不抛 —— 后续 `probe_cuda_ep()` 会给出确定结论。
    """
    if _PRELOAD_STATE["done"]:
        return {"notes": []}
    _PRELOAD_STATE["done"] = True
    notes: list[str] = []

    # CPU 构建没有 CUDA EP，预加载只会白白把 torch 的 CUDA DLL 拉进内存
    # （~200MB，拖慢启动）——直接跳过，且不写日志（CPU 用户占多数，无需噪音）。
    if "CUDAExecutionProvider" not in set(ort.get_available_providers()):
        return {"notes": []}

    fn = getattr(ort, "preload_dlls", None)
    if fn is None:
        notes.append("当前 onnxruntime 无 preload_dlls（<1.21），跳过预加载")
    else:
        # msvc 只在 Windows 有意义；Linux/macOS 传了会 TypeError
        base = {"cuda": True, "cudnn": True}
        if sys.platform == "win32":
            base["msvc"] = True
        torch_major = torch_build()["major"]
        # torch 与 ORT 同为 CUDA 13 时，torch/lib 里的 cudart/cudnn 最稳；
        # 主版本不一致时先试 NVIDIA site-packages（CUDA 13），避免先把
        # CUDA 12 的 cudnn64_9 加载进来（同名模块一旦加载就无法替换）。
        if torch_major in (None, CUDA_MAJOR):
            order = (
                ("torch/lib", dict(base)),
                ("nvidia site-packages", {**base, "directory": ""}),
            )
        else:
            order = (
                ("nvidia site-packages", {**base, "directory": ""}),
                ("torch/lib", dict(base)),
            )
        for label, kwargs in order:
            try:
                fn(**kwargs)
                notes.append(f"preload_dlls({label}) 完成")
                break
            except Exception as e:  # noqa: BLE001
                notes.append(f"preload_dlls({label}) 失败：{type(e).__name__}: {e}")

    # 系统 CUDA Toolkit 路线：显式把 CUDA 13 的 bin 加进 DLL 搜索路径
    add = getattr(os, "add_dll_directory", None)
    if add is not None:
        for d in _dll_dirs():
            if any((d / n).is_file() for n in ("cudart64_13.dll", "libcudart.so.13")):
                try:
                    add(str(d))
                    notes.append(f"已加入 DLL 搜索路径：{d}")
                except OSError as e:
                    notes.append(f"加入 DLL 搜索路径失败（{d}）：{e}")
                break

    _PRELOAD_STATE["notes"] = notes
    return {"notes": notes}


def cuda_provider_options() -> dict:
    """CUDA EP 选项：小图不做 exhaustive autotune，8GB 卡不做大 arena 预留。"""
    return {
        "device_id": 0,
        # VITS 图很小，EXHAUSTIVE 会在每次新建会话时 autotune 数秒，收益接近 0
        "cudnn_conv_algo_search": "HEURISTIC",
        # 默认 kNextPowerOfTwo 会一次性预留大块显存；8GB 笔记本卡与训练共驻时更紧
        "arena_extend_strategy": "kSameAsRequested",
    }


def pick_providers(prefer: str = "auto") -> tuple[list, str]:
    """按 CUDA → DirectML → CoreML → CPU 选择执行提供器。

    CUDA 会带 provider options（元组形式）；`prefer="cpu"` 可强制 CPU 排障。
    注意：`get_available_providers()` 只反映**构建时**包含的 EP，不代表运行期
    真能初始化（DLL/驱动缺失会回退）。确定性结论用 `probe_cuda_ep()`。
    """
    avail = set(ort.get_available_providers())
    if prefer and prefer.lower() not in ("auto", "gpu"):
        low = prefer.lower()
        if low == "cpu":
            return ["CPUExecutionProvider"], "cpu"
        # 前端 spec 用的是短名（cuda/dml/coreml），这里统一映射到 EP 全名
        alias = {"cuda": "CUDAExecutionProvider",
                 "dml": "DmlExecutionProvider",
                 "coreml": "CoreMLExecutionProvider"}
        want = alias.get(low, prefer)
        if want in avail:
            if want == "CUDAExecutionProvider":
                return [("CUDAExecutionProvider", cuda_provider_options()),
                        "CPUExecutionProvider"], "cuda"
            return [want, "CPUExecutionProvider"], want
        # 显式指定的后端不可用要留痕（旧实现在 vits.py 里打这条 warn，
        # 收敛到 gpu.py 后不能丢）。
        log("warn", f"指定的 ORT provider {prefer} 不可用，回退 CPU"
                    f"（可用：{sorted(avail)}）")
        return ["CPUExecutionProvider"], "cpu"
    for p in ("CUDAExecutionProvider", "DmlExecutionProvider",
              "CoreMLExecutionProvider"):
        if p in avail:
            if p == "CUDAExecutionProvider":
                return [("CUDAExecutionProvider", cuda_provider_options()),
                        "CPUExecutionProvider"], "cuda"
            return [p, "CPUExecutionProvider"], p
    return ["CPUExecutionProvider"], "cpu"


def _tiny_model() -> bytes:
    """1 节点 Identity 模型：只为验证 CUDA EP 能否真正初始化。"""
    import onnx
    from onnx import TensorProto, helper

    x = helper.make_tensor_value_info("x", TensorProto.FLOAT, [1])
    y = helper.make_tensor_value_info("y", TensorProto.FLOAT, [1])
    node = helper.make_node("Identity", ["x"], ["y"])
    graph = helper.make_graph([node], "mtts_cuda_probe", [x], [y])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)])
    model.ir_version = 8
    return model.SerializeToString()


def probe_cuda_ep() -> dict:
    """真实创建一个 CUDA 会话，返回实际生效的 EP。

    这是唯一能区分「包里有 CUDA EP」与「CUDA EP 真能用」的方法：
    DLL 缺失/驱动过旧/CUDA 主版本冲突都会在这里回退 CPU 或抛错。
    """
    if "CUDAExecutionProvider" not in set(ort.get_available_providers()):
        return {"ok": False, "active": "cpu", "error": "当前 onnxruntime 构建不含 CUDA EP"}
    preload_dlls()
    so = ort.SessionOptions()
    so.log_severity_level = 3
    so.intra_op_num_threads = 1
    try:
        blob = _tiny_model()
    except Exception as e:  # noqa: BLE001 —— 缺 onnx 包时也要给出可读结论
        return {"ok": False, "active": "cpu",
                "error": f"无法构造探测模型（onnx 包缺失？）：{type(e).__name__}: {e}"}
    try:
        sess = ort.InferenceSession(
            blob, sess_options=so,
            providers=[("CUDAExecutionProvider", cuda_provider_options()),
                       "CPUExecutionProvider"],
        )
        active = (sess.get_providers() or ["CPUExecutionProvider"])[0]
        return {"ok": active == "CUDAExecutionProvider", "active": active}
    except Exception as e:  # noqa: BLE001 —— 诊断函数返回原因而不是抛
        return {"ok": False, "active": "cpu", "error": f"{type(e).__name__}: {e}"}


def _issues(diag: dict) -> list[dict]:
    """把诊断结果翻译成「问题 + 怎么修」，按严重度排序。"""
    out: list[dict] = []
    pkgs = diag["packages"]
    drv = diag["driver"]
    torch = diag["torch"]
    dlls = diag["dlls"]
    env = diag.get("python") or {}

    if env.get("is_index_env"):
        out.append({
            "level": "warn",
            "message": "引擎当前运行在 IndexTTS 的 py310 环境：该环境 torch 被官方"
                       "钉死 2.8+cu128，不能升级到 cu130（会直接破坏 IndexTTS）。",
            "fix": "让引擎改用系统 Python：设置 MTTS_PYTHON 指向已装齐依赖的解释器；"
                   "不要在这个 venv 里安装 onnx / onnxruntime-gpu。",
        })
    if not pkgs.get("onnxruntime-gpu"):
        out.append({
            "level": "error",
            "message": "未安装 onnxruntime-gpu：当前是 CPU 包，CUDA EP 不存在。",
            "fix": ORT_GPU_INSTALL_CMD,
        })
    elif pkgs.get("onnxruntime"):
        out.append({
            "level": "warn",
            "message": "onnxruntime 与 onnxruntime-gpu 同时安装：两个包写同一目录，"
                       "后装的会覆盖先装的，import 到哪个构建不确定。",
            "fix": "pip uninstall -y onnxruntime && pip install --force-reinstall "
                   f'"{ORT_GPU_SPEC}"',
        })
    if pkgs.get("onnxruntime-gpu") and not diag["provider_dll"]:
        out.append({
            "level": "error",
            "message": "onnxruntime-gpu 已安装，但目录里没有 onnxruntime_providers_cuda.dll"
                       "（很可能被 CPU 包覆盖）。",
            "fix": f'pip uninstall -y onnxruntime && pip install --force-reinstall "{ORT_GPU_SPEC}"',
        })
    if drv["version"] is None:
        out.append({
            "level": "warn",
            "message": "未检测到 NVIDIA 驱动（nvidia-smi 不可用）：CUDA 13 需要驱动 ≥580。",
            "fix": f"更新驱动：{NVIDIA_DRIVER_URL}",
        })
    elif not drv["ok"]:
        out.append({
            "level": "error",
            "message": f"驱动 {drv['version']} 低于 CUDA 13 要求的 {NVIDIA_DRIVER_MIN}。",
            "fix": f"更新驱动：{NVIDIA_DRIVER_URL}",
        })
    if torch["major"] is not None and torch["major"] != CUDA_MAJOR:
        # 在 IndexTTS 的 venv 里绝不能建议升 cu130（会破坏 2.8 钉死），
        # 正确做法是让引擎换到系统 Python。
        if env.get("is_index_env"):
            fix = ("这个 venv 不要动 torch；让引擎改用系统 Python（MTTS_PYTHON）后，"
                   "再在系统 Python 里安装 cu130")
        else:
            fix = f"{TORCH_CUDA13_INSTALL_CMD}（IndexTTS 的 py310 环境是独立进程，不受影响）"
        out.append({
            "level": "warn",
            "message": f"torch 是 cu{torch['major']} 构建，与 ORT 的 CUDA 13 主版本不一致："
                       "同进程会抢同名 cudnn64_9.dll，可能出现 CUDA EP 初始化失败或 "
                       "torch DLL 报错。",
            "fix": fix,
        })
    if dlls["missing"]:
        out.append({
            "level": "warn",
            "message": "缺少 CUDA 13 运行时库：" + "、".join(dlls["missing"]),
            "fix": f'pip install "{ORT_GPU_SPEC}"（extras 自带运行时）；'
                   f"或安装 CUDA Toolkit {CUDA_VERSION} + cuDNN {CUDNN_VERSION}",
        })
    ep = diag.get("ep_probe")
    # 只有「确实装了 GPU 包且 CUDA EP 动态库在」时才把初始化失败单列一条；
    # 否则上面「未安装 onnxruntime-gpu」已经说清，重复报错只会制造噪音。
    if (ep and not ep.get("ok") and pkgs.get("onnxruntime-gpu")
            and diag["provider_dll"]):
        out.append({
            "level": "error",
            "message": "CUDA EP 无法初始化" + (f"：{ep['error']}" if ep.get("error") else ""),
            "fix": f"先按上面几条修 DLL/驱动/torch 主版本；仍失败可退回 CPU（功能不受影响）",
        })
    return out


def diagnose(probe_ep: bool = False) -> dict:
    """完整诊断快照（probe_ep=True 时真实创建一次 CUDA 会话）。"""
    pkgs = packages()
    drv_raw = driver_version()
    drv_num = None
    if drv_raw:
        m = re.match(r"(\d+)", drv_raw)
        drv_num = int(m.group(1)) if m else None
    diag = {
        "cuda_required": CUDA_VERSION,
        "cudnn_required": f"{CUDNN_VERSION.split('.')[0]}.x",
        "onnxruntime": {"version": ort.__version__,
                        "providers": list(ort.get_available_providers())},
        "packages": pkgs,
        "provider_dll": provider_dll(),
        "driver": {"version": drv_raw,
                   "min": NVIDIA_DRIVER_MIN,
                   "ok": (drv_num is not None and drv_num >= NVIDIA_DRIVER_MIN)},
        "torch": torch_build(),
        "python": python_env(),
        "dlls": dll_report(),
        "links": links(),
        "install": {
            "onnxruntime_gpu": ORT_GPU_INSTALL_CMD,
            "torch_cu130": TORCH_CUDA13_INSTALL_CMD,
        },
        "env": {"CUDA_PATH": os.environ.get("CUDA_PATH"),
                "CUDNN_PATH": os.environ.get("CUDNN_PATH")},
    }
    if probe_ep:
        diag["ep_probe"] = probe_cuda_ep()
    diag["issues"] = _issues(diag)
    diag["ready"] = (bool(pkgs.get("onnxruntime-gpu"))
                     and bool(diag["provider_dll"])
                     and diag["driver"]["ok"]
                     and not diag["dlls"]["missing"]
                     and (diag.get("ep_probe") or {}).get("ok", True)
                     and (diag["torch"]["major"] in (None, CUDA_MAJOR)))
    return diag


def fallback_hint() -> str:
    """CUDA 回退 CPU 时写进构建日志的一句话（含具体修法与链接）。"""
    env = python_env()
    tb = torch_build()
    if env.get("is_index_env") and tb["major"] not in (None, CUDA_MAJOR):
        return ("当前引擎跑在 IndexTTS 的 py310 环境（torch 2.8+cu128，官方钉死）—— "
                "不要升级这个 venv 的 torch（会破坏 IndexTTS）。请让引擎改用系统 "
                "Python（设置 MTTS_PYTHON），并在系统 Python 里装 torch cu130 + "
                f"onnxruntime-gpu；详见 {ORT_GPU_URL}")
    diag = diagnose(probe_ep=False)
    if not diag["packages"].get("onnxruntime-gpu"):
        return (f"ORT 当前是 CPU 包 → 安装 GPU 版（CUDA {CUDA_VERSION}，需驱动 "
                f"≥{NVIDIA_DRIVER_MIN}）：{ORT_GPU_INSTALL_CMD}；"
                f"详见 {ORT_GPU_URL}")
    if diag["dlls"]["missing"]:
        return ("ORT 有 CUDA EP 但缺运行时库（" + "、".join(diag["dlls"]["missing"])
                + f"）→ pip install \"{ORT_GPU_SPEC}\" 或安装 CUDA Toolkit "
                f"{CUDA_VERSION}（{CUDA_TOOLKIT_URL}）+ cuDNN {CUDNN_VERSION}"
                f"（{CUDNN_URL}）")
    if diag["torch"]["major"] not in (None, CUDA_MAJOR):
        return (f"torch 是 cu{diag['torch']['major']}，与 ORT CUDA {CUDA_MAJOR} 主版本冲突 → "
                f"{TORCH_CUDA13_INSTALL_CMD}")
    if not diag["driver"]["ok"]:
        return (f"驱动 {diag['driver']['version'] or '未知'} 低于 CUDA 13 要求 "
                f"≥{NVIDIA_DRIVER_MIN} → {NVIDIA_DRIVER_URL}")
    return f"CUDA EP 初始化失败 → 运行 `python -m mtts_engine gpu-check` 查看详情"


def format_report(diag: dict) -> str:
    """人读版诊断报告（CLI `gpu-check` 默认输出）。"""
    # cmd.exe 默认代码页是 GBK，✅/❌ 会直接 UnicodeEncodeError；
    # 用 ASCII 标记保证 `gpu-check` 在默认终端里能完整输出。
    ok = lambda b: "[OK]" if b else "[MISS]"  # noqa: E731
    lines = [
        "== GPU 推理（ONNX Runtime · CUDA 13）==",
        f"CUDA 要求：{CUDA_VERSION} / cuDNN {CUDNN_VERSION.split('.')[0]}.x"
        f"（驱动 ≥{NVIDIA_DRIVER_MIN}）",
        f"驱动：{diag['driver']['version'] or '未检测到'} "
        f"{ok(diag['driver']['ok'])}",
        f"ORT：{diag['onnxruntime']['version']}"
        f"（onnxruntime={diag['packages'].get('onnxruntime') or '—'}，"
        f"onnxruntime-gpu={diag['packages'].get('onnxruntime-gpu') or '—'}）",
        f"CUDA EP 动态库：{'有' if diag['provider_dll'] else '无'} "
        f"{ok(bool(diag['provider_dll']))}",
        f"torch：{diag['torch']['version'] or '未安装'}"
        f"（cu{diag['torch']['major'] if diag['torch']['major'] else '—'}）",
        f"运行时库：{'齐' if not diag['dlls']['missing'] else '缺 ' + '、'.join(diag['dlls']['missing'])} "
        f"{ok(not diag['dlls']['missing'])}"
        + (f"（{'、'.join((diag['dlls'].get('suspect') or {}).keys())} 来自 torch cu12，"
           f"不能用于 CUDA 13）" if diag['dlls'].get('suspect') else ""),
    ]
    if (diag.get("python") or {}).get("is_index_env"):
        lines.append("Python：IndexTTS py310 环境（torch 2.8+cu128 钉死；引擎不应跑在这里）")
    if "ep_probe" in diag:
        ep = diag["ep_probe"]
        lines.append(f"实际 EP：{ep.get('active')} {ok(ep.get('ok'))}"
                     + (f"（{ep['error']}）" if ep.get("error") else ""))
    if diag["issues"]:
        lines.append("")
        lines.append("-- 待处理 --")
        for it in diag["issues"]:
            lines.append(f"[{it['level']}] {it['message']}")
            lines.append(f"       修复：{it['fix']}")
    else:
        lines.append("")
        lines.append("[OK] GPU 推理链路已就绪。")
    lines.append("")
    lines.append("-- 下载 / 安装 --")
    lines.append(f"CUDA Toolkit {CUDA_VERSION}：{CUDA_TOOLKIT_URL}")
    lines.append(f"  直链：{CUDA_TOOLKIT_DIRECT_URL}")
    lines.append(f"cuDNN {CUDNN_VERSION}（CUDA 13）：{CUDNN_DIRECT_URL}")
    lines.append(f"onnxruntime-gpu {ORT_GPU_VERSION}：{ORT_GPU_URL}")
    lines.append(f"  {ORT_GPU_INSTALL_CMD}")
    lines.append(f"torch cu130（引擎侧，与 ORT 同主版本）：{TORCH_CUDA13_INDEX}")
    lines.append(f"  {TORCH_CUDA13_INSTALL_CMD}")
    lines.append(f"NVIDIA 驱动：{NVIDIA_DRIVER_URL}")
    return "\n".join(lines)
