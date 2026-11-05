//! 应用设置：数据目录与下载镜像的持久化、默认目录解析与数据迁移。
//!
//! 设计要点：
//! 1. **配置文件独立于数据目录**——`settings.json` 落在系统「配置目录」下，
//!    否则"数据目录配置存在数据目录里"会形成循环依赖（改目录后找不到配置）。
//! 2. **不做假**：读写失败一律降级为默认值并打印原因，绝不 panic
//!    （`examples/`、集成测试会直接调用本模块）。
//! 3. 数据目录默认落在**系统桌面**下的 `MultiTTS-Studio` 文件夹，跨平台且
//!    能正确处理 Windows 桌面被 OneDrive 重定向的情况（走 Known Folder API）。

use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};
use std::sync::{OnceLock, RwLock};

/// 应用目录名（数据目录与配置目录共用）
const APP_DIR_NAME: &str = "MultiTTS-Studio";

// ============================================================
// 设置模型
// ============================================================

/// 权重下载镜像（三选一）
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum DownloadMirror {
    /// 魔搭社区（默认，国内直连）
    Modelscope,
    /// HuggingFace 官方源
    Huggingface,
    /// HuggingFace 国内镜像 hf-mirror
    HfMirror,
}

impl Default for DownloadMirror {
    fn default() -> Self {
        DownloadMirror::Modelscope
    }
}

impl DownloadMirror {
    /// 解析前端的镜像标识（kebab-case），非法值给出可读错误
    pub fn parse(s: &str) -> Result<Self, String> {
        match s.trim() {
            "modelscope" => Ok(DownloadMirror::Modelscope),
            "huggingface" => Ok(DownloadMirror::Huggingface),
            "hf-mirror" => Ok(DownloadMirror::HfMirror),
            other => Err(format!("未知的下载镜像：{other}")),
        }
    }

    /// 序列化用的标识（与 serde 输出一致）
    pub fn as_str(&self) -> &'static str {
        match self {
            DownloadMirror::Modelscope => "modelscope",
            DownloadMirror::Huggingface => "huggingface",
            DownloadMirror::HfMirror => "hf-mirror",
        }
    }
}

/// 应用设置（字段名即前端 TS 字段名，勿改）
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Settings {
    /// 用户自定义数据目录；None = 使用默认（桌面/MultiTTS-Studio）
    #[serde(default)]
    pub data_dir: Option<String>,
    /// 权重下载镜像
    #[serde(default)]
    pub download_mirror: DownloadMirror,
    /// 取消/中断下载时是否保留已下载分片（默认保留，便于下次续传）
    #[serde(default = "default_keep_partial")]
    pub keep_partial_downloads: bool,
    /// 是否自动使用系统代理（环境变量 → Windows Internet 设置）
    #[serde(default = "default_keep_partial")]
    pub use_system_proxy: bool,
    /// 手动代理地址（如 `http://127.0.0.1:7890`）；填写后优先于系统代理
    #[serde(default)]
    pub proxy_url: Option<String>,
}

/// 分片保留策略的默认值（缺字段的旧配置也按"保留"处理）
fn default_keep_partial() -> bool {
    true
}

impl Default for Settings {
    fn default() -> Self {
        Settings {
            data_dir: None,
            download_mirror: DownloadMirror::default(),
            keep_partial_downloads: default_keep_partial(),
            use_system_proxy: true,
            proxy_url: None,
        }
    }
}

// ============================================================
// 代理解析（让"开了代理"真的生效）
// ============================================================

/// 解析当前生效的代理地址，优先级：
/// 1. 手动填写的代理（最高）
/// 2. 环境变量 `HTTP(S)_PROXY` / `ALL_PROXY`
/// 3. 系统代理设置（受"自动使用系统代理"开关控制）
/// 4. **本机常见代理端口探测**（不受开关影响——多数代理软件并不打开系统代理开关，
///    只是在本机监听端口；若把它绑在开关上，用户一关开关就等于彻底没代理）
pub fn resolve_proxy() -> Option<String> {
    let snapshot = settings_snapshot();

    if let Some(url) = snapshot
        .proxy_url
        .as_deref()
        .map(str::trim)
        .filter(|v| !v.is_empty())
    {
        return Some(normalize_proxy(url));
    }

    for key in [
        "HTTPS_PROXY",
        "https_proxy",
        "HTTP_PROXY",
        "http_proxy",
        "ALL_PROXY",
        "all_proxy",
    ] {
        if let Ok(value) = std::env::var(key) {
            let value = value.trim();
            if !value.is_empty() {
                return Some(normalize_proxy(value));
            }
        }
    }

    if snapshot.use_system_proxy {
        if let Some(proxy) = system_proxy_from_registry() {
            return Some(proxy);
        }
    }

    detect_local_proxy_port()
}

