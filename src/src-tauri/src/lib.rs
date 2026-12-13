//! Tauri 2 应用入口。
//!
//! 当前阶段承载「外壳 + 真实系统探测 + 设置与引擎权重下载」能力：
//! - 窗口控制（最小化/最大化/关闭）与主题同步由前端调用 `@tauri-apps/api/window`；
//! - `hardware` 模块：真实 GPU/CPU/内存/磁盘检测（三级降级，检测不到就诚实返回未知）；
//! - `assets` 模块：引擎安装状态检测、素材目录扫描、音色资产持久化；
//! - `settings` 模块：数据目录与下载镜像的持久化、数据目录迁移；
//! - `download` 模块：从镜像仓库（魔搭/HuggingFace/hf-mirror）流式下载引擎权重；
//! - `packager` 模块：离线语音包组包 / 校验 / 导入（格式层已实证）；
//! - `voice_builder` 模块：编排 Python 引擎，把参考音频变成可组包的 VITS 模型目录。
//!
//! 仍未接入：`device-bridge`（ADB / HTTP 推送到手机）与完整 VITS 微调训练（`finetune`）。

// 模块公开：供集成测试 / 自证示例 / 后续 Rust 内部模块直接调用；
// 下方 `#[tauri::command]` 函数只是这些能力的 IPC 薄封装。
pub mod assets;
pub mod build_log;
pub mod download;
pub mod hardware;
pub mod packager;
pub mod runtime;
pub mod settings;
pub mod voice_builder;

use assets::{EngineStatus, MaterialItem, VoiceAsset};
use download::{DownloadCatalogItem, DownloadControl, DownloadEvent, DownloadTasks};
use hardware::HardwareInfo;
use runtime::{EngineEnvInfo, EngineEnvStatus, RuntimeEvent, RuntimeTasks, SynthEvent, SynthResult};
use settings::{MigrateEvent, Settings};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use tauri::ipc::Channel;

/// 采集完整硬件快照（GPU/CPU/内存/磁盘）。
/// 前端启动时调用一次，之后按需刷新。
#[tauri::command]
async fn get_hardware_info() -> HardwareInfo {
    // 硬件采集会 spawn nvidia-smi / 枚举磁盘，不能占用 Tauri IPC 线程。
    tauri::async_runtime::spawn_blocking(hardware::collect_hardware_info)
        .await
        .unwrap_or_else(|_| hardware::collect_hardware_info())
}

/// 轻量资源占用（CPU 使用率、内存），供状态栏低频轮询。
/// 返回 (cpu_usage_percent, mem_total_mb, mem_used_mb)
#[tauri::command]
fn get_resource_usage() -> (f32, u64, u64) {
    hardware::collect_resource_usage()
}

/// 检测全部 TTS 引擎的安装状态（真实扫描引擎目录与权重目录）。
///
/// **v4.1：改为异步 + 阻塞线程池执行**。
/// 该命令会递归统计每个引擎目录与权重目录的体积（`dir_size_mb`，深度 4），
/// 引擎目录动辄上万文件；此前的同步命令会**占用 Tauri 的 IPC 处理线程**，
/// 期间界面上的其他调用（如资源轮询）会出现可感知的卡顿。
/// 放入 `spawn_blocking` 后主线程不再被文件 IO 阻塞。返回类型不变，前端无感。
#[tauri::command]
async fn get_engine_status() -> Result<Vec<EngineStatus>, String> {
    tauri::async_runtime::spawn_blocking(assets::detect_all_engines)
        .await
        .map_err(|e| format!("引擎状态检测失败：{e}"))
}

/// 扫描素材库目录，返回真实文件清单（含 ffprobe 元数据）。
///
/// **v4.1：改为异步 + 阻塞线程池执行**。
/// 每个素材都要起一个 `ffprobe` 子进程读时长/采样率/声道，是典型的**逐文件外部进程调用**；
/// 素材较多时同步执行会长时间占用 IPC 线程。返回类型不变，前端无感。
#[tauri::command]
async fn scan_materials() -> Result<Vec<MaterialItem>, String> {
    tauri::async_runtime::spawn_blocking(assets::scan_materials)
        .await
        .map_err(|e| format!("素材扫描失败：{e}"))
}

