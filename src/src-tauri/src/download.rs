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
use serde::{Deserialize, Serialize};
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
        // 2026-12-06 底座换型：theresa（22050Hz）→ MeloTTS zh_en 的 sherpa
        // 官方导出版（44100Hz / 单说话人女声 ZH / MIT）。myshell 原版
        // checkpoint 推理要 tone/language/BERT 特征，进不了 sherpa 契约，
        // 必须用本仓库（BERT 已旁路，图输入多一个 tones，手机端 runtime
        // 自动处理）。仓库同时发布 model.int8.onnx（53MB）——运行时/组包
        // 按「优先未量化」取 model.onnx，int8 仅作落盘冗余。
        // 已知项：①本仓库不带训练权重（G_*.pth），现有 finetune.py 管线
        // 与 MeloTTS 结构不兼容，微调需另立管线；②HF 原版 lexicon.txt 缺
        // 「；：」词条（sherpa 标点白名单只有 , . ! ? …），分号冒号会被
        // OOV 丢字——本地 models/offline 的 lexicon.txt 已手工补两行
        // （原版备份 lexicon.txt.bak），重新下载会回到原版，根治待引擎
        // 侧标点归一化；③sid 范围 [0,0]，组包 speakerId 必须写 0。
        huggingface: Some("csukuangfj/vits-melo-tts-zh_en"),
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
        engine_id: "dots",
        label: "dots.tts",
        // dots.tts（studio-dots-ai，Apache-2.0，2B 全自动连续自回归 TTS）。
        // 用 soar 权重（README 推荐的语音克隆档）：魔搭与 HF 双镜像均已收录。
        // 权重清单：model.safetensors(4.1GB) + vocoder.safetensors(723MB)
        // + speaker_encoder.safetensors(29MB) + config/tokenizer 等小文件。
        modelscope: Some("dots-studio/dots.tts-soar"),
        huggingface: Some("dots-studio/dots.tts-soar"),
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
// 辅助模型（推理代码按需加载，不在主权重仓库里）
// ============================================================

/// 某引擎推理时依赖的辅助模型：一个远端仓库里的一组文件，落到权重目录下的固定子目录。
struct AuxRepo {
    /// 人话名称（进度与报错用）
    label: &'static str,
    /// 魔搭社区仓库（未收录为 None）
    modelscope: Option<&'static str>,
    /// HuggingFace 仓库（hf-mirror 同构复用）
    huggingface: Option<&'static str>,
    /// 落盘子目录（相对引擎权重目录）
    dest: &'static str,
    /// 推理**实际加载**的文件：(仓库内路径, 发布时的字节数)。
    /// 字节数只用于廉价判缺（元数据比对，不必整文件算哈希）；
    /// 下载是否正确仍以镜像清单的大小/哈希校验为准。
    files: &'static [(&'static str, u64)],
}

/// IndexTTS-2.5 构造 `IndexTTS2` 时加载的三个辅助模型，全部落在 `models/index-2.5/hf_cache/`。
///
/// ## 为什么要由应用来下（2026-12-05 用户实测）
/// 官方 `infer_v2_5.py` 只判断目录/文件是否存在，缺了才在**合成进程里**调
/// `ensure_models_available` 联网下载：整仓 `snapshot_download` 约 4.7GB
/// （其中 `conformer_shaw.pt` 2.3GB 推理根本不引用），界面上只有一条停在
/// 67% 的进度、没有任何说明 —— 用户看到的就是「试听卡住」而点取消。
/// 更糟的是取消后目录已存在，下一次构造直接跳过下载、按 `local_files_only=True`
/// 加载缺文件的目录而报错，**永远不会再自己补齐**。
/// 这里只下推理真正加载的文件（约 2.8GB），走应用自己的下载器
/// （分片并发 / 断点续传 / 哈希校验 / 取消），并入权重下载流程与合成前预检。
///
/// 魔搭仓库均为官方仓库的字节级副本（2026-12-05 核对：w2v-bert `model.safetensors`
/// 与 BigVGAN `bigvgan_generator.pt` 的 SHA-256 两边一致）；BigVGAN 官方组织在
/// 魔搭没有仓库，用 NVIDIA 社区号 `nv-community` 的镜像。
const INDEX_AUX_REPOS: &[AuxRepo] = &[
    AuxRepo {
        label: "w2v-bert-2.0（语义特征提取）",
        modelscope: Some("AI-ModelScope/w2v-bert-2.0"),
        huggingface: Some("facebook/w2v-bert-2.0"),
        dest: "hf_cache/w2v-bert-2.0",
        files: &[
            ("config.json", 1_874),
            ("model.safetensors", 2_322_063_736),
            ("preprocessor_config.json", 275),
        ],
    },
    AuxRepo {
        label: "CAMPPlus（说话人音色编码）",
        modelscope: Some("iic/speech_campplus_sv_zh-cn_16k-common"),
        huggingface: Some("funasr/campplus"),
        dest: "hf_cache",
        files: &[("campplus_cn_common.bin", 28_036_335)],
    },
    AuxRepo {
        label: "BigVGAN（声码器）",
        modelscope: Some("nv-community/bigvgan_v2_22khz_80band_256x"),
        huggingface: Some("nvidia/bigvgan_v2_22khz_80band_256x"),
        dest: "hf_cache/bigvgan",
        files: &[
            ("config.json", 1_405),
            ("bigvgan_generator.pt", 449_228_171),
        ],
    },
];

/// 离线包构建链路用的辅助模型：全带宽声纹（CAM++ ONNX，sherpa-onnx 加载）。
///
/// P1 复审：声纹编码器从 40 维窄带倒谱升级为 16 kHz 全带宽 CAM++（约 28MB），
/// `speaker.py` 按固定路径发现；缺文件自动降级倒谱（不阻断构建）。仅
/// HuggingFace 收录（魔搭未收录 `csukuangfj/speaker-embedding-models`），
/// 魔搭镜像下由 `list_aux_groups` 跳过并如实告知。
const OFFLINE_AUX_REPOS: &[AuxRepo] = &[AuxRepo {
    label: "CAM++ 全带宽声纹（离线包度量）",
    modelscope: None,
    huggingface: Some("csukuangfj/speaker-embedding-models"),
    dest: "speaker",
    files: &[("3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx", 28_281_139)],
}];

