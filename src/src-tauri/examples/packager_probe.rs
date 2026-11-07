//! 探针：离线包组包链路端到端自证（格式依据见 docs/深度逆向报告）
//!
//! ## 为什么要这个探针
//!
//! 单元测试覆盖的是"函数对不对"，本探针回答的是
//! **"一个真实语音包从生成到校验到导入，整条链路是否成立、产出物长什么样"** ——
//! 它会打印真实的 config.yaml、真实的 zip 清单与真实的校验结论，
//! 让人可以直接肉眼比对 `fixtures/` 里的金标准样本。
//!
//! 运行：cargo run --example packager_probe
//!
//! ## 输出内容
//!
//! 1. 解析 `fixtures/` 里的真实样本（证明解析器认得金标准）
//! 2. round-trip：解析 → 重新生成 → 再解析（证明生成器能写出等价内容）
//! 3. 造一个真实模型目录 → 打包 → 打印 zip 清单与校验报告
//! 4. 导入刚打的包 → 打印读回的音色（证明闭环）

use multitts_studio_lib::packager::{
    ENGINE_CODE_SHERPA_DEFAULT, PackEvent, PackRequest, generate_config_yaml,
    import_offline_package, parse_config_yaml, validate_package_zip, SpeakerEntry, SpeakerGroup,
};
use std::path::{Path, PathBuf};
use std::sync::atomic::AtomicBool;
use tauri::ipc::Channel;

fn fixtures_dir() -> PathBuf {
    // src-tauri/ → src/ → 仓库根 → fixtures（工程实际在 src/ 子目录下）
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .and_then(|p| p.parent())
        .expect("src-tauri 应有两级父目录")
        .join("fixtures")
}

fn hr(title: &str) {
    println!("\n{}", "═".repeat(72));
    println!("  {title}");
    println!("{}", "═".repeat(72));
}

