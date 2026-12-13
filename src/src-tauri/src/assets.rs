//! 引擎安装状态检测 + 素材扫描 + 资产持久化。
//!
//! 设计原则：**不做假**。引擎未安装就返回 `installed: false`，
//! 素材目录为空就返回空数组——由 UI 展示真实的空状态，而不是塞演示数据。

use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};

// ============================================================
// 引擎状态检测
// ============================================================

/// 引擎安装 / 运行状态。
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EngineStatus {
    /// 引擎标识：offline / gsv / index / dots / breeze
    pub id: String,
    /// 是否已安装（检测到引擎目录或权重文件）
    /// **是否已安装**（v4.6 修正语义：= 有可用资产，即「引擎代码目录存在」**或**「权重已下载」）。
    ///
    /// 此前仅看 `engines/<id>` 目录，而全仓没有任何代码会创建它（权重都落在 `models/`），
    /// 导致权重下完后仍报 `false`、UI 显示"未安装"且状态点不亮。详见 `detect_engine` 注释。
    pub installed: bool,
    /// **引擎代码**是否已放置（`engines/<id>` 目录存在）。
    ///
    /// 与 `installed` 区分：本项目的引擎多为随运行环境安装的 Python 包，
    /// 代码目录通常为空，故 UI 的体积显示应回退到权重体积。
    pub code_installed: bool,
    /// 是否正在运行（检测到监听端口 / 进程，当前未实现进程探测则为 false）
    pub running: bool,
    /// 检测到的大小（MB），未安装为 None
    pub size_mb: Option<u64>,
    /// 安装路径（未安装为 None）
    pub path: Option<String>,
    /// 许可证标识
    pub license: String,
    /// 建议显存（GB）—— 性能建议值，非准入
    pub recommend_vram_gb: u32,
    /// 模型权重是否已下载（判定依据：完成标记存在，任意格式）
    pub weights_installed: bool,
    /// 权重目录（目录不存在为 None）
    pub weights_path: Option<String>,
    /// 权重完整下载后的占盘（MB），未下载为 None
    pub weights_size_mb: Option<u64>,
    /// **推理可用**的权重是否就绪：ONNX 路线要求目录里真的有 `.onnx` 图。
    /// 与 `weights_installed` 区分开——否则用户下成 PyTorch 权重时会误以为"已就绪"
    /// 而看不到下载入口。
    pub inference_weights_ready: bool,
    /// **微调训练权重**是否就绪（当前仅 offline 有意义）：melo 系要求
    /// `models/melo-train/`（或 offline 权重目录内）存在 `checkpoint.pth` +
    /// `config.json`。与推理 ONNX 是两份独立资产——UI 据此区分显示
    /// 「推理权重 ✓ / 训练权重 ✗」，而不是让按钮恒显「补齐」。
    /// 其它引擎无训练权重概念，恒 false（UI 只在 offline 卡消费它）。
    #[serde(default)]
    pub train_weight_ready: bool,
    /// 权重情况的人话说明（如"检测到的是 PyTorch 权重"）
    pub weights_note: String,
    /// 检测方式说明（诚实告知用户"依据什么判断"）
    pub detection: String,
    /// **是否支持纯 CPU 推理**（无独显用户的关键信息）
    pub cpu_capable: bool,
    /// CPU 可用性的人话说明（如"支持 CPU 推理，速度较慢"）
    pub cpu_note: String,
}

/// 引擎静态元数据（与前端 PLATFORMS 保持一致）。
struct EngineSpec {
    id: &'static str,
    /// 引擎目录名候选（相对应用数据目录的 engines/ 及各引擎约定路径）
    dir_names: &'static [&'static str],
    license: &'static str,
    recommend_vram_gb: u32,
    /// 该引擎的推理路线是否依赖 ONNX 图（决定"权重是否可用"的判定标准）
    requires_onnx_weights: bool,
    /// 是否支持纯 CPU 推理（决定 UI 是否显示「支持 CPU」标识）
    cpu_capable: bool,
    /// CPU 可用性说明（给无独显用户看的实话）
    cpu_note: &'static str,
}

const ENGINE_SPECS: &[EngineSpec] = &[
    EngineSpec {
        id: "offline",
        dir_names: &["sherpa-onnx", "offline", "sherpa"],
        license: "MIT",
        recommend_vram_gb: 6,
        // sherpa-onnx 的 VITS 就是 ONNX 模型
        requires_onnx_weights: true,
        // ONNX Runtime 的 CPU 执行提供程序成熟，VITS 体量小，CPU 可跑
        cpu_capable: true,
        cpu_note: "ONNX Runtime 支持 CPU 推理；VITS 模型体积小，CPU 可跑但速度较慢",
    },
    EngineSpec {
        id: "gsv",
        dir_names: &["gpt-sovits", "gpt_sovits", "gsv"],
        license: "MIT",
        recommend_vram_gb: 6,
        requires_onnx_weights: false,
        // GPT-SoVITS 官方提供 CPU 推理路径（速度显著慢于 GPU）
        cpu_capable: true,
        cpu_note: "官方支持 CPU 推理，但训练与合成速度显著慢于 GPU",
    },
    EngineSpec {
        id: "index",
        // `index` 是历史落点里实际用过的目录名，必须一并识别
        dir_names: &["index", "indextts", "index-tts", "index_tts"],
        license: "Bilibili Model License",
        recommend_vram_gb: 6,
        // 走官方 PyTorch 实现（IndexTTS-2.5），权重格式就是官方那套
        requires_onnx_weights: false,
        // PyTorch 本身可在 CPU 运行；官方基准基于 GPU（README 未声明官方 CPU 路径）
        cpu_capable: true,
        cpu_note: "PyTorch 可在 CPU 运行，但速度极慢（官方基准基于 GPU）",
    },
    EngineSpec {
        id: "breeze",
        dir_names: &["breeze-tts", "breezetts", "breeze"],
        license: "仅限研究与非商业用途",
        recommend_vram_gb: 12,
        requires_onnx_weights: false,
        // BreezeTTS-2 体量大且官方仅声明 Linux，Windows 走 WSL2，
        // 未确认 Windows CPU 路径可用 —— 诚实标为不支持，不编造
        cpu_capable: false,
        cpu_note: "官方未提供 CPU 推理路径，需要 GPU（Windows 下走 WSL2）",
    },
    EngineSpec {
        id: "dots",
        dir_names: &["dots-tts", "dotstts", "dots"],
        license: "Apache-2.0",
        recommend_vram_gb: 8,
        // dots.tts 走官方 PyTorch 实现（DotsTtsRuntime，safetensors 权重）
        requires_onnx_weights: false,
        // PyTorch 本身可在 CPU 运行；官方基准基于 GPU（README 未声明官方 CPU 路径）
        cpu_capable: true,
        cpu_note: "PyTorch 可在 CPU 运行，但速度极慢（官方基准基于 GPU）",
    },
    EngineSpec {
        id: "asr",
        dir_names: &["asr"],
        license: "Apache-2.0",
        // Paraformer-zh int8 走 ONNX Runtime CPU 推理，不占显存
        recommend_vram_gb: 0,
        requires_onnx_weights: true,
        cpu_capable: true,
        cpu_note: "纯 CPU 推理即可（int8 Paraformer 约 230MB）：给参考音频切片补转写，让真声混入微调训练集",
    },
];

