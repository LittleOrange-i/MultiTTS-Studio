//! Index 引擎运行时：uv / Python / 依赖环境的安装、检测与合成调用。
//!
//! 为什么是这套组合（实测确认过的外部事实）：
//! - IndexTTS-2.5 有官方 ONNX Runtime 发行 `index-tts-2.5-onnx`（torch-free，
//!   只依赖 numpy + onnxruntime，CPU/CUDA 均可），因此不需要在本机预装 Python；
//! - `uv` 是单文件工具，自带 python-build-standalone 发行物（`uv python install`），
//!   因此"应用自带运行时"只需下载一个 ~15MB 的 zip；
//! - ONNX 权重由应用自己的下载器拉到 `数据目录/models/index`，合成时用 `--model-dir` 指过去，
//!   不让第三方包偷偷下到全局 HF 缓存。
//!
//! 设计原则：**不做假**——每一步都是真实子进程调用，日志原样回传；
//! 权重/环境缺失时给出人话原因，不用动画糊弄。

use serde::Serialize;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use tauri::ipc::Channel;

// ============================================================
// 常量
// ============================================================

/// 引擎环境规格：**相同规格 = 共用同一个环境目录**。
///
/// 这是"环境隔离 + 按需共用"的核心：不同依赖集合各自隔离，
/// 依赖集合相同的引擎复用同一个 venv，不重复下载、不重复占空间。
/// 另外 Python 解释器（`runtimes/python`）与包缓存（`runtimes/uv-cache`）
/// 是所有环境共享的，同一份包只会真正下载一次。
pub struct EnvSpec {
    /// 环境标识（同时作为环境目录名）
    pub id: &'static str,
    /// 展示名
    pub label: &'static str,
    /// Python 版本
    pub python: &'static str,
    /// 依赖包（无官方源码仓库时直接安装这些）
    pub packages: &'static [&'static str],
    /// 官方源码仓库 zip（推理代码不在 PyPI，必须取仓库本体）
    pub source_repo: Option<&'static str>,
    /// 由应用写入源码目录的入口脚本名（把各家 API 统一成同一 CLI 形状）
    pub entry_script: Option<&'static str>,
    /// 使用该环境的引擎
    pub engines: &'static [&'static str],
    /// 判定"依赖已装好"的 CLI 入口名（仅无源码仓库时使用）
    pub cli: &'static str,
    /// **必须补装的附加依赖**（源码安装之后追加）。
    ///
    /// ## 为什么需要它（2026-11-07 实测踩坑）
    ///
    /// IndexTTS-2.5 的 `infer_v2_5.py` 在 `__init__` 里**无条件**构造
    /// `JapaneseG2PProcessor`（日语 G2P，即使只合成中文也要），而它依赖
    /// `fugashi + unidic-lite`。早期环境安装时用的旧版 pyproject 未声明这两个包，
    /// 后来上游补进了 pyproject，但"入口脚本已存在 = 依赖已装好"的判据
    /// **短路了补装步骤** —— 旧环境永远缺这两个包，一进 `IndexTTS2(...)`
    /// 就抛 ImportError（用户试听实测复现）。
    ///
    /// 因此附加依赖单独用**内容校验的标记文件**跟踪（见 [`extra_deps_ready`]），
    /// 清单变化或文件缺失都会触发重装，不再被入口脚本短路。
    pub extra_packages: &'static [&'static str],
}

/// 全部环境规格（新增引擎只需在这里加一条）
pub const ENV_SPECS: &[EnvSpec] = &[EnvSpec {
    id: "pytorch-tts-py310",
    label: "PyTorch TTS 环境（IndexTTS-2.5）",
    python: "3.10",
    packages: &[],
    // 官方实现：源码安装（推理代码在仓库里）。锁定发布 tag（比 main 分支稳定，避免上游改动导致依赖漂移）
    source_repo: Some("https://github.com/index-tts/index-tts/archive/refs/tags/v2.5.0.zip"),
    entry_script: Some("mt_synth.py"),
    engines: &["index"],
    cli: "",
    // 日语 G2P：IndexTTS-2.5 构造时无条件初始化，缺了连中文都合成不了（见字段注释）。
    // sherpa-onnx：本地 ASR（Paraformer-zh）运行时。**ASR 实际跑在引擎进程**
    // （`engine/mtts_engine/asr.py`），这里预装是为了让「引擎若使用该 venv」也能
    // 转写；同时钉 `<3`：2026-12-12 实测 2.0.3 的 from_paraformer 仍兼容，但
    // 不设上限时 `>=1.10.30` 会随上游大版本漂移（该环境已从 1.x 漂到 2.0.3）。
    extra_packages: &["fugashi>=1.2.0", "unidic-lite>=1.0.0", "sherpa-onnx>=1.10.30,<3"],
}, EnvSpec {
    id: "pytorch-tts-dots-py310",
    label: "PyTorch TTS 环境（dots.tts）",
    python: "3.10",
    packages: &[],
    // dots.tts 官方实现（推理代码在仓库 src/dots_tts，PyPI 包 dots.tts 的源码本体）。
    // 锁定最新发布 tag v0.3.1（比 main 稳定，避免上游改动导致依赖漂移）；
    // Python 要求 >=3.10,<3.13，与 3.10 venv 兼容。
    source_repo: Some("https://github.com/studio-dots-ai/dots.tts/archive/refs/tags/v0.3.1.zip"),
    entry_script: Some("mt_synth.py"),
    engines: &["dots"],
    cli: "",
    // 推理所需依赖全部在官方 pyproject 里（torch>=2.8 / transformers>=4.57 /
    // librosa / safetensors / loguru 等），`-e .` 源码安装即齐，无需附加清单。
    extra_packages: &[],
}];

/// 查找某引擎使用的环境规格
pub fn spec_for_engine(engine_id: &str) -> Option<&'static EnvSpec> {
    ENV_SPECS.iter().find(|s| s.engines.contains(&engine_id))
}

/// 按环境标识查找规格
pub fn spec_by_id(env_id: &str) -> Option<&'static EnvSpec> {
    ENV_SPECS.iter().find(|s| s.id == env_id)
}
/// PyPI 国内镜像（uv 两个环境变量都设，兼容新旧版本）
const PYPI_MIRROR: &str = "https://pypi.tuna.tsinghua.edu.cn/simple";
/// 自带 Python 下载源的国内代理（uv 用它替换 GitHub release 前缀）
const PYTHON_MIRROR: &str =
    "https://gh-proxy.org/https://github.com/astral-sh/python-build-standalone/releases/download";
/// PyTorch CUDA wheel 国内镜像（实测 0.6s 响应，wheel 齐全）。
///
/// 用 **cu128**：index-tts v2.5.0 官方 pyproject 的 `[[tool.uv.index]] pytorch-cuda`
/// 指向 `download.pytorch.org/whl/cu128`，且明确要求 `torch==2.8.*` ——
/// torch 从 2.6 起不再发布 cu121 构建，旧的 cu121 镜像里根本没有 2.8 的轮子。
///
/// **只管 IndexTTS 环境**：torch 2.8 没有 cu130 轮子，这里不能升；mtts 引擎侧的
/// 推理/微调走 CUDA 13（torch +cu130），见下方「GPU 推理（ONNX Runtime · CUDA 13）」。
const TORCH_MIRROR_ALIYUN: &str = "https://mirrors.aliyun.com/pytorch-wheels/cu128/";
/// PyTorch 官方 CUDA 索引（与官方 pyproject 一致；国内通常很慢，仅作兜底）
const TORCH_INDEX_OFFICIAL: &str = "https://download.pytorch.org/whl/cu128/";
/// torch 版本约束：跟随 index-tts v2.5.0 官方 pyproject（`torch==2.8.*`）。
///
/// **必须带 pin**：不带约束时 uv 会在 `--index-url PyPI镜像` 上找到更高版本的
/// CPU 轮子（如 2.14.1+cpu）直接安装 —— GPU 用户被静默装成 CPU 版
/// （2026-11-07 实测：4060 8GB 的机器上 venv 里是 2.14.1+cpu，试听跑 CPU）。
/// 带 pin 后，PyPI 的 2.8.0 与镜像的 2.8.0+cu128 竞争：PEP 440 规定本地版本号
/// （+cu128）大于同等公开版本号，CUDA 构建必胜。
const TORCH_PIN: &[&str] = &["torch==2.8.*", "torchaudio==2.8.*"];
/// uv 官方下载地址（Windows x86_64）
const UV_URL: &str = "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip";
/// uv 下载的国内代理（直连失败时回退）
const UV_URL_PROXY: &str =
    "https://gh-proxy.org/https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip";

// ============================================================
// GPU 推理（ONNX Runtime · CUDA 13）
// ============================================================
//
// 为什么推理走 CUDA 13、而 torch 仍是 cu128：
// - onnxruntime-gpu 自 **1.27** 起，PyPI 默认包就是 CUDA 13.0 + cuDNN 9.x 构建；
//   1.31/1.24 在 CUDA 12.6 下创建 CUDA EP 会失败并静默回退 CPU（本机实测）。
// - IndexTTS 官方 pyproject 钉死 `torch==2.8.*`，而 torch 2.8 没有 cu130 轮子；
//   它是**独立 venv / 独立进程**，继续用 cu128 不受影响（CUDA 驱动向后兼容）。
// - 但 mtts 引擎在**同一进程**里 import torch + onnxruntime，两者都带
//   `cudnn64_9.dll`，Windows 按模块基名去重 —— 主版本不一致会互相抢 DLL。
//   所以引擎侧（系统 Python）的 torch 要换 **+cu130**，与 ORT 同主版本。
//
// 版本/链接与 `engine/mtts_engine/gpu.py` 必须保持一致（两处都是单一事实来源：
// Python 给 CLI/构建日志用，Rust 给设置页用；改版本时一起改）。
pub const CUDA_TOOLKIT_VERSION: &str = "13.0";
pub const CUDA_TOOLKIT_URL: &str = "https://developer.nvidia.com/cuda-13-0-0-download-archive?target_os=Windows&target_arch=x86_64&target_version=11&target_type=exe_local";
/// 官方直链（2.3 GB，已校验 HTTP 200；国内 301 到 developer.download.nvidia.cn）
pub const CUDA_TOOLKIT_DIRECT_URL: &str = "https://developer.download.nvidia.com/compute/cuda/13.0.0/local_installers/cuda_13.0.0_windows.exe";
pub const CUDNN_VERSION: &str = "9.29.0.40";
pub const CUDNN_URL: &str = "https://developer.nvidia.com/cudnn-downloads";
/// cuDNN 9.x for CUDA 13（zip，解压后把 bin 加入 PATH）
pub const CUDNN_DIRECT_URL: &str = "https://developer.download.nvidia.com/compute/cudnn/redist/cudnn/windows-x86_64/cudnn-windows-x86_64-9.29.0.40_cuda13-archive.zip";
pub const ORT_GPU_VERSION: &str = "1.31.0";
/// extras 会拉 nvidia-cuda-runtime~=13.0 / nvidia-cudnn-cu13~=9.0（Windows 有轮子）
pub const ORT_GPU_SPEC: &str = "onnxruntime-gpu[cuda,cudnn]==1.31.0";
pub const ORT_GPU_URL: &str = "https://pypi.org/project/onnxruntime-gpu/1.31.0/";
pub const ORT_GPU_INSTALL_CMD: &str =
    "pip uninstall -y onnxruntime onnxruntime-gpu && pip install \"onnxruntime-gpu[cuda,cudnn]==1.31.0\"";
pub const TORCH_CUDA13_INDEX: &str = "https://download.pytorch.org/whl/cu130";
pub const TORCH_CUDA13_SPEC: &str = "torch==2.9.1+cu130 torchaudio==2.9.1+cu130";
pub const TORCH_CUDA13_INSTALL_CMD: &str =
    "pip install --index-url https://download.pytorch.org/whl/cu130 \
     torch==2.9.1+cu130 torchaudio==2.9.1+cu130";
/// CUDA 13.x 要求驱动 >= 580
pub const NVIDIA_DRIVER_MIN: u32 = 580;
pub const NVIDIA_DRIVER_URL: &str = "https://www.nvidia.cn/Download/index.aspx?lang=cn";

// ============================================================
// 目录与可执行文件路径
// ============================================================

/// 运行时根目录：`数据目录/runtimes`
pub fn runtimes_root() -> PathBuf {
    crate::assets::app_data_dir().join("runtimes")
}

/// 自带可执行文件目录：`runtimes/bin`
fn bin_dir() -> PathBuf {
    runtimes_root().join("bin")
}

/// uv 可执行文件
pub fn uv_exe() -> PathBuf {
    bin_dir().join(if cfg!(windows) { "uv.exe" } else { "uv" })
}

/// uv 托管的 Python 安装目录
fn python_dir() -> PathBuf {
    runtimes_root().join("python")
}

/// uv 缓存目录
fn uv_cache_dir() -> PathBuf {
    runtimes_root().join("uv-cache")
}

/// 全部引擎环境的根目录：`runtimes/envs`
pub fn envs_root() -> PathBuf {
    runtimes_root().join("envs")
}

/// 某个环境规格的固有目录：`runtimes/envs/<env-id>`
pub fn env_dir(spec: &EnvSpec) -> PathBuf {
    envs_root().join(spec.id)
}

/// 环境里的 python 解释器
fn env_python(spec: &EnvSpec) -> PathBuf {
    if cfg!(windows) {
        env_dir(spec).join("Scripts").join("python.exe")
    } else {
        env_dir(spec).join("bin").join("python")
    }
}

/// 环境里的 CLI 入口
fn env_cli(spec: &EnvSpec) -> PathBuf {
    if cfg!(windows) {
        env_dir(spec).join("Scripts").join(format!("{}.exe", spec.cli))
    } else {
        env_dir(spec).join("bin").join(spec.cli)
    }
}

/// 官方源码仓库的解压目录：`runtimes/src/<env-id>`
pub fn src_dir(spec: &EnvSpec) -> PathBuf {
    runtimes_root().join("src").join(spec.id)
}

/// 环境入口脚本的绝对路径（有源码仓库时以脚本存在作为"就绪"判据）
fn entry_script_path(spec: &EnvSpec) -> Option<PathBuf> {
    spec.entry_script.map(|name| src_dir(spec).join(name))
}

/// 合成产物目录：`数据目录/outputs`
pub fn outputs_dir() -> PathBuf {
    crate::assets::app_data_dir().join("outputs")
}

// ============================================================
// 对外结构（供 IPC / 前端）
// ============================================================

/// 某引擎的运行时状态（全部来自真实文件检测）
#[derive(Debug, Clone, Serialize)]
pub struct EngineEnvStatus {
    /// 引擎标识
    pub engine_id: String,
    /// 是否已就绪（可开始合成）
    pub ready: bool,
    /// uv 是否已安装
    pub uv_ready: bool,
    /// 自带 Python 是否已装
    pub python_ready: bool,
    /// 引擎虚拟环境是否已建
    pub venv_ready: bool,
    /// 推理依赖是否已装（CLI 入口存在即视为装好）
    pub deps_ready: bool,
    /// 模型权重是否可用（ONNX 图，复用 assets 的检测）
    pub weights_ready: bool,
    /// 使用的环境标识（未配置环境的引擎为 None）
    pub env_id: Option<String>,
    /// 环境展示名
    pub env_label: Option<String>,
    /// 环境目录（便于用户排查/清理）
    pub env_dir: String,
    /// 运行时根目录
    pub runtime_dir: String,
    /// 权重目录
    pub weights_dir: String,
    /// 环境里实际安装的 PyTorch 构建（CPU/GPU 与版本）；环境未建或 torch 未装时为 None
    pub torch: Option<TorchBuild>,
    /// 人话状态说明
    pub note: String,
}

/// GPU 推理（ONNX Runtime · CUDA 13）的下载入口。
#[derive(Debug, Clone, Serialize)]
pub struct GpuAccelLinks {
    pub driver: String,
    pub cuda_toolkit: String,
    pub cuda_toolkit_direct: String,
    pub cudnn: String,
    pub cudnn_direct: String,
    pub onnxruntime_gpu: String,
    pub torch_cu130: String,
}

/// GPU 推理加速引导（设置页「GPU 加速」卡片）。
///
/// 只描述**怎么装**，不假装已装：ORT 是否真的启用 CUDA EP 由引擎侧
/// `python -m mtts_engine gpu-check` 实测（available ≠ usable）。
#[derive(Debug, Clone, Serialize)]
pub struct GpuAccelGuide {
    pub cuda_version: String,
    pub cudnn_version: String,
    pub ort_gpu_version: String,
    pub ort_gpu_spec: String,
    pub torch_cu130_spec: String,
    pub driver_min: u32,
    /// nvidia-smi 实测驱动版本；无 N 卡 / 不可用时 None
    pub driver_version: Option<String>,
    pub driver_ok: bool,
    pub has_nvidia: bool,
    pub links: GpuAccelLinks,
    /// 按顺序执行的安装步骤（命令 + 验证）
    pub steps: Vec<String>,
    /// 需要用户知道的边界与坑
    pub notes: Vec<String>,
}

/// 生成本机 GPU 加速引导（版本、驱动实测、下载链接、安装步骤）。
pub fn gpu_accel_guide() -> GpuAccelGuide {
    let has_nvidia = has_nvidia_gpu_cached();
    let driver_version = crate::hardware::nvidia_driver_version();
    let driver_major = driver_version
        .as_deref()
        .and_then(|v| v.split('.').next())
        .and_then(|s| s.parse::<u32>().ok());
    let driver_ok = driver_major.is_some_and(|m| m >= NVIDIA_DRIVER_MIN);

    let steps = vec![
        format!(
            "安装 GPU 版 ONNX Runtime（CUDA {CUDA_TOOLKIT_VERSION}）：{ORT_GPU_INSTALL_CMD}"
        ),
        format!(
            "把引擎侧 torch 统一到 cu130（同进程 DLL 不打架）：{TORCH_CUDA13_INSTALL_CMD}"
        ),
        "验证：python -m mtts_engine gpu-check（会真实创建一个 CUDA 会话）".to_string(),
    ];
    let notes = vec![
        "不装系统 CUDA Toolkit 也可以：onnxruntime-gpu 的 [cuda,cudnn] extras 自带 \
         CUDA 13 运行时（Windows x64 有轮子）。需要完整工具链/调试时再装 Toolkit。"
            .to_string(),
        "IndexTTS 的 py310 环境是独立进程，继续用 cu128（官方 pyproject 钉死），\
         不需要升 cu130；CUDA 驱动向后兼容。"
            .to_string(),
        format!(
            "CUDA 13 要求 NVIDIA 驱动 ≥ {NVIDIA_DRIVER_MIN}；本机：{}",
            match (&driver_version, driver_ok) {
                (Some(v), true) => format!("{v}（满足）"),
                (Some(v), false) => format!("{v}（低于要求，请先更新驱动）"),
                (None, _) => "未检测到（nvidia-smi 不可用）".to_string(),
            }
        ),
        "CPU 包与 GPU 包会写同一个 onnxruntime 目录，必须二选一；装好 GPU 版后\
         不要再跑 `pip install -r engine/requirements.txt`（里面的 onnxruntime \
         会覆盖 GPU 包），补装依赖请单独 pip install。"
            .to_string(),
        "IndexTTS 必须用 py310 venv 跑：系统 Python 的 torchaudio ≥2.9 会走 TorchCodec，\
         缺 DLL 时每句合成失败（sources.py 已有同样注释）。不要把 venv 删掉让它回退系统 Python。"
            .to_string(),
        "Windows PowerShell 5.1 不支持 `&&`：安装命令请分两条执行（先 `pip uninstall` \
         再 `pip install`）；cmd 或 PowerShell 7 可直接整条粘贴。"
            .to_string(),
        "引擎默认使用系统 Python（3.12）；自定义解释器用 MTTS_PYTHON，但不要指向 \
         IndexTTS 的 py310 venv（torch 2.8+cu128 与 CUDA 13 会抢 cudnn64_9.dll）。"
            .to_string(),
        "是否已启用 CUDA EP 以 `python -m mtts_engine gpu-check` 或构建日志里的 \
         `ORT=CUDAExecutionProvider` 为准；本卡片只负责版本与安装引导。"
            .to_string(),
    ];

    GpuAccelGuide {
        cuda_version: CUDA_TOOLKIT_VERSION.to_string(),
        cudnn_version: CUDNN_VERSION.to_string(),
        ort_gpu_version: ORT_GPU_VERSION.to_string(),
        ort_gpu_spec: ORT_GPU_SPEC.to_string(),
        torch_cu130_spec: TORCH_CUDA13_SPEC.to_string(),
        driver_min: NVIDIA_DRIVER_MIN,
        driver_version,
        driver_ok,
        has_nvidia,
        links: GpuAccelLinks {
            driver: NVIDIA_DRIVER_URL.to_string(),
            cuda_toolkit: CUDA_TOOLKIT_URL.to_string(),
            cuda_toolkit_direct: CUDA_TOOLKIT_DIRECT_URL.to_string(),
            cudnn: CUDNN_URL.to_string(),
            cudnn_direct: CUDNN_DIRECT_URL.to_string(),
            onnxruntime_gpu: ORT_GPU_URL.to_string(),
            torch_cu130: TORCH_CUDA13_INDEX.to_string(),
        },
        steps,
        notes,
    }
}

/// 单个环境的信息（供 UI 展示"谁在共用这个环境"）
#[derive(Debug, Clone, Serialize)]
pub struct EngineEnvInfo {
    pub id: String,
    pub label: String,
    pub python: String,
    pub packages: Vec<String>,
    /// 官方源码仓库（源码安装路线的环境才有）
    pub source_repo: Option<String>,
    /// 使用该环境的引擎（共用者）
    pub engines: Vec<String>,
    pub path: String,
    pub ready: bool,
    pub size_mb: Option<u64>,
    /// 环境里实际安装的 PyTorch 构建（CPU/GPU 与版本）；无法判定时为 None
    pub torch: Option<TorchBuild>,
}

/// 环境里实际安装的 PyTorch 构建信息
#[derive(Debug, Clone, Serialize)]
pub struct TorchBuild {
    /// 例如 "2.14.1+cpu" / "2.8.0+cu128"
    pub version: String,
    /// CUDA 构建的目标版本（如 "12.8"）；CPU 构建为 None
    pub cuda: Option<String>,
}

/// 解析某环境实际安装的 PyTorch 构建（CPU/GPU、版本号）。
///
/// 只读 `<env>/Lib/site-packages/torch/version.py` 这个纯文本文件
/// （`__version__ = "2.14.1+cpu"`、`cuda = None`）—— 比 `import torch`
/// 快几个数量级，也符合 status() "纯文件检测，不联网、不 spawn" 的约定。
/// 文件缺失或解析不出版本（torch 未安装）返回 None。
fn detect_torch_build(env: &Path) -> Option<TorchBuild> {
    let site_packages = if cfg!(windows) {
        env.join("Lib").join("site-packages")
    } else {
        // unix 布局：lib/python3.X/site-packages —— 取第一个 python3.* 目录
        let lib = env.join("lib");
        let mut found = None;
        if let Ok(entries) = std::fs::read_dir(&lib) {
            for entry in entries.flatten() {
                let name = entry.file_name();
                let name = name.to_string_lossy();
                if name.starts_with("python3") {
                    found = Some(entry.path().join("site-packages"));
                    break;
                }
            }
        }
        found?
    };
    let text = std::fs::read_to_string(site_packages.join("torch").join("version.py")).ok()?;
    detect_torch_build_text(&text)
}

/// 从 torch/version.py 的文本内容解析构建信息（[`detect_torch_build`] 的纯函数部分）。
fn detect_torch_build_text(text: &str) -> Option<TorchBuild> {
    let version = py_assign_string(text, "__version__")?;
    // `cuda = None` → CPU 构建；`cuda = "12.8"` → CUDA 构建
    let cuda = py_assign_string(text, "cuda");
    Some(TorchBuild { version, cuda })
}

/// 从 Python 赋值行里取字符串字面量：`key = "value"` → Some("value")；
/// 值是 None / 数字 / 表达式时返回 None。
///
/// 兼容真实 torch/version.py 的两种细节：**单引号**字符串，以及
/// **带类型注解**的赋值（`cuda: Optional[str] = "12.8"`）——注解段不含 `=`，
/// 取第一个 `=` 之后的内容即值。
fn py_assign_string(text: &str, key: &str) -> Option<String> {
    for line in text.lines() {
        let line = line.trim();
        let Some(rest) = line.strip_prefix(key) else {
            continue;
        };
        // key 必须完整匹配（后面只允许空格 / 注解冒号 / 赋值号），排除 `cuda_x` 误配
        if !rest.starts_with([' ', '\t', ':', '=']) {
            continue;
        }
        let Some(eq) = rest.find('=') else {
            continue;
        };
        let value = rest[eq + 1..].trim();
        if let Some(quoted) = value.strip_prefix('"') {
            return quoted.split('"').next().map(|s| s.to_string());
        }
        if let Some(quoted) = value.strip_prefix('\'') {
            return quoted.split('\'').next().map(|s| s.to_string());
        }
    }
    None
}

/// 安装进度事件（Channel 推送，字段名即前端 TS 字段名）
#[derive(Debug, Clone, Serialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum RuntimeEvent {
    /// 进入某个阶段
    Stage { stage: String, message: String },
    /// 下载字节进度。
    ///
    /// 两个来源，用 `source` 区分（前端据此决定阶段文案）：
    /// - `"uv"`   —— uv **自身组件**的下载（`content_length` 精确值，逐块推送）；
    /// - `"deps"` —— **依赖包**下载（由 [`DownloadTally`] 从 uv 的
    ///   `Downloading X (N)` / `Downloaded X` 行还原）。
    ///
    /// 为什么必须区分：两者时间上**相邻但语义不同**。若不区分，
    /// 前端只能笼统写"正在下载…"，或在依赖下载时错误地显示"正在下载 uv 组件"
    /// （此前 store 里的文案逻辑就是后者，属真实缺陷）。
    ///
    /// `total` 是"**已播报体积的项**之和" —— uv 并行下载且部分包（源码构建）
    /// 不报体积，因此该值会随日志推进而变大；`downloaded` 已做**单调化**处理，
    /// 保证 UI 进度条不回退。故**应直接使用 `percent`**，不要用
    /// `downloaded / total` 重算（会在 total 突变时产生回退）。
    /// 字段名即前端 TS 字段名，勿改。
    Progress {
        downloaded: u64,
        total: u64,
        percent: f32,
        /// 进度来源：`"uv"`（组件）或 `"deps"`（依赖包）
        source: &'static str,
    },
    /// 子进程输出的一行日志（pip/uv 原样回传）
    Log { line: String },
    /// 结束
    Done { ok: bool, message: String },
}

/// 合成结果
#[derive(Debug, Clone, Serialize)]
pub struct SynthResult {
    /// 生成的 wav 路径
    pub out_path: String,
    /// 耗时（毫秒）
    pub elapsed_ms: u64,
}

/// 合成进度事件
#[derive(Debug, Clone, Serialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum SynthEvent {
    /// 子进程输出的一行
    Log { line: String },
    /// 推理步数进度（0-100，来自 stderr 的 tqdm 进度条帧 —— 真实步数，非估算）。
    /// tqdm 帧每 ~100ms 重绘一次，**不**作为 Log 事件转发（会刷爆日志框），
    /// 落盘日志仍保留完整帧。
    Progress { percent: f32 },
    /// 完成
    Done { out_path: String, elapsed_ms: u64 },
}

/// 识别 tqdm 进度条帧并提取百分比（如 `  40%|████  | 10/25 [00:01<00:02, 6.65it/s]`）。
/// 非 tqdm 行返回 None。
fn tqdm_percent(line: &str) -> Option<f32> {
    let t = line.trim_start();
    let digits_end = t.find(|c: char| !c.is_ascii_digit())?;
    if digits_end == 0 || digits_end > 3 {
        return None;
    }
    if !t[digits_end..].starts_with("%|") {
        return None;
    }
    t[..digits_end].parse().ok()
}

/// 安装任务表（同时只允许一个安装任务）
#[derive(Default)]
pub struct RuntimeTasks(pub Mutex<Option<Arc<AtomicBool>>>);

// ============================================================
// 状态检测
// ============================================================

/// 目录是否存在且非空
fn dir_has_content(path: &Path) -> bool {
    std::fs::read_dir(path)
        .map(|mut it| it.next().is_some())
        .unwrap_or(false)
}

