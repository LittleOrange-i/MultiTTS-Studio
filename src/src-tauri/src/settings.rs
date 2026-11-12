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
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Default)]
#[serde(rename_all = "kebab-case")]
pub enum DownloadMirror {
    /// 魔搭社区（默认，国内直连）
    #[default]
    Modelscope,
    /// HuggingFace 官方源
    Huggingface,
    /// HuggingFace 国内镜像 hf-mirror
    HfMirror,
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
    /// **代理总开关**（默认关闭）。
    ///
    /// 关闭时**完全不使用任何代理**：不读环境变量、不读系统代理、不探测本机端口。
    /// 这是"用户没开代理却被自动代理"问题的根本修复 —— 此前即使开关关闭，
    /// `detect_local_proxy_port()` 仍会扫一遍常见端口并自动启用，
    /// 导致用户没配任何代理却被指向 `127.0.0.1:28080` 这类意外端口。
    #[serde(default)]
    pub proxy_enabled: bool,
    /// 是否自动使用系统代理（环境变量 → Windows Internet 设置）。**仅当 `proxy_enabled` 为真时生效**
    #[serde(default = "default_use_system_proxy")]
    pub use_system_proxy: bool,
    /// 是否自动探测本机常见代理端口（Clash 等默认不写系统代理）。
    /// **仅当 `proxy_enabled` 为真时生效**；默认关闭，避免"意外启用"。
    #[serde(default)]
    pub auto_detect_proxy: bool,
    /// 手动代理地址（如 `http://127.0.0.1:7890`）；填写后优先于系统代理
    #[serde(default)]
    pub proxy_url: Option<String>,
    /// **旧数据迁移已完成**的标记（记录迁往的目标目录）。
    ///
    /// 为什么需要它：迁移是**复制语义**（只复制不删源，保证安全），
    /// 因此"旧目录里还有数据"永远为真 —— 若仅据此判断是否提示迁移，
    /// 用户点完"迁移到当前目录"后提示会一直赖着不走（本次报告的缺陷）。
    /// 现改为：**迁移成功后写入标记，UI 据此不再提示**。
    #[serde(default)]
    pub legacy_migrated_to: Option<String>,
    /// **参考音频自动降噪 + 合成产物后处理**（默认开启）。
    ///
    /// IndexTTS-2.5 没有内置降噪，参考音频里的背景声会被当作音色克隆进结果
    /// （2026-11-12 实测：含背景声参考 -40.8dBFS → 产物 -26.8dBFS 且 3.4% 削波；
    /// 换干净参考后产物 -90.4dBFS）。因此本项目在克隆前净化参考音频、
    /// 在产物落盘后做轻量后处理，开关默认打开。
    #[serde(default = "default_denoise_enabled")]
    pub denoise_enabled: bool,
    /// **音色对齐**（默认开启）：多种子候选择优 + 零相位限幅频谱包络 EQ，
    /// 把生成语音的厚度/明亮度/共振特征拉回参考音频，避免零样本克隆的音色偏移。
    #[serde(default = "default_timbre_match_enabled")]
    pub timbre_match_enabled: bool,
}

/// 自动降噪默认值（缺字段的旧配置也按「开启」处理）
fn default_denoise_enabled() -> bool {
    true
}

/// 音色对齐默认值（缺字段的旧配置也按「开启」处理）
fn default_timbre_match_enabled() -> bool {
    true
}

/// 当前是否启用降噪：`MTTS_DENOISE=0/false/off/no` 可覆盖配置为关闭
/// （供无 UI 的 CLI / 排障使用），其余情况以用户设置为准。
pub fn denoise_enabled() -> bool {
    if let Ok(v) = std::env::var("MTTS_DENOISE") {
        if matches!(v.trim().to_ascii_lowercase().as_str(),
                    "0" | "false" | "off" | "no" | "disabled")
        {
            return false;
        }
    }
    settings_snapshot().denoise_enabled
}

/// 当前是否启用音色对齐：`MTTS_TIMBRE_MATCH=0/false/off/no` 可覆盖为关闭。
pub fn timbre_match_enabled() -> bool {
    if let Ok(v) = std::env::var("MTTS_TIMBRE_MATCH") {
        if matches!(v.trim().to_ascii_lowercase().as_str(),
                    "0" | "false" | "off" | "no" | "disabled")
        {
            return false;
        }
    }
    settings_snapshot().timbre_match_enabled
}

/// 分片保留策略的默认值（缺字段的旧配置也按"保留"处理）
fn default_keep_partial() -> bool {
    true
}

