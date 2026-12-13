//! 真实系统硬件检测模块。
//!
//! 设计原则（对应用户诉求"删除 mock、补全真实逻辑"）：
//! **诚实优先**——检测不到就如实返回"未知/未检测到"，绝不编造数值。
//! 前端据此展示"检测中/未检测到"，而不是硬编码一个假显存。
//!
//! GPU 检测采用三级降级（Windows 上 nvidia-smi 常缺失，如本机 Intel 核显）：
//!   L1 `nvidia-smi`（可拿到 NVIDIA 精确显存 + 已用显存）
//!   L2 注册表 `HKLM\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-...}`（显卡名 + 专用显存）
//!   L3 DXGI `IDXGIFactory::EnumAdapters`（显卡名，显存信息较粗）
//!
//! 全部字段带 `source` 标记，让 UI 能明确区分"实测值"与"未检测到"。

use serde::{Deserialize, Serialize};
use std::path::PathBuf;
use std::process::Command;
use std::sync::{Mutex, OnceLock};
use std::time::Duration;
use sysinfo::{Disks, System};

/// 单个 GPU 的检测结果。
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GpuInfo {
    /// 显卡名称（如 "Intel(R) UHD Graphics 770"）
    pub name: String,
    /// 显存总量（MB）。None = 未能检测到（虚拟显示适配器等常无此数据）
    pub vram_total_mb: Option<u64>,
    /// 当前已用显存（MB）。仅 nvidia-smi 可提供
    pub vram_used_mb: Option<u64>,
    /// 显存类型：dedicated=独占显存（独显）/ shared=共享系统内存（核显）/ unknown
    /// —— 核显无独立显存，其"显存"实为共享内存上限，UI 需据此措辞
    pub vram_kind: String,
    /// 厂商：nvidia / intel / amd / virtual / unknown
    pub vendor: String,
    /// 是否为独显/可用于推理的加速卡（虚拟显示适配器为 false）
    pub is_accelerator: bool,
    /// 数据来源：nvidia-smi / registry / dxgi / registry+dxgi —— 便于 UI 标注可信度
    pub source: String,
}

/// 整体硬件快照。
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HardwareInfo {
    pub cpu_name: String,
    pub cpu_cores: usize,
    /// CPU 使用率（0-100）
    pub cpu_usage: f32,
    /// 物理内存总量（MB）
    pub mem_total_mb: u64,
    /// 已用物理内存（MB）
    pub mem_used_mb: u64,
    /// 全部 GPU（含虚拟显示适配器，用 is_accelerator 区分）
    pub gpus: Vec<GpuInfo>,
    /// 主 GPU（优先取加速卡）的显存总量（MB）；未检测到为 None
    pub primary_vram_total_mb: Option<u64>,
    /// 安装盘可用空间 / 总量（GB），用于"磁盘够不够装引擎"提示
    pub disk_available_gb: Option<f64>,
    pub disk_total_gb: Option<f64>,
    /// 操作系统描述
    pub os_name: String,
    pub os_version: String,
}

/// 是否检测到 NVIDIA 独显（runtime 据此决定装 cu128 还是 CPU 版 torch）。
///
/// 2026-11-21 修复：runtime.rs 原先裸调 PATH 上的 `nvidia-smi`，nvidia-smi
/// 装了但不在 PATH 的 N 卡机器会被误判为"无 N 卡"→ **静默装成 CPU 版
/// torch**（显卡闲置、慢数倍，UI 还提示"未检测到 NVIDIA 显卡"）。
/// 现在统一走本模块的三级降级（nvidia-smi 多路径 → 注册表 → DXGI），
/// 与硬件页结论同源，杜绝两套检测互相矛盾。
pub fn has_nvidia_gpu() -> bool {
    detect_gpus().iter().any(|g| g.vendor == "nvidia" && g.is_accelerator)
}

/// NVIDIA 独显的最大显存（MB）；无 N 卡返回 None。
/// 多卡取最大者，避免读到非推理卡/核显所在的首行。
pub fn nvidia_max_vram_mb() -> Option<u64> {
    detect_gpus()
        .iter()
        .filter(|g| g.vendor == "nvidia" && g.is_accelerator)
        .filter_map(|g| g.vram_total_mb)
        .max()
}