/// 把本地音频/视频文件导入素材库（真实复制落盘），返回最新清单。
/// 复制 + 重新扫描同样含文件 IO 与 ffprobe 子进程，放阻塞线程池。
#[tauri::command]
async fn import_material(src_path: String) -> Result<Vec<MaterialItem>, String> {
    tauri::async_runtime::spawn_blocking(move || assets::import_material(&src_path))
        .await
        .map_err(|e| format!("导入任务执行失败：{e}"))?
}

/// 读取已保存的音色资产（文件不存在则返回空列表，非 mock）。
#[tauri::command]
fn get_voices() -> Vec<VoiceAsset> {
    assets::load_voices()
}

/// 新增/覆盖一个音色资产并落盘，返回最新列表。
#[tauri::command]
fn add_voice(mut voice: VoiceAsset) -> Result<Vec<VoiceAsset>, String> {
    if voice.id.trim().is_empty() {
        return Err("音色 id 不能为空".into());
    }
    if voice.created_at.trim().is_empty() {
        voice.created_at = assets::now_rfc3339();
    }
    assets::add_voice(voice)
}

/// 删除一个音色资产并落盘，返回最新列表。
#[tauri::command]
fn remove_voice(id: String) -> Result<Vec<VoiceAsset>, String> {
    assets::remove_voice(&id)
}

/// 返回应用数据目录（供前端展示"文件都存这里"，也便于用户排查）。
/// 该目录可在设置页更改，默认位于系统桌面下的 MultiTTS-Studio。
#[tauri::command]
fn get_app_data_dir() -> String {
    assets::app_data_dir().to_string_lossy().to_string()
}

/// 设置网络代理（proxyUrl 为空 = 不使用手动代理，转用系统代理）
#[tauri::command]
fn set_proxy(proxy_url: Option<String>, use_system_proxy: bool) -> Result<Settings, String> {
    settings::update_settings(|s| {
        s.proxy_url = proxy_url
            .map(|v| v.trim().to_string())
            .filter(|v| !v.is_empty());
        s.use_system_proxy = use_system_proxy;
    })
}

/// 代理**总开关**：关闭时完全不使用任何代理（不读环境变量/系统代理/不探测端口）
#[tauri::command]
fn set_proxy_enabled(enabled: bool) -> Result<Settings, String> {
    settings::update_settings(|s| s.proxy_enabled = enabled)
}

/// 是否自动探测本机常见代理端口（关闭可避免"意外指向某个监听端口"）
#[tauri::command]
fn set_auto_detect_proxy(enabled: bool) -> Result<Settings, String> {
    settings::update_settings(|s| s.auto_detect_proxy = enabled)
}

/// 当前生效的代理地址（供 UI 确认"到底有没有被代理到"）
#[tauri::command]
fn get_effective_proxy() -> Option<String> {
    settings::resolve_proxy()
}

/// 代理解析详情（含**来源**，用于解释"为什么是这个地址"）
#[tauri::command]
fn get_proxy_resolution() -> settings::ProxyResolution {
    settings::resolve_proxy_detailed()
}

/// 当前镜像的测试目标 URL（「代理」页的"测试连接"默认指向这里 —— 即用户真正要访问的目标源）
#[tauri::command]
fn get_proxy_test_url() -> String {
    download::current_probe_url()
}

/// **真实**测试代理连通性：对指定目标源发起经代理的 HTTP 请求。
/// 返回状态码/耗时/人话结论；连不上时也返回 `Ok`（`ok: false`），便于 UI 展示原因。
#[tauri::command]
async fn test_proxy(test_url: String) -> Result<settings::ProxyTestResult, String> {
    settings::test_proxy(&test_url).await
}

/// 读取应用设置（数据目录、下载镜像、代理）。
#[tauri::command]
fn get_settings() -> Settings {
    settings::settings_snapshot()
}

/// 设置权重下载镜像（modelscope / huggingface / hf-mirror）。
#[tauri::command]
fn set_download_mirror(mirror: String) -> Result<Settings, String> {
    let parsed = settings::DownloadMirror::parse(&mirror)?;
    settings::update_settings(|s| s.download_mirror = parsed)
}

/// 默认数据目录（系统桌面下的 MultiTTS-Studio），供设置页展示"默认位置"。
#[tauri::command]
fn get_default_data_dir() -> String {
    settings::default_data_dir().to_string_lossy().to_string()
}