/// 应用数据目录（用户在设置页可更改）。
/// 默认：系统桌面下的 `MultiTTS-Studio`（见 `settings::default_data_dir`）。
pub fn app_data_dir() -> PathBuf {
    crate::settings::resolve_data_dir()
}

/// 引擎安装根目录（引擎代码包）
fn engines_root() -> PathBuf {
    app_data_dir().join("engines")
}

/// 权重完成标记：存在即视为"权重已完整下载"。
/// 用它而非"目录非空"作判据，避免下载中断留下的半包目录被误判为已下载。
pub const WEIGHTS_COMPLETE_MARKER: &str = ".download_complete.json";

/// 模型权重根目录（各家权重，与引擎代码包 engines/ 分离存放）
pub fn models_root() -> PathBuf {
    app_data_dir().join("models")
}

/// 各引擎的权重目录名。
/// `index` 用 `index-2.5`：本应用走官方 PyTorch 实现（IndexTTS-2.5），
/// 与历史落点里可能存在的旧版权重（IndexTTS-2）区分开，避免误判。
pub fn weights_dir_name(engine_id: &str) -> &'static str {
    match engine_id {
        "offline" => "offline",
        "gsv" => "gsv",
        "index" => "index-2.5",
        "breeze" => "breeze",
        "dots" => "dots",
        "asr" => "asr",
        _ => "unknown",
    }
}

/// 某引擎的权重目录：`models/<权重目录名>`
pub fn weights_dir(engine_id: &str) -> PathBuf {
    models_root().join(weights_dir_name(engine_id))
}

/// 递归查找目录内是否存在 `.onnx` 文件（ONNX 权重可能嵌套在子目录里）
fn has_onnx_file(dir: &Path, depth: u8) -> bool {
    if depth == 0 {
        return false;
    }
    let Ok(entries) = std::fs::read_dir(dir) else {
        return false;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        if path.is_dir() {
            if has_onnx_file(&path, depth - 1) {
                return true;
            }
        } else if path
            .file_name()
            .map(|n| n.to_string_lossy().to_ascii_lowercase().ends_with(".onnx"))
            .unwrap_or(false)
            // 只看扩展名会把 Git LFS 指针（133 字节）或下载中断的残片当成
            // 「权重已就绪」。VITS 图最小也有几十 MB，用 1 MiB 做下限；
            // 与 packager::validate_model_dir、VitsModel 的坏文件门同口径。
            && path
                .metadata()
                .map(|m| m.len() > 1024 * 1024)
                .unwrap_or(false)
        {
            return true;
        }
    }
    false
}

/// 目录内是否存在除完成标记以外的真实文件（非 ONNX 引擎就绪判据）。
fn has_payload_file(dir: &Path, depth: u8) -> bool {
    if depth == 0 {
        return false;
    }
    let Ok(entries) = std::fs::read_dir(dir) else {
        return false;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        if path.is_dir() {
            if has_payload_file(&path, depth - 1) {
                return true;
            }
        } else if path
            .file_name()
            .map(|n| {
                let s = n.to_string_lossy();
                s != WEIGHTS_COMPLETE_MARKER && !s.starts_with('.')
            })
            .unwrap_or(false)
        {
            return true;
        }
    }
    false
}

/// ONNX 推理包所需的权重是否可用：候选目录里必须真的有 ONNX 图
/// （仅凭"目录非空"会误判——官方 PyTorch 权重目录同样有子目录与文件）
pub fn has_onnx_weights(engine_id: &str) -> bool {
    weights_candidates(engine_id)
        .iter()
        .any(|dir| has_onnx_file(dir, 3))
}