/// 自带 Python 是否已安装（uv 会把 cpython-3.10.x-* 放在该目录下）
fn python_ready() -> bool {
    dir_has_content(&python_dir())
}

/// uv 是否已安装
fn uv_ready() -> bool {
    uv_exe().is_file()
}

/// 引擎虚拟环境是否已建
fn venv_ready(spec: &EnvSpec) -> bool {
    env_python(spec).is_file()
}

/// 附加依赖的就绪标记文件（内容 = 当前清单；清单变了会触发重装）
fn extra_deps_marker(spec: &EnvSpec) -> PathBuf {
    env_dir(spec).join(".mtts_extra_deps.txt")
}

/// 附加依赖是否已装：标记存在且内容与当前清单一致。
///
/// 刻意**不看入口脚本** —— 旧环境曾因"入口脚本已存在 = 依赖已装好"的判据
/// 短路了补装步骤，缺 fugashi/unidic-lite 导致 IndexTTS 一构造就 ImportError
/// （2026-11-07 用户试听实测复现）。
fn extra_deps_ready(spec: &EnvSpec) -> bool {
    if spec.extra_packages.is_empty() {
        return true;
    }
    let want = spec.extra_packages.join("\n");
    std::fs::read_to_string(extra_deps_marker(spec))
        .map(|s| s.trim_end() == want)
        .unwrap_or(false)
}

fn write_extra_deps_marker(spec: &EnvSpec) -> Result<(), String> {
    if spec.extra_packages.is_empty() {
        return Ok(());
    }
    std::fs::write(extra_deps_marker(spec), spec.extra_packages.join("\n"))
        .map_err(|e| format!("写入附加依赖标记失败：{e}"))
}

/// 补装附加依赖（幂等：标记与清单一致时跳过）。
fn install_extra_packages(
    spec: &EnvSpec,
    cancel: &AtomicBool,
    on_event: &Channel<RuntimeEvent>,
) -> Result<(), String> {
    if spec.extra_packages.is_empty() || extra_deps_ready(spec) {
        return Ok(());
    }
    let _ = on_event.send(RuntimeEvent::Stage {
        stage: "deps".into(),
        message: format!(
            "正在补装附加依赖（{}）…",
            spec.extra_packages.join(" + ")
        ),
    });
    let python_arg = env_python(spec).to_string_lossy().to_string();
    let mut args: Vec<&str> = vec!["pip", "install", "--python", &python_arg];
    args.extend_from_slice(spec.extra_packages);
    run_uv(&args, cancel, on_event)?;
    write_extra_deps_marker(spec)
}

/// 推理依赖是否已装：
/// - 有源码仓库的环境：以"入口脚本已生成"为判据（脚本在依赖装完后写入）；
/// - 其余环境：以 CLI 入口存在为判据；
/// - **且**附加依赖清单已补齐（见 [`extra_deps_ready`]，旧环境会因缺附加包而回到未就绪，
///   点「补齐 / 重新安装」即可增量补装，已装的包不会重复下载）。
fn deps_ready(spec: &EnvSpec) -> bool {
    let entry = match entry_script_path(spec) {
        Some(path) => path.is_file(),
        None => env_cli(spec).is_file(),
    };
    entry && extra_deps_ready(spec)
}

/// 组装某引擎的运行时状态（纯文件检测，不联网）
pub fn status(engine_id: &str) -> EngineEnvStatus {
    let uv = uv_ready();
    let py = python_ready();

    // 尚未接入推理链路的引擎：如实说明，不假装就绪
    let Some(spec) = spec_for_engine(engine_id) else {
        let (weights_marked, weights_path, _) = crate::assets::detect_weights(engine_id);
        // 与 `assets::detect_engine` 共用**同一函数**，避免两层口径漂移：
        // 只有走 ONNX 推理的引擎才额外要求 .onnx 图。
        let weights = crate::assets::inference_weights_ready(engine_id);
        return EngineEnvStatus {
            engine_id: engine_id.to_string(),
            // 「推理链路未接入」所以整体不就绪，但**这不代表权重没装** ——
            // 下面各分量字段仍如实反映真实检测结果（见 note 的措辞）。
            ready: false,
            uv_ready: uv,
            python_ready: py,
            venv_ready: false,
            deps_ready: false,
            // ⚠️ 此前这里硬编码 `false`，是个确凿的缺陷（用户报告：
            // 设置页显示"权重已就绪 783.0MB"，向导却显示"权重未就绪"）。
            //
            // 根因：`assets::detect_engine`（设置页读）与 `runtime::status`
            // （向导读）**对同一个事实给出了矛盾结论** —— 前者真实检测，
            // 后者写死 false。同一个词"权重已就绪"在两级出现两种答案，
            // 用户无法判断哪个是真的。
            //
            // 现改为报告**真实检测值**：权重装了就是 `true`，
            // "能不能推理"由 `ready`（整体）表达，不再混淆。
            weights_ready: weights,
            env_id: None,
            env_label: None,
            env_dir: String::new(),
            runtime_dir: runtimes_root().to_string_lossy().to_string(),
            weights_dir: weights_path.unwrap_or_else(|| {
                crate::assets::weights_dir(engine_id).to_string_lossy().to_string()
            }),
            torch: None,
            // 文案分层：先说自己知不知道权重的情况，再说缺什么
            note: match (weights, weights_marked) {
                // 权重齐（含 ONNX 图），缺的是运行环境
                (true, _) => {
                    "模型权重已就绪；该引擎的推理运行环境尚未接入（离线包制作不受影响）"
                        .to_string()
                }
                // 有完成标记但目录里没 .onnx
                (false, true) => {
                    "权重目录里没有 ONNX 图（可能下成了 PyTorch 权重），需重新下载 ONNX 权重"
                        .to_string()
                }
                // 真没下
                (false, false) => "该引擎的权重尚未下载；推理链路也尚未接入".to_string(),
            },
        };
    };

    let venv = venv_ready(spec);
    let deps = deps_ready(spec);
    let (weights_marked, weights_path, _) = crate::assets::detect_weights(engine_id);
    // 统一口径：ONNX 引擎要真有 .onnx 图，PyTorch 引擎只需完成标记
    let weights = crate::assets::inference_weights_ready(engine_id);
    let weights_dir = crate::assets::weights_dir(engine_id);
    let env_path = env_dir(spec);

    let note = if !uv {
        "尚未安装运行时（需要先下载 uv 组件，约 15MB）".to_string()
    } else if !py {
        format!("已装 uv，尚未下载自带的 Python {} 环境", spec.python)
    } else if !venv {
        format!("Python 已就绪，尚未创建「{}」", spec.label)
    } else if !deps {
        // 依赖清单可能为空（如 IndexTTS 走 `-e .` 从官方源码装依赖，没有显式包列表）——
        // 此时**不能**直接 join，否则会输出「尚未安装推理依赖（）」这种空括号
        // （用户报告的文案问题）。改为如实说明"依赖来自官方源码安装"。
        if spec.packages.is_empty() {
            format!(
                "「{}」已创建，尚未安装推理依赖（将从官方源码仓库安装）",
                spec.label
            )
        } else {
            format!(
                "「{}」已创建，尚未安装推理依赖（{}）",
                spec.label,
                spec.packages.join(" + ")
            )
        }
    } else if !weights_marked {
        "运行时就绪；还缺模型权重（到「引擎中心」下载 ONNX 权重）".to_string()
    } else if !weights {
        // 只有走 ONNX 的引擎会走到这里；PyTorch 权重引擎不应被要求有 .onnx 图
        "运行时就绪；但权重不可用（ONNX 引擎需要目录里真有 .onnx 图），请重新下载权重"
            .to_string()
    } else if !torch_ready(spec) && has_nvidia_gpu_cached() {
        // 2026-11-07 实测：旧版安装器把 GPU 机器静默装成了 CPU 版 torch
        // （无版本 pin，PyPI 高版本 CPU 轮子胜出）。合成能用但慢数倍，
        // 这里如实提示，一键修复走「安装 / 补齐」（torch 对齐已独立于依赖清单）。
        "运行时就绪；但 PyTorch 未按 GPU 规格安装（旧版安装器可能装成了 CPU 版），推理明显偏慢 —— 点「安装 / 补齐」换成 GPU 版（约 3.2GB）".to_string()
    } else {
        "引擎已就绪，可以开始合成试听".to_string()
    };

    // 权重已就绪但运行环境没装齐时，文案必须明确权重状态：
    // 否则用户看到「尚未创建环境」会误以为权重也要重新下载
    // （回归测试 note_mentions_weights_when_weights_are_ready）。
    // 「缺权重」自身的分支已说明权重情况，不会命中这里的追加条件。
    let note = if weights && !(uv && py && venv && deps) {
        format!("{note}；模型权重已就绪，装好运行环境即可使用")
    } else {
        note
    };

    let torch = venv.then(|| detect_torch_build(&env_path)).flatten();
    EngineEnvStatus {
        engine_id: engine_id.to_string(),
        ready: uv && py && venv && deps && weights,
        uv_ready: uv,
        python_ready: py,
        venv_ready: venv,
        deps_ready: deps,
        weights_ready: weights,
        env_id: Some(spec.id.to_string()),
        env_label: Some(spec.label.to_string()),
        env_dir: env_path.to_string_lossy().to_string(),
        runtime_dir: runtimes_root().to_string_lossy().to_string(),
        weights_dir: weights_path.unwrap_or_else(|| weights_dir.to_string_lossy().to_string()),
        torch,
        note,
    }
}

/// 列出全部环境（供 UI 展示隔离/共用情况与占用空间）
pub fn list_envs() -> Vec<EngineEnvInfo> {
    ENV_SPECS
        .iter()
        .map(|spec| {
            let path = env_dir(spec);
            let torch = detect_torch_build(&path);
            EngineEnvInfo {
                id: spec.id.to_string(),
                label: spec.label.to_string(),
                python: spec.python.to_string(),
                packages: spec.packages.iter().map(|s| s.to_string()).collect(),
                source_repo: spec.source_repo.map(|s| s.to_string()),
                engines: spec.engines.iter().map(|s| s.to_string()).collect(),
                ready: venv_ready(spec) && deps_ready(spec),
                size_mb: crate::assets::dir_size_mb(&path, 3),
                path: path.to_string_lossy().to_string(),
                torch,
            }
        })
        .collect()
}

/// 清理孤儿运行时目录：不再属于任何环境规格的遗留。
///
/// ## 为什么需要它（2026-11-07 用户要求"清除重复的环境"）
///
/// 实测设备上留着退役 ONNX 路线的 `envs/onnx-tts-py310`（803MB）：环境清单
/// （[`list_envs`]）只按 ENV_SPECS 展示，这种孤儿目录在 UI 里**不可见也不可删**，
/// 却一直占着磁盘。这里按两条规则清理：
/// - `envs/` 下名字不在规格内、但带 `pyvenv.cfg`（应用自建 venv 的标志）的目录；
/// - `src/` 下名字不在规格内的源码目录。
///
/// 不碰权重、模型、材质等任何其它数据。
pub fn cleanup_orphan_envs() -> Vec<String> {
    let spec_ids: Vec<&str> = ENV_SPECS.iter().map(|s| s.id).collect();
    let mut removed = Vec::new();
    let roots = [
        (envs_root(), "envs"),
        (runtimes_root().join("src"), "src"),
    ];
    for (root, label) in roots {
        let Ok(entries) = std::fs::read_dir(&root) else {
            continue;
        };
        for entry in entries.flatten() {
            let path = entry.path();
            let Some(name) = path.file_name().and_then(|n| n.to_str()) else {
                continue;
            };
            if spec_ids.contains(&name) || !path.is_dir() {
                continue;
            }
            // envs 下只动应用自建的 venv（带 pyvenv.cfg），防误删其它数据；
            // src 下的目录本来只会由应用创建，直接按名字判断
            if label == "envs" && !path.join("pyvenv.cfg").is_file() {
                continue;
            }
            match std::fs::remove_dir_all(&path) {
                Ok(()) => removed.push(format!("{label}/{name}")),
                Err(e) => eprintln!("清理孤儿环境 {label}/{name} 失败：{e}"),
            }
        }
    }
    removed
}

/// 删除某个环境目录（释放空间）；引擎会回到"未就绪"，需要时重新安装即可。
pub fn remove_env(env_id: &str) -> Result<(), String> {
    let spec = spec_by_id(env_id).ok_or_else(|| format!("未知环境：{env_id}"))?;
    let dir = env_dir(spec);
    if !dir.exists() {
        return Ok(());
    }
    std::fs::remove_dir_all(&dir).map_err(|e| format!("删除环境失败：{e}"))
}

/// 把早期版本建在 `runtimes/<engine_id>` 的环境迁移到规范位置，避免重复下载。
/// 迁移后若环境不可用（venv 内可能记录了绝对路径），删掉让后续流程重建。
fn migrate_legacy_env(engine_id: &str, spec: &EnvSpec) {
    let legacy = runtimes_root().join(engine_id);
    let target = env_dir(spec);
    if !legacy.is_dir() || target.exists() {
        return;
    }
    if std::fs::create_dir_all(envs_root()).is_err() {
        return;
    }
    if std::fs::rename(&legacy, &target).is_err() {
        return;
    }
    if !venv_ready(spec) || !deps_ready(spec) {
        let _ = std::fs::remove_dir_all(&target);
    }
}

// ============================================================
// uv 下载与解压
// ============================================================

/// 构造带代理的 HTTP 客户端（代理来自设置/环境变量/系统代理）
fn http_client() -> Result<reqwest::Client, String> {
    let mut builder = reqwest::Client::builder()
        .user_agent("MultiTTS-Studio/0.1 (Tauri desktop)")
        .connect_timeout(std::time::Duration::from_secs(30));
    if let Some(proxy) = crate::settings::resolve_proxy() {
        builder = builder.proxy(
            reqwest::Proxy::all(&proxy).map_err(|e| format!("代理地址无效（{proxy}）：{e}"))?,
        );
    }
    builder
        .build()
        .map_err(|e| format!("初始化下载客户端失败：{e}"))
}

/// 流式下载单个 URL 到文件（带字节进度与取消）
async fn fetch_to_file(
    client: &reqwest::Client,
    url: &str,
    dest: &Path,
    cancel: &AtomicBool,
    on_event: &Channel<RuntimeEvent>,
) -> Result<u64, String> {
    use tokio::io::AsyncWriteExt;

    let mut resp = client
        .get(url)
        .send()
        .await
        .map_err(|e| format!("请求失败：{e}"))?;
    if !resp.status().is_success() {
        return Err(format!("HTTP {}", resp.status().as_u16()));
    }

    let total = resp.content_length().unwrap_or(0);
    let mut out = tokio::fs::File::create(dest)
        .await
        .map_err(|e| format!("创建文件失败：{e}"))?;
    let mut done: u64 = 0;
    loop {
        if cancel.load(Ordering::Relaxed) {
            drop(out);
            let _ = std::fs::remove_file(dest);
            return Err("已取消".into());
        }
        let chunk = resp.chunk().await.map_err(|e| format!("传输中断：{e}"))?;
        let Some(data) = chunk else { break };
        out.write_all(&data)
            .await
            .map_err(|e| format!("写入失败：{e}"))?;
        done += data.len() as u64;
        let percent = if total > 0 {
            (done as f64 / total as f64 * 100.0) as f32
        } else {
            0.0
        };
        let _ = on_event.send(RuntimeEvent::Progress {
            downloaded: done,
            total,
            percent,
            source: "uv",
        });
    }
    out.flush().await.map_err(|e| format!("刷盘失败：{e}"))?;
    Ok(done)
}

/// 下载官方源码仓库 zip（直连失败自动走 gh-proxy 代理）
async fn download_repo_zip(
    spec: &EnvSpec,
    cancel: &AtomicBool,
    on_event: &Channel<RuntimeEvent>,
) -> Result<PathBuf, String> {
    let Some(url) = spec.source_repo else {
        return Err("该环境没有配置源码仓库".into());
    };
    let client = http_client()?;

    let dest = runtimes_root().join(format!("{}-src.zip", spec.id));
    if let Some(parent) = dest.parent() {
        std::fs::create_dir_all(parent).map_err(|e| format!("创建运行时目录失败：{e}"))?;
    }

    let proxied = format!("https://gh-proxy.org/{url}");
    let mut last_err = String::new();
    for candidate in [url, proxied.as_str()] {
        let _ = on_event.send(RuntimeEvent::Stage {
            stage: "source".into(),
            message: format!("正在下载引擎源码：{candidate}"),
        });
        match fetch_to_file(&client, candidate, &dest, cancel, on_event).await {
            Ok(bytes) => {
                let _ = on_event.send(RuntimeEvent::Log {
                    line: format!("源码包已下载（{bytes} 字节）"),
                });
                return Ok(dest);
            }
            Err(e) => {
                if e.contains("已取消") {
                    return Err(e);
                }
                last_err = e;
                let _ = on_event.send(RuntimeEvent::Log {
                    line: format!("该地址不可用（{last_err}），尝试备用地址…"),
                });
            }
        }
    }
    Err(format!("引擎源码下载失败：{last_err}"))
}

/// 下载 uv 压缩包（带字节进度；直连失败自动走 gh-proxy 代理）
async fn download_uv(cancel: &AtomicBool, on_event: &Channel<RuntimeEvent>) -> Result<PathBuf, String> {
    let client = http_client()?;

    let cache = runtimes_root();
    std::fs::create_dir_all(&cache).map_err(|e| format!("创建运行时目录失败：{e}"))?;
    let zip_path = cache.join("uv-download.zip");

    let mut last_err = String::new();
    for url in [UV_URL, UV_URL_PROXY] {
        let _ = on_event.send(RuntimeEvent::Stage {
            stage: "download".into(),
            message: format!("正在下载 uv 组件：{url}"),
        });

        match client.get(url).send().await {
            Ok(resp) if resp.status().is_success() => {
                let total = resp.content_length().unwrap_or(0);
                let mut resp = resp;
                let mut out = tokio::fs::File::create(&zip_path)
                    .await
                    .map_err(|e| format!("创建临时文件失败：{e}"))?;
                let mut downloaded: u64 = 0;
                loop {
                    if cancel.load(Ordering::Relaxed) {
                        let _ = std::fs::remove_file(&zip_path);
                        return Err("已取消".into());
                    }
                    let chunk = resp
                        .chunk()
                        .await
                        .map_err(|e| format!("下载 uv 失败：{e}"))?;
                    let Some(data) = chunk else { break };
                    use tokio::io::AsyncWriteExt;
                    out.write_all(&data)
                        .await
                        .map_err(|e| format!("写入失败：{e}"))?;
                    downloaded += data.len() as u64;
                    let percent = if total > 0 {
                        (downloaded as f64 / total as f64 * 100.0) as f32
                    } else {
                        0.0
                    };
                    let _ = on_event.send(RuntimeEvent::Progress {
                        downloaded,
                        total,
                        percent,
                        source: "uv",
                    });
                }
                use tokio::io::AsyncWriteExt;
                out.flush().await.map_err(|e| format!("刷盘失败：{e}"))?;
                drop(out);

                let _ = on_event.send(RuntimeEvent::Log {
                    line: format!("uv 已下载（{} 字节）", downloaded),
                });
                return Ok(zip_path);
            }
            Ok(resp) => {
                last_err = format!("HTTP {}", resp.status().as_u16());
            }
            Err(e) => {
                last_err = e.to_string();
            }
        }
        let _ = on_event.send(RuntimeEvent::Log {
            line: format!("该地址不可用（{last_err}），尝试备用地址…"),
        });
    }

    Err(format!("uv 下载失败：{last_err}"))
}

/// 解压 uv 压缩包，只取其中的 uv/uvx 可执行文件
fn extract_uv(zip_path: &Path) -> Result<(), String> {
    let file = std::fs::File::open(zip_path).map_err(|e| format!("打开压缩包失败：{e}"))?;
    let mut archive = zip::ZipArchive::new(file).map_err(|e| format!("解析压缩包失败：{e}"))?;
    std::fs::create_dir_all(bin_dir()).map_err(|e| format!("创建 bin 目录失败：{e}"))?;

    let mut extracted = 0;
    for index in 0..archive.len() {
        let mut entry = archive
            .by_index(index)
            .map_err(|e| format!("读取压缩包条目失败：{e}"))?;
        // 只取文件名，避免 zip 路径穿越；且只关心 uv* 可执行文件
        let Some(name) = entry.name().rsplit('/').next().map(|s| s.to_string()) else {
            continue;
        };
        if !name.starts_with("uv") {
            continue;
        }
        let target = bin_dir().join(&name);
        let mut out = std::fs::File::create(&target)
            .map_err(|e| format!("写出 {name} 失败：{e}"))?;
        std::io::copy(&mut entry, &mut out).map_err(|e| format!("解压 {name} 失败：{e}"))?;
        extracted += 1;
    }

    if extracted == 0 {
        return Err("压缩包内未找到 uv 可执行文件".into());
    }
    let _ = std::fs::remove_file(zip_path);
    Ok(())
}

// ============================================================
// 环境安装（阻塞子进程）
// ============================================================

/// 给 uv 命令注入隔离环境变量（Python/缓存放进数据目录，走国内镜像；代理走进程环境）
fn apply_uv_env(cmd: &mut Command) {
    cmd.env("UV_PYTHON_INSTALL_DIR", python_dir());
    cmd.env("UV_CACHE_DIR", uv_cache_dir());
    cmd.env("UV_DEFAULT_INDEX", PYPI_MIRROR);
    cmd.env("UV_INDEX_URL", PYPI_MIRROR);
    cmd.env("UV_HTTP_TIMEOUT", "120");
    // 自带 Python 的下载源也走国内代理（GitHub 直连在国内常超时）
    cmd.env("UV_PYTHON_INSTALL_MIRROR", PYTHON_MIRROR);
    // Windows 上避免硬链接跨盘失败
    cmd.env("UV_LINK_MODE", "copy");
    // 并发下载数（uv 默认 50，这里按需求显式设为 16）
    cmd.env("UV_CONCURRENT_DOWNLOADS", "16");
    // 打开 uv 的输出（之前设为 1 会把"正在下载某个包"这类进度也静音掉）。
    // 非 TTY 下 uv 不会画动画进度条，但会逐行输出正在下载/已安装的包名，
    // 这些行会通过 Log 事件实时显示在界面上。
    // 显式透传代理（进程环境已设置，这里再兜一层，确保子进程一定被代理到）
    for key in ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"] {
        if let Ok(value) = std::env::var(key) {
            cmd.env(key, value);
        }
    }
}

/// 安装 PyTorch：按 index-tts v2.5.0 官方 pyproject 的规格（`torch==2.8.*`），
/// GPU 机器装 cu128 构建（阿里云镜像优先，官方源兜底），无 N 卡装 PyPI 的 CPU 构建。
/// 这一步单独做，避免官方 pyproject 的境外 CUDA 索引把国内网络卡死。
///
/// ## 版本必须 pin 的教训（2026-11-07 实测）
///
/// 旧命令装 `"torch"`（无约束）+ `--index-url PyPI镜像 --find-links cu121镜像`：
/// PyPI 上更高版本的 CPU 轮子（2.14.1）按版本号胜过 find-links 里的 2.5.1+cu121，
/// 结果 GPU 用户被静默装成 CPU 版 —— 试听速度慢数倍，且注释宣称的"保证是 CUDA 版"
/// 从未成立。pin 到 2.8.* 后，PyPI 的 2.8.0 与镜像的 2.8.0+cu128 同版本竞争，
/// PEP 440 本地版本号规则保证 +cu128 胜出。
fn install_pytorch(
    python_arg: &str,
    cancel: &AtomicBool,
    on_event: &Channel<RuntimeEvent>,
) -> Result<(), String> {
    let variant = torch_variant_for_device();
    if variant == TorchVariant::UnsupportedMacIntel {
        // Intel Mac：官方没有 torch 2.8 轮子，如实报错而不是让 uv 在网上空转后失败
        return Err(TorchVariant::UnsupportedMacIntel.reason());
    }

    // 已导入 / 已缓存轮子齐备 → 跳过一切下载，直接本地安装
    //（离线导入的核心收益：第三方渠道下载一次，多台设备导入后不再走 3.2GB 下载）
    if let Some(paths) = locally_ready_wheels(variant) {
        return install_wheels_locally(python_arg, &paths, cancel, on_event, "轮子已就绪（导入/缓存）");
    }

    match variant {
        TorchVariant::CudaWindows => {
            // 优先由应用**自己直拉轮子文件**（字节级真实进度 + 断点续传），
            // uv 只做本地安装与小依赖。
            //
            // ## 为什么不让 uv 下载（2026-11-07 用户实测）
            //
            // uv 在管道（非 TTY）模式下只在**每个包完成时**输出一行 `Downloaded x`，
            // 中间没有任何增量 —— 3.2GB 的 torch 下载期间，完成式统计的进度条永远
            // 停在"已完成项之和"（实测：网速正常，UI 卡在 4.5MiB / 3.2GiB 数十分钟）。
            // 自己下载才能把每个字节的变化如实推给 UI。
            let wheels = match download_wheels_for_variant(variant, cancel, on_event) {
                Ok(w) => w,
                Err(e) => {
                    if e.contains("已取消") {
                        return Err(e);
                    }
                    let _ = on_event.send(RuntimeEvent::Log {
                        line: format!(
                            "轮子直拉不可用（{e}），回退 uv 直装（下载期间进度按包完成计）…"
                        ),
                    });
                    return install_pytorch_via_uv(python_arg, cancel, on_event);
                }
            };
            match install_wheels_locally(python_arg, &wheels, cancel, on_event, "轮子已下载") {
                Ok(()) => Ok(()),
                Err(e) => {
                    if e.contains("已取消") {
                        return Err(e);
                    }
                    let _ = on_event.send(RuntimeEvent::Log {
                        line: format!("本地安装失败（{e}），回退 uv 直装…"),
                    });
                    install_pytorch_via_uv(python_arg, cancel, on_event)
                }
            }
        }
        // CPU / macOS（MPS 后端走 CPU 构建）/ Linux：uv 从镜像装（带版本 pin）；
        // 若用户已离线导入轮子，上方 locally_ready_wheels 已拦截。
        // 提示按平台区分（2026-11-21 设备适配）：Apple Silicon 实际走 MPS 加速，
        // "未检测到 NVIDIA 显卡" 的措辞对 Mac 用户是误导。
        TorchVariant::CpuWindows | TorchVariant::MacosArm64 | TorchVariant::CpuLinux => {
            let msg = if variant == TorchVariant::MacosArm64 {
                "Apple Silicon：安装 PyTorch（推理走内置 MPS/CPU 后端，无需 NVIDIA 显卡）…"
            } else {
                "未检测到可用的 NVIDIA 显卡：安装 CPU 版 PyTorch（推理会明显较慢）…"
            };
            let _ = on_event.send(RuntimeEvent::Stage {
                stage: "torch".into(),
                message: msg.into(),
            });
            let mut args: Vec<&str> = vec!["pip", "install", "--python", python_arg];
            args.extend_from_slice(TORCH_PIN);
            run_uv(&args, cancel, on_event)
        }
        TorchVariant::UnsupportedMacIntel => unreachable!("已在函数入口拦截"),
    }
}

/// 本设备所需的两个轮子是否都已就绪（导入或此前下载），齐了就跳过下载。
/// 判据：文件存在且大小吻合（目录实测值 或 导入清单记录值）。
fn locally_ready_wheels(variant: TorchVariant) -> Option<Vec<PathBuf>> {
    let pair = variant.pair()?;
    let dir = torch_wheels_dir();
    let manifest = read_imported_manifest(&dir);
    let mut paths = Vec::new();
    for (file, official) in pair {
        let size = std::fs::metadata(dir.join(file)).ok()?.len();
        if size == 0 {
            return None;
        }
        if size != official && manifest.get(file) != Some(&size) {
            return None;
        }
        paths.push(dir.join(file));
    }
    Some(paths)
}