/// 旧版本数据目录（存在且确有数据时返回），用于提示用户迁移已有数据。
#[tauri::command]
fn get_legacy_data_dir() -> Option<String> {
    settings::legacy_data_dir().map(|p| p.to_string_lossy().to_string())
}

/// 切换数据目录（可选迁移旧数据），迁移过程通过 Channel 推送进度。
/// 返回新设置 + **真实迁移统计**（复制了多少文件/字节，供用户核对）。
#[tauri::command]
async fn set_data_dir(
    new_dir: String,
    migrate: bool,
    on_event: Channel<MigrateEvent>,
) -> Result<DataDirResult, String> {
    // 复制 GB 级数据是阻塞操作，放到阻塞线程池，避免占用异步运行时
    let (settings, report) = tauri::async_runtime::spawn_blocking(move || {
        settings::set_data_dir(&new_dir, migrate, |ev| {
            let _ = on_event.send(ev);
        })
    })
    .await
    .map_err(|e| format!("迁移任务执行失败：{e}"))??;

    // 迁移后再查一次"是否仍需提示旧数据"，把真实结论回给前端
    let legacy_pending = settings::legacy_data_dir().is_some();

    Ok(DataDirResult {
        settings,
        report,
        legacy_pending,
    })
}

/// 数据目录切换的返回：设置快照 + 迁移报告（字段名即前端 TS 字段名）
#[derive(serde::Serialize)]
struct DataDirResult {
    settings: Settings,
    report: settings::MigrateReport,
    /// 迁移后是否仍需提示旧数据（正常迁移成功后应为 false）
    legacy_pending: bool,
}

/// 当前镜像下各引擎的可下载状态（只做本地映射表判定，不联网）。
#[tauri::command]
fn get_download_catalog() -> Vec<DownloadCatalogItem> {
    download::catalog()
}

/// 设置"取消下载时是否保留已下载分片"的默认策略（默认保留，便于续传）。
#[tauri::command]
fn set_keep_partial_downloads(keep: bool) -> Result<Settings, String> {
    settings::update_settings(|s| s.keep_partial_downloads = keep)
}

/// 开关「参考音频自动降噪 + 合成产物后处理」（默认开启）。
///
/// 关闭后试听与语料合成都不再做任何降噪；仅建议用于排查或已自备干净素材。
#[tauri::command]
fn set_denoise_enabled(enabled: bool) -> Result<Settings, String> {
    settings::update_settings(|s| s.denoise_enabled = enabled)
}

/// 开关「音色对齐」（默认开启）：候选择优 + 零相位限幅包络 EQ。
#[tauri::command]
fn set_timbre_match_enabled(enabled: bool) -> Result<Settings, String> {
    settings::update_settings(|s| s.timbre_match_enabled = enabled)
}

/// 下载某引擎的模型权重到 `数据目录/models/<engine_id>/`（带进度、可取消）。
///
/// 采用分片并发 + 分片独立落盘，中断后再次下载会复用已完成分片。
#[tauri::command]
async fn download_engine_weights(
    engine_id: String,
    task_id: String,
    on_event: Channel<DownloadEvent>,
    tasks: tauri::State<'_, DownloadTasks>,
) -> Result<(), String> {
    // 取消策略的默认值来自设置（取消时用户还可以在弹窗里临时改）
    let keep_partial = settings::settings_snapshot().keep_partial_downloads;
    let control = Arc::new(DownloadControl::new(keep_partial));
    {
        let mut map = tasks
            .0
            .lock()
            .map_err(|_| "下载任务表已损坏".to_string())?;
        map.insert(task_id.clone(), control.clone());
    }

    let result = download::download_weights(&engine_id, control, on_event).await;

    // 任务结束（无论成败）都要摘掉任务项，避免任务表泄漏
    if let Ok(mut map) = tasks.0.lock() {
        map.remove(&task_id);
    }
    result
}

