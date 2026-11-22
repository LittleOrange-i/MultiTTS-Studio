//! 引擎模型权重下载：从镜像仓库（魔搭社区 / HuggingFace / hf-mirror）下载权重。
//!
//! 能力：
//! 1. **分片并发**：单文件超过阈值时按 HTTP `Range` 拆片并发拉取（三镜像实测均支持 206），
//!    总并发连接数由信号量统一限制为 [`MAX_CONNECTIONS`]；
//! 2. **分片独立落盘 + 断点续传**：每个分片单独存为 `<文件名>.part.<序号>`，
//!    先写 `.part.<序号>.tmp` 再改名，**存在的分片文件一定是完整的**。
//!    中断/取消后再次下载时，已存在的分片直接复用，只补下缺失分片，最后顺序合并；
//! 3. **完整性校验**：优先 SHA-256（HuggingFace `lfs.oid`、魔搭 `Sha256` 字段），
//!    合并时顺带流式计算，镜像未提供哈希时退化为大小校验（诚实降级）；
//! 4. **取消策略可选**：取消时按用户选择保留或删除已下载分片
//!    （默认值来自设置 `keep_partial_downloads`）。
//!
//! 设计原则：**不做假**——只有全部文件下载且校验通过后才写完成标记，
//! 半包或校验失败的文件不会被 `assets::detect_weights` 判为"已下载"。

use crate::assets::WEIGHTS_COMPLETE_MARKER;
use crate::settings::{self, DownloadMirror};
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use tauri::ipc::Channel;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::sync::Semaphore;

// ============================================================
// 下载调优参数
// ============================================================

