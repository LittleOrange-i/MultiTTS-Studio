//! Index 引擎运行时：uv / Python / 依赖环境的安装、检测与合成调用。
//!
//! 为什么是这套组合（实测确认过的外部事实）：
//! - IndexTTS-2.5 有官方 ONNX Runtime 发行 `index-tts-2.5-onnx`（torch-free，
//!   只依赖 numpy + onnxruntime，CPU/CUDA 均可），因此不需要在本机预装 Python；
//! - `uv` 是单文件工具，自带 python-build-standalone 发行物（`uv python install`），
//!   因此"应用自带运行时"只需下载一个 ~15MB 的 zip；
//! - ONNX 权重由应用自己的下载器拉到 `数据目录/models/index`，合成时用 `--model-dir` 指过去，
//!   不让第三方包偷偷下到全局 HF 缓存。
//!
//! 设计原则：**不做假**——每一步都是真实子进程调用，日志原样回传；
//! 权重/环境缺失时给出人话原因，不用动画糊弄。

use serde::Serialize;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use tauri::ipc::Channel;

// ============================================================
// 常量
// ============================================================

/// 引擎环境规格：**相同规格 = 共用同一个环境目录**。
///
/// 这是"环境隔离 + 按需共用"的核心：不同依赖集合各自隔离，
/// 依赖集合相同的引擎复用同一个 venv，不重复下载、不重复占空间。
/// 另外 Python 解释器（`runtimes/python`）与包缓存（`runtimes/uv-cache`）
/// 是所有环境共享的，同一份包只会真正下载一次。
pub struct EnvSpec {
    /// 环境标识（同时作为环境目录名）
    pub id: &'static str,
    /// 展示名
    pub label: &'static str,
    /// Python 版本
    pub python: &'static str,
    /// 依赖包（无官方源码仓库时直接安装这些）
    pub packages: &'static [&'static str],
    /// 官方源码仓库 zip（推理代码不在 PyPI，必须取仓库本体）
    pub source_repo: Option<&'static str>,
    /// 由应用写入源码目录的入口脚本名（把各家 API 统一成同一 CLI 形状）
    pub entry_script: Option<&'static str>,
    /// 使用该环境的引擎
    pub engines: &'static [&'static str],
    /// 判定"依赖已装好"的 CLI 入口名（仅无源码仓库时使用）
    pub cli: &'static str,
}

/// 全部环境规格（新增引擎只需在这里加一条）
pub const ENV_SPECS: &[EnvSpec] = &[EnvSpec {
    id: "pytorch-tts-py310",
    label: "PyTorch TTS 环境（IndexTTS-2.5）",
    python: "3.10",
    packages: &[],
    // 官方实现：推理代码在仓库里。锁定发布 tag（比 main 分支稳定，避免上游改动导致依赖漂移）
    source_repo: Some("https://github.com/index-tts/index-tts/archive/refs/tags/v2.5.0.zip"),
    entry_script: Some("mt_synth.py"),
    engines: &["index"],
    cli: "",
}];

/// 查找某引擎使用的环境规格
pub fn spec_for_engine(engine_id: &str) -> Option<&'static EnvSpec> {
    ENV_SPECS.iter().find(|s| s.engines.contains(&engine_id))
}

/// 按环境标识查找规格
pub fn spec_by_id(env_id: &str) -> Option<&'static EnvSpec> {
    ENV_SPECS.iter().find(|s| s.id == env_id)
}
/// PyPI 国内镜像（uv 两个环境变量都设，兼容新旧版本）
const PYPI_MIRROR: &str = "https://pypi.tuna.tsinghua.edu.cn/simple";
/// 自带 Python 下载源的国内代理（uv 用它替换 GitHub release 前缀）
const PYTHON_MIRROR: &str =
    "https://gh-proxy.org/https://github.com/astral-sh/python-build-standalone/releases/download";
/// PyTorch CUDA wheel 国内镜像（实测 0.6s 响应，wheel 齐全）
const TORCH_MIRROR_ALIYUN: &str = "https://mirrors.aliyun.com/pytorch-wheels/cu121/";
/// PyTorch 官方 CUDA 索引（国内通常很慢，仅作兜底）
const TORCH_INDEX_OFFICIAL: &str = "https://download.pytorch.org/whl/cu121/";
/// uv 官方下载地址（Windows x86_64）
const UV_URL: &str = "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip";
/// uv 下载的国内代理（直连失败时回退）
const UV_URL_PROXY: &str =
    "https://gh-proxy.org/https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip";

// ============================================================
// 目录与可执行文件路径
// ============================================================

/// 运行时根目录：`数据目录/runtimes`
pub fn runtimes_root() -> PathBuf {
    crate::assets::app_data_dir().join("runtimes")
}

/// 自带可执行文件目录：`runtimes/bin`
fn bin_dir() -> PathBuf {
    runtimes_root().join("bin")
}

/// uv 可执行文件
pub fn uv_exe() -> PathBuf {
    bin_dir().join(if cfg!(windows) { "uv.exe" } else { "uv" })
}

/// uv 托管的 Python 安装目录
fn python_dir() -> PathBuf {
    runtimes_root().join("python")
}

/// uv 缓存目录
fn uv_cache_dir() -> PathBuf {
    runtimes_root().join("uv-cache")
}

/// 全部引擎环境的根目录：`runtimes/envs`
pub fn envs_root() -> PathBuf {
    runtimes_root().join("envs")
}

/// 某个环境规格的固有目录：`runtimes/envs/<env-id>`
pub fn env_dir(spec: &EnvSpec) -> PathBuf {
    envs_root().join(spec.id)
}

/// 环境里的 python 解释器
fn env_python(spec: &EnvSpec) -> PathBuf {
    if cfg!(windows) {
        env_dir(spec).join("Scripts").join("python.exe")
    } else {
        env_dir(spec).join("bin").join("python")
    }
}

/// 环境里的 CLI 入口
fn env_cli(spec: &EnvSpec) -> PathBuf {
    if cfg!(windows) {
        env_dir(spec).join("Scripts").join(format!("{}.exe", spec.cli))
    } else {
        env_dir(spec).join("bin").join(spec.cli)
    }
}