/// 补全协议前缀（用户常只填 `127.0.0.1:7890`）
fn normalize_proxy(raw: &str) -> String {
    let value = raw.trim();
    if value.contains("://") {
        value.to_string()
    } else {
        format!("http://{value}")
    }
}

/// 本机常见代理软件的 HTTP 端口（Clash / Clash Verge / v2rayN 等默认值）。
/// 很多代理软件默认**不打开系统代理开关**，只在本机监听端口——只依赖
/// "系统代理设置"会漏掉这种情况，所以这里再主动探测一次。
const COMMON_PROXY_PORTS: &[u16] = &[7890, 7897, 7891, 7898, 10809, 8889, 28080];

/// 探测本机正在监听的代理端口，返回可直接使用的 http 代理地址
fn detect_local_proxy_port() -> Option<String> {
    for port in COMMON_PROXY_PORTS {
        let addr = std::net::SocketAddr::from(([127, 0, 0, 1], *port));
        if std::net::TcpStream::connect_timeout(&addr, std::time::Duration::from_millis(150)).is_ok()
        {
            return Some(format!("http://127.0.0.1:{port}"));
        }
    }
    None
}

/// Windows：读取 Internet 设置里的系统代理（大多数"代理软件"会写这里）
fn system_proxy_from_registry() -> Option<String> {
    if !cfg!(windows) {
        return None;
    }
    let output = std::process::Command::new("powershell")
        .args([
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "$p = Get-ItemProperty 'HKCU:/Software/Microsoft/Windows/CurrentVersion/Internet Settings'; \
             if ($p.ProxyEnable -eq 1) { $p.ProxyServer }",
        ])
        .output()
        .ok()?;
    let text = String::from_utf8_lossy(&output.stdout).trim().to_string();
    if text.is_empty() {
        return None;
    }
    // 可能是 "127.0.0.1:7890"，也可能是 "http=127.0.0.1:7890;https=..." 形式
    let server = text
        .split(';')
        .next()
        .and_then(|part| part.split('=').next_back())
        .unwrap_or(&text)
        .trim();
    if server.is_empty() {
        None
    } else {
        Some(normalize_proxy(server))
    }
}

/// 把解析到的代理写入进程环境变量。
/// uv 与我们自己的 HTTP 客户端都遵循 `HTTP(S)_PROXY/ALL_PROXY`，
/// 子进程（python）也会继承——这样"开了代理却没被代理到"就不会再发生。
pub fn apply_proxy_to_process() -> Option<String> {
    let proxy = resolve_proxy();
    for key in ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"] {
        match &proxy {
            Some(value) => std::env::set_var(key, value),
            None => std::env::remove_var(key),
        }
    }
    proxy
}

// ============================================================
// 配置文件位置与读写
// ============================================================

/// 系统配置根目录（Windows 为 `%APPDATA%`，macOS 为 `~/Library/Application Support`，
/// Linux 为 `~/.config`）。取不到时退回 home 下的 `.config`，再退回临时目录并告警。
fn config_root() -> PathBuf {
    if let Some(dir) = dirs::config_dir() {
        return dir;
    }
    if let Some(home) = dirs::home_dir() {
        return home.join(".config");
    }
    eprintln!("[settings] 无法定位系统配置目录，配置将写入临时目录");
    std::env::temp_dir()
}

/// 配置文件路径：`<配置目录>/MultiTTS-Studio/settings.json`
pub fn settings_file() -> PathBuf {
    config_root().join(APP_DIR_NAME).join("settings.json")
}

/// 从磁盘读取设置；文件不存在或解析失败一律返回默认值（不 panic）
fn load_from_disk() -> Settings {
    let path = settings_file();
    let Ok(text) = std::fs::read_to_string(&path) else {
        return Settings::default();
    };
    match serde_json::from_str::<Settings>(&text) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("[settings] 配置解析失败（{}），使用默认值：{e}", path.display());
            Settings::default()
        }
    }
}

