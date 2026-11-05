//! 引擎模型权重下载：从镜像仓库（魔搭社区 / HuggingFace / hf-mirror）下载权重。
//!
//! 能力：
//! 1. **分片并发**：单文件超过阈值时按 HTTP `Range` 拆片并发拉取（三镜像实测均支持 206）；
//! 2. **断点续传**：`.part` + `.part.meta.json` 记录已完成分片与远端 ETag，
//!    中断/取消后下次可接着下；远端文件变化（ETag/大小不同）则自动丢弃旧进度重来；
//! 3. **完整性校验**：优先 SHA-256（HuggingFace `lfs.oid`、魔搭 `Sha256` 字段），
//!    镜像未提供哈希时退化为大小校验（诚实降级，不假装"已校验"）；
//! 4. **多文件并发**：小文件密集的仓库按批并发，减少串行往返等待。
//!
//! 设计原则：**不做假**——只有全部文件下载且校验通过后才写完成标记，
//! 半包或校验失败的文件不会被 `assets::detect_weights` 判为"已下载"。

use crate::assets::WEIGHTS_COMPLETE_MARKER;
use crate::settings::{self, DownloadMirror};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::{HashMap, HashSet};
use std::io::{Read, SeekFrom};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use tauri::ipc::Channel;
use tokio::io::{AsyncSeekExt, AsyncWriteExt};

// ============================================================
// 下载调优参数
// ============================================================

/// 单文件超过该体积才做分片并发（小文件分片反而更慢）
const CHUNK_THRESHOLD: u64 = 8 * 1024 * 1024;
/// 单文件最大分片数
const MAX_CHUNKS: u64 = 4;
/// 单片最小体积（文件较小时据此减少片数）
const MIN_CHUNK_SIZE: u64 = 2 * 1024 * 1024;
/// 同时下载的文件数（总连接数 ≈ 该值 × MAX_CHUNKS）
const FILE_CONCURRENCY: usize = 3;
/// 每接收多少个数据块推送一次进度
const PROGRESS_EMIT_CHUNKS: u64 = 24;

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
    /// 某文件完成（skipped = 命中"已存在且大小一致则跳过"）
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
#[derive(Debug, Clone)]
struct RemoteFile {
    path: String,
    size: u64,
    /// 期望的 SHA-256（小写十六进制）；镜像未提供时为 None
    sha256: Option<String>,
}

/// 未完成文件的续传元数据（`.part.meta.json`）
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
struct PartMeta {
    /// 远端 ETag（用于判断远端文件是否已变化）
    etag: String,
    /// 远端文件总大小
    size: u64,
    /// 分片大小（续传时必须沿用，否则片边界不一致）
    chunk_size: u64,
    /// 已完成的分片序号
    done: Vec<u32>,
}

/// 单次任务内共享的下载上下文（便于在并发任务间克隆）
#[derive(Clone)]
struct DlCtx {
    client: reqwest::Client,
    mirror: DownloadMirror,
    repo: String,
    root: PathBuf,
    cancel: Arc<AtomicBool>,
    bytes_done: Arc<AtomicU64>,
    files_done: Arc<AtomicU32>,
    files_total: u32,
    bytes_total: u64,
    on_event: Channel<DownloadEvent>,
}

/// 分片能力探测结果
struct RangeProbe {
    /// 远端 ETag（去引号）；取不到时为空串
    etag: String,
    /// 远端文件总大小（取自 Content-Range）
    total: u64,
}

// ============================================================
// 清单查询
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

