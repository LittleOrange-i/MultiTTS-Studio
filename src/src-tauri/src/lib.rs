//! Tauri 2 应用入口。
//!
//! 当前阶段承载「外壳 + 真实系统探测」能力：
//! - 窗口控制（最小化/最大化/关闭）与主题同步由前端调用 `@tauri-apps/api/window`；
//! - `hardware` 模块：真实 GPU/CPU/内存/磁盘检测（三级降级，检测不到就诚实返回未知）；
//! - `assets` 模块：引擎安装状态检测、素材目录扫描、音色资产持久化；
//! - engine-manager / packager / device-bridge 等重型模块按《三引擎集成方案》后续接入。

// 模块公开：供集成测试 / 自证示例 / 后续 Rust 内部模块直接调用；
// 下方 `#[tauri::command]` 函数只是这些能力的 IPC 薄封装。
pub mod assets;
pub mod hardware;

use assets::{EngineStatus, MaterialItem, VoiceAsset};
use hardware::HardwareInfo;

/// 采集完整硬件快照（GPU/CPU/内存/磁盘）。
/// 前端启动时调用一次，之后按需刷新。
#[tauri::command]
fn get_hardware_info() -> HardwareInfo {
    hardware::collect_hardware_info()
}

/// 轻量资源占用（CPU 使用率、内存），供状态栏低频轮询。
/// 返回 (cpu_usage_percent, mem_total_mb, mem_used_mb)
#[tauri::command]
fn get_resource_usage() -> (f32, u64, u64) {
    hardware::collect_resource_usage()
}

/// 检测全部 TTS 引擎的安装状态（真实扫描引擎目录）。
#[tauri::command]
fn get_engine_status() -> Vec<EngineStatus> {
    assets::detect_all_engines()
}

/// 扫描素材库目录，返回真实文件清单（含 ffprobe 元数据）。
#[tauri::command]
fn scan_materials() -> Vec<MaterialItem> {
    assets::scan_materials()
}

/// 读取已保存的音色资产（文件不存在则返回空列表，非 mock）。
#[tauri::command]
fn get_voices() -> Vec<VoiceAsset> {
    assets::load_voices()
}

/// 新增/覆盖一个音色资产并落盘，返回最新列表。
#[tauri::command]
fn add_voice(mut voice: VoiceAsset) -> Result<Vec<VoiceAsset>, String> {
    if voice.id.trim().is_empty() {
        return Err("音色 id 不能为空".into());
    }
    if voice.created_at.trim().is_empty() {
        voice.created_at = assets::now_rfc3339();
    }
    assets::add_voice(voice)
}

/// 删除一个音色资产并落盘，返回最新列表。
#[tauri::command]
fn remove_voice(id: String) -> Result<Vec<VoiceAsset>, String> {
    assets::remove_voice(&id)
}

/// 返回应用数据目录（供前端展示"文件都存这里"，也便于用户排查）。
#[tauri::command]
fn get_app_data_dir() -> String {
    assets::app_data_dir().to_string_lossy().to_string()
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![
            get_hardware_info,
            get_resource_usage,
            get_engine_status,
            scan_materials,
            get_voices,
            add_voice,
            remove_voice,
            get_app_data_dir,
        ])
        .run(tauri::generate_context!())
        .expect("启动 MultiTTS Studio 失败");
}
