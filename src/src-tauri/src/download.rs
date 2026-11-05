//! 引擎模型权重下载：从镜像仓库（魔搭社区 / HuggingFace / hf-mirror）逐文件拉取权重。
//!
//! 设计要点：
//! 1. **轻量客户端 + 可读错误**：下载在 Rust 侧进行（不经 webview，故不受 CSP 约束），
//!    失败一律返回人话原因（如"该镜像未收录此引擎"），不静默。
//! 2. **不做假**：仅在全部文件下载成功后写入完成标记，
//!    中断/取消留下的半包目录不会被 `assets::detect_weights` 判为"已下载"。
//! 3. v1 仅提供"已存在且大小一致即跳过"的粗粒度续传，不做 HTTP Range 与哈希校验。

use crate::assets::WEIGHTS_COMPLETE_MARKER;
use crate::settings::{self, DownloadMirror};
use serde::Serialize;
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use tauri::ipc::Channel;
use tokio::io::AsyncWriteExt;

// ============================================================
// 引擎 → 镜像仓库映射
// ============================================================

/// 某引擎在各镜像上的权重仓库（`None` 表示该镜像未收录，UI 据此提示切换镜像）
struct WeightRepo {
    engine_id: &'static str,
    /// 引擎展示名（用于人话错误提示）
    label: &'static str,
    /// 魔搭社区仓库
    modelscope: Option<&'static str>,
    /// HuggingFace 仓库（hf-mirror 同构复用，仅域名不同）
    huggingface: Option<&'static str>,
}

const WEIGHT_REPOS: &[WeightRepo] = &[
    WeightRepo {
        engine_id: "offline",
        label: "离线语音包",
        // sherpa-onnx 生态模型主要发布在 HuggingFace，魔搭社区未收录
        modelscope: None,
        huggingface: Some("csukuangfj/vits-zh-aishell3"),
    },
    WeightRepo {
        engine_id: "gsv",
        label: "GPT-SoVITS",
        modelscope: Some("AI-ModelScope/GPT-SoVITS"),
        huggingface: Some("lj1995/GPT-SoVITS"),
    },
    WeightRepo {
        engine_id: "index",
        label: "IndexTTS-2.5",
        modelscope: Some("IndexTeam/IndexTTS-2"),
        huggingface: Some("IndexTeam/IndexTTS-2"),
    },
    WeightRepo {
        engine_id: "breeze",
        label: "BreezeTTS-2",
        modelscope: Some("BreezeBlue/Breeze-TTS-2"),
        huggingface: Some("BreezeBlue/Breeze-TTS-2"),
    },
];

/// 镜像人话名称（提示文案用）
fn mirror_label(mirror: DownloadMirror) -> &'static str {
    match mirror {
        DownloadMirror::Modelscope => "魔搭社区",
        DownloadMirror::Huggingface => "HuggingFace",
        DownloadMirror::HfMirror => "hf-mirror 镜像",
    }
}

/// 解析某引擎在当前镜像下的权重仓库；该镜像未收录时给出可读错误
fn resolve_repo(engine_id: &str, mirror: DownloadMirror) -> Result<&'static str, String> {
    let spec = WEIGHT_REPOS
        .iter()
        .find(|r| r.engine_id == engine_id)
        .ok_or_else(|| format!("未知引擎：{engine_id}"))?;
    let repo = match mirror {
        DownloadMirror::Modelscope => spec.modelscope,
        DownloadMirror::Huggingface | DownloadMirror::HfMirror => spec.huggingface,
    };
    repo.ok_or_else(|| {
        format!(
            "{} 在{}未收录，请在设置中切换下载镜像",
            spec.label,
            mirror_label(mirror)
        )
    })
}

// ============================================================
// 对外结构（供 IPC / 前端）
// ============================================================

/// 下载目录清单项：告知前端"当前镜像下该引擎是否可下载"
#[derive(Debug, Clone, Serialize)]
pub struct DownloadCatalogItem {
    pub engine_id: String,
    /// 当前镜像标识（回显）
    pub mirror: String,
    /// 当前镜像是否收录该引擎
    pub available: bool,
    /// 仓库名（如 `IndexTeam/IndexTTS-2`）
    pub repo: Option<String>,
    /// 人话说明
    pub note: String,
}

/// 下载进度事件（Channel 推送，字段名即前端 TS 字段名）
#[derive(Debug, Clone, Serialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum DownloadEvent {
    /// 已解析清单，开始下载
    Started {
        engine_id: String,
        files_total: u32,
        bytes_total: u64,
    },
    /// 开始某个文件
    FileStart {
        path: String,
        index: u32,
        files_total: u32,
    },
    /// 整体进度
    Progress {
        bytes_done: u64,
        bytes_total: u64,
        files_done: u32,
        files_total: u32,
        percent: f32,
    },
    /// 某文件完成（skipped = 命中"大小一致则跳过"）
    FileDone { path: String, skipped: bool },
    /// 全部完成
    Finished { engine_id: String },
    /// 出错（随后命令也会返回 Err）
    Error { message: String },
}