/// 取消进行中的下载任务。
/// `keep_partial` 决定是否保留已下载分片（None = 沿用设置里的默认策略）。
#[tauri::command]
fn cancel_engine_download(
    task_id: String,
    keep_partial: Option<bool>,
    tasks: tauri::State<'_, DownloadTasks>,
) -> Result<(), String> {
    let map = tasks
        .0
        .lock()
        .map_err(|_| "下载任务表已损坏".to_string())?;
    match map.get(&task_id) {
        Some(control) => {
            control.cancel(keep_partial);
            Ok(())
        }
        None => Err("没有找到该下载任务（可能已结束）".into()),
    }
}

/// 只补齐「melo 微调训练权重」checkpoint.pth + config.json（约 208MB）到 `models/melo-train/`。
///
/// `offline` 整仓下载已自带该文件；此命令用于历史/手工/分次安装后**单独补拉**，
/// 避免为了一个文件重下 1.8GB 整仓。进度事件与普通下载同构（复用 DownloadEvent）。
#[tauri::command]
async fn fetch_offline_training_weight(
    task_id: String,
    on_event: Channel<DownloadEvent>,
    tasks: tauri::State<'_, DownloadTasks>,
) -> Result<(), String> {
    let keep_partial = settings::settings_snapshot().keep_partial_downloads;
    let control = Arc::new(DownloadControl::new(keep_partial));
    {
        let mut map = tasks
            .0
            .lock()
            .map_err(|_| "下载任务表已损坏".to_string())?;
        map.insert(task_id.clone(), control.clone());
    }

    let result = download::download_offline_training_weight(control, on_event).await;

    if let Ok(mut map) = tasks.0.lock() {
        map.remove(&task_id);
    }
    result
}

/// 查询某引擎的运行环境状态（uv / Python / 环境 / 依赖 / 权重，全部真实文件检测）。
#[tauri::command]
fn get_engine_env_status(engine_id: String) -> EngineEnvStatus {
    runtime::status(&engine_id)
}

/// GPU 推理加速引导（ONNX Runtime · CUDA 13）：版本、驱动实测、下载链接、安装步骤。
#[tauri::command]
fn gpu_accel_guide() -> runtime::GpuAccelGuide {
    runtime::gpu_accel_guide()
}

/// 列出全部引擎环境（隔离与共用情况、占用空间）。
#[tauri::command]
fn list_engine_envs() -> Vec<EngineEnvInfo> {
    runtime::list_envs()
}

/// 删除某个引擎环境目录（释放空间；相同依赖的引擎共用同一环境，删除会影响所有使用者）。
#[tauri::command]
fn remove_engine_env(env_id: String) -> Result<(), String> {
    runtime::remove_env(&env_id)
}

/// 清理不再属于任何环境规格的孤儿运行时目录（退役路线遗留的环境/源码，
/// 如旧 ONNX 路线的 800MB 环境 —— 它们在环境清单 UI 里不可见也不可删）。
/// 返回被清理的目录列表，供 UI 说明释放了什么。
#[tauri::command]
fn cleanup_runtime_envs() -> Vec<String> {
    runtime::cleanup_orphan_envs()
}

/// torch 轮子导入推荐：按设备硬件评估该导入 CPU 还是 GPU（CUDA/MPS）构建，
/// 给出所需轮子与镜像/官方下载地址（"第三方渠道下载一次、多台设备导入"）。
#[tauri::command]
fn torch_import_recommendation() -> runtime::TorchImportRecommendation {
    runtime::torch_import_recommendation()
}

/// 导入第三方渠道下载的 torch 轮子（校验名称/平台/构建变体与 zip 结构 →
/// 复制进缓存目录 → 登记清单）；所需轮子齐备后，安装流程跳过对应下载。
/// 进度经 Channel 实时回传（正在校验/复制哪个轮子、复制到多少字节）。
#[tauri::command]
async fn import_torch_wheels(
    files: Vec<String>,
    on_event: Channel<runtime::TorchImportEvent>,
) -> Result<runtime::TorchImportOutcome, String> {
    tauri::async_runtime::spawn_blocking(move || runtime::import_torch_wheels(&files, &on_event))
        .await
        .map_err(|e| format!("导入任务异常：{e}"))?
}