/// 用本地轮子安装 torch（uv 只解析安装小依赖；进度事件关闭 ——
/// 轮子已在本地，这一步几秒内完成，放行小总量进度会被读成"进度回退"）
fn install_wheels_locally(
    python_arg: &str,
    wheels: &[PathBuf],
    cancel: &AtomicBool,
    on_event: &Channel<RuntimeEvent>,
    note: &str,
) -> Result<(), String> {
    let _ = on_event.send(RuntimeEvent::Stage {
        stage: "torch".into(),
        message: format!("{note}，正在安装 PyTorch…"),
    });
    let mut args: Vec<&str> = vec!["pip", "install", "--python", python_arg, "--index-url", PYPI_MIRROR];
    let wheel_strs: Vec<String> = wheels
        .iter()
        .map(|p| p.to_string_lossy().to_string())
        .collect();
    let wheel_refs: Vec<&str> = wheel_strs.iter().map(String::as_str).collect();
    args.extend(wheel_refs);
    run_uv_with(&args, cancel, on_event, false)?;
    verify_torch_import(python_arg, on_event)
}

/// 本地安装完成后**立即验证 torch / torchaudio 可导入**。
///
/// uv 解包中断、文件被占用等问题若不在此拦下，会一路潜伏到合成时才以
/// `ModuleNotFoundError` 爆炸（2026-11-07 用户实测：torch 残缺 + torchaudio
/// 完好的混合安装，试听报 `No module named 'torch.serialization'`）。
/// 校验失败 → 返回错误 → 上层回退链用 uv 直装重来，坏环境不会被静默交付。
fn verify_torch_import(
    python_arg: &str,
    on_event: &Channel<RuntimeEvent>,
) -> Result<(), String> {
    let mut cmd = Command::new(python_arg);
    cmd.args(["-c", "import torch, torchaudio; print(torch.__version__, torchaudio.__version__)"]);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000);
    }
    cmd.stdout(Stdio::piped()).stderr(Stdio::piped());
    let out = cmd
        .output()
        .map_err(|e| format!("环境校验进程启动失败：{e}"))?;
    if out.status.success() {
        let versions = String::from_utf8_lossy(&out.stdout).trim().to_string();
        let _ = on_event.send(RuntimeEvent::Log {
            line: format!("环境校验通过：torch {versions}"),
        });
        return Ok(());
    }
    let err = String::from_utf8_lossy(&out.stderr);
    let tail = err
        .lines()
        .rev()
        .find(|l| !l.trim().is_empty())
        .unwrap_or("未知错误");
    Err(format!(
        "torch/torchaudio 导入校验失败：{tail}。建议在设置页删除环境后重装（轮子已缓存，不会重新下载）"
    ))
}

/// GPU 路径的兜底：让 uv 自己下载（`--find-links` 阿里云 flat 目录 + 官方 cu128 索引）。
/// 进度是**完成式**的（uv 管道模式无增量输出），只在轮子直拉链路失败时使用。
fn install_pytorch_via_uv(
    python_arg: &str,
    cancel: &AtomicBool,
    on_event: &Channel<RuntimeEvent>,
) -> Result<(), String> {
    let mut mirror_args: Vec<&str> = vec![
        "pip",
        "install",
        "--python",
        python_arg,
        "--index-url",
        PYPI_MIRROR,
        "--find-links",
        TORCH_MIRROR_ALIYUN,
    ];
    mirror_args.extend_from_slice(TORCH_PIN);
    let mirror_err = match run_uv(&mirror_args, cancel, on_event) {
        Ok(()) => return Ok(()),
        Err(e) if e.contains("已取消") => return Err(e),
        Err(e) => e,
    };
    let _ = on_event.send(RuntimeEvent::Log {
        line: format!("阿里云镜像不可用（{mirror_err}），尝试备用源…"),
    });

    let _ = on_event.send(RuntimeEvent::Stage {
        stage: "torch".into(),
        message: "阿里云镜像不可用，改用 PyTorch 官方 cu128 源（较慢）…".into(),
    });
    let mut official_args: Vec<&str> = vec![
        "pip",
        "install",
        "--python",
        python_arg,
        "--index-url",
        TORCH_INDEX_OFFICIAL,
    ];
    official_args.extend_from_slice(TORCH_PIN);
    match run_uv(&official_args, cancel, on_event) {
        Ok(()) => Ok(()),
        Err(e) if e.contains("已取消") => Err(e),
        Err(e) => Err(format!(
            "CUDA 版 PyTorch 安装失败：{mirror_err}；官方源也不可用（{e}）。\
             可在「设置 → 网络」里配置代理后重试"
        )),
    }
}

/// torch 构建分型：按设备硬件判定"该用哪个轮子"。
///
/// 这里的分型就是**导入推荐与下载目标**的唯一依据：
/// 有 NVIDIA 显卡 → CUDA 12.8 构建（官方 pyproject 钉死的索引）；没有 → CPU
/// 构建；Apple Silicon → MPS/CPU（macOS 没有 CUDA 轮子）；Intel 架构 Mac →
/// 官方**没有**发布 torch 2.8 的 macOS x86_64 轮子，如实评估为不可本地推理。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TorchVariant {
    CudaWindows,
    CpuWindows,
    MacosArm64,
    CpuLinux,
    UnsupportedMacIntel,
}

impl TorchVariant {
    fn key(self) -> &'static str {
        match self {
            TorchVariant::CudaWindows => "cuda128-windows",
            TorchVariant::CpuWindows => "cpu-windows",
            TorchVariant::MacosArm64 => "mps-macos",
            TorchVariant::CpuLinux => "cpu-linux",
            TorchVariant::UnsupportedMacIntel => "unsupported-macos-intel",
        }
    }

    /// 设备评估结论（给用户的人话；macOS 的可用性差异在这里如实说明）
    pub fn reason(self) -> String {
        match self {
            TorchVariant::CudaWindows => {
                "检测到 NVIDIA 显卡：推荐 CUDA 12.8 构建（+cu128），推理走独立显卡。".into()
            }
            TorchVariant::CpuWindows => {
                "未检测到 NVIDIA 显卡：使用 CPU 构建即可，CUDA 轮子装上也无法使用。".into()
            }
            TorchVariant::MacosArm64 => {
                "Apple Silicon（M 系列芯片）：torch 使用内置的 MPS/CPU 后端，\
                 macOS 没有 CUDA 版本；环境就绪后即可本地推理（速度取决于芯片）。"
                    .into()
            }
            TorchVariant::CpuLinux => {
                "Linux：uv 从 PyPI 安装 manylinux 轮子（体积较小），一般无需离线导入。".into()
            }
            TorchVariant::UnsupportedMacIntel => {
                "设备评估：Intel 架构的 Mac 无法本地推理 —— PyPI 没有发布 torch 2.8 的 \
                 macOS x86_64 轮子（官方已停止为 Intel Mac 构建），本地 CPU/MPS 推理环境装不上。\
                 不影响 GPT-SoVITS / BreezeTTS 这类服务化路线（跑在别的机器/WSL2 上）。"
                    .into()
            }
        }
    }

    /// 该分型所需的两个轮子（文件名，官方实测大小）
    fn pair(self) -> Option<[(&'static str, u64); 2]> {
        TORCH_WHEEL_CATALOG
            .iter()
            .find(|(v, _)| *v == self)
            .map(|(_, pair)| *pair)
    }
}

/// 按当前设备硬件判定 torch 分型
pub fn torch_variant_for_device() -> TorchVariant {
    if cfg!(target_os = "macos") {
        if cfg!(target_arch = "aarch64") {
            TorchVariant::MacosArm64
        } else {
            TorchVariant::UnsupportedMacIntel
        }
    } else if cfg!(target_os = "windows") {
        if has_nvidia_gpu_cached() {
            TorchVariant::CudaWindows
        } else {
            TorchVariant::CpuWindows
        }
    } else {
        TorchVariant::CpuLinux
    }
}

/// torch 轮子目录（按设备分型，文件名 + 官方源实测大小，2026-11-07 核对）。
///
/// 大小同时是**缓存跳过判据**：若上游重打包导致大小漂移，判据失配会自动
/// 退回正常下载（安全失效），不会误用残缺文件。
const TORCH_WHEEL_CATALOG: &[(TorchVariant, [(&str, u64); 2])] = &[
    (TorchVariant::CudaWindows, [
        ("torch-2.8.0+cu128-cp310-cp310-win_amd64.whl", 3_461_427_674),
        ("torchaudio-2.8.0+cu128-cp310-cp310-win_amd64.whl", 4_672_929),
    ]),
    (TorchVariant::CpuWindows, [
        ("torch-2.8.0+cpu-cp310-cp310-win_amd64.whl", 619_389_681),
        ("torchaudio-2.8.0+cpu-cp310-cp310-win_amd64.whl", 2_496_147),
    ]),
    (TorchVariant::MacosArm64, [
        ("torch-2.8.0-cp310-none-macosx_11_0_arm64.whl", 73_611_154),
        ("torchaudio-2.8.0-cp310-cp310-macosx_11_0_arm64.whl", 1_852_315),
    ]),
];

/// 各分型的轮子下载源（按序尝试；同时作为推荐页展示的手动下载地址）。
/// 注意 PyPI 的 torch/win 轮子不带 `+cpu` 后缀且体积不同 —— 阿里云 cpu 目录
/// 与官方 cpu 索引里的 `+cpu` 构建才是同一份文件，目录以此为准。
const TORCH_MIRROR_CPU: &str = "https://mirrors.aliyun.com/pytorch-wheels/cpu/";
const TORCH_INDEX_OFFICIAL_CPU: &str = "https://download.pytorch.org/whl/cpu/";

fn wheel_sources(variant: TorchVariant) -> &'static [&'static str] {
    match variant {
        TorchVariant::CudaWindows => &[TORCH_MIRROR_ALIYUN, TORCH_INDEX_OFFICIAL],
        TorchVariant::CpuWindows | TorchVariant::MacosArm64 => {
            &[TORCH_MIRROR_CPU, TORCH_INDEX_OFFICIAL_CPU]
        }
        _ => &[],
    }
}

/// wheel 文件的下载 URL：flat 镜像目录 + `+`→`%2B` 编码
fn wheel_url(base: &str, file: &str) -> String {
    format!("{}/{}", base.trim_end_matches('/'), file.replace('+', "%2B"))
}

/// 目录里登记的轮子大小（跳过判据之一）
fn wheel_catalog_size(file: &str) -> Option<u64> {
    TORCH_WHEEL_CATALOG
        .iter()
        .flat_map(|(_, pair)| pair.iter())
        .find(|(name, _)| *name == file)
        .map(|(_, size)| *size)
}

/// GPU 版 PyTorch 轮子的本地缓存目录（`runtimes/torch-wheels`）。
/// 保留**已完整下载/导入**的轮子：重装环境时秒级就绪，几 GB 不重复下载。
fn torch_wheels_dir() -> PathBuf {
    runtimes_root().join("torch-wheels")
}

/// 直拉当前设备所需的 torch / torchaudio 轮子（镜像 → 官方源逐个尝试）。
/// 返回本地 wheel 路径。取消时**保留半成品**，下次从断点续传。
///
/// 部分离线导入场景：已导入的轮子（大小与官方规格或导入清单吻合）直接复用，
/// 只补下缺失的那个 —— 补齐不会重新下载用户已导入的几 GB 大文件。
fn download_wheels_for_variant(
    variant: TorchVariant,
    cancel: &AtomicBool,
    on_event: &Channel<RuntimeEvent>,
) -> Result<Vec<PathBuf>, String> {
    let Some(pair) = variant.pair() else {
        return Err("该设备没有可离线下载的 torch 轮子".into());
    };
    let dir = torch_wheels_dir();
    std::fs::create_dir_all(&dir).map_err(|e| format!("创建轮子缓存目录失败：{e}"))?;
    // Stage 文案放在这里而不是 install_pytorch：走到这一步才知道实际要补下
    // 多少（全部就绪不会进来；部分就绪只补缺的），"正在下载 3.2GB"的说法
    // 对"只差 4.5MiB torchaudio"的场景是误导
    let _ = on_event.send(RuntimeEvent::Stage {
        stage: "torch".into(),
        message: "正在获取 PyTorch 轮子（已导入/已缓存的自动复用，只补缺失部分；实时字节进度，可随时取消）…".into(),
    });
    let sources = wheel_sources(variant);
    let mut last_err = String::new();
    for base in sources {
        match download_wheels_from(base, &pair, &dir, cancel, on_event) {
            Ok(paths) => return Ok(paths),
            Err(e) => {
                if e.contains("已取消") {
                    return Err(e);
                }
                last_err = e;
                let _ = on_event.send(RuntimeEvent::Log {
                    line: format!("轮子下载源不可用（{last_err}），尝试备用源…"),
                });
            }
        }
    }
    Err(last_err)
}

/// 单个轮子的「本地已就绪」判据（与 [`locally_ready_wheels`] 口径一致）：
/// 文件存在、非空，且大小等于官方规格值 **或** 导入清单记录值。
///
/// 刻意**不**用远端 HEAD 大小做跳过判据 —— 用户从官方源 / 别的渠道导入的
/// 轮子与镜像字节数若有出入，按 HEAD 对比会把已导入的几 GB 重新下载一遍。
fn wheel_locally_ready(dir: &Path, file: &str, official: u64, manifest: &std::collections::BTreeMap<String, u64>) -> Option<u64> {
    let len = std::fs::metadata(dir.join(file)).map(|m| m.len()).ok()?;
    if len > 0 && (len == official || manifest.get(file) == Some(&len)) {
        Some(len)
    } else {
        None
    }
}

/// 从单个源拉齐全部轮子。总量来自 HEAD 探测，探测不到时回退目录实测值；
/// 两者都拿不到才退化为不确定态（仍是真实下载，只是 UI 无法给确定百分比）。
fn download_wheels_from(
    base: &str,
    pair: &[(&str, u64)],
    dir: &Path,
    cancel: &AtomicBool,
    on_event: &Channel<RuntimeEvent>,
) -> Result<Vec<PathBuf>, String> {
    // setup_env 运行在阻塞线程池：用 block_on 驱动异步下载器
    tauri::async_runtime::block_on(async {
        let client = http_client()?;
        let manifest = read_imported_manifest(dir);
        // 期望大小：本地已就绪 → 本地实测值（进度分母与实际传输一致）；
        // 待下载 → 远端 HEAD / 内置目录 / 清单记录兜底
        let mut sizes: Vec<Option<u64>> = Vec::with_capacity(pair.len());
        for (file, official) in pair {
            if let Some(len) = wheel_locally_ready(dir, file, *official, &manifest) {
                sizes.push(Some(len));
            } else {
                let head = head_content_length(&client, &wheel_url(base, file)).await;
                sizes.push(
                    head.or_else(|| wheel_catalog_size(file))
                        .or_else(|| manifest.get(*file).copied()),
                );
            }
        }
        let total: u64 = sizes.iter().flatten().sum();
        let total_known = sizes.iter().all(|s| s.is_some()) && total > 0;

        let mut done_before: u64 = 0;
        let mut paths = Vec::with_capacity(pair.len());
        let mut idx = 0usize;
        while idx < pair.len() {
            let (file, official) = pair[idx];
            let url = wheel_url(base, file);
            let dest = dir.join(file);
            let pkg = file.split('-').next().unwrap_or(file).to_string();
            // 离线导入进行中 → 等它结束（轮询，响应取消）：
            // 导入完成的轮子会在下方就绪判据里直接复用，不再下载
            if WHEELS_IMPORTING.load(Ordering::SeqCst) {
                let _ = on_event.send(RuntimeEvent::Log {
                    line: "检测到离线导入进行中，轮子下载暂停，导入完成后复用导入结果…".into(),
                });
                while WHEELS_IMPORTING.load(Ordering::SeqCst) {
                    if cancel.load(Ordering::Relaxed) {
                        return Err("已取消".into());
                    }
                    tokio::time::sleep(std::time::Duration::from_millis(500)).await;
                }
            }
            // 已导入/已缓存且大小吻合 → 秒过（补齐场景：导入过的部分不再下载）
            if let Some(len) = wheel_locally_ready(dir, file, official, &manifest) {
                done_before += len;
                emit_wheel_progress(on_event, done_before, total, total_known);
                let _ = on_event.send(RuntimeEvent::Log {
                    line: format!(" Downloaded {pkg}"),
                });
                paths.push(dest);
                idx += 1;
                continue;
            }
            let expected = sizes[idx];
            let size_text = expected
                .map(human_size)
                .unwrap_or_else(|| "体积未知".to_string());
            // 合成 uv 风格的日志行：InstallTaskList 的单项列表据此归约出
            // "torch 2.6GiB 下载中 → 已下载"，与 uv 直装路径的呈现保持一致
            let _ = on_event.send(RuntimeEvent::Log {
                line: format!("Downloading {pkg} ({size_text})"),
            });
            // 单文件下载；用户在下载中途发起离线导入时让路重来
            let written = loop {
                // 登记"正在写这个文件"：导入器截断写同名文件前等它让出
                if let Ok(mut slot) = WHEELS_DOWNLOADING.lock() {
                    *slot = Some(file.to_string());
                }
                let r = download_wheel_resume(
                    &client,
                    &url,
                    &dest,
                    expected,
                    done_before,
                    total,
                    total_known,
                    cancel,
                    on_event,
                )
                .await;
                if let Ok(mut slot) = WHEELS_DOWNLOADING.lock() {
                    *slot = None;
                }
                match r {
                    // 给导入让路：等导入结束，重读清单后重查就绪
                    Err(e) if e == WHEELS_YIELD_TO_IMPORT => {
                        let _ = on_event.send(RuntimeEvent::Log {
                            line: "离线导入已接管轮子写入，下载暂停等待导入完成…".into(),
                        });
                        while WHEELS_IMPORTING.load(Ordering::SeqCst) {
                            if cancel.load(Ordering::Relaxed) {
                                return Err("已取消".into());
                            }
                            tokio::time::sleep(std::time::Duration::from_millis(500)).await;
                        }
                        // 导入器刚更新过清单，重读后再判就绪
                        let manifest = read_imported_manifest(dir);
                        if let Some(len) = wheel_locally_ready(dir, file, official, &manifest) {
                            break Ok(len);
                        }
                        // 导入没成（校验失败/构建不符）：继续补下这一个文件
                        continue;
                    }
                    other => break other,
                }
            }
            .map_err(|e| format!("{pkg}：{e}"))?;
            done_before += written;
            let _ = on_event.send(RuntimeEvent::Log {
                line: format!(" Downloaded {pkg}"),
            });
            paths.push(dest);
            idx += 1;
        }
        Ok(paths)
    })
}

/// HEAD 探测文件大小（拿不到返回 None，进度退化为不确定态而不是编数）
async fn head_content_length(client: &reqwest::Client, url: &str) -> Option<u64> {
    let resp = client.head(url).send().await.ok()?;
    if !resp.status().is_success() {
        return None;
    }
    resp.content_length()
}

// ============================================================
// torch 轮子离线导入（第三方渠道下载一次 → 多设备复用）
// ============================================================

/// torch 轮子「离线导入进行中」标志。
///
/// 导入与轮子补齐下载都会写 `torch-wheels/` 下的**同名文件**，并行写会互相
/// 破坏。导入器在导入全程置位（Drop guard 保证任何退出路径复位）：
/// - 下载器的写循环检测到它就**停笔让路**（返回 [`WHEELS_YIELD_TO_IMPORT`]）；
/// - 下载器在文件粒度上检测到它就**先等待**，导入结束后重查本地就绪，
///   命中则直接复用 —— 用户以导入为准，补齐只补缺的部分，不再显示
///   「下载中」与导入打架。
static WHEELS_IMPORTING: AtomicBool = AtomicBool::new(false);

/// 轮子下载器当前正在写的轮子文件名（None = 没有在写）。
/// 导入器截断写同名文件前等它让出，保证截断发生在下载器停笔之后。
static WHEELS_DOWNLOADING: Mutex<Option<String>> = Mutex::new(None);

/// 下载器向调用方表达「给离线导入让路」的错误标记
const WHEELS_YIELD_TO_IMPORT: &str = "TORCH_YIELD_TO_IMPORT";

/// 导入器等待下载器让出同名文件的兜底上限：下载器有 120s 单次读超时，
/// 10 分钟内必然醒（要么完成要么报错），超过只能如实报错而不是死等
const WHEELS_YIELD_WAIT_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(600);

/// 导入全程的标志复位守卫（panic / 错误返回都不会把标志留在置位态）
struct WheelsImportGuard;
impl Drop for WheelsImportGuard {
    fn drop(&mut self) {
        WHEELS_IMPORTING.store(false, Ordering::SeqCst);
    }
}

/// 导入器等待下载器让出 `file` 的写入（下载器看到导入标志会在下一个
/// 数据块停笔并注销登记）。超时如实报错，不与下载器交错写坏文件。
fn wait_wheels_downloader_yield(file: &str) -> Result<(), String> {
    let deadline = std::time::Instant::now() + WHEELS_YIELD_WAIT_TIMEOUT;
    loop {
        let current = WHEELS_DOWNLOADING
            .lock()
            .map(|g| g.clone())
            .unwrap_or(None);
        match current {
            Some(f) if f == file => {
                if std::time::Instant::now() > deadline {
                    return Err(format!(
                        "轮子下载正在进行（{f}），请先取消安装再导入，避免两者同时写同一文件"
                    ));
                }
                std::thread::sleep(std::time::Duration::from_millis(200));
            }
            _ => return Ok(()),
        }
    }
}

/// 导入清单：记录"已通过校验导入"的轮子与其大小。
/// 安装的跳过判据据此放行 —— 没有清单、大小也对不上的陌生文件不会被当作已就绪。
fn imported_manifest_path(dir: &Path) -> PathBuf {
    dir.join("imported.json")
}

fn read_imported_manifest(dir: &Path) -> std::collections::BTreeMap<String, u64> {
    std::fs::read_to_string(imported_manifest_path(dir))
        .ok()
        .and_then(|s| serde_json::from_str(&s).ok())
        .unwrap_or_default()
}

fn write_imported_manifest(
    dir: &Path,
    map: &std::collections::BTreeMap<String, u64>,
) -> Result<(), String> {
    let text =
        serde_json::to_string_pretty(map).map_err(|e| format!("序列化导入清单失败：{e}"))?;
    std::fs::write(imported_manifest_path(dir), text).map_err(|e| format!("写入导入清单失败：{e}"))
}

/// 导入结果：齐备（ready）后安装流程会跳过对应下载
#[derive(Debug, Clone, Serialize)]
pub struct TorchImportOutcome {
    /// 本次真正复制进缓存目录的轮子
    pub imported: Vec<String>,
    /// 目录里已有同大小文件，跳过复制（重复导入幂等）
    pub skipped: Vec<String>,
    /// 该设备所需但仍未就绪的轮子（文件名）
    pub missing: Vec<String>,
    pub ready: bool,
    pub variant: &'static str,
}

/// 导入过程事件（经 Tauri Channel 推给前端，展示"正在处理哪个轮子、复制到哪了"）。
/// 没有 Channel 时事件静默丢弃，导入流程不受影响。
#[derive(Debug, Clone, Serialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum TorchImportEvent {
    /// 开始处理：先校验文件名规则与 zip 结构
    Start { file: String, size: u64 },
    /// 校验通过，开始复制
    Copying { file: String, total: u64 },
    /// 复制进度（字节；每约 8MB 一次，不刷爆 IPC）
    Progress { file: String, copied: u64, total: u64 },
    /// 该轮子处理完成
    Done { file: String, skipped: bool },
}

/// 复制进度事件的推送间隔：3.2GB 的大轮子按 8MB 粒度推约 400 次事件，
/// 进度平滑且不洪泛 IPC 通道
const IMPORT_PROGRESS_EMIT_BYTES: u64 = 8 * 1024 * 1024;

/// 分块复制轮子并推送进度（`std::fs::copy` 是一次性调用，拿不到中间进度；
/// 3.2GB 的大轮子必须让 UI 看到复制到了哪）。返回实际复制的字节数。
fn copy_wheel_with_progress(
    src: &Path,
    dest: &Path,
    file: &str,
    total: u64,
    on_event: &Channel<TorchImportEvent>,
) -> Result<u64, String> {
    use std::io::{Read, Write};
    let mut reader =
        std::fs::File::open(src).map_err(|e| format!("读取源文件失败（{file}）：{e}"))?;
    let mut writer =
        std::fs::File::create(dest).map_err(|e| format!("创建目标文件失败（{file}）：{e}"))?;
    let mut buf = vec![0u8; 1 << 20];
    let mut copied = 0u64;
    let mut since_emit = 0u64;
    loop {
        let n = reader
            .read(&mut buf)
            .map_err(|e| format!("读取源文件失败（{file}）：{e}"))?;
        if n == 0 {
            break;
        }
        writer
            .write_all(&buf[..n])
            .map_err(|e| format!("写入目标文件失败（{file}）：{e}"))?;
        copied += n as u64;
        since_emit += n as u64;
        if since_emit >= IMPORT_PROGRESS_EMIT_BYTES {
            since_emit = 0;
            let _ = on_event.send(TorchImportEvent::Progress {
                file: file.to_string(),
                copied,
                total,
            });
        }
    }
    writer
        .flush()
        .map_err(|e| format!("刷盘失败（{file}）：{e}"))?;
    // 收尾再推一次终值，保证 UI 收到 100%
    let _ = on_event.send(TorchImportEvent::Progress {
        file: file.to_string(),
        copied,
        total,
    });
    Ok(copied)
}

/// 导入用户通过第三方渠道下载的 torch 轮子：校验 → 复制进缓存目录 → 登记。
///
/// 校验三层（都在导入时做，之后安装只信清单与大小）：
/// 1. **文件名规则**：wheel 五段命名、torch/torchaudio、版本 2.8.*（官方
///    pyproject 钉死）、cp310（本环境 Python 3.10）、平台与本设备匹配；
///    **有 N 卡必须 +cu128、无 N 卡 / macOS 禁止 +cu** —— 防止"CPU 版闲置显卡"
///    的问题经由导入渠道复发；
/// 2. **zip 结构**：wheel 是 zip，须含包体与 dist-info/METADATA（损坏包在此拦下）；
/// 3. **复制完整性**：复制字节数与源文件一致后才登记清单。
pub fn import_torch_wheels(
    files: &[String],
    on_event: &Channel<TorchImportEvent>,
) -> Result<TorchImportOutcome, String> {
    let variant = torch_variant_for_device();
    if variant == TorchVariant::UnsupportedMacIntel {
        return Err(TorchVariant::UnsupportedMacIntel.reason());
    }
    let Some(pair) = variant.pair() else {
        return Err(
            "该设备（Linux）由 uv 从 PyPI 安装 manylinux 轮子（体积小），一般无需离线导入".into(),
        );
    };
    if files.is_empty() {
        return Err("没有选择任何 .whl 文件".into());
    }
    let dir = torch_wheels_dir();
    std::fs::create_dir_all(&dir).map_err(|e| format!("创建轮子缓存目录失败：{e}"))?;
    let mut manifest = read_imported_manifest(&dir);

    // 导入全程置位：轮子补齐下载看到它就让路（见 WHEELS_IMPORTING 的说明）
    let _import_guard = WheelsImportGuard;

    let mut imported = Vec::new();
    let mut skipped = Vec::new();
    for raw in files {
        let src = Path::new(raw);
        let file_name = src
            .file_name()
            .unwrap_or_default()
            .to_string_lossy()
            .to_string();
        let src_size = std::fs::metadata(src)
            .map_err(|e| format!("读取源文件失败（{file_name}）：{e}"))?
            .len();
        // 先告知 UI 开始处理（校验阶段），再逐层校验
        let _ = on_event.send(TorchImportEvent::Start {
            file: file_name.clone(),
            size: src_size,
        });
        let pkg = validate_wheel_name(&file_name, variant)?;
        validate_wheel_zip(src, pkg)?;
        let dest = dir.join(&file_name);
        if src_size == 0 {
            return Err(format!("{file_name}：源文件是空的"));
        }
        if std::fs::metadata(&dest).map(|m| m.len()).unwrap_or(0) == src_size {
            skipped.push(file_name.clone());
            let _ = on_event.send(TorchImportEvent::Done {
                file: file_name.clone(),
                skipped: true,
            });
        } else {
            // 安装（补齐）可能正在下载同名轮子：等它停笔再截断写，
            // 避免两个写者交错把文件写坏
            wait_wheels_downloader_yield(&file_name)?;
            let _ = on_event.send(TorchImportEvent::Copying {
                file: file_name.clone(),
                total: src_size,
            });
            let copied = copy_wheel_with_progress(src, &dest, &file_name, src_size, on_event)?;
            if copied != src_size {
                let _ = std::fs::remove_file(&dest);
                return Err(format!(
                    "复制不完整（{file_name}）：{} / {}",
                    human_size(copied),
                    human_size(src_size)
                ));
            }
            imported.push(file_name.clone());
            let _ = on_event.send(TorchImportEvent::Done {
                file: file_name.clone(),
                skipped: false,
            });
        }
        manifest.insert(file_name, src_size);
    }
    write_imported_manifest(&dir, &manifest)?;

    let missing: Vec<String> = pair
        .iter()
        .filter(|(file, official)| {
            let size = std::fs::metadata(dir.join(file)).map(|m| m.len()).unwrap_or(0);
            !(size > 0 && (size == *official || manifest.get(*file) == Some(&size)))
        })
        .map(|(file, _)| file.to_string())
        .collect();
    let ready = missing.is_empty();
    Ok(TorchImportOutcome {
        imported,
        skipped,
        missing,
        ready,
        variant: variant.key(),
    })
}

