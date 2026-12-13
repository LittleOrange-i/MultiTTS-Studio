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
        id: "gsv".into(), installed: false, code_installed: false, running: false,
        size_mb: None, path: None, license: "MIT".into(),
        recommend_vram_gb: 6, detection: "x".into(),
        weights_installed: false, weights_path: None, weights_size_mb: None,
        inference_weights_ready: false, train_weight_ready: false,
        weights_note: "权重未下载".into(),
        cpu_capable: true, cpu_note: "支持 CPU 推理".into(),
    };
    let k = keys(&serde_json::to_value(&e).unwrap());
    for f in [
        "id", "installed", "code_installed", "running", "size_mb", "path", "license",
        "recommend_vram_gb",
        "weights_installed", "weights_path", "weights_size_mb",
        "inference_weights_ready", "train_weight_ready", "weights_note", "detection",
        // v4.2 新增：CPU 可用性标识（前端「引擎中心」据此显示「支持 CPU」徽标）
        "cpu_capable", "cpu_note",
    ] {
        assert!(k.contains(&f.to_string()), "EngineStatus 缺少字段 {f}");
    }
}

/// **回归防护**：只有权重、没有引擎代码目录时，也必须判为 `installed`。
///
/// 这正是本次修复的缺陷 —— 此前 `installed` 仅表示"`engines/<id>` 目录存在"，
/// 而全仓**没有任何代码会创建该目录**（权重全落在 `models/`），
/// 于是权重下完（实测 783MB、ONNX 齐全、完成标记在）仍报 `installed=false`：
/// UI 显示"未安装/未下载"、侧栏状态点不亮。
///
/// 该测试用**真实文件系统**构造"仅权重"状态，断言
/// `installed=true` 且 `code_installed=false`（两字段语义严格分离）。
#[test]
fn engine_with_only_weights_counts_as_installed() {
    use multitts_studio_lib::assets::{
        WEIGHTS_COMPLETE_MARKER, detect_all_engines, weights_dir,
    };

    // 选一个当前**未安装**的引擎做实验，避免污染用户已有数据
    let target = detect_all_engines()
        .into_iter()
        .find(|e| !e.installed)
        .map(|e| e.id);
    let Some(id) = target else {
        // 四个引擎都已就绪：无法构造"未安装"场景。跳过（不假装通过）
        eprintln!("跳过：所有引擎均已安装，无法构造『仅权重』场景");
        return;
    };

    let dir = weights_dir(&id);
    let created_dir = !dir.exists();
    if created_dir {
        std::fs::create_dir_all(&dir).expect("创建权重目录");
    }
    let marker = dir.join(WEIGHTS_COMPLETE_MARKER);
    let created_marker = !marker.exists();
    if created_marker {
        // 完成标记即"权重已下完"的判据（见 assets.rs::detect_weights）
        std::fs::write(&marker, "{}").expect("写入完成标记");
    }

    let after = detect_all_engines()
        .into_iter()
        .find(|e| e.id == id)
        .expect("应能取到该引擎");

    // 清理：只删自己创建的部分，不动用户数据
    if created_marker {
        let _ = std::fs::remove_file(&marker);
    }
    if created_dir {
        let _ = std::fs::remove_dir_all(&dir);
    }

    assert!(
        after.weights_installed,
        "刚写入完成标记，weights_installed 应为 true（引擎 {id}）"
    );
    assert!(
        after.installed,
        "只有权重、无引擎代码目录时 installed 也应为 true —— \
         这是『已下载却显示未安装』的回归防护（引擎 {id}，detection={}）",
        after.detection
    );
    assert!(
        !after.code_installed,
        "未放置引擎代码目录时 code_installed 应为 false（两字段语义须分离）"
    );
}