/// 「权重是否可用于推理」的**唯一口径**。
///
/// 只有走 ONNX 推理的引擎（`requires_onnx_weights`）才要求目录里真有 .onnx 图；
/// GSV / IndexTTS / BreezeTTS 用的是官方 PyTorch 权重：完成标记之外还要
/// 至少存在关键文件/真实文件，避免用户删权重后仍显示“已就绪”。
/// `detect_engine` 与 `runtime::status` 都调用它，避免设置页与向导给出矛盾结论
/// （回归测试：`runtime::tests::weights_ready_agrees_with_assets_layer`）。
pub fn inference_weights_ready(engine_id: &str) -> bool {
    let (marked, weights_path, _) = detect_weights(engine_id);
    if !marked {
        return false;
    }
    let requires_onnx = ENGINE_SPECS
        .iter()
        .find(|s| s.id == engine_id)
        .map(|s| s.requires_onnx_weights)
        .unwrap_or(false);
    if requires_onnx {
        return has_onnx_weights(engine_id);
    }
    // 非 ONNX 引擎不能只看完成标记：用户手动删掉权重后标记仍在，
    // UI 会一直显示“已就绪”。至少检查关键文件（index）或目录内仍有真实文件。
    let Some(dir) = weights_path.map(PathBuf::from) else {
        return false;
    };
    match engine_id {
        "index" => ["gpt.pth", "s2mel.pth", "codec.pth"]
            .iter()
            .all(|name| dir.join(name).is_file()),
        // dots.tts：三个 safetensors 大件（LLM 主模型 / 声码器 / 说话人编码器）
        // 是推理必需文件，判定口径与 index 同理（完成标记之外再查关键文件）
        "dots" => [
            "model.safetensors",
            "vocoder.safetensors",
            "speaker_encoder.safetensors",
        ]
        .iter()
        .all(|name| dir.join(name).is_file()),
        _ => has_payload_file(&dir, 3),
    }
}

/// 权重目录候选：标准位置 `models/<name>`，并兼容历史落点 `engines/<id>`
/// （早期版本的下载器把权重直接下到了 engines 下，不能让这些数据"失联"）。
pub fn weights_candidates(engine_id: &str) -> Vec<PathBuf> {
    let mut list = vec![models_root().join(weights_dir_name(engine_id))];
    let legacy = engines_root().join(engine_id);
    if !list.contains(&legacy) {
        list.push(legacy);
    }
    list
}

/// 探测权重状态：返回 (是否已下载, 目录路径, 占盘 MB)。
/// 依次检查候选目录，命中第一个带完成标记的目录。
pub fn detect_weights(engine_id: &str) -> (bool, Option<String>, Option<u64>) {
    let candidates = weights_candidates(engine_id);
    let mut existing_dir: Option<PathBuf> = None;

    for dir in &candidates {
        if dir.join(WEIGHTS_COMPLETE_MARKER).is_file() {
            return (
                true,
                Some(dir.to_string_lossy().to_string()),
                dir_size_mb(dir, 4),
            );
        }
        if existing_dir.is_none() && dir.is_dir() {
            existing_dir = Some(dir.clone());
        }
    }

    // 没下完（无完成标记）：报告目录但不声称"已下载"
    let path = existing_dir.map(|p| p.to_string_lossy().to_string());
    (false, path, None)
}

/// 递归求目录内文件总字节数（不换算单位，避免精度损失）。
///
/// `depth` 限制递归层数，防止符号链接环或超深目录拖死调用方。
fn dir_size_bytes(path: &Path, depth: u8) -> u64 {
    if depth == 0 {
        return 0;
    }
    let Ok(entries) = std::fs::read_dir(path) else {
        return 0;
    };
    let mut total: u64 = 0;
    for entry in entries.flatten() {
        let Ok(meta) = entry.metadata() else { continue };
        if meta.is_file() {
            total += meta.len();
        } else if meta.is_dir() {
            total += dir_size_bytes(&entry.path(), depth - 1);
        }
    }
    total
}

/// 目录占用（MB），目录不存在返回 `None`。
///
/// **v4.1 修正精度 bug**：此前递归函数自身返回 MB 并**在每一层都做整数除法截断**
/// （`Some(total / 1024 / 1024)`），上层再用 `sub * 1024 * 1024` 还原 ——
/// 每层都会丢掉不足 1MB 的尾部字节。层级越深误差越大，
/// 实测下来一个上千文件的引擎目录可少报数十 MB，而"占多大空间"正是用户关心的数据。
///
/// 现改为：递归全程以**字节**累加，只在最外层做**一次**换算。
pub fn dir_size_mb(path: &Path, depth: u8) -> Option<u64> {
    if !path.is_dir() {
        return None;
    }
    Some(dir_size_bytes(path, depth) / 1024 / 1024)
}