/// 官方源码仓库的解压目录：`runtimes/src/<env-id>`
pub fn src_dir(spec: &EnvSpec) -> PathBuf {
    runtimes_root().join("src").join(spec.id)
}

/// 环境入口脚本的绝对路径（有源码仓库时以脚本存在作为"就绪"判据）
fn entry_script_path(spec: &EnvSpec) -> Option<PathBuf> {
    spec.entry_script.map(|name| src_dir(spec).join(name))
}

/// 合成产物目录：`数据目录/outputs`
pub fn outputs_dir() -> PathBuf {
    crate::assets::app_data_dir().join("outputs")
}

// ============================================================
// 对外结构（供 IPC / 前端）
// ============================================================

/// 某引擎的运行时状态（全部来自真实文件检测）
#[derive(Debug, Clone, Serialize)]
pub struct EngineEnvStatus {
    /// 引擎标识
    pub engine_id: String,
    /// 是否已就绪（可开始合成）
    pub ready: bool,
    /// uv 是否已安装
    pub uv_ready: bool,
    /// 自带 Python 是否已装
    pub python_ready: bool,
    /// 引擎虚拟环境是否已建
    pub venv_ready: bool,
    /// 推理依赖是否已装（CLI 入口存在即视为装好）
    pub deps_ready: bool,
    /// 模型权重是否可用（ONNX 图，复用 assets 的检测）
    pub weights_ready: bool,
    /// 使用的环境标识（未配置环境的引擎为 None）
    pub env_id: Option<String>,
    /// 环境展示名
    pub env_label: Option<String>,
    /// 环境目录（便于用户排查/清理）
    pub env_dir: String,
    /// 运行时根目录
    pub runtime_dir: String,
    /// 权重目录
    pub weights_dir: String,
    /// 人话状态说明
    pub note: String,
}

/// 单个环境的信息（供 UI 展示"谁在共用这个环境"）
#[derive(Debug, Clone, Serialize)]
pub struct EngineEnvInfo {
    pub id: String,
    pub label: String,
    pub python: String,
    pub packages: Vec<String>,
    /// 官方源码仓库（源码安装路线的环境才有）
    pub source_repo: Option<String>,
    /// 使用该环境的引擎（共用者）
    pub engines: Vec<String>,
    pub path: String,
    pub ready: bool,
    pub size_mb: Option<u64>,
}

/// 安装进度事件（Channel 推送，字段名即前端 TS 字段名）
#[derive(Debug, Clone, Serialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum RuntimeEvent {
    /// 进入某个阶段
    Stage { stage: String, message: String },
    /// 下载字节进度（只有 uv 下载阶段有精确值）
    Progress {
        downloaded: u64,
        total: u64,
        percent: f32,
    },
    /// 子进程输出的一行日志（pip/uv 原样回传）
    Log { line: String },
    /// 结束
    Done { ok: bool, message: String },
}

/// 合成结果
#[derive(Debug, Clone, Serialize)]
pub struct SynthResult {
    /// 生成的 wav 路径
    pub out_path: String,
    /// 耗时（毫秒）
    pub elapsed_ms: u64,
}

/// 合成进度事件
#[derive(Debug, Clone, Serialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum SynthEvent {
    /// 子进程输出的一行
    Log { line: String },
    /// 完成
    Done { out_path: String, elapsed_ms: u64 },
}

/// 安装任务表（同时只允许一个安装任务）
#[derive(Default)]
pub struct RuntimeTasks(pub Mutex<Option<Arc<AtomicBool>>>);

// ============================================================
// 状态检测
// ============================================================

/// 目录是否存在且非空
fn dir_has_content(path: &Path) -> bool {
    std::fs::read_dir(path)
        .map(|mut it| it.next().is_some())
        .unwrap_or(false)
}

/// 自带 Python 是否已安装（uv 会把 cpython-3.10.x-* 放在该目录下）
fn python_ready() -> bool {
    dir_has_content(&python_dir())
}

/// uv 是否已安装
fn uv_ready() -> bool {
    uv_exe().is_file()
}

/// 引擎虚拟环境是否已建
fn venv_ready(spec: &EnvSpec) -> bool {
    env_python(spec).is_file()
}

/// 推理依赖是否已装：
/// - 有源码仓库的环境：以"入口脚本已生成"为判据（脚本在依赖装完后写入）；
/// - 其余环境：以 CLI 入口存在为判据。
fn deps_ready(spec: &EnvSpec) -> bool {
    match entry_script_path(spec) {
        Some(path) => path.is_file(),
        None => env_cli(spec).is_file(),
    }
}