/// 用系统默认浏览器打开外部链接。
///
/// Tauri 的 webview **不会响应 `target="_blank"`**（点击无反应、也不报错），
/// 外链必须显式交给系统打开。仅放行 http/https —— 本命令等价于"执行一个
/// 带 URL 参数的系统调用"，放行任意字符串等于开放任意协议处理器。
#[tauri::command]
fn open_external_url(url: String) -> Result<(), String> {
    if !(url.starts_with("https://") || url.starts_with("http://")) {
        return Err(format!("仅允许打开 http(s) 链接：{url}"));
    }
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        // `start` 的第一个引号参数是窗口标题占位；URL 放在第二个参数里，
        // 避免 `&` 等字符被 cmd 二次解析
        std::process::Command::new("cmd")
            .args(["/c", "start", "", &url])
            .creation_flags(0x0800_0000) // CREATE_NO_WINDOW：不闪黑框
            .spawn()
            .map_err(|e| format!("打开浏览器失败：{e}"))?;
        Ok(())
    }
    #[cfg(target_os = "macos")]
    {
        std::process::Command::new("open")
            .arg(&url)
            .spawn()
            .map_err(|e| format!("打开浏览器失败：{e}"))?;
        Ok(())
    }
    #[cfg(target_os = "linux")]
    {
        std::process::Command::new("xdg-open")
            .arg(&url)
            .spawn()
            .map_err(|e| format!("打开浏览器失败：{e}"))?;
        Ok(())
    }
}

/// 安装某引擎所需的运行环境：下载 uv → Python → 环境 → 推理依赖。
/// 依赖集合相同的引擎会复用同一个环境，已有包缓存不会重复下载。
#[tauri::command]
async fn install_engine_env(
    engine_id: String,
    on_event: Channel<RuntimeEvent>,
    tasks: tauri::State<'_, RuntimeTasks>,
) -> Result<EngineEnvStatus, String> {
    let cancel = Arc::new(AtomicBool::new(false));
    {
        let mut slot = tasks
            .0
            .lock()
            .map_err(|_| "运行时任务表已损坏".to_string())?;
        if slot.is_some() {
            return Err("已有运行时安装任务正在进行中".into());
        }
        *slot = Some(cancel.clone());
    }

    let result = runtime::install(&engine_id, cancel, on_event).await;

    if let Ok(mut slot) = tasks.0.lock() {
        *slot = None;
    }
    result
}

/// 取消正在进行的运行时安装（会终止子进程）。
#[tauri::command]
fn cancel_engine_env_install(tasks: tauri::State<'_, RuntimeTasks>) -> Result<(), String> {
    let slot = tasks
        .0
        .lock()
        .map_err(|_| "运行时任务表已损坏".to_string())?;
    match slot.as_ref() {
        Some(flag) => {
            flag.store(true, Ordering::Relaxed);
            Ok(())
        }
        None => Err("当前没有进行中的安装任务".into()),
    }
}

/// 用某引擎的本地环境合成语音（真实子进程调用；环境或权重缺失时给出人话错误）。
#[tauri::command]
async fn synthesize_tts(
    engine_id: String,
    ref_audio: String,
    text: String,
    on_event: Channel<SynthEvent>,
) -> Result<SynthResult, String> {
    runtime::synthesize(&engine_id, ref_audio, text, on_event).await
}

/// 取消正在进行的合成试听（终止子进程；事件流以"已取消"错误收尾）。
/// IndexTTS 单句推理没有百分比进度，长等待必须能中断。
#[tauri::command]
fn cancel_synth_tts() {
    runtime::cancel_synth();
}

/// 从素材库移除一个素材（真实删除文件，供向导"移除"与素材库页共用）。
#[tauri::command]
async fn remove_material(id: String) -> Result<Vec<MaterialItem>, String> {
    // 含文件删除与重新扫描（含逐文件 ffprobe），放阻塞线程池
    tokio::task::spawn_blocking(move || assets::remove_material(&id))
        .await
        .map_err(|e| format!("移除任务异常：{e}"))?
}

/// 读取数据目录内的文件字节（供前端播放合成产物；仅允许数据目录内）。
#[tauri::command]
fn read_data_file_bytes(path: String) -> Result<Vec<u8>, String> {
    runtime::read_data_file(&path)
}

// ============================================================
// 离线包组包 / 导入（格式依据见 docs/深度逆向报告；计划见 docs/开发文档）
// ============================================================

/// 打包任务表（用于取消正在进行的打包；结构与 `DownloadTasks` 同构）
#[derive(Default)]
pub struct PackTasks(pub std::sync::Mutex<std::collections::HashMap<String, Arc<AtomicBool>>>);