/// 检测单个引擎的安装状态（引擎代码包 + 模型权重分别判定）。
///
/// ## `installed` 的语义（v4.6 修正，此前有缺陷）
///
/// 此前 `installed` 仅表示"`engines/<id>` 目录存在"，而**全仓没有任何代码会创建该目录**
/// —— 权重下载全部落在 `models/<name>`（见 `weights_dir`）。于是：
///
/// | 实际磁盘状态 | 旧 `installed` | 后果 |
/// |---|---|---|
/// | 权重已下完（783MB / ONNX 齐全 / 完成标记在） | `false` | UI 显示"未安装"、"未下载"，**原点不亮** |
///
/// 实测复现：`models/offline` 有 13 个文件、`.download_complete.json` 与 `.onnx` 均存在，
/// 但 `detect_all_engines()` 返回 `installed=false, weights_installed=true`。
/// 用户把一个已下载好的引擎读成"未下载"，属实——这是判定口径的缺陷，不是显示问题。
///
/// 现把 `installed` 修正为**"该引擎在本机有可用资产"** =
/// 引擎代码目录存在 **或** 权重已下载。这样它才能承担"这个引擎我可不可以用"的语义。
/// 需要区分"代码包"时读新增的 `code_installed` 字段（前端表格用它显示体积）。
fn detect_engine(spec: &EngineSpec) -> EngineStatus {
    let root = engines_root();
    let (weights_installed, weights_path, weights_size_mb) = detect_weights(spec.id);

    // ONNX 推理路线要求权重目录里真的有 .onnx 图；否则"已下载"并不代表"能推理"
    let onnx_present = has_onnx_weights(spec.id);
    // 与 runtime::status 共用同一口径（见 inference_weights_ready）
    let inference_weights_ready = inference_weights_ready(spec.id);
    let weights_note = if !weights_installed {
        "权重未下载".to_string()
    } else if spec.requires_onnx_weights && !onnx_present {
        "已有权重但缺少 ONNX 图（可能下成了 PyTorch 权重），需重新下载 ONNX 权重".to_string()
    } else if spec.requires_onnx_weights {
        "ONNX 权重已就绪".to_string()
    } else {
        "权重已下载".to_string()
    };
    // 微调训练权重（仅 offline 消费）：melo checkpoint 与推理 ONNX 是两份
    // 独立资产。判定口径与引擎侧 `build._find_melo_train` 一致：
    // 「models/melo-train/{checkpoint.pth, config.json}」或 offline 权重目录
    // 内同套文件，且 checkpoint > 1 MiB（防下载中断的半截文件）。
    let train_weight_ready = if spec.id == "offline" {
        let mut roots: Vec<PathBuf> = vec![weights_dir("offline").join("melo-train")];
        if let Some(wp) = &weights_path {
            let wp_dir = PathBuf::from(wp);
            roots.push(wp_dir.join("melo-train"));
            roots.push(wp_dir);
        }
        roots.iter().any(|d| {
            let ck = d.join("checkpoint.pth");
            let cfg = d.join("config.json");
            ck.is_file()
                && cfg.is_file()
                && ck.metadata().map(|m| m.len() > 1 << 20).unwrap_or(false)
        })
    } else {
        false
    };

    // 引擎**代码**目录（本项目的引擎多为随环境安装的 Python 包，此处仅兼容
    // 「用户手动放入引擎源码」的历史形态，故通常为空）
    let mut code_dir: Option<PathBuf> = None;
    for dir_name in spec.dir_names {
        let candidate = root.join(dir_name);
        if candidate.is_dir() {
            let has_content = std::fs::read_dir(&candidate)
                .map(|mut it| it.next().is_some())
                .unwrap_or(false);
            if has_content {
                code_dir = Some(candidate);
                break;
            }
        }
    }

    let code_installed = code_dir.is_some();
    // 有代码包按代码包算体积；只有权重则按权重算（否则体积显示会一直是"未安装"）
    let (size_mb, path) = match &code_dir {
        Some(dir) => (
            dir_size_mb(dir, 4),
            Some(dir.to_string_lossy().to_string()),
        ),
        None => (
            if weights_installed { weights_size_mb } else { None },
            weights_path.clone(),
        ),
    };

    // 侦测依据：说清楚"凭什么叫已安装/未安装"。
    // P1 复审文案修正：本项目的引擎多为「权重资产 + 运行环境安装的 Python
    // 包」，`engines/<id>` 源码目录通常是缺省形态而不是异常 —— 纯权重资产
    // （offline / asr）上「未放置引擎源码目录」是噪音。改按资产语义描述：
    // 说清权重在哪、依据什么判定，不再拿"源码目录缺席"当第一信息。
    let detection = match (&code_dir, weights_installed) {
        (Some(dir), _) => format!(
            "检测到引擎目录 engines/{}；{weights_note}",
            dir.file_name().unwrap_or_default().to_string_lossy()
        ),
        (None, true) => format!(
            "权重目录 {}；{weights_note}",
            weights_path
                .as_deref()
                .unwrap_or("models（完成标记 + 权重文件齐备）")
        ),
        (None, false) => format!(
            "权重未下载（将安装到 {}）",
            weights_dir(spec.id).to_string_lossy()
        ),
    };

    EngineStatus {
        id: spec.id.into(),
        // 修正后的语义：有可用资产（代码包或权重）即为"已安装"
        installed: code_installed || weights_installed,
        code_installed,
        running: false, // 进程探测见下方注释
        size_mb,
        path,
        license: spec.license.into(),
        recommend_vram_gb: spec.recommend_vram_gb,
        weights_installed,
        weights_path,
        weights_size_mb,
        inference_weights_ready,
        train_weight_ready,
        weights_note,
        detection,
        cpu_capable: spec.cpu_capable,
        cpu_note: spec.cpu_note.into(),
    }
}

/// 检测全部引擎。
///
/// 关于 `running`：真实实现应探测聚合网关（127.0.0.1:9900）的 /engines 接口
/// 或按进程名匹配。当前聚合网关尚未实现（见 docs/开发文档-未实现功能与开发计划.md §1.4），
/// 故此字段诚实返回 false，而非伪造"运行中"。
pub fn detect_all_engines() -> Vec<EngineStatus> {
    ENGINE_SPECS.iter().map(detect_engine).collect()
}

// ============================================================
// 素材扫描（真实文件系统 + ffprobe 元数据）
// ============================================================

/// 一个素材条目。
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MaterialItem {
    pub id: String,
    pub name: String,
    pub path: String,
    pub size_bytes: u64,
    /// 时长（秒）；ffprobe 不可用时为 None
    pub duration_sec: Option<f64>,
    /// 格式（扩展名，小写）
    pub format: String,
    /// 采样率（Hz），未知为 None
    pub sample_rate: Option<u32>,
    /// 声道数，未知为 None
    pub channels: Option<u32>,
    /// 体检结论：ok / long / noisy_unknown / unreadable
    pub health: String,
    /// 人话建议
    pub health_note: String,
}

const AUDIO_EXT: &[&str] = &["wav", "mp3", "m4a", "flac", "ogg", "aac", "wma"];
const VIDEO_EXT: &[&str] = &["mp4", "mkv", "mov", "avi", "webm"];

/// 素材库目录（用户上传的原始素材落盘处）
pub fn materials_dir() -> PathBuf {
    app_data_dir().join("materials")
}