/// 某引擎的辅助模型清单（没有辅助模型的引擎返回空表）
fn aux_repos(engine_id: &str) -> &'static [AuxRepo] {
    match engine_id {
        "index" => INDEX_AUX_REPOS,
        "offline" => OFFLINE_AUX_REPOS,
        _ => &[],
    }
}

/// 解析某辅助模型在当前镜像下的仓库；该镜像未收录时给出可读错误
fn resolve_aux_repo(aux: &AuxRepo, mirror: DownloadMirror) -> Result<&'static str, String> {
    let repo = match mirror {
        DownloadMirror::Modelscope => aux.modelscope,
        DownloadMirror::Huggingface | DownloadMirror::HfMirror => aux.huggingface,
    };
    repo.ok_or_else(|| {
        format!(
            "{} 在{}未收录，请在设置中切换下载镜像",
            aux.label,
            mirror_label(mirror)
        )
    })
}

/// 辅助模型的某个文件是否**已就位**：存在、是普通文件、且大小与发布时一致。
///
/// 比大小而不只看存在：手工拷贝/磁盘写满留下的截断文件若被当成有效缓存，
/// 推理进程会在加载 safetensors 时才报错，且同样不会触发官方的补下载。
fn aux_file_present(weights_dir: &Path, dest: &str, file: &str, expect_bytes: u64) -> bool {
    match std::fs::metadata(weights_dir.join(dest).join(file)) {
        Ok(meta) => meta.is_file() && meta.len() == expect_bytes,
        Err(_) => false,
    }
}

/// 列出缺失（不存在或大小不符）的辅助模型文件，形如 `w2v-bert-2.0/model.safetensors`。
/// 空表 = 辅助模型齐备。只做本地元数据比对，不联网。
pub fn aux_models_missing(engine_id: &str, weights_dir: &Path) -> Vec<String> {
    aux_missing_in(aux_repos(engine_id), weights_dir)
}

/// 缺失的辅助模型文件合计多少字节（按发布大小估算，用于下载前的提示文案）
pub fn aux_missing_bytes(engine_id: &str, weights_dir: &Path) -> u64 {
    aux_repos(engine_id)
        .iter()
        .flat_map(|aux| aux.files.iter().map(move |f| (aux, f)))
        .filter(|(aux, (file, bytes))| !aux_file_present(weights_dir, aux.dest, file, *bytes))
        .map(|(_, (_, bytes))| *bytes)
        .sum()
}

/// [`aux_models_missing`] 的表驱动版本（测试用小表，不必真写 GB 级文件）
fn aux_missing_in(repos: &[AuxRepo], weights_dir: &Path) -> Vec<String> {
    let mut missing = Vec::new();
    for aux in repos {
        // 展示名取落盘子目录的最后一级：`hf_cache/w2v-bert-2.0` → `w2v-bert-2.0`，
        // 直接落在 `hf_cache` 根下的文件（CAMPPlus）则只显示文件名
        let folder = aux.dest.rsplit('/').next().unwrap_or(aux.dest);
        for (file, bytes) in aux.files {
            if !aux_file_present(weights_dir, aux.dest, file, *bytes) {
                if folder == "hf_cache" {
                    missing.push((*file).to_string());
                } else {
                    missing.push(format!("{folder}/{file}"));
                }
            }
        }
    }
    missing
}

/// 清掉 huggingface_hub 留下的下载半成品（`*.incomplete`）与锁文件（`*.lock`），
/// 返回释放的字节数。
///
/// 来源：辅助模型齐备之前，官方推理代码曾在合成进程里用 `snapshot_download`
/// 下载过一部分。应用自己的下载器不认这种断点格式，留着只会白占几个 GB。
/// 只在辅助模型确认齐备之后调用；文件被别的进程占用时删除会失败，忽略即可。
pub(crate) fn cleanup_hub_partials(weights_dir: &Path) -> u64 {
    fn walk(dir: &Path, freed: &mut u64) {
        let Ok(entries) = std::fs::read_dir(dir) else {
            return;
        };
        for entry in entries.flatten() {
            let path = entry.path();
            if path.is_dir() {
                walk(&path, freed);
                continue;
            }
            let name = entry.file_name().to_string_lossy().to_ascii_lowercase();
            if name.ends_with(".incomplete") || name.ends_with(".lock") {
                let size = entry.metadata().map(|m| m.len()).unwrap_or(0);
                if std::fs::remove_file(&path).is_ok() {
                    *freed += size;
                }
            }
        }
    }
    let mut freed = 0u64;
    walk(&weights_dir.join("hf_cache"), &mut freed);
    freed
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

/// 下载进度事件（Channel 推送，字段名即前端 TS 字段名）。
/// `Deserialize` 供合成前补齐辅助模型时把下载事件桥接成试听事件（见 `runtime::synthesize`）。
#[derive(Debug, Clone, Serialize, Deserialize)]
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
    /// 本会话已计入 `bytes_done` 的分片登记表：`分片路径 → 计入字节数`。
    ///
    /// 两个用途：
    /// 1. **resumed 判重**：文件级重试会重新扫描已完成分片，不判重会把
    ///    同一分片的字节重复累加，`bytes_done` 越过 `bytes_total`；
    /// 2. **失败回退**：分片下载整体失败时按表回退并清登记，
    ///    保证下一次尝试从零精确计数（进度条不再"卡住不动却越走越超"）。
    accounted: Arc<Mutex<HashMap<PathBuf, u64>>>,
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

/// 登记一个分片计入的字节数；返回 `false` 表示本会话已登记过（调用方不得再累加）。
///
/// 锁中毒时直接取回内部数据继续工作：登记表只影响进度准确度，
/// 不值得为它让整个下载任务 panic。
fn account_chunk(ctx: &DlCtx, path: &Path, bytes: u64) -> bool {
    let mut guard = match ctx.accounted.lock() {
        Ok(g) => g,
        Err(poisoned) => poisoned.into_inner(),
    };
    if guard.contains_key(path) {
        return false;
    }
    guard.insert(path.to_path_buf(), bytes);
    true
}

/// 回退单个分片已计入的字节并清登记（分片被判为脏数据删除时调用）
fn unaccount_chunk(ctx: &DlCtx, path: &Path) {
    let bytes = {
        let mut guard = match ctx.accounted.lock() {
            Ok(g) => g,
            Err(poisoned) => poisoned.into_inner(),
        };
        guard.remove(path)
    };
    if let Some(bytes) = bytes {
        ctx.bytes_done.fetch_sub(bytes, Ordering::Relaxed);
    }
}

/// 回退某文件全部分片已计入的字节并清登记（分片下载整体失败时调用）
fn unaccount_file_chunks(ctx: &DlCtx, dst: &Path, total_chunks: u32) {
    for index in 0..total_chunks {
        unaccount_chunk(ctx, &chunk_path(dst, index));
    }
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

/// 已计入全局字节数的自动回退守卫。
///
/// 接收期间每收到一块数据就累加 `bytes_done`（进度平滑），守卫记录累计量；
/// 成功落盘后调用 [`BytesGuard::disarm`] 解除武装。其余一切退出路径——
/// 返回 `Err`、分片级重试、乃至任务被并发组 `shutdown()` 掐掉飞行中的
/// future——都会在 Drop 时把累计量回退，保证重试不重复计数、
/// `bytes_done` 永不越过 `bytes_total`。
struct BytesGuard<'a> {
    ctx: &'a DlCtx,
    written: u64,
    armed: bool,
}

impl BytesGuard<'_> {
    /// 记一笔接收到的字节：本地累计 + 全局进度同步累加
    fn account(&mut self, len: u64) {
        self.written += len;
        self.ctx.bytes_done.fetch_add(len, Ordering::Relaxed);
    }

    /// 成功落盘，解除回退武装
    fn disarm(&mut self) {
        self.armed = false;
    }
}

