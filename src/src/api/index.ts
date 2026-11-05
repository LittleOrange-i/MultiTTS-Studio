/**
 * 前后端接口层（src/api）—— 唯一允许直接调用 Tauri IPC 的地方。
 *
 * 设计要点：
 * 1. **浏览器态优雅降级**：在 `npm run dev`（纯浏览器）下没有 Tauri 运行时，
 *    此时返回语义明确的"未检测到"结果，而不是伪造数据。UI 据此显示真实空状态。
 * 2. **单一数据源**：所有硬件/引擎/素材/音色数据都从这里取，组件不再持有 mock。
 * 3. 类型与 Rust 侧 serde 结构一一对应（见 src-tauri/src/hardware.rs、assets.rs）。
 */

/** 是否运行在 Tauri 运行时（浏览器开发态为 false） */
export const isTauri = (): boolean =>
  typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

/** 懒加载 invoke，浏览器态返回 null 以避免打包体积与报错 */
async function getInvoke() {
  if (!isTauri()) return null;
  const mod = await import("@tauri-apps/api/core");
  return mod.invoke;
}

/**
 * 统一的调用封装。
 * 浏览器态返回 `fallback`（调用方须提供一个语义正确的"空/未知"值，绝不可编造数据）。
 */
async function call<T>(
  cmd: string,
  args: Record<string, unknown> | undefined,
  fallback: T,
): Promise<T> {
  const invoke = await getInvoke();
  if (!invoke) return fallback;
  try {
    return await invoke<T>(cmd, args);
  } catch (err) {
    console.error(`[api] ${cmd} 调用失败：`, err);
    return fallback;
  }
}

// ============================================================
// 类型定义（与 Rust serde 结构对齐）
// ============================================================

export interface GpuInfo {
  name: string;
  vram_total_mb: number | null;
  vram_used_mb: number | null;
  /** dedicated=独显显存 / shared=核显共享内存 / unknown */
  vram_kind: "dedicated" | "shared" | "unknown" | string;
  vendor: string;
  is_accelerator: boolean;
  /** 数据来源：nvidia-smi / registry / dxgi / registry+dxgi */
  source: string;
}

export interface HardwareInfo {
  cpu_name: string;
  cpu_cores: number;
  cpu_usage: number;
  mem_total_mb: number;
  mem_used_mb: number;
  gpus: GpuInfo[];
  primary_vram_total_mb: number | null;
  disk_available_gb: number | null;
  disk_total_gb: number | null;
  os_name: string;
  os_version: string;
}

export interface EngineStatus {
  id: string;
  installed: boolean;
  running: boolean;
  size_mb: number | null;
  path: string | null;
  license: string;
  recommend_vram_gb: number;
  /** 检测依据说明（人话，展示给用户"凭什么叫未安装"） */
  detection: string;
}

export interface MaterialItem {
  id: string;
  name: string;
  path: string;
  size_bytes: number;
  duration_sec: number | null;
  format: string;
  sample_rate: number | null;
  channels: number | null;
  health: "ok" | "long" | "unreadable" | string;
  health_note: string;
}

export interface VoiceAsset {
  id: string;
  name: string;
  platform: string;
  created_at: string;
  ref_audio: string | null;
  description: string | null;
  avatar: string | null;
}

// ============================================================
// 浏览器态的空值（语义为"未检测到"，非 mock 数据）
// ============================================================

/** 未检测到硬件时的占位：所有字段明确表达"未知"，UI 据此显示"检测中/不可用" */
export const EMPTY_HARDWARE: HardwareInfo = {
  cpu_name: "",
  cpu_cores: 0,
  cpu_usage: 0,
  mem_total_mb: 0,
  mem_used_mb: 0,
  gpus: [],
  primary_vram_total_mb: null,
  disk_available_gb: null,
  disk_total_gb: null,
  os_name: "",
  os_version: "",
};

// ============================================================
// 对外 API
// ============================================================

/** 采集完整硬件快照（真实 GPU/CPU/内存/磁盘检测） */
export function fetchHardwareInfo(): Promise<HardwareInfo> {
  return call<HardwareInfo>("get_hardware_info", undefined, EMPTY_HARDWARE);
}

/** 轻量资源占用轮询：[cpuUsage%, memTotalMB, memUsedMB] */
export function fetchResourceUsage(): Promise<[number, number, number]> {
  return call<[number, number, number]>("get_resource_usage", undefined, [0, 0, 0]);
}

/** 检测全部引擎安装状态（真实扫描引擎目录） */
export function fetchEngineStatus(): Promise<EngineStatus[]> {
  return call<EngineStatus[]>("get_engine_status", undefined, []);
}

/** 扫描素材库目录（真实文件清单） */
export function fetchMaterials(): Promise<MaterialItem[]> {
  return call<MaterialItem[]>("scan_materials", undefined, []);
}

/** 读取音色资产（文件不存在返回空数组） */
export function fetchVoices(): Promise<VoiceAsset[]> {
  return call<VoiceAsset[]>("get_voices", undefined, []);
}

/** 新增/覆盖音色并落盘 */
export function createVoice(voice: VoiceAsset): Promise<VoiceAsset[]> {
  return call<VoiceAsset[]>("add_voice", { voice }, []);
}

/** 删除音色并落盘 */
export function deleteVoice(id: string): Promise<VoiceAsset[]> {
  return call<VoiceAsset[]>("remove_voice", { id }, []);
}

/** 应用数据目录（展示"文件存哪儿"） */
export function fetchAppDataDir(): Promise<string> {
  return call<string>("get_app_data_dir", undefined, "");
}

// ============================================================
// 展示格式化（纯函数，供组件复用）
// ============================================================

/** 字节 → 人话体积 */
export function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return "—";
  if (bytes < 1024) return `${bytes}B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)}KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)}MB`;
  return `${(bytes / 1024 / 1024 / 1024).toFixed(2)}GB`;
}

/** 秒 → mm:ss（未知返回 "—"） */
export function formatDuration(sec: number | null): string {
  if (sec === null || sec === undefined || !isFinite(sec) || sec <= 0) return "—";
  const t = Math.round(sec);
  const m = Math.floor(t / 60);
  const s = t % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

/**
 * 显存描述（诚实措辞）。
 * 核显的"显存"实为共享内存上限，必须区别对待，否则会误导用户以为有 16GB 专用显存。
 */
export function describeVram(gpu: GpuInfo | undefined): string {
  if (!gpu) return "未检测到显卡";
  if (gpu.vram_total_mb === null) return "显存未知";
  const gb = (gpu.vram_total_mb / 1024).toFixed(1);
  return gpu.vram_kind === "shared" ? `共享内存 ${gb}GB` : `显存 ${gb}GB`;
}

/** 显存是否达到建议值（仅影响提示，不构成准入） */
export function meetsRecommendedVram(
  hw: HardwareInfo,
  recommendGb: number,
): boolean | null {
  if (hw.primary_vram_total_mb === null) return null; // 未知 → 不判断
  return hw.primary_vram_total_mb / 1024 >= recommendGb;
}