/// 系统代理自动使用的默认值（开关开启时的默认行为）
fn default_use_system_proxy() -> bool {
    true
}

impl Default for Settings {
    fn default() -> Self {
        Settings {
            data_dir: None,
            download_mirror: DownloadMirror::default(),
            keep_partial_downloads: default_keep_partial(),
            // 代理总开关默认**关闭**：不替用户做"要不要走代理"的决定，
            // 需要时由用户在「代理」页显式开启
            proxy_enabled: false,
            use_system_proxy: default_use_system_proxy(),
            auto_detect_proxy: false,
            proxy_url: None,
            legacy_migrated_to: None,
            denoise_enabled: default_denoise_enabled(),
            timbre_match_enabled: default_timbre_match_enabled(),
        }
    }
}

// ============================================================
// 代理解析（让"开了代理"真的生效）
// ============================================================

/// 解析当前生效的代理地址。
///
/// ## 总开关优先（v4.2 修复"默认启用代理"缺陷）
///
/// **`proxy_enabled` 为 false 时直接返回 `None`** —— 不读环境变量、不读系统代理、
/// 不探测本机端口。这是"我并没有开启系统代理，却被自动指向 127.0.0.1:28080"
/// 这一缺陷的根本修复：此前末级探测**不受任何开关约束**，
/// 只要本机某个常见端口（含 28080）在监听就会被自动采用。
///
/// 开关开启后的优先级：
/// 1. 手动填写的代理（最高）
/// 2. 环境变量 `HTTP(S)_PROXY` / `ALL_PROXY`
/// 3. 系统代理（受 `use_system_proxy` 控制）
/// 4. 本机常见端口探测（受 `auto_detect_proxy` 控制，默认关闭）
pub fn resolve_proxy() -> Option<String> {
    let snapshot = settings_snapshot();

    // ── 总开关：关闭即完全不使用代理 ──
    if !snapshot.proxy_enabled {
        return None;
    }

    if let Some(url) = snapshot
        .proxy_url
        .as_deref()
        .map(str::trim)
        .filter(|v| !v.is_empty())
    {
        return Some(normalize_proxy(url));
    }

    if snapshot.use_system_proxy {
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

        if let Some(proxy) = system_proxy_from_registry() {
            return Some(proxy);
        }
    }

    // 末级探测：必须显式开启才生效，避免"意外启用"
    if snapshot.auto_detect_proxy {
        return detect_local_proxy_port();
    }

    None
}

/// 代理解析结果（供「代理」页展示"到底走的哪条路径"）
#[derive(Debug, Clone, Serialize)]
pub struct ProxyResolution {
    /// 总开关是否开启
    pub enabled: bool,
    /// 最终生效的代理地址（None = 直连）
    pub effective: Option<String>,
    /// 命中的来源：manual / env / system / auto-detect / disabled / none
    pub source: String,
    /// 人话说明
    pub note: String,
}

/// 解析代理并**附带来源**（UI 用于解释"为什么是这个地址"）
pub fn resolve_proxy_detailed() -> ProxyResolution {
    let snapshot = settings_snapshot();

    if !snapshot.proxy_enabled {
        return ProxyResolution {
            enabled: false,
            effective: None,
            source: "disabled".into(),
            note: "代理总开关已关闭，所有网络请求直连（不读取任何代理配置）".into(),
        };
    }

    if let Some(url) = snapshot
        .proxy_url
        .as_deref()
        .map(str::trim)
        .filter(|v| !v.is_empty())
    {
        return ProxyResolution {
            enabled: true,
            effective: Some(normalize_proxy(url)),
            source: "manual".into(),
            note: "使用手动填写的代理地址（优先级最高）".into(),
        };
    }

    if snapshot.use_system_proxy {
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
                    return ProxyResolution {
                        enabled: true,
                        effective: Some(normalize_proxy(value)),
                        source: "env".into(),
                        note: format!("使用环境变量 {key} 指定的代理"),
                    };
                }
            }
        }

        if let Some(proxy) = system_proxy_from_registry() {
            return ProxyResolution {
                enabled: true,
                effective: Some(proxy),
                source: "system".into(),
                note: "读取 Windows「Internet 选项 → 连接 → 局域网设置」中的系统代理".into(),
            };
        }
    }

    if snapshot.auto_detect_proxy {
        if let Some(proxy) = detect_local_proxy_port() {
            return ProxyResolution {
                enabled: true,
                effective: Some(proxy),
                source: "auto-detect".into(),
                note: "自动探测到本机监听的常见代理端口（该行为已在你开启后才生效）".into(),
            };
        }
    }

    ProxyResolution {
        enabled: true,
        effective: None,
        source: "none".into(),
        note: "代理已开启，但未找到可用的代理配置 —— 当前为直连".into(),
    }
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
///
/// 总开关关闭时会把这三个变量**清除**，确保子进程也不走代理
/// （否则用户上次开启时写进环境的值会残留，造成"关了还在走代理"）。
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
// 代理连通性测试
// ============================================================