/// 把离线包目录打包成可导入手机的 zip（流式压缩 + 字节进度）。
///
/// 返回产出 zip 的绝对路径。打包前后都会跑校验器 ——
/// 不合格的输入在打包前就被拦住，产出物也会自检，保证"交到用户手里一定能导入"。
#[tauri::command]
async fn pack_offline_package(
    request: packager::PackRequest,
    task_id: String,
    tasks: tauri::State<'_, PackTasks>,
    on_event: Channel<packager::PackEvent>,
) -> Result<String, String> {
    // 登记取消标志（同 task_id 覆盖旧值，避免残留）
    let cancel = Arc::new(AtomicBool::new(false));
    {
        let mut map = tasks
            .0
            .lock()
            .map_err(|_| "打包任务表已中毒".to_string())?;
        map.insert(task_id.clone(), Arc::clone(&cancel));
    }

    let result = tokio::task::spawn_blocking(move || {
        packager::pack_offline_package(&request, &cancel, &on_event)
    })
    .await
    .map_err(|e| format!("打包任务异常：{e}"))?;

    // 无论成败都摘掉登记项
    if let Ok(mut map) = tasks.0.lock() {
        map.remove(&task_id);
    }
    result
}

/// 取消正在进行的打包
#[tauri::command]
fn cancel_offline_pack(
    task_id: String,
    tasks: tauri::State<'_, PackTasks>,
) -> Result<bool, String> {
    let map = tasks.0.lock().map_err(|_| "打包任务表已中毒".to_string())?;
    match map.get(&task_id) {
        Some(flag) => {
            flag.store(true, Ordering::Relaxed);
            Ok(true)
        }
        None => Ok(false),
    }
}

/// 导入已有离线包（zip 或含 config.yaml 的目录），返回音色清单与校验报告。
///
/// 对应文档 §0 的进阶入口「导入现成音色」：拿到别人分享的包后
/// 走"改名换头像 → 重新打包"的轻流程。
#[tauri::command]
async fn import_offline_package(input: String) -> Result<packager::ImportReport, String> {
    tokio::task::spawn_blocking(move || packager::import_offline_package(&input))
        .await
        .map_err(|e| format!("导入任务异常：{e}"))?
}

/// 校验一个离线包（zip 或目录），只读不写 —— 供 UI 在导出前预检。
///
/// 目录入参**自动识别形态**：有 config.yaml = 离线包根目录（包级规则）；
/// 没有 = 转译输出目录（模型目录规则）—— 转译目录本来就没有 config.yaml
/// （打包时才生成），按包级规则校验会产出"缺少 config.yaml"的误报
/// （2026-11-07 用户实测）。
#[tauri::command]
async fn validate_offline_package(
    input: String,
    engine_code: String,
) -> Result<packager::ValidationReport, String> {
    tokio::task::spawn_blocking(move || {
        let p = std::path::PathBuf::from(&input);
        if p.is_file() {
            packager::validate_package_zip(&p)
        } else if p.join("config.yaml").is_file() {
            Ok(packager::validate_package_dir(&p, &engine_code))
        } else {
            Ok(packager::validate_model_dir(&p))
        }
    })
    .await
    .map_err(|e| format!("校验任务异常：{e}"))?
}

/// 读取当前使用的 sherpa 引擎代号（config.yaml 顶层键）。
///
/// **待 PoC-0 确认项**：该字符串受 MultiTTS 侧 oxorany 混淆保护，静态不可还原。
/// 这里返回默认候选值，UI 应如实标注"待真机确认"，并允许用户覆盖。
#[tauri::command]
fn get_sherpa_engine_code() -> String {
    packager::ENGINE_CODE_SHERPA_DEFAULT.to_string()
}