/// 文件名规则校验（zip 结构在 [`validate_wheel_zip`]）。返回包名。
fn validate_wheel_name(name: &str, variant: TorchVariant) -> Result<&str, String> {
    let Some(stem) = name.strip_suffix(".whl") else {
        return Err(format!("{name}：不是 .whl 轮子文件"));
    };
    let parts: Vec<&str> = stem.split('-').collect();
    if parts.len() != 5 {
        return Err(format!(
            "{name}：文件名不符合 wheel 命名规范（名称-版本-py标签-abi标签-平台标签）"
        ));
    }
    let (pkg, ver, pytag, plattag) = (parts[0], parts[1], parts[2], parts[4]);
    if !matches!(pkg, "torch" | "torchaudio") {
        return Err(format!("{name}：只能导入 torch / torchaudio 轮子"));
    }
    let ver_base = ver.split('+').next().unwrap_or(ver);
    if ver_base != "2.8.0" && !ver_base.starts_with("2.8.") {
        return Err(format!(
            "{name}：torch 版本需为 2.8.x（官方 pyproject 钉住 torch==2.8.*），收到 {ver}"
        ));
    }
    if pytag != "cp310" {
        return Err(format!(
            "{name}：当前环境是 Python 3.10，需要 cp310 轮子，收到 {pytag}"
        ));
    }
    match variant {
        TorchVariant::CudaWindows | TorchVariant::CpuWindows
            if !plattag.ends_with("win_amd64") =>
        {
            return Err(format!(
                "{name}：Windows 设备需要 win_amd64 轮子，收到 {plattag}"
            ));
        }
        TorchVariant::MacosArm64
            if !(plattag.starts_with("macosx") && plattag.ends_with("arm64")) =>
        {
            return Err(format!(
                "{name}：Apple Silicon 需要 macOS arm64 轮子，收到 {plattag}"
            ));
        }
        _ => {}
    }
    // CUDA 判据看本地版本号：+cu128 是 CUDA 构建；+cpu / 无后缀是 CPU 构建
    let is_cuda = ver
        .split('+')
        .nth(1)
        .map(|local| local.starts_with("cu1") || local.starts_with("cu2"))
        .unwrap_or(false);
    match variant {
        TorchVariant::CudaWindows if !is_cuda => {
            return Err(format!(
                "{name}：你的设备有 NVIDIA 显卡，必须导入 CUDA 构建（文件名带 +cu128）；\
                 导入 CPU 版会复现「显卡闲置、推理极慢」的问题"
            ));
        }
        TorchVariant::CpuWindows | TorchVariant::MacosArm64 if is_cuda => {
            return Err(format!(
                "{name}：该设备没有可用的 CUDA（NVIDIA GPU），CUDA 构建装上也用不了；\
                 请导入 CPU 构建（不带 +cu 后缀）"
            ));
        }
        _ => {}
    }
    Ok(pkg)
}

/// wheel 内容校验：包体与元数据齐全 + **全量 CRC 校验**。
///
/// 只读 zip 中央目录拦不住"数据区损坏"——传输中断/磁盘故障可能产生
/// 中央目录完好但条目数据残缺的文件，这种轮子能通过导入、却在安装解包时
/// 中途炸掉，留下残缺环境潜伏到合成时才爆炸（2026-11-07 用户实测：
/// torch 装坏 + torchaudio 完好 → `No module named 'torch.serialization'`）。
/// 因此逐条目全量读到 EOF，zip crate 会在读取时校验每条 CRC32 ——
/// 3.2GB 约多花几十秒，换"导入的轮子一定可装"，值得。
fn validate_wheel_zip(path: &Path, pkg: &str) -> Result<(), String> {
    let f = std::fs::File::open(path).map_err(|e| format!("打开轮子失败：{e}"))?;
    let mut arch =
        zip::ZipArchive::new(f).map_err(|e| format!("不是有效的 wheel（zip）文件：{e}"))?;
    let (mut has_body, mut has_meta) = (false, false);
    for i in 0..arch.len() {
        let mut entry = arch
            .by_index(i)
            .map_err(|e| format!("读取 wheel 目录失败：{e}"))?;
        let name = entry.name().to_string();
        if name.starts_with(&format!("{pkg}/")) {
            has_body = true;
        }
        if name.starts_with(&format!("{pkg}-")) && name.ends_with(".dist-info/METADATA") {
            has_meta = true;
        }
        std::io::copy(&mut entry, &mut std::io::sink()).map_err(|e| {
            format!(
                "{pkg}：条目 {name} 内容校验失败（CRC 不匹配或数据残缺），\
                 文件可能在传输中损坏，请重新下载后再导入：{e}"
            )
        })?;
    }
    if !has_body || !has_meta {
        return Err(format!(
            "{pkg}：wheel 内容缺少包体或元数据（dist-info/METADATA），文件可能损坏或不完整"
        ));
    }
    Ok(())
}

/// 单个轮子的推荐信息（含手动下载地址，供"下载一次、多设备导入"）
#[derive(Debug, Clone, Serialize)]
pub struct TorchWheelLink {
    pub file: String,
    /// 实测大小文本（"3.2GiB"）
    pub size_text: String,
    /// 是否已就绪（缓存/导入目录里已有大小吻合的文件）
    pub present: bool,
    /// 手动下载地址（镜像优先）
    pub urls: Vec<String>,
}

/// 设备评估 + 推荐导入清单 + 各轮子下载地址
#[derive(Debug, Clone, Serialize)]
pub struct TorchImportRecommendation {
    /// 分型标识（cuda128-windows / cpu-windows / mps-macos / cpu-linux / unsupported-macos-intel）
    pub variant: &'static str,
    /// 设备评估结论（含 macOS 可用性说明）
    pub reason: String,
    pub wheels: Vec<TorchWheelLink>,
    /// 所需轮子是否已全部就绪
    pub all_ready: bool,
    /// 导入（缓存）目录路径
    pub import_dir: String,
}

/// 组装导入推荐：按设备硬件给出 CPU/GPU（或 macOS 评估）结论、需要的轮子
/// 与官方/镜像下载地址。UI 据此展示"该导入什么、去哪下、是否已就绪"。
pub fn torch_import_recommendation() -> TorchImportRecommendation {
    let variant = torch_variant_for_device();
    let dir = torch_wheels_dir();
    let manifest = read_imported_manifest(&dir);
    let mut wheels = Vec::new();
    let mut all_ready = true;
    if let Some(pair) = variant.pair() {
        for (file, official) in pair {
            let size = std::fs::metadata(dir.join(file))
                .map(|m| m.len())
                .unwrap_or(0);
            let present = size > 0 && (size == official || manifest.get(file) == Some(&size));
            all_ready &= present;
            let urls = wheel_sources(variant)
                .iter()
                .map(|base| wheel_url(base, file))
                .collect();
            wheels.push(TorchWheelLink {
                file: file.to_string(),
                size_text: human_size(official),
                present,
                urls,
            });
        }
    }
    TorchImportRecommendation {
        variant: variant.key(),
        reason: variant.reason(),
        wheels,
        all_ready,
        import_dir: dir.to_string_lossy().to_string(),
    }
}

/// 把当前累计字节推给 UI（仅总量已知时；未知的总量交给前端的不确定态）
fn emit_wheel_progress(on_event: &Channel<RuntimeEvent>, downloaded: u64, total: u64, known: bool) {
    if known && total > 0 {
        let percent = ((downloaded as f64 / total as f64) * 100.0).min(100.0) as f32;
        let _ = on_event.send(RuntimeEvent::Progress {
            downloaded,
            total,
            percent,
            source: "deps",
        });
    }
}

/// 字节 → uv 风格体积文本（"2.6GiB"，与 installLog.ts 的解析口径一致）
fn human_size(bytes: u64) -> String {
    let units = ["B", "KiB", "MiB", "GiB", "TiB"];
    let mut v = bytes as f64;
    let mut i = 0;
    while v >= 1024.0 && i < units.len() - 1 {
        v /= 1024.0;
        i += 1;
    }
    format!("{:.1}{}", v, units[i])
}

/// 下载单个轮子：**断点续传**（半成品保留，取消不丢进度）+ 字节级 Progress。
///
/// `done_before` 是同批前几个文件的已完成字节，用于跨文件的全局进度；
/// 期望大小已知时在收尾做完整性校验（续传拼接错误在这里暴露）。
/// 推送节流：每 8MiB 一次，避免每个网络 chunk 都打一个事件。
#[allow(clippy::too_many_arguments)]
async fn download_wheel_resume(
    client: &reqwest::Client,
    url: &str,
    dest: &Path,
    expected: Option<u64>,
    done_before: u64,
    total: u64,
    total_known: bool,
    cancel: &AtomicBool,
    on_event: &Channel<RuntimeEvent>,
) -> Result<u64, String> {
    use tokio::io::AsyncWriteExt;

    let mut start = tokio::fs::metadata(dest)
        .await
        .map(|m| m.len())
        .unwrap_or(0);
    if Some(start) == expected && start > 0 {
        return Ok(start);
    }

    let mut req = client.get(url);
    if start > 0 {
        req = req.header(reqwest::header::RANGE, format!("bytes={start}-"));
    }
    let mut resp = req.send().await.map_err(|e| format!("请求失败：{e}"))?;
    if !resp.status().is_success() {
        // 416 = 半成品比服务端文件还长（换源后内容变了等）：清掉重来
        if resp.status() == reqwest::StatusCode::RANGE_NOT_SATISFIABLE {
            let _ = tokio::fs::remove_file(dest).await;
            start = 0;
            resp = client
                .get(url)
                .send()
                .await
                .map_err(|e| format!("请求失败：{e}"))?;
            if !resp.status().is_success() {
                return Err(format!("HTTP {}", resp.status().as_u16()));
            }
        } else {
            return Err(format!("HTTP {}", resp.status().as_u16()));
        }
    }
    // 206 = 续传成功（追加写）；200 = 服务端不支持 Range，重头写
    let append = resp.status() == reqwest::StatusCode::PARTIAL_CONTENT && start > 0;
    if !append {
        start = 0;
    }
    let mut file = if append {
        tokio::fs::OpenOptions::new().append(true).open(dest).await
    } else {
        tokio::fs::File::create(dest).await
    }
    .map_err(|e| format!("创建文件失败：{e}"))?;

    let mut written = start;
    let mut last_emitted = done_before + start;
    if total_known {
        emit_wheel_progress(on_event, last_emitted, total, true);
    }
    while let Some(chunk) = resp.chunk().await.map_err(|e| format!("传输中断：{e}"))? {
        if cancel.load(Ordering::Relaxed) {
            // **保留半成品**：这是显式缓存目录，下次从断点继续（区别于临时目录）
            file.flush().await.ok();
            return Err("已取消".into());
        }
        // 离线导入进行中 → 立即停笔让路：导入是用户主动动作且优先级更高，
        // 两个写者同时写同一轮子文件会互相破坏。外层等导入结束后会重查
        // 本地就绪（命中则复用导入的轮子，不再下载）
        if WHEELS_IMPORTING.load(Ordering::SeqCst) {
            file.flush().await.ok();
            return Err(WHEELS_YIELD_TO_IMPORT.into());
        }
        file.write_all(&chunk).await.map_err(|e| format!("写入失败：{e}"))?;
        written += chunk.len() as u64;
        if total_known {
            let abs = done_before + written;
            if abs.saturating_sub(last_emitted) >= 8 * 1024 * 1024 {
                last_emitted = abs;
                emit_wheel_progress(on_event, abs, total, true);
            }
        }
    }
    file.flush().await.map_err(|e| format!("写入失败：{e}"))?;
    // 完整性校验：期望大小已知时必须吻合（断点拼接错误在此暴露）
    if let Some(expect) = expected {
        if written != expect {
            return Err(format!(
                "下载不完整（{} / {}），重试将从断点续传",
                human_size(written),
                human_size(expect)
            ));
        }
    }
    emit_wheel_progress(on_event, done_before + written, total, total_known);
    Ok(written)
}

// ============================================================
// 依赖下载进度（从 uv 日志还原真实字节）
// ============================================================

/// 从 `Downloading torch (3.2GiB)` / `Downloaded torch` 还原**真实下载进度**的累加器。
///
/// ## 背景：为什么必须自己算
///
/// uv 在**非 TTY**（我们的 `Stdio::piped()`）下**不渲染进度条** ——
/// 实测（uv 0.12.24）管道模式的全部输出只有：
/// ```text
/// Downloading numpy (12.0MiB)
/// Downloading scipy (34.9MiB)
///  Downloaded fonttools
///  Downloaded scipy
/// ```
/// 即：**每行的 `Downloading` 带该包的目标体积，`Downloaded` 带完成时点**，
/// 但**没有任何中间百分比**。这就是此前进度条只能做"不确定态"的根本原因 ——
/// 不是没接上，而是后端从未产出过这个数。
///
/// ## 为什么不用"扫 uv 缓存目录"
///
/// 也实测过：项目已把 `UV_CACHE_DIR` 指向自有目录，且 `du` 能看到目录增长，
/// 但 **`std::fs::metadata().len()` 读到的是 0** ——
/// uv 用稀疏写入/延迟分配，实际占用与逻辑大小不一致（Windows 上尤其明显）。
/// 该口径不可靠，故不采用。
///
/// ## 口径与诚实性
///
/// - 总量 = **已播报 `Downloading` 的项**体积之和；完成量 = 收到 `Downloaded` 的项体积之和。
/// - uv **并行下载**，`Downloading` 会在几毫秒内连发（实测 6 个包集中在 4ms 内），
///   此时总量突然变大、完成量还是 0 → 百分比会**回退**。
///   进度条不允许回退，故对外**只发布单调不减的峰值**（`downloaded_bytes`）。
/// - 若某些包**从未播报体积**（如源码构建项），它们不会计入总量 ——
///   于是百分比天然是"已知部分"的进度，UI 需说明口径，不能宣称是全局精确值。
#[derive(Debug, Default)]
struct DownloadTally {
    /// 已播报体积的项：名称 → 字节数
    known: std::collections::HashMap<String, u64>,
    /// 已完成（收到 `Downloaded`）的项：名称 → 字节数
    finished: std::collections::HashMap<String, u64>,
    /// 对外发布的**单调峰值**（已下载字节）
    peak_downloaded: u64,
}

impl DownloadTally {
    /// 喂入一行子进程输出，返回若有意义的**新进度**（已下载, 总量）
    fn feed(&mut self, line: &str) -> Option<(u64, u64)> {
        let trimmed = line.trim();
        let mut changed = false;

        if let Some((name, bytes)) = parse_downloading_line(trimmed) {
            self.known.insert(normalize_pkg(&name), bytes);
            changed = true;
        } else if let Some(name) = parse_downloaded_line(trimmed) {
            let key = normalize_pkg(&name);
            // 该包若从未播报体积（日志被截断 / 格式变化），按 0 记账而不是猜一个数
            let bytes = self.known.get(&key).copied().unwrap_or(0);
            self.finished.insert(key, bytes);
            changed = true;
        }

        if !changed {
            return None;
        }

        let total: u64 = self.known.values().sum();
        let done: u64 = self.finished.values().sum();
        // 单调化：总量回退（理论上不该发生）或完成量回退都不允许
        self.peak_downloaded = self.peak_downloaded.max(done);
        Some((self.peak_downloaded, total))
    }
}

/// 包名规范化：uv 的 `Downloading` / `Downloaded` 写法可能不完全一致
/// （前者可能是 `scipy`，后者可能是 `scipy-1.18.1-...whl`），
/// 统一取小写并按非字母数字切出**首段**作为键，避免同一包被记成两个。
fn normalize_pkg(name: &str) -> String {
    let base = name
        .rsplit(['/', '\\'])
        .next()
        .unwrap_or(name)
        .trim()
        .to_ascii_lowercase();
    // 去掉版本与扩展名：`scipy-1.18.1-cp313-...whl` → `scipy`
    let stem = base
        .split(['-', '_', '.'])
        .next()
        .unwrap_or(&base);
    // 纯字母数字的包名首段（`g2p-en` → `g2p`）
    stem.chars()
        .take_while(|c| c.is_ascii_alphanumeric())
        .collect()
}

/// `Downloading torch (3.2GiB)` → ("torch", 3435973836)
///
/// 容忍前后空白：uv 的**完成行**形如 `" Downloaded torch"`（带前导空格，
/// 用于与进度条前缀对齐），解析器需自行 trim 而不依赖调用方。
fn parse_downloading_line(line: &str) -> Option<(String, u64)> {
    let rest = line.trim().strip_prefix("Downloading ")?;
    let open = rest.rfind('(')?;
    let close = rest.rfind(')')?;
    if close <= open {
        return None;
    }
    let name = rest[..open].trim();
    let size = rest[open + 1..close].trim();
    if name.is_empty() {
        return None;
    }
    Some((name.to_string(), parse_size_bytes(size)?))
}

/// `" Downloaded torch"` → "torch"（uv 的完成行带前导空格）
fn parse_downloaded_line(line: &str) -> Option<String> {
    let rest = line.trim().strip_prefix("Downloaded ")?;
    let name = rest.trim();
    if name.is_empty() {
        None
    } else {
        Some(name.to_string())
    }
}

/// 体积文本 → 字节。`3.2GiB` / `12.0MiB` / `1.2 MB` / `512B`。
fn parse_size_bytes(text: &str) -> Option<u64> {
    let t = text.trim();
    let split = t.find(|c: char| !c.is_ascii_digit() && c != '.')?;
    let (num, unit) = t.split_at(split);
    let value: f64 = num.parse().ok()?;
    if !value.is_finite() || value < 0.0 {
        return None;
    }
    let mult: f64 = match unit.trim().to_ascii_lowercase().as_str() {
        "b" => 1.0,
        "k" | "kb" | "kib" => 1024.0,
        "m" | "mb" | "mib" => 1024.0 * 1024.0,
        "g" | "gb" | "gib" => 1024.0 * 1024.0 * 1024.0,
        "t" | "tb" | "tib" => 1024.0 * 1024.0 * 1024.0 * 1024.0,
        _ => return None,
    };
    Some((value * mult) as u64)
}

/// 跑一条 uv 命令，逐行回传日志；返回是否成功
fn run_uv(
    args: &[&str],
    cancel: &AtomicBool,
    on_event: &Channel<RuntimeEvent>,
) -> Result<(), String> {
    run_uv_with(args, cancel, on_event, true)
}

/// [`run_uv`] 的可调变体：`emit_progress = false` 时只回传日志、不发进度事件。
///
/// 用途：GPU 轮子由应用自己下载（字节级进度）之后的**本地安装**步骤 ——
/// 轮子已在本地，uv 只装几秒的小依赖；若放行它的小总量进度，总进度条会从
/// ~100% 跳回 0% 再瞬间冲满，读作"进度回退"。
fn run_uv_with(
    args: &[&str],
    cancel: &AtomicBool,
    on_event: &Channel<RuntimeEvent>,
    emit_progress: bool,
) -> Result<(), String> {
    let mut cmd = Command::new(uv_exe());
    cmd.args(args);
    apply_uv_env(&mut cmd);
    cmd.stdout(Stdio::piped()).stderr(Stdio::piped());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW：不弹黑框
    }

    let mut child = cmd
        .spawn()
        .map_err(|e| format!("启动 uv 失败：{e}"))?;

    let stdout = child.stdout.take();
    let stderr = child.stderr.take();

    // 两个流各自起线程逐行推送，避免管道写满导致子进程阻塞。
    //
    // ⚠️ **进度行走 stderr，不是 stdout**（实测得出）：
    // `uv pip install ... 1>/dev/null` 时，`Downloading` / `Downloaded`
    // 等仍在 stderr 里。故累加器挂在 stderr 线程上 ——
    // 挂在 stdout 会一个样本都收不到（初版实现即踩此坑）。
    //
    // 累加器用共享单例喂入**两个流**：`DownloadTally` 以包名为 HashMap 键，
    // 同一行喂两次结果相同（幂等），因此不必赌"进度行到底在哪个流" ——
    // 某个 uv 版本把进度行改到 stdout 也依然成立。
    let tally = Arc::new(Mutex::new(DownloadTally::default()));

    /// 把一行喂给累加器，若产生新进度则推送 Progress 事件
    fn feed_progress(
        tally: &Mutex<DownloadTally>,
        line: &str,
        on_event: &Channel<RuntimeEvent>,
    ) {
        let maybe = {
            let mut guard = match tally.lock() {
                Ok(g) => g,
                Err(poisoned) => poisoned.into_inner(),
            };
            guard.feed(line)
        };
        if let Some((downloaded, total)) = maybe {
            if total > 0 {
                let percent = ((downloaded as f64 / total as f64) * 100.0).min(100.0) as f32;
                let _ = on_event.send(RuntimeEvent::Progress {
                    downloaded,
                    total,
                    percent,
                    source: "deps",
                });
            }
        }
    }

    let ev_out = on_event.clone();
    let tally_out = Arc::clone(&tally);
    let h1 = stdout.map(|s| {
        std::thread::spawn(move || {
            for_each_line_lossy(std::io::BufReader::new(s), |line| {
                if emit_progress {
                    feed_progress(&tally_out, &line, &ev_out);
                }
                let _ = ev_out.send(RuntimeEvent::Log { line });
            });
        })
    });

    let ev_err = on_event.clone();
    let tally_err = Arc::clone(&tally);
    let h2 = stderr.map(|s| {
        std::thread::spawn(move || {
            for_each_line_lossy(std::io::BufReader::new(s), |line| {
                // uv 的进度行实际走 stderr（见上方说明）
                if emit_progress {
                    feed_progress(&tally_err, &line, &ev_err);
                }
                let _ = ev_err.send(RuntimeEvent::Log { line });
            });
        })
    });

    // 轮询子进程，兼顾取消
    let status = loop {
        if cancel.load(Ordering::Relaxed) {
            let _ = child.kill();
            let _ = child.wait();
            return Err("已取消".into());
        }
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) => std::thread::sleep(std::time::Duration::from_millis(200)),
            Err(e) => return Err(format!("等待 uv 进程失败：{e}")),
        }
    };

    if let Some(h) = h1 {
        let _ = h.join();
    }
    if let Some(h) = h2 {
        let _ = h.join();
    }

    if status.success() {
        Ok(())
    } else {
        Err(format!(
            "uv 命令失败（退出码 {:?}）：{}",
            status.code(),
            args.join(" ")
        ))
    }
}

/// 安装某引擎所需的环境：uv → Python → 环境 venv → 推理依赖（阻塞流程）。
/// 依赖集合相同的引擎会落到同一个环境目录，天然共用、不重复下载。
fn setup_env(
    spec: &EnvSpec,
    cancel: &AtomicBool,
    on_event: &Channel<RuntimeEvent>,
) -> Result<(), String> {
    if !python_ready() {
        let _ = on_event.send(RuntimeEvent::Stage {
            stage: "python".into(),
            message: format!("正在下载自带的 Python {} 环境…", spec.python),
        });
        run_uv(&["python", "install", spec.python], cancel, on_event)?;
    }

    if !venv_ready(spec) {
        let _ = on_event.send(RuntimeEvent::Stage {
            stage: "venv".into(),
            message: format!("正在创建「{}」（Python {}）…", spec.label, spec.python),
        });
        let env_arg = env_dir(spec).to_string_lossy().to_string();
        run_uv(
            &["venv", "--python", spec.python, &env_arg],
            cancel,
            on_event,
        )?;
    }

    // torch 规格对齐：**独立于依赖清单**。旧环境可能"依赖齐全"（deps_ready 短路）
    // 但 torch 是错误规格（CPU 版 / 版本不符官方 pyproject）——用户点「安装 / 补齐」
    // 时必须能被修正，而不是被 deps_ready 短路掉。已对齐时此步零成本跳过。
    if !torch_ready(spec) {
        let python_arg = env_python(spec).to_string_lossy().to_string();
        install_pytorch(&python_arg, cancel, on_event)?;
        write_torch_spec_marker(spec)?;
    }

    if !deps_ready(spec) {
        let python_arg = env_python(spec).to_string_lossy().to_string();

        if spec.source_repo.is_some() {
            // 官方实现：源码安装（推理代码在仓库里）
            let src = src_dir(spec);
            let src_arg = src.to_string_lossy().to_string();

            let _ = on_event.send(RuntimeEvent::Stage {
                stage: "deps".into(),
                message: format!(
                    "正在安装「{}」官方依赖（源码安装，首次较慢；已缓存的包不会重复下载）…",
                    spec.label
                ),
            });
            run_uv(
                &["pip", "install", "--python", &python_arg, "-e", &src_arg],
                cancel,
                on_event,
            )?;

            // 依赖装完后写入统一入口脚本（也是"就绪"的判据）
            write_entry_script(spec)?;
        } else if !spec.packages.is_empty() {
            let _ = on_event.send(RuntimeEvent::Stage {
                stage: "deps".into(),
                message: format!(
                    "正在为「{}」安装推理依赖（{}）…",
                    spec.label,
                    spec.packages.join(" + ")
                ),
            });
            let mut args: Vec<&str> = vec!["pip", "install", "--python", &python_arg];
            args.extend_from_slice(spec.packages);
            run_uv(&args, cancel, on_event)?;
        }

        // 附加依赖（如 IndexTTS-2.5 的日语 G2P 组件）—— 两个安装分支之后统一补齐
        install_extra_packages(spec, cancel, on_event)?;
    }

    Ok(())
}

/// 是否检测到 NVIDIA 显卡（决定装 CUDA 版还是 CPU 版 PyTorch）。
///
/// 2026-11-21 修复：原先这里只裸调 PATH 上的 `nvidia-smi`，nvidia-smi 不在
/// PATH（Windows 默认装在 System32/NVSMI 目录）的 N 卡机器会被误判为无卡，
/// **静默装成 CPU 版 torch**。现在统一委托 `hardware.rs` 的三级降级检测
/// （nvidia-smi 多路径 → 注册表 → DXGI），与硬件页结论同源。
fn has_nvidia_gpu() -> bool {
    crate::hardware::has_nvidia_gpu()
}

/// GPU 检测结果按进程缓存：`status()` 会被 UI 反复调用，别每次都做全套探测。
/// GPU 是否存在在应用生命周期内不会变化，缓存是安全的。
fn has_nvidia_gpu_cached() -> bool {
    static CACHE: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
    *CACHE.get_or_init(has_nvidia_gpu)
}

/// 本机 NVIDIA 显存（GB，取最大的一块卡）；无 N 卡或检测失败返回 None。进程内缓存。
///
/// 供 HTTP 型模型（GSV / Breeze）的适配器做**分档建议**用 —— 它们的推理跑在
/// 用户自己启动的服务里，工作台代码够不着运行参数，但可以按显存告诉用户
/// "该用哪档启动参数"（如 Breeze 的 eager 7.7GiB vs fast path 14.4GiB）。
pub fn nvidia_vram_gb_cached() -> Option<f64> {
    // 只缓存成功结果；首次失败（驱动未就绪/瞬时错误）不写入缓存，
    // 否则整个进程生命周期都会误报“无 N 卡/未知显存”。
    static CACHE: std::sync::OnceLock<f64> = std::sync::OnceLock::new();
    if let Some(v) = CACHE.get() {
        return Some(*v);
    }
    let mib = crate::hardware::nvidia_max_vram_mb()?;
    if mib == 0 {
        return None;
    }
    let gb = (mib as f64 / 1024.0 * 10.0).round() / 10.0;
    let _ = CACHE.set(gb);
    Some(gb)
}

