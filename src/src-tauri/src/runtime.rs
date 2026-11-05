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

/// Python 版本（index-tts-2.5-onnx 要求 >=3.10）
const PYTHON_VERSION: &str = "3.10";
/// ONNX 推理包（官方 ONNX 发行版）
const TTS_PACKAGE: &str = "index-tts-2.5-onnx";
/// 默认用 CPU 版 onnxruntime（无需 CUDA，装完即可跑；GPU 版需 CUDA 12）
const ORT_PACKAGE: &str = "onnxruntime";
/// PyPI 国内镜像（uv 两个环境变量都设，兼容新旧版本）
const PYPI_MIRROR: &str = "https://pypi.tuna.tsinghua.edu.cn/simple";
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

/// Index 引擎的虚拟环境目录
pub fn index_env_dir() -> PathBuf {
    runtimes_root().join("index")
}

/// 虚拟环境里的 python 解释器
fn index_python() -> PathBuf {
    if cfg!(windows) {
        index_env_dir().join("Scripts").join("python.exe")
    } else {
        index_env_dir().join("bin").join("python")
    }
}

/// 虚拟环境里的 CLI 入口（pip 安装 index-tts-2.5-onnx 后生成）
fn index_cli() -> PathBuf {
    if cfg!(windows) {
        index_env_dir().join("Scripts").join("index-tts-2.5-onnx.exe")
    } else {
        index_env_dir().join("bin").join("index-tts-2.5-onnx")
    }
}

/// 合成产物目录：`数据目录/outputs`
pub fn outputs_dir() -> PathBuf {
    crate::assets::app_data_dir().join("outputs")
}

// ============================================================
// 对外结构（供 IPC / 前端）
// ============================================================

