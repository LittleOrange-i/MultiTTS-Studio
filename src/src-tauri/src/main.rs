// 生产构建下隐藏 Windows 控制台窗口（开发期保留日志输出）
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    multitts_studio_lib::run()
}