/// 当前机器期望的 torch 规格（与 [`install_pytorch`] 的安装结果一一对应）。
/// 内容写入标记文件做**内容校验**：规格变化（如 GPU 机器从 CPU 版升级到 cu128）
/// 或标记缺失都会让「安装 / 补齐」重新对齐 torch —— 与 `extra_deps` 标记同一模式。
fn expected_torch_spec() -> &'static str {
    if has_nvidia_gpu_cached() {
        "torch==2.8.*+cu128\ntorchaudio==2.8.*+cu128"
    } else {
        "torch==2.8.*\ntorchaudio==2.8.*"
    }
}

/// torch 规格标记文件（内容 = [`expected_torch_spec`]）
fn torch_spec_marker(spec: &EnvSpec) -> PathBuf {
    env_dir(spec).join(".mtts_torch.txt")
}

/// 环境里的 torch 是否与当前机器的期望规格一致。
///
/// **刻意不并入 `deps_ready`**：torch 不符只影响速度（CPU 版也能合成），
/// 不该把已能用的合成拦下来；它只影响「安装」流程与状态页的提示文案。
fn torch_ready(spec: &EnvSpec) -> bool {
    std::fs::read_to_string(torch_spec_marker(spec))
        .map(|s| s.trim_end() == expected_torch_spec())
        .unwrap_or(false)
}

fn write_torch_spec_marker(spec: &EnvSpec) -> Result<(), String> {
    std::fs::write(torch_spec_marker(spec), expected_torch_spec())
        .map_err(|e| format!("写入 torch 规格标记失败：{e}"))
}

/// 源码仓库是否已就绪（解压完成判据：目录非空）
fn repo_ready(spec: &EnvSpec) -> bool {
    spec.source_repo.is_some() && dir_has_content(&src_dir(spec))
}

/// 解压 GitHub 仓库 zip 到源码目录（自动剥离 `repo-main/` 顶层目录）
fn extract_repo_zip(spec: &EnvSpec, zip_path: &Path) -> Result<(), String> {
    let file = std::fs::File::open(zip_path).map_err(|e| format!("打开源码包失败：{e}"))?;
    let mut archive = zip::ZipArchive::new(file).map_err(|e| format!("解析源码包失败：{e}"))?;
    let dst = src_dir(spec);
    std::fs::create_dir_all(&dst).map_err(|e| format!("创建源码目录失败：{e}"))?;

    for index in 0..archive.len() {
        let mut entry = archive
            .by_index(index)
            .map_err(|e| format!("读取源码包条目失败：{e}"))?;
        // enclosed_name 防路径穿越
        let Some(raw) = entry.enclosed_name() else {
            continue;
        };
        // 剥离 GitHub zip 的顶层目录
        let rel: PathBuf = raw.components().skip(1).collect();
        if rel.as_os_str().is_empty() {
            continue;
        }
        let target = dst.join(&rel);
        if entry.is_dir() {
            std::fs::create_dir_all(&target).map_err(|e| format!("创建目录失败：{e}"))?;
        } else {
            if let Some(parent) = target.parent() {
                std::fs::create_dir_all(parent).map_err(|e| format!("创建目录失败：{e}"))?;
            }
            let mut out =
                std::fs::File::create(&target).map_err(|e| format!("写出源码失败：{e}"))?;
            std::io::copy(&mut entry, &mut out).map_err(|e| format!("解压源码失败：{e}"))?;
        }
    }
    let _ = std::fs::remove_file(zip_path);
    Ok(())
}

/// 降噪模块正文（编译期内嵌仓库 `engine/mtts_engine/denoise.py`）。
///
/// 打包后的应用不一定带着 `engine/` 资源目录；用 `include_str!` 把**同一份源码**
/// 直接编进二进制，安装/合成时落到运行时源码目录，避免维护两份实现。
const DENOISE_MODULE: &str = include_str!("../../../engine/mtts_engine/denoise.py");
const DENOISE_MODULE_NAME: &str = "mtts_denoise.py";
/// 音色对齐模块（候选择优 + 零相位包络 EQ），同样编译期内嵌。
const TIMBRE_MODULE: &str = include_str!("../../../engine/mtts_engine/timbre.py");
const TIMBRE_MODULE_NAME: &str = "mtts_timbre.py";

/// 某环境对应的入口脚本正文（无入口脚本的环境返回 None）
fn entry_script_body(spec: &EnvSpec) -> Option<&'static str> {
    match spec.id {
        "pytorch-tts-py310" => Some(INDEX_ENTRY_SCRIPT),
        "pytorch-tts-dots-py310" => Some(DOTS_ENTRY_SCRIPT),
        _ => None,
    }
}

/// 写入统一形状的合成入口脚本（各家引擎的 API 差异都在这里抹平，
/// 应用侧只依赖 `--ref/--text/--out/--model-dir` 这一套参数）
fn write_entry_script(spec: &EnvSpec) -> Result<(), String> {
    let Some(name) = spec.entry_script else {
        return Ok(());
    };
    let Some(body) = entry_script_body(spec) else {
        return Ok(());
    };
    let path = src_dir(spec).join(name);
    std::fs::write(&path, body).map_err(|e| format!("写入入口脚本失败：{e}"))?;
    write_support_modules(spec)
}

/// 把降噪 / 音色对齐模块写入运行时源码目录（IndexTTS 与 dots.tts 两个环境都需要）
fn write_support_modules(spec: &EnvSpec) -> Result<(), String> {
    if !matches!(spec.id, "pytorch-tts-py310" | "pytorch-tts-dots-py310") {
        return Ok(());
    }
    for (name, body) in [(DENOISE_MODULE_NAME, DENOISE_MODULE),
                         (TIMBRE_MODULE_NAME, TIMBRE_MODULE)] {
        std::fs::write(src_dir(spec).join(name), body)
            .map_err(|e| format!("写入 {name} 失败：{e}"))?;
    }
    Ok(())
}

/// 保证落盘的入口脚本 + 降噪/音色模块与当前应用版本一致（内容不同才重写）。
///
/// 入口脚本只在**安装时**写入，而它身上的缺陷（如 2026-11-07 的"退出码 120"
/// 收尾问题）修好后，旧环境不该被迫重装几 GB 依赖才能拿到 —— 合成前对比内容，
/// 不一致就地重写。应用生成的文件，覆盖是安全的（文件头注明勿手改）。
fn ensure_entry_script(spec: &EnvSpec) {
    let Some(name) = spec.entry_script else {
        return;
    };
    let Some(body) = entry_script_body(spec) else {
        return;
    };
    let path = src_dir(spec).join(name);
    if !std::fs::read_to_string(&path).map(|c| c == body).unwrap_or(false) {
        if let Err(e) = std::fs::write(&path, body) {
            // 写失败不阻断合成：旧脚本 + 产物完整性兜底判定仍能工作
            eprintln!("更新入口脚本失败（沿用旧脚本）：{e}");
        }
    }
    // 支撑模块独立于入口脚本比对：入口脚本已是新版但模块缺失（旧安装/手工清理）
    // 时也要补上，否则试听会静默退回「不降噪 / 不做音色对齐」。
    if matches!(spec.id, "pytorch-tts-py310" | "pytorch-tts-dots-py310") {
        for (name, body) in [(DENOISE_MODULE_NAME, DENOISE_MODULE),
                             (TIMBRE_MODULE_NAME, TIMBRE_MODULE)] {
            let dp = src_dir(spec).join(name);
            if !std::fs::read_to_string(&dp).map(|c| c == body).unwrap_or(false) {
                if let Err(e) = std::fs::write(&dp, body) {
                    eprintln!("更新 {name} 失败（本次试听将跳过对应优化）：{e}");
                }
            }
        }
    }
}

/// IndexTTS-2.5 的官方调用形状（来源：IndexTeam/IndexTTS-2.5 模型卡示例）
///
/// ## 为什么结尾是 `os._exit` 而不是正常 return（2026-11-07 实测）
///
/// IndexTTS-2.5 装载十余 GB 权重后，Python 解释器的**收尾阶段**（Py_FinalizeEx：
/// flush 标准流、析构模块）可能失败 —— CPython 规定此时进程退出码为 **120**，
/// 且 stdout 缓冲里最后的输出（"wav file saved"/"[mt] done"）会被整体丢弃。
/// 表现就是：合成明明成功（wav 完整），调用方却看到"退出码 120、无 traceback"
/// （2026-11-07 用户试听实测）。因此在合成结束后显式 flush 并 `os._exit`，
/// 让退出码**如实**表达"产物写没写出来"，不再经过不可靠的解释器收尾。
const INDEX_ENTRY_SCRIPT: &str = r#"# -*- coding: utf-8 -*-
"""MultiTTS Studio 生成的 IndexTTS-2.5 合成入口（统一 CLI 形状）。

由应用写出，重新安装会被覆盖，请勿手改。
"""
import argparse
import errno
import gc
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path


def flush_std() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:
            pass


# 模型装载撞上「系统提交内存不足」时的总尝试次数，以及每次重试前的等待秒数。
# Windows 的页面文件是按需扩大的：提交额度（RAM + 页面文件）被占满时系统才开始
# 扩容，扩容期间所有内存申请一律被拒（os error 1455，系统日志 Application Popup
# 事件 26 "Virtual Memory Minimum Too Low"）。2026-12-05 实测：装载语义模型时撞上
# 一次，3 分钟后重跑即正常 —— 与模型/代码无关，等扩容完成再试即可。
COMMIT_RETRIES = 3
COMMIT_RETRY_WAIT_S = (10, 30)


def is_commit_shortage(exc) -> bool:
    """判断异常是否为「系统提交内存（RAM + 页面文件）额度耗尽」。

    同一种系统状态有多种表现：safetensors 把 io::Error 转成只带文本的 OSError
    （"…(os error 1455)"，不带 errno 属性）；Windows API 直出的 OSError
    （winerror 1455 / errno ENOMEM）；torch 的 CPU 分配器把 bad_alloc 包成
    RuntimeError（"DefaultCPUAllocator: not enough memory"）。
    显存不足（CUDA out of memory）不算 —— 那是显存问题，等页面文件扩容无济于事。
    """
    if isinstance(exc, MemoryError):
        return True
    text = str(exc)
    if "CUDA out of memory" in text:
        return False
    if getattr(exc, "winerror", None) == 1455 or getattr(exc, "errno", None) == errno.ENOMEM:
        return True
    return ("os error 1455" in text
            or "页面文件太小" in text  # 中文 Windows 的本地化文案
            or "paging file is too small" in text
            or "Allocator: not enough memory" in text)


# IndexTTS-2.5 构造模型时加载的辅助模型（相对 <model-dir>/hf_cache）。
# 与应用 Rust 侧 download.rs 的 INDEX_AUX_REPOS 是同一份清单：应用会在启动本脚本前
# 把缺的文件补齐（带进度、可续传），这里只做最后一道确认 —— 官方 infer_v2_5.py
# 发现文件缺失时会在**本进程里**静默联网下载（约 4.7GB，界面只剩一条不动的进度），
# 2026-12-05 用户实测即「试听卡住」。宁可在这里给出可操作的提示。
# ⚠️ 以下 check_aux_models / find_ffmpeg / ensure_readable_ref 与语料批量脚本
# （engine/mtts_engine/sources.py 的 INDEX_BATCH_SCRIPT）是同一段实现的两份拷贝，
# 两边脚本都刻意自包含（不 import mtts_engine 包）；改其中一份必须同步另一份。
AUX_MODEL_FILES = (
    "w2v-bert-2.0/config.json",
    "w2v-bert-2.0/model.safetensors",
    "w2v-bert-2.0/preprocessor_config.json",
    "campplus_cn_common.bin",
    "bigvgan/config.json",
    "bigvgan/bigvgan_generator.pt",
)


def check_aux_models(model_dir):
    """确认辅助模型齐备；缺失时打印清单并抛错，绝不触发联网下载。"""
    cache = Path(model_dir) / "hf_cache"
    missing = []
    for rel in AUX_MODEL_FILES:
        p = cache / rel
        try:
            ok = p.is_file() and p.stat().st_size > 0
        except OSError:
            ok = False
        if not ok:
            missing.append(rel)
    if missing:
        print("[mt] 辅助模型不完整，缺少：" + "、".join(missing))
        print("[mt] 请重新点一次「合成试听」（应用会自动补齐后再合成），"
              "或在设置页重新下载 IndexTTS-2.5 权重")
        # 最后一行保持精简：Rust 侧取 stderr 最后一行作为失败提示
        raise RuntimeError(f"辅助模型不完整（缺 {len(missing)} 个文件），详见上方日志")


# libsndfile（soundfile）读不了的格式要靠 ffmpeg 解码。候选顺序与
# engine/mtts_engine/util.py::find_ffmpeg 一致：显式环境变量 → PATH → 常见分发目录
# （Windows 上这些桌面软件会随包分发 ffmpeg）。
FFMPEG_TIMEOUT_S = 1800  # 单次解码上限：异常文件不能把试听永久挂住


def find_ffmpeg():
    """定位 ffmpeg；找不到返回 None（由调用方给出人话提示，不在这里抛错）。"""
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    explicit = os.environ.get("MTTS_FFMPEG", "").strip()
    if explicit and Path(explicit).is_file():
        return explicit
    hit = shutil.which("ffmpeg")
    if hit:
        return hit
    candidates = [
        # B 站客户端按用户目录展开，不写死用户名
        os.path.join(os.environ.get("APPDATA") or "", "bilibili", "ffmpeg", exe),
        "C:/Users/LY/Desktop/LosslessCut-win-x64/resources/" + exe,
        "C:/Users/LY/Desktop/Topaz Video AI/App/Topaz Video AI/" + exe,
    ]
    # ffprobe 同目录：LosslessCut 这类分发把 ffmpeg / ffprobe 放在一起
    for probe in (os.environ.get("MTTS_FFPROBE", "").strip(), shutil.which("ffprobe") or ""):
        if probe:
            candidates.append(str(Path(probe).with_name(exe)))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def _remove_quietly(path):
    """删临时文件；不存在或被占用都忽略。"""
    try:
        os.remove(path)
    except OSError:
        pass


def ensure_readable_ref(path, cache_dir):
    """参考音频准入第 0 步：确认 libsndfile 能读；读不了就用 ffmpeg 解成 WAV。

    以 soundfile 能否打开为准（而不是看扩展名）：下游降噪、音色对齐与 IndexTTS 的
    librosa.load 全部经由 libsndfile —— 这里能读 = 下游都能读。
    wav / mp3 / flac / ogg 原样返回（零改动）；m4a / aac / wma / mp4 / mkv 等
    解成 WAV 后返回缓存路径。返回 (路径, 说明文字或 None)。

    解码**只解码，不做任何有损处理**：不加 -ar / -ac（保持原生采样率与声道），
    输出 32-bit 线性 PCM（整数格式，播放器兼容性与 16-bit WAV 相同）：
    - m4a 里若本就是无损编码（ALAC 16/24-bit、PCM），解出来与源**逐样本一致**；
    - 有损编码（AAC / MP3 等）的解码器输出是 32-bit float（24 位尾数），写成 32-bit
      整数只保留到第 31 位（误差 ≤ 2^-31，约 -186 dBFS），低于 float 自身的分辨率。
    注意 m4a 常见的 AAC 本身是有损编码：解码不会让它「变无损」，但也不会再引入新损失。
    （2026-12-05 实测：24-bit 输出时 ffmpeg 3.0.1 的 float→int 是截断，误差恰为
    24-bit 的 1 个 LSB；改 32-bit 后该项误差消失。）
    """
    import soundfile as sf
    src = Path(path)
    reason = ""
    try:
        with sf.SoundFile(str(src)) as f:
            if f.frames > 0:
                return str(src), None  # libsndfile 直接可读：原样使用
        reason = "文件里没有音频帧"
    except Exception as e:  # noqa: BLE001 - 任何打开失败都走解码
        # libsndfile 的报错带完整路径与换行，压成一句再进日志
        reason = " ".join(str(e).split())
    print(f"[mt] reference: libsndfile 无法直接读取 {src.name}（{reason}），改用 ffmpeg 解码")

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError(
            f"参考音频 {src.name} 的格式需要 ffmpeg 解码（libsndfile 不支持该格式），"
            "但找不到 ffmpeg。请安装 ffmpeg 到 PATH，或用环境变量 MTTS_FFMPEG "
            "指向 ffmpeg.exe；也可以先把该文件另存为 wav 再试听。")

    # 按源文件内容哈希缓存：同一个文件再试听不重复解码，源文件被替换后自动重解
    digest = hashlib.sha256()
    with open(src, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    out = Path(cache_dir) / f"{src.stem[:40]}.{digest.hexdigest()[:16]}.wav"
    if out.is_file() and out.stat().st_size > 44:
        info = sf.info(str(out))
        return str(out), (f"命中解码缓存：{info.samplerate} Hz / {info.channels} 声道 / "
                          f"{info.subtype} / {info.duration:.2f} 秒")
    Path(cache_dir).mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f"{out.stem}.{os.getpid()}.tmp.wav")
    # 只解码、不重采样、不混单声道；-map 0:a:0 取第一条音轨（视频文件同样适用）。
    # pcm_s32le：整数 PCM 里精度最高的常见格式，有损/无损编码的解码结果都原样保留
    cmd = [ffmpeg, "-v", "error", "-nostdin", "-y", "-i", str(src),
           "-map", "0:a:0", "-vn", "-sn", "-dn",
           "-c:a", "pcm_s32le", "-f", "wav", str(tmp)]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, timeout=FFMPEG_TIMEOUT_S,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        _remove_quietly(tmp)
        raise RuntimeError(f"ffmpeg 解码 {src.name} 超时（{FFMPEG_TIMEOUT_S} 秒），已中止")
    if proc.returncode != 0 or not tmp.is_file() or tmp.stat().st_size <= 44:
        _remove_quietly(tmp)
        err = " ".join(proc.stderr.decode("utf-8", "replace").split())
        raise RuntimeError(
            f"ffmpeg 解码 {src.name} 失败（退出码 {proc.returncode}）：{err[-300:]}")
    info = sf.info(str(tmp))
    if info.frames <= 0:
        _remove_quietly(tmp)
        raise RuntimeError(f"{src.name} 里没有可用的音频轨（解不出任何音频帧）")
    os.replace(tmp, out)
    note = (f"已解码为 {info.subtype} WAV：{info.samplerate} Hz / {info.channels} 声道 / "
            f"{info.duration:.2f} 秒（原生采样率与声道，未重采样）")
    return str(out), note


def load_denoise_module(engine_dir):
    """按文件路径加载 engine/mtts_engine/denoise.py（零新增依赖）。

    不 import mtts_engine 包本身：试听 venv 只保证 numpy/scipy/soundfile/torch，
    包内其它模块可能依赖更多东西；按路径加载单文件最稳。
    """
    here = Path(__file__).resolve().parent
    candidates = []
    if engine_dir:
        candidates.append(Path(engine_dir) / "mtts_engine" / "denoise.py")
    env_dir = os.environ.get("MTTS_ENGINE_DIR")
    if env_dir:
        candidates.append(Path(env_dir) / "mtts_engine" / "denoise.py")
    candidates += [here / "mtts_denoise.py",  # 应用安装/合成时写入的同目录副本
                   here / "mtts_engine" / "denoise.py",
                   here / "denoise.py"]
    for p in candidates:
        try:
            if not p.is_file():
                continue
            spec = importlib.util.spec_from_file_location("mtts_denoise", str(p))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
        except Exception as e:  # noqa: BLE001 - 换下一个候选，不阻断合成
            print(f"[mt] denoise module unavailable at {p}: {e}")
    return None