impl Drop for BytesGuard<'_> {
    fn drop(&mut self) {
        if self.armed && self.written > 0 {
            self.ctx.bytes_done.fetch_sub(self.written, Ordering::Relaxed);
        }
    }
}

/// 下载单个分片：先写 `.tmp`，完整后改名为正式分片文件（保证"存在即完整"）
///
/// 字节计数通过 [`BytesGuard`] 精确记账：接收期间逐块累加（进度平滑），
/// 失败时（含分片级重试、并发组 shutdown 掐掉飞行中的任务）自动回退，
/// 成功落盘后登记进 [`DlCtx::accounted`] 供续传判重。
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

    let mut guard = BytesGuard {
        ctx,
        written: 0,
        armed: true,
    };
    let mut blocks = 0u64;
    loop {
        if ctx.control.is_cancelled() {
            // 任何 Err 出口都由守卫 Drop 回退本次已计入的字节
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
        guard.account(data.len() as u64);
        blocks += 1;
        if blocks % PROGRESS_EMIT_CHUNKS == 0 {
            emit_progress(ctx);
        }
    }
    file.flush().await.map_err(|e| format!("分片 {index} 刷盘失败：{e}"))?;
    drop(file);

    if guard.written != expect {
        let _ = std::fs::remove_file(tmp);
        return Err(format!(
            "分片 {index} 数据不完整（{}/{} 字节）",
            guard.written, expect
        ));
    }

    tokio::fs::rename(tmp, final_path)
        .await
        .map_err(|e| format!("分片 {index} 落盘失败：{e}"))?;
    // 分片落盘即登记；登记冲突说明该分片本会话已被计过（理论上不会发生，
    // 防御性回退本次接收量，保证计数不虚增）
    if !account_chunk(ctx, final_path, expect) {
        ctx.bytes_done.fetch_sub(guard.written, Ordering::Relaxed);
    }
    guard.disarm();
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
            Ok(meta) if meta.len() == expect => {
                // 判重计入：文件级重试会再次扫到已完成分片，
                // 未登记过的才累加，避免 bytes_done 越过 bytes_total
                if account_chunk(ctx, &path, expect) {
                    resumed += expect;
                }
            }
            _ => {
                // 长度不符视为脏数据；若本会话曾计入过，先回退再删除
                unaccount_chunk(ctx, &path);
                let _ = std::fs::remove_file(&path);
                missing.push(index);
            }
        }
        // 清理上次中断残留的半成品分片
        let _ = std::fs::remove_file(chunk_tmp_path(&dst, index));
    }
    if resumed > 0 {
        // 只对「首次登记」的分片累加：文件级重试时旧分片已在表内，
        // 不会再进这个加法，计数不会越界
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
                    // 整体失败：回退本会话已计入的分片字节并清登记，
                    // 让下一次文件级重试从零精确计数
                    unaccount_file_chunks(ctx, &dst, total_chunks);
                    return Err(e);
                }
                Err(e) => {
                    set.shutdown().await;
                    unaccount_file_chunks(ctx, &dst, total_chunks);
                    return Err(format!("分片任务异常：{e}"));
                }
            }
        }
    }

    // 3) 顺序合并 + 顺带流式校验（省一次完整读盘）
    match merge_and_verify(ctx, &dst, file, total_chunks).await {
        Ok(()) => Ok(()),
        // 合并/校验失败会删掉全部分片（见 merge_and_verify），
        // 已计入的分片字节同样要回退，否则重试会重复累加
        Err(e) => {
            unaccount_file_chunks(ctx, &dst, total_chunks);
            Err(e)
        }
    }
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