/// 组装某引擎的运行时状态（纯文件检测，不联网）
pub fn status(engine_id: &str) -> EngineEnvStatus {
    let uv = uv_ready();
    let py = python_ready();

    // 尚未接入推理链路的引擎：如实说明，不假装就绪
    let Some(spec) = spec_for_engine(engine_id) else {
        let (weights, weights_path, _) = crate::assets::detect_weights(engine_id);
        return EngineEnvStatus {
            engine_id: engine_id.to_string(),
            ready: false,
            uv_ready: uv,
            python_ready: py,
            venv_ready: false,
            deps_ready: false,
            weights_ready: false,
            env_id: None,
            env_label: None,
            env_dir: String::new(),
            runtime_dir: runtimes_root().to_string_lossy().to_string(),
            weights_dir: weights_path.unwrap_or_else(|| {
                crate::assets::weights_dir(engine_id).to_string_lossy().to_string()
            }),
            note: if weights {
                "该引擎的推理链路尚未接入（权重已在本地，但还没有可用的运行环境）".to_string()
            } else {
                "该引擎的推理链路尚未接入".to_string()
            },
        };
    };

    let venv = venv_ready(spec);
    let deps = deps_ready(spec);
    let (weights_marked, weights_path, _) = crate::assets::detect_weights(engine_id);
    // ONNX 推理包需要的是 ONNX 图；只有完成标记而目录里没有 .onnx 视为不可用
    let onnx_present = crate::assets::has_onnx_weights(engine_id);
    let weights = weights_marked && onnx_present;
    let weights_dir = crate::assets::weights_dir(engine_id);
    let env_path = env_dir(spec);

    let note = if !uv {
        "尚未安装运行时（需要先下载 uv 组件，约 15MB）".to_string()
    } else if !py {
        format!("已装 uv，尚未下载自带的 Python {} 环境", spec.python)
    } else if !venv {
        format!("Python 已就绪，尚未创建「{}」", spec.label)
    } else if !deps {
        format!(
            "「{}」已创建，尚未安装推理依赖（{}）",
            spec.label,
            spec.packages.join(" + ")
        )
    } else if !weights_marked {
        "运行时就绪；还缺模型权重（到「引擎中心」下载 ONNX 权重）".to_string()
    } else if !onnx_present {
        "运行时就绪；但权重目录里没有 ONNX 图（可能是旧的 PyTorch 权重），请重新下载 ONNX 权重"
            .to_string()
    } else {
        "引擎已就绪，可以开始合成试听".to_string()
    };

    EngineEnvStatus {
        engine_id: engine_id.to_string(),
        ready: uv && py && venv && deps && weights,
        uv_ready: uv,
        python_ready: py,
        venv_ready: venv,
        deps_ready: deps,
        weights_ready: weights,
        env_id: Some(spec.id.to_string()),
        env_label: Some(spec.label.to_string()),
        env_dir: env_path.to_string_lossy().to_string(),
        runtime_dir: runtimes_root().to_string_lossy().to_string(),
        weights_dir: weights_path.unwrap_or_else(|| weights_dir.to_string_lossy().to_string()),
        note,
    }
}

/// 列出全部环境（供 UI 展示隔离/共用情况与占用空间）
pub fn list_envs() -> Vec<EngineEnvInfo> {
    ENV_SPECS
        .iter()
        .map(|spec| {
            let path = env_dir(spec);
            EngineEnvInfo {
                id: spec.id.to_string(),
                label: spec.label.to_string(),
                python: spec.python.to_string(),
                packages: spec.packages.iter().map(|s| s.to_string()).collect(),
                source_repo: spec.source_repo.map(|s| s.to_string()),
                engines: spec.engines.iter().map(|s| s.to_string()).collect(),
                ready: venv_ready(spec) && deps_ready(spec),
                size_mb: crate::assets::dir_size_mb(&path, 3),
                path: path.to_string_lossy().to_string(),
            }
        })
        .collect()
}

/// 删除某个环境目录（释放空间）；引擎会回到"未就绪"，需要时重新安装即可。
pub fn remove_env(env_id: &str) -> Result<(), String> {
    let spec = spec_by_id(env_id).ok_or_else(|| format!("未知环境：{env_id}"))?;
    let dir = env_dir(spec);
    if !dir.exists() {
        return Ok(());
    }
    std::fs::remove_dir_all(&dir).map_err(|e| format!("删除环境失败：{e}"))
}

/// 把早期版本建在 `runtimes/<engine_id>` 的环境迁移到规范位置，避免重复下载。
/// 迁移后若环境不可用（venv 内可能记录了绝对路径），删掉让后续流程重建。
fn migrate_legacy_env(engine_id: &str, spec: &EnvSpec) {
    let legacy = runtimes_root().join(engine_id);
    let target = env_dir(spec);
    if !legacy.is_dir() || target.exists() {
        return;
    }
    if std::fs::create_dir_all(envs_root()).is_err() {
        return;
    }
    if std::fs::rename(&legacy, &target).is_err() {
        return;
    }
    if !venv_ready(spec) || !deps_ready(spec) {
        let _ = std::fs::remove_dir_all(&target);
    }
}

// ============================================================
// uv 下载与解压
// ============================================================

/// 构造带代理的 HTTP 客户端（代理来自设置/环境变量/系统代理）
fn http_client() -> Result<reqwest::Client, String> {
    let mut builder = reqwest::Client::builder()
        .user_agent("MultiTTS-Studio/0.1 (Tauri desktop)")
        .connect_timeout(std::time::Duration::from_secs(30));
    if let Some(proxy) = crate::settings::resolve_proxy() {
        builder = builder.proxy(
            reqwest::Proxy::all(&proxy).map_err(|e| format!("代理地址无效（{proxy}）：{e}"))?,
        );
    }
    builder
        .build()
        .map_err(|e| format!("初始化下载客户端失败：{e}"))
}

/// 流式下载单个 URL 到文件（带字节进度与取消）
async fn fetch_to_file(
    client: &reqwest::Client,
    url: &str,
    dest: &Path,
    cancel: &AtomicBool,
    on_event: &Channel<RuntimeEvent>,
) -> Result<u64, String> {
    use tokio::io::AsyncWriteExt;

    let mut resp = client
        .get(url)
        .send()
        .await
        .map_err(|e| format!("请求失败：{e}"))?;
    if !resp.status().is_success() {
        return Err(format!("HTTP {}", resp.status().as_u16()));
    }

    let total = resp.content_length().unwrap_or(0);
    let mut out = tokio::fs::File::create(dest)
        .await
        .map_err(|e| format!("创建文件失败：{e}"))?;
    let mut done: u64 = 0;
    loop {
        if cancel.load(Ordering::Relaxed) {
            drop(out);
            let _ = std::fs::remove_file(dest);
            return Err("已取消".into());
        }
        let chunk = resp.chunk().await.map_err(|e| format!("传输中断：{e}"))?;
        let Some(data) = chunk else { break };
        out.write_all(&data)
            .await
            .map_err(|e| format!("写入失败：{e}"))?;
        done += data.len() as u64;
        let percent = if total > 0 {
            (done as f64 / total as f64 * 100.0) as f32
        } else {
            0.0
        };
        let _ = on_event.send(RuntimeEvent::Progress {
            downloaded: done,
            total,
            percent,
        });
    }
    out.flush().await.map_err(|e| format!("刷盘失败：{e}"))?;
    Ok(done)
}