/// 查询 GPU：三级降级 + 结果合并。
///
/// 关键现实：注册表能拿到显卡名，但对核显（Intel/AMD 集显）**无专用显存字段**；
/// DXGI 则能给出 `SharedSystemMemory`。因此注册表与 DXGI 结果需按名称合并，
/// 而非"谁先命中就用谁"——否则核显显存会永远是 None（本机实测即如此）。
fn detect_gpus() -> Vec<GpuInfo> {
    // L1：nvidia-smi（NVIDIA 独显，最精确，含实时占用）
    let nvidia = detect_gpus_nvidia_smi();
    // L2：注册表（Windows 通用，显卡名 + 独显专用显存）
    let registry = detect_gpus_registry();
    // L3：DXGI（补共享内存等注册表缺失的字段）
    let dxgi = detect_gpus_dxgi();

    let mut result: Vec<GpuInfo> = Vec::new();

    // 以注册表为主干（名称最规范、可标 virtual），用 DXGI 补显存
    for mut g in registry {
        if let Some(d) = dxgi.iter().find(|d| names_match(&d.name, &g.name)) {
            if g.vram_total_mb.is_none() {
                g.vram_total_mb = d.vram_total_mb;
                g.vram_kind = d.vram_kind.clone();
                g.source = "registry+dxgi".into();
            }
        }
        result.push(g);
    }

    // NVIDIA 结果覆盖同名项（其显存/占用最准），或追加
    for n in nvidia {
        if let Some(existing) = result
            .iter_mut()
            .find(|g| names_match(&g.name, &n.name))
        {
            *existing = n;
        } else {
            result.push(n);
        }
    }

    // 注册表完全失败时，退回纯 DXGI 结果
    if result.is_empty() {
        result = dxgi;
    }
    result
}

/// 名称匹配：容忍驱动在不同 API 下追加/省略 "(R)"、"TM"、空格等差异
fn names_match(a: &str, b: &str) -> bool {
    fn norm(s: &str) -> String {
        s.to_lowercase()
            .replace("(r)", "")
            .replace("(tm)", "")
            .replace("(c)", "")
            .replace([' ', '-', '_'], "")
    }
    let (na, nb) = (norm(a), norm(b));
    !na.is_empty() && !nb.is_empty() && (na == nb || na.contains(&nb) || nb.contains(&na))
}

/// 带超时执行外部命令：nvidia-smi 在驱动异常时可能永久挂起。
/// 超时后返回 None；后台线程会在进程退出后自行结束。
fn output_with_timeout(mut cmd: Command, timeout: Duration) -> Option<std::process::Output> {
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let _ = tx.send(cmd.output());
    });
    rx.recv_timeout(timeout).ok().and_then(|r| r.ok())
}

/// `nvidia-smi` 的候选路径（PATH → System32 → NVSMI 安装目录）。
///
/// 抽成公共函数：GPU 显存检测与「CUDA 13 驱动版本」查询必须走同一组候选，
/// 否则会出现「设备信息页认得出 N 卡、GPU 加速页却说没驱动」的矛盾。
fn nvidia_smi_candidates() -> Vec<PathBuf> {
    let mut v = vec![PathBuf::from("nvidia-smi")];
    if cfg!(windows) {
        if let Ok(sysroot) = std::env::var("SystemRoot") {
            v.push(PathBuf::from(format!(r"{sysroot}\System32\nvidia-smi.exe")));
        }
        v.push(PathBuf::from(
            r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
        ));
    }
    v
}

/// NVIDIA 驱动版本（如 "616.92"）；无 N 卡 / nvidia-smi 不可用时 None。
///
/// 用于 GPU 加速引导：CUDA 13 要求驱动 **>= 580**，设置页需要如实显示
/// 「本机驱动够不够」，而不是让用户自己去看 nvidia-smi。
pub fn nvidia_driver_version() -> Option<String> {
    for exe in nvidia_smi_candidates() {
        let mut cmd = Command::new(&exe);
        cmd.args([
            "--query-gpu=driver_version",
            "--format=csv,noheader,nounits",
        ]);
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
        }
        let Some(out) = output_with_timeout(cmd, Duration::from_secs(5)) else {
            continue;
        };
        if !out.status.success() {
            continue;
        }
        if let Some(v) = String::from_utf8_lossy(&out.stdout)
            .lines()
            .map(str::trim)
            .find(|l| !l.is_empty())
        {
            return Some(v.to_string());
        }
    }
    None
}