/// 保存设置（原子写：先写临时文件再重命名，避免写一半损坏配置）
pub fn save(settings: &Settings) -> Result<(), String> {
    let path = settings_file();
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).map_err(|e| format!("创建配置目录失败：{e}"))?;
    }
    let json = serde_json::to_string_pretty(settings).map_err(|e| format!("序列化失败：{e}"))?;
    let tmp = path.with_extension("json.tmp");
    std::fs::write(&tmp, json).map_err(|e| format!("写入配置失败：{e}"))?;
    std::fs::rename(&tmp, &path).map_err(|e| format!("保存配置失败：{e}"))?;
    Ok(())
}

/// 进程内唯一设置缓存。
/// 用全局静态而非 Tauri `State`——`examples/` 与 `tests/` 直接调用
/// `assets::app_data_dir()` 时拿不到 `State`，只能走全局。
static SETTINGS: OnceLock<RwLock<Settings>> = OnceLock::new();

fn cell() -> &'static RwLock<Settings> {
    SETTINGS.get_or_init(|| RwLock::new(load_from_disk()))
}

/// 当前设置快照（克隆，避免锁跨线程持有）
pub fn settings_snapshot() -> Settings {
    cell()
        .read()
        .map(|g| g.clone())
        .unwrap_or_else(|_| Settings::default())
}

/// 修改并落盘设置，返回新快照
pub fn update_settings(f: impl FnOnce(&mut Settings)) -> Result<Settings, String> {
    let mut guard = cell().write().map_err(|_| "设置锁已损坏".to_string())?;
    f(&mut guard);
    save(&guard)?;
    Ok(guard.clone())
}

// ============================================================
// 数据目录解析
// ============================================================

/// 默认数据目录：系统桌面下的 `MultiTTS-Studio`。
///
/// 三级降级（Linux 的 XDG 未配置时 `desktop_dir()` 会返回 None）：
/// 桌面 → `~/Desktop` → 系统数据目录。
pub fn default_data_dir() -> PathBuf {
    let base = dirs::desktop_dir()
        .or_else(|| dirs::home_dir().map(|h| h.join("Desktop")))
        .or_else(dirs::data_dir)
        .unwrap_or_else(|| {
            eprintln!("[settings] 无法定位桌面目录，数据目录退回临时目录");
            std::env::temp_dir()
        });
    base.join(APP_DIR_NAME)
}

/// 当前生效的数据目录（用户自定义优先，否则默认桌面目录）
pub fn resolve_data_dir() -> PathBuf {
    match settings_snapshot().data_dir {
        Some(dir) if !dir.trim().is_empty() => PathBuf::from(dir.trim()),
        _ => default_data_dir(),
    }
}

/// 旧版本默认数据目录（Windows `%APPDATA%/MultiTTS-Studio`，其它 `~/.local/share/...`）。
///
/// 仅当它与当前目录不同、且里面确实存在数据时返回 Some，
/// 供设置页提示"检测到旧数据，可迁移过来"，避免升级后数据静默失联。
pub fn legacy_data_dir() -> Option<PathBuf> {
    let old = if cfg!(windows) {
        std::env::var("APPDATA")
            .ok()
            .map(|p| PathBuf::from(p).join(APP_DIR_NAME))
    } else {
        std::env::var("HOME")
            .ok()
            .map(|h| PathBuf::from(h).join(".local/share").join(APP_DIR_NAME))
    }?;

    if old == resolve_data_dir() || !old.is_dir() {
        return None;
    }
    let has_data = ["engines", "models", "materials", "voices.json"]
        .iter()
        .any(|n| old.join(n).exists());
    if has_data {
        Some(old)
    } else {
        None
    }
}

// ============================================================
// 数据迁移
// ============================================================

/// 数据目录迁移进度事件（Channel 推送，字段名即前端 TS 字段名）
#[derive(Debug, Clone, Serialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum MigrateEvent {
    /// 统计完成，开始复制
    Scanning {
        files_total: u32,
        bytes_total: u64,
    },
    /// 复制进度
    Progress {
        bytes_done: u64,
        bytes_total: u64,
        files_done: u32,
        files_total: u32,
        percent: f32,
    },
    /// 全部完成
    Finished,
}

/// 迁移进度节流状态（避免每个文件都推一次 IPC）
struct CopyState {
    files_total: u32,
    bytes_total: u64,
    files_done: u32,
    bytes_done: u64,
    last_emitted_bytes: u64,
}