/// 下载官方源码仓库 zip（直连失败自动走 gh-proxy 代理）
async fn download_repo_zip(
    spec: &EnvSpec,
    cancel: &AtomicBool,
    on_event: &Channel<RuntimeEvent>,
) -> Result<PathBuf, String> {
    let Some(url) = spec.source_repo else {
        return Err("该环境没有配置源码仓库".into());
    };
    let client = http_client()?;

    let dest = runtimes_root().join(format!("{}-src.zip", spec.id));
    if let Some(parent) = dest.parent() {
        std::fs::create_dir_all(parent).map_err(|e| format!("创建运行时目录失败：{e}"))?;
    }

    let proxied = format!("https://gh-proxy.org/{url}");
    let mut last_err = String::new();
    for candidate in [url, proxied.as_str()] {
        let _ = on_event.send(RuntimeEvent::Stage {
            stage: "source".into(),
            message: format!("正在下载引擎源码：{candidate}"),
        });
        match fetch_to_file(&client, candidate, &dest, cancel, on_event).await {
            Ok(bytes) => {
                let _ = on_event.send(RuntimeEvent::Log {
                    line: format!("源码包已下载（{bytes} 字节）"),
                });
                return Ok(dest);
            }
            Err(e) => {
                if e.contains("已取消") {
                    return Err(e);
                }
                last_err = e;
                let _ = on_event.send(RuntimeEvent::Log {
                    line: format!("该地址不可用（{last_err}），尝试备用地址…"),
                });
            }
        }
    }
    Err(format!("引擎源码下载失败：{last_err}"))
}

/// 下载 uv 压缩包（带字节进度；直连失败自动走 gh-proxy 代理）
async fn download_uv(cancel: &AtomicBool, on_event: &Channel<RuntimeEvent>) -> Result<PathBuf, String> {
    let client = http_client()?;

    let cache = runtimes_root();
    std::fs::create_dir_all(&cache).map_err(|e| format!("创建运行时目录失败：{e}"))?;
    let zip_path = cache.join("uv-download.zip");

    let mut last_err = String::new();
    for url in [UV_URL, UV_URL_PROXY] {
        let _ = on_event.send(RuntimeEvent::Stage {
            stage: "download".into(),
            message: format!("正在下载 uv 组件：{url}"),
        });

        match client.get(url).send().await {
            Ok(resp) if resp.status().is_success() => {
                let total = resp.content_length().unwrap_or(0);
                let mut resp = resp;
                let mut out = tokio::fs::File::create(&zip_path)
                    .await
                    .map_err(|e| format!("创建临时文件失败：{e}"))?;
                let mut downloaded: u64 = 0;
                loop {
                    if cancel.load(Ordering::Relaxed) {
                        let _ = std::fs::remove_file(&zip_path);
                        return Err("已取消".into());
                    }
                    let chunk = resp
                        .chunk()
                        .await
                        .map_err(|e| format!("下载 uv 失败：{e}"))?;
                    let Some(data) = chunk else { break };
                    use tokio::io::AsyncWriteExt;
                    out.write_all(&data)
                        .await
                        .map_err(|e| format!("写入失败：{e}"))?;
                    downloaded += data.len() as u64;
                    let percent = if total > 0 {
                        (downloaded as f64 / total as f64 * 100.0) as f32
                    } else {
                        0.0
                    };
                    let _ = on_event.send(RuntimeEvent::Progress {
                        downloaded,
                        total,
                        percent,
                    });
                }
                use tokio::io::AsyncWriteExt;
                out.flush().await.map_err(|e| format!("刷盘失败：{e}"))?;
                drop(out);

                let _ = on_event.send(RuntimeEvent::Log {
                    line: format!("uv 已下载（{} 字节）", downloaded),
                });
                return Ok(zip_path);
            }
            Ok(resp) => {
                last_err = format!("HTTP {}", resp.status().as_u16());
            }
            Err(e) => {
                last_err = e.to_string();
            }
        }
        let _ = on_event.send(RuntimeEvent::Log {
            line: format!("该地址不可用（{last_err}），尝试备用地址…"),
        });
    }

    Err(format!("uv 下载失败：{last_err}"))
}

/// 解压 uv 压缩包，只取其中的 uv/uvx 可执行文件
fn extract_uv(zip_path: &Path) -> Result<(), String> {
    let file = std::fs::File::open(zip_path).map_err(|e| format!("打开压缩包失败：{e}"))?;
    let mut archive = zip::ZipArchive::new(file).map_err(|e| format!("解析压缩包失败：{e}"))?;
    std::fs::create_dir_all(bin_dir()).map_err(|e| format!("创建 bin 目录失败：{e}"))?;

    let mut extracted = 0;
    for index in 0..archive.len() {
        let mut entry = archive
            .by_index(index)
            .map_err(|e| format!("读取压缩包条目失败：{e}"))?;
        // 只取文件名，避免 zip 路径穿越；且只关心 uv* 可执行文件
        let Some(name) = entry.name().rsplit('/').next().map(|s| s.to_string()) else {
            continue;
        };
        if !name.starts_with("uv") {
            continue;
        }
        let target = bin_dir().join(&name);
        let mut out = std::fs::File::create(&target)
            .map_err(|e| format!("写出 {name} 失败：{e}"))?;
        std::io::copy(&mut entry, &mut out).map_err(|e| format!("解压 {name} 失败：{e}"))?;
        extracted += 1;
    }

    if extracted == 0 {
        return Err("压缩包内未找到 uv 可执行文件".into());
    }
    let _ = std::fs::remove_file(zip_path);
    Ok(())
}

// ============================================================
// 环境安装（阻塞子进程）
// ============================================================