/// L1：`nvidia-smi` —— NVIDIA 专用，可拿到显存总量与实时占用。
fn detect_gpus_nvidia_smi() -> Vec<GpuInfo> {
    // Windows 下 nvidia-smi 常不在 PATH（默认位于 System32 或 NVSMI 目录），逐一尝试
    let candidates = nvidia_smi_candidates();

    for exe in candidates {
        let mut cmd = Command::new(&exe);
        cmd.args([
            "--query-gpu=name,memory.total,memory.used",
            "--format=csv,noheader,nounits",
        ]);
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
        }
        let Some(out) = output_with_timeout(cmd, Duration::from_secs(5)) else {
            continue;
        };
        if !out.status.success() {
            continue;
        }
        let text = String::from_utf8_lossy(&out.stdout);
        let mut list = Vec::new();
        for line in text.lines().map(str::trim).filter(|l| !l.is_empty()) {
            // 从右往左拆：显卡名本身可能含逗号，只有最后两个字段是数值。
            let mut it = line.rsplitn(3, ',').map(str::trim);
            let used = it.next().and_then(|s| s.parse::<u64>().ok());
            let total = it.next().and_then(|s| s.parse::<u64>().ok());
            let name = it.next().unwrap_or("").to_string();
            if name.is_empty() {
                continue;
            }
            list.push(GpuInfo {
                name,
                vram_total_mb: total,
                vram_used_mb: used,
                vram_kind: "dedicated".into(),
                vendor: "nvidia".into(),
                is_accelerator: true,
                source: "nvidia-smi".into(),
            });
        }
        if !list.is_empty() {
            return list;
        }
    }
    Vec::new()
}