def load_timbre_module(engine_dir):
    """按文件路径加载 engine/mtts_engine/timbre.py（音色对齐，零新增依赖）。"""
    here = Path(__file__).resolve().parent
    candidates = []
    if engine_dir:
        candidates.append(Path(engine_dir) / "mtts_engine" / "timbre.py")
    env_dir = os.environ.get("MTTS_ENGINE_DIR")
    if env_dir:
        candidates.append(Path(env_dir) / "mtts_engine" / "timbre.py")
    candidates += [here / "mtts_timbre.py",  # 应用内嵌分发的同目录副本
                   here / "mtts_engine" / "timbre.py", here / "timbre.py"]
    for p in candidates:
        try:
            if not p.is_file():
                continue
            spec = importlib.util.spec_from_file_location("mtts_timbre", str(p))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
        except Exception as e:  # noqa: BLE001
            print(f"[mt] timbre module unavailable at {p}: {e}")
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="IndexTTS-2.5 synth entry")
    parser.add_argument("--ref", required=True, help="reference audio")
    parser.add_argument("--text", required=True, help="text to synthesize")
    parser.add_argument("--out", required=True, help="output wav")
    parser.add_argument("--model-dir", required=True, help="checkpoints dir")
    parser.add_argument("--lang", default="ZH")
    parser.add_argument("--device", default="auto")
    parser.add_argument("--duration-factor", type=float, default=1.0)
    parser.add_argument(
        "--accel",
        default="auto",
        help="GPT2 加速引擎（静态 KV cache）：auto=按显存自动（>=12GB 开）；on/off 强制",
    )
    parser.add_argument("--engine-dir", default=None,
                        help="engine/ 目录（含 mtts_engine/denoise.py）")
    parser.add_argument("--denoise", default="auto", choices=("auto", "on", "off"),
                        help="参考音频/产物降噪：auto=跟随 MTTS_DENOISE（默认开启）")
    parser.add_argument("--timbre-match", default="auto", choices=("auto", "on", "off"),
                        help="音色对齐（候选择优 + 零相位包络 EQ）：auto=跟随 MTTS_TIMBRE_MATCH（默认开启）")
    parser.add_argument("--candidates", type=int, default=None,
                        help="音色候选择优个数（默认 3；1=只做包络对齐）")
    parser.add_argument("--emo-alpha", type=float, default=None,
                        help="情感参考强度 0~1；缺省按参考音频质量自动降级")
    args = parser.parse_args()

    # stdout/stderr 统一为 UTF-8：Windows 管道默认用本地编码（GBK），
    # 遇到 emoji/特殊字符会在缓冲区 flush 时抛 UnicodeEncodeError ——
    # 若发生在解释器收尾阶段就表现为退出码 120 且日志缺失。
    # 调用方（Rust）按 UTF-8 逐行读取，两侧编码必须一致。
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    # engine/ 目录也入 sys.path：timbre.py 按文件路径加载时没有包上下文，
    # 其声纹评分项需要绝对导入 mtts_engine.speaker（2026-11-22 新增）。
    if args.engine_dir and args.engine_dir not in sys.path:
        sys.path.insert(0, args.engine_dir)
    # ── 自动降噪（默认开启）──────────────────────────────────────
    # IndexTTS-2.5 的 `_load_and_cut_audio` 只做 librosa.load + 15s 截断，
    # 参考音频里的背景声会被 wav2vec2-BERT / CAMPPlus / ref_mel 一并当作音色条件。
    # 因此**必须在克隆前净化参考音频**，再对产物做轻量后处理。
    # 模块始终加载：即使 --denoise off，音色 EQ 之后仍需要 post_clean 收尾
    dn = load_denoise_module(args.engine_dir)
    denoise_on = dn is not None and args.denoise != "off" and (
        args.denoise == "on" or dn.enabled()
    )
    print(f"[mt] denoise={'on' if denoise_on else 'off'} module={'ok' if dn else 'missing'}")
    if args.denoise != "off" and not denoise_on:
        print("[mt] denoise skipped: 模块缺失或 MTTS_DENOISE 已禁用（原样合成）")
    # 音色对齐：零样本克隆会把频谱包络拉向模型先验（实测 300~1600Hz 缺 3~5dB、
    # F0 随机漂移 2 半音以上）。用多种子候选择优 + 限幅零相位 EQ 修正。
    tm = load_timbre_module(args.engine_dir)
    timbre_on = tm is not None and args.timbre_match != "off" and (
        args.timbre_match == "on" or tm.enabled()
    )
    n_cand = 1
    if timbre_on:
        n_cand = int(args.candidates) if args.candidates else tm.candidates()
        n_cand = max(1, min(5, n_cand))
    print(f"[mt] timbre={'on' if timbre_on else 'off'} candidates={n_cand} "
          f"module={'ok' if tm else 'missing'}")
    try:
        import torch
        from indextts.infer_v2_5 import IndexTTS2

        cfg = os.path.join(args.model_dir, "config.yaml")
        device = None if args.device.lower() in ("auto", "") else args.device.lower()
        use_bf16 = args.device.lower() != "cpu"

        # ── 按显存分档选择推理配置（不同显卡各自的优化点）──
        # 实测基线（RTX 4060 Laptop 8GB，bf16 + 低显存自动分块 + 1 束搜索）：
        # GPT 段 ~2s / 整句 ~14s（RTF ~3）；CPU 同句 72s。bf16 与低显存分块由
        # 构造器自动处理，这里决定的是加速引擎与束搜索。
        vram_gb = 0.0
        if torch.cuda.is_available() and device != "cpu":
            vram_gb = torch.cuda.get_device_properties(0).total_memory / 1024 ** 3
        # 加速引擎（GPT2 静态 KV cache）：生成段显著提速，但会**预分配**更多显存；
        # <12GB 的卡保持关闭 —— 低显存模式已自动分块，再预分配易 OOM。
        # （官方未给最低显存数值，>=12GB 自动开启属本项目建议，可用 --accel off 关闭）
        if args.accel.lower() == "on":
            use_accel = True
        elif args.accel.lower() == "off":
            use_accel = False
        else:
            use_accel = device != "cpu" and vram_gb >= 12.0

        # ── 辅助模型完整性确认（缺失即给出明确提示，不让 IndexTTS 静默联网下载）──
        check_aux_models(args.model_dir)

        # ── 参考音频准入第 0 步：格式可读性 ──
        # 放在装载模型**之前**：解码失败（例如找不到 ffmpeg）不必白等一分钟、
        # 白占十几 GB 内存把模型装完才发现。m4a 等格式在这一步解成 WAV，
        # 之后降噪 / 音色对齐 / IndexTTS 拿到的都是 libsndfile 可读的路径。
        ref_src, ref_note = ensure_readable_ref(
            args.ref, Path(args.out).with_name(".ref_wav"))
        if ref_note:
            print(f"[mt] reference: {Path(args.ref).name} -> {ref_src}")
            print(f"[mt] reference: {ref_note}")

        # ── 模型装载：对「系统提交内存瞬时耗尽」有界重试 ─────────────
        # 只重试 is_commit_shortage 认定的那类失败，其余异常原样抛出（行为不变）。
        for attempt in range(1, COMMIT_RETRIES + 1):
            try:
                tts = IndexTTS2(
                    cfg_path=cfg, model_dir=args.model_dir, use_bf16=use_bf16,
                    device=device, use_accel=use_accel,
                )
                break
            except Exception as e:  # noqa: BLE001 - 仅提交内存不足重试，其余原样抛
                if not is_commit_shortage(e):
                    raise
                traceback.print_exc()  # 失败点留档：装载到了哪一步
                print(f"[mt] 模型装载第 {attempt}/{COMMIT_RETRIES} 次失败"
                      f"（系统提交内存不足）：{e!r}")
                if attempt == COMMIT_RETRIES:
                    # 最终失败行保持精简（< 200 字节）：Rust 侧按**字节**截断最后一行
                    raise RuntimeError(
                        f"系统提交内存不足（RAM+页面文件额度耗尽），模型装载重试 "
                        f"{COMMIT_RETRIES} 次仍失败；请关闭占内存的程序，"
                        "或调大 Windows 页面文件后重试") from None
                wait_s = COMMIT_RETRY_WAIT_S[min(attempt - 1, len(COMMIT_RETRY_WAIT_S) - 1)]
            # 走出 except 块后异常栈才被释放（装载到一半的模型随之回收）：
            # 先把显存/内存全数归还，再等系统扩容
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
            print(f"[mt] 等待 {wait_s}s 让系统扩大页面文件后重试…")
            time.sleep(wait_s)
        # 诊断行：CPU/CUDA/显存/优化配置一眼可见（torch.version.cuda 在 CPU 版为 None）
        print(
            f"[mt] torch={torch.__version__} cuda={torch.version.cuda} device={tts.device} "
            f"vram={vram_gb:.1f}GB accel={use_accel} beams=1"
        )
        # ── 参考音频准入（克隆前的唯一入口）──────────────────────────
        # denoise_wav(stage="reference") 现在会：统一 22.05 kHz → 压掉比周围响得多
        # 的爆发（笑声 / 喷麦；词内辅音不碰，压出凹陷会被模型复现成噪声）→ 自动裁
        # 3~8 秒最干净的单人语音段 → 谱门净化（按素材自适应：只有带连成片的稳态
        # 底噪时才谱门，干净素材原样保留 —— 强谱门会把齿音 / 气声当噪声削掉，
        # 模型克隆出来的就不是本人）。
        # 谱门只压稳态背景声，非稳态异常声必须靠这一步拦在音色/情感编码器之外。
        ref_for_tts = ref_src
        clean_ref = None
        emo_alpha = 1.0      # 官方默认 = 参考同时作情感参考且全强度
        rq = {}
        if denoise_on:
            try:
                clean_ref = str(Path(args.out).with_name(
                    "." + Path(args.out).stem + ".ref_clean.wav"))
                rinfo = dn.denoise_wav(ref_src, clean_ref, stage="reference")
                ref_for_tts = clean_ref
                rq = rinfo.get("reference", {})
                emo_alpha = float(rq.get("emo_alpha", 1.0))
                print("[mt] denoise reference: " + json.dumps({
                    "noise_floor_dbfs": [rinfo["before"]["noise_floor_dbfs"],
                                         rinfo["after"]["noise_floor_dbfs"]],
                    "snr_db": [rinfo["before"]["snr_db"], rinfo["after"]["snr_db"]],
                }, ensure_ascii=False))
                # 谱门判定单独一行：这是「音色像不像本人」的第一决定因素，
                # 埋在下面的长 JSON 里用户看不到。
                _g = rq.get("gate", {}) if rq else {}
                _f = _g.get("floor") or {}
                if _g.get("mode") == "off":
                    print("[mt] reference gate: off —— 未检出连成片的稳态底噪"
                          f"（底噪 {_f.get('level_db', 0.0):.0f} dBFS / "
                          f"贴底帧 {100 * _f.get('floor_ratio', 0.0):.0f}%），不谱门："
                          "干净素材上谱门会削掉齿音与气声，让音色偏离本人")
                elif _g.get("mode") == "on":
                    print("[mt] reference gate: on —— 带稳态底噪"
                          f"（底噪 {_f.get('level_db', 0.0):.0f} dBFS / "
                          f"贴底帧 {100 * _f.get('floor_ratio', 0.0):.0f}%），"
                          f"轻谱门（倍率 {_g.get('noise_scale', 0.0):.1f}）")
                if rq:
                    print("[mt] reference quality: " + json.dumps(rq, ensure_ascii=False))
            except Exception as e:  # noqa: BLE001 - 降噪失败不能让试听整体失败
                print(f"[mt] denoise reference failed (using raw audio): {e}")
                # 退回的「原始音频」是 libsndfile 可读的那一份（m4a 已在上一步解码）
                ref_for_tts = ref_src
                clean_ref = None
                emo_alpha = 0.5   # 未经净化的参考：削弱情感通道，但不能归零
        if args.emo_alpha is not None:
            emo_alpha = max(0.0, min(1.0, float(args.emo_alpha)))
        # 官方 infer_v2_5.py 在 emo_audio_prompt is None 时会强制回退到
        # spk_audio_prompt 并把 emo_alpha 重置为 1.0（merge_emovec 退化成纯
        # emo_vec），参考里的笑声/背景声因此被全强度当成情绪复现。
        # 必须显式传 emo_audio_prompt，下面这个降级值才会生效。
        print(f"[mt] emo_alpha={emo_alpha:.2f} (reference-quality gated)")
        # 质量门禁（2026-11-22 修正）：判定以**净化后实际喂给模型的参考**为准。
        # 此前按 raw.grade=='dirty' 一律报「不合格」—— 但谱门本就能完整移除
        # 稳态背景声（温柔.wav 实测：噪声底 -56.9 → -88.9 dBFS、SNR 24.3 →
        # 56.5 dB），这种「干净但电平低/带房间声」的正常素材被错误吓退。
        # 只有净化后仍然 dirty（非稳态噪声/爆发，谱门压不掉、会进音色/情感
        # 编码器）才值得警告换素材；其余情况降级为一条净化成效说明。
        # （2026-12-05：告警不再跟档位走。档位在「最强净化副本」上算，而它的
        # 「噪声底」其实量到了裁边后的淡入淡出斜坡：几乎没有句间停顿的语音留言
        # m4a 被判 dirty，于是一边说「素材干净、不谱门」，一边警告「非稳态噪声会
        # 污染产物」—— 自相矛盾，还把人引去怀疑素材 / 转码。现在只认实际喂给
        # 模型这份参考里的证据（denoise.reference_warning）：谱门之后仍有背景声、
        # 或压掉过爆发才告警；档位只留给 emo_alpha。固定谱门（对照模式）与没带
        # 这份依据的旧版降噪模块沿用旧结论。）
        _raw_q = rq.get("raw", {}) if rq else {}
        _cln_q = rq.get("clean", {}) if rq else {}
        _gate_mode = rq.get("gate", {}).get("mode") if rq else None
        _warn = rq.get("warning") if rq else None
        if _gate_mode in (None, "fixed"):
            if _cln_q.get("grade") == "dirty":
                _r = _cln_q
                print("[mt] WARNING: 参考音频净化后仍不合格 "
                      f"(噪声底 {_r['noise_floor_dbfs']:.1f} dBFS / SNR {_r['snr_db']:.1f} dB / "
                      f"异常爆发帧 {100 * _r['burst_ratio']:.0f}%)：这类非稳态噪声"
                      "无法靠谱门移除，会进音色/情感编码器污染产物，"
                      "建议改用 3~10 秒纯净人声素材。")
            elif _raw_q.get("grade") == "dirty":
                print("[mt] NOTE: 参考含稳态背景声，已自动净化：噪声底 "
                      f"{_raw_q.get('noise_floor_dbfs', 0):.1f} → "
                      f"{_cln_q.get('noise_floor_dbfs', 0):.1f} dBFS、SNR "
                      f"{_raw_q.get('snr_db', 0):.1f} → {_cln_q.get('snr_db', 0):.1f} dB，"
                      "产物清晰度不受影响；想进一步贴近音色可换更安静的素材。")
        else:
            _wn = (_warn or {}).get("noise")
            _wb = (_warn or {}).get("bursts")
            if _wn:
                print("[mt] WARNING: 参考音频背景声较重（轻谱门之后底噪仍约 "
                      f"{_wn['level_db']:.0f} dBFS）：下重手会伤音色，残余的背景声"
                      "仍会进音色/情感编码器，让产物不像本人；"
                      "请换 3~10 秒安静的人声素材。")
            elif _wb:
                _j = _wb.get("max_jump_db")
                print("[mt] WARNING: 参考音频里有 "
                      f"{_wb['count']} 处{'比周围响 %.0f dB 的' % _j if _j is not None else '持续较长的'}"
                      f"爆发（笑声 / 喷麦一类，共 {_wb['suppressed_s']:.2f} 秒），已压低，"
                      "但谱门压不干净，会进音色/情感编码器；"
                      "建议改用 3~10 秒纯净人声素材。")
            elif _gate_mode == "off":
                print("[mt] NOTE: 参考未做谱门净化（没有连成片的稳态底噪，或底噪只是"
                      "零星间隙）：干净素材上谱门会削掉齿音与气声，产物反而偏离本人；"
                      "产物清晰度不受影响。")
            elif _raw_q.get("grade") == "dirty":
                # 轻谱门：数字按实际喂给模型的参考写（最强净化只用来定档）
                _fd = rq.get("fed", {})
                print("[mt] NOTE: 参考含稳态背景声，已轻度净化（保音色优先）：噪声底 "
                      f"{_raw_q.get('noise_floor_dbfs', 0):.1f} → "
                      f"{_fd.get('noise_floor_dbfs', 0):.1f} dBFS、SNR "
                      f"{_raw_q.get('snr_db', 0):.1f} → {_fd.get('snr_db', 0):.1f} dB；"
                      "想更干净可换更安静的素材。")
            _wf = (_warn or {}).get("floor")
            if _wf:
                print("[mt] NOTE: 参考的句间底噪偏响（约 "
                      f"{_wf['level_db']:.0f} dBFS），但只是零星间隙、没有连成片，"
                      "未谱门（谱门会伤音色）；若产物带着底噪，可换更安静的素材。")

        # ── 音色候选择优 ──────────────────────────────────────────
        # GPT 段默认 do_sample=True，同一参考/文本每次合成的 F0 可差 2 半音以上。
        # **不显式设随机种子**：实测固定种子会整体偏离参考音色（3/3 候选包络差
        # >5dB），而模型权重初始化后的自然 RNG 状态产出明显更贴近的基线候选；
        # 连续多次 infer 顺序消耗 RNG，即可得到不同候选。参考路径不变，
        # IndexTTS2 会缓存音色条件，额外候选只多跑 GPT/CFM 段。
        if n_cand > 1:
            cand_paths = [str(Path(args.out).with_name(
                "." + Path(args.out).stem + f".cand{i}.wav")) for i in range(n_cand)]
        else:
            cand_paths = [args.out]
        for i, cp in enumerate(cand_paths):
            try:
                tts.infer(
                    spk_audio_prompt=ref_for_tts,
                    text=args.text,
                    lang=args.lang.upper(),
                    output_path=cp,
                    duration_factor=args.duration_factor,
                    # ── 情感条件显式隔离（2026-11-13）──
                    # 不传 emo_audio_prompt 时官方会回退成 spk_audio_prompt 并
                    # 强制 emo_alpha=1.0，参考里的笑声 / 背景声被情感编码器
                    # 全强度放大。显式传同一份已净化参考，降级值才会生效。
                    emo_audio_prompt=ref_for_tts,
                    emo_alpha=emo_alpha,
                    use_emo_text=False,
                    use_random=False,
                    # 显式固定分段口径：低显存模式下长文本会走分块 + 静音拼接，
                    # 段间电平/音色错乱会让试听出现「忽高忽低、夹杂杂音」。
                    max_text_tokens_per_segment=120,
                    interval_silence=200,
                    # 试听是短句预览：1 束搜索即可 —— 默认 3 束让 GPT 自回归段慢约 3 倍，
                    # 对短句的质量差异可忽略（语料批量合成脚本同样用 1 束）
                    num_beams=1,
                )
                # 产物后处理：去直流/低频轰鸣、修复削波、轻度谱门
                if denoise_on:
                    try:
                        oinfo = dn.denoise_wav(cp, None, stage="output")
                        if i == 0 or n_cand == 1:
                            binfo = oinfo.get("breath", {})
                            linfo = oinfo.get("level", {})
                            print("[mt] denoise output: " + json.dumps({
                                "noise_floor_dbfs": [oinfo["before"]["noise_floor_dbfs"],
                                                     oinfo["after"]["noise_floor_dbfs"]],
                                "snr_db": [oinfo["before"]["snr_db"], oinfo["after"]["snr_db"]],
                                "clip_pct": [oinfo["before"]["clip_pct"], oinfo["after"]["clip_pct"]],
                                # 换气/喘息：检出几段、各多长；被 -24dB 压掉后不再进试听
                                "breath_events": [e["dur"] for e in binfo.get("events", [])],
                                # 分段响度：对齐前/后极差（忽高忽低的客观量）
                                "level_spread_db": [linfo.get("spread_before_db"),
                                                    linfo.get("spread_after_db")],
                                "trim": oinfo.get("trim"),
                                # 产物谱门判定：off 时模型直出已经干净，上下两个噪声底
                                # 几乎相同是正常的（不是降噪没生效）
                                "gate": (oinfo.get("gate") or {}).get("mode"),
                            }, ensure_ascii=False))
                    except Exception as e:  # noqa: BLE001 - 保留原始 wav，不丢失合成结果
                        print(f"[mt] denoise output failed (raw wav kept): {e}")
                # 每个候选**先做音色对齐再评分**：评分对象必须是最终波形，
                # 否则会挑中「音区对但包络差」、EQ 又已达限幅上限的候选。
                if timbre_on:
                    try:
                        # 音色目标必须用谱门净化副本：未净化参照的噪声谱会被
                        # LTAS 一起学进 EQ（实测产物噪声底恶化 21 dB）。
                        einfo = tm.match_file(cp, ref_for_tts)
                        if i == 0 or n_cand == 1:
                            print("[mt] timbre EQ: " + json.dumps(einfo, ensure_ascii=False))
                    except Exception as e:  # noqa: BLE001
                        print(f"[mt] timbre EQ failed (raw wav kept): {e}")
                # EQ 是静态滤波，各段频谱不同 → 段间电平会被重新拉开；个别气声也可能
                # 在 EQ 后才进入可闻区。收尾再跑一遍「气声抑制 + 分段对齐」（不跑谱门）。
                # 这里只依赖模块可用，**不再挂 denoise_on**：只开音色对齐 / 关降噪时
                # EQ 一样会拉开段间电平，必须照样收尾（原实现会静默跳过）。
                if dn is not None and (denoise_on or timbre_on):
                    try:
                        pinfo = dn.post_clean_wav(cp)
                        if i == 0 or n_cand == 1:
                            pl = pinfo.get("level", {})
                            print("[mt] post clean: " + json.dumps({
                                "breaths": [e["dur"] for e in
                                            pinfo.get("breath", {}).get("events", [])],
                                "level_spread_db": [pl.get("spread_before_db"),
                                                    pl.get("spread_after_db")],
                            }, ensure_ascii=False))
                    except Exception as e:  # noqa: BLE001
                        print(f"[mt] post clean failed (kept EQ result): {e}")
            except Exception as e:  # noqa: BLE001 - 单个候选失败不影响其余候选
                print(f"[mt] candidate {i} failed: {e}")
                try:
                    if os.path.exists(cp):
                        os.remove(cp)
                except OSError:
                    pass
        ok_paths = [p for p in cand_paths
                    if os.path.isfile(p) and os.path.getsize(p) > 44]
        if not ok_paths:
            raise RuntimeError("所有合成候选均未产出 wav")

        if timbre_on:
            # 择优与 EQ 用同一份净化参照，保证「评分对象 = 最终波形、目标 = 干净音色」
            best, scored = tm.pick_best(ok_paths, ref_for_tts)
            print("[mt] timbre candidates: " + json.dumps(scored, ensure_ascii=False))
            print(f"[mt] timbre pick {Path(best).name}")
            if best != args.out:
                os.replace(best, args.out)
            for p in ok_paths:
                if p != best:
                    try:
                        os.remove(p)
                    except OSError:
                        pass
        elif ok_paths[0] != args.out:
            os.replace(ok_paths[0], args.out)

        # 零相位限幅 EQ 已在每个候选上完成（补齐厚度、收敛过亮高频），
        # 这里只做择优落盘；静态实增益不改变基频/时长/相位。
        if clean_ref:
            try:
                os.remove(clean_ref)
            except OSError:
                pass
        print("[mt] done -> " + args.out)
        flush_std()
        os._exit(0)  # 产物已写完，跳过解释器收尾（见模块 docstring：收尾可能以 120 退出）
    except BaseException:
        traceback.print_exc()
        flush_std()
        os._exit(1)


if __name__ == "__main__":
    main()
"#;

/// dots.tts（dots-studio，Apache-2.0）的官方调用形状（来源：studio-dots-ai/dots.tts
/// 模型卡示例 + 仓库 src/dots_tts/runtime.py 实测接口）。
///
/// 与 INDEX_ENTRY_SCRIPT 同一套骨架（统一 CLI 形状 + 参考准入 + 降噪/音色 + 候选择优），
/// 差异只在模型装载与生成调用：dots.tts 走 `DotsTtsRuntime.from_pretrained` +
/// `generate()`，权重自包含（model/vocoder/speaker_encoder 三个 safetensors 全在
/// 权重目录里），**没有** IndexTTS 那种推理期联网补下载的辅助模型，故无 aux 预检。
///
/// 采样参数取官方 README 的 SOAR 推荐档：num_steps=10、guidance_scale=1.2。
const DOTS_ENTRY_SCRIPT: &str = r#"# -*- coding: utf-8 -*-
"""MultiTTS Studio 生成的 dots.tts 合成入口（统一 CLI 形状）。

由应用写出，重新安装会被覆盖，请勿手改。
"""
import argparse
import errno
import gc
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path


def flush_std() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:
            pass


# 模型装载撞上「系统提交内存不足」时的总尝试次数，以及每次重试前的等待秒数。
# Windows 的页面文件是按需扩大的：提交额度（RAM + 页面文件）被占满时系统才开始
# 扩容，扩容期间所有内存申请一律被拒（os error 1455）。与引擎无关，等扩容完成
# 再试即可（2026-12-05 IndexTTS 路径实测复现，dots.tts 装载体量相近同样适用）。
COMMIT_RETRIES = 3
COMMIT_RETRY_WAIT_S = (10, 30)


def is_commit_shortage(exc) -> bool:
    """判断异常是否为「系统提交内存（RAM + 页面文件）额度耗尽」。"""
    if isinstance(exc, MemoryError):
        return True
    text = str(exc)
    if "CUDA out of memory" in text:
        return False
    if getattr(exc, "winerror", None) == 1455 or getattr(exc, "errno", None) == errno.ENOMEM:
        return True
    return ("os error 1455" in text
            or "页面文件太小" in text
            or "paging file is too small" in text
            or "Allocator: not enough memory" in text)


# libsndfile（soundfile）读不了的格式要靠 ffmpeg 解码。候选顺序与
# engine/mtts_engine/util.py::find_ffmpeg 一致：显式环境变量 → PATH → 常见分发目录
FFMPEG_TIMEOUT_S = 1800  # 单次解码上限：异常文件不能把试听永久挂住


def find_ffmpeg():
    """定位 ffmpeg；找不到返回 None（由调用方给出人话提示，不在这里抛错）。"""
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    explicit = os.environ.get("MTTS_FFMPEG", "").strip()
    if explicit and Path(explicit).is_file():
        return explicit
    hit = shutil.which("ffmpeg")
    if hit:
        return hit
    candidates = [
        os.path.join(os.environ.get("APPDATA") or "", "bilibili", "ffmpeg", exe),
        "C:/Users/LY/Desktop/LosslessCut-win-x64/resources/" + exe,
        "C:/Users/LY/Desktop/Topaz Video AI/App/Topaz Video AI/" + exe,
    ]
    for probe in (os.environ.get("MTTS_FFPROBE", "").strip(), shutil.which("ffprobe") or ""):
        if probe:
            candidates.append(str(Path(probe).with_name(exe)))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def _remove_quietly(path):
    """删临时文件；不存在或被占用都忽略。"""
    try:
        os.remove(path)
    except OSError:
        pass


def ensure_readable_ref(path, cache_dir):
    """参考音频准入第 0 步：确认 libsndfile 能读；读不了就用 ffmpeg 解成 WAV。

    与 INDEX 入口脚本同口径：以 soundfile 能否打开为准；m4a / aac / wma / mp4 / mkv
    等解成 32-bit 线性 PCM WAV（只解码，不重采样、不混声道），按内容哈希缓存。
    """
    import soundfile as sf
    src = Path(path)
    reason = ""
    try:
        with sf.SoundFile(str(src)) as f:
            if f.frames > 0:
                return str(src), None
        reason = "文件里没有音频帧"
    except Exception as e:  # noqa: BLE001
        reason = " ".join(str(e).split())
    print(f"[mt] reference: libsndfile 无法直接读取 {src.name}（{reason}），改用 ffmpeg 解码")

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError(
            f"参考音频 {src.name} 的格式需要 ffmpeg 解码（libsndfile 不支持该格式），"
            "但找不到 ffmpeg。请安装 ffmpeg 到 PATH，或用环境变量 MTTS_FFMPEG "
            "指向 ffmpeg.exe；也可以先把该文件另存为 wav 再试听。")

    digest = hashlib.sha256()
    with open(src, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    out = Path(cache_dir) / f"{src.stem[:40]}.{digest.hexdigest()[:16]}.wav"
    if out.is_file() and out.stat().st_size > 44:
        info = sf.info(str(out))
        return str(out), (f"命中解码缓存：{info.samplerate} Hz / {info.channels} 声道 / "
                          f"{info.subtype} / {info.duration:.2f} 秒")
    Path(cache_dir).mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f"{out.stem}.{os.getpid()}.tmp.wav")
    cmd = [ffmpeg, "-v", "error", "-nostdin", "-y", "-i", str(src),
           "-map", "0:a:0", "-vn", "-sn", "-dn",
           "-c:a", "pcm_s32le", "-f", "wav", str(tmp)]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, timeout=FFMPEG_TIMEOUT_S,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        _remove_quietly(tmp)
        raise RuntimeError(f"ffmpeg 解码 {src.name} 超时（{FFMPEG_TIMEOUT_S} 秒），已中止")
    if proc.returncode != 0 or not tmp.is_file() or tmp.stat().st_size <= 44:
        _remove_quietly(tmp)
        err = " ".join(proc.stderr.decode("utf-8", "replace").split())
        raise RuntimeError(
            f"ffmpeg 解码 {src.name} 失败（退出码 {proc.returncode}）：{err[-300:]}")
    info = sf.info(str(tmp))
    if info.frames <= 0:
        _remove_quietly(tmp)
        raise RuntimeError(f"{src.name} 里没有可用的音频轨（解不出任何音频帧）")
    os.replace(tmp, out)
    note = (f"已解码为 {info.subtype} WAV：{info.samplerate} Hz / {info.channels} 声道 / "
            f"{info.duration:.2f} 秒（原生采样率与声道，未重采样）")
    return str(out), note


def load_denoise_module(engine_dir):
    """按文件路径加载 engine/mtts_engine/denoise.py（零新增依赖）。"""
    here = Path(__file__).resolve().parent
    candidates = []
    if engine_dir:
        candidates.append(Path(engine_dir) / "mtts_engine" / "denoise.py")
    env_dir = os.environ.get("MTTS_ENGINE_DIR")
    if env_dir:
        candidates.append(Path(env_dir) / "mtts_engine" / "denoise.py")
    candidates += [here / "mtts_denoise.py",
                   here / "mtts_engine" / "denoise.py",
                   here / "denoise.py"]
    for p in candidates:
        try:
            if not p.is_file():
                continue
            spec = importlib.util.spec_from_file_location("mtts_denoise", str(p))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
        except Exception as e:  # noqa: BLE001
            print(f"[mt] denoise module unavailable at {p}: {e}")
    return None