/// 总并发连接数（分片与小文件下载共享这一闸门）
const MAX_CONNECTIONS: usize = 16;
/// 单文件最大分片数（大文件可跑满并发）
const MAX_CHUNKS: u64 = 16;
/// 单片最小体积（文件较小时据此减少片数）
const MIN_CHUNK_SIZE: u64 = 1024 * 1024;
/// 单文件超过该体积才做分片（小文件分片反而更慢）
const CHUNK_THRESHOLD: u64 = 8 * 1024 * 1024;
/// 小文件批量并发数
const FILE_CONCURRENCY: usize = 16;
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
        // 2026-11-22 底座升级：vits-aishell3（8kHz，4kHz 带宽"捂耳朵"上限）
        // → theresa（22050Hz / 804 说话人 / 122MB）。输入签名与 emb_g 手术
        // 接口同构，adapt 声纹适配路线直接可用；该仓库不带训练权重
        // （G_*.pth），finetune 路线待自训 22050 底座恢复（见 reconstruct.py
        // 审计结论）。注意：仓库未标 license，商用分发前需确认。
        huggingface: Some("csukuangfj/vits-zh-hf-theresa"),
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
        // 官方 PyTorch 权重（本应用用官方实现推理，见 runtime.rs）
        modelscope: Some("IndexTeam/IndexTTS-2.5"),
        huggingface: Some("IndexTeam/IndexTTS-2.5"),
    },
    WeightRepo {
        engine_id: "breeze",
        label: "BreezeTTS-2",
        modelscope: Some("BreezeBlue/Breeze-TTS-2"),
        huggingface: Some("BreezeBlue/Breeze-TTS-2"),
    },
    WeightRepo {
        engine_id: "asr",
        label: "语音识别（ASR）",
        // sherpa-onnx 生态模型主要发布在 HuggingFace，魔搭社区未收录
        modelscope: None,
        // Paraformer-zh 离线 int8（约 230MB，Apache-2.0）：给参考音频切片补
        // 转写，让真声混进微调训练集（asr.py 消费，缺它只降级不阻断）
        huggingface: Some("csukuangfj/sherpa-onnx-paraformer-zh-2023-09-14"),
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

/// 下载控制：取消标志 + 取消时是否保留已下载分片
pub struct DownloadControl {
    cancelled: AtomicBool,
    /// true = 保留分片（可续传）；false = 取消即删除
    keep_partial: AtomicBool,
}

impl DownloadControl {
    pub fn new(keep_partial: bool) -> Self {
        DownloadControl {
            cancelled: AtomicBool::new(false),
            keep_partial: AtomicBool::new(keep_partial),
        }
    }

    /// 取消：可同时覆写"是否保留分片"（None = 沿用当前策略）
    pub fn cancel(&self, keep_partial: Option<bool>) {
        if let Some(keep) = keep_partial {
            self.keep_partial.store(keep, Ordering::Relaxed);
        }
        self.cancelled.store(true, Ordering::Relaxed);
    }

    fn is_cancelled(&self) -> bool {
        self.cancelled.load(Ordering::Relaxed)
    }

    fn keep_partial(&self) -> bool {
        self.keep_partial.load(Ordering::Relaxed)
    }
}

/// 进行中的下载任务表（task_id → 下载控制），由 Tauri `manage` 持有
#[derive(Default)]
pub struct DownloadTasks(pub Mutex<HashMap<String, Arc<DownloadControl>>>);

/// 远端文件条目
#[derive(Debug, Clone)]
struct RemoteFile {
    path: String,
    size: u64,
    /// 期望的 SHA-256（小写十六进制）；镜像未提供时为 None
    sha256: Option<String>,
}

/// 单次任务内共享的下载上下文（便于在并发任务间克隆）
#[derive(Clone)]
struct DlCtx {
    client: reqwest::Client,
    mirror: DownloadMirror,
    repo: String,
    root: PathBuf,
    control: Arc<DownloadControl>,
    /// 全局并发闸门：分片与小文件下载都要先拿许可
    permits: Arc<Semaphore>,
    bytes_done: Arc<AtomicU64>,
    files_done: Arc<AtomicU32>,
    files_total: u32,
    bytes_total: u64,
    on_event: Channel<DownloadEvent>,
}

// ============================================================
// 清单查询
// ============================================================

/// 构造 HTTP 客户端。
/// 不设整体 timeout（会误杀 GB 级大文件），只设连接超时与单次读超时。
/// 代理来自设置（手动 / 环境变量 / 系统代理），避免"开了代理却没被代理到"。
fn http_client() -> Result<reqwest::Client, String> {
    let mut builder = reqwest::Client::builder()
        .user_agent("MultiTTS-Studio/0.1 (Tauri desktop)")
        .connect_timeout(std::time::Duration::from_secs(30))
        // 单次读超时：半开连接不会永久挂起；GB 级文件仍可持续收到数据。
        .read_timeout(std::time::Duration::from_secs(120))
        .pool_max_idle_per_host(MAX_CONNECTIONS);
    if let Some(proxy) = crate::settings::resolve_proxy() {
        builder = builder.proxy(
            reqwest::Proxy::all(&proxy).map_err(|e| format!("代理地址无效（{proxy}）：{e}"))?,
        );
    }
    builder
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

/// 当前镜像下、**适合做代理连通性测试**的目标 URL。
///
/// 为什么用这个而不是通用探针地址：用户配代理的**目的就是下载权重**，
/// 因此"能不能连上目标源"才是真正要验证的问题。
/// 通用探针（如 google.com）在某些网络下本身不可达，
/// 会造成"代理明明是好的却测出失败"的误判。
///
/// 这里取一个**体积极小、无需鉴权**的元数据端点：
/// - 魔搭：模型仓库文件清单 API
/// - HuggingFace / hf-mirror：模型信息 API（`/api/models/<repo>`）
pub fn probe_url_for_mirror(mirror: DownloadMirror) -> String {
    // 优先用体积小、必然存在的代表仓库
    let repo = "IndexTeam/IndexTTS-2.5";
    match mirror {
        DownloadMirror::Modelscope => {
            let (ns, name) = repo.split_once('/').unwrap_or(("IndexTeam", "IndexTTS-2.5"));
            format!("https://modelscope.cn/api/v1/models/{ns}/{name}")
        }
        DownloadMirror::Huggingface | DownloadMirror::HfMirror => {
            format!("{}/api/models/{repo}", hf_host(mirror))
        }
    }
}

/// 当前镜像的测试 URL（供「代理」页"测试连接"用）
pub fn current_probe_url() -> String {
    probe_url_for_mirror(crate::settings::settings_snapshot().download_mirror)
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

/// 磁盘空间预检：总下载量 + 最大单文件（分片与合并文件并存的峰值）
fn ensure_disk_space(target_dir: &Path, needed_bytes: u64, max_file_bytes: u64) -> Result<(), String> {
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
    // 分片文件与合并后的 .part 会同时存在，峰值≈总下载量 + 最大单文件。
    let need = needed_bytes.saturating_add(max_file_bytes);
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
// 进度、路径与临时文件工具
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

/// 把远端清单里的相对路径规范化为安全的本地相对路径。
///
/// 拒绝绝对路径、盘符前缀与 `..`，防止被投毒的镜像仓把文件写到模型目录之外。
fn safe_rel_path(path: &str) -> Result<PathBuf, String> {
    use std::path::Component;
    let p = Path::new(path);
    if p.as_os_str().is_empty() {
        return Err("远端文件路径为空".to_string());
    }
    let mut out = PathBuf::new();
    for c in p.components() {
        match c {
            Component::Normal(s) => out.push(s),
            Component::CurDir => {}
            Component::ParentDir | Component::RootDir | Component::Prefix(_) => {
                return Err(format!("远端文件路径非法（含 .. 或绝对路径）：{path}"));
            }
        }
    }
    if out.as_os_str().is_empty() {
        return Err(format!("远端文件路径非法：{path}"));
    }
    Ok(out)
}

/// 文件基础名（用于派生临时文件名）
fn file_name_of(dst: &Path) -> String {
    dst.file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_default()
}

/// 整文件临时路径：`<文件名>.part`（单连接下载用；也是分片合并的落点）
fn part_path(dst: &Path) -> PathBuf {
    dst.with_file_name(format!("{}.part", file_name_of(dst)))
}

/// 已完成分片路径：`<文件名>.part.<序号>`
fn chunk_path(dst: &Path, index: u32) -> PathBuf {
    dst.with_file_name(format!("{}.part.{}", file_name_of(dst), index))
}

/// 进行中分片路径：`<文件名>.part.<序号>.tmp`（改名后才算完成）
fn chunk_tmp_path(dst: &Path, index: u32) -> PathBuf {
    dst.with_file_name(format!("{}.part.{}.tmp", file_name_of(dst), index))
}

/// 清除某文件的全部临时产物（`.part` / `.part.N` / `.part.N.tmp`）
fn cleanup_file_partials(dst: &Path) {
    let Some(dir) = dst.parent() else { return };
    let name = file_name_of(dst);
    if name.is_empty() {
        return;
    }
    let prefix = format!("{name}.part");
    let Ok(entries) = std::fs::read_dir(dir) else {
        return;
    };
    for entry in entries.flatten() {
        if entry.file_name().to_string_lossy().starts_with(&prefix) {
            let _ = std::fs::remove_file(entry.path());
        }
    }
}

/// 清除整个引擎目录下的临时分片（取消且选择"删除已下载"时调用）
fn cleanup_engine_partials(root: &Path) {
    let Ok(entries) = std::fs::read_dir(root) else {
        return;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        if path.is_dir() {
            cleanup_engine_partials(&path);
        } else if path
            .file_name()
            .map(|n| n.to_string_lossy().contains(".part"))
            .unwrap_or(false)
        {
            let _ = std::fs::remove_file(&path);
        }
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

/// 探测镜像是否支持分片（发 `Range: bytes=0-0`，能拿到 206 即可分片），
/// 返回远端文件总大小（0 表示响应未带 Content-Range）。
///
/// 注意：续传**不依赖** ETag——hf-mirror 的直链是带签名的临时地址，
/// 每次解析出的 ETag/URL 都可能变化，依赖它会误判成"远端已变化"而白下；
/// 远端内容是否变化由合并后的 SHA-256 校验兜底。
async fn probe_range(ctx: &DlCtx, url: &str) -> Result<Option<u64>, String> {
    let _permit = ctx
        .permits
        .acquire()
        .await
        .map_err(|_| "下载并发闸门已关闭".to_string())?;

    let resp = ctx
        .client
        .get(url)
        .header(reqwest::header::RANGE, "bytes=0-0")
        .send()
        .await
        .map_err(|e| format!("探测分片支持失败：{e}"))?;

    if resp.status() != reqwest::StatusCode::PARTIAL_CONTENT {
        return Ok(None);
    }
    let total = resp
        .headers()
        .get(reqwest::header::CONTENT_RANGE)
        .and_then(|v| v.to_str().ok())
        .and_then(|s| s.rsplit('/').next())
        .and_then(|s| s.trim().parse::<u64>().ok())
        .unwrap_or(0);

    Ok(Some(total))
}

/// 下载单个分片：先写 `.tmp`，完整后改名为正式分片文件（保证"存在即完整"）
async fn download_chunk_to(
    ctx: &DlCtx,
    url: &str,
    tmp: &Path,
    final_path: &Path,
    start: u64,
    end: u64,
    index: u32,
) -> Result<(), String> {
    let _permit = ctx
        .permits
        .acquire()
        .await
        .map_err(|_| "下载并发闸门已关闭".to_string())?;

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

    let expect = end - start + 1;
    let mut file = tokio::fs::File::create(tmp)
        .await
        .map_err(|e| format!("创建分片临时文件失败：{e}"))?;

    let mut written = 0u64;
    let mut blocks = 0u64;
    loop {
        if ctx.control.is_cancelled() {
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
    drop(file);

    if written != expect {
        let _ = std::fs::remove_file(tmp);
        return Err(format!("分片 {index} 数据不完整（{written}/{expect} 字节）"));
    }

    tokio::fs::rename(tmp, final_path)
        .await
        .map_err(|e| format!("分片 {index} 落盘失败：{e}"))?;
    emit_progress(ctx);
    Ok(())
}

/// 分片并发下载：复用已存在的完整分片，只补下缺失部分，最后顺序合并
async fn download_chunked(ctx: &DlCtx, url: &str, file: &RemoteFile, size: u64) -> Result<(), String> {
    let dst = ctx.root.join(safe_rel_path(&file.path)?);
    let chunk_size = choose_chunk_size(size);
    let total_chunks = size.div_ceil(chunk_size) as u32;

    // 1) 复用已完成分片（存在且长度正确即视为完整）
    let mut missing: Vec<u32> = Vec::new();
    let mut resumed: u64 = 0;
    for index in 0..total_chunks {
        let path = chunk_path(&dst, index);
        let expect = chunk_len(size, chunk_size, index);
        match std::fs::metadata(&path) {
            Ok(meta) if meta.len() == expect => resumed += expect,
            _ => {
                let _ = std::fs::remove_file(&path); // 长度不符视为脏数据
                missing.push(index);
            }
        }
        // 清理上次中断残留的半成品分片
        let _ = std::fs::remove_file(chunk_tmp_path(&dst, index));
    }
    if resumed > 0 {
        ctx.bytes_done.fetch_add(resumed, Ordering::Relaxed);
        emit_progress(ctx);
    }

    // 2) 并发补齐缺失分片
    if !missing.is_empty() {
        let mut set = tokio::task::JoinSet::new();
        for index in missing {
            let (start, end) = chunk_range(size, chunk_size, index);
            let task_ctx = ctx.clone();
            let task_url = url.to_string();
            let tmp = chunk_tmp_path(&dst, index);
            let final_path = chunk_path(&dst, index);
            set.spawn(async move {
                // 瞬时网络抖动不应让整个 GB 级下载失败：每个分片最多 3 次，
                // 取消时立即停止重试。
                let mut last_err = String::new();
                for attempt in 0..3u32 {
                    match download_chunk_to(&task_ctx, &task_url, &tmp, &final_path,
                                            start, end, index).await {
                        Ok(()) => return Ok(()),
                        Err(e) => {
                            last_err = e;
                            if task_ctx.control.is_cancelled() {
                                break;
                            }
                            if attempt < 2 {
                                tokio::time::sleep(std::time::Duration::from_millis(
                                    500 * (attempt as u64 + 1),
                                ))
                                .await;
                            }
                        }
                    }
                }
                Err(last_err)
            });
        }
        while let Some(joined) = set.join_next().await {
            match joined {
                Ok(Ok(())) => {}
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
    }

    // 3) 顺序合并 + 顺带流式校验（省一次完整读盘）
    merge_and_verify(ctx, &dst, file, total_chunks).await
}

/// 顺序合并分片到 `.part`，合并过程中同步计算 SHA-256，再改名到目标文件
async fn merge_and_verify(
    ctx: &DlCtx,
    dst: &Path,
    file: &RemoteFile,
    total_chunks: u32,
) -> Result<(), String> {
    let part = part_path(dst);
    let mut out = tokio::fs::File::create(&part)
        .await
        .map_err(|e| format!("创建合并文件失败：{e}"))?;
    let mut hasher = file.sha256.clone().map(|_| Sha256::new());
    let mut buf = vec![0u8; 1 << 20];

    for index in 0..total_chunks {
        if ctx.control.is_cancelled() {
            return Err("已取消".into());
        }
        let chunk_file = chunk_path(dst, index);
        let mut reader = tokio::fs::File::open(&chunk_file)
            .await
            .map_err(|e| format!("读取分片 {index} 失败：{e}"))?;
        loop {
            let n = reader
                .read(&mut buf)
                .await
                .map_err(|e| format!("读取分片 {index} 失败：{e}"))?;
            if n == 0 {
                break;
            }
            out.write_all(&buf[..n])
                .await
                .map_err(|e| format!("写入合并文件失败：{e}"))?;
            if let Some(hasher) = hasher.as_mut() {
                hasher.update(&buf[..n]);
            }
        }
    }
    out.flush().await.map_err(|e| format!("合并文件刷盘失败：{e}"))?;
    drop(out);

    // 合并后先核大小，再核哈希（镜像提供了哈希才校验）
    let merged_len = std::fs::metadata(&part).map(|m| m.len()).unwrap_or(0);
    if file.size > 0 && merged_len != file.size {
        cleanup_file_partials(dst);
        return Err(format!(
            "{} 合并后大小异常（{}/{} 字节），已丢弃，请重试",
            file.path, merged_len, file.size
        ));
    }
    if let (Some(expected), Some(hasher)) = (file.sha256.clone(), hasher) {
        let actual = format!("{:x}", hasher.finalize());
        if !actual.eq_ignore_ascii_case(&expected) {
            cleanup_file_partials(dst);
            return Err(format!("{} SHA-256 校验失败，已丢弃，请重试", file.path));
        }
    }

    tokio::fs::rename(&part, dst)
        .await
        .map_err(|e| format!("落盘失败 {}：{e}", dst.display()))?;
    // 合并成功后清理分片文件
    for index in 0..total_chunks {
        let _ = std::fs::remove_file(chunk_path(dst, index));
    }
    Ok(())
}

/// 单连接流式下载（小文件或镜像不支持分片时使用）
async fn download_stream(ctx: &DlCtx, url: &str, part: &Path) -> Result<(), String> {
    let _permit = ctx
        .permits
        .acquire()
        .await
        .map_err(|_| "下载并发闸门已关闭".to_string())?;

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
        if ctx.control.is_cancelled() {
            // 保留 .part：下次可覆盖续传，不丢已下数据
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

/// 校验单连接下载的临时文件（先比大小，有哈希再算 SHA-256）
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
    let dst = ctx.root.join(safe_rel_path(&file.path)?);

    // 已存在的文件：大小一致且（有哈希时）哈希一致才复用。
    // 旧实现只看大小，镜像未提供哈希或文件同尺寸损坏时会被当成有效缓存。
    if let Ok(meta) = std::fs::metadata(&dst) {
        if meta.is_file() && (file.size == 0 || meta.len() == file.size) {
            let mut reusable = true;
            if let Some(expected) = file.sha256.clone() {
                let path = dst.clone();
                match tokio::task::spawn_blocking(move || sha256_of_file(&path)).await {
                    Ok(Ok(actual)) if actual.eq_ignore_ascii_case(&expected) => {}
                    _ => reusable = false,
                }
            }
            if reusable {
                ctx.bytes_done.fetch_add(meta.len(), Ordering::Relaxed);
                ctx.files_done.fetch_add(1, Ordering::Relaxed);
                emit_progress(ctx);
                return Ok(true);
            }
            let _ = std::fs::remove_file(&dst);
        }
    }

    if let Some(parent) = dst.parent() {
        std::fs::create_dir_all(parent).map_err(|e| format!("创建目录失败：{e}"))?;
    }
    let url = file_url(ctx.mirror, &ctx.repo, &file.path)?;
    let part = part_path(&dst);

    let _ = ctx.on_event.send(DownloadEvent::FileStart {
        path: file.path.clone(),
        index,
        files_total: ctx.files_total,
    });

    // 大文件先探测分片能力，能分片就并发拉取；否则退回单连接
    let mut done = false;
    if file.size > CHUNK_THRESHOLD {
        if let Some(total) = probe_range(ctx, &url).await? {
            let size = if total > 0 { total } else { file.size };
            if size > 0 {
                download_chunked(ctx, &url, file, size).await?;
                done = true;
            }
        }
    }
    if !done {
        download_stream(ctx, &url, &part).await?;
        verify_part(&part, file).await?;
        tokio::fs::rename(&part, &dst)
            .await
            .map_err(|e| format!("落盘失败 {}：{e}", dst.display()))?;
    }

    // 清理该文件遗留的临时产物（含旧版本留下的 .part / .part.meta.json）
    cleanup_file_partials(&dst);

    ctx.files_done.fetch_add(1, Ordering::Relaxed);
    let _ = ctx.on_event.send(DownloadEvent::FileDone {
        path: file.path.clone(),
        skipped: false,
    });
    emit_progress(ctx);
    Ok(false)
}

/// 单文件下载重试（分片内部已有重试；这里兜住探测/单连接流的瞬时失败）。
async fn download_file_retry(ctx: &DlCtx, file: &RemoteFile, index: u32) -> Result<bool, String> {
    let mut last_err = String::new();
    for attempt in 0..3u32 {
        match download_file(ctx, file, index).await {
            Ok(skipped) => return Ok(skipped),
            Err(e) => {
                last_err = e;
                if ctx.control.is_cancelled() {
                    break;
                }
                if attempt < 2 {
                    tokio::time::sleep(std::time::Duration::from_millis(
                        500 * (attempt as u64 + 1),
                    ))
                    .await;
                }
            }
        }
    }
    Err(last_err)
}

/// 下载全部文件：大文件逐个独占并发（跑满分片），小文件批量并发
async fn download_all(ctx: &DlCtx, files: &[RemoteFile]) -> Result<(), String> {
    let (mut big, small): (Vec<&RemoteFile>, Vec<&RemoteFile>) =
        files.iter().partition(|f| f.size > CHUNK_THRESHOLD);
    // 大文件按体积降序：先啃最大的，避免最后卡在超大文件
    big.sort_by_key(|f| std::cmp::Reverse(f.size));

    let mut index: u32 = 0;
    for file in big {
        download_file_retry(ctx, file, index).await?;
        index += 1;
    }

    for batch in small.chunks(FILE_CONCURRENCY) {
        let mut set = tokio::task::JoinSet::new();
        for file in batch {
            let task_ctx = ctx.clone();
            let task_file = (*file).clone();
            let task_index = index;
            index += 1;
            set.spawn(async move { download_file_retry(&task_ctx, &task_file, task_index).await });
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
///
/// 全部文件下载并通过校验后才写完成标记；中断/取消时按 [`DownloadControl`] 的策略
/// 决定保留（可续传）或删除已下载分片。
pub async fn download_weights(
    engine_id: &str,
    control: Arc<DownloadControl>,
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
    let max_file = files.iter().map(|f| f.size).max().unwrap_or(0);
    ensure_disk_space(&root, bytes_total, max_file)?;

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
        control: control.clone(),
        permits: Arc::new(Semaphore::new(MAX_CONNECTIONS)),
        bytes_done: Arc::new(AtomicU64::new(0)),
        files_done: Arc::new(AtomicU32::new(0)),
        files_total: files.len() as u32,
        bytes_total,
        on_event: on_event.clone(),
    };

    if let Err(e) = download_all(&ctx, &files).await {
        // 取消且用户选择"删除已下载"→ 清掉该引擎目录下所有临时分片
        if control.is_cancelled() && !control.keep_partial() {
            cleanup_engine_partials(&root);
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

/// 只补齐「离线微调训练权重」`G_AISHELL.pth`（约 477MB），落到 `models/offline/`。
///
/// ## 为什么要单独提供
///
/// 旧底座整仓下载（`csukuangfj/vits-zh-aishell3`，约 1.8GB）**自带**该文件
/// （实测 477,726,001 B / LFS sha256 `dc4a83…`），正常情况下 finetune 不缺它。
/// 但手工摆放的 ONNX 目录、或用户删过该大文件时会缺。
/// 此命令只拉这一个文件（可断点续传、已存在且大小一致则跳过），避免重下整仓。
///
/// ## 2026-11-22 底座更新后的行为
///
/// 新底座仓库（`csukuangfj/vits-zh-hf-theresa`）只发推理 ONNX、**不带训练权重**
/// —— 此时本命令给出说明性报错：当前底座走 adapt 声纹适配路线即可出包，
/// 「微调转译」路线需要训练齐备的底座（ONNX + config.json + G_*.pth 同目录），
/// 待自训 22050 底座就绪后恢复。
pub async fn download_offline_training_weight(
    control: Arc<DownloadControl>,
    on_event: Channel<DownloadEvent>,
) -> Result<(), String> {
    const TRAIN_WEIGHT: &str = "G_AISHELL.pth";
    let mirror = settings::settings_snapshot().download_mirror;
    let repo = resolve_repo("offline", mirror)?;
    let root = crate::assets::weights_dir("offline");
    std::fs::create_dir_all(&root).map_err(|e| format!("创建权重目录失败：{e}"))?;

    let client = http_client()?;
    let files: Vec<RemoteFile> = list_files(&client, mirror, repo)
        .await?
        .into_iter()
        .filter(|f| f.path == TRAIN_WEIGHT)
        .collect();
    if files.is_empty() {
        let msg = format!(
            "{repo} 未提供 {TRAIN_WEIGHT}（镜像：{}）。当前底座仅支持「声纹适配」路线制作语音包；\
             「微调转译」路线需要训练齐备的底座（同目录含 ONNX + config.json + G_*.pth），\
             待自训 22050 底座就绪后恢复",
            mirror_label(mirror)
        );
        let _ = on_event.send(DownloadEvent::Error {
            message: msg.clone(),
        });
        return Err(msg);
    }

    let bytes_total: u64 = files.iter().map(|f| f.size).sum();
    let max_file = files.iter().map(|f| f.size).max().unwrap_or(0);
    ensure_disk_space(&root, bytes_total, max_file)?;

    let _ = on_event.send(DownloadEvent::Started {
        engine_id: "offline".to_string(),
        files_total: files.len() as u32,
        bytes_total,
    });

    let ctx = DlCtx {
        client,
        mirror,
        repo: repo.to_string(),
        root: root.clone(),
        control: control.clone(),
        permits: Arc::new(Semaphore::new(MAX_CONNECTIONS)),
        bytes_done: Arc::new(AtomicU64::new(0)),
        files_done: Arc::new(AtomicU32::new(0)),
        files_total: files.len() as u32,
        bytes_total,
        on_event: on_event.clone(),
    };

    if let Err(e) = download_all(&ctx, &files).await {
        if control.is_cancelled() && !control.keep_partial() {
            cleanup_engine_partials(&root);
        }
        let _ = on_event.send(DownloadEvent::Error {
            message: e.clone(),
        });
        return Err(e);
    }

    let _ = on_event.send(DownloadEvent::Finished {
        engine_id: "offline".to_string(),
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
        // 分片必须首尾相接且完整覆盖文件，否则合并出来的文件会被写坏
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
        assert_eq!(choose_chunk_size(4 * 1024 * 1024), 1024 * 1024);
        assert_eq!(choose_chunk_size(8 * 1024 * 1024), 1024 * 1024);
        // 大文件按最大片数切分
        assert_eq!(choose_chunk_size(1024 * 1024 * 1024), 64 * 1024 * 1024);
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
    fn safe_rel_path_rejects_traversal_and_absolute() {
        assert!(safe_rel_path("../evil.bin").is_err());
        assert!(safe_rel_path("a/../../evil.bin").is_err());
        assert!(safe_rel_path("/abs/evil.bin").is_err());
        assert!(safe_rel_path("").is_err());
        assert_eq!(safe_rel_path("a/b.bin").unwrap(), PathBuf::from("a/b.bin"));
        assert_eq!(safe_rel_path("./a/b.bin").unwrap(), PathBuf::from("a/b.bin"));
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
    fn part_and_chunk_paths_are_derived_from_target() {
        let dst = PathBuf::from("/data/models/index/gpt.pth");
        assert_eq!(part_path(&dst), PathBuf::from("/data/models/index/gpt.pth.part"));
        assert_eq!(
            chunk_path(&dst, 3),
            PathBuf::from("/data/models/index/gpt.pth.part.3")
        );
        assert_eq!(
            chunk_tmp_path(&dst, 3),
            PathBuf::from("/data/models/index/gpt.pth.part.3.tmp")
        );
    }

    #[test]
    fn cleanup_removes_all_partial_artifacts_of_one_file() {
        let dir = std::env::temp_dir().join("multitts-partial-probe");
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let dst = dir.join("model.onnx");
        std::fs::write(&dst, b"final").unwrap();
        for name in [
            "model.onnx.part",
            "model.onnx.part.0",
            "model.onnx.part.7.tmp",
            "model.onnx.part.12",
        ] {
            std::fs::write(dir.join(name), b"x").unwrap();
        }
        // 其他文件的临时文件不应被误删
        std::fs::write(dir.join("other.onnx.part.0"), b"x").unwrap();

        cleanup_file_partials(&dst);

        assert!(dst.exists(), "正式文件不能被删除");
        assert!(dir.join("other.onnx.part.0").exists(), "不应误删其他文件的临时分片");
        for name in ["model.onnx.part", "model.onnx.part.0", "model.onnx.part.7.tmp"] {
            assert!(!dir.join(name).exists(), "{name} 应被清理");
        }
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn encode_path_escapes_non_unreserved_bytes() {
        assert_eq!(encode_path("a/b c.bin"), "a/b%20c.bin");
        assert_eq!(encode_path("目录/模型.onnx"), "%E7%9B%AE%E5%BD%95/%E6%A8%A1%E5%9E%8B.onnx");
    }

    /// 联网端到端：从 hf-mirror 真实分片下载一个 >8MB 文件，校验完整性，
    /// 并模拟"取消 → 续传"确认已完成分片会被复用。
    /// 默认跳过，手动执行：`cargo test --lib -- --ignored --nocapture`
    #[tokio::test(flavor = "multi_thread", worker_threads = 4)]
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

        let make_ctx = |control: Arc<DownloadControl>| DlCtx {
            client: client.clone(),
            mirror: DownloadMirror::HfMirror,
            repo: repo.into(),
            root: root.clone(),
            control,
            permits: Arc::new(Semaphore::new(MAX_CONNECTIONS)),
            bytes_done: Arc::new(AtomicU64::new(0)),
            files_done: Arc::new(AtomicU32::new(0)),
            files_total: 1,
            bytes_total: target.size,
            on_event: Channel::new(|_| Ok(())),
        };

        let ctx = make_ctx(Arc::new(DownloadControl::new(true)));
        let skipped = download_file(&ctx, target, 0).await.unwrap();
        assert!(!skipped, "首次下载不应命中跳过");

        let dst = root.join(&target.path);
        assert_eq!(std::fs::metadata(&dst).unwrap().len(), target.size);
        assert!(!part_path(&dst).exists(), "完成后应清理合并临时文件");
        assert!(!chunk_path(&dst, 0).exists(), "完成后应清理分片文件");

        // ── 续传验证：中途取消保留分片 → 再次下载应复用已下分片 ──
        let chunk_size = choose_chunk_size(target.size);
        let total_chunks = target.size.div_ceil(chunk_size) as u32;
        assert!(total_chunks > 1, "该文件应被切成多片");
        std::fs::remove_file(&dst).unwrap();

        let control = Arc::new(DownloadControl::new(true));
        let cancel_ctx = make_ctx(control.clone());
        let owned = target.clone();
        let task = tokio::spawn(async move { download_file(&cancel_ctx, &owned, 0).await });

        // 等到有分片落盘再取消（避免环境过快导致"取消时已下载完"的假失败）
        for _ in 0..20 {
            if task.is_finished() || (0..total_chunks).any(|i| chunk_path(&dst, i).is_file()) {
                break;
            }
            tokio::time::sleep(std::time::Duration::from_millis(500)).await;
        }

        if task.is_finished() {
            println!("下载速度过快，本次跳过续传验证");
        } else {
            control.cancel(Some(true));
            let first = task.await.unwrap();
            assert!(first.is_err(), "取消后应返回错误而非成功");
            let kept = (0..total_chunks)
                .filter(|i| chunk_path(&dst, *i).is_file())
                .count();
            println!("取消后保留完整分片 {kept}/{total_chunks} 个");
            assert!(kept > 0, "取消后应保留已完成分片（否则无法续传）");
            assert!(!dst.exists(), "取消时不应产出最终文件");

            let resume_ctx = make_ctx(Arc::new(DownloadControl::new(true)));
            let skipped = download_file(&resume_ctx, target, 0).await.unwrap();
            assert!(!skipped, "续传不应被判为跳过");
            assert_eq!(std::fs::metadata(&dst).unwrap().len(), target.size);
            assert!(!chunk_path(&dst, 0).exists(), "续传完成后应清理分片");
            println!("断点续传验证通过：{}", dst.display());
        }

        println!("分片下载与校验通过：{}", dst.display());
    }
}