/// 把外部音频/视频文件复制进素材库（同名覆盖），返回最新素材清单。
/// 这是"上传素材"真正落盘的那一步——前端只负责选文件，落盘与扫描都由 Rust 完成。
pub fn import_material(src_path: &str) -> Result<Vec<MaterialItem>, String> {
    let src = Path::new(src_path.trim());
    if !src.is_file() {
        return Err(format!("文件不存在：{}", src.display()));
    }
    let name = src
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .ok_or_else(|| "文件名无效".to_string())?;
    let dir = materials_dir();
    std::fs::create_dir_all(&dir).map_err(|e| format!("创建素材目录失败：{e}"))?;
    let dst = dir.join(&name);
    // 已在素材库内的文件无需重复复制
    if src != dst {
        std::fs::copy(src, &dst).map_err(|e| format!("导入素材失败：{e}"))?;
    }
    Ok(scan_materials())
}

/// 从素材库移除一个素材（真实删除文件），返回最新素材清单。
///
/// ## 安全约束
///
/// 只允许删除**素材库目录内**的文件 —— 用 `id` 定位而非路径，
/// 且最终仍校验目标是否落在 `materials_dir()` 下，防止越界删除用户其它文件。
/// `id` 由 `scan_materials` 生成（与文件名同源），故先扫描定位真实路径。
pub fn remove_material(id: &str) -> Result<Vec<MaterialItem>, String> {
    let items = scan_materials();
    let target = items
        .iter()
        .find(|m| m.id == id)
        .ok_or_else(|| format!("素材不存在（可能已被移除）：{id}"))?;
    let path = PathBuf::from(&target.path);
    let root = materials_dir();
    // 双保险：目标必须真实位于素材库目录内
    let canon_root = root
        .canonicalize()
        .map_err(|e| format!("素材库目录不可用：{e}"))?;
    let canon = path
        .canonicalize()
        .map_err(|e| format!("素材文件不可读：{e}"))?;
    if !canon.starts_with(&canon_root) {
        return Err("只允许移除素材库内的文件".to_string());
    }
    std::fs::remove_file(&canon).map_err(|e| format!("移除素材失败：{e}"))?;
    Ok(scan_materials())
}

/// 在 Windows 下隐藏子进程控制台窗口（扫描素材时逐文件起 ffprobe，
/// 不隐藏的话每读一个文件就闪一个黑框）。
fn hide_console(cmd: &mut std::process::Command) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    let _ = cmd;
}

/// 在 PATH 上查找可执行文件的绝对路径（Windows 用 `where`，其余平台用 `command -v`）。
fn which(name: &str) -> Option<PathBuf> {
    #[cfg(windows)]
    let mut c = {
        let mut c = std::process::Command::new("where");
        c.arg(name);
        c
    };
    #[cfg(not(windows))]
    let mut c = {
        let mut c = std::process::Command::new("sh");
        c.args(["-c", &format!("command -v {name}")]);
        c
    };
    hide_console(&mut c);
    let out = c.output().ok()?;
    if !out.status.success() {
        return None;
    }
    let line = String::from_utf8_lossy(&out.stdout).lines().next()?.trim().to_string();
    if line.is_empty() {
        return None;
    }
    Some(PathBuf::from(line))
}

/// ffprobe 候选清单（按优先级；`env_probe` / `env_ffmpeg` 是显式环境变量的当前值）。
///
/// ## 为什么需要候选清单
///
/// 本机 PATH 上很可能没有 ffprobe，但常见桌面软件（如 LosslessCut、B站客户端）
/// 会随包分发 ffmpeg/ffprobe —— Python 引擎侧的 `engine/mtts_engine/util.py::find_ffmpeg`
/// 早已内置同款候选路径，Rust 侧此前却直接 `Command::new("ffprobe")`，
/// 导致**素材库全部素材被判"无法解析"**（实测根因，2026-11-07 修复）。
/// 这里与 Python 侧保持同一份候选清单，两边行为一致。
fn ffprobe_candidates_from(env_probe: Option<&str>, env_ffmpeg: Option<&str>, path_hit: Option<PathBuf>) -> Vec<PathBuf> {
    let mut list: Vec<PathBuf> = Vec::new();
    // 1) 显式指定（最高优先级）
    if let Some(v) = env_probe.map(str::trim).filter(|v| !v.is_empty()) {
        list.push(PathBuf::from(v));
    }
    // 2) PATH 上的 ffprobe
    if let Some(p) = path_hit {
        list.push(p);
    }
    // 3) MTTS_FFMPEG 同目录：LosslessCut 这类分发把 ffmpeg/ffprobe 放在一起
    if let Some(v) = env_ffmpeg.map(str::trim).filter(|v| !v.is_empty()) {
        let ffmpeg = PathBuf::from(v);
        if let Some(dir) = ffmpeg.parent() {
            #[cfg(windows)]
            list.push(dir.join("ffprobe.exe"));
            #[cfg(not(windows))]
            list.push(dir.join("ffprobe"));
        }
    }
    // 4) 已知分发目录（与 engine/mtts_engine/util.py 的候选清单对齐）
    let known_dirs = [
        "C:/Users/LY/Desktop/LosslessCut-win-x64/resources",
        "C:/Users/LY/AppData/Roaming/bilibili/ffmpeg",
        "C:/Users/LY/Desktop/Topaz Video AI/App/Topaz Video AI",
    ];
    for dir in known_dirs {
        #[cfg(windows)]
        list.push(PathBuf::from(dir).join("ffprobe.exe"));
        #[cfg(not(windows))]
        list.push(PathBuf::from(dir).join("ffprobe"));
    }
    // 去重（保持优先级顺序）
    let mut seen = std::collections::HashSet::new();
    list.into_iter()
        .filter(|p| seen.insert(p.to_string_lossy().to_lowercase()))
        .collect()
}