/// 进行中的下载任务表（task_id → 取消标志），由 Tauri `manage` 持有
#[derive(Default)]
pub struct DownloadTasks(pub Mutex<HashMap<String, Arc<AtomicBool>>>);

/// 远端文件条目
struct RemoteFile {
    path: String,
    size: u64,
}

/// 下载过程中的计数（用于进度推送节流）
struct Counters {
    files_total: u32,
    files_done: u32,
    bytes_total: u64,
    bytes_done: u64,
}

// ============================================================
// 清单查询与下载
// ============================================================

/// 构造 HTTP 客户端。
/// 只设连接超时——整体 timeout 会误杀 GB 级大文件下载。
fn http_client() -> Result<reqwest::Client, String> {
    reqwest::Client::builder()
        .user_agent("MultiTTS-Studio/0.1 (Tauri desktop)")
        .connect_timeout(std::time::Duration::from_secs(30))
        .build()
        .map_err(|e| format!("初始化下载客户端失败：{e}"))
}

/// 拉取仓库文件清单（只保留文件，不含目录）
async fn list_files(
    client: &reqwest::Client,
    mirror: DownloadMirror,
    repo: &str,
) -> Result<Vec<RemoteFile>, String> {
    match mirror {
        DownloadMirror::Modelscope => {
            let (ns, name) = repo
                .split_once('/')
                .ok_or_else(|| format!("仓库名格式异常：{repo}"))?;
            let url = format!(
                "https://modelscope.cn/api/v1/models/{ns}/{name}/repo/files?Revision=master&Recursive=True"
            );
            let json: serde_json::Value = client
                .get(&url)
                .send()
                .await
                .map_err(|e| format!("获取魔搭文件清单失败：{e}"))?
                .json()
                .await
                .map_err(|e| format!("解析魔搭文件清单失败：{e}"))?;

            let files = json["Data"]["Files"]
                .as_array()
                .ok_or("魔搭文件清单结构异常（未找到 Data.Files）")?;
            Ok(files
                .iter()
                .filter_map(|f| {
                    // Type: blob = 文件，tree = 目录
                    if f["Type"].as_str() != Some("blob") {
                        return None;
                    }
                    let path = f["Path"].as_str()?.to_string();
                    Some(RemoteFile {
                        path,
                        size: f["Size"].as_u64().unwrap_or(0),
                    })
                })
                .collect())
        }
        DownloadMirror::Huggingface | DownloadMirror::HfMirror => {
            let url = format!("{}/api/models/{repo}/tree/main?recursive=true", hf_host(mirror));
            let json: serde_json::Value = client
                .get(&url)
                .send()
                .await
                .map_err(|e| format!("获取 {} 文件清单失败：{e}", mirror_label(mirror)))?
                .json()
                .await
                .map_err(|e| format!("解析文件清单失败：{e}"))?;

            let arr = json
                .as_array()
                .ok_or("文件清单结构异常（应为数组）")?;
            Ok(arr
                .iter()
                .filter_map(|f| {
                    if f["type"].as_str() != Some("file") {
                        return None;
                    }
                    let path = f["path"].as_str()?.to_string();
                    // LFS 大文件的真实体积在 lfs.size，顶层 size 只是指针大小
                    let size = f["lfs"]["size"]
                        .as_u64()
                        .or_else(|| f["size"].as_u64())
                        .unwrap_or(0);
                    Some(RemoteFile { path, size })
                })
                .collect())
        }
    }
}

/// 镜像对应的站点根地址
fn hf_host(mirror: DownloadMirror) -> &'static str {
    match mirror {
        DownloadMirror::HfMirror => "https://hf-mirror.com",
        _ => "https://huggingface.co",
    }
}

/// 单文件下载地址
fn file_url(mirror: DownloadMirror, repo: &str, path: &str) -> Result<String, String> {
    match mirror {
        DownloadMirror::Modelscope => {
            let (ns, name) = repo
                .split_once('/')
                .ok_or_else(|| format!("仓库名格式异常：{repo}"))?;
            Ok(format!(
                "https://modelscope.cn/api/v1/models/{ns}/{name}/repo?Revision=master&FilePath={}",
                encode_path(path)
            ))
        }
        DownloadMirror::Huggingface | DownloadMirror::HfMirror => {
            Ok(format!("{}/{repo}/resolve/main/{path}", hf_host(mirror)))
        }
    }
}

