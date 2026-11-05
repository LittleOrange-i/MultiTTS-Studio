//! 前后端契约测试：验证 Rust 序列化输出的 JSON 字段名与前端 TS 类型一致。
//! 这是"删除 mock 后"最关键的一环 —— 若字段名不匹配，前端会拿到 undefined
//! 而静默退化成"看起来像没数据"，与 mock 无异。
use multitts_studio_lib::assets::{EngineStatus, MaterialItem, VoiceAsset};
use multitts_studio_lib::hardware::{GpuInfo, HardwareInfo};

fn keys(v: &serde_json::Value) -> Vec<String> {
    v.as_object().unwrap().keys().cloned().collect()
}

#[test]
fn hardware_info_field_names_match_frontend() {
    let hw = HardwareInfo {
        cpu_name: "X".into(),
        cpu_cores: 8,
        cpu_usage: 1.0,
        mem_total_mb: 100,
        mem_used_mb: 50,
        gpus: vec![],
        primary_vram_total_mb: None,
        disk_available_gb: Some(1.0),
        disk_total_gb: Some(2.0),
        os_name: "Windows".into(),
        os_version: "11".into(),
    };
    let j = serde_json::to_value(&hw).unwrap();
    let k = keys(&j);
    // 前端 src/api/index.ts HardwareInfo 期望的字段
    for f in [
        "cpu_name", "cpu_cores", "cpu_usage", "mem_total_mb", "mem_used_mb",
        "gpus", "primary_vram_total_mb", "disk_available_gb", "disk_total_gb",
        "os_name", "os_version",
    ] {
        assert!(k.contains(&f.to_string()), "HardwareInfo 缺少字段 {f}（实际：{k:?}）");
    }
}

#[test]
fn gpu_info_has_vram_kind() {
    let g = GpuInfo {
        name: "Intel UHD".into(),
        vram_total_mb: Some(1000),
        vram_used_mb: None,
        vram_kind: "shared".into(),
        vendor: "intel".into(),
        is_accelerator: true,
        source: "registry+dxgi".into(),
    };
    let k = keys(&serde_json::to_value(&g).unwrap());
    for f in ["name", "vram_total_mb", "vram_used_mb", "vram_kind", "vendor", "is_accelerator", "source"] {
        assert!(k.contains(&f.to_string()), "GpuInfo 缺少字段 {f}");
    }
}

#[test]
fn engine_status_field_names_match_frontend() {
    let e = EngineStatus {
        id: "gsv".into(), installed: false, running: false,
        size_mb: None, path: None, license: "MIT".into(),
        recommend_vram_gb: 6, detection: "x".into(),
        weights_installed: false, weights_path: None, weights_size_mb: None,
        inference_weights_ready: false, weights_note: "权重未下载".into(),
    };
    let k = keys(&serde_json::to_value(&e).unwrap());
    for f in [
        "id", "installed", "running", "size_mb", "path", "license", "recommend_vram_gb",
        "weights_installed", "weights_path", "weights_size_mb",
        "inference_weights_ready", "weights_note", "detection",
    ] {
        assert!(k.contains(&f.to_string()), "EngineStatus 缺少字段 {f}");
    }
}

#[test]
fn settings_field_names_match_frontend() {
    // 前端 src/api/index.ts Settings 期望的字段与镜像取值
    let s = multitts_studio_lib::settings::Settings {
        data_dir: None,
        download_mirror: multitts_studio_lib::settings::DownloadMirror::Modelscope,
        keep_partial_downloads: true,
        use_system_proxy: true,
        proxy_url: None,
    };
    let j = serde_json::to_value(&s).unwrap();
    let k = keys(&j);
    for f in [
        "data_dir",
        "download_mirror",
        "keep_partial_downloads",
        "use_system_proxy",
        "proxy_url",
    ] {
        assert!(k.contains(&f.to_string()), "Settings 缺少字段 {f}（实际：{k:?}）");
    }
    assert_eq!(j["download_mirror"], "modelscope", "镜像标识应为 kebab-case");
    assert_eq!(j["keep_partial_downloads"], true);
    assert_eq!(
        serde_json::to_value(multitts_studio_lib::settings::DownloadMirror::HfMirror).unwrap(),
        "hf-mirror"
    );
}