/// Index 运行时状态（全部来自真实文件检测）
#[derive(Debug, Clone, Serialize)]
pub struct IndexRuntimeStatus {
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
    /// ONNX 权重是否已下载（复用 assets 的权重检测）
    pub weights_ready: bool,
    /// 运行时目录（展示给用户，便于排查）
    pub runtime_dir: String,
    /// 权重目录
    pub weights_dir: String,
    /// 人话状态说明
    pub note: String,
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
fn venv_ready() -> bool {
    index_python().is_file()
}

/// 推理依赖是否已装（CLI 入口存在即视为就绪）
fn deps_ready() -> bool {
    index_cli().is_file()
}

/// 组装运行时状态（纯文件检测，不联网）
pub fn status() -> IndexRuntimeStatus {
    let uv = uv_ready();
    let py = python_ready();
    let venv = venv_ready();
    let deps = deps_ready();
    let (weights_marked, weights_path, _) = crate::assets::detect_weights("index");
    // ONNX 推理包需要的是 ONNX 图；只有完成标记而目录里没有 .onnx 视为不可用
    let onnx_present = crate::assets::has_onnx_weights("index");
    let weights = weights_marked && onnx_present;
    let weights_dir = crate::assets::weights_dir("index");

    let note = if !uv {
        "尚未安装运行时（需要先下载 uv 组件，约 15MB）".to_string()
    } else if !py {
        "已装 uv，尚未下载自带的 Python 3.10 环境".to_string()
    } else if !venv {
        "Python 已就绪，尚未创建 Index 引擎环境".to_string()
    } else if !deps {
        "引擎环境已建，尚未安装推理依赖（onnxruntime 等）".to_string()
    } else if !weights_marked {
        "运行时就绪；还缺模型权重（到「引擎中心」下载 IndexTTS-2.5 ONNX 权重）".to_string()
    } else if !onnx_present {
        "运行时就绪；但权重目录里没有 ONNX 图（可能是旧的 PyTorch 权重），请在「引擎中心」重新下载 ONNX 权重"
            .to_string()
    } else {
        "Index 引擎已就绪，可以开始合成试听".to_string()
    };

    IndexRuntimeStatus {
        ready: uv && py && venv && deps && weights,
        uv_ready: uv,
        python_ready: py,
        venv_ready: venv,
        deps_ready: deps,
        weights_ready: weights,
        runtime_dir: runtimes_root().to_string_lossy().to_string(),
        weights_dir: weights_path.unwrap_or_else(|| weights_dir.to_string_lossy().to_string()),
        note,
    }
}

// ============================================================
// uv 下载与解压
// ============================================================

/// 下载 uv 压缩包（带字节进度；直连失败自动走 gh-proxy 代理）
async fn download_uv(cancel: &AtomicBool, on_event: &Channel<RuntimeEvent>) -> Result<PathBuf, String> {
    let client = reqwest::Client::builder()
        .user_agent("MultiTTS-Studio/0.1 (Tauri desktop)")
        .connect_timeout(std::time::Duration::from_secs(30))
        .build()
        .map_err(|e| format!("初始化下载客户端失败：{e}"))?;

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

/// 给 uv 命令注入隔离环境变量（Python/缓存放进数据目录，走国内 PyPI 镜像）
fn apply_uv_env(cmd: &mut Command) {
    cmd.env("UV_PYTHON_INSTALL_DIR", python_dir());
    cmd.env("UV_CACHE_DIR", uv_cache_dir());
    cmd.env("UV_DEFAULT_INDEX", PYPI_MIRROR);
    cmd.env("UV_INDEX_URL", PYPI_MIRROR);
    cmd.env("UV_HTTP_TIMEOUT", "120");
    // Windows 上避免硬链接跨盘失败
    cmd.env("UV_LINK_MODE", "copy");
    // 非交互，避免任何提示卡住安装
    cmd.env("UV_NO_PROGRESS", "1");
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

/// 安装完整环境：uv → Python 3.10 → 引擎 venv → 推理依赖（阻塞流程）
fn setup_env(cancel: &AtomicBool, on_event: &Channel<RuntimeEvent>) -> Result<(), String> {
    if !python_ready() {
        let _ = on_event.send(RuntimeEvent::Stage {
            stage: "python".into(),
            message: format!("正在下载自带的 Python {PYTHON_VERSION} 环境…"),
        });
        run_uv(&["python", "install", PYTHON_VERSION], cancel, on_event)?;
    }

    if !venv_ready() {
        let _ = on_event.send(RuntimeEvent::Stage {
            stage: "venv".into(),
            message: "正在创建 Index 引擎虚拟环境…".into(),
        });
        let env_dir = index_env_dir();
        let env_arg = env_dir.to_string_lossy().to_string();
        run_uv(
            &["venv", "--python", PYTHON_VERSION, &env_arg],
            cancel,
            on_event,
        )?;
    }

    if !deps_ready() {
        let _ = on_event.send(RuntimeEvent::Stage {
            stage: "deps".into(),
            message: format!("正在安装推理依赖（{TTS_PACKAGE} + {ORT_PACKAGE}），约数百 MB…"),
        });
        let python_arg = index_python().to_string_lossy().to_string();
        run_uv(
            &[
                "pip",
                "install",
                "--python",
                &python_arg,
                TTS_PACKAGE,
                ORT_PACKAGE,
            ],
            cancel,
            on_event,
        )?;
    }

    Ok(())
}

/// 安装入口（异步：先下载 uv，再把阻塞安装放到阻塞线程池）
pub async fn install(
    cancel: Arc<AtomicBool>,
    on_event: Channel<RuntimeEvent>,
) -> Result<IndexRuntimeStatus, String> {
    let result = async {
        if !uv_ready() {
            let zip_path = download_uv(&cancel, &on_event).await?;
            let _ = on_event.send(RuntimeEvent::Stage {
                stage: "extract".into(),
                message: "正在解压 uv 组件…".into(),
            });
            extract_uv(&zip_path)?;
        }

        let ctl = cancel.clone();
        let ev = on_event.clone();
        tauri::async_runtime::spawn_blocking(move || setup_env(&ctl, &ev))
            .await
            .map_err(|e| format!("安装任务异常：{e}"))??;
        Ok::<(), String>(())
    }
    .await;

    match result {
        Ok(()) => {
            let status = status();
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

/// 用 Index 引擎合成一段语音（真实子进程调用，输出到 `数据目录/outputs/`）
pub async fn synthesize(
    ref_audio: String,
    text: String,
    on_event: Channel<SynthEvent>,
) -> Result<SynthResult, String> {
    if text.trim().is_empty() {
        return Err("合成文本不能为空".into());
    }
    let ref_path = PathBuf::from(ref_audio.trim());
    if !ref_path.is_file() {
        return Err(format!("参考音频不存在：{}", ref_path.display()));
    }
    if !deps_ready() {
        return Err("Index 引擎环境尚未安装完成，请先在设置页安装运行时".into());
    }
    if !crate::assets::detect_weights("index").0 || !crate::assets::has_onnx_weights("index") {
        return Err(
            "Index 的 ONNX 权重尚未就绪，请先在「引擎中心」下载 IndexTTS-2.5 ONNX 权重".into(),
        );
    }

    let out_dir = outputs_dir();
    std::fs::create_dir_all(&out_dir).map_err(|e| format!("创建输出目录失败：{e}"))?;
    let stamp = crate::assets::now_rfc3339().replace([':', '-'], "");
    let out_path = out_dir.join(format!("tts-{stamp}.wav"));

    let cli = index_cli();
    let mut cmd = if cli.is_file() {
        Command::new(cli)
    } else {
        // 回退：用 venv 的 python 调模块（CLI 入口缺失时）
        let mut c = Command::new(index_python());
        c.arg("-m").arg("index_tts_2_5_onnx");
        c
    };
    cmd.arg("synth")
        .arg("--ref")
        .arg(&ref_path)
        .arg("--text")
        .arg(text.trim())
        .arg("--out")
        .arg(&out_path)
        .arg("--model-dir")
        .arg(crate::assets::weights_dir("index"))
        .arg("--device")
        .arg("auto")
        .arg("--lang")
        .arg("zh");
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
        assert!(index_env_dir().starts_with(runtimes_root()));
        assert!(outputs_dir().starts_with(root));
        assert_eq!(uv_exe().file_name().unwrap(), if cfg!(windows) { "uv.exe" } else { "uv" });
    }

    #[test]
    fn status_note_is_human_readable() {
        // 不依赖真实安装：只断言状态结构字段自洽、note 非空
        let s = status();
        assert!(!s.note.is_empty(), "状态说明不能为空");
        assert_eq!(s.ready, s.uv_ready && s.python_ready && s.venv_ready && s.deps_ready && s.weights_ready);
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

        let st = install(cancel, ev).await.expect("安装应成功");
        assert!(st.uv_ready, "uv 应已就绪");
        assert!(st.python_ready, "自带 Python 应已就绪");
        assert!(st.venv_ready, "引擎环境应已就绪");
        assert!(st.deps_ready, "推理依赖应已就绪");
        println!("安装完成：{}", st.note);
    }
}