/// 当前环境下的 ffprobe 候选（真实读环境变量 + 查 PATH）。
fn ffprobe_candidates() -> Vec<PathBuf> {
    let env_probe = std::env::var("MTTS_FFPROBE").ok();
    let env_ffmpeg = std::env::var("MTTS_FFMPEG").ok();
    let path_hit = if env_probe.is_some() {
        None // 已有显式指定，不必再查 PATH
    } else {
        which("ffprobe")
    };
    ffprobe_candidates_from(env_probe.as_deref(), env_ffmpeg.as_deref(), path_hit)
}

/// 解析出第一个真实存在的 ffprobe 可执行文件；全部缺失返回 None。
fn resolve_ffprobe() -> Option<PathBuf> {
    ffprobe_candidates().into_iter().find(|p| p.is_file())
}

/// ffprobe 探测结果 —— **区分「工具缺失」与「文件坏」**。
///
/// 此前两者混为 `None`，而素材库把 `None` 一律判成 `unreadable`（"无法解析此文件"）：
/// 实际上本机只是没装 ffprobe，文件本身完全正常 —— 用户因此被误导为"素材损坏"，
/// 且向导的参考音频列表会把 `unreadable` 过滤掉，**后续步骤全部无法执行**（用户实测复现）。
enum MediaProbe {
    /// 解析成功（时长/采样率/声道仍可能为 None —— 源里没有该元数据）
    Ok {
        duration: Option<f64>,
        sample_rate: Option<u32>,
        channels: Option<u32>,
    },
    /// 本机找不到 ffprobe（环境性缺失，不是文件的问题）
    ToolMissing,
    /// ffprobe 存在，但该文件解析失败（真正意义上的"无法解析"）
    ParseFailed,
}

/// 用 ffprobe 读取媒体元数据。不编造数值：读不到的字段保持 None。
fn probe_media(path: &Path) -> MediaProbe {
    let Some(ffprobe) = resolve_ffprobe() else {
        return MediaProbe::ToolMissing;
    };
    let mut cmd = std::process::Command::new(ffprobe);
    cmd.args([
        "-v",
        "error",
        "-select_streams",
        "a:0",
        "-show_entries",
        "stream=sample_rate,channels:format=duration",
        "-of",
        "default=noprint_wrappers=1",
    ]);
    if let Some(p) = path.to_str() {
        cmd.arg(p);
    } else {
        return MediaProbe::ParseFailed;
    }
    hide_console(&mut cmd);
    let Ok(out) = cmd.output() else {
        return MediaProbe::ParseFailed;
    };
    if !out.status.success() {
        return MediaProbe::ParseFailed;
    }
    let text = String::from_utf8_lossy(&out.stdout);
    let mut duration = None;
    let mut sample_rate = None;
    let mut channels = None;
    for line in text.lines() {
        let Some((k, v)) = line.split_once('=') else {
            continue;
        };
        match k.trim() {
            "duration" => duration = v.trim().parse::<f64>().ok(),
            "sample_rate" => sample_rate = v.trim().parse::<u32>().ok(),
            "channels" => channels = v.trim().parse::<u32>().ok(),
            _ => {}
        }
    }
    MediaProbe::Ok { duration, sample_rate, channels }
}

/// 扫描素材库目录，返回真实存在的文件清单。
pub fn scan_materials() -> Vec<MaterialItem> {
    scan_materials_in(&materials_dir())
}

/// 扫描指定目录（`scan_materials` 的可测试内核，避免测试读写真实素材库）。
///
/// 未接入音频质检算法（VAD/降噪/声纹聚类，属 Python 侧能力）前，
/// `health` 只依据**可确定的客观事实**判定（时长过长、无法解析），
/// 不臆造"有杂音"这类需要真实信号分析的结论。
fn scan_materials_in(dir: &Path) -> Vec<MaterialItem> {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return Vec::new(); // 目录不存在 = 空素材库（真实状态，非 mock）
    };

    let mut items: Vec<MaterialItem> = Vec::new();
    for entry in entries.flatten() {
        let path = entry.path();
        if !path.is_file() {
            continue;
        }
        let Some(ext) = path
            .extension()
            .map(|e| e.to_string_lossy().to_lowercase())
        else {
            continue;
        };
        if !AUDIO_EXT.contains(&ext.as_str()) && !VIDEO_EXT.contains(&ext.as_str()) {
            continue;
        }
        let Ok(meta) = entry.metadata() else { continue };
        let name = path
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_default();

        // 体检结论**区分三种失败来源**：
        // - 文件真坏（ffprobe 存在但解析失败）→ unreadable；
        // - 工具缺失（本机没有 ffprobe）→ unknown，**不把锅甩给文件**；
        // - 读到了但缺时长元数据 → unknown（文件本身没问题）。
        // 向导的参考音频列表只过滤 unreadable，因此工具缺失不再阻断后续步骤。
        let (health, note, duration, sample_rate, channels) = match probe_media(&path) {
            MediaProbe::Ok { duration, sample_rate, channels } => match duration {
                Some(d) if d > 20.0 * 60.0 => (
                    "long",
                    "时长超过 20 分钟，训练前建议先切分成小段（后续自动切片会处理）".to_string(),
                    Some(d),
                    sample_rate,
                    channels,
                ),
                Some(d) => (
                    "ok",
                    "可正常读取，等待质检与切片".to_string(),
                    Some(d),
                    sample_rate,
                    channels,
                ),
                None => (
                    "unknown",
                    "文件可被 ffprobe 读取，但未读到时长元数据（不影响后续使用）".to_string(),
                    None,
                    sample_rate,
                    channels,
                ),
            },
            MediaProbe::ToolMissing => (
                "unknown",
                "本机未找到 ffprobe 工具，无法读取时长/采样率 —— 文件已正常入库，可直接使用。\
                 安装 ffmpeg/ffprobe 或设置 MTTS_FFPROBE 后重新扫描即可显示元数据"
                    .to_string(),
                None,
                None,
                None,
            ),
            MediaProbe::ParseFailed => (
                "unreadable",
                "无法解析此文件（ffprobe 存在但读取失败），格式可能损坏或不受支持".to_string(),
                None,
                None,
                None,
            ),
        };

        items.push(MaterialItem {
            id: name.clone(),
            name,
            path: path.to_string_lossy().to_string(),
            size_bytes: meta.len(),
            duration_sec: duration,
            format: ext,
            sample_rate,
            channels,
            health: health.into(),
            health_note: note,
        });
    }
    // 稳定的展示顺序：按文件名
    items.sort_by(|a, b| a.name.cmp(&b.name));
    items
}