/// 单连接流式下载（小文件或镜像不支持分片时使用）。
///
/// 返回实际计入全局进度的字节数：调用方在随后的校验/落盘失败时据此回退，
/// 避免文件级重试重复累加；接收/写入自身的失败由守卫 Drop 自动回退。
async fn download_stream(ctx: &DlCtx, url: &str, part: &Path) -> Result<u64, String> {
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
    let mut guard = BytesGuard {
        ctx,
        written: 0,
        armed: true,
    };
    let mut blocks = 0u64;
    loop {
        if ctx.control.is_cancelled() {
            // 保留 .part：下次可覆盖续传，不丢已下数据；已计字节由守卫回退
            return Err("已取消".into());
        }
        let chunk = resp.chunk().await.map_err(|e| format!("传输中断：{e}"))?;
        let Some(data) = chunk else { break };
        out.write_all(&data)
            .await
            .map_err(|e| format!("写入失败：{e}"))?;
        guard.account(data.len() as u64);
        blocks += 1;
        if blocks % PROGRESS_EMIT_CHUNKS == 0 {
            emit_progress(ctx);
        }
    }
    out.flush().await.map_err(|e| format!("刷盘失败：{e}"))?;
    let written = guard.written;
    guard.disarm();
    emit_progress(ctx);
    Ok(written)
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
        let written = download_stream(ctx, &url, &part).await?;
        // 流式下载完成后，校验/改名失败都要回退已计入的字节：
        // 文件级重试会从零重新下载，不回退会让 bytes_done 虚增
        let outcome = async {
            verify_part(&part, file).await?;
            tokio::fs::rename(&part, &dst)
                .await
                .map_err(|e| format!("落盘失败 {}：{e}", dst.display()))
        }
        .await;
        if outcome.is_err() {
            ctx.bytes_done.fetch_sub(written, Ordering::Relaxed);
        }
        outcome?;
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

/// 顺序下载的一组文件：同一仓库、同一落盘根目录。
/// 主权重是一组；每个辅助模型仓库（见 [`INDEX_AUX_REPOS`]）各是一组。
struct DlGroup {
    /// 仓库名（拼下载 URL 与报错用）
    repo: String,
    /// 本组落盘根目录
    root: PathBuf,
    files: Vec<RemoteFile>,
}

/// 多组顺序下载期间共享的进度计数：组间切换时进度条不归零、总量不变。
#[derive(Clone)]
struct DlShared {
    client: reqwest::Client,
    mirror: DownloadMirror,
    permits: Arc<Semaphore>,
    bytes_done: Arc<AtomicU64>,
    files_done: Arc<AtomicU32>,
    /// 全部组合计的文件数 / 字节数（进度分母）
    files_total: u32,
    bytes_total: u64,
    accounted: Arc<Mutex<HashMap<PathBuf, u64>>>,
}

impl DlShared {
    /// 按合计的文件数 / 字节数新建一组计数器
    fn new(client: reqwest::Client, mirror: DownloadMirror, files_total: u32, bytes_total: u64) -> Self {
        DlShared {
            client,
            mirror,
            permits: Arc::new(Semaphore::new(MAX_CONNECTIONS)),
            bytes_done: Arc::new(AtomicU64::new(0)),
            files_done: Arc::new(AtomicU32::new(0)),
            files_total,
            bytes_total,
            accounted: Arc::new(Mutex::new(HashMap::new())),
        }
    }
}

/// 依次下载各组文件（组内策略见 [`download_all`]）。
///
/// 每组各建一个 `DlCtx`（仓库与落盘根目录不同），但字节/文件计数、并发闸门与
/// 分片登记表用同一份 —— 一个进度条从主权重一路走到最后一个辅助模型文件。
/// 任一组失败即整体失败：按取消策略清理临时分片，并推送 Error 事件。
async fn download_groups(
    groups: &[DlGroup],
    shared: &DlShared,
    control: &Arc<DownloadControl>,
    on_event: &Channel<DownloadEvent>,
    // 取消且选择「删除已下载」时的清理根目录（各组的根目录都在它之下）
    partial_root: &Path,
) -> Result<(), String> {
    for group in groups {
        let ctx = DlCtx {
            client: shared.client.clone(),
            mirror: shared.mirror,
            repo: group.repo.clone(),
            root: group.root.clone(),
            control: control.clone(),
            permits: shared.permits.clone(),
            bytes_done: shared.bytes_done.clone(),
            files_done: shared.files_done.clone(),
            files_total: shared.files_total,
            bytes_total: shared.bytes_total,
            accounted: shared.accounted.clone(),
            on_event: on_event.clone(),
        };
        if let Err(e) = download_all(&ctx, &group.files).await {
            if control.is_cancelled() && !control.keep_partial() {
                cleanup_engine_partials(partial_root);
            }
            let _ = on_event.send(DownloadEvent::Error {
                message: e.clone(),
            });
            return Err(e);
        }
    }
    Ok(())
}

/// 解析辅助模型的下载分组（见 [`aux_repos`]）。
///
/// `only_missing = true` 只收**缺失**的文件（合成前补齐用：已在位的文件不必再整文件
/// 算一遍哈希）；`false` 收全部（随主权重首次下载用，已在位的由下载器校验后跳过）。
/// 清单里找不到所需文件时直接报错并点名镜像 —— 不静默跳过，否则要到合成时才炸。
async fn list_aux_groups(
    client: &reqwest::Client,
    mirror: DownloadMirror,
    engine_id: &str,
    weights_dir: &Path,
    only_missing: bool,
) -> Result<Vec<DlGroup>, String> {
    let mut groups = Vec::new();
    for aux in aux_repos(engine_id) {
        let wanted: Vec<&(&str, u64)> = aux
            .files
            .iter()
            .filter(|(file, bytes)| {
                !only_missing || !aux_file_present(weights_dir, aux.dest, file, *bytes)
            })
            .collect();
        if wanted.is_empty() {
            continue;
        }
        // 该辅助模型在当前镜像未收录：跳过而非整场下载失败（P1 复审）。
        // 有的辅助模型（如离线包的 CAM++ 声纹，仅 HF 收录）是**增强项**，
        // 推理/构建侧对缺失有显式降级路径；硬失败会让主权重在默认镜像下
        // 也下不动。缺文件清单之类的真问题仍按原有口径报错。
        let repo = match resolve_aux_repo(aux, mirror) {
            Ok(r) => r,
            Err(e) => {
                eprintln!(
                    "[download] 辅助模型「{}」在{}未收录，已跳过（不影响主权重）：{e}",
                    aux.label,
                    mirror_label(mirror)
                );
                continue;
            }
        };
        let listed = list_files(client, mirror, repo)
            .await
            .map_err(|e| format!("获取{}的文件清单失败：{e}", aux.label))?;
        let mut files = Vec::with_capacity(wanted.len());
        for (file, _) in wanted {
            let found = listed
                .iter()
                .find(|f| f.path == *file)
                .ok_or_else(|| {
                    format!(
                        "{}在{}的仓库 {repo} 缺少文件 {file}，请切换下载镜像后重试",
                        aux.label,
                        mirror_label(mirror)
                    )
                })?;
            files.push(found.clone());
        }
        groups.push(DlGroup {
            repo: repo.to_string(),
            root: weights_dir.join(aux_dest(aux)),
            files,
        });
    }
    Ok(groups)
}

/// 辅助模型的落盘子目录（把 `/` 分隔的常量规整成当前平台的路径分隔符）
fn aux_dest(aux: &AuxRepo) -> PathBuf {
    aux.dest
        .split('/')
        .filter(|part| !part.is_empty())
        .collect()
}

// ============================================================
// 对外入口
// ============================================================

/// 下载某引擎的全部权重到 `数据目录/models/<engine_id>/`。
///
/// 全部文件下载并通过校验后才写完成标记；中断/取消时按 [`DownloadControl`] 的策略
/// 决定保留（可续传）或删除已下载分片。
///
/// 有辅助模型的引擎（见 [`aux_repos`]）在同一轮里把辅助模型一并下完：
/// 完成标记存在 = 推理所需文件齐备，合成进程不必再联网。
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

    // 主权重一组 + 每个辅助模型仓库一组。清单解析失败直接返回：
    // 此时尚未撤销上一次的完成标记，已下好的权重不受影响
    let aux_groups = list_aux_groups(&client, mirror, engine_id, &root, false).await?;
    let mut groups = Vec::with_capacity(1 + aux_groups.len());
    groups.push(DlGroup {
        repo: repo.to_string(),
        root: root.clone(),
        files,
    });
    groups.extend(aux_groups);

    let files_total: u32 = groups.iter().map(|g| g.files.len() as u32).sum();
    let bytes_total: u64 = groups
        .iter()
        .flat_map(|g| g.files.iter())
        .map(|f| f.size)
        .sum();
    let max_file = groups
        .iter()
        .flat_map(|g| g.files.iter())
        .map(|f| f.size)
        .max()
        .unwrap_or(0);
    ensure_disk_space(&root, bytes_total, max_file)?;

    // 重新开始下载即视为"未完成"，先撤销上一次的完成标记
    let marker = root.join(WEIGHTS_COMPLETE_MARKER);
    let _ = std::fs::remove_file(&marker);

    let _ = on_event.send(DownloadEvent::Started {
        engine_id: engine_id.to_string(),
        files_total,
        bytes_total,
    });

    let shared = DlShared::new(client, mirror, files_total, bytes_total);
    download_groups(&groups, &shared, &control, &on_event, &root).await?;

    // 写完成标记：唯一判据（半包不会被判为已下载）
    let marker_json = serde_json::json!({
        "engine_id": engine_id,
        "mirror": mirror.as_str(),
        "repo": repo,
        "files": files_total,
        "bytes": shared.bytes_done.load(Ordering::Relaxed),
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

/// 合成前补齐某引擎的辅助模型：只下**缺失**的文件（判据见 [`aux_models_missing`]）。
///
/// 返回本次实际下载清单的字节数；已齐备时不联网、返回 0，并顺手清掉官方下载
/// 路径留下的半成品（见 [`cleanup_hub_partials`]）。
/// 进度事件与权重下载同构（复用 [`DownloadEvent`]），调用方可桥接给自己的事件流。
///
/// `weights_dir` 按值传入：调用方通常把整个调用丢进异步任务，借用参数活不过任务边界。
pub async fn download_aux_models(
    engine_id: &str,
    weights_dir: PathBuf,
    control: Arc<DownloadControl>,
    on_event: Channel<DownloadEvent>,
) -> Result<u64, String> {
    if aux_models_missing(engine_id, &weights_dir).is_empty() {
        cleanup_hub_partials(&weights_dir);
        return Ok(0);
    }
    let mirror = settings::settings_snapshot().download_mirror;
    let client = http_client()?;
    let groups = list_aux_groups(&client, mirror, engine_id, &weights_dir, true).await?;

    let files_total: u32 = groups.iter().map(|g| g.files.len() as u32).sum();
    let bytes_total: u64 = groups
        .iter()
        .flat_map(|g| g.files.iter())
        .map(|f| f.size)
        .sum();
    let max_file = groups
        .iter()
        .flat_map(|g| g.files.iter())
        .map(|f| f.size)
        .max()
        .unwrap_or(0);
    ensure_disk_space(&weights_dir, bytes_total, max_file)?;

    let _ = on_event.send(DownloadEvent::Started {
        engine_id: engine_id.to_string(),
        files_total,
        bytes_total,
    });

    let shared = DlShared::new(client, mirror, files_total, bytes_total);
    download_groups(&groups, &shared, &control, &on_event, &weights_dir).await?;

    // 全部就位之后再清：失败/取消时那些半成品与本次下载无关，不碰
    cleanup_hub_partials(&weights_dir);

    let _ = on_event.send(DownloadEvent::Finished {
        engine_id: engine_id.to_string(),
    });
    Ok(bytes_total)
}

/// 只补齐「Melo 微调训练权重」：`checkpoint.pth` + `config.json`（可选
/// `D.pth`），落到 `models/melo-train/`。
///
/// ## 为什么要单独提供
///
/// 当前底座（sherpa 官方 `csukuangfj/vits-melo-tts-zh_en`）只发推理 ONNX、
/// **不带训练权重**；melo 微调管线（`engine/mtts_engine/melo_finetune.py`）
/// 需要官方 checkpoint（P1 复审修复的最后一环：下载通道此前写死去旧底座
/// 仓库拉 `G_AISHELL.pth`，全仓没有任何下载 Melo 训练权重的代码，用户只能
/// 手工备齐 `models/melo-train/`）。
///
/// 权重来源：官方 `myshell-ai/MeloTTS-Chinese`（约 208MB，MIT），
/// HuggingFace 与魔搭社区均已收录。`D.pth`（MPD 判别器）官方仓库当前未
/// 发布 —— 清单里有就下（开启 GAN 时不再随机初始化判别器），没有就如实
/// 跳过。引擎侧 `build._find_melo_train` 按「同级 melo-train/ → 数据目录
/// models/melo-train」发现，落位与之吻合。
///
/// 已存在且大小一致的文件直接跳过（可断点续传），不必重下整仓。
pub async fn download_offline_training_weight(
    control: Arc<DownloadControl>,
    on_event: Channel<DownloadEvent>,
) -> Result<(), String> {
    /// 微调必需文件（缺任一即失败）与可选文件（清单里有就下）
    const REQUIRED: &[&str] = &["checkpoint.pth", "config.json"];
    const OPTIONAL: &[&str] = &["D.pth"];
    let mirror = settings::settings_snapshot().download_mirror;
    // 官方训练权重仓库（HF 与魔搭同 id，均已收录，2026-12-12 实测）
    let repo = "myshell-ai/MeloTTS-Chinese";
    // 落位 models/melo-train/（weights_dir("offline") = models/offline，
    // 同级换名即可，与 Python 侧 _find_melo_train 的发现顺序吻合）
    let root = crate::assets::weights_dir("offline").with_file_name("melo-train");
    std::fs::create_dir_all(&root).map_err(|e| format!("创建权重目录失败：{e}"))?;

    let client = http_client()?;
    let listing = list_files(&client, mirror, repo).await?;
    let wanted: Vec<&str> = REQUIRED
        .iter()
        .chain(OPTIONAL.iter())
        .copied()
        .collect();
    let mut files: Vec<RemoteFile> = listing
        .into_iter()
        .filter(|f| wanted.contains(&f.path.as_str()))
        .collect();
    let missing: Vec<&str> = REQUIRED
        .iter()
        .filter(|r| !files.iter().any(|f| &f.path == *r))
        .copied()
        .collect();
    if !missing.is_empty() {
        let msg = format!(
            "{repo} 未提供训练权重必需文件 {missing:?}（镜像：{}）。\
             请在设置中切换镜像后重试，或手工下载 checkpoint.pth / config.json 放到 \
             models/melo-train/（P1 复审前写死 G_AISHELL.pth 的旧通道已废弃）",
            mirror_label(mirror)
        );
        let _ = on_event.send(DownloadEvent::Error {
            message: msg.clone(),
        });
        return Err(msg);
    }
    let optional_missing = OPTIONAL
        .iter()
        .filter(|r| !files.iter().any(|f| &f.path == *r))
        .count();
    if optional_missing == OPTIONAL.len() {
        eprintln!(
            "[download] 官方仓库未发布 D.pth（MPD 判别器）：本次只下 \
             checkpoint.pth + config.json，开启 GAN 时判别器仍为随机初始化"
        );
    }
    // 已存在且大小一致的文件跳过（增量补齐，不重下）
    files.retain(|f| {
        let dest = root.join(&f.path);
        !(dest.is_file() && dest.metadata().map(|m| m.len()).unwrap_or(0) == f.size)
    });
    if files.is_empty() {
        let _ = on_event.send(DownloadEvent::Started {
            engine_id: "offline".to_string(),
            files_total: 0,
            bytes_total: 0,
        });
        let _ = on_event.send(DownloadEvent::Finished {
            engine_id: "offline".to_string(),
        });
        return Ok(());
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
        client: client.clone(),
        mirror,
        repo: repo.to_string(),
        root: root.clone(),
        control: control.clone(),
        permits: Arc::new(Semaphore::new(MAX_CONNECTIONS)),
        bytes_done: Arc::new(AtomicU64::new(0)),
        files_done: Arc::new(AtomicU32::new(0)),
        files_total: files.len() as u32,
        bytes_total,
        accounted: Arc::new(Mutex::new(HashMap::new())),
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

    // 顺带补齐 CAM++ 全带宽声纹（P1 复审，best-effort）：离线包构建的
    // 声纹度量默认后端，仅 HF 收录。失败只记进度日志，不影响训练权重交付
    // （Python 侧缺文件自动降级倒谱）。
    {
        const SPK_FILE: &str = "3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx";
        let spk_root = crate::assets::weights_dir("offline").join("speaker");
        let dest = spk_root.join(SPK_FILE);
        let expect: u64 = 28_281_139;
        let already = dest.is_file()
            && dest.metadata().map(|m| m.len()).unwrap_or(0) == expect;
        if !already {
            match resolve_aux_repo(&OFFLINE_AUX_REPOS[0], mirror) {
                Ok(spk_repo) => {
                    let spk_list = list_files(&client, mirror, spk_repo).await?;
                    let spk_files: Vec<RemoteFile> = spk_list
                        .into_iter()
                        .filter(|f| f.path == SPK_FILE)
                        .collect();
                    if let Some(f) = spk_files.first() {
                        let spk_ctx = DlCtx {
                            client: http_client()?,
                            mirror,
                            repo: spk_repo.to_string(),
                            root: spk_root.clone(),
                            control: control.clone(),
                            permits: Arc::new(Semaphore::new(MAX_CONNECTIONS)),
                            bytes_done: Arc::new(AtomicU64::new(0)),
                            files_done: Arc::new(AtomicU32::new(0)),
                            files_total: 1,
                            bytes_total: f.size,
                            accounted: Arc::new(Mutex::new(HashMap::new())),
                            on_event: on_event.clone(),
                        };
                        match download_all(&spk_ctx, std::slice::from_ref(f)).await {
                            Ok(()) => {}
                            Err(e) => eprintln!(
                                "[download] 声纹模型补齐失败（构建将退回倒谱度量）：{e}"
                            ),
                        }
                    }
                }
                Err(e) => {
                    eprintln!(
                        "[download] 声纹模型在{}未收录，已跳过（构建退回倒谱度量）：{e}",
                        mirror_label(mirror)
                    );
                }
            }
        }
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

    /// 进度计数回归：`bytes_done` 不得越过 `bytes_total`。
    ///
    /// 复现历史缺陷——分片失败重试与文件级重试把同一批字节重复累加，
    /// UI 出现「0/N 文件 · 280MB / 233MB」。本测试纯内存验证三层防线：
    /// 守卫 Drop 回退、登记判重、整体失败按表回退。
    #[test]
    fn progress_accounting_never_exceeds_total() {
        let ctx = DlCtx {
            client: reqwest::Client::new(),
            mirror: DownloadMirror::HfMirror,
            repo: "test/repo".into(),
            root: std::env::temp_dir().join("multitts-account-test"),
            control: Arc::new(DownloadControl::new(true)),
            permits: Arc::new(Semaphore::new(MAX_CONNECTIONS)),
            bytes_done: Arc::new(AtomicU64::new(0)),
            files_done: Arc::new(AtomicU32::new(0)),
            files_total: 1,
            bytes_total: 16,
            accounted: Arc::new(Mutex::new(HashMap::new())),
            on_event: Channel::new(|_| Ok(())),
        };
        let dst = ctx.root.join("model.bin");
        let c0 = chunk_path(&dst, 0);

        // 1) 分片成功落盘：计入 8 字节并登记
        assert!(account_chunk(&ctx, &c0, 8));
        ctx.bytes_done.fetch_add(8, Ordering::Relaxed);
        assert_eq!(ctx.bytes_done.load(Ordering::Relaxed), 8);

        // 2) 文件级重试再次扫到该分片：判重拒绝，不重复计入
        assert!(!account_chunk(&ctx, &c0, 8));
        assert_eq!(ctx.bytes_done.load(Ordering::Relaxed), 8);

        // 3) 接收守卫：模拟分片重试中收到 5 字节后失败 → Drop 回退 5 字节
        {
            let mut guard = BytesGuard {
                ctx: &ctx,
                written: 0,
                armed: true,
            };
            guard.account(5);
            assert_eq!(ctx.bytes_done.load(Ordering::Relaxed), 13);
            // 作用域结束触发 Drop（armed）→ 回退
        }
        assert_eq!(ctx.bytes_done.load(Ordering::Relaxed), 8);

        // 4) 守卫 disarm 后不回退（成功落盘路径）
        {
            let mut guard = BytesGuard {
                ctx: &ctx,
                written: 0,
                armed: true,
            };
            guard.account(8);
            guard.disarm();
        }
        assert_eq!(ctx.bytes_done.load(Ordering::Relaxed), 16);

        // 5) 脏分片：unaccount_chunk 回退登记字节并清登记，
        //    清登记后同一分片可重新计入（新一轮尝试）
        unaccount_chunk(&ctx, &c0);
        assert_eq!(ctx.bytes_done.load(Ordering::Relaxed), 8);
        assert!(account_chunk(&ctx, &c0, 8));

        // 6) 整体失败：unaccount_file_chunks 按表回退全部分片并清登记
        unaccount_file_chunks(&ctx, &dst, 2);
        assert_eq!(ctx.bytes_done.load(Ordering::Relaxed), 0);
        assert!(account_chunk(&ctx, &c0, 8), "整体回退后应可重新计入");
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
            accounted: Arc::new(Mutex::new(HashMap::new())),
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

    // ══════════════ 辅助模型（2026-12-05：试听卡在静默下载上）══════════════

    /// 独立的临时目录（调用方负责清理；名字带 pid 避免并行测试互撞）
    fn aux_test_dir(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("multitts-aux-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    /// 测试用小表：两个仓库、共三个文件，字节数随便编（判缺只做元数据比对）
    fn tiny_aux_table() -> [AuxRepo; 2] {
        [
            AuxRepo {
                label: "测试仓库甲",
                modelscope: Some("ns/a"),
                huggingface: Some("ns/a"),
                dest: "hf_cache/a",
                files: &[("config.json", 10), ("model.bin", 1000)],
            },
            AuxRepo {
                label: "测试仓库乙",
                modelscope: None,
                huggingface: Some("ns/b"),
                dest: "hf_cache",
                files: &[("b.bin", 20)],
            },
        ]
    }

    /// 只有 IndexTTS 配了辅助模型：其他引擎判缺恒为空，合成前不会误触发补下载
    #[test]
    fn aux_models_only_defined_for_index() {
        assert!(!aux_repos("index").is_empty());
        // P1 复审：offline 也有了辅助模型（CAM++ 全带宽声纹，仅 HF 收录）
        assert!(!aux_repos("offline").is_empty());
        for id in ["gsv", "breeze", "dots", "asr", "unknown"] {
            assert!(aux_repos(id).is_empty(), "{id} 不应有辅助模型");
            assert!(aux_models_missing(id, Path::new("X:/definitely-missing")).is_empty());
        }
    }

    /// 判缺口径：不存在 / 是目录 / 大小不符（截断、半包）都算缺；大小一致才算就位
    #[test]
    fn aux_missing_reports_absent_truncated_and_wrong_kind() {
        let table = tiny_aux_table();
        let root = aux_test_dir("missing");

        // 空目录：三个文件全部缺失；展示名 = 子目录最后一级 + 文件名，
        // 直接落在 hf_cache 根下的文件只显示文件名
        let missing = aux_missing_in(&table, &root);
        assert_eq!(
            missing,
            ["a/config.json", "a/model.bin", "b.bin"]
                .map(String::from)
                .to_vec()
        );

        // 只补一个 → 只剩两个
        let a = root.join("hf_cache").join("a");
        std::fs::create_dir_all(&a).unwrap();
        std::fs::write(a.join("config.json"), vec![0u8; 10]).unwrap();
        let rest = aux_missing_in(&table, &root);
        assert_eq!(rest, ["a/model.bin", "b.bin"].map(String::from).to_vec());

        // 大小不符（截断 / 多写）都算缺：手工拷贝或磁盘写满留下的文件不能当有效缓存
        std::fs::write(a.join("model.bin"), vec![0u8; 999]).unwrap();
        assert!(aux_missing_in(&table, &root).contains(&"a/model.bin".to_string()));
        std::fs::write(a.join("model.bin"), vec![0u8; 1001]).unwrap();
        assert!(aux_missing_in(&table, &root).contains(&"a/model.bin".to_string()));

        // 同名目录不算文件
        std::fs::remove_file(a.join("model.bin")).unwrap();
        std::fs::create_dir(a.join("model.bin")).unwrap();
        assert!(aux_missing_in(&table, &root).contains(&"a/model.bin".to_string()));
        std::fs::remove_dir(a.join("model.bin")).unwrap();

        // 全部按发布大小写入 → 齐备
        std::fs::write(a.join("model.bin"), vec![0u8; 1000]).unwrap();
        std::fs::write(root.join("hf_cache").join("b.bin"), vec![0u8; 20]).unwrap();
        assert!(aux_missing_in(&table, &root).is_empty());

        let _ = std::fs::remove_dir_all(&root);
    }

    /// 只清 huggingface_hub 的半成品与锁文件；正式文件与元数据不碰，目录不存在不报错
    #[test]
    fn cleanup_hub_partials_removes_only_incomplete_and_lock() {
        let root = aux_test_dir("hub-cleanup");
        let dl = root
            .join("hf_cache")
            .join("w2v-bert-2.0")
            .join(".cache")
            .join("huggingface")
            .join("download");
        std::fs::create_dir_all(&dl).unwrap();
        std::fs::write(dl.join("abc.def.incomplete"), vec![7u8; 1024]).unwrap();
        std::fs::write(dl.join("conformer_shaw.pt.lock"), b"").unwrap();
        std::fs::write(dl.join("model.safetensors.metadata"), b"abc").unwrap();
        let model = root.join("hf_cache").join("w2v-bert-2.0").join("model.safetensors");
        std::fs::write(&model, vec![1u8; 2048]).unwrap();

        assert_eq!(cleanup_hub_partials(&root), 1024);
        assert!(!dl.join("abc.def.incomplete").exists());
        assert!(!dl.join("conformer_shaw.pt.lock").exists());
        assert!(dl.join("model.safetensors.metadata").exists());
        assert!(model.exists());
        // 重复执行是空操作；目录不存在也不报错
        assert_eq!(cleanup_hub_partials(&root), 0);
        assert_eq!(cleanup_hub_partials(&root.join("nope")), 0);

        let _ = std::fs::remove_dir_all(&root);
    }

    /// 合成前补齐要把下载事件桥接成试听事件，依赖事件的 JSON 往返（tag = kind）
    #[test]
    fn download_event_round_trips_through_json() {
        let ev = DownloadEvent::Progress {
            bytes_done: 10,
            bytes_total: 100,
            files_done: 1,
            files_total: 3,
            percent: 10.0,
        };
        let json = serde_json::to_string(&ev).unwrap();
        assert!(json.contains("\"kind\":\"progress\""), "{json}");
        let back: DownloadEvent = serde_json::from_str(&json).unwrap();
        assert!(matches!(back, DownloadEvent::Progress { percent, files_total: 3, .. } if percent == 10.0));

        let started = r#"{"kind":"started","engine_id":"index","files_total":6,"bytes_total":42}"#;
        assert!(matches!(
            serde_json::from_str::<DownloadEvent>(started).unwrap(),
            DownloadEvent::Started { bytes_total: 42, .. }
        ));
    }

    /// 联网：三个辅助模型仓库在各镜像的清单必须覆盖表内文件，且实际大小与判缺用的
    /// 「发布字节数」一致（上游重新发布文件时这里先红，提醒同步更新 [`INDEX_AUX_REPOS`]）。
    /// 默认跳过，手动执行：`cargo test --lib aux_listings -- --ignored --nocapture`
    #[tokio::test(flavor = "multi_thread", worker_threads = 2)]
    #[ignore = "联网测试：需手动执行"]
    async fn aux_listings_match_pinned_table_on_every_mirror() {
        let client = http_client().unwrap();
        let root = aux_test_dir("listing"); // 空目录 → 全部判缺 → 收全量
        let mirrors = [
            DownloadMirror::Modelscope,
            DownloadMirror::Huggingface,
            DownloadMirror::HfMirror,
        ];
        let mut reachable = 0;
        for mirror in mirrors {
            let groups = match list_aux_groups(&client, mirror, "index", &root, true).await {
                Ok(groups) => groups,
                Err(e) => {
                    println!("[{mirror:?}] 清单获取失败（该镜像在当前网络不可达时属预期）：{e}");
                    continue;
                }
            };
            reachable += 1;
            assert_eq!(groups.len(), INDEX_AUX_REPOS.len(), "{mirror:?}");
            for (group, aux) in groups.iter().zip(INDEX_AUX_REPOS) {
                assert_eq!(group.files.len(), aux.files.len(), "{mirror:?} {}", aux.label);
                assert_eq!(group.root, root.join(aux_dest(aux)));
                for (file, (name, pinned)) in group.files.iter().zip(aux.files) {
                    println!(
                        "[{mirror:?}] {} {}: {} 字节 sha256={:?}",
                        group.repo, name, file.size, file.sha256
                    );
                    assert_eq!(file.path, *name);
                    assert_eq!(
                        file.size, *pinned,
                        "{mirror:?} {name} 的实际大小与 INDEX_AUX_REPOS 的发布字节数不一致"
                    );
                }
            }
        }
        assert!(reachable > 0, "三个镜像一个都连不上，无法验证（检查网络后重跑）");
        let _ = std::fs::remove_dir_all(&root);
    }

    /// 联网：辅助模型分组下载端到端（只取各仓库 <1MB 的小文件，共几百 KB）——
    /// 验证 URL 拼接、落点布局、跨组共享进度计数，以及闭包式 Channel 的事件投递。
    /// 默认跳过，手动执行：`cargo test --lib aux_groups_download -- --ignored --nocapture`
    #[tokio::test(flavor = "multi_thread", worker_threads = 2)]
    #[ignore = "联网测试：需手动执行"]
    async fn aux_groups_download_small_files_to_expected_layout() {
        let client = http_client().unwrap();
        let mirror = settings::settings_snapshot().download_mirror;
        let root = aux_test_dir("small-dl");
        let mut groups = list_aux_groups(&client, mirror, "index", &root, true)
            .await
            .unwrap();
        for group in &mut groups {
            group.files.retain(|f| f.size > 0 && f.size < 1_000_000);
        }
        let files_total: u32 = groups.iter().map(|g| g.files.len() as u32).sum();
        let bytes_total: u64 = groups.iter().flat_map(|g| g.files.iter()).map(|f| f.size).sum();
        assert!(files_total >= 3, "应至少保留 w2v-bert 两个配置 + BigVGAN 配置");
        println!("镜像 {mirror:?}：{files_total} 个小文件，共 {bytes_total} 字节");

        let events = Arc::new(Mutex::new(Vec::<String>::new()));
        let sink = events.clone();
        let channel: Channel<DownloadEvent> = Channel::new(move |body| {
            if let tauri::ipc::InvokeResponseBody::Json(json) = body {
                sink.lock().unwrap().push(json);
            }
            Ok(())
        });

        let shared = DlShared::new(client, mirror, files_total, bytes_total);
        let control = Arc::new(DownloadControl::new(false));
        download_groups(&groups, &shared, &control, &channel, &root)
            .await
            .unwrap();

        // 落点：与官方推理代码的读取路径一致（infer_v2_5.py 读 hf_cache/<…>）
        assert!(root.join("hf_cache").join("w2v-bert-2.0").join("config.json").is_file());
        assert!(root.join("hf_cache").join("w2v-bert-2.0").join("preprocessor_config.json").is_file());
        assert!(root.join("hf_cache").join("bigvgan").join("config.json").is_file());

        // 跨组共享计数：三组走完恰好等于合计（没有归零、没有重复累加）
        assert_eq!(shared.bytes_done.load(Ordering::Relaxed), bytes_total);
        assert_eq!(shared.files_done.load(Ordering::Relaxed), files_total);

        let events = events.lock().unwrap().clone();
        let done = events
            .iter()
            .filter(|e| e.contains("\"kind\":\"file_done\""))
            .count();
        assert_eq!(done as u32, files_total, "每个文件应推送一次 file_done：{events:?}");
        assert!(events.iter().any(|e| e.contains("\"kind\":\"progress\"")));

        let _ = std::fs::remove_dir_all(&root);
    }
}