/// 给 uv 命令注入隔离环境变量（Python/缓存放进数据目录，走国内镜像；代理走进程环境）
fn apply_uv_env(cmd: &mut Command) {
    cmd.env("UV_PYTHON_INSTALL_DIR", python_dir());
    cmd.env("UV_CACHE_DIR", uv_cache_dir());
    cmd.env("UV_DEFAULT_INDEX", PYPI_MIRROR);
    cmd.env("UV_INDEX_URL", PYPI_MIRROR);
    cmd.env("UV_HTTP_TIMEOUT", "120");
    // 自带 Python 的下载源也走国内代理（GitHub 直连在国内常超时）
    cmd.env("UV_PYTHON_INSTALL_MIRROR", PYTHON_MIRROR);
    // Windows 上避免硬链接跨盘失败
    cmd.env("UV_LINK_MODE", "copy");
    // 并发下载数（uv 默认 50，这里按需求显式设为 16）
    cmd.env("UV_CONCURRENT_DOWNLOADS", "16");
    // 打开 uv 的输出（之前设为 1 会把"正在下载某个包"这类进度也静音掉）。
    // 非 TTY 下 uv 不会画动画进度条，但会逐行输出正在下载/已安装的包名，
    // 这些行会通过 Log 事件实时显示在界面上。
    // 显式透传代理（进程环境已设置，这里再兜一层，确保子进程一定被代理到）
    for key in ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"] {
        if let Ok(value) = std::env::var(key) {
            cmd.env(key, value);
        }
    }
}

/// 安装 PyTorch：优先国内镜像（阿里云 pytorch-wheels），失败回退官方源。
/// 这一步单独做，避免官方 pyproject 里的 CUDA 索引把国内网络卡死。
fn install_pytorch(
    python_arg: &str,
    cancel: &AtomicBool,
    on_event: &Channel<RuntimeEvent>,
) -> Result<(), String> {
    let gpu = has_nvidia_gpu();

    if !gpu {
        let _ = on_event.send(RuntimeEvent::Stage {
            stage: "torch".into(),
            message: "未检测到 NVIDIA 显卡：安装 CPU 版 PyTorch（推理会明显较慢）…".into(),
        });
        return run_uv(
            &["pip", "install", "--python", python_arg, "torch", "torchaudio"],
            cancel,
            on_event,
        );
    }

    // GPU：cu121。国内镜像优先，官方源兜底
    let sources = [
        ("阿里云镜像", TORCH_MIRROR_ALIYUN),
        ("官方源", TORCH_INDEX_OFFICIAL),
    ];
    let mut last_err = String::new();
    for (label, source) in sources {
        let _ = on_event.send(RuntimeEvent::Stage {
            stage: "torch".into(),
            message: format!("正在安装 CUDA 版 PyTorch（{label}，约 2.5GB，可随时取消）…"),
        });
        let result = run_uv(
            &[
                "pip",
                "install",
                "--python",
                python_arg,
                "torch",
                "torchaudio",
                "--index-url",
                PYPI_MIRROR,
                "--find-links",
                source,
                "--upgrade",
            ],
            cancel,
            on_event,
        );
        match result {
            Ok(()) => return Ok(()),
            Err(e) => {
                if e.contains("已取消") {
                    return Err(e);
                }
                last_err = e;
                let _ = on_event.send(RuntimeEvent::Log {
                    line: format!("{label}不可用（{last_err}），尝试备用源…"),
                });
            }
        }
    }
    Err(format!(
        "CUDA 版 PyTorch 安装失败：{last_err}。可在「设置 → 网络」里配置代理后重试"
    ))
}

/// 跑一条 uv 命令，逐行回传日志；返回是否成功
fn run_uv(
    args: &[&str],
    cancel: &AtomicBool,
    on_event: &Channel<RuntimeEvent>,
) -> Result<(), String> {
    let mut cmd = Command::new(uv_exe());
    cmd.args(args);
    apply_uv_env(&mut cmd);
    cmd.stdout(Stdio::piped()).stderr(Stdio::piped());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW：不弹黑框
    }

    let mut child = cmd
        .spawn()
        .map_err(|e| format!("启动 uv 失败：{e}"))?;

    let stdout = child.stdout.take();
    let stderr = child.stderr.take();

    // 两个流各自起线程逐行推送，避免管道写满导致子进程阻塞
    let ev_out = on_event.clone();
    let h1 = stdout.map(|s| {
        std::thread::spawn(move || {
            use std::io::BufRead;
            for line in std::io::BufReader::new(s).lines().map_while(Result::ok) {
                let _ = ev_out.send(RuntimeEvent::Log { line });
            }
        })
    });
    let ev_err = on_event.clone();
    let h2 = stderr.map(|s| {
        std::thread::spawn(move || {
            use std::io::BufRead;
            for line in std::io::BufReader::new(s).lines().map_while(Result::ok) {
                let _ = ev_err.send(RuntimeEvent::Log { line });
            }
        })
    });

    // 轮询子进程，兼顾取消
    let status = loop {
        if cancel.load(Ordering::Relaxed) {
            let _ = child.kill();
            let _ = child.wait();
            return Err("已取消".into());
        }
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) => std::thread::sleep(std::time::Duration::from_millis(200)),
            Err(e) => return Err(format!("等待 uv 进程失败：{e}")),
        }
    };

    if let Some(h) = h1 {
        let _ = h.join();
    }
    if let Some(h) = h2 {
        let _ = h.join();
    }

    if status.success() {
        Ok(())
    } else {
        Err(format!(
            "uv 命令失败（退出码 {:?}）：{}",
            status.code(),
            args.join(" ")
        ))
    }
}

