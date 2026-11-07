//! 命令行探针：验证 Rust 侧能否正确定位 Python / engine 目录并拿到真实探测结果。
//!   cargo run --manifest-path src/src-tauri/Cargo.toml --example voice_engine_probe
use serde_json::json;

fn main() {
    match multitts_studio_lib::voice_builder::probe_voice_engine(None) {
        Ok(v) => {
            println!("== probe ==");
            println!("{}", serde_json::to_string_pretty(&v).unwrap());
        }
        Err(e) => println!("probe ERROR: {e}"),
    }
    match multitts_studio_lib::voice_builder::list_voice_sources(json!({
        "source": {"kind": "reference"},
        "data_dir": "C:/Users/LY/Desktop/MultiTTS-Studio"
    })) {
        Ok(v) => {
            println!("== sources ==");
            for s in v {
                println!("  {:10} available={} reason={}",
                    s.get("kind").and_then(|x| x.as_str()).unwrap_or("?"),
                    s.get("available").and_then(|x| x.as_bool()).unwrap_or(false),
                    s.get("reason").and_then(|x| x.as_str()).unwrap_or(""));
            }
        }
        Err(e) => println!("sources ERROR: {e}"),
    }
}