/// 极简 URL 路径编码（保留 `/` 与 unreserved 字符，其余按字节转 %XX）
fn encode_path(path: &str) -> String {
    let mut out = String::with_capacity(path.len());
    for b in path.bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' | b'/' => {
                out.push(b as char)
            }
            _ => out.push_str(&format!("%{b:02X}")),
        }
    }
    out
}

/// 磁盘空间预检：目标目录所在卷可用空间需大于总下载量的 1.1 倍
fn ensure_disk_space(target_dir: &Path, needed_bytes: u64) -> Result<(), String> {
    use sysinfo::Disks;

    let disks = Disks::new_with_refreshed_list();
    let target = target_dir.to_string_lossy().to_lowercase();

    let mut best: Option<(u64, usize)> = None; // (可用空间, 挂载点长度)
    for d in disks.list() {
        let mount = d.mount_point().to_string_lossy().to_lowercase();
        if mount.is_empty() || !target.starts_with(&mount) {
            continue;
        }
        let mlen = mount.len();
        if best.map_or(true, |(_, len)| mlen > len) {
            best = Some((d.available_space(), mlen));
        }
    }

    let Some((available, _)) = best else {
        return Ok(()); // 找不到对应卷就不阻断（不可据此编造结论）
    };
    let need = (needed_bytes as f64 * 1.1) as u64;
    if available < need {
        return Err(format!(
            "目标磁盘剩余空间不足：需要约 {:.1}GB，可用 {:.1}GB",
            need as f64 / 1024.0 / 1024.0 / 1024.0,
            available as f64 / 1024.0 / 1024.0 / 1024.0
        ));
    }
    Ok(())
}

/// 推送一次进度（IPC 失败不影响下载继续）
fn emit_progress(c: &Counters, ch: &Channel<DownloadEvent>) {
    let percent = if c.bytes_total == 0 {
        0.0
    } else {
        (c.bytes_done as f64 / c.bytes_total as f64 * 100.0).min(100.0) as f32
    };
    let _ = ch.send(DownloadEvent::Progress {
        bytes_done: c.bytes_done,
        bytes_total: c.bytes_total,
        files_done: c.files_done,
        files_total: c.files_total,
        percent,
    });
}

/// 清理上次中断残留的 `.part` 文件（避免被"大小一致则跳过"误判）
fn cleanup_part_files(dir: &Path) {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        if path.is_dir() {
            cleanup_part_files(&path);
        } else if path
            .file_name()
            .map(|n| n.to_string_lossy().ends_with(".part"))
            .unwrap_or(false)
        {
            let _ = std::fs::remove_file(&path);
        }
    }
}

/// 下载单个文件；返回 true 表示命中"已存在且大小一致"被跳过
async fn download_one(
    client: &reqwest::Client,
    mirror: DownloadMirror,
    repo: &str,
    file: &RemoteFile,
    root: &Path,
    cancel: &AtomicBool,
    counters: &mut Counters,
    on_event: &Channel<DownloadEvent>,
) -> Result<bool, String> {
    let dst: PathBuf = root.join(&file.path);

    // 粗粒度续传：已存在且大小一致则跳过
    if let Ok(meta) = std::fs::metadata(&dst) {
        if meta.is_file() && (file.size == 0 || meta.len() == file.size) {
            counters.files_done += 1;
            counters.bytes_done += meta.len();
            emit_progress(counters, on_event);
            return Ok(true);
        }
    }

    if let Some(parent) = dst.parent() {
        std::fs::create_dir_all(parent).map_err(|e| format!("创建目录失败：{e}"))?;
    }

    let url = file_url(mirror, repo, &file.path)?;
    let mut resp = client
        .get(&url)
        .send()
        .await
        .map_err(|e| format!("请求 {} 失败：{e}", file.path))?;
    if !resp.status().is_success() {
        return Err(format!(
            "下载 {} 失败：HTTP {}",
            file.path,
            resp.status().as_u16()
        ));
    }

    let file_name = dst
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default();
    let part = dst.with_file_name(format!("{file_name}.part"));

    let mut out = tokio::fs::File::create(&part)
        .await
        .map_err(|e| format!("创建临时文件 {} 失败：{e}", part.display()))?;

    let mut chunks: u64 = 0;
    loop {
        if cancel.load(Ordering::Relaxed) {
            drop(out);
            let _ = tokio::fs::remove_file(&part).await;
            return Err("已取消".into());
        }
        let chunk = resp
            .chunk()
            .await
            .map_err(|e| format!("传输中断 {}：{e}", file.path))?;
        let Some(data) = chunk else { break };
        out.write_all(&data)
            .await
            .map_err(|e| format!("写入 {} 失败：{e}", file.path))?;
        counters.bytes_done += data.len() as u64;
        chunks += 1;
        // 每 32 块推一次进度，兼顾流畅与 IPC 开销
        if chunks % 32 == 0 {
            emit_progress(counters, on_event);
        }
    }
    out.flush().await.map_err(|e| format!("刷盘失败：{e}"))?;
    drop(out);

    tokio::fs::rename(&part, &dst)
        .await
        .map_err(|e| format!("落盘失败 {}：{e}", dst.display()))?;
    counters.files_done += 1;
    emit_progress(counters, on_event);
    Ok(false)
}

