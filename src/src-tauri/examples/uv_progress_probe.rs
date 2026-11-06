//! 探针：端到端验证「从 uv 日志还原真实下载进度」是否成立
//!
//! ## 关键前提（实测得出，勿凭直觉）
//!
//! uv 的**进度类输出走 stderr**，不是 stdout ——
//! 实测：`uv pip install ... 1>/dev/null` 时，`Downloading` / `Downloaded` /
//! `Installed` 等**全部仍在 stderr** 里。因此只监听 stdout 会一个样本都收不到
//! （初版实现就踩了这个坑）。
//!
//! 本探针监听的正是 **stderr**。
//!
//! ## 验收标准
//! 1. 进度**单调不减**（进度条硬要求）；
//! 2. 百分比恒在 0–100，且能走到 100；
//! 3. 总量与 uv 播报的包体积之和吻合。
//!
//! 运行：cargo run --example uv_progress_probe

use std::io::BufRead;
use std::process::{Command, Stdio};
use std::time::Instant;

fn parse_size_bytes(text: &str) -> Option<u64> {
    let t = text.trim();
    let split = t.find(|c: char| !c.is_ascii_digit() && c != '.')?;
    let (num, unit) = t.split_at(split);
    let value: f64 = num.parse().ok()?;
    let mult: f64 = match unit.trim().to_ascii_lowercase().as_str() {
        "b" => 1.0,
        "k" | "kb" | "kib" => 1024.0,
        "m" | "mb" | "mib" => 1048576.0,
        "g" | "gb" | "gib" => 1073741824.0,
        "t" | "tb" | "tib" => 1099511627776.0,
        _ => return None,
    };
    Some((value * mult) as u64)
}

fn normalize(name: &str) -> String {
    let base = name
        .rsplit(['/', '\\'])
        .next()
        .unwrap_or(name)
        .trim()
        .to_ascii_lowercase();
    let stem = base
        .split(['-', '_', '.'])
        .next()
        .unwrap_or(&base);
    stem.chars()
        .take_while(|c| c.is_ascii_alphanumeric())
        .collect()
}

fn main() -> Result<(), String> {
    let root = std::env::temp_dir().join("mts-uv-progress");
    let _ = std::fs::remove_dir_all(&root);
    let cache = root.join("cache");
    let venv = root.join("venv");
    std::fs::create_dir_all(&cache).map_err(|e| e.to_string())?;
    let uv = std::env::var("UV_BIN").unwrap_or_else(|_| "uv".to_string());

    let st = Command::new(&uv)
        .args(["venv", venv.to_str().unwrap(), "--python", "3.13"])
        .env("UV_CACHE_DIR", &cache)
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .map_err(|e| format!("uv venv 失败：{e}"))?;
    if !st.success() {
        return Err("uv venv 失败".into());
    }

    let python = venv.join("Scripts").join("python.exe");
    println!("=== 目标：scipy + matplotlib + pandas（约 75 MiB）===\n");
    println!("{:>7}  {:>12}  {:>12}  {:>7}   说明", "t(ms)", "已下载", "总量", "百分比");

    let mut child = Command::new(&uv)
        .args([
            "pip", "install", "--python", python.to_str().unwrap(),
            "scipy", "matplotlib", "pandas",
        ])
        .env("UV_CACHE_DIR", &cache)
        .env("UV_DEFAULT_INDEX", "https://pypi.tuna.tsinghua.edu.cn/simple")
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| format!("启动 uv 失败：{e}"))?;

    // 只接 stderr：uv 的进度输出在这里（见文件头说明）
    let stream = child.stderr.take().ok_or("无 stderr")?;
    let start = Instant::now();

    // 与 runtime.rs 的 DownloadTally 同口径的本地实现（探针不依赖 lib 私有类型）
    let mut known: std::collections::HashMap<String, u64> = Default::default();
    let mut finished: std::collections::HashMap<String, u64> = Default::default();
    let mut peak = 0u64;
    let mut regressions = 0usize;
    let mut samples = 0usize;
    let mut last_total = 0u64;

    for line in std::io::BufReader::new(stream).lines().map_while(Result::ok) {
        let trimmed = line.trim().to_string();
        let mut changed = false;
        let mut note = String::new();

        if let Some(rest) = trimmed.strip_prefix("Downloading ") {
            if let (Some(o), Some(c)) = (rest.rfind('('), rest.rfind(')')) {
                if c > o {
                    let name = rest[..o].trim().to_string();
                    if let Some(b) = parse_size_bytes(&rest[o + 1..c]) {
                        known.insert(normalize(&name), b);
                        note = format!("开始下载 {name} ({})", &rest[o + 1..c]);
                        changed = true;
                    }
                }
            }
        } else if let Some(rest) = trimmed.strip_prefix("Downloaded ") {
            let name = rest.trim().to_string();
            let key = normalize(&name);
            let b = known.get(&key).copied().unwrap_or(0);
            finished.insert(key, b);
            note = format!("完成 {name}");
            changed = true;
        }

        if !changed {
            continue;
        }
        let total: u64 = known.values().sum();
        let done: u64 = finished.values().sum();
        if done < peak {
            regressions += 1;
        }
        peak = peak.max(done);
        last_total = total;
        if total > 0 {
            samples += 1;
            let pct = (peak as f64 / total as f64 * 100.0).min(100.0);
            println!(
                "{:>7}  {:>12}  {:>12}  {:>6.1}%   {}",
                start.elapsed().as_millis(),
                peak,
                total,
                pct,
                note
            );
        }
    }
    let _ = child.wait();

    println!("\n=== 验收 ===");
    println!("产生的进度样本数   = {samples}");
    println!("单调性回退次数     = {regressions}（应为 0 —— 实现里做了峰值化）");
    println!(
        "最终 已下载/总量   = {peak} / {last_total} = {:.1} MiB / {:.1} MiB",
        peak as f64 / 1048576.0,
        last_total as f64 / 1048576.0
    );
    println!(
        "百分比             = {:.1}%",
        if last_total > 0 { peak as f64 / last_total as f64 * 100.0 } else { 0.0 }
    );

    let ok = samples > 0 && last_total > 0 && peak == last_total;
    println!(
        "\n{}",
        if ok {
            "✅ 能从 uv 日志还原真实、单调、可达 100% 的下载进度"
        } else {
            "❌ 未达验收标准"
        }
    );
    let _ = std::fs::remove_dir_all(&root);
    Ok(())
}