/// 安装某引擎所需的环境：uv → Python → 环境 venv → 推理依赖（阻塞流程）。
/// 依赖集合相同的引擎会落到同一个环境目录，天然共用、不重复下载。
fn setup_env(
    spec: &EnvSpec,
    cancel: &AtomicBool,
    on_event: &Channel<RuntimeEvent>,
) -> Result<(), String> {
    if !python_ready() {
        let _ = on_event.send(RuntimeEvent::Stage {
            stage: "python".into(),
            message: format!("正在下载自带的 Python {} 环境…", spec.python),
        });
        run_uv(&["python", "install", spec.python], cancel, on_event)?;
    }

    if !venv_ready(spec) {
        let _ = on_event.send(RuntimeEvent::Stage {
            stage: "venv".into(),
            message: format!("正在创建「{}」（Python {}）…", spec.label, spec.python),
        });
        let env_arg = env_dir(spec).to_string_lossy().to_string();
        run_uv(
            &["venv", "--python", spec.python, &env_arg],
            cancel,
            on_event,
        )?;
    }

    if !deps_ready(spec) {
        let python_arg = env_python(spec).to_string_lossy().to_string();

        if spec.source_repo.is_some() {
            // 官方实现：源码安装（推理代码在仓库里）
            let src = src_dir(spec);
            let src_arg = src.to_string_lossy().to_string();

            // 先单独装 PyTorch（国内镜像优先）：既避免官方 pyproject 触发境外
            // CUDA 索引导致卡死，也保证装的是 CUDA 版而不是 CPU 版
            install_pytorch(&python_arg, cancel, on_event)?;

            let _ = on_event.send(RuntimeEvent::Stage {
                stage: "deps".into(),
                message: format!(
                    "正在安装「{}」官方依赖（源码安装，首次较慢；已缓存的包不会重复下载）…",
                    spec.label
                ),
            });
            run_uv(
                &["pip", "install", "--python", &python_arg, "-e", &src_arg],
                cancel,
                on_event,
            )?;

            // 依赖装完后写入统一入口脚本（也是"就绪"的判据）
            write_entry_script(spec)?;
        } else if !spec.packages.is_empty() {
            let _ = on_event.send(RuntimeEvent::Stage {
                stage: "deps".into(),
                message: format!(
                    "正在为「{}」安装推理依赖（{}）…",
                    spec.label,
                    spec.packages.join(" + ")
                ),
            });
            let mut args: Vec<&str> = vec!["pip", "install", "--python", &python_arg];
            args.extend_from_slice(spec.packages);
            run_uv(&args, cancel, on_event)?;
        }
    }

    Ok(())
}

/// 是否检测到 NVIDIA 显卡（决定装 CUDA 版还是 CPU 版 PyTorch）
fn has_nvidia_gpu() -> bool {
    let mut cmd = Command::new("nvidia-smi");
    cmd.arg("-L");
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000);
    }
    cmd.stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .map(|s| s.success())
        .unwrap_or(false)
}

/// 源码仓库是否已就绪（解压完成判据：目录非空）
fn repo_ready(spec: &EnvSpec) -> bool {
    spec.source_repo.is_some() && dir_has_content(&src_dir(spec))
}

/// 解压 GitHub 仓库 zip 到源码目录（自动剥离 `repo-main/` 顶层目录）
fn extract_repo_zip(spec: &EnvSpec, zip_path: &Path) -> Result<(), String> {
    let file = std::fs::File::open(zip_path).map_err(|e| format!("打开源码包失败：{e}"))?;
    let mut archive = zip::ZipArchive::new(file).map_err(|e| format!("解析源码包失败：{e}"))?;
    let dst = src_dir(spec);
    std::fs::create_dir_all(&dst).map_err(|e| format!("创建源码目录失败：{e}"))?;

    for index in 0..archive.len() {
        let mut entry = archive
            .by_index(index)
            .map_err(|e| format!("读取源码包条目失败：{e}"))?;
        // enclosed_name 防路径穿越
        let Some(raw) = entry.enclosed_name() else {
            continue;
        };
        // 剥离 GitHub zip 的顶层目录
        let rel: PathBuf = raw.components().skip(1).collect();
        if rel.as_os_str().is_empty() {
            continue;
        }
        let target = dst.join(&rel);
        if entry.is_dir() {
            std::fs::create_dir_all(&target).map_err(|e| format!("创建目录失败：{e}"))?;
        } else {
            if let Some(parent) = target.parent() {
                std::fs::create_dir_all(parent).map_err(|e| format!("创建目录失败：{e}"))?;
            }
            let mut out =
                std::fs::File::create(&target).map_err(|e| format!("写出源码失败：{e}"))?;
            std::io::copy(&mut entry, &mut out).map_err(|e| format!("解压源码失败：{e}"))?;
        }
    }
    let _ = std::fs::remove_file(zip_path);
    Ok(())
}

/// 写入统一形状的合成入口脚本（各家引擎的 API 差异都在这里抹平，
/// 应用侧只依赖 `--ref/--text/--out/--model-dir` 这一套参数）
fn write_entry_script(spec: &EnvSpec) -> Result<(), String> {
    let Some(name) = spec.entry_script else {
        return Ok(());
    };
    let body = match spec.id {
        "pytorch-tts-py310" => INDEX_ENTRY_SCRIPT,
        _ => return Ok(()),
    };
    let path = src_dir(spec).join(name);
    std::fs::write(&path, body).map_err(|e| format!("写入入口脚本失败：{e}"))
}