/// 校验并规整 SHA-256 字符串（非 64 位十六进制一律视为"无哈希"）
fn normalize_sha256(raw: Option<&str>) -> Option<String> {
    let value = raw?.trim();
    if value.len() == 64 && value.chars().all(|c| c.is_ascii_hexdigit()) {
        Some(value.to_ascii_lowercase())
    } else {
        None
    }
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
                        // 魔搭仅部分文件带 Sha256，空串/非法值视为无哈希
                        sha256: normalize_sha256(f["Sha256"].as_str()),
                    })
                })
                .collect())
        }
        DownloadMirror::Huggingface | DownloadMirror::HfMirror => {
            let url = format!(
                "{}/api/models/{repo}/tree/main?recursive=true",
                hf_host(mirror)
            );
            let json: serde_json::Value = client
                .get(&url)
                .send()
                .await
                .map_err(|e| format!("获取 {} 文件清单失败：{e}", mirror_label(mirror)))?
                .json()
                .await
                .map_err(|e| format!("解析文件清单失败：{e}"))?;

            let arr = json.as_array().ok_or("文件清单结构异常（应为数组）")?;
            Ok(arr
                .iter()
                .filter_map(|f| {
                    if f["type"].as_str() != Some("file") {
                        return None;
                    }
                    let path = f["path"].as_str()?.to_string();
                    // LFS 大文件的真实体积与 sha256 都在 lfs 对象里
                    let size = f["lfs"]["size"]
                        .as_u64()
                        .or_else(|| f["size"].as_u64())
                        .unwrap_or(0);
                    Some(RemoteFile {
                        path,
                        size,
                        sha256: normalize_sha256(f["lfs"]["oid"].as_str()),
                    })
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

// ============================================================
// 进度与临时文件工具
// ============================================================

/// 推送一次进度（IPC 失败不影响下载继续）
fn emit_progress(ctx: &DlCtx) {
    let done = ctx.bytes_done.load(Ordering::Relaxed);
    let files_done = ctx.files_done.load(Ordering::Relaxed);
    let percent = if ctx.bytes_total == 0 {
        0.0
    } else {
        ((done as f64 / ctx.bytes_total as f64) * 100.0).min(100.0) as f32
    };
    let _ = ctx.on_event.send(DownloadEvent::Progress {
        bytes_done: done,
        bytes_total: ctx.bytes_total,
        files_done,
        files_total: ctx.files_total,
        percent,
    });
}

/// 临时文件路径：`<文件名>.part`
fn part_path(dst: &Path) -> PathBuf {
    let name = dst
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default();
    dst.with_file_name(format!("{name}.part"))
}

/// 续传元数据路径：`<文件名>.part.meta.json`
fn meta_path_of(dst: &Path) -> PathBuf {
    let name = dst
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default();
    dst.with_file_name(format!("{name}.part.meta.json"))
}

fn load_part_meta(path: &Path) -> PartMeta {
    std::fs::read_to_string(path)
        .ok()
        .and_then(|text| serde_json::from_str(&text).ok())
        .unwrap_or_default()
}

fn save_part_meta(path: &Path, meta: &PartMeta) {
    if let Ok(json) = serde_json::to_string(meta) {
        let _ = std::fs::write(path, json);
    }
}

/// 单文件的分片大小：按最大片数切分，但不小于 MIN_CHUNK_SIZE
fn choose_chunk_size(size: u64) -> u64 {
    let by_count = size.div_ceil(MAX_CHUNKS);
    by_count.max(MIN_CHUNK_SIZE).min(size.max(1))
}

/// 第 index 片的字节区间（闭区间）
fn chunk_range(size: u64, chunk_size: u64, index: u32) -> (u64, u64) {
    let start = index as u64 * chunk_size;
    let end = (start + chunk_size - 1).min(size.saturating_sub(1));
    (start, end)
}

/// 第 index 片的字节数
fn chunk_len(size: u64, chunk_size: u64, index: u32) -> u64 {
    let (start, end) = chunk_range(size, chunk_size, index);
    end.saturating_sub(start) + 1
}

/// 流式计算文件 SHA-256（阻塞 IO，调用方须放在阻塞线程里）
fn sha256_of_file(path: &Path) -> Result<String, String> {
    let file = std::fs::File::open(path).map_err(|e| format!("打开文件失败：{e}"))?;
    let mut reader = std::io::BufReader::with_capacity(1 << 20, file);
    let mut hasher = Sha256::new();
    let mut buf = vec![0u8; 1 << 20];
    loop {
        let n = reader.read(&mut buf).map_err(|e| format!("读取文件失败：{e}"))?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    Ok(format!("{:x}", hasher.finalize()))
}

// ============================================================
// 分片下载
// ============================================================

/// 探测镜像是否支持分片（发 `Range: bytes=0-0`，能拿到 206 即可分片）
async fn probe_range(client: &reqwest::Client, url: &str) -> Result<Option<RangeProbe>, String> {
    let resp = client
        .get(url)
        .header(reqwest::header::RANGE, "bytes=0-0")
        .send()
        .await
        .map_err(|e| format!("探测分片支持失败：{e}"))?;

    if resp.status() != reqwest::StatusCode::PARTIAL_CONTENT {
        return Ok(None);
    }
    let etag = resp
        .headers()
        .get(reqwest::header::ETAG)
        .and_then(|v| v.to_str().ok())
        .unwrap_or("")
        .trim_matches('"')
        .to_string();
    let total = resp
        .headers()
        .get(reqwest::header::CONTENT_RANGE)
        .and_then(|v| v.to_str().ok())
        .and_then(|s| s.rsplit('/').next())
        .and_then(|s| s.trim().parse::<u64>().ok())
        .unwrap_or(0);

    Ok(Some(RangeProbe { etag, total }))
}

/// 下载单个分片到 `.part` 的对应偏移
async fn download_chunk(
    ctx: &DlCtx,
    url: &str,
    part: &Path,
    start: u64,
    end: u64,
    index: u32,
) -> Result<(), String> {
    let mut resp = ctx
        .client
        .get(url)
        .header(reqwest::header::RANGE, format!("bytes={start}-{end}"))
        .send()
        .await
        .map_err(|e| format!("分片 {index} 请求失败：{e}"))?;

    if resp.status() != reqwest::StatusCode::PARTIAL_CONTENT {
        return Err(format!(
            "镜像不支持分片下载（HTTP {}），请稍后重试或切换镜像",
            resp.status().as_u16()
        ));
    }

    // 多分片并发写同一文件：各自打开句柄并 seek 到本片起点
    let mut file = tokio::fs::OpenOptions::new()
        .write(true)
        .open(part)
        .await
        .map_err(|e| format!("打开临时文件失败：{e}"))?;
    file.seek(SeekFrom::Start(start))
        .await
        .map_err(|e| format!("定位临时文件失败：{e}"))?;

    let expect = end - start + 1;
    let mut written = 0u64;
    let mut blocks = 0u64;
    loop {
        if ctx.cancel.load(Ordering::Relaxed) {
            return Err("已取消".into());
        }
        let chunk = resp
            .chunk()
            .await
            .map_err(|e| format!("分片 {index} 传输中断：{e}"))?;
        let Some(data) = chunk else { break };
        file.write_all(&data)
            .await
            .map_err(|e| format!("分片 {index} 写入失败：{e}"))?;
        written += data.len() as u64;
        ctx.bytes_done.fetch_add(data.len() as u64, Ordering::Relaxed);
        blocks += 1;
        if blocks % PROGRESS_EMIT_CHUNKS == 0 {
            emit_progress(ctx);
        }
    }
    file.flush().await.map_err(|e| format!("分片 {index} 刷盘失败：{e}"))?;

    if written != expect {
        return Err(format!("分片 {index} 数据不完整（{written}/{expect} 字节）"));
    }
    emit_progress(ctx);
    Ok(())
}

/// 分片并发下载（支持断点续传）
async fn download_chunked(
    ctx: &DlCtx,
    url: &str,
    file: &RemoteFile,
    probe: RangeProbe,
) -> Result<(), String> {
    let size = if probe.total > 0 { probe.total } else { file.size };
    if size == 0 {
        return Err("镜像未返回文件长度，无法分片下载".into());
    }
    let dst = ctx.root.join(&file.path);
    let part = part_path(&dst);
    let meta_path = meta_path_of(&dst);

    // 续传判定：ETag 与大小都与上次一致才复用旧进度
    let mut meta = load_part_meta(&meta_path);
    let resumable = meta.chunk_size > 0
        && meta.size == size
        && !meta.etag.is_empty()
        && meta.etag == probe.etag;
    if !resumable {
        meta = PartMeta {
            etag: probe.etag.clone(),
            size,
            chunk_size: choose_chunk_size(size),
            done: Vec::new(),
        };
        let _ = std::fs::remove_file(&part);
    }
    let chunk_size = meta.chunk_size;
    let total_chunks = size.div_ceil(chunk_size) as u32;

    // 预分配磁盘空间；续传时 set_len 不会破坏已写入的数据
    {
        let handle = tokio::fs::OpenOptions::new()
            .create(true)
            .write(true)
            .open(&part)
            .await
            .map_err(|e| format!("创建临时文件失败：{e}"))?;
        handle
            .set_len(size)
            .await
            .map_err(|e| format!("预分配文件空间失败：{e}"))?;
    }

    // 已完成分片计入进度（续传时用户能看到"从一半继续"）
    let done_seed: HashSet<u32> = meta.done.iter().copied().collect();
    let resumed_bytes: u64 = meta
        .done
        .iter()
        .map(|i| chunk_len(size, chunk_size, *i))
        .sum();
    if resumed_bytes > 0 {
        ctx.bytes_done.fetch_add(resumed_bytes, Ordering::Relaxed);
        emit_progress(ctx);
    }

    let done = Arc::new(Mutex::new(done_seed));
    let mut set = tokio::task::JoinSet::new();
    for index in 0..total_chunks {
        if done.lock().map(|g| g.contains(&index)).unwrap_or(false) {
            continue;
        }
        let (start, end) = chunk_range(size, chunk_size, index);
        let task_ctx = ctx.clone();
        let task_url = url.to_string();
        let task_part = part.clone();
        set.spawn(async move {
            download_chunk(&task_ctx, &task_url, &task_part, start, end, index)
                .await
                .map(|_| index)
        });
    }

    while let Some(joined) = set.join_next().await {
        match joined {
            Ok(Ok(index)) => {
                // 每完成一片就落盘元数据，进程被强杀也能续传
                let snapshot = {
                    let mut guard = done.lock().map_err(|_| "分片状态锁已损坏")?;
                    guard.insert(index);
                    guard.iter().copied().collect::<Vec<u32>>()
                };
                save_part_meta(
                    &meta_path,
                    &PartMeta {
                        etag: probe.etag.clone(),
                        size,
                        chunk_size,
                        done: snapshot,
                    },
                );
            }
            Ok(Err(e)) => {
                set.shutdown().await;
                return Err(e);
            }
            Err(e) => {
                set.shutdown().await;
                return Err(format!("分片任务异常：{e}"));
            }
        }
    }
    Ok(())
}

/// 单连接流式下载（小文件或镜像不支持分片时使用）
async fn download_stream(ctx: &DlCtx, url: &str, part: &Path) -> Result<(), String> {
    let mut resp = ctx
        .client
        .get(url)
        .send()
        .await
        .map_err(|e| format!("请求失败：{e}"))?;
    if !resp.status().is_success() {
        return Err(format!("下载失败：HTTP {}", resp.status().as_u16()));
    }

    let mut out = tokio::fs::File::create(part)
        .await
        .map_err(|e| format!("创建临时文件失败：{e}"))?;
    let mut blocks = 0u64;
    loop {
        if ctx.cancel.load(Ordering::Relaxed) {
            // 保留 .part：下次可续传/覆盖，不丢已完成数据
            return Err("已取消".into());
        }
        let chunk = resp.chunk().await.map_err(|e| format!("传输中断：{e}"))?;
        let Some(data) = chunk else { break };
        out.write_all(&data)
            .await
            .map_err(|e| format!("写入失败：{e}"))?;
        ctx.bytes_done.fetch_add(data.len() as u64, Ordering::Relaxed);
        blocks += 1;
        if blocks % PROGRESS_EMIT_CHUNKS == 0 {
            emit_progress(ctx);
        }
    }
    out.flush().await.map_err(|e| format!("刷盘失败：{e}"))?;
    emit_progress(ctx);
    Ok(())
}

/// 校验临时文件：先比大小，有期望哈希时再算 SHA-256。
/// 校验不通过即删除临时文件（数据不可信，宁可重下）。
async fn verify_part(part: &Path, file: &RemoteFile) -> Result<(), String> {
    let meta = std::fs::metadata(part).map_err(|e| format!("读取临时文件失败：{e}"))?;
    if file.size > 0 && meta.len() != file.size {
        let _ = std::fs::remove_file(part);
        return Err(format!(
            "{} 下载不完整（{}/{} 字节），已丢弃",
            file.path,
            meta.len(),
            file.size
        ));
    }

    if let Some(expected) = file.sha256.clone() {
        let path = part.to_path_buf();
        let actual = tokio::task::spawn_blocking(move || sha256_of_file(&path))
            .await
            .map_err(|e| format!("校验任务异常：{e}"))??;
        if !actual.eq_ignore_ascii_case(&expected) {
            let _ = std::fs::remove_file(part);
            return Err(format!("{} SHA-256 校验失败，已丢弃，请重试", file.path));
        }
    }
    Ok(())
}

/// 下载单个文件（返回 true 表示命中"已存在且大小一致"被跳过）
async fn download_file(ctx: &DlCtx, file: &RemoteFile, index: u32) -> Result<bool, String> {
    let dst = ctx.root.join(&file.path);

    // 已存在的文件：比对大小即可（下载完成的文件在流程内已过哈希校验）
    if let Ok(meta) = std::fs::metadata(&dst) {
        if meta.is_file() && (file.size == 0 || meta.len() == file.size) {
            ctx.bytes_done.fetch_add(meta.len(), Ordering::Relaxed);
            ctx.files_done.fetch_add(1, Ordering::Relaxed);
            emit_progress(ctx);
            return Ok(true);
        }
    }

    if let Some(parent) = dst.parent() {
        std::fs::create_dir_all(parent).map_err(|e| format!("创建目录失败：{e}"))?;
    }
    let url = file_url(ctx.mirror, &ctx.repo, &file.path)?;
    let part = part_path(&dst);
    let meta_path = meta_path_of(&dst);

    let _ = ctx.on_event.send(DownloadEvent::FileStart {
        path: file.path.clone(),
        index,
        files_total: ctx.files_total,
    });

    // 大文件先探测分片能力，能分片就并发拉取；否则退回单连接
    let mut chunked = false;
    if file.size > CHUNK_THRESHOLD {
        if let Some(probe) = probe_range(&ctx.client, &url).await? {
            download_chunked(ctx, &url, file, probe).await?;
            chunked = true;
        }
    }
    if !chunked {
        download_stream(ctx, &url, &part).await?;
    }

    verify_part(&part, file).await?;
    tokio::fs::rename(&part, &dst)
        .await
        .map_err(|e| format!("落盘失败 {}：{e}", dst.display()))?;
    let _ = std::fs::remove_file(&meta_path);

    ctx.files_done.fetch_add(1, Ordering::Relaxed);
    let _ = ctx.on_event.send(DownloadEvent::FileDone {
        path: file.path.clone(),
        skipped: false,
    });
    emit_progress(ctx);
    Ok(false)
}

/// 按批并发下载全部文件（批内并发、批间顺序，避免一次开太多连接）
async fn download_all(ctx: &DlCtx, files: &[RemoteFile]) -> Result<(), String> {
    for (batch_index, batch) in files.chunks(FILE_CONCURRENCY).enumerate() {
        let mut set = tokio::task::JoinSet::new();
        for (offset, file) in batch.iter().enumerate() {
            let index = (batch_index * FILE_CONCURRENCY + offset) as u32;
            let task_ctx = ctx.clone();
            let task_file = file.clone();
            set.spawn(async move { download_file(&task_ctx, &task_file, index).await });
        }
        while let Some(joined) = set.join_next().await {
            match joined {
                Ok(Ok(_skipped)) => {}
                Ok(Err(e)) => {
                    set.shutdown().await;
                    return Err(e);
                }
                Err(e) => {
                    set.shutdown().await;
                    return Err(format!("下载任务异常：{e}"));
                }
            }
        }
    }
    Ok(())
}

// ============================================================
// 对外入口
// ============================================================

/// 下载某引擎的全部权重到 `数据目录/models/<engine_id>/`。
/// 全部文件下载并通过校验后才写完成标记；中途失败/取消则保留 `.part` 供下次续传。
pub async fn download_weights(
    engine_id: &str,
    cancel: Arc<AtomicBool>,
    on_event: Channel<DownloadEvent>,
) -> Result<(), String> {
    let mirror = settings::settings_snapshot().download_mirror;
    let repo = resolve_repo(engine_id, mirror)?;
    let root = crate::assets::weights_dir(engine_id);
    std::fs::create_dir_all(&root).map_err(|e| format!("创建权重目录失败：{e}"))?;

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

    let ctx = DlCtx {
        client,
        mirror,
        repo: repo.to_string(),
        root: root.clone(),
        cancel,
        bytes_done: Arc::new(AtomicU64::new(0)),
        files_done: Arc::new(AtomicU32::new(0)),
        files_total: files.len() as u32,
        bytes_total,
        on_event: on_event.clone(),
    };

    if let Err(e) = download_all(&ctx, &files).await {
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
        "files": ctx.files_total,
        "bytes": ctx.bytes_done.load(Ordering::Relaxed),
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

// ============================================================
// 单元测试（分片边界、哈希与路径推导；联网下载见 `#[ignore]` 用例）
// ============================================================

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn chunk_range_covers_file_without_gap_or_overlap() {
        // 分片必须首尾相接且完整覆盖文件，否则文件会被写坏
        for size in [1u64, 100, 4 * 1024 * 1024, 20 * 1024 * 1024, 3_500_000_000] {
            let chunk_size = choose_chunk_size(size);
            let total = size.div_ceil(chunk_size);
            let mut cursor = 0u64;
            let mut sum = 0u64;
            for index in 0..total as u32 {
                let (start, end) = chunk_range(size, chunk_size, index);
                assert_eq!(start, cursor, "size={size} 出现分片空洞");
                cursor = end + 1;
                sum += chunk_len(size, chunk_size, index);
            }
            assert_eq!(cursor, size, "size={size} 分片未覆盖到文件末尾");
            assert_eq!(sum, size, "size={size} 分片总长度与文件不符");
        }
    }

    #[test]
    fn chunk_size_respects_min_and_max() {
        assert_eq!(choose_chunk_size(100), 100, "小文件应单片下载");
        assert_eq!(choose_chunk_size(4 * 1024 * 1024), 2 * 1024 * 1024);
        assert_eq!(choose_chunk_size(8 * 1024 * 1024), 2 * 1024 * 1024);
        // 大文件按最大片数切分，且不小于单片下限
        assert_eq!(choose_chunk_size(1024 * 1024 * 1024), 256 * 1024 * 1024);
        let huge = choose_chunk_size(3_500_000_000);
        assert!(huge >= MIN_CHUNK_SIZE);
        assert!(3_500_000_000u64.div_ceil(huge) <= MAX_CHUNKS, "分片数不得超过上限");
    }

    #[test]
    fn normalize_sha256_rejects_invalid_values() {
        let valid = "baaaeb8b56328da81731dc540a85a7dee32eca9da28f174b05757cb651c602a4";
        assert_eq!(normalize_sha256(Some(valid)), Some(valid.to_string()));
        assert_eq!(
            normalize_sha256(Some(&valid.to_uppercase())),
            Some(valid.to_string())
        );
        assert_eq!(normalize_sha256(Some("")), None, "空串应视为无哈希");
        assert_eq!(normalize_sha256(Some("abc123")), None, "长度不足应视为无哈希");
        assert_eq!(normalize_sha256(None), None);
    }

    #[test]
    fn sha256_of_file_matches_known_digest() {
        let path = std::env::temp_dir().join("multitts-sha256-probe.txt");
        std::fs::write(&path, b"abc").unwrap();
        let digest = sha256_of_file(&path).unwrap();
        assert_eq!(
            digest,
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
        let _ = std::fs::remove_file(&path);
    }

    #[test]
    fn part_and_meta_paths_are_derived_from_target() {
        let dst = PathBuf::from("/data/models/index/gpt.pth");
        assert_eq!(part_path(&dst), PathBuf::from("/data/models/index/gpt.pth.part"));
        assert_eq!(
            meta_path_of(&dst),
            PathBuf::from("/data/models/index/gpt.pth.part.meta.json")
        );
    }

    #[test]
    fn encode_path_escapes_non_unreserved_bytes() {
        assert_eq!(encode_path("a/b c.bin"), "a/b%20c.bin");
        assert_eq!(encode_path("目录/模型.onnx"), "%E7%9B%AE%E5%BD%95/%E6%A8%A1%E5%9E%8B.onnx");
    }

    /// 联网端到端：从 hf-mirror 真实分片下载一个 >8MB 文件并校验完整性。
    /// 默认跳过，手动执行：`cargo test --lib -- --ignored --nocapture`
    #[tokio::test(flavor = "multi_thread", worker_threads = 2)]
    #[ignore = "联网测试：需手动执行"]
    async fn downloads_large_file_with_chunks_and_verifies_digest() {
        let repo = "csukuangfj/vits-zh-aishell3";
        let client = http_client().unwrap();
        let files = list_files(&client, DownloadMirror::HfMirror, repo)
            .await
            .unwrap();
        let target = files
            .iter()
            .find(|f| f.size > CHUNK_THRESHOLD && f.size < 64 * 1024 * 1024)
            .expect("该仓库应存在 8~64MB 之间的文件");
        println!(
            "下载 {}（{} 字节，sha256={:?}）",
            target.path, target.size, target.sha256
        );

        let root = std::env::temp_dir().join("multitts-download-probe");
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(&root).unwrap();

        let ctx = DlCtx {
            client,
            mirror: DownloadMirror::HfMirror,
            repo: repo.into(),
            root: root.clone(),
            cancel: Arc::new(AtomicBool::new(false)),
            bytes_done: Arc::new(AtomicU64::new(0)),
            files_done: Arc::new(AtomicU32::new(0)),
            files_total: 1,
            bytes_total: target.size,
            on_event: Channel::new(|_| Ok(())),
        };

        let skipped = download_file(&ctx, target, 0).await.unwrap();
        assert!(!skipped, "首次下载不应命中跳过");

        let dst = root.join(&target.path);
        assert_eq!(std::fs::metadata(&dst).unwrap().len(), target.size);
        assert!(!part_path(&dst).exists(), "完成后应清理 .part");
        assert!(!meta_path_of(&dst).exists(), "完成后应清理续传元数据");
        println!("分片下载与校验通过：{}", dst.display());
    }
}