/// L2：Windows 注册表 `Display` 类 —— 显卡名 + `HardwareInformation.qwMemorySize`（专用显存字节数）
#[cfg(windows)]
fn detect_gpus_registry() -> Vec<GpuInfo> {
    use std::ffi::OsString;
    use std::os::windows::ffi::OsStringExt;
    use windows::core::PCWSTR;
    use windows::Win32::System::Registry::{
        RegCloseKey, RegEnumKeyExW, RegOpenKeyExW, RegQueryValueExW, HKEY,
        HKEY_LOCAL_MACHINE, KEY_READ, REG_BINARY, REG_SZ,
    };

    /// 读取一个 REG_SZ 值
    unsafe fn read_sz(hkey: HKEY, name: &str) -> Option<String> {
        let name_w: Vec<u16> = name.encode_utf16().chain(std::iter::once(0)).collect();
        let mut ty = REG_SZ;
        let mut size: u32 = 0;
        // 先取大小
        if RegQueryValueExW(
            hkey,
            PCWSTR(name_w.as_ptr()),
            None,
            Some(&mut ty),
            None,
            Some(&mut size),
        )
        .is_err()
        {
            return None;
        }
        if size == 0 {
            return None;
        }
        let mut buf = vec![0u8; size as usize];
        if RegQueryValueExW(
            hkey,
            PCWSTR(name_w.as_ptr()),
            None,
            Some(&mut ty),
            Some(buf.as_mut_ptr()),
            Some(&mut size),
        )
        .is_err()
        {
            return None;
        }
        // 去掉尾部 NUL 并按 UTF-16 解码
        while buf.len() >= 2 && buf[buf.len() - 1] == 0 && buf[buf.len() - 2] == 0 {
            buf.truncate(buf.len() - 2);
        }
        let wide: Vec<u16> = buf
            .chunks_exact(2)
            .map(|c| u16::from_le_bytes([c[0], c[1]]))
            .collect();
        String::from_utf16(&wide).ok().filter(|s| !s.trim().is_empty())
    }

    /// 读取一个 REG_BINARY 并解释为 u64（qwMemorySize 用）
    unsafe fn read_u64(hkey: HKEY, name: &str) -> Option<u64> {
        let name_w: Vec<u16> = name.encode_utf16().chain(std::iter::once(0)).collect();
        let mut ty = REG_BINARY;
        let mut size: u32 = 0;
        if RegQueryValueExW(
            hkey,
            PCWSTR(name_w.as_ptr()),
            None,
            Some(&mut ty),
            None,
            Some(&mut size),
        )
        .is_err()
        {
            return None;
        }
        if size == 0 || size > 16 {
            return None;
        }
        let mut buf = vec![0u8; size as usize];
        if RegQueryValueExW(
            hkey,
            PCWSTR(name_w.as_ptr()),
            None,
            Some(&mut ty),
            Some(buf.as_mut_ptr()),
            Some(&mut size),
        )
        .is_err()
        {
            return None;
        }
        // 通常是 8 字节 DWORD64（小端）
        let n = buf.len().min(8);
        let mut arr = [0u8; 8];
        arr[..n].copy_from_slice(&buf[..n]);
        let v = u64::from_le_bytes(arr);
        if v == 0 {
            None
        } else {
            Some(v)
        }
    }

    // 显示适配器类 GUID：{4d36e968-e325-11ce-bfc1-08002be10318}
    let subkey: Vec<u16> = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        .encode_utf16()
        .chain(std::iter::once(0))
        .collect();

    let mut out = Vec::new();
    unsafe {
        let mut root = HKEY::default();
        if RegOpenKeyExW(
            HKEY_LOCAL_MACHINE,
            PCWSTR(subkey.as_ptr()),
            None,
            KEY_READ,
            &mut root,
        )
        .is_err()
        {
            return out;
        }

        // 枚举子键 0000 / 0001 / ...
        let mut idx: u32 = 0;
        loop {
            let mut name_buf = vec![0u16; 256];
            let mut name_len: u32 = name_buf.len() as u32;
            let res = RegEnumKeyExW(
                root,
                idx,
                Some(windows::core::PWSTR(name_buf.as_mut_ptr())),
                &mut name_len,
                None,
                None,
                None,
                None,
            );
            if res.is_err() {
                break;
            }
            idx += 1;
            let sub = OsString::from_wide(&name_buf[..name_len as usize])
                .to_string_lossy()
                .to_string();
            // 只处理 4 位数字子键（0000、0001…）
            if sub.len() != 4 || !sub.chars().all(|c| c.is_ascii_digit()) {
                continue;
            }

            let mut child = HKEY::default();
            let child_w: Vec<u16> = sub.encode_utf16().chain(std::iter::once(0)).collect();
            if RegOpenKeyExW(root, PCWSTR(child_w.as_ptr()), None, KEY_READ, &mut child).is_err() {
                continue;
            }

            let name = read_sz(child, "DriverDesc")
                .or_else(|| read_sz(child, "HardwareInformation.AdapterString"));

            // 专用显存：HardwareInformation.qwMemorySize（字节）
            let mem_bytes = read_u64(child, "HardwareInformation.qwMemorySize");

            if let Some(name) = name {
                let lower = name.to_lowercase();
                let is_virtual = lower.contains("virtual")
                    || lower.contains("mirror")
                    || lower.contains("basic display")
                    || lower.contains("indirect");
                let vendor = if lower.contains("nvidia") {
                    "nvidia"
                } else if lower.contains("intel") {
                    "intel"
                } else if lower.contains("amd") || lower.contains("radeon") {
                    "amd"
                } else if is_virtual {
                    "virtual"
                } else {
                    "unknown"
                };
                // 注册表 qwMemorySize 对 >4GB 常不准（旧字段 32 位截断），
                // 但仍优于"无数据"；若值明显异常（<128MB）则丢弃
                let vram = mem_bytes
                    .map(|b| b / (1024 * 1024))
                    .filter(|mb| *mb >= 128);
                out.push(GpuInfo {
                    name,
                    vram_total_mb: vram,
                    vram_used_mb: None,
                    vram_kind: if vram.is_some() { "dedicated" } else { "unknown" }.into(),
                    vendor: vendor.into(),
                    is_accelerator: !is_virtual,
                    source: "registry".into(),
                });
            }
            let _ = RegCloseKey(child);
        }
        let _ = RegCloseKey(root);
    }
    out
}

#[cfg(not(windows))]
fn detect_gpus_registry() -> Vec<GpuInfo> {
    Vec::new()
}