// ============================================================
// 资产持久化（音色 / 项目）—— 真实落盘，初始为空
// ============================================================

/// 音色资产。
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct VoiceAsset {
    pub id: String,
    pub name: String,
    /// 所属平台：offline / gsv / index / breeze
    pub platform: String,
    /// 创建时间（RFC3339）
    pub created_at: String,
    /// 参考音频路径（若有）
    pub ref_audio: Option<String>,
    pub description: Option<String>,
    /// 头像：emoji 或图片路径
    pub avatar: Option<String>,
}

/// 素材目录下的资产库文件
fn voices_file() -> PathBuf {
    app_data_dir().join("voices.json")
}

/// 读取音色资产列表。文件不存在 = 空列表（真实初始状态）。
pub fn load_voices() -> Vec<VoiceAsset> {
    let path = voices_file();
    let Ok(text) = std::fs::read_to_string(&path) else {
        return Vec::new();
    };
    serde_json::from_str(&text).unwrap_or_else(|_| Vec::new())
}

/// 保存音色资产列表（原子写：先写临时文件再重命名）
pub fn save_voices(voices: &[VoiceAsset]) -> Result<(), String> {
    let path = voices_file();
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).map_err(|e| format!("创建目录失败：{e}"))?;
    }
    let json = serde_json::to_string_pretty(voices).map_err(|e| format!("序列化失败：{e}"))?;
    let tmp = path.with_extension("json.tmp");
    std::fs::write(&tmp, json).map_err(|e| format!("写入失败：{e}"))?;
    std::fs::rename(&tmp, &path).map_err(|e| format!("落盘失败：{e}"))?;
    Ok(())
}

/// 追加一个音色资产并落盘，返回落盘后的完整列表
pub fn add_voice(voice: VoiceAsset) -> Result<Vec<VoiceAsset>, String> {
    let mut voices = load_voices();
    // 同名去重（同名视为覆盖）
    voices.retain(|v| v.id != voice.id);
    voices.push(voice);
    save_voices(&voices)?;
    Ok(voices)
}

/// 删除一个音色资产并落盘
pub fn remove_voice(id: &str) -> Result<Vec<VoiceAsset>, String> {
    let mut voices = load_voices();
    voices.retain(|v| v.id != id);
    save_voices(&voices)?;
    Ok(voices)
}

/// 生成 RFC3339 UTC 时间戳（形如 `2026-11-06T02:30:00Z`）。
///
/// ## 为什么是 UTC 而不是本地时间
///
/// 时间戳是**机器可读的规范化存储值**，必须与时区无关 —— 否则用户改系统时区后
/// 历史资产的"创建时间"会发生语义漂移（同一份数据在不同时区解读出不同时刻）。
/// 契约测试 `rfc3339_timestamp_is_well_formed` 也固化了"以 `Z` 结尾"的约定。
///
/// **本地时间的换算由前端负责**（见 `src/api/index.ts` 的 `formatLocalDate`）——
/// 那里有浏览器时区信息，无需在 Rust 侧引入 `chrono`/`time` 依赖。
///
/// ## v4.1 清理
///
/// 此前函数体内有一行 `let dt = sysinfo::System::uptime(); let _ = dt;`，
/// 是为消除未使用告警而塞的**无意义占位调用**（每调用一次都去查系统 uptime）。
/// 已删除。日期推算不引入任何外部依赖，闰年规则按公历：
/// 能被 4 整除且不能被 100 整除，或能被 400 整除。
pub fn now_rfc3339() -> String {
    use std::time::{SystemTime, UNIX_EPOCH};

    let secs = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);

    let days = (secs / 86400) as i64;
    let rem = secs % 86400;
    let (h, mi, s) = (rem / 3600, (rem % 3600) / 60, rem % 60);

    // 从 1970-01-01 起逐年扣减，定位到具体年份
    let mut year = 1970i64;
    let mut d = days;
    loop {
        let ylen = if is_leap(year) { 366 } else { 365 };
        if d < ylen {
            break;
        }
        d -= ylen;
        year += 1;
    }

    // 年内逐月扣减，定位到具体月与日
    let months = [
        31,
        if is_leap(year) { 29 } else { 28 },
        31,
        30,
        31,
        30,
        31,
        31,
        30,
        31,
        30,
        31,
    ];
    let mut month = 0usize;
    while month < 12 && d >= months[month] as i64 {
        d -= months[month] as i64;
        month += 1;
    }

    format!(
        "{:04}-{:02}-{:02}T{:02}:{:02}:{:02}Z",
        year,
        month + 1,
        d + 1,
        h,
        mi,
        s
    )
}

