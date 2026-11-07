//! 命令行探针：验证 Rust 侧能否正确定位 Python / engine 目录并拿到真实探测结果。
//!   cargo run --manifest-path src/src-tauri/Cargo.toml --example voice_engine_probe
//!
//! 注：探测命令是真实子进程（import torch 等），耗时可达数十秒；
//! 它们已改为 async + spawn_blocking（2026-11-07，修"进向导页卡死"），
//! 因此这里用 tokio 单线程 runtime 阻塞等待。
use serde_json::json;

fn main() {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .expect("构建 tokio runtime 失败")
        .block_on(async_main());
}

async fn async_main() {
    match multitts_studio_lib::voice_builder::probe_voice_engine(None).await {
        Ok(v) => {
            println!("== probe ==");
            println!("{}", serde_json::to_string_pretty(&v).unwrap());
        }
        Err(e) => println!("probe ERROR: {e}"),
    }
    match multitts_studio_lib::voice_builder::list_voice_sources(json!({
        "source": {"kind": "reference"},
        "data_dir": "C:/Users/LY/Desktop/MultiTTS-Studio"
    }))
    .await
    {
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