/// 运行时诊断信息（供「设置 → 诊断 → 拖放诊断」判定环境性故障）。
///
/// ## 为什么需要它
///
/// Windows 上"拖拽显示 🚫"有一类成因**在应用外部**：
/// 应用以**管理员**运行而资源管理器是普通权限时，Windows 的 UIPI
/// （用户界面特权隔离）会**直接阻断**跨权限拖放 —— 表现为拖到窗口上显示 🚫，
/// 且 **DOM 层与 Tauri 原生层都收不到任何事件**。
/// 这种情况代码无法绕过（系统安全设计），只能如实告知用户改用按钮或降权重启。
///
/// 故探针需拿到"本进程是否提权"，才能区分
/// 「系统拦截」与「代码没接上」这两种完全不同的故障。
#[derive(Debug, Clone, serde::Serialize)]
pub struct RuntimeDiagnostics {
    /// 是否以管理员（提升）权限运行
    pub elevated: bool,
    /// 操作系统标识
    pub os: String,
    /// 应用数据目录
    pub app_data_dir: String,
}

/// 采集运行时诊断信息（只读，无副作用）
#[tauri::command]
fn get_runtime_diagnostics() -> RuntimeDiagnostics {
    RuntimeDiagnostics {
        elevated: is_elevated(),
        os: std::env::consts::OS.to_string(),
        app_data_dir: assets::app_data_dir().to_string_lossy().to_string(),
    }
}

/// 判断当前进程是否以管理员权限运行。
///
/// 实现：尝试打开需要管理员权限才能访问的设备（`\\.\PHYSICALDRIVE0`）。
/// 能打开 = 有管理员权限；被拒（错误码 5 = ACCESS_DENIED）= 普通权限。
/// 这样判断无需引入额外 crate。
#[cfg(windows)]
fn is_elevated() -> bool {
    use std::fs::OpenOptions;
    // 物理磁盘设备需要管理员权限；普通权限会得到 ACCESS_DENIED
    OpenOptions::new()
        .read(true)
        .open(r"\\.\PHYSICALDRIVE0")
        .is_ok()
}

#[cfg(not(windows))]
fn is_elevated() -> bool {
    // 非 Windows 平台无 UIPI 机制，拖放不受权限影响
    false
}

/// 关闭 WebView2 的「浏览器默认行为」：自带右键菜单与浏览器快捷键（刷新等）。
///
/// WebView2 本质是一个浏览器：不处理时右键会弹出含「刷新 / 检查」的菜单，
/// F5、Ctrl+R、Ctrl+Shift+R 会**直接重载页面** —— 对需要保持页面状态的桌面应用，
/// 这等于绕过应用逻辑把用户未提交的编辑清空。这类动作由 WebView2 原生层处理，
/// 页面的 `preventDefault` 拦不住，只能在宿主侧通过 `ICoreWebView2Settings` 关闭：
/// - `AreDefaultContextMenusEnabled = false`：禁用默认右键菜单；
/// - `AreBrowserAcceleratorKeysEnabled = false`（Settings3）：禁用 F5/Ctrl+R/Ctrl+F/F12 等
///   浏览器快捷键，Ctrl+C/V/A 等通用编辑快捷键不受影响。
#[cfg(windows)]
fn disable_webview2_browser_behaviors<R: tauri::Runtime>(
    window: &tauri::WebviewWindow<R>,
) -> tauri::Result<()> {
    use webview2_com::Microsoft::Web::WebView2::Win32::ICoreWebView2Settings3;
    use windows_core::Interface;

    window.with_webview(|webview| unsafe {
        // 创建流程中拿到 controller 后立即设置；任何一步失败都不影响应用启动
        let Ok(core) = webview.controller().CoreWebView2() else {
            return;
        };
        let Ok(settings) = core.Settings() else {
            return;
        };
        let _ = settings.SetAreDefaultContextMenusEnabled(false);
        // 该开关在 Settings3 上（WebView2 88+ 均支持），cast 失败则静默跳过
        if let Ok(settings3) = settings.cast::<ICoreWebView2Settings3>() {
            let _ = settings3.SetAreBrowserAcceleratorKeysEnabled(false);
        }
    })
}