#[test]
fn settings_field_names_match_frontend() {
    // 前端 src/api/index.ts Settings 期望的字段与镜像取值
    let s = multitts_studio_lib::settings::Settings {
        data_dir: None,
        download_mirror: multitts_studio_lib::settings::DownloadMirror::Modelscope,
        keep_partial_downloads: true,
        // v4.2 新增：代理总开关（默认关闭）+ 端口自动探测开关 + 旧数据迁移标记
        proxy_enabled: false,
        auto_detect_proxy: false,
        use_system_proxy: true,
        proxy_url: None,
        legacy_migrated_to: None,
        // 2026-11-12 新增：参考音频自动降噪 / 音色对齐（均默认开启）
        denoise_enabled: true,
        timbre_match_enabled: true,
    };
    let j = serde_json::to_value(&s).unwrap();
    let k = keys(&j);
    for f in [
        "data_dir",
        "download_mirror",
        "keep_partial_downloads",
        "use_system_proxy",
        "proxy_url",
        "proxy_enabled",
        "auto_detect_proxy",
        "legacy_migrated_to",
        "denoise_enabled",
        "timbre_match_enabled",
    ] {
        assert!(k.contains(&f.to_string()), "Settings 缺少字段 {f}（实际：{k:?}）");
    }
    assert_eq!(j["download_mirror"], "modelscope", "镜像标识应为 kebab-case");
    assert_eq!(j["keep_partial_downloads"], true);
    // 默认必须**关闭**代理总开关 —— 这是"未开代理却被自动代理"缺陷的回归防护
    assert!(
        !multitts_studio_lib::settings::Settings::default().proxy_enabled,
        "代理总开关默认必须为关闭，否则会复现『未开系统代理却被自动启用』的问题"
    );
    assert!(
        !multitts_studio_lib::settings::Settings::default().auto_detect_proxy,
        "端口自动探测默认必须关闭"
    );
    // 参考音频降噪必须默认开启：IndexTTS-2.5 自身不会去掉参考音频里的背景声
    assert!(
        multitts_studio_lib::settings::Settings::default().denoise_enabled,
        "自动降噪默认必须开启，否则噪声参考音频会污染试听与训练语料"
    );
    assert!(
        multitts_studio_lib::settings::Settings::default().timbre_match_enabled,
        "音色对齐默认必须开启，否则零样本克隆会出现明显音色偏移"
    );
    assert_eq!(
        serde_json::to_value(multitts_studio_lib::settings::DownloadMirror::HfMirror).unwrap(),
        "hf-mirror"
    );
}

#[test]
fn proxy_test_result_field_names_match_frontend() {
    // 「代理」页的"测试连接"结果结构
    let r = multitts_studio_lib::settings::ProxyTestResult {
        ok: true,
        target: "https://example.com".into(),
        proxy: Some("http://127.0.0.1:7890".into()),
        status: Some(200),
        elapsed_ms: 123,
        message: "成功".into(),
    };
    let k = keys(&serde_json::to_value(&r).unwrap());
    for f in ["ok", "target", "proxy", "status", "elapsed_ms", "message"] {
        assert!(k.contains(&f.to_string()), "ProxyTestResult 缺少字段 {f}");
    }
}

#[test]
fn proxy_resolution_field_names_match_frontend() {
    // 「代理」页用于解释"为什么是这个地址"的结构
    let r = multitts_studio_lib::settings::ProxyResolution {
        enabled: false,
        effective: None,
        source: "disabled".into(),
        note: "未启用".into(),
    };
    let k = keys(&serde_json::to_value(&r).unwrap());
    for f in ["enabled", "effective", "source", "note"] {
        assert!(k.contains(&f.to_string()), "ProxyResolution 缺少字段 {f}");
    }
}