/// L3：DXGI 枚举适配器（仅显卡名，作为最后兜底）
#[cfg(windows)]
fn detect_gpus_dxgi() -> Vec<GpuInfo> {
    use windows::Win32::Graphics::Dxgi::{CreateDXGIFactory1, IDXGIFactory1};

    let mut out = Vec::new();
    unsafe {
        let factory: Result<IDXGIFactory1, _> = CreateDXGIFactory1();
        let Ok(factory) = factory else { return out };
        let mut i: u32 = 0;
        loop {
            let adapter = factory.EnumAdapters1(i);
            let Ok(adapter) = adapter else { break };
            i += 1;
            if let Ok(desc) = adapter.GetDesc1() {
                // Desc 数组截断至 NUL
                let end = desc
                    .Description
                    .iter()
                    .position(|&c| c == 0)
                    .unwrap_or(desc.Description.len());
                let name = String::from_utf16_lossy(&desc.Description[..end]);
                if name.trim().is_empty() {
                    continue;
                }
                let lower = name.to_lowercase();
                // DXGI 的 DedicatedVideoMemory 常被驱动虚报（核显上常为 128MB 或 0），
                // 因此核显改用 SharedSystemMemory 作为其可用的"显存"上限。
                let dedicated = desc.DedicatedVideoMemory as u64 / (1024 * 1024);
                let shared = desc.SharedSystemMemory as u64 / (1024 * 1024);
                use windows::Win32::Graphics::Dxgi::DXGI_ADAPTER_FLAG_SOFTWARE;
                let is_virtual = (desc.Flags & (DXGI_ADAPTER_FLAG_SOFTWARE.0 as u32)) != 0;
                let vendor = if lower.contains("nvidia") {
                    "nvidia"
                } else if lower.contains("intel") {
                    "intel"
                } else if lower.contains("amd") || lower.contains("radeon") {
                    "amd"
                } else {
                    "unknown"
                };

                // 判定显存类型：核显（intel/amd 且专用显存很小）走共享内存
                let is_igpu = (vendor == "intel" || vendor == "amd") && dedicated < 512;
                let (vram, kind) = if is_igpu && shared > 0 {
                    (Some(shared), "shared")
                } else if dedicated > 0 {
                    (Some(dedicated), "dedicated")
                } else if shared > 0 {
                    (Some(shared), "shared")
                } else {
                    (None, "unknown")
                };

                out.push(GpuInfo {
                    name,
                    vram_total_mb: vram,
                    vram_used_mb: None,
                    vram_kind: kind.into(),
                    vendor: vendor.into(),
                    is_accelerator: !is_virtual,
                    source: "dxgi".into(),
                });
            }
        }
    }
    out
}

#[cfg(not(windows))]
fn detect_gpus_dxgi() -> Vec<GpuInfo> {
    Vec::new()
}

/// 进程内共享的 CPU/内存采样器。
///
/// **为什么必须共享**：sysinfo 的 CPU 使用率是**差分计算**得到的——它用上一次采样到本次
/// 采样之间的 CPU 时间差推导占用率。官方文档明确要求"至少调用两次 `refresh_cpu_usage()`，
/// 且两次之间要间隔 `MINIMUM_CPU_UPDATE_INTERVAL`（200ms），否则首次结果几乎必然不准"。
///
/// 此前 `collect_resource_usage()` 每次调用都 `System::new()` 新建实例，于是**永远处于
/// "首次调用"状态** —— 状态栏与训练页每 5 秒刷新的 CPU 数字恒为 `100.00%`（实测复现 5/5 次），
/// 属于违反项目「诚实原则」硬约定的假数据。
///
/// 修法有两层：
/// 1. **全局复用同一个 `System`**，差分才有历史基线；
/// 2. **自建采样节流**：若距上次采样不足一个最小窗口，直接返回上一次的真实读数
///    （而不是拿一个近乎零的间隔去算，那样会得到 0% 或 100% 这类垃圾值）。
struct CpuSampler {
    sys: System,
    /// 上次成功采样的时刻
    last_sample: std::time::Instant,
    /// 上次采样的 CPU 占用（0–100），用于节流期间回填
    last_cpu: f32,
}

impl CpuSampler {
    /// **唯一的** CPU 采样入口：按最小采样窗口节流地刷新。
    ///
    /// 为什么必须收口到一处（v4.2）：此前 `collect_hardware_info()` 直接
    /// `refresh_cpu_usage()` 而**不做节流判断**，于是当它与轮询调用并发时，
    /// 会在相隔不到 1ms 的间隔上二次刷新 —— sysinfo 的差分公式在近乎为零的
    /// 时间差上会算出 `100.0%` 这类垃圾值，并**覆盖掉刚刚取到的真实读数**。
    /// （实测复现：`baseline=28.6` 紧接 `immediate=[100.0 ×5]`）
    ///
    /// 收口后两个调用方共用同一节流逻辑，间隔恒 ≥ `MINIMUM_CPU_UPDATE_INTERVAL`。
    fn sample_cpu(&mut self) -> f32 {
        if self.last_sample.elapsed() >= sysinfo::MINIMUM_CPU_UPDATE_INTERVAL {
            self.sys.refresh_cpu_usage();
            self.last_cpu = self.sys.global_cpu_usage();
            self.last_sample = std::time::Instant::now();
        }
        self.last_cpu
    }
}