/// IndexTTS-2.5 的官方调用形状（来源：IndexTeam/IndexTTS-2.5 模型卡示例）
const INDEX_ENTRY_SCRIPT: &str = r#"# -*- coding: utf-8 -*-
"""MultiTTS Studio 生成的 IndexTTS-2.5 合成入口（统一 CLI 形状）。

由应用写出，重新安装会被覆盖，请勿手改。
"""
import argparse
import os
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description="IndexTTS-2.5 synth entry")
    parser.add_argument("--ref", required=True, help="reference audio")
    parser.add_argument("--text", required=True, help="text to synthesize")
    parser.add_argument("--out", required=True, help="output wav")
    parser.add_argument("--model-dir", required=True, help="checkpoints dir")
    parser.add_argument("--lang", default="ZH")
    parser.add_argument("--device", default="auto")
    parser.add_argument("--duration-factor", type=float, default=1.0)
    args = parser.parse_args()

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from indextts.infer_v2_5 import IndexTTS2

    cfg = os.path.join(args.model_dir, "config.yaml")
    use_bf16 = args.device.lower() != "cpu"
    tts = IndexTTS2(cfg_path=cfg, model_dir=args.model_dir, use_bf16=use_bf16)
    tts.infer(
        spk_audio_prompt=args.ref,
        text=args.text,
        lang=args.lang.upper(),
        output_path=args.out,
        duration_factor=args.duration_factor,
    )
    print("[mt] done -> " + args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"#;

/// 安装入口（异步：先下载 uv 与官方源码包，再把阻塞安装放到阻塞线程池）
pub async fn install(
    engine_id: &str,
    cancel: Arc<AtomicBool>,
    on_event: Channel<RuntimeEvent>,
) -> Result<EngineEnvStatus, String> {
    let Some(spec) = spec_for_engine(engine_id) else {
        return Err(format!("{engine_id} 暂未配置运行环境，无法安装"));
    };

    // 早期版本把环境建在 runtimes/<engine_id>，先迁移避免重复下载
    migrate_legacy_env(engine_id, spec);

    // 让"开了代理"真的生效：uv / Python 下载 / pip / 子进程统一继承。
    // 代理总开关关闭时 apply_proxy_to_process 会清除环境变量并返回 None，
    // 因此这里如实说明是"未启用"而非"未检测到" —— 前者是用户的主动选择。
    let proxy = crate::settings::apply_proxy_to_process();
    let _ = on_event.send(RuntimeEvent::Log {
        line: match &proxy {
            Some(p) => format!("已启用代理：{p}"),
            None => {
                if crate::settings::settings_snapshot().proxy_enabled {
                    "代理已开启但未找到可用配置，当前直连（优先国内镜像）".to_string()
                } else {
                    "未启用代理，直连（优先国内镜像）".to_string()
                }
            }
        },
    });

    let result = async {
        if !uv_ready() {
            let zip_path = download_uv(&cancel, &on_event).await?;
            let _ = on_event.send(RuntimeEvent::Stage {
                stage: "extract".into(),
                message: "正在解压 uv 组件…".into(),
            });
            extract_uv(&zip_path)?;
        }

        // 官方源码仓库（推理代码不在 PyPI，必须取仓库本体）
        if spec.source_repo.is_some() && !repo_ready(spec) {
            let zip_path = download_repo_zip(spec, &cancel, &on_event).await?;
            let _ = on_event.send(RuntimeEvent::Stage {
                stage: "unpack".into(),
                message: "正在解压引擎源码…".into(),
            });
            extract_repo_zip(spec, &zip_path)?;
        }

        let ctl = cancel.clone();
        let ev = on_event.clone();
        tauri::async_runtime::spawn_blocking(move || setup_env(spec, &ctl, &ev))
            .await
            .map_err(|e| format!("安装任务异常：{e}"))??;
        Ok::<(), String>(())
    }
    .await;

    match result {
        Ok(()) => {
            let status = status(engine_id);
            let _ = on_event.send(RuntimeEvent::Done {
                ok: true,
                message: status.note.clone(),
            });
            Ok(status)
        }
        Err(e) => {
            let _ = on_event.send(RuntimeEvent::Done {
                ok: false,
                message: e.clone(),
            });
            Err(e)
        }
    }
}

// ============================================================
// 合成调用
// ============================================================

/// 用某引擎的本地环境合成一段语音（真实子进程调用，输出到 `数据目录/outputs/`）
pub async fn synthesize(
    engine_id: &str,
    ref_audio: String,
    text: String,
    on_event: Channel<SynthEvent>,
) -> Result<SynthResult, String> {
    if text.trim().is_empty() {
        return Err("合成文本不能为空".into());
    }
    // 首次合成会下载辅助模型（w2v-bert / CAMPPlus 等），同样需要代理
    let _ = crate::settings::apply_proxy_to_process();
    let ref_path = PathBuf::from(ref_audio.trim());
    if !ref_path.is_file() {
        return Err(format!("参考音频不存在：{}", ref_path.display()));
    }
    let spec = spec_for_engine(engine_id)
        .ok_or_else(|| format!("{engine_id} 暂未配置运行环境，无法合成"))?;
    if !deps_ready(spec) {
        return Err(format!(
            "「{}」尚未安装完成，请先在设置页安装运行时",
            spec.label
        ));
    }
    // 用实际找到权重的目录（可能是规范位置，也可能是历史落点）
    let (weights_ready, weights_path, _) = crate::assets::detect_weights(engine_id);
    if !weights_ready || !crate::assets::has_onnx_weights(engine_id) {
        return Err("ONNX 权重尚未就绪，请先在「引擎中心」下载对应权重".into());
    }
    let model_dir = weights_path
        .map(PathBuf::from)
        .unwrap_or_else(|| crate::assets::weights_dir(engine_id));

    let out_dir = outputs_dir();
    std::fs::create_dir_all(&out_dir).map_err(|e| format!("创建输出目录失败：{e}"))?;
    let stamp = crate::assets::now_rfc3339().replace([':', '-'], "");
    let out_path = out_dir.join(format!("{engine_id}-{stamp}.wav"));

    // 有入口脚本的环境（源码仓库路线）：python <script> --ref …
    // 否则退回 CLI 入口：<cli> synth --ref …
    let mut cmd = if let Some(script) = entry_script_path(spec) {
        let mut c = Command::new(env_python(spec));
        c.arg(script)
            .arg("--ref")
            .arg(&ref_path)
            .arg("--text")
            .arg(text.trim())
            .arg("--out")
            .arg(&out_path)
            .arg("--model-dir")
            .arg(&model_dir)
            .arg("--lang")
            .arg("zh")
            .arg("--device")
            .arg("auto");
        c
    } else {
        let mut c = Command::new(env_cli(spec));
        c.arg("synth")
            .arg("--ref")
            .arg(&ref_path)
            .arg("--text")
            .arg(text.trim())
            .arg("--out")
            .arg(&out_path)
            .arg("--model-dir")
            .arg(&model_dir)
            .arg("--device")
            .arg("auto")
            .arg("--lang")
            .arg("zh");
        c
    };
    cmd.stdout(Stdio::piped()).stderr(Stdio::piped());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000);
    }

    let started = std::time::Instant::now();
    // 进度事件用克隆副本进阻塞线程，外层保留一份用于最终 Done 事件
    let log_ev = on_event.clone();
    let result = tauri::async_runtime::spawn_blocking(move || -> Result<(u64, PathBuf), String> {
        let mut child = cmd.spawn().map_err(|e| format!("启动合成进程失败：{e}"))?;
        let stdout = child.stdout.take();
        let stderr = child.stderr.take();

        let ev_out = log_ev.clone();
        let h1 = stdout.map(|s| {
            std::thread::spawn(move || {
                use std::io::BufRead;
                for line in std::io::BufReader::new(s).lines().map_while(Result::ok) {
                    let _ = ev_out.send(SynthEvent::Log { line });
                }
            })
        });
        let ev_err = log_ev.clone();
        let h2 = stderr.map(|s| {
            std::thread::spawn(move || {
                use std::io::BufRead;
                for line in std::io::BufReader::new(s).lines().map_while(Result::ok) {
                    let _ = ev_err.send(SynthEvent::Log { line });
                }
            })
        });

        let status = child.wait().map_err(|e| format!("等待合成进程失败：{e}"))?;
        if let Some(h) = h1 {
            let _ = h.join();
        }
        if let Some(h) = h2 {
            let _ = h.join();
        }
        let elapsed = started.elapsed().as_millis() as u64;
        if !status.success() {
            return Err(format!(
                "合成失败（退出码 {:?}），请查看上方日志",
                status.code()
            ));
        }
        Ok((elapsed, out_path))
    })
    .await
    .map_err(|e| format!("合成任务异常：{e}"))??;

    let (elapsed_ms, out) = result;
    let out_path = out.to_string_lossy().to_string();
    let _ = on_event.send(SynthEvent::Done {
        out_path: out_path.clone(),
        elapsed_ms,
    });
    Ok(SynthResult {
        out_path,
        elapsed_ms,
    })
}