fn main() {
    // ────────── ① 解析真实金标准样本 ──────────
    hr("① 解析 fixtures 真实样本（金标准回归）");
    let dir = fixtures_dir();
    if !dir.is_dir() {
        println!("⚠ 未找到 fixtures 目录 {}，跳过该节", dir.display());
    } else {
        for name in [
            "bdet7s.config.yaml",
            "bdetts_star.config.yaml",
            "larktts.config.yaml",
            "bdetts_doubao.config.yaml",
        ] {
            let path = dir.join(name);
            let Ok(text) = std::fs::read_to_string(&path) else {
                println!("  跳过 {name}（不可读）");
                continue;
            };
            let groups = parse_config_yaml(&text);
            let total: usize = groups.iter().map(|g| g.speakers.len()).sum();
            let codes: Vec<&str> = groups.iter().map(|g| g.engine_code.as_str()).collect();
            let first = groups.first().and_then(|g| g.speakers.first());
            println!(
                "  {:<26} 引擎={:<10} 音色 {:>3} 条   首条={} / {}",
                name,
                codes.join(","),
                total,
                first.map(|s| s.code.as_str()).unwrap_or("-"),
                first.map(|s| s.name.as_str()).unwrap_or("-"),
            );
        }
    }

    // ────────── ② round-trip ──────────
    hr("② round-trip：解析 → 重新生成 → 再解析（等价性）");
    if dir.is_dir() {
        let path = dir.join("larktts.config.yaml");
        if let Ok(text) = std::fs::read_to_string(&path) {
            let original = parse_config_yaml(&text);
            let regenerated = generate_config_yaml(&original[0]);
            let reparsed = parse_config_yaml(&regenerated);
            println!("  原始音色数     = {}", original[0].speakers.len());
            println!("  重生成音色数   = {}", reparsed[0].speakers.len());
            let same = original[0].speakers.len() == reparsed[0].speakers.len()
                && original[0]
                    .speakers
                    .iter()
                    .zip(reparsed[0].speakers.iter())
                    .all(|(a, b)| a.code == b.code && a.name == b.name && a.avatar == b.avatar);
            println!("  字段一致性     = {}", if same { "✅ 完全一致" } else { "❌ 有差异" });

            // 打印真实的头几行，供肉眼比对 fixtures
            println!("\n  ── 重新生成的前 10 行（应与 fixtures/larktts.config.yaml 同构）──");
            for line in regenerated.lines().take(10) {
                println!("    {line}");
            }
        }
    }

    // ────────── ③ 造真实模型目录并打包 ──────────
    hr("③ 打包：真实模型目录 → zip（含字节进度）");
    let work = std::env::temp_dir().join("mts-packager-probe");
    let _ = std::fs::remove_dir_all(&work);
    let model_dir = work.join("xiaoming");
    std::fs::create_dir_all(model_dir.join("dict")).unwrap();
    // 造一个稍大的 onnx，让进度有多个采样点
    std::fs::write(model_dir.join("model.onnx"), vec![7u8; 3 * 1024 * 1024]).unwrap();
    std::fs::write(model_dir.join("model.int8.onnx"), vec![7u8; 1024 * 1024]).unwrap();
    std::fs::write(model_dir.join("tokens.txt"), "<blank> 0\na 1\nni 2\n").unwrap();
    std::fs::write(model_dir.join("lexicon.txt"), "你好 ni3 hao3\n").unwrap();
    std::fs::write(model_dir.join("number.fst"), b"fst").unwrap();
    std::fs::write(model_dir.join("date.fst"), b"fst").unwrap();
    std::fs::write(model_dir.join("phone.fst"), b"fst").unwrap();
    std::fs::write(model_dir.join("dict").join("jieba.dict"), b"dict").unwrap();
    println!("  模型目录：{}", model_dir.display());
    println!("  （含 model.onnx 3MB + int8 1MB + tokens/lexicon/3×fst/dict）");

    let out_dir = work.join("out");
    let req = PackRequest {
        voice_name: "小明的声音".to_string(),
        voice_code: "xiaoming".to_string(),
        engine_code: ENGINE_CODE_SHERPA_DEFAULT.to_string(),
        model_dir: model_dir.to_string_lossy().to_string(),
        avatar_path: None,
        sample_rate: 44100,
        speaker_id: None,
        gender: 1,
        desc: Some("探针生成的示例音色".to_string()),
        out_dir: out_dir.to_string_lossy().to_string(),
    };

    // 收集进度事件（Channel 回调收到的是已序列化的 body，这里只计数）
    let progress_count = std::sync::Arc::new(std::sync::atomic::AtomicUsize::new(0));
    let counter = std::sync::Arc::clone(&progress_count);
    let ch: Channel<PackEvent> = Channel::new(move |_msg| {
        counter.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        Ok(())
    });

    let cancel = AtomicBool::new(false);
    match multitts_studio_lib::packager::pack_offline_package(&req, &cancel, &ch) {
        Ok(zip_path) => {
            println!("\n  ✅ 打包成功：{zip_path}");
            println!("     进度事件数 = {}", progress_count.load(std::sync::atomic::Ordering::Relaxed));
            let size = std::fs::metadata(&zip_path).map(|m| m.len()).unwrap_or(0);
            println!("     包体积     = {:.2} MB", size as f64 / 1048576.0);

            // 打印 zip 内容清单
            println!("\n  ── 包内清单（首层必须有 config.yaml）──");
            if let Ok(f) = std::fs::File::open(&zip_path) {
                if let Ok(mut ar) = zip::ZipArchive::new(f) {
                    let mut names: Vec<(String, u64)> = (0..ar.len())
                        .filter_map(|i| {
                            ar.by_index(i)
                                .ok()
                                .map(|e| (e.name().to_string(), e.size()))
                        })
                        .collect();
                    names.sort();
                    for (n, s) in &names {
                        println!("     {:>9}  {n}", format!("{s} B"));
                    }
                    // 打印 config.yaml 全文（肉眼比对金标准）
                    if let Ok(mut e) = ar.by_name("config.yaml") {
                        let mut s = String::new();
                        use std::io::Read;
                        let _ = e.read_to_string(&mut s);
                        println!("\n  ── 包内 config.yaml 全文 ──");
                        for line in s.lines() {
                            println!("     {line}");
                        }
                    }
                }
            }

            // ────────── ④ 校验 ──────────
            hr("④ 校验 zip（§3.4 规则表）");
            match validate_package_zip(Path::new(&zip_path)) {
                Ok(r) => {
                    for item in &r.items {
                        let mark = if item.passed { "✅" } else { "❌" };
                        println!("  {mark} [{}] {}", item.id, item.message);
                    }
                    println!(
                        "\n  结论：{}（错误 {} / 警告 {}）",
                        if r.ok { "可交付" } else { "不可交付" },
                        r.error_count(),
                        r.warning_count()
                    );
                }
                Err(e) => println!("  ❌ 校验失败：{e}"),
            }

            // ────────── ⑤ 导入闭环 ──────────
            hr("⑤ 导入刚打的包（闭环验证）");
            match import_offline_package(&zip_path) {
                Ok(report) => {
                    println!("  读到音色 {} 个：", report.voices.len());
                    for v in &report.voices {
                        println!(
                            "    · {}（code={}，引擎={}，性别={}，采样率={}）",
                            v.name, v.code, v.engine_code, v.gender, v.sample_rate
                        );
                        println!(
                            "      模型目录：{}",
                            v.model_dir.as_deref().unwrap_or("(未定位到)")
                        );
                    }
                    println!("\n  解包目录：{}", report.extracted_dir.as_deref().unwrap_or("-"));
                    println!("  校验结论：{}", if report.validation.ok { "通过" } else { "有问题" });
                }
                Err(e) => println!("  ❌ 导入失败：{e}"),
            }

            println!("\n  提示：清理用 `rm -rf {}`", work.display());
        }
        Err(e) => println!("\n  ❌ 打包失败：{e}"),
    }

    // ────────── ⑥ 校验器负例（故意造错，证明它真的会拦） ──────────
    hr("⑥ 校验器负例：故意造不合格的包，看是否会被拦住");
    let bad = work.join("bad");
    std::fs::create_dir_all(&bad).unwrap();
    // 只放 config.yaml，不放模型；且 param 缺失
    let sp = SpeakerEntry::new("noparam", "缺参数的音色");
    let yaml = generate_config_yaml(&SpeakerGroup {
        engine_code: ENGINE_CODE_SHERPA_DEFAULT.to_string(),
        speakers: vec![sp],
    });
    std::fs::write(bad.join("config.yaml"), &yaml).unwrap();
    let r = multitts_studio_lib::packager::validate_package_dir(
        &bad,
        ENGINE_CODE_SHERPA_DEFAULT,
    );
    for item in &r.items {
        let mark = if item.passed { "✅" } else { "❌" };
        println!("  {mark} [{}] {}", item.id, item.message);
    }
    println!(
        "\n  结论：{}（应判定为不可交付，因为缺模型且缺 param）",
        if r.ok { "⚠ 竟然通过了" } else { "✅ 已正确拦住" }
    );
}
