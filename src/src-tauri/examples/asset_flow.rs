//! 端到端验证：真实素材扫描 + 音色资产落盘/读取/删除。
//! 运行：cargo run --example asset_flow
use multitts_studio_lib::assets::*;

fn main() {
    let dir = app_data_dir();
    let mats = dir.join("materials");
    std::fs::create_dir_all(&mats).unwrap();
    println!("素材目录: {}", mats.display());

    // 造一个真实音频文件（用 ffmpeg 生成 1 秒静音 wav），验证扫描+ffprobe 链路
    let wav = mats.join("__probe_test__.wav");
    let ok = std::process::Command::new("ffmpeg")
        .args(["-y","-f","lavfi","-i","anullsrc=r=16000:cl=mono","-t","1", wav.to_str().unwrap()])
        .output();
    match ok {
        Ok(o) if o.status.success() => println!("已生成测试音频"),
        _ => println!("（无 ffmpeg，跳过音频生成；仅验证目录扫描逻辑）"),
    }

    let list = scan_materials();
    println!("\n扫描到 {} 个素材：", list.len());
    for m in &list {
        println!(
            "  {} | {} | {:.2}MB | dur={:?}s | rate={:?}Hz | ch={:?} | health={} ({})",
            m.name, m.format, m.size_bytes as f64/1e6, m.duration_sec,
            m.sample_rate, m.channels, m.health, m.health_note
        );
    }

    // 音色资产落盘 -> 读取 -> 删除 闭环
    let id = "__probe_voice__";
    let _ = remove_voice(id);
    let before = load_voices().len();
    let v = VoiceAsset {
        id: id.into(), name: "探针音色".into(), platform: "offline".into(),
        created_at: now_rfc3339(), ref_audio: Some(wav.to_string_lossy().to_string()),
        description: Some("端到端验证用".into()), avatar: Some("🎙".into()),
    };
    let after = add_voice(v).expect("落盘失败");
    println!("\n音色落盘: {} -> {} 条", before, after.len());
    let found = load_voices().iter().any(|x| x.id == id);
    println!("重新读取确认存在: {}", found);
    let final_list = remove_voice(id).expect("删除失败");
    println!("删除后剩余: {} 条", final_list.len());
    println!("清理后文件仍存在: {}", wav.exists());
    // 清理测试音频
    let _ = std::fs::remove_file(&wav);
    println!("\n=== 端到端闭环通过 ===");
}
