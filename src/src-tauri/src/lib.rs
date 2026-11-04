/// Tauri 2 应用入口。
///
/// 当前阶段仅承载"外壳 + 无边框窗口"能力：
/// - 窗口控制（最小化/最大化/关闭）与主题同步由前端调用 `@tauri-apps/api/window` 完成；
/// - engine-manager / packager / device-bridge 等 Rust 模块按《三引擎集成方案》后续接入。
#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .run(tauri::generate_context!())
        .expect("启动 MultiTTS Studio 失败");
}