/// 公历闰年判定
fn is_leap(year: i64) -> bool {
    (year % 4 == 0 && year % 100 != 0) || year % 400 == 0
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 构造一个临时的多层目录树，用于验证体积统计的**精度**。
    /// 返回 (根目录, 期望总字节数)。调用方负责删除。
    fn make_tree() -> (PathBuf, u64) {
        let root = std::env::temp_dir().join(format!(
            "multitts-size-test-{}-{}",
            std::process::id(),
            now_rfc3339().replace(':', "-")
        ));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(root.join("a/b/c")).unwrap();

        // 刻意让每个文件都不足 1MB，且分散在不同层级 ——
        // 旧实现（每层都做 MB 截断）会把它们全部算成 0
        let sizes: [(PathBuf, usize); 4] = [
            (root.join("top.bin"), 300 * 1024),
            (root.join("a/mid.bin"), 400 * 1024),
            (root.join("a/b/deep.bin"), 500 * 1024),
            (root.join("a/b/c/deepest.bin"), 600 * 1024),
        ];
        let mut expect = 0u64;
        for (path, size) in &sizes {
            std::fs::write(path, vec![0u8; *size]).unwrap();
            expect += *size as u64;
        }
        (root, expect)
    }

    /// 体积统计不得因深层递归而丢精度。
    ///
    /// 这是对「`dir_size_mb` 每层都做 MB 整数截断」这一已修 bug 的回归防护：
    /// 上述目录树总字节 ≈ 1.76MB，若按层截断则子目录全被算成 0，只剩 0.29MB。
    #[test]
    fn dir_size_does_not_lose_precision_in_nested_dirs() {
        let (root, expect_bytes) = make_tree();
        let got_mb = dir_size_mb(&root, 6).expect("目录存在，应返回 Some");
        let expect_mb = expect_bytes / 1024 / 1024;

        assert_eq!(
            got_mb, expect_mb,
            "递归体积统计丢精度：期望 {expect_mb}MB（{expect_bytes} 字节），实际 {got_mb}MB"
        );

        let _ = std::fs::remove_dir_all(&root);
    }

    /// 目录不存在应返回 `None`（而非 0）—— 让 UI 能区分"空目录"与"目录不存在"
    #[test]
    fn dir_size_returns_none_for_missing_dir() {
        let missing = std::env::temp_dir().join("multitts-definitely-not-exist-xyz");
        let _ = std::fs::remove_dir_all(&missing);
        assert_eq!(dir_size_mb(&missing, 4), None);
    }

    /// RFC3339 时间戳应为合法年份，且格式固定（UTC、以 Z 结尾）
    #[test]
    fn rfc3339_has_valid_year_and_fixed_shape() {
        let s = now_rfc3339();
        assert_eq!(s.len(), 20, "长度应为 20（YYYY-MM-DDTHH:MM:SSZ）：{s}");
        assert!(s.ends_with('Z'), "应为 UTC 时间：{s}");
        let year: i32 = s[0..4].parse().expect("年份应为数字");
        assert!((2024..=2100).contains(&year), "年份异常：{year}");

        let month: u32 = s[5..7].parse().expect("月份应为数字");
        assert!((1..=12).contains(&month), "月份越界：{month}");
        let day: u32 = s[8..10].parse().expect("日期应为数字");
        assert!((1..=31).contains(&day), "日期越界：{day}");
        let hour: u32 = s[11..13].parse().expect("小时应为数字");
        assert!(hour < 24, "小时越界：{hour}");
    }

    /// 闰年判定（公历规则）
    #[test]
    fn leap_year_rule_is_gregorian() {
        assert!(is_leap(2024), "2024 是闰年");
        assert!(is_leap(2000), "2000 可被 400 整除，是闰年");
        assert!(!is_leap(1900), "1900 可被 100 但不可被 400 整除，不是闰年");
        assert!(!is_leap(2023), "2023 不是闰年");
    }

    /// 素材体检：垃圾字节的 .mp3 **永远不能被判成"可读取"**，
    /// 且工具缺失（本机无 ffprobe）时不得冤枉文件为 unreadable。
    ///
    /// 回归背景（2026-11-07 用户实测）：本机 PATH 无 ffprobe，此前把
    /// "工具缺失"与"文件损坏"混为一谈 → 全部素材被判"无法解析"，
    /// 向导的参考音频列表过滤掉 unreadable → 后续步骤全部无法执行。
    #[test]
    fn garbage_audio_never_reports_ok_and_tool_missing_is_not_unreadable() {
        let dir = std::env::temp_dir().join(format!(
            "multitts-materials-test-{}-{}",
            std::process::id(),
            now_rfc3339().replace(':', "-")
        ));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join("bad.mp3"), [0u8, 1, 2, 3, 250, 251, 252, 253]).unwrap();

        let items = scan_materials_in(&dir);
        assert_eq!(items.len(), 1, "垃圾文件也应被列出（带体检结论），而不是静默吞掉");
        let m = &items[0];
        assert!(
            m.health != "ok" && m.health != "long",
            "垃圾字节不能被判成可读取：实际 {}（{}）",
            m.health,
            m.health_note
        );
        assert!(
            m.health == "unreadable" || m.health == "unknown",
            "体检结论只能是 unreadable（文件坏）或 unknown（工具缺失）：实际 {}",
            m.health
        );
        assert_eq!(m.duration_sec, None, "不得编造时长");

        let _ = std::fs::remove_dir_all(&dir);
    }

    /// ffprobe 候选清单：显式环境变量优先于 PATH，且去重保持顺序。
    #[test]
    fn ffprobe_candidates_priority_and_dedup() {
        let cands = ffprobe_candidates_from(
            Some("D:/tools/ffprobe.exe"),
            Some("C:/x/ffmpeg.exe"),
            Some(PathBuf::from("E:/path/ffprobe.exe")),
        );
        assert_eq!(cands.first().unwrap(), &PathBuf::from("D:/tools/ffprobe.exe"),
            "显式 MTTS_FFPROBE 必须是第一候选");
        assert!(cands.contains(&PathBuf::from("C:/x/ffprobe.exe")),
            "MTTS_FFMPEG 的同目录 ffprobe 应在候选中（LosslessCut 这类分发放在一起）");
        let uniq: std::collections::HashSet<String> = cands
            .iter()
            .map(|p| p.to_string_lossy().to_lowercase())
            .collect();
        assert_eq!(uniq.len(), cands.len(), "候选清单不得含重复项");
    }
}