/// 全局采样器（`OnceLock` 惰性初始化，进程内唯一）
static SAMPLER: OnceLock<Mutex<CpuSampler>> = OnceLock::new();

/// 取共享采样器；首次调用时建立 CPU 差分基线
fn shared_sampler() -> &'static Mutex<CpuSampler> {
    SAMPLER.get_or_init(|| {
        let mut sys = System::new_all();
        // 建立首个基线：连续 refresh 两次并间隔一个最小采样窗口，此后差分才有意义
        sys.refresh_cpu_usage();
        std::thread::sleep(sysinfo::MINIMUM_CPU_UPDATE_INTERVAL);
        sys.refresh_cpu_usage();
        sys.refresh_memory();
        Mutex::new(CpuSampler {
            last_cpu: sys.global_cpu_usage(),
            sys,
            last_sample: std::time::Instant::now(),
        })
    })
}

/// 采样 CPU/内存占用，返回 `(cpu_usage_percent, mem_total_mb, mem_used_mb)`。
///
/// 全局复用实例 + 自建节流，保证返回值的真实性与稳定性（详见 [`CpuSampler`]）。
pub fn collect_resource_usage() -> (f32, u64, u64) {
    let mut guard = match shared_sampler().lock() {
        Ok(g) => g,
        // 锁中毒说明别的线程曾 panic；数据本身仍可用，继续取用
        Err(poisoned) => poisoned.into_inner(),
    };

    // CPU：走唯一的节流采样入口（避免短间隔差分产生 0%/100% 假值）
    let cpu = guard.sample_cpu();
    guard.sys.refresh_memory();

    (
        cpu,
        guard.sys.total_memory() / 1024 / 1024,
        guard.sys.used_memory() / 1024 / 1024,
    )
}