/// 跨平台兜底脚本：拦截自带右键菜单与刷新快捷键。
///
/// - Windows (WebView2)：F5 / Ctrl+R 是**浏览器加速键**，由原生层处理、JS 拦不住，
///   已通过 [`disable_webview2_browser_behaviors`] 从宿主侧关闭；本脚本在此只是兜底。
/// - macOS (WKWebView) / Linux (WebKitGTK)：没有浏览器加速键，但右键会弹出系统菜单
///   （Linux 上带「Reload / Inspect Element」），两者都尊重 `contextmenu` 的
///   `preventDefault`，页面侧拦掉即可；macOS 用 `Cmd` 代替 `Ctrl`。
///
/// 在页面加载完成时注入（当前为单页应用，实际只在启动时执行一次）。
const BROWSER_BEHAVIOR_GUARD_JS: &str = r#"
(() => {
  if (window.__multittsBrowserGuardInstalled) return;
  window.__multittsBrowserGuardInstalled = true;

  // 自带右键菜单（含「刷新 / 检查元素」）
  document.addEventListener('contextmenu', (event) => event.preventDefault(), true);

  // 刷新快捷键：F5、Ctrl+R、Cmd+R（含 Ctrl+Shift+R / Cmd+Shift+R 变体）
  document.addEventListener('keydown', (event) => {
    const refreshCombo =
      (event.ctrlKey || event.metaKey) && (event.key === 'r' || event.key === 'R');
    if (event.key === 'F5' || refreshCombo) {
      event.preventDefault();
    }
  }, true);
})();
"#;

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .manage(DownloadTasks::default())
        .manage(RuntimeTasks::default())
        .manage(PackTasks::default())
        .manage(voice_builder::VoiceBuildTasks::default())
        // 页面加载完成后注入跨平台兜底脚本（右键菜单 / F5 / Ctrl+R / Cmd+R）；
        // Windows 的浏览器加速键 JS 拦不住，另由 setup 中的原生设置关闭
        .on_page_load(|webview, payload| {
            if matches!(payload.event(), tauri::webview::PageLoadEvent::Finished) {
                let _ = webview.eval(BROWSER_BEHAVIOR_GUARD_JS);
            }
        })
        .setup(|app| {
            // 启动即清理退役路线的孤儿运行时目录（如旧 ONNX 环境的 800MB 遗留）——
            // 它们在环境清单 UI 里不可见也不可删，不依赖用户点「安装」在这里兜底回收。
            let cleaned = runtime::cleanup_orphan_envs();
            if !cleaned.is_empty() {
                println!("[cleanup] 已清理孤儿运行时目录：{}", cleaned.join("、"));
            }

            // 禁用 WebView2 自带的右键菜单与刷新快捷键（F5 / Ctrl+R 等）
            #[cfg(windows)]
            {
                use tauri::Manager;
                if let Some(window) = app.get_webview_window("main") {
                    if let Err(err) = disable_webview2_browser_behaviors(&window) {
                        eprintln!("[webview] 禁用默认右键菜单/浏览器快捷键失败：{err}");
                    }
                }
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_hardware_info,
            get_resource_usage,
            get_engine_status,
            scan_materials,
            import_material,
            remove_material,
            get_voices,
            add_voice,
            remove_voice,
            get_app_data_dir,
            get_settings,
            set_proxy,
            set_proxy_enabled,
            set_auto_detect_proxy,
            get_effective_proxy,
            get_proxy_resolution,
            get_proxy_test_url,
            test_proxy,
            set_download_mirror,
            get_default_data_dir,
            get_legacy_data_dir,
            set_data_dir,
            get_download_catalog,
            set_keep_partial_downloads,
            set_denoise_enabled,
            set_timbre_match_enabled,
            download_engine_weights,
            cancel_engine_download,
            fetch_offline_training_weight,
            get_engine_env_status,
            gpu_accel_guide,
            list_engine_envs,
            remove_engine_env,
            cleanup_runtime_envs,
            torch_import_recommendation,
            import_torch_wheels,
            open_external_url,
            install_engine_env,
            cancel_engine_env_install,
            synthesize_tts,
            cancel_synth_tts,
            read_data_file_bytes,
            pack_offline_package,
            cancel_offline_pack,
            import_offline_package,
            validate_offline_package,
            get_sherpa_engine_code,
            get_runtime_diagnostics,
            voice_builder::probe_voice_engine,
            voice_builder::list_voice_sources,
            voice_builder::build_voice_model,
            voice_builder::cancel_voice_build,
            voice_builder::synth_voice_preview,
            build_log::list_build_logs,
            build_log::read_build_log,
            build_log::build_log_dir,
            build_log::clear_build_logs,
        ])
        .run(tauri::generate_context!())
        .expect("启动 MultiTTS Studio 失败");
}