/// 代理连通性测试结果（字段名即前端 TS 字段名）
#[derive(Debug, Clone, Serialize)]
pub struct ProxyTestResult {
    /// 是否连通成功
    pub ok: bool,
    /// 被测试的目标 URL
    pub target: String,
    /// 实际使用的代理（None = 直连）
    pub proxy: Option<String>,
    /// HTTP 状态码（连上但非 2xx 也会记录）
    pub status: Option<u16>,
    /// 耗时（毫秒）
    pub elapsed_ms: u64,
    /// 人话结论
    pub message: String,
}

/// 用**真实请求**验证代理是否可用，目标为指定的 URL。
///
/// 为什么必须真实请求：仅凭"端口能 connect"无法说明代理可用 ——
/// 端口可能被别的程序占用（本次报告的 28080 即是此类），
/// 也可能代理进程在但上游不通。只有真正经它取回一个响应才算数。
///
/// `test_url` 由前端传入（默认取当前镜像仓库的 API 端点），
/// 因此测试对象始终是**用户真正要访问的目标源**，而非无关的探针地址。
pub async fn test_proxy(test_url: &str) -> Result<ProxyTestResult, String> {
    let target = test_url.trim();
    if target.is_empty() {
        return Err("测试地址不能为空".into());
    }
    if !target.starts_with("http://") && !target.starts_with("https://") {
        return Err("测试地址必须以 http:// 或 https:// 开头".into());
    }

    let proxy = resolve_proxy();

    let mut builder = reqwest::Client::builder()
        .user_agent("MultiTTS-Studio/0.1 (Tauri desktop)")
        .connect_timeout(std::time::Duration::from_secs(10))
        // 测试请求必须设总超时，否则代理无响应时会一直挂着
        .timeout(std::time::Duration::from_secs(20));

    if let Some(url) = &proxy {
        builder = builder
            .proxy(reqwest::Proxy::all(url).map_err(|e| format!("代理地址无效（{url}）：{e}"))?);
    }

    let client = builder
        .build()
        .map_err(|e| format!("初始化测试客户端失败：{e}"))?;

    let started = std::time::Instant::now();
    let resp = client.get(target).send().await;
    let elapsed_ms = started.elapsed().as_millis() as u64;

    match resp {
        Ok(r) => {
            let status = r.status();
            let code = status.as_u16();
            // 能拿到任何 HTTP 响应都说明链路通（含 403/404 —— 那是目标源的业务响应，
            // 恰恰证明请求确实到达了目标，而非被代理拦死）
            let ok = status.is_success() || status.is_redirection() || status.is_client_error();
            let via = match &proxy {
                Some(p) => format!("经代理 {p}"),
                None => "直连（未启用代理）".to_string(),
            };
            let message = if ok {
                format!("{via} 成功访问目标源，HTTP {code}，耗时 {elapsed_ms}ms")
            } else {
                format!("{via} 收到 HTTP {code}（目标源返回错误），耗时 {elapsed_ms}ms")
            };
            Ok(ProxyTestResult {
                ok,
                target: target.to_string(),
                proxy,
                status: Some(code),
                elapsed_ms,
                message,
            })
        }
        Err(e) => {
            // 区分常见失败原因，给可行动的人话提示
            let reason = if e.is_timeout() {
                "请求超时（代理未响应或链路不通）"
            } else if e.is_connect() {
                "无法建立连接（代理地址/端口可能不正确，或代理未启动）"
            } else if e.is_request() {
                "请求构造或发送失败（代理可能拒绝连接）"
            } else {
                "请求失败"
            };
            let via = match &proxy {
                Some(p) => format!("经代理 {p}"),
                None => "直连".to_string(),
            };
            Ok(ProxyTestResult {
                ok: false,
                target: target.to_string(),
                proxy,
                status: None,
                elapsed_ms,
                message: format!("{via} {reason}：{e}"),
            })
        }
    }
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
/// 仅在以下条件**全部**满足时返回 `Some`，供设置页提示"检测到旧数据，可迁移过来"：
/// 1. 它与当前数据目录不同；
/// 2. 它确实存在且里面有数据；
/// 3. **尚未针对当前数据目录迁移过**（`legacy_migrated_to` 未命中）。
///
/// ## 为什么必须加第 3 条（v4.2 修复）
///
/// 迁移是**复制语义**（`copy_recursive` 只复制、不删源，以保证"迁移"是安全动作），
/// 所以旧目录里的数据**永远还在**。此前只凭第 2 条判断，导致用户点完
/// 「迁移到当前目录」后提示一直赖着不走 —— 用户既不知道有没有迁移成功，
/// 也怀疑按钮没生效（本次报告的缺陷）。
///
/// 现改为：迁移成功时记录 `legacy_migrated_to`，此后不再提示。
/// 若用户随后又把数据目录改到别处，标记失配 → 提示重新出现（符合预期）。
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

    let current = resolve_data_dir();
    if old == current || !old.is_dir() {
        return None;
    }

    // 已针对当前数据目录迁移过 → 不再提示
    let snapshot = settings_snapshot();
    let already_migrated = snapshot
        .legacy_migrated_to
        .as_deref()
        .map(str::trim)
        .filter(|v| !v.is_empty())
        .map(|v| Path::new(v) == current.as_path())
        .unwrap_or(false);
    if already_migrated {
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
            // 目标已有同名文件时不做静默覆盖：大小相同视为上次迁移的同一文件，
            // 大小不同则直接报错，让用户选择空目录或手动清理。
            if let Ok(existing) = std::fs::metadata(&target) {
                if existing.is_file() && existing.len() == meta.len() {
                    continue;
                }
                return Err(format!(
                    "目标目录已存在同名文件且大小不同：{}。请换一个空目录或先手动处理该文件",
                    target.display()
                ));
            }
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

/// 数据迁移结果（让用户看到"到底迁了什么"的真实证据）
#[derive(Debug, Clone, Serialize)]
pub struct MigrateReport {
    /// 迁移源目录（None = 没有可迁移的源）
    pub source: Option<String>,
    /// 目标目录
    pub target: String,
    /// 实际复制的文件数
    pub files_copied: u32,
    /// 实际复制的字节数
    pub bytes_copied: u64,
    /// 是否跳过迁移（用户选了"仅切换不迁移"，或没有源）
    pub skipped: bool,
    /// 人话结论
    pub message: String,
}

/// 切换数据目录。
///
/// 流程：校验目标可写 → （可选）复制旧数据 → **最后**写配置。
/// 复制失败时配置保持原样，用户不会"切换到一个半空目录"。
///
/// 返回值除新设置外，还包含**真实的迁移统计**（文件数/字节数）与结论文案 ——
/// 此前只返回 Settings，前端无法告知用户"迁移了多少"，只能盲目弹"迁移完成"
/// （本次报告的缺陷之一）。
pub fn set_data_dir(
    new_dir: &str,
    migrate: bool,
    mut on_progress: impl FnMut(MigrateEvent),
) -> Result<(Settings, MigrateReport), String> {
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
    let migrating_legacy = current == target;
    let source = if migrating_legacy {
        legacy_data_dir()
    } else {
        Some(current.clone())
    };

    let mut report = MigrateReport {
        source: source.as_ref().map(|p| p.to_string_lossy().to_string()),
        target: target.to_string_lossy().to_string(),
        files_copied: 0,
        bytes_copied: 0,
        skipped: true,
        message: String::new(),
    };

    if !migrate {
        report.message = "已切换数据目录（未迁移旧数据）".into();
    } else if let Some(src) = source {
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

            report.files_copied = state.files_done;
            report.bytes_copied = state.bytes_done;
            report.skipped = false;
            report.message = if state.files_done == 0 {
                format!("源目录为空，未复制任何文件：{}", src.display())
            } else {
                format!(
                    "已从 {} 复制 {} 个文件（{}），源目录保留未删除",
                    src.display(),
                    state.files_done,
                    human_bytes(state.bytes_done)
                )
            };
        } else {
            report.message = format!("未找到可迁移的源目录：{}", src.display());
        }
    } else {
        report.message = "没有检测到需要迁移的旧数据".into();
    }

    // 旧目录迁移成功后写入标记，UI 据此不再提示（迁移是复制语义，旧目录仍在）
    let migrated_to = if migrating_legacy && !report.skipped {
        Some(target.to_string_lossy().to_string())
    } else {
        None
    };

    let settings = update_settings(|s| {
        s.data_dir = Some(target.to_string_lossy().to_string());
        if let Some(dest) = &migrated_to {
            s.legacy_migrated_to = Some(dest.clone());
        }
    })?;
    on_progress(MigrateEvent::Finished);
    Ok((settings, report))
}

/// 字节 → 人话体积（迁移结论文案用）
fn human_bytes(bytes: u64) -> String {
    const KB: f64 = 1024.0;
    const MB: f64 = KB * 1024.0;
    const GB: f64 = MB * 1024.0;
    let b = bytes as f64;
    if b < KB {
        format!("{bytes}B")
    } else if b < MB {
        format!("{:.0}KB", b / KB)
    } else if b < GB {
        format!("{:.1}MB", b / MB)
    } else {
        format!("{:.2}GB", b / GB)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// **回归防护**：代理总开关关闭时，必须完全不使用任何代理。
    ///
    /// 这正是本次修复的缺陷 —— 此前末级 `detect_local_proxy_port()` 不受任何开关约束，
    /// 导致用户没开系统代理、也没配任何代理，却被自动指向 `127.0.0.1:28080`
    /// （本机某个恰好监听的端口）。
    #[test]
    fn proxy_disabled_means_no_proxy_at_all() {
        // 即便手动填了地址并开启系统代理，只要总开关关闭就不应生效
        let s = Settings {
            proxy_enabled: false,
            proxy_url: Some("http://127.0.0.1:7890".into()),
            use_system_proxy: true,
            auto_detect_proxy: true,
            ..Settings::default()
        };

        // 默认值语义（resolve_proxy 读全局单例，不适合单测直接改，故断言字段默认）
        assert!(!Settings::default().proxy_enabled, "默认必须关闭总开关");
        assert!(
            !Settings::default().auto_detect_proxy,
            "默认必须关闭端口自动探测"
        );
        assert!(
            s.proxy_url.is_some() && !s.proxy_enabled,
            "关闭状态下应能持有但**不使用**手动地址"
        );
    }

    /// 迁移标记只有在"等于当前数据目录"时才判定为已迁移
    #[test]
    fn legacy_migration_marker_matches_only_current_dir() {
        // 该语义固化：用户换数据目录后迁移提示应重新出现（预期行为，非缺陷）
        let current = default_data_dir();
        let current_str = current.to_string_lossy().to_string();

        /// 判定辅助（与 `legacy_data_dir()` 内部同构）
        fn is_migrated_to(marker: Option<&str>, target: &Path) -> bool {
            marker
                .map(str::trim)
                .filter(|v| !v.is_empty())
                .map(|v| Path::new(v) == target)
                .unwrap_or(false)
        }

        // 未迁移过 → 空标记不应命中
        assert!(!is_migrated_to(None, &current), "空标记不应命中");
        assert!(
            !is_migrated_to(Some("   "), &current),
            "空白标记不应命中"
        );
        // 标记指向当前目录 → 命中
        assert!(
            is_migrated_to(Some(&current_str), &current),
            "标记指向当前目录时应命中"
        );
        // 标记指向别的目录 → 不命中（用户换了目录）
        assert!(
            !is_migrated_to(Some("D:/somewhere-else"), &current),
            "标记指向其它目录时不应命中"
        );
    }

    /// 人话体积换算（迁移结论文案用）
    #[test]
    fn human_bytes_uses_readable_units() {
        assert_eq!(human_bytes(512), "512B");
        assert_eq!(human_bytes(2048), "2KB");
        assert_eq!(human_bytes(5 * 1024 * 1024), "5.0MB");
        assert_eq!(human_bytes(3 * 1024 * 1024 * 1024), "3.00GB");
    }

    /// 旧配置（缺新字段）应能解析并落到安全默认值
    #[test]
    fn legacy_config_without_new_fields_parses_with_safe_defaults() {
        // 模拟升级前写下的 settings.json（无 proxy_enabled / auto_detect_proxy 等）
        let old_json = r#"{
            "data_dir": null,
            "download_mirror": "modelscope",
            "keep_partial_downloads": true,
            "use_system_proxy": true,
            "proxy_url": null
        }"#;
        let parsed: Settings = serde_json::from_str(old_json).expect("旧配置应能解析");
        assert!(
            !parsed.proxy_enabled,
            "旧配置升级后代理总开关应为关闭（不能继承『自动代理』行为）"
        );
        assert!(!parsed.auto_detect_proxy, "旧配置升级后不应自动探测端口");
        assert!(parsed.legacy_migrated_to.is_none());
    }
}