/// 下载某引擎的全部权重到 `数据目录/models/<engine_id>/`。
/// 全部成功后才写完成标记；中途失败/取消则清理临时文件并返回错误。
pub async fn download_weights(
    engine_id: &str,
    cancel: Arc<AtomicBool>,
    on_event: Channel<DownloadEvent>,
) -> Result<(), String> {
    let mirror = settings::settings_snapshot().download_mirror;
    let repo = resolve_repo(engine_id, mirror)?;
    let root = crate::assets::weights_dir(engine_id);
    std::fs::create_dir_all(&root).map_err(|e| format!("创建权重目录失败：{e}"))?;
    cleanup_part_files(&root);

    let client = http_client()?;
    let files = list_files(&client, mirror, repo).await?;
    if files.is_empty() {
        let msg = format!("{} 文件清单为空（仓库 {repo}）", mirror_label(mirror));
        let _ = on_event.send(DownloadEvent::Error {
            message: msg.clone(),
        });
        return Err(msg);
    }

    let bytes_total: u64 = files.iter().map(|f| f.size).sum();
    ensure_disk_space(&root, bytes_total)?;

    // 重新开始下载即视为"未完成"，先撤销上一次的完成标记
    let marker = root.join(WEIGHTS_COMPLETE_MARKER);
    let _ = std::fs::remove_file(&marker);

    let _ = on_event.send(DownloadEvent::Started {
        engine_id: engine_id.to_string(),
        files_total: files.len() as u32,
        bytes_total,
    });

    let mut counters = Counters {
        files_total: files.len() as u32,
        files_done: 0,
        bytes_total,
        bytes_done: 0,
    };

    let result = async {
        for (index, file) in files.iter().enumerate() {
            let _ = on_event.send(DownloadEvent::FileStart {
                path: file.path.clone(),
                index: index as u32,
                files_total: counters.files_total,
            });
            let skipped =
                download_one(&client, mirror, repo, file, &root, &cancel, &mut counters, &on_event)
                    .await?;
            let _ = on_event.send(DownloadEvent::FileDone {
                path: file.path.clone(),
                skipped,
            });
        }
        Ok::<(), String>(())
    }
    .await;

    if let Err(e) = result {
        if e == "已取消" {
            cleanup_part_files(&root);
        }
        let _ = on_event.send(DownloadEvent::Error {
            message: e.clone(),
        });
        return Err(e);
    }

    // 写完成标记：唯一判据（半包不会被判为已下载）
    let marker_json = serde_json::json!({
        "engine_id": engine_id,
        "mirror": mirror.as_str(),
        "repo": repo,
        "files": counters.files_total,
        "bytes": counters.bytes_done,
        "finished_at": crate::assets::now_rfc3339(),
    });
    std::fs::write(
        &marker,
        serde_json::to_string_pretty(&marker_json).unwrap_or_default(),
    )
    .map_err(|e| format!("写入完成标记失败：{e}"))?;

    let _ = on_event.send(DownloadEvent::Finished {
        engine_id: engine_id.to_string(),
    });
    Ok(())
}

/// 当前镜像下的下载清单（只做本地映射表判定，不联网）
pub fn catalog() -> Vec<DownloadCatalogItem> {
    let mirror = settings::settings_snapshot().download_mirror;
    WEIGHT_REPOS
        .iter()
        .map(|r| {
            let repo = match mirror {
                DownloadMirror::Modelscope => r.modelscope,
                DownloadMirror::Huggingface | DownloadMirror::HfMirror => r.huggingface,
            };
            DownloadCatalogItem {
                engine_id: r.engine_id.to_string(),
                mirror: mirror.as_str().to_string(),
                available: repo.is_some(),
                repo: repo.map(|s| s.to_string()),
                note: match repo {
                    Some(name) => format!("将下载到 models/{}（仓库 {name}）", r.engine_id),
                    None => format!(
                        "{} 在{}未收录，请切换下载镜像",
                        r.label,
                        mirror_label(mirror)
                    ),
                },
            }
        })
        .collect()
}