#[test]
fn migrate_report_field_names_match_frontend() {
    // 数据目录迁移的**真实统计**（供 UI 展示"到底迁了多少"）
    let r = multitts_studio_lib::settings::MigrateReport {
        source: Some("D:/old".into()),
        target: "D:/new".into(),
        files_copied: 12,
        bytes_copied: 3456,
        skipped: false,
        message: "已复制 12 个文件".into(),
    };
    let k = keys(&serde_json::to_value(&r).unwrap());
    for f in [
        "source", "target", "files_copied", "bytes_copied", "skipped", "message",
    ] {
        assert!(k.contains(&f.to_string()), "MigrateReport 缺少字段 {f}");
    }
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
    assert!((2024..=2100).contains(&year), "年份异常：{year}");
    let month: u32 = s[5..7].parse().expect("月份应为数字");
    assert!((1..=12).contains(&month), "月份越界：{month}");
    let day: u32 = s[8..10].parse().expect("日期应为数字");
    assert!((1..=31).contains(&day), "日期越界：{day}");
}

// ════════════════════════════════════════════════════════════
// 运行时安装事件（Channel 推送，字段名必须与前端 `api/index.ts` 的
// `RuntimeEvent` 判别联合一一对应 —— 前端按 `kind` 分派，字段名错则静默丢失）
// ════════════════════════════════════════════════════════════

#[test]
fn runtime_event_kinds_match_frontend() {
    use multitts_studio_lib::runtime::RuntimeEvent;

    // 前端 TS： { kind: "stage" | "progress" | "log" | "done" }
    let samples = [
        (RuntimeEvent::Stage { stage: "deps".into(), message: "安装依赖…".into() }, "stage"),
        (
            RuntimeEvent::Progress {
                downloaded: 1024,
                total: 4096,
                percent: 25.0,
                source: "deps",
            },
            "progress",
        ),
        (RuntimeEvent::Log { line: "Downloading torch (3.2GiB)".into() }, "log"),
        (RuntimeEvent::Done { ok: true, message: "完成".into() }, "done"),
    ];
    for (ev, expect_kind) in samples {
        let j = serde_json::to_value(&ev).unwrap();
        assert_eq!(
            j["kind"], expect_kind,
            "RuntimeEvent 的 kind 标识应为 snake_case 的 `{expect_kind}`，实际 {:?}",
            j["kind"]
        );
    }
}

#[test]
fn runtime_progress_event_field_names_match_frontend() {
    use multitts_studio_lib::runtime::RuntimeEvent;

    let j = serde_json::to_value(RuntimeEvent::Progress {
        downloaded: 33_554_432,
        total: 67_108_864,
        percent: 50.0,
        source: "deps",
    })
    .unwrap();
    let k = keys(&j);
    // 前端 `{ kind: "progress"; downloaded: number; total: number; percent: number; source: string }`
    for f in ["kind", "downloaded", "total", "percent", "source"] {
        assert!(k.contains(&f.to_string()), "Progress 事件缺少字段 {f}（实际：{k:?}）");
    }
    assert_eq!(j["downloaded"], 33_554_432u64);
    assert_eq!(j["total"], 67_108_864u64);
    assert_eq!(j["percent"], 50.0);
    // source 用于区分 uv 组件下载与依赖包下载（前端据此写阶段文案）
    assert_eq!(j["source"], "deps");
    assert_eq!(
        serde_json::to_value(RuntimeEvent::Progress {
            downloaded: 1,
            total: 2,
            percent: 50.0,
            source: "uv",
        })
        .unwrap()["source"],
        "uv"
    );
}

#[test]
fn runtime_stage_event_field_names_match_frontend() {
    use multitts_studio_lib::runtime::RuntimeEvent;
    let j = serde_json::to_value(RuntimeEvent::Stage {
        stage: "torch".into(),
        message: "正在安装 CUDA 版 PyTorch…".into(),
    })
    .unwrap();
    let k = keys(&j);
    // 前端 `{ kind: "stage"; stage: string; message: string }`
    for f in ["kind", "stage", "message"] {
        assert!(k.contains(&f.to_string()), "Stage 事件缺少字段 {f}（实际：{k:?}）");
    }
}