// ============================================================
// 读取产物（供前端播放试听）
// ============================================================

/// 读取数据目录内的文件字节。
/// 只允许读取应用数据目录下的文件（防止任意路径读取），供前端把 wav 转 Blob 播放。
pub fn read_data_file(path: &str) -> Result<Vec<u8>, String> {
    let root = crate::assets::app_data_dir();
    let canon_root = root
        .canonicalize()
        .map_err(|e| format!("数据目录不可用：{e}"))?;
    let canon = PathBuf::from(path)
        .canonicalize()
        .map_err(|e| format!("文件不存在或不可读：{e}"))?;
    if !canon.starts_with(&canon_root) {
        return Err("只允许读取应用数据目录内的文件".into());
    }
    std::fs::read(&canon).map_err(|e| format!("读取文件失败：{e}"))
}

// ============================================================
// 单元测试（路径推导与状态语义；真实安装见联网手测）
// ============================================================

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn runtime_paths_live_under_data_dir() {
        let root = crate::assets::app_data_dir();
        assert!(runtimes_root().starts_with(&root));
        assert!(envs_root().starts_with(runtimes_root()));
        assert!(outputs_dir().starts_with(root));
        assert_eq!(uv_exe().file_name().unwrap(), if cfg!(windows) { "uv.exe" } else { "uv" });
        // 每个环境都隔离在 runtimes/envs/<id> 下
        for spec in ENV_SPECS {
            assert!(env_dir(spec).starts_with(envs_root()));
        }
    }

    #[test]
    fn env_specs_support_isolation_and_sharing() {
        // 环境标识唯一 → 目录唯一 → 相同规格的引擎天然共用同一环境
        let mut ids: Vec<&str> = ENV_SPECS.iter().map(|s| s.id).collect();
        ids.sort();
        let total = ids.len();
        ids.dedup();
        assert_eq!(total, ids.len(), "环境标识不能重复（决定目录唯一性）");

        for spec in ENV_SPECS {
            assert!(!spec.id.is_empty() && !spec.label.is_empty());
            assert!(spec.python.starts_with('3'), "Python 版本应形如 3.x");
            assert!(
                !spec.packages.is_empty() || spec.source_repo.is_some(),
                "环境必须声明依赖包或官方源码仓库"
            );
            assert!(!spec.engines.is_empty(), "环境必须声明使用它的引擎");
            if spec.source_repo.is_some() {
                assert!(spec.entry_script.is_some(), "源码仓库路线必须提供入口脚本");
            } else {
                assert!(!spec.cli.is_empty(), "非源码路线必须提供 CLI 入口名");
            }
            for engine in spec.engines {
                assert_eq!(
                    spec_for_engine(engine).map(|s| s.id),
                    Some(spec.id),
                    "同一引擎只能挂一个环境（{engine}）"
                );
            }
        }
    }

    #[test]
    fn status_reports_unwired_engines_honestly() {
        // 尚未接入推理链路的引擎：必须如实报"未就绪 + 没有环境"
        for id in ["gsv", "breeze", "offline"] {
            let s = status(id);
            assert!(!s.ready, "{id} 尚未接入，不应报就绪");
            assert!(s.env_id.is_none(), "{id} 不应有环境标识");
            assert!(!s.note.is_empty(), "{id} 必须给出人话说明");
        }
    }

    #[test]
    fn status_note_is_human_readable() {
        // 不依赖真实安装：只断言状态结构字段自洽、note 非空
        let s = status("index");
        assert!(!s.note.is_empty(), "状态说明不能为空");
        assert_eq!(s.ready, s.uv_ready && s.python_ready && s.venv_ready && s.deps_ready && s.weights_ready);
        assert_eq!(s.env_id.as_deref(), Some("pytorch-tts-py310"));
        assert!(!s.runtime_dir.is_empty());
        assert!(!s.weights_dir.is_empty());
    }

    /// 联网安装验证：真实下载 uv → Python 3.10 → 引擎环境 → onnxruntime。
    /// 会向数据目录写入约 300MB，默认跳过，手动执行：
    /// `cargo test --lib -- --ignored --nocapture`
    #[tokio::test(flavor = "multi_thread", worker_threads = 2)]
    #[ignore = "联网安装测试：需手动执行（会真实下载约 300MB）"]
    async fn installs_runtime_into_data_dir() {
        // 取消标志与事件通道：真实安装流程；把日志打到控制台便于排查
        let ev = Channel::new(|body| {
            if let tauri::ipc::InvokeResponseBody::Json(text) = body {
                println!("[event] {text}");
            }
            Ok(())
        });
        let cancel = Arc::new(AtomicBool::new(false));

        let st = install("index", cancel, ev).await.expect("安装应成功");
        assert!(st.uv_ready, "uv 应已就绪");
        assert!(st.python_ready, "自带 Python 应已就绪");
        assert!(st.venv_ready, "引擎环境应已就绪");
        assert!(st.deps_ready, "推理依赖应已就绪");
        println!("安装完成：{}", st.note);
    }
}