#[test]
fn download_event_tag_is_kind() {
    // 前端按 kind 判别下载事件类型
    let ev = multitts_studio_lib::download::DownloadEvent::Started {
        engine_id: "index".into(),
        files_total: 3,
        bytes_total: 10,
    };
    let j = serde_json::to_value(&ev).unwrap();
    assert_eq!(j["kind"], "started");
    assert_eq!(j["engine_id"], "index");
    assert_eq!(j["files_total"], 3);
    assert_eq!(j["bytes_total"], 10);
}

#[test]
fn material_item_field_names_match_frontend() {
    let m = MaterialItem {
        id: "a".into(), name: "a.wav".into(), path: "p".into(), size_bytes: 1,
        duration_sec: Some(1.0), format: "wav".into(), sample_rate: Some(16000),
        channels: Some(1), health: "ok".into(), health_note: "n".into(),
    };
    let k = keys(&serde_json::to_value(&m).unwrap());
    for f in ["id","name","path","size_bytes","duration_sec","format","sample_rate","channels","health","health_note"] {
        assert!(k.contains(&f.to_string()), "MaterialItem 缺少字段 {f}");
    }
}

#[test]
fn voice_asset_field_names_match_frontend() {
    let v = VoiceAsset {
        id: "v1".into(), name: "声音".into(), platform: "offline".into(),
        created_at: "2026-01-01T00:00:00Z".into(), ref_audio: None,
        description: None, avatar: None,
    };
    let k = keys(&serde_json::to_value(&v).unwrap());
    for f in ["id","name","platform","created_at","ref_audio","description","avatar"] {
        assert!(k.contains(&f.to_string()), "VoiceAsset 缺少字段 {f}");
    }
}

#[test]
fn resource_usage_is_a_3_tuple() {
    // 前端期望 [cpu, memTotal, memUsed]，元组序列化为 JSON 数组
    let t: (f32, u64, u64) = (12.5, 32000, 20000);
    let j = serde_json::to_value(t).unwrap();
    assert!(j.is_array());
    assert_eq!(j.as_array().unwrap().len(), 3);
}

#[test]
fn proxy_resolution_reads_system_settings() {
    // 诊断：先看设置快照与本机代理端口连通性，再看解析结果
    let snapshot = multitts_studio_lib::settings::settings_snapshot();
    println!(
        "设置快照：use_system_proxy={} proxy_url={:?}",
        snapshot.use_system_proxy, snapshot.proxy_url
    );
    let addr = std::net::SocketAddr::from(([127, 0, 0, 1], 7897));
    let reachable =
        std::net::TcpStream::connect_timeout(&addr, std::time::Duration::from_millis(300)).is_ok();
    println!("本机 7897 可连 = {reachable}");

    let proxy = multitts_studio_lib::settings::resolve_proxy();
    if let Some(url) = &proxy {
        assert!(url.contains("://"), "代理地址应带协议前缀：{url}");
    }
    println!("当前解析到的代理：{proxy:?}");
}

#[test]
fn rfc3339_timestamp_is_well_formed() {
    let s = multitts_studio_lib::assets::now_rfc3339();
    // 形如 2026-11-05T09:30:00Z
    assert_eq!(s.len(), 20, "时间戳格式异常：{s}");
    assert!(s.ends_with('Z'), "应为 UTC：{s}");
    assert_eq!(&s[4..5], "-");
    assert_eq!(&s[10..11], "T");
    let year: i32 = s[0..4].parse().expect("年份应为数字");
    assert!(year >= 2024 && year <= 2100, "年份异常：{year}");
    let month: u32 = s[5..7].parse().expect("月份应为数字");
    assert!((1..=12).contains(&month), "月份越界：{month}");
    let day: u32 = s[8..10].parse().expect("日期应为数字");
    assert!((1..=31).contains(&day), "日期越界：{day}");
}