/// 统计目录内的文件数与总字节数
fn scan_totals(dir: &Path) -> (u32, u64) {
    let mut files = 0u32;
    let mut bytes = 0u64;
    let Ok(entries) = std::fs::read_dir(dir) else {
        return (0, 0);
    };
    for entry in entries.flatten() {
        let Ok(meta) = entry.metadata() else { continue };
        if meta.is_dir() {
            let (f, b) = scan_totals(&entry.path());
            files += f;
            bytes += b;
        } else if meta.is_file() {
            files += 1;
            bytes += meta.len();
        }
    }
    (files, bytes)
}

/// 递归复制目录内容（`std::fs::copy` 内部按块流式，GB 级也不会爆内存）。
/// 只复制不删除源，保证"迁移"是安全动作。
fn copy_recursive(
    src: &Path,
    dst: &Path,
    state: &mut CopyState,
    on_progress: &mut dyn FnMut(MigrateEvent),
) -> Result<(), String> {
    std::fs::create_dir_all(dst).map_err(|e| format!("创建目录 {} 失败：{e}", dst.display()))?;
    let entries = std::fs::read_dir(src).map_err(|e| format!("读取 {} 失败：{e}", src.display()))?;

    for entry in entries.flatten() {
        let path = entry.path();
        let target = dst.join(entry.file_name());
        let Ok(meta) = entry.metadata() else { continue };

        if meta.is_dir() {
            copy_recursive(&path, &target, state, on_progress)?;
        } else if meta.is_file() {
            std::fs::copy(&path, &target)
                .map_err(|e| format!("复制 {} 失败：{e}", path.display()))?;
            state.files_done += 1;
            state.bytes_done += meta.len();
            // 每 8MB 或每 50 个文件推一次进度，兼顾流畅与开销
            if state.bytes_done - state.last_emitted_bytes >= 8 * 1024 * 1024
                || state.files_done % 50 == 0
            {
                state.last_emitted_bytes = state.bytes_done;
                on_progress(progress_event(state));
            }
        }
    }
    Ok(())
}

/// 由当前复制状态生成进度事件
fn progress_event(state: &CopyState) -> MigrateEvent {
    let percent = if state.bytes_total == 0 {
        100.0
    } else {
        (state.bytes_done as f64 / state.bytes_total as f64 * 100.0).min(100.0) as f32
    };
    MigrateEvent::Progress {
        bytes_done: state.bytes_done,
        bytes_total: state.bytes_total,
        files_done: state.files_done,
        files_total: state.files_total,
        percent,
    }
}

/// 切换数据目录。
///
/// 流程：校验目标可写 → （可选）复制旧数据 → **最后**写配置。
/// 复制失败时配置保持原样，用户不会"切换到一个半空目录"。
pub fn set_data_dir(
    new_dir: &str,
    migrate: bool,
    mut on_progress: impl FnMut(MigrateEvent),
) -> Result<Settings, String> {
    let trimmed = new_dir.trim();
    if trimmed.is_empty() {
        return Err("数据目录不能为空".into());
    }
    let target = PathBuf::from(trimmed);
    let current = resolve_data_dir();

    // 目标目录准备 + 可写校验（提前暴露权限问题）
    std::fs::create_dir_all(&target).map_err(|e| format!("创建目录失败：{e}"))?;
    let probe = target.join(".multitts-write-check");
    std::fs::write(&probe, b"ok").map_err(|e| format!("目标目录不可写：{e}"))?;
    let _ = std::fs::remove_file(&probe);

    // 迁移源：通常是当前数据目录；若目标就是当前目录，则以旧版本默认目录为源
    // （对应设置页"把旧数据迁移到当前目录"的场景）
    let source = if current == target {
        legacy_data_dir()
    } else {
        Some(current.clone())
    };

    // 迁移旧数据
    if migrate {
        if let Some(src) = source {
            if src.is_dir() {
                let (files_total, bytes_total) = scan_totals(&src);
                on_progress(MigrateEvent::Scanning {
                    files_total,
                    bytes_total,
                });

                let mut state = CopyState {
                    files_total,
                    bytes_total,
                    files_done: 0,
                    bytes_done: 0,
                    last_emitted_bytes: 0,
                };
                copy_recursive(&src, &target, &mut state, &mut on_progress)?;
                on_progress(progress_event(&state));
            }
        }
    }

    let settings = update_settings(|s| s.data_dir = Some(target.to_string_lossy().to_string()))?;
    on_progress(MigrateEvent::Finished);
    Ok(settings)
}