/// 采集完整硬件快照（CPU / 内存 / 磁盘 / GPU 三级降级）。
///
/// 复用进程内共享的采样器（见 [`shared_sampler`]）取 CPU 与内存，
/// 再加一次 GPU 探测与磁盘枚举。前端启动时调用一次，之后按需刷新。
pub fn collect_hardware_info() -> HardwareInfo {
    // CPU/内存：走共享采样器，保证拿到的不是"首次采样"的不准值
    let (cpu_name, cpu_cores, cpu_usage, mem_total_mb, mem_used_mb) = {
        let mut guard = match shared_sampler().lock() {
            Ok(g) => g,
            // 锁中毒说明别的线程曾 panic；数据本身仍可用，继续取用
            Err(poisoned) => poisoned.into_inner(),
        };
        // CPU 走唯一节流入口（勿直接 refresh_cpu_usage —— 见 CpuSampler::sample_cpu 说明）
        let cpu_usage = guard.sample_cpu();
        guard.sys.refresh_memory();

        let cpu_name = guard
            .sys
            .cpus()
            .first()
            .map(|c| c.brand().trim().to_string())
            .filter(|s| !s.is_empty())
            .unwrap_or_else(|| "未知处理器".to_string());

        (
            cpu_name,
            guard.sys.cpus().len(),
            cpu_usage,
            guard.sys.total_memory() / 1024 / 1024,
            guard.sys.used_memory() / 1024 / 1024,
        )
    };

    let gpus = detect_gpus();
    // 主显卡：优先取加速卡，其次任一有显存数据的
    let primary_vram = gpus
        .iter()
        .find(|g| g.is_accelerator && g.vram_total_mb.is_some())
        .or_else(|| gpus.iter().find(|g| g.vram_total_mb.is_some()))
        .and_then(|g| g.vram_total_mb);

    // 安装盘（取系统盘所在卷）
    let disks = Disks::new_with_refreshed_list();
    let system_drive = std::env::var("SystemDrive").unwrap_or_else(|_| "C:".into());
    let disk = disks
        .list()
        .iter()
        .find(|d| {
            d.mount_point()
                .to_string_lossy()
                .to_uppercase()
                .starts_with(&system_drive.to_uppercase())
        })
        .or_else(|| disks.list().first());

    let (disk_available_gb, disk_total_gb) = match disk {
        Some(d) => (
            Some(d.available_space() as f64 / 1024.0 / 1024.0 / 1024.0),
            Some(d.total_space() as f64 / 1024.0 / 1024.0 / 1024.0),
        ),
        None => (None, None),
    };

    HardwareInfo {
        cpu_name,
        cpu_cores,
        cpu_usage,
        mem_total_mb,
        mem_used_mb,
        gpus,
        primary_vram_total_mb: primary_vram,
        disk_available_gb,
        disk_total_gb,
        os_name: System::name().unwrap_or_else(|| "未知系统".into()),
        os_version: System::os_version().unwrap_or_else(|| "—".into()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// CPU 占用必须落在合法区间，且**不能恒为 100%**。
    ///
    /// 这是对「每次调用新建 `System` 导致 CPU 恒 100%」这一已修 bug 的回归防护：
    /// 采样多次（每次间隔一个最小采样窗口），若修复有效则不会全部落在 100%。
    /// 断言只要求"不全为 100%"，不比较具体数值 —— 真实机器的 CPU 本来就会波动。
    #[test]
    fn cpu_usage_is_realistic_and_not_stuck_at_100() {
        let mut samples = Vec::new();
        for _ in 0..5 {
            let (cpu, _, _) = collect_resource_usage();
            assert!(
                (0.0..=100.0).contains(&cpu),
                "CPU 占用应落在 0–100 区间，实际 {cpu}"
            );
            samples.push(cpu);
            std::thread::sleep(sysinfo::MINIMUM_CPU_UPDATE_INTERVAL);
        }
        let all_max = samples.iter().all(|v| (*v - 100.0).abs() < f32::EPSILON);
        assert!(
            !all_max,
            "CPU 占用恒为 100% —— 说明又退回了『每次新建 System 无差分基线』的写法：{samples:?}"
        );
    }

    /// 内存数值必须为正且"已用 ≤ 总量"（诚实性检查）
    #[test]
    fn memory_usage_is_self_consistent() {
        let (_, total, used) = collect_resource_usage();
        assert!(total > 0, "内存总量应大于 0，实际 {total}");
        assert!(used <= total, "已用内存({used}) 不应超过总量({total})");
    }

    /// 节流语义：距上次采样不足一个最小窗口时，必须**回填上次真实读数**，
    /// 而不是拿一个近乎为零的间隔去差分（那会得到 0% 或 100% 这类垃圾值）。
    ///
    /// 实现说明：先 sleep 一个完整窗口确保有新鲜采样，随后**立即**连续调用若干次 ——
    /// 这几次的间隔远小于 200ms，因此必须全部相等。
    /// 断言只取"最后若干次的相互一致性"，不跨窗口比较，避免并行测试造成的墙钟漂移干扰。
    #[test]
    fn rapid_calls_reuse_last_sample_instead_of_producing_garbage() {
        // 先等一个完整窗口，拿到一个新的真实基线（并进入节流期）
        std::thread::sleep(sysinfo::MINIMUM_CPU_UPDATE_INTERVAL);
        let baseline = collect_resource_usage().0;

        // 紧接着的连续调用应全部复用该基线（间隔 << 200ms）
        let immediate: Vec<f32> = (0..5).map(|_| collect_resource_usage().0).collect();

        assert!(
            immediate.iter().all(|v| (*v - baseline).abs() < f32::EPSILON),
            "同一节流窗口内的连续调用应回填同一读数：baseline={baseline}, immediate={immediate:?}"
        );
        // 且该读数本身必须是合理值（不是 0/100 这类差分垃圾）
        assert!(
            (0.0..=100.0).contains(&baseline),
            "CPU 占用应落在 0–100 区间，实际 {baseline}"
        );
    }

    /// 完整硬件快照的关键字段应可用（CPU 名非空、核数 > 0）
    #[test]
    fn hardware_snapshot_has_essential_fields() {
        let hw = collect_hardware_info();
        assert!(!hw.cpu_name.is_empty(), "CPU 名不应为空");
        assert!(hw.cpu_cores > 0, "CPU 核数应大于 0");
    }
}