def load_timbre_module(engine_dir):
    """按文件路径加载 engine/mtts_engine/timbre.py（音色对齐，零新增依赖）。"""
    here = Path(__file__).resolve().parent
    candidates = []
    if engine_dir:
        candidates.append(Path(engine_dir) / "mtts_engine" / "timbre.py")
    env_dir = os.environ.get("MTTS_ENGINE_DIR")
    if env_dir:
        candidates.append(Path(env_dir) / "mtts_engine" / "timbre.py")
    candidates += [here / "mtts_timbre.py",
                   here / "mtts_engine" / "timbre.py",
                   here / "timbre.py"]
    for p in candidates:
        try:
            if not p.is_file():
                continue
            spec = importlib.util.spec_from_file_location("mtts_timbre", str(p))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
        except Exception as e:  # noqa: BLE001
            print(f"[mt] timbre module unavailable at {p}: {e}")
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="dots.tts synth entry")
    parser.add_argument("--ref", required=True, help="reference audio")
    parser.add_argument("--text", required=True, help="text to synthesize")
    parser.add_argument("--out", required=True, help="output wav")
    parser.add_argument("--model-dir", required=True, help="checkpoints dir")
    parser.add_argument("--lang", default="zh")
    parser.add_argument("--device", default="auto")
    parser.add_argument("--engine-dir", default=None,
                        help="engine/ 目录（含 mtts_engine/denoise.py）")
    parser.add_argument("--denoise", default="auto", choices=("auto", "on", "off"),
                        help="参考音频/产物降噪：auto=跟随 MTTS_DENOISE（默认开启）")
    parser.add_argument("--timbre-match", default="auto", choices=("auto", "on", "off"),
                        help="音色对齐（候选择优 + 零相位包络 EQ）：auto=跟随 MTTS_TIMBRE_MATCH（默认开启）")
    parser.add_argument("--candidates", type=int, default=None,
                        help="音色候选择优个数（默认 3；1=只做包络对齐）")
    parser.add_argument("--steps", type=int, default=None,
                        help="SOAR 采样步数（官方推荐 10）")
    parser.add_argument("--guidance", type=float, default=None,
                        help="CFG 引导强度（官方推荐 1.2）")
    args = parser.parse_args()

    # stdout/stderr 统一为 UTF-8：Windows 管道默认 GBK，emoji/特殊字符会在
    # 缓冲区 flush 时抛 UnicodeEncodeError（收尾阶段发生即表现为退出码 120）。
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    if args.engine_dir and args.engine_dir not in sys.path:
        sys.path.insert(0, args.engine_dir)

    # ── 自动降噪（默认开启）──────────────────────────────
    # dots.tts 的参考音频同样会整体进 speaker_encoder（音色条件）：
    # 背景声会被当作音色一起克隆，必须在克隆前净化。
    dn = load_denoise_module(args.engine_dir)
    denoise_on = dn is not None and args.denoise != "off" and (
        args.denoise == "on" or dn.enabled()
    )
    print(f"[mt] denoise={'on' if denoise_on else 'off'} module={'ok' if dn else 'missing'}")
    if args.denoise != "off" and not denoise_on:
        print("[mt] denoise skipped: 模块缺失或 MTTS_DENOISE 已禁用（原样合成）")
    # 音色对齐：零样本克隆会把频谱包络拉向模型先验（实测 300~1600Hz 缺 3~5dB、
    # F0 随机漂移 2 半音以上）。用多种子候选择优 + 限幅零相位 EQ 修正。
    tm = load_timbre_module(args.engine_dir)
    timbre_on = tm is not None and args.timbre_match != "off" and (
        args.timbre_match == "on" or tm.enabled()
    )
    n_cand = 1
    if timbre_on:
        n_cand = int(args.candidates) if args.candidates else tm.candidates()
        n_cand = max(1, min(5, n_cand))
    print(f"[mt] timbre={'on' if timbre_on else 'off'} candidates={n_cand} "
          f"module={'ok' if tm else 'missing'}")

    try:
        import torch
        from dots_tts.runtime import DotsTtsRuntime

        use_cuda = torch.cuda.is_available() and args.device.lower() not in ("cpu", "")
        precision = "bfloat16" if use_cuda else "float32"
        # optimize=True 会走 torch.compile 预热路径：首次调用显著变慢，
        # 试听场景收益不稳，默认关闭（官方 CLI 亦默认 False）
        optimize = False

        # ── 参考音频准入第 0 步：格式可读性（装载模型之前，避免白等一分钟）──
        ref_src, ref_note = ensure_readable_ref(
            args.ref, Path(args.out).with_name(".ref_wav"))
        if ref_note:
            print(f"[mt] reference: {Path(args.ref).name} -> {ref_src}")
            print(f"[mt] reference: {ref_note}")

        # ── 模型装载：对「系统提交内存瞬时耗尽」有界重试 ─────────────
        for attempt in range(1, COMMIT_RETRIES + 1):
            try:
                runtime = DotsTtsRuntime.from_pretrained(
                    args.model_dir,
                    precision=precision,
                    optimize=optimize,
                )
                break
            except Exception as e:  # noqa: BLE001 - 仅提交内存不足重试，其余原样抛
                if not is_commit_shortage(e):
                    raise
                traceback.print_exc()
                print(f"[mt] 模型装载第 {attempt}/{COMMIT_RETRIES} 次失败"
                      f"（系统提交内存不足）：{e!r}")
                if attempt == COMMIT_RETRIES:
                    raise RuntimeError(
                        "系统提交内存不足（RAM+页面文件额度耗尽），模型装载重试 "
                        f"{COMMIT_RETRIES} 次仍失败；请关闭占内存的程序，"
                        "或调大 Windows 页面文件后重试") from None
                wait_s = COMMIT_RETRY_WAIT_S[min(attempt - 1, len(COMMIT_RETRY_WAIT_S) - 1)]
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
            print(f"[mt] 等待 {wait_s}s 让系统扩大页面文件后重试…")
            time.sleep(wait_s)

        vram_gb = 0.0
        if torch.cuda.is_available():
            vram_gb = torch.cuda.get_device_properties(0).total_memory / 1024 ** 3
        print(
            f"[mt] torch={torch.__version__} cuda={torch.version.cuda} "
            f"device={'cuda' if use_cuda else 'cpu'} vram={vram_gb:.1f}GB "
            f"precision={precision} sample_rate={runtime.sample_rate}"
        )

        # ── 参考音频准入（克隆前的唯一入口）────────────────
        # denoise_wav(stage="reference")：统一 22.05 kHz → 压爆发 → 自动裁
        # 3~8 秒最干净的单人语音段 → 谱门净化（按素材自适应：只有带连成片的
        # 稳态底噪时才谱门，干净素材原样保留）。
        ref_for_tts = ref_src
        clean_ref = None
        rq = {}
        if denoise_on:
            try:
                clean_ref = str(Path(args.out).with_name(
                    "." + Path(args.out).stem + ".ref_clean.wav"))
                rinfo = dn.denoise_wav(ref_src, clean_ref, stage="reference")
                ref_for_tts = clean_ref
                rq = rinfo.get("reference", {})
                print("[mt] denoise reference: " + json.dumps({
                    "noise_floor_dbfs": [rinfo["before"]["noise_floor_dbfs"],
                                         rinfo["after"]["noise_floor_dbfs"]],
                    "snr_db": [rinfo["before"]["snr_db"], rinfo["after"]["snr_db"]],
                }, ensure_ascii=False))
                _g = rq.get("gate", {}) if rq else {}
                _f = _g.get("floor") or {}
                if _g.get("mode") == "off":
                    print("[mt] reference gate: off —— 未检出连成片的稳态底噪"
                          f"（底噪 {_f.get('level_db', 0.0):.0f} dBFS / "
                          f"贴底帧 {100 * _f.get('floor_ratio', 0.0):.0f}%），不谱门："
                          "干净素材上谱门会削掉齿音与气声，让音色偏离本人")
                elif _g.get("mode") == "on":
                    print("[mt] reference gate: on —— 带稳态底噪"
                          f"（底噪 {_f.get('level_db', 0.0):.0f} dBFS / "
                          f"贴底帧 {100 * _f.get('floor_ratio', 0.0):.0f}%），"
                          f"轻谱门（倍率 {_g.get('noise_scale', 0.0):.1f})")
                if rq:
                    print("[mt] reference quality: " + json.dumps(rq, ensure_ascii=False))
            except Exception as e:  # noqa: BLE001 - 降噪失败不能让试听整体失败
                print(f"[mt] denoise reference failed (using raw audio): {e}")
                ref_for_tts = ref_src
                clean_ref = None

        # ── 采样参数（官方 SOAR 推荐档）────────────────────
        num_steps = args.steps if args.steps else 10
        guidance_scale = args.guidance if args.guidance is not None else 1.2

        # ── 音色候选择优 ────────────────────────────────
        # generate 内部有自回归随机采样：同一参考/文本每次合成的 F0 可差
        # 2 半音以上。连续多次 generate 顺序消耗 RNG 得到不同候选。
        if n_cand > 1:
            cand_paths = [str(Path(args.out).with_name(
                "." + Path(args.out).stem + f".cand{i}.wav")) for i in range(n_cand)]
        else:
            cand_paths = [args.out]
        import soundfile as sf
        ok_paths = []
        for i, cp in enumerate(cand_paths):
            try:
                result = runtime.generate(
                    text=args.text,
                    prompt_audio_path=ref_for_tts,
                    language=args.lang,
                    num_steps=num_steps,
                    guidance_scale=guidance_scale,
                )
                audio = result["audio"].float().cpu().numpy()
                sf.write(cp, audio.squeeze(), runtime.sample_rate)
                # 产物后处理：去直流/低频轰鸣、修复削波、轻度谱门
                if denoise_on:
                    try:
                        oinfo = dn.denoise_wav(cp, None, stage="output")
                        if i == 0 or n_cand == 1:
                            binfo = oinfo.get("breath", {})
                            linfo = oinfo.get("level", {})
                            print("[mt] denoise output: " + json.dumps({
                                "noise_floor_dbfs": [oinfo["before"]["noise_floor_dbfs"],
                                                     oinfo["after"]["noise_floor_dbfs"]],
                                "snr_db": [oinfo["before"]["snr_db"], oinfo["after"]["snr_db"]],
                                "clip_pct": [oinfo["before"]["clip_pct"], oinfo["after"]["clip_pct"]],
                                "breath_events": [e["dur"] for e in binfo.get("events", [])],
                                "level_spread_db": [linfo.get("spread_before_db"),
                                                    linfo.get("spread_after_db")],
                                "gate": (oinfo.get("gate") or {}).get("mode"),
                            }, ensure_ascii=False))
                    except Exception as e:  # noqa: BLE001 - 保留原始 wav
                        print(f"[mt] denoise output failed (raw wav kept): {e}")
                # 每个候选**先做音色对齐再评分**：评分对象必须是最终波形
                if timbre_on:
                    try:
                        einfo = tm.match_file(cp, ref_for_tts)
                        if i == 0 or n_cand == 1:
                            print("[mt] timbre EQ: " + json.dumps(einfo, ensure_ascii=False))
                    except Exception as e:  # noqa: BLE001
                        print(f"[mt] timbre EQ failed (raw wav kept): {e}")
                if dn is not None and (denoise_on or timbre_on):
                    try:
                        pinfo = dn.post_clean_wav(cp)
                        if i == 0 or n_cand == 1:
                            pl = pinfo.get("level", {})
                            print("[mt] post clean: " + json.dumps({
                                "breaths": [e["dur"] for e in
                                            pinfo.get("breath", {}).get("events", [])],
                                "level_spread_db": [pl.get("spread_before_db"),
                                                    pl.get("spread_after_db")],
                            }, ensure_ascii=False))
                    except Exception as e:  # noqa: BLE001
                        print(f"[mt] post clean failed (kept EQ result): {e}")
                if Path(cp).is_file() and Path(cp).stat().st_size > 44:
                    ok_paths.append(cp)
            except Exception as e:  # noqa: BLE001 - 单个候选失败不影响其余候选
                print(f"[mt] candidate {i} failed: {e}")
                try:
                    if os.path.exists(cp):
                        os.remove(cp)
                except OSError:
                    pass
        if not ok_paths:
            raise RuntimeError("所有合成候选均未产出 wav")

        if timbre_on:
            best, scored = tm.pick_best(ok_paths, ref_for_tts)
            print("[mt] timbre candidates: " + json.dumps(scored, ensure_ascii=False))
            print(f"[mt] timbre pick {Path(best).name}")
            if best != args.out:
                os.replace(best, args.out)
            for p in ok_paths:
                if p != best:
                    try:
                        os.remove(p)
                    except OSError:
                        pass
        elif ok_paths[0] != args.out:
            os.replace(ok_paths[0], args.out)

        if clean_ref:
            try:
                os.remove(clean_ref)
            except OSError:
                pass
        print("[mt] done -> " + args.out)
        flush_std()
        os._exit(0)  # 产物已写完，跳过解释器收尾（见模块 docstring）
    except BaseException:
        traceback.print_exc()
        flush_std()
        os._exit(1)


if __name__ == "__main__":
    main()
"#;

/// 安装入口（异步：先下载 uv 与官方源码包，再把阻塞安装放到阻塞线程池）
pub async fn install(
    engine_id: &str,
    cancel: Arc<AtomicBool>,
    on_event: Channel<RuntimeEvent>,
) -> Result<EngineEnvStatus, String> {
    let Some(spec) = spec_for_engine(engine_id) else {
        return Err(format!("{engine_id} 暂未配置运行环境，无法安装"));
    };

    // 早期版本把环境建在 runtimes/<engine_id>，先迁移避免重复下载
    migrate_legacy_env(engine_id, spec);

    // 让"开了代理"真的生效：uv / Python 下载 / pip / 子进程统一继承。
    // 代理总开关关闭时 apply_proxy_to_process 会清除环境变量并返回 None，
    // 因此这里如实说明是"未启用"而非"未检测到" —— 前者是用户的主动选择。
    let proxy = crate::settings::apply_proxy_to_process();
    let _ = on_event.send(RuntimeEvent::Log {
        line: match &proxy {
            Some(p) => format!("已启用代理：{p}"),
            None => {
                if crate::settings::settings_snapshot().proxy_enabled {
                    "代理已开启但未找到可用配置，当前直连（优先国内镜像）".to_string()
                } else {
                    "未启用代理，直连（优先国内镜像）".to_string()
                }
            }
        },
    });

    let result = async {
        if !uv_ready() {
            let zip_path = download_uv(&cancel, &on_event).await?;
            let _ = on_event.send(RuntimeEvent::Stage {
                stage: "extract".into(),
                message: "正在解压 uv 组件…".into(),
            });
            extract_uv(&zip_path)?;
        }

        // 官方源码仓库（推理代码不在 PyPI，必须取仓库本体）
        if spec.source_repo.is_some() && !repo_ready(spec) {
            let zip_path = download_repo_zip(spec, &cancel, &on_event).await?;
            let _ = on_event.send(RuntimeEvent::Stage {
                stage: "unpack".into(),
                message: "正在解压引擎源码…".into(),
            });
            extract_repo_zip(spec, &zip_path)?;
        }

        let ctl = cancel.clone();
        let ev = on_event.clone();
        tauri::async_runtime::spawn_blocking(move || setup_env(spec, &ctl, &ev))
            .await
            .map_err(|e| format!("安装任务异常：{e}"))??;
        Ok::<(), String>(())
    }
    .await;

    match result {
        Ok(()) => {
            let status = status(engine_id);
            let _ = on_event.send(RuntimeEvent::Done {
                ok: true,
                message: status.note.clone(),
            });
            Ok(status)
        }
        Err(e) => {
            let _ = on_event.send(RuntimeEvent::Done {
                ok: false,
                message: e.clone(),
            });
            Err(e)
        }
    }
}

// ============================================================
// 合成调用
// ============================================================

/// 用某引擎的本地环境合成一段语音（真实子进程调用，输出到 `数据目录/outputs/`）
/// 同一时刻只允许一个合成任务。
///
/// IndexTTS 推理占 4~6GB 显存（8GB 卡上一个就接近满载），并发第二个会因
/// 显存/上下文不足而在推理早期无声崩溃（2026-11-07 用户实测退出码 120、无 traceback）。
/// 这里的原子闸门让第二次点击得到明确的人话错误，而不是一个神秘的崩溃。
static SYNTH_RUNNING: AtomicBool = AtomicBool::new(false);

/// 输出文件是否是**完整写完**的 RIFF/WAVE。
///
/// torchaudio / wave 模块在正常 `close()` 时会把文件头里的 RIFF 长度字段改写成
/// 真实大小；进程中途被杀或写一半崩溃的文件两者对不上。所以
/// `riff_size + 8 == 文件实际大小` 是"产物确实落盘完成"的廉价可靠判据
/// （对 outputs/ 里三个真实产物逐一验证过）。
fn looks_like_complete_wav(path: &Path) -> bool {
    use std::io::Read;
    let Ok(meta) = std::fs::metadata(path) else {
        return false;
    };
    let len = meta.len();
    if len < 44 {
        return false;
    }
    let Ok(mut f) = std::fs::File::open(path) else {
        return false;
    };
    let mut head = [0u8; 12];
    if f.read_exact(&mut head).is_err() {
        return false;
    }
    if &head[0..4] != b"RIFF" || &head[8..12] != b"WAVE" {
        return false;
    }
    let riff_size = u32::from_le_bytes([head[4], head[5], head[6], head[7]]) as u64;
    riff_size + 8 == len
}

/// 取消标记：取消命令置位后，由合成任务终止子进程并以"已取消"收尾
static SYNTH_CANCEL: AtomicBool = AtomicBool::new(false);
/// 当前合成子进程句柄（仅在合成进行期间非空；取消命令据此终止进程）
static SYNTH_CHILD: Mutex<Option<std::process::Child>> = Mutex::new(None);

/// 终止当前合成试听（幂等：没有进行中的合成时是空操作）。
///
/// IndexTTS 单句推理在 CPU 上要一两分钟、GPU 上也要数十秒且**没有百分比进度**
/// —— 没有取消按钮的长等待等于死等。kill 是异步生效的：合成任务的轮询循环
/// 会在最多 200ms 后观察到进程退出并收尾（日志落盘、闸门释放）。
pub fn cancel_synth() {
    SYNTH_CANCEL.store(true, Ordering::SeqCst);
    if let Ok(mut guard) = SYNTH_CHILD.lock() {
        if let Some(child) = guard.as_mut() {
            let _ = child.kill();
        }
    }
}

/// 逐行读取子进程输出，遇到非法 UTF-8 用替换字符继续，而不是静默停止。
/// `lines().map_while(Result::ok)` 会在首个坏字节处结束，子进程可能因管道写满而卡死。
fn for_each_line_lossy<R: std::io::BufRead>(mut reader: R, mut f: impl FnMut(String)) {
    let mut buf = Vec::new();
    loop {
        buf.clear();
        match reader.read_until(b'\n', &mut buf) {
            Ok(0) => break,
            Ok(_) => {
                let s = String::from_utf8_lossy(&buf);
                f(s.trim_end_matches(['\r', '\n']).to_string());
            }
            Err(_) => break,
        }
    }
}

/// 字节数 → 人话体积（`2.16 GB` / `28.0 MB` / `1.9 KB`）
fn bytes_text(bytes: u64) -> String {
    const KB: f64 = 1024.0;
    let v = bytes as f64;
    if v >= KB * KB * KB {
        format!("{:.2} GB", v / (KB * KB * KB))
    } else if v >= KB * KB {
        format!("{:.1} MB", v / (KB * KB))
    } else if v >= KB {
        format!("{:.1} KB", v / KB)
    } else {
        format!("{bytes} B")
    }
}

/// 按**字符边界**截断，保证结果不超过 `max_bytes` 字节（`max_bytes >= 1`）。
///
/// 此前失败提示直接 `&last[..200]`：那是按字节切片，stderr 最后一行中英混排时
/// 第 200 字节很可能落在一个多字节字符中间，切片当场 panic —— 用户看到的会是
/// 「合成任务异常」而不是真因（2026-12-05 用 rustc 实证）。
fn truncate_utf8(text: &str, max_bytes: usize) -> &str {
    if text.len() <= max_bytes {
        return text;
    }
    let mut end = max_bytes;
    while !text.is_char_boundary(end) {
        end -= 1;
    }
    &text[..end]
}

/// 合成前补齐推理要用的辅助模型（IndexTTS-2.5 的 w2v-bert / CAMPPlus / BigVGAN）。
///
/// ## 为什么必须由应用来做（2026-12-05 用户实测）
/// 官方推理代码发现辅助模型缺失时，会在**合成进程里**静默联网下载，
/// 界面上只有一条停在 67% 的进度、没有任何说明 —— 用户以为卡死点了取消；
/// 而取消后目录已存在，下一次构造直接跳过下载、按本地加载缺文件的目录而报错，
/// 不会再自己恢复。
///
/// 这里改为：先判缺 → 缺了就用应用自己的下载器补齐（分片并发、断点续传、
/// 哈希校验、可取消，进度与日志推到试听界面）→ 再启动合成进程。
/// 已齐备时只做一次元数据比对，不联网、不读大文件。
///
/// 返回 `Ok(())` 表示辅助模型已齐备（无论是否经过下载；下载耗时写进日志）。
/// 用户取消返回 `Err("已取消")`（与合成取消同一口径，前端据此不按失败显示）。
async fn ensure_aux_models(
    engine_id: &str,
    model_dir: &Path,
    on_event: &Channel<SynthEvent>,
) -> Result<(), String> {
    let missing = crate::download::aux_models_missing(engine_id, model_dir);
    if missing.is_empty() {
        // 已齐备：不联网、不读大文件；顺手清掉官方下载路径可能留下的半成品
        crate::download::cleanup_hub_partials(model_dir);
        return Ok(());
    }
    let need = crate::download::aux_missing_bytes(engine_id, model_dir);
    let _ = on_event.send(SynthEvent::Log {
        line: format!(
            "[mt] aux download: 首次合成需要下载辅助模型（{}），约 {}，仅此一次；\
             中途取消会保留已下载分片，再次试听时续传",
            missing.join("、"),
            bytes_text(need)
        ),
    });

    // 下载事件 → 试听事件：日志行带固定前缀，前端据此前缀把阶段识别为「下载辅助模型」
    let sink = on_event.clone();
    let bridge: Channel<crate::download::DownloadEvent> = Channel::new(move |body| {
        let tauri::ipc::InvokeResponseBody::Json(json) = body else {
            return Ok(());
        };
        // 下载器的事件流与前端无直接关系，解析失败只少一条日志，不影响下载本身
        let Ok(event) = serde_json::from_str::<crate::download::DownloadEvent>(&json) else {
            return Ok(());
        };
        let line = match &event {
            crate::download::DownloadEvent::Started {
                files_total,
                bytes_total,
                ..
            } => Some(format!(
                "[mt] aux download: 开始下载 {files_total} 个文件，共 {}",
                bytes_text(*bytes_total)
            )),
            crate::download::DownloadEvent::FileStart {
                path,
                index,
                files_total,
            } => Some(format!(
                "[mt] aux download: [{}/{}] {path}",
                index + 1,
                files_total
            )),
            crate::download::DownloadEvent::FileDone { path, skipped: true } => {
                Some(format!("[mt] aux download: {path} 已在位且校验一致，跳过"))
            }
            crate::download::DownloadEvent::FileDone { .. } => None,
            crate::download::DownloadEvent::Progress { .. } => None,
            crate::download::DownloadEvent::Finished { .. } => {
                Some("[mt] aux download: 辅助模型全部就位".to_string())
            }
            crate::download::DownloadEvent::Error { message } => {
                Some(format!("[mt] aux download: 失败：{message}"))
            }
        };
        if let Some(line) = line {
            let _ = sink.send(SynthEvent::Log { line });
        }
        if let crate::download::DownloadEvent::Progress { percent, .. } = event {
            let _ = sink.send(SynthEvent::Progress { percent });
        }
        Ok(())
    });

    let keep_partial = crate::settings::settings_snapshot().keep_partial_downloads;
    let control = Arc::new(crate::download::DownloadControl::new(keep_partial));
    let started = std::time::Instant::now();
    // 下载丢进异步任务（'static）：引擎名与目录都按值带进去，外层只留取消句柄
    let engine = engine_id.to_string();
    let engine_dir_owned = model_dir.to_path_buf();
    let poll_control = control.clone();
    let task = tokio::spawn(async move {
        crate::download::download_aux_models(&engine, engine_dir_owned, control, bridge).await
    });
    // 等待下载结束：每 200ms 看一次取消标记（与合成子进程的轮询同口径），
    // 取消命令只需置位标记，这里负责把它转交给下载器
    let outcome = loop {
        if task.is_finished() {
            break task.await;
        }
        if SYNTH_CANCEL.load(Ordering::SeqCst) {
            poll_control.cancel(None);
        }
        tokio::time::sleep(std::time::Duration::from_millis(200)).await;
    };
    let downloaded = match outcome {
        Ok(Ok(bytes)) => bytes,
        Ok(Err(e)) => {
            return Err(if e.contains("已取消") {
                "已取消".to_string()
            } else {
                format!("辅助模型下载失败：{e}（已下载的分片会保留，稍后重试会续传）")
            })
        }
        Err(e) => return Err(format!("辅助模型下载任务异常：{e}")),
    };
    // 取消与下载完成同时发生时以取消为准（用户的意图优先，不继续装模型）
    if SYNTH_CANCEL.load(Ordering::SeqCst) {
        return Err("已取消".into());
    }
    let _ = on_event.send(SynthEvent::Log {
        line: format!(
            "[mt] aux download: 完成，本次下载 {}，用时 {} 秒；开始装载模型",
            bytes_text(downloaded),
            started.elapsed().as_secs()
        ),
    });
    Ok(())
}

pub async fn synthesize(
    engine_id: &str,
    ref_audio: String,
    text: String,
    on_event: Channel<SynthEvent>,
) -> Result<SynthResult, String> {
    if text.trim().is_empty() {
        return Err("合成文本不能为空".into());
    }
    // 首次合成会下载辅助模型（w2v-bert / CAMPPlus 等），同样需要代理
    let _ = crate::settings::apply_proxy_to_process();
    let ref_path = PathBuf::from(ref_audio.trim());
    if !ref_path.is_file() {
        return Err(format!("参考音频不存在：{}", ref_path.display()));
    }
    let spec = spec_for_engine(engine_id)
        .ok_or_else(|| format!("{engine_id} 暂未配置运行环境，无法合成"))?;
    if !deps_ready(spec) {
        return Err(format!(
            "「{}」尚未安装完成，请先在设置页安装运行时",
            spec.label
        ));
    }
    // 修复入口脚本后，旧安装（脚本仍是旧版）不需要重装依赖也能拿到新脚本
    ensure_entry_script(spec);
    // 用实际找到权重的目录（可能是规范位置，也可能是历史落点）
    let (weights_ready, weights_path, _) = crate::assets::detect_weights(engine_id);
    // 与 assets::detect_engine / status() 保持同一口径：
    // ONNX 引擎要真有 .onnx 图，PyTorch 引擎（IndexTTS）只需完成标记。
    // 旧代码无条件强求 .onnx，会让官方 .pth 权重的 IndexTTS 永远无法合成。
    if !weights_ready || !crate::assets::inference_weights_ready(engine_id) {
        return Err("模型权重尚未就绪，请先在「引擎中心」下载对应权重".into());
    }
    let model_dir = weights_path
        .map(PathBuf::from)
        .unwrap_or_else(|| crate::assets::weights_dir(engine_id));

    let out_dir = outputs_dir();
    std::fs::create_dir_all(&out_dir).map_err(|e| format!("创建输出目录失败：{e}"))?;
    let stamp = crate::assets::now_rfc3339().replace([':', '-'], "");
    let out_path = out_dir.join(format!("{engine_id}-{stamp}.wav"));

    // 自动降噪（默认开启；设置页可关，MTTS_DENOISE=0 可临时覆盖）。
    // IndexTTS-2.5 没有内置降噪：参考音频里的背景声会被当作音色一起克隆，
    // 详见 engine/mtts_engine/denoise.py 的实测数据。
    let denoise = crate::settings::denoise_enabled();
    // 音色对齐（默认开启）：多种子候选择优 + 零相位限幅包络 EQ，
    // 抑制零样本克隆的「变薄/变亮/音区漂移」，见 engine/mtts_engine/timbre.py。
    let timbre = crate::settings::timbre_match_enabled();

    // 互斥闸门：拿到位后才进入「辅助模型补齐 + 阻塞合成任务」。
    // 闸门必须罩住下面的辅助模型补下载 —— 否则连点两次试听会有两个下载
    // 同时往 hf_cache 写同一个文件。放在所有可能提前返回的检查之后：
    // 从这里到函数末尾没有 `?` 提前返回，闸门统一在 spawn_blocking 结束后释放
    // （预检失败那条出口自己释放）。
    if SYNTH_RUNNING.swap(true, Ordering::SeqCst) {
        return Err("已有合成任务正在进行（显存只够同时跑一个），请等它完成后再试".into());
    }
    // 清掉上一次的取消标记（闸门保证同一时刻只有一个合成任务）
    SYNTH_CANCEL.store(false, Ordering::SeqCst);

    // ── 辅助模型预检：缺了先补齐（带进度、可取消、可续传），再启动合成进程 ──
    // 官方推理代码的补下载发生在合成进程里且没有界面反馈，详见 ensure_aux_models。
    if let Err(e) = ensure_aux_models(engine_id, &model_dir, &on_event).await {
        SYNTH_RUNNING.store(false, Ordering::SeqCst);
        return Err(e);
    }

    // 有入口脚本的环境（源码仓库路线）：python <script> --ref …
    // 否则退回 CLI 入口：<cli> synth --ref …
    let mut cmd = if let Some(script) = entry_script_path(spec) {
        let mut c = Command::new(env_python(spec));
        c.arg(script)
            .arg("--ref")
            .arg(&ref_path)
            .arg("--text")
            .arg(text.trim())
            .arg("--out")
            .arg(&out_path)
            .arg("--model-dir")
            .arg(&model_dir)
            .arg("--lang")
            .arg("zh")
            .arg("--device")
            .arg("auto");
        // 降噪模块位于仓库 engine/mtts_engine/denoise.py：把 engine/ 目录交给入口脚本，
        // 由它按文件路径 import（不依赖 mtts_engine 包的其它依赖）。
        if let Ok(engine) = crate::voice_builder::engine_dir() {
            c.arg("--engine-dir").arg(&engine);
        }
        c.arg("--denoise").arg(if denoise { "on" } else { "off" });
        c.arg("--timbre-match").arg(if timbre { "on" } else { "off" });
        c
    } else {
        let mut c = Command::new(env_cli(spec));
        c.arg("synth")
            .arg("--ref")
            .arg(&ref_path)
            .arg("--text")
            .arg(text.trim())
            .arg("--out")
            .arg(&out_path)
            .arg("--model-dir")
            .arg(&model_dir)
            .arg("--device")
            .arg("auto")
            .arg("--lang")
            .arg("zh");
        c
    };
    cmd.stdout(Stdio::piped()).stderr(Stdio::piped());
    // 语料批量合成（Python 引擎）与 CLI 路线也读同一个开关，保证试听/离线包一致
    cmd.env("MTTS_DENOISE", if denoise { "1" } else { "0" });
    cmd.env("MTTS_TIMBRE_MATCH", if timbre { "1" } else { "0" });
    // 子进程标准流固定 UTF-8：Rust 侧按 UTF-8 逐行读取，GBK 输出不仅乱码，
    // 还会让 `lines()` 在首个非法字节处报错、静默停读（管道塞满后子进程被卡死）；
    // UTF-8 模式也顺手消除"缓冲区里 GBK 编不动的字符在收尾 flush 时炸掉"这一类退出码 120。
    cmd.env("PYTHONIOENCODING", "utf-8").env("PYTHONUTF8", "1");
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000);
    }

    // 计时从合成子进程启动前开始：辅助模型补下载的耗时不计入「本次合成耗时」
    let started = std::time::Instant::now();
    // 进度事件用克隆副本进阻塞线程，外层保留一份用于最终 Done 事件
    let log_ev = on_event.clone();
    // 完整日志落盘：UI 只能滚动看尾部，且异常退出时最后一段可能没有换行符
    // 而被显示层吞掉 —— 落盘文件（outputs/<同名>.log）才是排错的唯一可靠依据
    let log_path = out_path.with_extension("log");
    let joined = tauri::async_runtime::spawn_blocking(move || -> Result<(u64, PathBuf, String), String> {
        let mut child = cmd.spawn().map_err(|e| format!("启动合成进程失败：{e}"))?;
        let stdout = child.stdout.take();
        let stderr = child.stderr.take();

        // 两个抽排线程把原始行**收集并返回**（JoinHandle<Vec<String>>），
        // 供落盘与失败提示使用
        let ev_out = log_ev.clone();
        let h1 = stdout.map(|s| {
            std::thread::spawn(move || {
                let mut lines = Vec::new();
                for_each_line_lossy(std::io::BufReader::new(s), |line| {
                    let _ = ev_out.send(SynthEvent::Log { line: line.clone() });
                    lines.push(line);
                });
                lines
            })
        });
        let ev_err = log_ev.clone();
        let h2 = stderr.map(|s| {
            std::thread::spawn(move || {
                let mut lines = Vec::new();
                for_each_line_lossy(std::io::BufReader::new(s), |line| {
                    // tqdm 进度条帧 → 专门的 Progress 事件（真实步数百分比），
                    // 不进日志事件流（每 ~100ms 重绘一次会刷爆日志框）；
                    // 落盘的 .log 仍保留完整帧（lines 原样收集）
                    if let Some(percent) = tqdm_percent(&line) {
                        let _ = ev_err.send(SynthEvent::Progress { percent });
                    } else {
                        let _ = ev_err.send(SynthEvent::Log { line: line.clone() });
                    }
                    lines.push(line);
                });
                lines
            })
        });

        // 登记句柄供「取消」终止；登记前若已收到取消（竞态），直接终止并返回
        if SYNTH_CANCEL.load(Ordering::SeqCst) {
            let _ = child.kill();
            let _ = child.wait();
            return Err("已取消".into());
        }
        if let Ok(mut guard) = SYNTH_CHILD.lock() {
            *guard = Some(child);
        } else {
            return Err("合成任务表已损坏".into());
        }

        // 轮询等待（**不持锁**）：取消命令需要短暂拿锁来 kill 子进程。
        // IndexTTS 不输出百分比进度，等待期间每 200ms 查一次取消标记，
        // kill 生效后最多 200ms 就能收尾（日志落盘、闸门释放）。
        enum Poll {
            Exited(std::process::ExitStatus),
            Running,
            Lost,
        }
        let status = loop {
            if SYNTH_CANCEL.load(Ordering::SeqCst) {
                if let Ok(mut guard) = SYNTH_CHILD.lock() {
                    if let Some(c) = guard.as_mut() {
                        let _ = c.kill(); // 幂等：已退出再 kill 会报错，忽略
                    }
                }
            }
            let poll = match SYNTH_CHILD.lock() {
                Ok(mut guard) => match guard.as_mut() {
                    Some(c) => match c.try_wait() {
                        Ok(Some(st)) => Poll::Exited(st),
                        Ok(None) => Poll::Running,
                        Err(_) => Poll::Running,
                    },
                    None => Poll::Lost,
                },
                // 锁被取消命令短暂持有：当作仍在运行，下一轮再查
                Err(_) => Poll::Running,
            };
            match poll {
                Poll::Exited(st) => break Ok(st),
                Poll::Lost => break Err("合成进程句柄丢失".to_string()),
                Poll::Running => std::thread::sleep(std::time::Duration::from_millis(200)),
            }
        };
        let status = match status {
            Ok(st) => st,
            Err(e) => return Err(e),
        };
        let _ = SYNTH_CHILD.lock().map(|mut guard| *guard = None);
        let out_lines = h1.and_then(|h| h.join().ok()).unwrap_or_default();
        let err_lines = h2.and_then(|h| h.join().ok()).unwrap_or_default();

        // 落盘完整日志（成败都写）：失败排查以它为准
        let mut log_text = String::from("==== stdout ====\n");
        log_text.push_str(&out_lines.join("\n"));
        log_text.push_str("\n==== stderr ====\n");
        log_text.push_str(&err_lines.join("\n"));
        log_text.push_str(&format!("\n==== exit: {:?} ====\n", status.code()));
        if let Err(e) = std::fs::write(&log_path, log_text) {
            eprintln!("写入合成日志失败：{e}");
        }

        let elapsed = started.elapsed().as_millis() as u64;
        if !status.success() {
            // 用户主动取消：如实返回，不要把被杀进程当"合成失败"吓人，
            // 也不能让下面的产物兜底把半截 wav 当成功
            if SYNTH_CANCEL.load(Ordering::SeqCst) {
                return Err("已取消".into());
            }
            // 2026-11-07 实测：IndexTTS-2.5 合成**成功之后**，Python 解释器收尾阶段
            // （Py_FinalizeEx）可能失败 → 退出码 120、无 traceback，且 stdout 缓冲里
            // 最后几行（"wav saved"/"[mt] done"）被整体丢弃。这种情况下判断成败的
            // 唯一可靠依据是**产物本身**：wav 头里的 RIFF 长度字段与实际大小一致，
            // 说明文件被正常 close 过（写一半被杀的文件对不上），按成功处理。
            if looks_like_complete_wav(&out_path) {
                let _ = log_ev.send(SynthEvent::Log {
                    line: format!(
                        "进程以退出码 {:?} 结束（解释器收尾阶段的已知问题），但输出音频完整，按成功处理",
                        status.code()
                    ),
                });
                return Ok((elapsed, out_path, String::new()));
            }
            // 失败信息带上 stderr 最后一行 —— 大多数失败（依赖缺失/权重损坏/显存不足）
            // 的真因就在最后一行；完整栈在同名 .log 里。
            // 截断必须按字符边界：按字节切进多字节字符会 panic（见 truncate_utf8）
            let last = err_lines
                .iter()
                .rev()
                .find(|l| !l.trim().is_empty())
                .cloned()
                .unwrap_or_default();
            let tail = if last.len() > 200 {
                format!("{}…", truncate_utf8(&last, 200))
            } else {
                last
            };
            return Err(format!(
                "合成失败（退出码 {:?}）。最后日志：{}。完整日志：{}",
                status.code(),
                tail,
                log_path.display()
            ));
        }
        Ok((elapsed, out_path, String::new()))
    })
    .await;
    // 释放互斥闸门（放在 map_err 之前：异常路径也要释放）
    SYNTH_RUNNING.store(false, Ordering::SeqCst);
    let result = joined.map_err(|e| format!("合成任务异常：{e}"))??;

    let (elapsed_ms, out, _) = result;
    let out_path = out.to_string_lossy().to_string();
    let _ = on_event.send(SynthEvent::Done {
        out_path: out_path.clone(),
        elapsed_ms,
    });
    Ok(SynthResult {
        out_path,
        elapsed_ms,
    })
}

