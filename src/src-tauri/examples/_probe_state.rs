//! 探针：打印各引擎的真实就绪判定链路，定位"已下载却显示未就绪"的断点
use multitts_studio_lib::assets::*;
use std::path::Path;

fn main() {
    let root = app_data_dir();
    println!("=== 应用数据目录 ===");
    println!("  {}", root.display());
    println!("  models_root = {}", models_root().display());
    println!("  engines_root = {}", engines_root().display());

    println!("\n=== 各引擎权重目录候选与实际内容 ===");
    for id in ["offline", "gsv", "index", "breeze"] {
        println!("\n── {id} ──");
        for cand in weights_candidates(id) {
            let exists = cand.is_dir();
            let marker = cand.join(WEIGHTS_COMPLETE_MARKER);
            let has_marker = marker.is_file();
            let files = if exists {
                std::fs::read_dir(&cand)
                    .map(|it| it.flatten().count())
                    .unwrap_or(0)
            } else {
                0
            };
            println!(
                "   {}  dir={}  entries={}  marker={}",
                cand.display(),
                exists,
                files,
                has_marker
            );
        }
        let (installed, path, mb) = detect_weights(id);
        println!("   → detect_weights: installed={installed}  size_mb={mb:?}");
        println!("   → has_onnx_weights = {}", has_onnx_weights(id));
        if let Some(p) = &path {
            println!("   → path={p}");
            // 列出前 8 个条目
            if let Ok(it) = std::fs::read_dir(Path::new(p)) {
                for e in it.flatten().take(8) {
                    println!("        {}", e.file_name().to_string_lossy());
                }
            }
        }
    }

    println!("\n=== 引擎状态（前端消费的真实字段）===");
    for e in detect_all_engines() {
        println!(
            "  {:<8} installed={:<5} weights_installed={:<5} inference_ready={:<5}  note={}",
            e.id, e.installed, e.weights_installed, e.inference_weights_ready, e.weights_note
        );
    }
}
