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
    /// 引擎标识：offline / gsv / index / breeze
    pub id: String,
    /// 是否已安装（检测到引擎目录或权重文件）
    pub installed: bool,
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
    /// 权重情况的人话说明（如"检测到的是 PyTorch 权重"）
    pub weights_note: String,
    /// 检测方式说明（诚实告知用户"依据什么判断"）
    pub detection: String,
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
}

const ENGINE_SPECS: &[EngineSpec] = &[
    EngineSpec {
        id: "offline",
        dir_names: &["sherpa-onnx", "offline", "sherpa"],
        license: "MIT",
        recommend_vram_gb: 6,
        // sherpa-onnx 的 VITS 就是 ONNX 模型
        requires_onnx_weights: true,
    },
    EngineSpec {
        id: "gsv",
        dir_names: &["gpt-sovits", "gpt_sovits", "gsv"],
        license: "MIT",
        recommend_vram_gb: 6,
        requires_onnx_weights: false,
    },
    EngineSpec {
        id: "index",
        // `index` 是历史落点里实际用过的目录名，必须一并识别
        dir_names: &["index", "indextts", "index-tts", "index_tts"],
        license: "Bilibili Model License",
        recommend_vram_gb: 6,
        // 走官方 PyTorch 实现（IndexTTS-2.5），权重格式就是官方那套
        requires_onnx_weights: false,
    },
    EngineSpec {
        id: "breeze",
        dir_names: &["breeze-tts", "breezetts", "breeze"],
        license: "仅限研究与非商业用途",
        recommend_vram_gb: 12,
        requires_onnx_weights: false,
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

/// 递归求目录大小（MB）；目录不存在或超大时返回 None（限深度避免卡死）
pub fn dir_size_mb(path: &Path, depth: u8) -> Option<u64> {
    if !path.is_dir() || depth == 0 {
        return None;
    }
    let mut total: u64 = 0;
    let Ok(entries) = std::fs::read_dir(path) else {
        return None;
    };
    for entry in entries.flatten() {
        let Ok(meta) = entry.metadata() else { continue };
        if meta.is_file() {
            total += meta.len();
        } else if meta.is_dir() {
            if let Some(sub) = dir_size_mb(&entry.path(), depth - 1) {
                total += sub * 1024 * 1024;
            }
        }
    }
    Some(total / 1024 / 1024)
}

/// 检测单个引擎的安装状态（引擎代码包 + 模型权重分别判定）。
fn detect_engine(spec: &EngineSpec) -> EngineStatus {
    let root = engines_root();
    let (weights_installed, weights_path, weights_size_mb) = detect_weights(spec.id);

    // ONNX 推理路线要求权重目录里真的有 .onnx 图；否则"已下载"并不代表"能推理"
    let onnx_present = has_onnx_weights(spec.id);
    let inference_weights_ready = if spec.requires_onnx_weights {
        weights_installed && onnx_present
    } else {
        weights_installed
    };
    let weights_note = if !weights_installed {
        "权重未下载".to_string()
    } else if spec.requires_onnx_weights && !onnx_present {
        "已有权重但缺少 ONNX 图（可能下成了 PyTorch 权重），需重新下载 ONNX 权重".to_string()
    } else if spec.requires_onnx_weights {
        "ONNX 权重已就绪".to_string()
    } else {
        "权重已下载".to_string()
    };

    for dir_name in spec.dir_names {
        let candidate = root.join(dir_name);
        if candidate.is_dir() {
            // 认定为已安装：目录存在且内有文件
            let has_content = std::fs::read_dir(&candidate)
                .map(|mut it| it.next().is_some())
                .unwrap_or(false);
            if has_content {
                return EngineStatus {
                    id: spec.id.into(),
                    installed: true,
                    running: false, // 进程探测见下方注释
                    size_mb: dir_size_mb(&candidate, 4),
                    path: Some(candidate.to_string_lossy().to_string()),
                    license: spec.license.into(),
                    recommend_vram_gb: spec.recommend_vram_gb,
                    weights_installed,
                    weights_path,
                    weights_size_mb,
                    inference_weights_ready,
                    weights_note: weights_note.clone(),
                    detection: format!("检测到引擎目录 engines/{dir_name}；{weights_note}"),
                };
            }
        }
    }

    EngineStatus {
        id: spec.id.into(),
        installed: false,
        running: false,
        size_mb: None,
        path: None,
        license: spec.license.into(),
        recommend_vram_gb: spec.recommend_vram_gb,
        weights_installed,
        weights_path,
        weights_size_mb,
        inference_weights_ready,
        weights_note: weights_note.clone(),
        detection: format!("未在 {} 下找到引擎目录；{weights_note}", root.to_string_lossy()),
    }
}

/// 检测全部引擎。
///
/// 关于 `running`：真实实现应探测聚合网关（127.0.0.1:9900）的 /engines 接口
/// 或按进程名匹配。当前聚合网关尚未实现（见完成度评估 P0-B），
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

/// 用 ffprobe 读取媒体元数据。ffprobe 不存在或失败时返回 None（不编造数值）。
fn probe_media(path: &Path) -> Option<(Option<f64>, Option<u32>, Option<u32>)> {
    let out = std::process::Command::new("ffprobe")
        .args([
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=sample_rate,channels:format=duration",
            "-of",
            "default=noprint_wrappers=1",
            path.to_str()?,
        ])
        .output()
        .ok()?;
    if !out.status.success() {
        return None;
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
    Some((duration, sample_rate, channels))
}

/// 扫描素材库目录，返回真实存在的文件清单。
///
/// 未接入音频质检算法（VAD/降噪/声纹聚类，属 Python 侧能力）前，
/// `health` 只依据**可确定的客观事实**判定（时长过长、无法解析），
/// 不臆造"有杂音"这类需要真实信号分析的结论。
pub fn scan_materials() -> Vec<MaterialItem> {
    let dir = materials_dir();
    let Ok(entries) = std::fs::read_dir(&dir) else {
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

        let probe = probe_media(&path);
        let duration = probe.and_then(|p| p.0);
        let sample_rate = probe.and_then(|p| p.1);
        let channels = probe.and_then(|p| p.2);

        let (health, note) = match (duration, probe.is_some()) {
            (Some(d), _) if d > 20.0 * 60.0 => (
                "long",
                "时长超过 20 分钟，训练前建议先切分成小段（后续自动切片会处理）".to_string(),
            ),
            (Some(_), _) => ("ok", "可正常读取，等待质检与切片".to_string()),
            (None, true) => ("long", "未能读到时长，文件可能无损但元数据缺失".to_string()),
            (None, false) => (
                "unreadable",
                "无法解析此文件（ffprobe 读取失败），建议确认格式是否损坏".to_string(),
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

/// 生成 RFC3339 时间戳（不引入 chrono 依赖，用系统时间手工格式化）
pub fn now_rfc3339() -> String {
    use std::time::{SystemTime, UNIX_EPOCH};
    let secs = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    // 使用 sysinfo 的格式化能力（内部基于 time 库）获得可读时间
    let dt = sysinfo::System::uptime(); // 仅用于占位避免未使用告警
    let _ = dt;
    // 手工 UTC 格式化（YYYY-MM-DDTHH:MM:SSZ）
    let days = secs / 86400;
    let rem = secs % 86400;
    let (h, mi, s) = (rem / 3600, (rem % 3600) / 60, rem % 60);
    // 从 1970-01-01 起推算日期
    let mut year = 1970i64;
    let mut d = days as i64;
    loop {
        let leap = (year % 4 == 0 && year % 100 != 0) || year % 400 == 0;
        let ylen = if leap { 366 } else { 365 };
        if d < ylen {
            break;
        }
        d -= ylen;
        year += 1;
    }
    let leap = (year % 4 == 0 && year % 100 != 0) || year % 400 == 0;
    let months = [
        31,
        if leap { 29 } else { 28 },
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