// ============================================================
// 读取产物（供前端播放试听）
// ============================================================

/// 读取数据目录内的文件字节。
/// 只允许读取应用数据目录下的文件（防止任意路径读取），供前端把 wav 转 Blob 播放。
pub fn read_data_file(path: &str) -> Result<Vec<u8>, String> {
    let root = crate::assets::app_data_dir();
    let canon_root = root
        .canonicalize()
        .map_err(|e| format!("数据目录不可用：{e}"))?;
    let canon = PathBuf::from(path)
        .canonicalize()
        .map_err(|e| format!("文件不存在或不可读：{e}"))?;
    if !canon.starts_with(&canon_root) {
        return Err("只允许读取应用数据目录内的文件".into());
    }
    std::fs::read(&canon).map_err(|e| format!("读取文件失败：{e}"))
}

// ============================================================
// 单元测试（路径推导与状态语义；真实安装见联网手测）
// ============================================================

#[cfg(test)]
mod tests {
    use super::*;

    // ══════════════ 失败提示截断（2026-12-05：按字节切进多字节字符会 panic）══════════════

    /// 旧实现 `&last[..200]` 在中英混排长行的第 200 字节切进汉字时直接 panic，
    /// 用户看到的是「合成任务异常」而不是真因。新实现必须落在字符边界上，
    /// 结果不超过上限，且是原文的合法前缀。
    #[test]
    fn truncate_utf8_stays_on_char_boundaries() {
        // 纯 ASCII：恰好截到上限
        let ascii = "a".repeat(300);
        assert_eq!(truncate_utf8(&ascii, 200).len(), 200);
        // 不超限：原样返回
        assert_eq!(truncate_utf8("短行", 200), "短行");
        // 纯汉字：每字 3 字节，第 200 字节落在第 67 个字中间 → 回退到 198 字节
        let han = "汉".repeat(100);
        let cut = truncate_utf8(&han, 200);
        assert_eq!(cut.len(), 198);
        assert_eq!(cut.chars().count(), 66);
        // 混排（英文 + 汉字 + emoji）：不 panic，且是原文前缀
        let mixed = format!("RuntimeError: {}{}", "错误".repeat(80), "🚨");
        let cut = truncate_utf8(&mixed, 200);
        assert!(cut.len() <= 200);
        assert!(mixed.starts_with(cut));
        // 上限恰好落在边界上：不多退
        assert_eq!(truncate_utf8("ab你", 3), "ab");
        assert_eq!(truncate_utf8("ab你", 5), "ab你");
    }

    /// 体积文案：GB 两位小数、MB/KB 一位、字节原样（辅助模型下载提示用）
    #[test]
    fn bytes_text_picks_a_readable_unit() {
        assert_eq!(bytes_text(512), "512 B");
        assert_eq!(bytes_text(1536), "1.5 KB");
        assert_eq!(bytes_text(28_036_335), "26.7 MB");
        assert_eq!(bytes_text(2_322_063_736), "2.16 GB");
    }

    // ══════════════ 下载进度累加器（v4.5）══════════════

    /// 体积文本解析：uv 会混用 IEC 与 SI 单位，且体积可能是小数
    #[test]
    fn size_text_parses_into_bytes() {
        assert_eq!(parse_size_bytes("512B"), Some(512));
        assert_eq!(parse_size_bytes("1KiB"), Some(1024));
        assert_eq!(parse_size_bytes("12.0MiB"), Some(12 * 1024 * 1024));
        assert_eq!(parse_size_bytes("5.3MiB"), Some((5.3 * 1048576.0) as u64));
        assert_eq!(parse_size_bytes("3.2GiB"), Some((3.2 * 1073741824.0) as u64));
        assert_eq!(parse_size_bytes("1.2 MB"), Some((1.2 * 1048576.0) as u64));
        // 非法输入一律 None —— 不猜
        assert_eq!(parse_size_bytes("unknown"), None);
        assert_eq!(parse_size_bytes("12 XiB"), None);
    }

    /// 包名规范化：`Downloading` 与 `Downloaded` 的写法可能不同，必须归一到同一个键，
    /// 否则同一个包会被记成两项，总量虚高、完成量对不上
    #[test]
    fn package_names_normalize_across_lines() {
        assert_eq!(normalize_pkg("torch"), normalize_pkg("torch-2.1.0-cp310-win_amd64.whl"));
        assert_eq!(normalize_pkg("scipy"), normalize_pkg("scipy-1.18.1-cp313-cp313-win_amd64.whl"));
        assert_eq!(normalize_pkg("G2P-EN"), normalize_pkg("g2p_en"));
        assert_eq!(normalize_pkg("torchaudio"), normalize_pkg("torchaudio"));
        // 不同包不能撞键
        assert_ne!(normalize_pkg("torch"), normalize_pkg("torchaudio"));
    }

    /// 核心场景：**用实测捕获的真实 uv 输出**验证进度单调递增且最终对齐。
    ///
    /// 样本来自 uv 0.12.24 管道模式实测（见 examples/uv_progress_probe.rs 的说明）：
    /// 6 个包在 4ms 内连发 Downloading（并行下载），随后按下完顺序逐个 Downloaded。
    #[test]
    fn tally_produces_monotonic_progress_from_real_uv_output() {
        // ← 实测原样捕获，勿手改（改了就失去回归价值）
        let lines = [
            "Using Python 3.13.15 environment at: venv",
            "Resolved 13 packages in 3.52s",
            "Downloading numpy (12.0MiB)",
            "Downloading scipy (34.9MiB)",
            "Downloading pillow (6.9MiB)",
            "Downloading matplotlib (8.9MiB)",
            "Downloading fonttools (2.4MiB)",
            "Downloading pandas (10.2MiB)",
            " Downloaded fonttools",
            " Downloaded pillow",
            " Downloaded numpy",
            " Downloaded matplotlib",
            " Downloaded pandas",
            " Downloaded scipy",
            "Prepared 13 packages in 10.65s",
            "Installed 13 packages in 8.23s",
        ];

        let mut tally = DownloadTally::default();
        let mut samples: Vec<(u64, u64, f32)> = Vec::new();
        for line in lines {
            if let Some((done, total)) = tally.feed(line) {
                if total > 0 {
                    samples.push((done, total, (done as f64 / total as f64 * 100.0) as f32));
                }
            }
        }

        assert!(!samples.is_empty(), "应至少产生一次进度");

        // 1) 单调不减（进度条的必要条件；uv 的并行 Downloading 会让总量突变）
        for w in samples.windows(2) {
            assert!(
                w[1].0 >= w[0].0,
                "已下载字节出现回退：{:?} → {:?}",
                w[0],
                w[1]
            );
            assert!(w[1].2 >= w[0].2, "百分比出现回退：{:?} → {:?}", w[0], w[1]);
        }

        // 2) 百分比恒在 0–100
        for s in &samples {
            assert!((0.0..=100.0).contains(&s.2), "百分比越界：{s:?}");
        }

        // 3) 最终应到达 100%，且总量等于 6 个包的目标体积之和
        let last = *samples.last().unwrap();
        assert_eq!(last.0, last.1, "全部完成后已下载字节应等于总量");
        assert_eq!(last.2, 100.0, "完成后百分比应为 100");
        let expect: u64 = [
            "12.0MiB", "34.9MiB", "6.9MiB", "8.9MiB", "2.4MiB", "10.2MiB",
        ]
        .iter()
        .map(|s| parse_size_bytes(s).unwrap())
        .sum();
        assert_eq!(last.1, expect, "总量应等于 6 个包体积之和");

        // 4) 首条 Downloading 时完成量为 0（此时只有"目标"，还没下完任何一项）
        assert_eq!(samples[0].0, 0, "首个样本的已下载量应为 0");
    }

    /// 从未播报体积的包（源码构建项）不应让进度失真：
    /// 它按 0 记账，而不是塞一个猜测值
    #[test]
    fn unsized_package_is_counted_as_zero_not_guessed() {
        let mut tally = DownloadTally::default();
        tally.feed("Downloading torch (3.2GiB)");
        // `jieba` 从未出现在 Downloading 行（源码构建，无下载体积）
        let got = tally.feed(" Downloaded jieba").expect("应产出进度事件");
        assert_eq!(
            got.0, 0,
            "未播报体积的项完成时，已下载量不应凭空增加"
        );
        let total = parse_size_bytes("3.2GiB").unwrap();
        assert_eq!(got.1, total, "总量只统计已播报体积的项");
    }

    /// 同一包重复出现不应重复累计（uv 可能重试或重复播报）
    #[test]
    fn repeated_lines_do_not_double_count() {
        let mut tally = DownloadTally::default();
        tally.feed("Downloading torch (3.2GiB)");
        tally.feed("Downloading torch (3.2GiB)");
        let (done, total) = tally.feed(" Downloaded torch").unwrap();
        assert_eq!(done, total, "重复行不应导致完成量超过总量");
        assert_eq!(total, parse_size_bytes("3.2GiB").unwrap());
    }

    /// 无体积信息的行不应产生进度事件（避免发出 0/0 的垃圾事件）
    #[test]
    fn unrelated_lines_produce_no_progress() {
        let mut tally = DownloadTally::default();
        assert!(tally.feed("Resolved 13 packages in 3.52s").is_none());
        assert!(tally.feed("Installed 13 packages in 8.23s").is_none());
        assert!(tally.feed(" + numpy==2.5.4").is_none());
        assert!(tally.feed("").is_none());
    }

    /// `Downloading` / `Downloaded` 行的解析边界
    #[test]
    fn downloading_and_downloaded_line_shapes() {
        assert_eq!(
            parse_downloading_line("Downloading torch (3.2GiB)"),
            Some(("torch".to_string(), parse_size_bytes("3.2GiB").unwrap()))
        );
        // 无体积 → 不解析（该行信息不完整，宁可不算）
        assert_eq!(parse_downloading_line("Downloading torch"), None);
        assert_eq!(parse_downloading_line("Downloaded torch"), None);
        assert_eq!(
            parse_downloaded_line(" Downloaded torch"),
            Some("torch".to_string())
        );
        // uv 的完成行**带前导空格**（用于对齐进度条前缀）——
        // 解析器必须自行 trim，不能依赖调用方（实测踩到：不带 trim 会漏掉全部完成事件）
        assert_eq!(parse_downloaded_line("Downloaded torch"), Some("torch".to_string()));
        assert_eq!(parse_downloaded_line("   Downloaded torch  "), Some("torch".to_string()));
        assert_eq!(parse_downloading_line("  Downloading numpy (12.0MiB)"), Some(("numpy".to_string(), parse_size_bytes("12.0MiB").unwrap())));
        assert_eq!(parse_downloaded_line("Downloading torch (3.2GiB)"), None);
        assert_eq!(parse_downloaded_line(" Downloaded "), None);
    }

    #[test]
    fn runtime_paths_live_under_data_dir() {
        let root = crate::assets::app_data_dir();
        assert!(runtimes_root().starts_with(&root));
        assert!(envs_root().starts_with(runtimes_root()));
        assert!(outputs_dir().starts_with(root));
        assert_eq!(uv_exe().file_name().unwrap(), if cfg!(windows) { "uv.exe" } else { "uv" });
        // 每个环境都隔离在 runtimes/envs/<id> 下
        for spec in ENV_SPECS {
            assert!(env_dir(spec).starts_with(envs_root()));
        }
    }

    #[test]
    fn env_specs_support_isolation_and_sharing() {
        // 环境标识唯一 → 目录唯一 → 相同规格的引擎天然共用同一环境
        let mut ids: Vec<&str> = ENV_SPECS.iter().map(|s| s.id).collect();
        ids.sort();
        let total = ids.len();
        ids.dedup();
        assert_eq!(total, ids.len(), "环境标识不能重复（决定目录唯一性）");

        for spec in ENV_SPECS {
            assert!(!spec.id.is_empty() && !spec.label.is_empty());
            assert!(spec.python.starts_with('3'), "Python 版本应形如 3.x");
            assert!(
                !spec.packages.is_empty() || spec.source_repo.is_some(),
                "环境必须声明依赖包或官方源码仓库"
            );
            assert!(!spec.engines.is_empty(), "环境必须声明使用它的引擎");
            if spec.source_repo.is_some() {
                assert!(spec.entry_script.is_some(), "源码仓库路线必须提供入口脚本");
            } else {
                assert!(!spec.cli.is_empty(), "非源码路线必须提供 CLI 入口名");
            }
            for engine in spec.engines {
                assert_eq!(
                    spec_for_engine(engine).map(|s| s.id),
                    Some(spec.id),
                    "同一引擎只能挂一个环境（{engine}）"
                );
            }
        }
    }

    #[test]
    fn status_reports_unwired_engines_honestly() {
        // 尚未接入推理链路的引擎：必须如实报"未就绪 + 没有环境"
        for id in ["gsv", "breeze", "offline"] {
            let s = status(id);
            assert!(!s.ready, "{id} 尚未接入，不应报就绪");
            assert!(s.env_id.is_none(), "{id} 不应有环境标识");
            assert!(!s.note.is_empty(), "{id} 必须给出人话说明");
        }
    }

    #[test]
    fn torch_version_py_parses_real_formats() {
        // 夹具摘自真实环境（Windows PyPI CPU 轮子）：**单引号 + 类型注解**
        let cpu = "\n__all__ = ['__version__', 'cuda']\n__version__ = '2.14.1+cpu'\n\
                   debug = False\ncuda: Optional[str] = None\n";
        let build = detect_torch_build_text(cpu).expect("CPU 版应解析出版本");
        assert_eq!(build.version, "2.14.1+cpu");
        assert_eq!(build.cuda, None, "`cuda: Optional[str] = None` 应判为 CPU 构建");

        // CUDA 构建（官方 cu128 轮子）：双引号同样要支持
        let gpu = "__version__ = \"2.8.0+cu128\"\ncuda: Optional[str] = \"12.8\"\n";
        let build = detect_torch_build_text(gpu).expect("GPU 版应解析出版本");
        assert_eq!(build.version, "2.8.0+cu128");
        assert_eq!(build.cuda.as_deref(), Some("12.8"));

        // 键必须完整匹配：`cuda_version` 不能被 `cuda` 误配
        let tricky = "cuda_version = \"99\"\ncuda = \"12.8\"\n";
        assert_eq!(
            py_assign_string(tricky, "cuda").as_deref(),
            Some("12.8")
        );
    }

    #[test]
    fn wheel_url_and_human_size_match_real_mirror() {
        // URL：flat 目录 + 官方命名里的 `+cu128` 必须编码为 %2B
        assert_eq!(
            wheel_url(
                "https://mirrors.aliyun.com/pytorch-wheels/cu128/",
                "torch-2.8.0+cu128-cp310-cp310-win_amd64.whl"
            ),
            "https://mirrors.aliyun.com/pytorch-wheels/cu128/torch-2.8.0%2Bcu128-cp310-cp310-win_amd64.whl"
        );
        // 体积文本与真实轮子大小对齐（实测：torch cu128 3,461,427,674 B /
        // torchaudio cu128 4,672,929 B），且能被前端 installLog.ts 的
        // `([\d.]+)[A-Za-z]+` 规则解析
        assert_eq!(human_size(3_461_427_674), "3.2GiB");
        assert_eq!(human_size(4_672_929), "4.5MiB");
    }

    #[test]
    fn tqdm_frames_parse_into_progress_percent() {
        // 夹具摘自真实合成日志（IndexTTS 自回归生成的 tqdm 帧）
        assert_eq!(
            tqdm_percent("  40%|████  | 10/25 [00:01<00:02, 6.65it/s]"),
            Some(40.0)
        );
        assert_eq!(
            tqdm_percent("100%|██████████| 25/25 [00:03<00:00, 6.96it/s]"),
            Some(100.0)
        );
        assert_eq!(tqdm_percent("0%|          | 0/25 [00:00<?, ?it/s]"), Some(0.0));
        // 非 tqdm 行不得误配（日志里大量普通行以数字/百分号开头或包含 %）
        assert_eq!(tqdm_percent(">> starting inference..."), None);
        assert_eq!(tqdm_percent("[mt] done -> x.wav"), None);
        assert_eq!(tqdm_percent("42% of files copied"), None);
        assert_eq!(tqdm_percent("semantic_codec weights restored cost:  5.1"), None);
        assert_eq!(tqdm_percent(""), None);
    }

    #[test]
    fn import_wheel_name_rules_match_device_variant() {
        let gpu = TorchVariant::CudaWindows;
        let cpu = TorchVariant::CpuWindows;
        let mac = TorchVariant::MacosArm64;

        // GPU 机器：必须 +cu128；CPU 轮子会被拒绝（防"显卡闲置"问题经导入复发）
        assert_eq!(
            validate_wheel_name("torch-2.8.0+cu128-cp310-cp310-win_amd64.whl", gpu).unwrap(),
            "torch"
        );
        assert!(validate_wheel_name("torchaudio-2.8.0+cu128-cp310-cp310-win_amd64.whl", gpu).is_ok());
        assert!(validate_wheel_name("torch-2.8.0+cpu-cp310-cp310-win_amd64.whl", gpu).is_err());
        assert!(validate_wheel_name("torch-2.8.0-cp310-cp310-win_amd64.whl", gpu).is_err());

        // 无 N 卡机器：CUDA 轮子拒收（装上也用不了）
        assert_eq!(
            validate_wheel_name("torch-2.8.0+cpu-cp310-cp310-win_amd64.whl", cpu).unwrap(),
            "torch"
        );
        assert!(validate_wheel_name("torch-2.8.0+cu128-cp310-cp310-win_amd64.whl", cpu).is_err());

        // Apple Silicon：macOS arm64 轮子（torchaudio 的 abi 标签是 cp310，不是 none）
        assert_eq!(
            validate_wheel_name("torch-2.8.0-cp310-none-macosx_11_0_arm64.whl", mac).unwrap(),
            "torch"
        );
        assert!(validate_wheel_name("torchaudio-2.8.0-cp310-cp310-macosx_11_0_arm64.whl", mac).is_ok());
        assert!(validate_wheel_name("torch-2.8.0+cu128-cp310-cp310-win_amd64.whl", mac).is_err());

        // 版本 / Python 标签 / 命名规范
        assert!(validate_wheel_name("torch-2.9.1-cp310-cp310-win_amd64.whl", cpu).is_err());
        assert!(validate_wheel_name("torch-2.8.0-cp311-cp311-win_amd64.whl", cpu).is_err());
        assert!(validate_wheel_name("numpy-1.26.0-cp310-cp310-win_amd64.whl", cpu).is_err());
        assert!(validate_wheel_name("torch-2.8.0.tar.gz", cpu).is_err());
        assert!(validate_wheel_name("torch-2.8.0-cp310-win_amd64.whl", cpu).is_err());
    }

    #[test]
    fn detect_torch_build_reads_fabricated_env() {
        // 伪造 <env>/Lib/site-packages/torch/version.py，验证目录定位逻辑
        let root = std::env::temp_dir().join(format!("mtts_torch_test_{}", std::process::id()));
        let torch_dir = root.join("Lib").join("site-packages").join("torch");
        std::fs::create_dir_all(&torch_dir).expect("创建夹具目录");
        std::fs::write(
            torch_dir.join("version.py"),
            "__version__ = '2.8.0+cu128'\ncuda: Optional[str] = '12.8'\n",
        )
        .expect("写夹具文件");
        let got = detect_torch_build(&root);
        let _ = std::fs::remove_dir_all(&root);
        let build = got.expect("应从伪造环境解析出 torch 构建");
        assert_eq!(build.version, "2.8.0+cu128");
        assert_eq!(build.cuda.as_deref(), Some("12.8"));
    }

    #[test]
    fn status_note_is_human_readable() {
        // 不依赖真实安装：只断言状态结构字段自洽、note 非空
        let s = status("index");
        assert!(!s.note.is_empty(), "状态说明不能为空");
        assert_eq!(s.ready, s.uv_ready && s.python_ready && s.venv_ready && s.deps_ready && s.weights_ready);
        assert_eq!(s.env_id.as_deref(), Some("pytorch-tts-py310"));
        assert!(!s.runtime_dir.is_empty());
        assert!(!s.weights_dir.is_empty());
    }

    /// **回归防护**：说明文案不得出现空括号。
    ///
    /// 实测缺陷：`spec.packages` 为空数组（IndexTTS 走 `-e .` 从官方源码装依赖，
    /// 没有显式包列表）时，`packages.join(" + ")` 得到空串，
    /// 于是 UI 显示成「尚未安装推理依赖（）」—— 用户报告的文案问题。
    #[test]
    fn status_note_never_has_empty_parentheses() {
        for spec in ENV_SPECS {
            let s = status(spec.engines[0]);
            assert!(
                !s.note.contains("（）"),
                "引擎 {} 的状态说明出现空括号：{}",
                spec.id,
                s.note
            );
            assert!(
                !s.note.contains("()"),
                "引擎 {} 的状态说明出现空括号：{}",
                spec.id,
                s.note
            );
            // 也不应出现孤立的连接符（如 "依赖（ + ）" 这类拼装残留）
            assert!(
                !s.note.contains("（ + ") && !s.note.contains(" + ）"),
                "引擎 {} 的状态说明连接符异常：{}",
                spec.id,
                s.note
            );
        }
    }

    /// **回归防护**：`runtime::status` 的 `weights_ready` 必须与
    /// `assets::detect_engine` 的 `inference_weights_ready` 一致。
    ///
    /// 实测缺陷：未接入推理链路的引擎（如 offline）此前**硬编码**
    /// `weights_ready: false`，导致设置页（读 assets 层）显示"权重已就绪 783.0MB"、
    /// 而向导（读 runtime 层）显示"权重未就绪" —— 同一个事实两个矛盾结论。
    #[test]
    fn weights_ready_agrees_with_assets_layer() {
        for e in crate::assets::detect_all_engines() {
            let st = status(&e.id);
            assert_eq!(
                st.weights_ready, e.inference_weights_ready,
                "引擎 {} 的权重就绪判定两层不一致：runtime={} / assets={}（{:?}）",
                e.id, st.weights_ready, e.inference_weights_ready, e.weights_note
            );
        }
    }

    /// 权重已就绪时，说明文案应**明确告知权重是好的**，而不是笼统说"未就绪"。
    ///
    /// 用户看到的是文案，所以文案必须承担一部分"消除歧义"的责任：
    /// 权重装好了就该说"权重已就绪"，缺什么再说缺什么。
    #[test]
    fn note_mentions_weights_when_weights_are_ready() {
        // 找一个权重已就绪、但整体未就绪（缺运行环境）的引擎
        let ready_weights = crate::assets::detect_all_engines()
            .into_iter()
            .find(|e| e.inference_weights_ready && !status(&e.id).ready);
        let Some(e) = ready_weights else {
            eprintln!("跳过：当前没有『权重已就绪但整体未就绪』的引擎");
            return;
        };
        let note = status(&e.id).note;
        assert!(
            note.contains("权重已就绪") || note.contains("权重已下载"),
            "引擎 {} 权重已就绪，文案应明确说明，实际：{note}",
            e.id
        );
    }

    /// 联网安装验证：真实下载 uv → Python 3.10 → 引擎环境 → onnxruntime。
    /// 会向数据目录写入约 300MB，默认跳过，手动执行：
    /// `cargo test --lib -- --ignored --nocapture`
    #[tokio::test(flavor = "multi_thread", worker_threads = 2)]
    #[ignore = "联网安装测试：需手动执行（会真实下载约 300MB）"]
    async fn installs_runtime_into_data_dir() {
        // 取消标志与事件通道：真实安装流程；把日志打到控制台便于排查
        let ev = Channel::new(|body| {
            if let tauri::ipc::InvokeResponseBody::Json(text) = body {
                println!("[event] {text}");
            }
            Ok(())
        });
        let cancel = Arc::new(AtomicBool::new(false));

        let st = install("index", cancel, ev).await.expect("安装应成功");
        assert!(st.uv_ready, "uv 应已就绪");
        assert!(st.python_ready, "自带 Python 应已就绪");
        assert!(st.venv_ready, "引擎环境应已就绪");
        assert!(st.deps_ready, "推理依赖应已就绪");
        println!("安装完成：{}", st.note);
    }
}
