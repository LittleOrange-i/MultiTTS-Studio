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

/**
 * 严格调用：Tauri 态下失败直接抛出，供「下载 / 迁移」这类
 * 必须让用户看到真实错误（如"该镜像未收录"）的场景使用。
 * 浏览器态仍返回 fallback —— 与 `call()` 的降级约定保持一致。
 */
async function callStrict<T>(
  cmd: string,
  args: Record<string, unknown> | undefined,
  fallback: T,
): Promise<T> {
  const invoke = await getInvoke();
  if (!invoke) return fallback;
  return await invoke<T>(cmd, args);
}

/**
 * 动态构造 Tauri Channel（进度推送用）。
 * Channel 是命令参数，走 invoke 通道，无需 event 插件或额外权限；
 * 浏览器态返回 undefined，命令退化为无进度回调。
 */
async function makeChannel<T>(onMessage: (msg: T) => void): Promise<unknown> {
  if (!isTauri()) return undefined;
  const { Channel } = await import("@tauri-apps/api/core");
  const channel = new Channel<T>();
  channel.onmessage = onMessage;
  return channel;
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
  /**
   * **是否已安装**（v4.6 修正语义：= 有可用资产，
   * 即「引擎代码目录存在」**或**「权重已下载」）。
   *
   * ⚠️ 此前仅表示"`engines/<id>` 目录存在"，而全仓没有任何代码会创建它
   * （权重全落在 `models/`）→ 权重下完后仍为 `false`，
   * UI 显示"未安装"且侧栏状态点不亮。**勿再把它当"引擎代码"用** ——
   * 需要区分代码包时读 `code_installed`。
   */
  installed: boolean;
  /** **引擎代码**是否已放置（`engines/<id>` 目录存在）；体积显示应回退到权重体积 */
  code_installed: boolean;
  running: boolean;
  size_mb: number | null;
  path: string | null;
  license: string;
  recommend_vram_gb: number;
  /** 模型权重是否已下载（任意格式，判定依据：完成标记存在） */
  weights_installed: boolean;
  /** 权重目录（目录不存在为 null） */
  weights_path: string | null;
  /** 权重完整下载后的占盘（MB），未下载为 null */
  weights_size_mb: number | null;
  /** **推理可用**的权重是否就绪（ONNX 路线要求目录里真的有 .onnx 图） */
  inference_weights_ready: boolean;
  /**
   * **微调训练权重**是否就绪（仅 offline 有意义）：melo checkpoint.pth +
   * config.json 落在 models/melo-train/ 或 offline 权重目录内。
   * 与推理 ONNX 是两份独立资产；其它引擎恒 false。
   */
  train_weight_ready: boolean;
  /** 权重情况的人话说明（如"已有权重但缺少 ONNX 图"） */
  weights_note: string;
  /** 检测依据说明（人话，展示给用户"凭什么叫未安装"） */
  detection: string;
  /** **是否支持纯 CPU 推理**（无独显用户据此判断可用性） */
  cpu_capable: boolean;
  /** CPU 可用性的人话说明 */
  cpu_note: string;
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

/** 权重下载镜像（与 Rust DownloadMirror 的 kebab-case 序列化对齐） */
export type DownloadMirror = "modelscope" | "huggingface" | "hf-mirror";

/** 应用设置（数据目录 + 下载镜像 + 代理 + 分片策略） */
export interface Settings {
  /** 自定义数据目录；null = 使用默认（桌面/MultiTTS-Studio） */
  data_dir: string | null;
  download_mirror: DownloadMirror;
  /** 取消/中断下载时是否保留已下载分片（默认 true，便于续传） */
  keep_partial_downloads: boolean;
  /**
   * 代理**总开关**（默认 false）。
   * 关闭时不使用任何代理：不读环境变量、不读系统代理、不探测本机端口。
   */
  proxy_enabled: boolean;
  /** 是否自动使用系统代理（环境变量 → Windows Internet 设置）；仅总开关开启时生效 */
  use_system_proxy: boolean;
  /** 是否自动探测本机常见代理端口；仅总开关开启时生效，默认关闭 */
  auto_detect_proxy: boolean;
  /** 手动代理地址（如 http://127.0.0.1:7890）；填写后优先于系统代理 */
  proxy_url: string | null;
  /** 旧数据迁移已完成的目标目录（非空即不再提示迁移） */
  legacy_migrated_to: string | null;
  /**
   * 参考音频自动降噪 + 合成产物后处理（默认 true）。
   * IndexTTS-2.5 自身不降噪，参考音频里的背景声会被克隆进试听样例与训练语料。
   */
  denoise_enabled: boolean;
  /**
   * 音色对齐（默认 true）：多种子候选择优 + 零相位限幅频谱包络 EQ，
   * 把生成语音的厚度/明亮度/共振特征拉回参考音频，抑制零样本克隆的音色偏移。
   */
  timbre_match_enabled: boolean;
}

/** 代理解析详情：说明"为什么最终是（或不是）这个地址" */
export interface ProxyResolution {
  /** 总开关是否开启 */
  enabled: boolean;
  /** 最终生效的代理地址（null = 直连） */
  effective: string | null;
  /** 命中来源：manual / env / system / auto-detect / disabled / none */
  source: string;
  /** 人话说明 */
  note: string;
}

/** 代理连通性测试结果（真实请求所得） */
export interface ProxyTestResult {
  /** 是否连通成功 */
  ok: boolean;
  /** 被测试的目标 URL */
  target: string;
  /** 实际使用的代理（null = 直连） */
  proxy: string | null;
  /** HTTP 状态码（连上但非 2xx 也会记录） */
  status: number | null;
  /** 耗时（毫秒） */
  elapsed_ms: number;
  /** 人话结论 */
  message: string;
}

/** 数据目录迁移报告（真实统计，供用户核对"到底迁了什么"） */
export interface MigrateReport {
  /** 迁移源目录；null = 没有可迁移的源 */
  source: string | null;
  target: string;
  /** 实际复制的文件数 */
  files_copied: number;
  /** 实际复制的字节数 */
  bytes_copied: number;
  /** 是否跳过迁移（选了"仅切换不迁移"，或没有源） */
  skipped: boolean;
  /** 人话结论 */
  message: string;
}

/** 数据目录切换的返回：设置 + 迁移报告 + 是否仍需提示旧数据 */
export interface DataDirResult {
  settings: Settings;
  report: MigrateReport;
  /** 迁移后是否仍需提示旧数据（迁移成功应为 false） */
  legacy_pending: boolean;
}

/** 当前镜像下某引擎的可下载状态 */
export interface DownloadCatalogItem {
  engine_id: string;
  mirror: string;
  available: boolean;
  repo: string | null;
  note: string;
}

/** 权重下载进度事件（按 kind 判别） */
export type DownloadEvent =
  | { kind: "started"; engine_id: string; files_total: number; bytes_total: number }
  | { kind: "file_start"; path: string; index: number; files_total: number }
  | {
      kind: "progress";
      bytes_done: number;
      bytes_total: number;
      files_done: number;
      files_total: number;
      percent: number;
    }
  | { kind: "file_done"; path: string; skipped: boolean }
  | { kind: "finished"; engine_id: string }
  | { kind: "error"; message: string };

/** 数据目录迁移进度事件（按 kind 判别） */
export type MigrateEvent =
  | { kind: "scanning"; files_total: number; bytes_total: number }
  | {
      kind: "progress";
      bytes_done: number;
      bytes_total: number;
      files_done: number;
      files_total: number;
      percent: number;
    }
  | { kind: "finished" };

/** 某引擎的运行时状态（全部来自真实文件检测） */
export interface EngineEnvStatus {
  engine_id: string;
  /** 是否全部就绪（可开始合成） */
  ready: boolean;
  uv_ready: boolean;
  python_ready: boolean;
  venv_ready: boolean;
  deps_ready: boolean;
  weights_ready: boolean;
  /** 使用的环境标识（未接入的引擎为 null） */
  env_id: string | null;
  env_label: string | null;
  env_dir: string;
  runtime_dir: string;
  weights_dir: string;
  /** 环境里实际安装的 PyTorch 构建（环境未建或未装 torch 时为 null） */
  torch: TorchBuild | null;
  note: string;
}

/** 环境里实际安装的 PyTorch 构建（后端纯文件解析 torch/version.py 得出） */
export interface TorchBuild {
  /** 例如 "2.14.1+cpu" / "2.8.0+cu128" */
  version: string;
  /** CUDA 构建的目标版本（如 "12.8"）；CPU 构建为 null */
  cuda: string | null;
}

/** GPU 推理加速（ONNX Runtime · CUDA 13）的下载入口 */
export interface GpuAccelLinks {
  driver: string;
  cuda_toolkit: string;
  cuda_toolkit_direct: string;
  cudnn: string;
  cudnn_direct: string;
  onnxruntime_gpu: string;
  torch_cu130: string;
}

/**
 * GPU 推理加速引导。
 *
 * 只描述**怎么装**，不假装已装：ORT 是否真的启用 CUDA EP 由引擎侧
 * `python -m mtts_engine gpu-check` 实测（available ≠ usable）。
 */
export interface GpuAccelGuide {
  cuda_version: string;
  cudnn_version: string;
  ort_gpu_version: string;
  ort_gpu_spec: string;
  torch_cu130_spec: string;
  driver_min: number;
  /** nvidia-smi 实测驱动版本；无 N 卡 / 不可用时 null */
  driver_version: string | null;
  driver_ok: boolean;
  has_nvidia: boolean;
  links: GpuAccelLinks;
  /** 按顺序执行的安装步骤（命令 + 验证） */
  steps: string[];
  /** 需要用户知道的边界与坑 */
  notes: string[];
}

/** 单个引擎环境（隔离与共用情况） */
export interface EngineEnvInfo {
  id: string;
  label: string;
  python: string;
  packages: string[];
  /** 官方源码仓库（源码安装路线的环境才有） */
  source_repo: string | null;
  /** 共用该环境的引擎 */
  engines: string[];
  path: string;
  ready: boolean;
  size_mb: number | null;
  /** 环境里实际安装的 PyTorch 构建（CPU/GPU）；无法判定时为 null */
  torch: TorchBuild | null;
}

/** 运行时安装进度事件（按 kind 判别） */
export type RuntimeEvent =
  | { kind: "stage"; stage: string; message: string }
  | {
      kind: "progress";
      /** 已下载字节（后端已做**单调化**，可直接驱动进度条） */
      downloaded: number;
      /**
       * 总量字节。
       *
       * ⚠️ 这是"**已播报体积的项**之和"，会随日志推进而变大
       * （uv 并行下载，部分包不报体积）。故**应直接使用 `percent`**，
       * 不要用 `downloaded / total` 重算 —— 会在 total 突变时产生回退。
       */
      total: number;
      /** 百分比（0–100，后端已保证单调不减且不超 100） */
      percent: number;
      /** 来源：`uv` = uv 自身组件下载；`deps` = 依赖包下载（文案不同） */
      source: "uv" | "deps";
    }
  | { kind: "log"; line: string }
  | { kind: "done"; ok: boolean; message: string };

/** 合成结果 */
export interface SynthResult {
  out_path: string;
  elapsed_ms: number;
}

/** 合成进度事件（按 kind 判别） */
export type SynthEvent =
  | { kind: "log"; line: string }
  /** 推理步数进度（0-100，来自子进程 tqdm 进度条帧 —— 真实步数，非估算） */
  | { kind: "progress"; percent: number }
  | { kind: "done"; out_path: string; elapsed_ms: number };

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

/** 未读到设置时的默认值（与 Rust `Settings::default()` 对齐） */
export const EMPTY_SETTINGS: Settings = {
  data_dir: null,
  download_mirror: "modelscope",
  keep_partial_downloads: true,
  // 代理总开关默认关闭 —— 不替用户决定"要不要走代理"
  proxy_enabled: false,
  use_system_proxy: true,
  auto_detect_proxy: false,
  proxy_url: null,
  legacy_migrated_to: null,
  // 自动降噪默认开启 —— 参考音频的背景声会被 IndexTTS 当作音色克隆
  denoise_enabled: true,
  // 音色对齐默认开启 —— 修掉零样本克隆的变薄/变亮/音区漂移
  timbre_match_enabled: true,
};

/** 未检测到运行时时的占位：全部「未就绪」，不伪造任何"已安装" */
export const EMPTY_ENV_STATUS: EngineEnvStatus = {
  engine_id: "",
  ready: false,
  uv_ready: false,
  python_ready: false,
  venv_ready: false,
  deps_ready: false,
  weights_ready: false,
  env_id: null,
  env_label: null,
  env_dir: "",
  runtime_dir: "",
  weights_dir: "",
  torch: null,
  note: "",
};

/**
 * GPU 加速引导的浏览器态占位：版本/链接与后端常量保持一致
 * （`runtime.rs` 与 `engine/mtts_engine/gpu.py` 是同一组事实）。
 */
export const EMPTY_GPU_ACCEL_GUIDE: GpuAccelGuide = {
  cuda_version: "13.0",
  cudnn_version: "9.29.0.40",
  ort_gpu_version: "1.31.0",
  ort_gpu_spec: "onnxruntime-gpu[cuda,cudnn]==1.31.0",
  torch_cu130_spec: "torch==2.9.1+cu130 torchaudio==2.9.1+cu130",
  driver_min: 580,
  driver_version: null,
  driver_ok: false,
  has_nvidia: false,
  links: {
    driver: "https://www.nvidia.cn/Download/index.aspx?lang=cn",
    cuda_toolkit:
      "https://developer.nvidia.com/cuda-13-0-0-download-archive?target_os=Windows&target_arch=x86_64&target_version=11&target_type=exe_local",
    cuda_toolkit_direct:
      "https://developer.download.nvidia.com/compute/cuda/13.0.0/local_installers/cuda_13.0.0_windows.exe",
    cudnn: "https://developer.nvidia.com/cudnn-downloads",
    cudnn_direct:
      "https://developer.download.nvidia.com/compute/cudnn/redist/cudnn/windows-x86_64/cudnn-windows-x86_64-9.29.0.40_cuda13-archive.zip",
    onnxruntime_gpu: "https://pypi.org/project/onnxruntime-gpu/1.31.0/",
    torch_cu130: "https://download.pytorch.org/whl/cu130",
  },
  steps: [],
  notes: [],
};

// ============================================================
// 对外 API
// ============================================================

/** 采集完整硬件快照（真实 GPU/CPU/内存/磁盘检测） */
export function fetchHardwareInfo(): Promise<HardwareInfo> {
  return call<HardwareInfo>("get_hardware_info", undefined, EMPTY_HARDWARE);
}

/** GPU 推理加速引导（ONNX Runtime · CUDA 13）：版本、驱动实测、下载链接、安装步骤 */
export function fetchGpuAccelGuide(): Promise<GpuAccelGuide> {
  return call<GpuAccelGuide>("gpu_accel_guide", undefined, EMPTY_GPU_ACCEL_GUIDE);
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

/** 把本地音频/视频导入素材库（真实复制落盘），返回最新清单 */
export function importMaterial(srcPath: string): Promise<MaterialItem[]> {
  return callStrict<MaterialItem[]>("import_material", { srcPath }, []);
}

/**
 * 从素材库移除一个素材（真实删除文件），返回最新清单。
 *
 * 只接受 `id`（由扫描生成）而非路径 —— 后端会校验目标确实位于素材库目录内，
 * 避免越界删除。
 */
export function removeMaterial(id: string): Promise<MaterialItem[]> {
  return callStrict<MaterialItem[]>("remove_material", { id }, []);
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

/** 默认数据目录（桌面/MultiTTS-Studio），供设置页展示"默认位置" */
export function fetchDefaultDataDir(): Promise<string> {
  return call<string>("get_default_data_dir", undefined, "");
}

/** 旧版本数据目录（存在且有数据时返回），用于提示迁移 */
export function fetchLegacyDataDir(): Promise<string | null> {
  return call<string | null>("get_legacy_data_dir", undefined, null);
}

/** 读取应用设置（数据目录 + 下载镜像） */
export function fetchSettings(): Promise<Settings> {
  return call<Settings>("get_settings", undefined, EMPTY_SETTINGS);
}

/** 设置权重下载镜像（失败抛出真实原因） */
export function updateDownloadMirror(mirror: DownloadMirror): Promise<Settings | null> {
  return callStrict<Settings | null>("set_download_mirror", { mirror }, null);
}

/** 设置"取消下载时是否保留已下载分片"的默认策略 */
export function updateKeepPartialDownloads(keep: boolean): Promise<Settings | null> {
  return callStrict<Settings | null>("set_keep_partial_downloads", { keep }, null);
}

/** 开关「参考音频自动降噪 + 合成产物后处理」（默认开启） */
export function updateDenoiseEnabled(enabled: boolean): Promise<Settings | null> {
  return callStrict<Settings | null>("set_denoise_enabled", { enabled }, null);
}

/** 开关「音色对齐」（默认开启；候选择优 + 零相位限幅包络 EQ） */
export function updateTimbreMatchEnabled(enabled: boolean): Promise<Settings | null> {
  return callStrict<Settings | null>("set_timbre_match_enabled", { enabled }, null);
}

/** 设置网络代理（proxyUrl 为空 = 不使用手动代理，转用系统代理） */
export function updateProxy(
  proxyUrl: string | null,
  useSystemProxy: boolean,
): Promise<Settings | null> {
  return callStrict<Settings | null>("set_proxy", { proxyUrl, useSystemProxy }, null);
}

/**
 * 代理**总开关**。关闭时完全不使用任何代理
 * （不读环境变量、不读系统代理、不探测本机端口）。
 */
export function updateProxyEnabled(enabled: boolean): Promise<Settings | null> {
  return callStrict<Settings | null>("set_proxy_enabled", { enabled }, null);
}

/** 是否自动探测本机常见代理端口（关闭可避免"意外指向某个监听端口"） */
export function updateAutoDetectProxy(enabled: boolean): Promise<Settings | null> {
  return callStrict<Settings | null>("set_auto_detect_proxy", { enabled }, null);
}

/** 当前实际生效的代理地址（用于确认"有没有被代理到"） */
export function fetchEffectiveProxy(): Promise<string | null> {
  return call<string | null>("get_effective_proxy", undefined, null);
}

/** 代理解析详情（含来源，用于解释"为什么是这个地址"） */
export function fetchProxyResolution(): Promise<ProxyResolution> {
  return call<ProxyResolution>("get_proxy_resolution", undefined, {
    enabled: false,
    effective: null,
    source: "disabled",
    note: "未检测到设置（浏览器预览态）",
  });
}

/** 「测试连接」默认指向的目标 URL —— 即当前镜像的真实端点（用户真正要访问的源） */
export function fetchProxyTestUrl(): Promise<string> {
  return call<string>("get_proxy_test_url", undefined, "");
}

/**
 * **真实**测试代理连通性：对目标源发起经代理的 HTTP 请求。
 * 失败（连不上）时返回 `ok: false` 而非抛错，便于 UI 展示失败原因。
 */
export function testProxy(testUrl: string): Promise<ProxyTestResult> {
  return callStrict<ProxyTestResult>("test_proxy", { testUrl }, {
    ok: false,
    target: testUrl,
    proxy: null,
    status: null,
    elapsed_ms: 0,
    message: "浏览器预览态无法执行真实网络测试，请通过桌面应用操作",
  });
}

/** 当前镜像下的下载能力清单（只做本地判定，不联网） */
export function fetchDownloadCatalog(): Promise<DownloadCatalogItem[]> {
  return call<DownloadCatalogItem[]>("get_download_catalog", undefined, []);
}

/**
 * 切换数据目录（可选迁移旧数据）；迁移进度通过回调推送，失败抛出真实原因。
 * 返回**真实迁移统计**（复制了多少文件/字节），供 UI 告知用户实际结果。
 */
export async function setDataDir(
  newDir: string,
  migrate: boolean,
  onEvent?: (e: MigrateEvent) => void,
): Promise<DataDirResult> {
  const channel = await makeChannel<MigrateEvent>((e) => onEvent?.(e));
  const fallback: DataDirResult = {
    settings: EMPTY_SETTINGS,
    report: {
      source: null,
      target: newDir,
      files_copied: 0,
      bytes_copied: 0,
      skipped: true,
      message: "浏览器预览态不执行迁移",
    },
    legacy_pending: false,
  };
  return callStrict<DataDirResult>("set_data_dir", { newDir, migrate, onEvent: channel }, fallback);
}

/** 下载某引擎权重；进度通过回调推送，失败抛出真实原因（如"该镜像未收录"） */
export async function downloadEngineWeights(
  engineId: string,
  taskId: string,
  onEvent: (e: DownloadEvent) => void,
): Promise<void> {
  const channel = await makeChannel<DownloadEvent>(onEvent);
  await callStrict<null>("download_engine_weights", { engineId, taskId, onEvent: channel }, null);
}

/** 只补齐 melo 微调训练权重（checkpoint.pth + config.json，约 208MB → models/melo-train/），复用下载进度事件 */
export async function fetchOfflineTrainingWeight(
  taskId: string,
  onEvent: (e: DownloadEvent) => void,
): Promise<void> {
  const channel = await makeChannel<DownloadEvent>(onEvent);
  await callStrict<null>("fetch_offline_training_weight", { taskId, onEvent: channel }, null);
}

/** 取消进行中的下载任务（keepPartial 决定是否保留已下载分片；失败可忽略：任务可能已结束） */
export async function cancelEngineDownload(
  taskId: string,
  keepPartial?: boolean,
): Promise<void> {
  await call<null>("cancel_engine_download", { taskId, keepPartial: keepPartial ?? null }, null);
}

/** 查询某引擎的运行环境状态（uv / Python / 环境 / 依赖 / 权重，真实文件检测） */
export function fetchEngineEnvStatus(engineId: string): Promise<EngineEnvStatus> {
  return call<EngineEnvStatus>(
    "get_engine_env_status",
    { engineId },
    { ...EMPTY_ENV_STATUS, engine_id: engineId },
  );
}

/** 列出全部引擎环境（隔离与共用情况、占用空间） */
export function fetchEngineEnvs(): Promise<EngineEnvInfo[]> {
  return call<EngineEnvInfo[]>("list_engine_envs", undefined, []);
}

/** 删除某个引擎环境目录（释放空间）；相同依赖的引擎共用同一环境，删除会影响所有使用者 */
export async function removeEngineEnv(envId: string): Promise<void> {
  await callStrict<null>("remove_engine_env", { envId }, null);
}

// ============================================================
// 离线语音包（组包 / 导入 / 校验）
// 格式依据见 docs/深度逆向报告；开发计划见 docs/开发文档-未实现功能与开发计划.md
// ============================================================

/** 打包事件（按 kind 判别；字段名与 Rust `PackEvent` 一一对应） */
export type PackEvent =
  | { kind: "stage"; stage: string; message: string }
  | {
      kind: "progress";
      /** 已处理字节 */
      done: number;
      /** 总字节（打包前扫描得到，精确） */
      total: number;
      /** 百分比（0–100） */
      percent: number;
      /** 当前处理的文件（人话展示） */
      current: string;
    }
  | { kind: "done"; out_path: string; files: number; bytes: number };

/** 打包请求（字段名与 Rust `PackRequest` 一一对应） */
export interface PackRequest {
  /** 音色展示名（决定 zip 文件名与 README 文案） */
  voice_name: string;
  /** 音色代号（= 模型目录名，MultiTTS 内部标识） */
  voice_code: string;
  /** 引擎代号（config.yaml 顶层键） */
  engine_code: string;
  /** 模型目录绝对路径 */
  model_dir: string;
  /** 头像文件绝对路径（可选） */
  avatar_path: string | null;
  /** 采样率（跟随模型）；传 0 由后端读 ONNX metadata 自动判定 */
  sample_rate: number;
  /** 多说话人模型里的 sid；声纹适配包必须传（新音色烘焙在最后一行） */
  speaker_id?: string | null;
  /** 构建质量门禁结果；false 时后端拒绝打包（2026-12-12 Phase 0） */
  quality_ok?: boolean | null;
  /** 性别 0 女 / 1 男 */
  gender: number;
  /** 描述（可选） */
  desc: string | null;
  /** 输出目录（zip 落在这里） */
  out_dir: string;
}

/** 校验项严重级别 */
export type Severity = "error" | "warning";

/** 一条校验结果 */
export interface CheckItem {
  id: string;
  severity: Severity;
  message: string;
  passed: boolean;
}

/** 校验报告 */
export interface ValidationReport {
  items: CheckItem[];
  /** 是否可交付（无 error 级未通过项） */
  ok: boolean;
  /** 包内顶层条目名（zip 校验时）或模型目录名 */
  model_dirs: string[];
}

/** 导入时解析出的音色 */
export interface ImportedVoice {
  name: string;
  code: string;
  engine_code: string;
  gender: number;
  /**
   * 采样率；0 = 读 model.onnx metadata `sample_rate`。
   * 第三方底模没有该 metadata 时必须显式传值 —— 后端会拒绝打包，
   * 不再静默按 8000 处理（否则手机端慢/快数倍）。
   */
  sample_rate: number;
  desc: string | null;
  /** 解包后模型目录的绝对路径（可用于重新打包） */
  model_dir: string | null;
}

/** 导入报告 */
export interface ImportReport {
  voices: ImportedVoice[];
  validation: ValidationReport;
  /** 解包落地目录 */
  extracted_dir: string | null;
}

/**
 * 打包离线语音包（流式压缩 + 字节进度）。
 * @returns 产出 zip 的绝对路径
 */
export async function packOfflinePackage(
  request: PackRequest,
  taskId: string,
  onEvent: (e: PackEvent) => void,
): Promise<string> {
  const channel = await makeChannel<PackEvent>(onEvent);
  return callStrict<string>("pack_offline_package", { request, taskId, onEvent: channel }, "");
}

/** 取消正在进行的打包 */
export async function cancelOfflinePack(taskId: string): Promise<boolean> {
  return call<boolean>("cancel_offline_pack", { taskId }, false);
}

/** 导入已有离线包（zip 或含 config.yaml 的目录） */
export async function importOfflinePackage(input: string): Promise<ImportReport | null> {
  return call<ImportReport | null>("import_offline_package", { input }, null);
}

/** 校验离线包（只读，不修改任何文件） */
export async function validateOfflinePackage(
  input: string,
  engineCode: string,
): Promise<ValidationReport | null> {
  return call<ValidationReport | null>(
    "validate_offline_package",
    { input, engineCode },
    null,
  );
}

/** 运行时诊断信息（供拖放诊断页判定环境性故障） */
export interface RuntimeDiagnostics {
  /** 是否以管理员权限运行（Windows 上会因 UIPI 阻断拖放） */
  elevated: boolean;
  os: string;
  app_data_dir: string;
}

/**
 * 采集运行时诊断信息（只读）。
 *
 * 主要用途：判断"拖拽 🚫"是否由**权限不对等**导致 ——
 * 应用以管理员运行、资源管理器是普通权限时，Windows 会直接阻断拖放，
 * 且任何层都收不到事件（代码无法绕过）。浏览器态返回 `null`。
 */
export async function fetchRuntimeDiagnostics(): Promise<RuntimeDiagnostics | null> {
  return call<RuntimeDiagnostics | null>("get_runtime_diagnostics", undefined, null);
}

/**
 * 取当前使用的 sherpa 引擎代号（config.yaml 顶层键）。
 *
 * 2026-11-06 已结案：IDA 反编译 `code2id` + Unicorn 模拟 `initCodeMap`
 * 还原出 MultiTTS 1.8.3 全部 36 个代号，sherpa-onnx 为 `sherpa`（case 21）。
 * 浏览器态返回 `null`（此时 UI 用占位提示，不伪造后端值）。
 */
export async function fetchSherpaEngineCode(): Promise<string | null> {
  return call<string | null>("get_sherpa_engine_code", undefined, null);
}

/** 安装某引擎的运行环境（真实下载 uv → Python → 依赖）；进度通过回调推送 */
export async function installEngineEnv(
  engineId: string,
  onEvent: (e: RuntimeEvent) => void,
): Promise<EngineEnvStatus | null> {
  const channel = await makeChannel<RuntimeEvent>(onEvent);
  return callStrict<EngineEnvStatus | null>(
    "install_engine_env",
    { engineId, onEvent: channel },
    null,
  );
}

/** 取消正在进行的运行时安装 */
export async function cancelEngineEnvInstall(): Promise<void> {
  await call<null>("cancel_engine_env_install", undefined, null);
}

/** 用某引擎的本地环境合成语音（真实子进程；环境/权重缺失时抛出人话错误） */
export async function synthesizeTts(
  engineId: string,
  refAudio: string,
  text: string,
  onEvent: (e: SynthEvent) => void,
): Promise<SynthResult | null> {
  const channel = await makeChannel<SynthEvent>(onEvent);
  return callStrict<SynthResult | null>(
    "synthesize_tts",
    { engineId, refAudio, text, onEvent: channel },
    null,
  );
}

/** 取消正在进行的合成试听（后端终止子进程；调用方会收到"已取消"错误） */
export async function cancelSynthTts(): Promise<void> {
  await call<null>("cancel_synth_tts", undefined, null);
}

// ============================================================
// torch 轮子离线导入（第三方渠道下载一次 → 多设备复用）
// ============================================================

/** 单个 torch 轮子的推荐信息（含手动下载地址） */
export interface TorchWheelLink {
  file: string;
  /** 实测大小文本（"3.2GiB"） */
  size_text: string;
  /** 是否已就绪（缓存/导入目录里已有大小吻合的文件） */
  present: boolean;
  /** 手动下载地址（镜像优先） */
  urls: string[];
}

/** 设备评估 + 推荐导入清单（按硬件给出 CPU/GPU/macOS 结论） */
export interface TorchImportRecommendation {
  /** cuda128-windows / cpu-windows / mps-macos / cpu-linux / unsupported-macos-intel */
  variant: string;
  /** 设备评估结论（含 macOS 可用性说明） */
  reason: string;
  wheels: TorchWheelLink[];
  all_ready: boolean;
  /** 导入（缓存）目录路径 */
  import_dir: string;
}

/** 导入结果：ready 为真表示所需轮子齐备，安装将跳过下载 */
export interface TorchImportOutcome {
  imported: string[];
  skipped: string[];
  missing: string[];
  ready: boolean;
  variant: string;
}

/** 导入过程事件（与 Rust TorchImportEvent 的 serde tag 对齐） */
export interface TorchImportEvent {
  kind: "start" | "copying" | "progress" | "done";
  /** 正在处理的轮子文件名 */
  file: string;
  /** start：源文件字节 */
  size?: number;
  /** copying/progress：总字节 */
  total?: number;
  /** progress：已复制字节 */
  copied?: number;
  /** done：是否命中"已存在同大小文件"跳过复制 */
  skipped?: boolean;
}

export const EMPTY_TORCH_RECOMMENDATION: TorchImportRecommendation = {
  variant: "",
  reason: "",
  wheels: [],
  all_ready: false,
  import_dir: "",
};

/** 查询导入推荐（按当前设备硬件） */
export async function torchImportRecommendation(): Promise<TorchImportRecommendation> {
  return callStrict<TorchImportRecommendation>(
    "torch_import_recommendation",
    undefined,
    EMPTY_TORCH_RECOMMENDATION,
  );
}

/**
 * 导入第三方渠道下载的 torch 轮子（.whl）。
 * 校验不通过（版本/平台/构建变体不符、文件损坏）会抛出带原因的错误。
 * 传入 onEvent 可实时收到"正在校验/复制哪个轮子、复制到多少字节"。
 */
export async function importTorchWheels(
  files: string[],
  onEvent?: (e: TorchImportEvent) => void,
): Promise<TorchImportOutcome> {
  const channel = await makeChannel<TorchImportEvent>((e) => onEvent?.(e));
  return callStrict<TorchImportOutcome>(
    "import_torch_wheels",
    { files, onEvent: channel },
    { imported: [], skipped: [], missing: [], ready: false, variant: "" },
  );
}

/** 用系统默认浏览器打开外部链接（Tauri webview 不响应 target="_blank"，必须显式交给系统） */
export async function openExternalUrl(url: string): Promise<void> {
  await callStrict<void>("open_external_url", { url }, undefined);
}

/** 读取数据目录内的文件字节（供播放试听；仅允许数据目录内的文件） */
export function fetchDataFileBytes(path: string): Promise<number[]> {
  return callStrict<number[]>("read_data_file_bytes", { path }, []);
}

// ============================================================
// 音色模型构建（音频 → 声纹 → VITS 说话人向量 → 可组包的 model.onnx）
// ============================================================

/**
 * 构建模式：
 * - `match`   = 检索底模里最像的说话人（不改模型，已证伪：音区常不可达）；
 * - `adapt`   = 声纹适配求解第 175 个音色（已证伪：8k 底模上度量无区分度）；
 * - `finetune`= 三大模型合成带转写语料 → VITS 微调转译（**唯一推荐路线**）。
 */
export type VoiceBuildMode = "match" | "adapt" | "finetune";

/** 音色来源 */
export type VoiceSourceKind = "reference" | "gsv" | "index" | "dots" | "breeze";

export interface VoiceSourceOption {
  kind: VoiceSourceKind;
  label: string;
  available: boolean;
  reason: string;
  details: Record<string, unknown>;
}

export interface VoiceBuildSpec {
  mode: VoiceBuildMode;
  voice_code: string;
  data_dir?: string;
  work_dir?: string;
  ref_audio?: string;
  source: { kind: VoiceSourceKind; [k: string]: unknown };
  iterations?: number;
  top_k?: number;
  include_rule_far?: boolean;
  /** 微调轮数（仅 mode=finetune；转译档位选择） */
  epochs?: number;
  /** 微调 batch size（显存不足时调小） */
  batch_size?: number;
  /** 语料句数（转译档位决定：极速 30 / 标准 60 / 高质量 100；后端默认 30） */
  corpus_size?: number;
  /** 是否把参考音频切片经 ASR 转写后混入微调集（默认开；ASR 未就绪时后端自动跳过） */
  use_reference?: boolean;
  /** 素材策略：真声优先/纯真声/TTS 为主（2026-12-11） */
  source_mode?: "auto" | "tts_first" | "real_first" | "real_only";
  /** 真声在微调集中的目标占比（0.1~0.9，默认 0.7） */
  real_ratio?: number;
  /**
   * 两阶段微调（2026-12-12 P2）：阶段 1 学克隆分布（合成语料 + 真声锚点），
   * 阶段 2 从阶段 1 权重 resume、真声为主低 lr 收尾（混 1× 合成防遗忘）。
   * 针对「真声+克隆混合训练的分布折中」（同域对照实验达成率 96%、混合
   * 只有 ~75%）。默认关闭，真声+TTS 混合素材建议开启。
   */
  two_stage?: boolean;
  /** real_first 判定「真声足够」的有效时长（秒，默认 180） */
  real_min_seconds?: number;
  /** ONNX Runtime 执行提供器：auto 优先 GPU；cpu 强制 CPU（排障用） */
  provider?: "auto" | "cuda" | "dml" | "coreml" | "cpu";
  /** 微调不可用时是否允许静默降级为声纹适配（默认 false；降级产物只会是底模原声） */
  allow_degrade?: boolean;
  /** 体积优先：交付静态 int8（默认 false = fp32，噪声底更好；int8 会过质量门） */
  quantize?: boolean;
}

export type BuildEvent =
  | {
      type: "stage";
      stage: string;
      message: string;
      /** 分阶段真实进度（2026-11-21）：阶段序号/总数由引擎附带，旧引擎无此字段 */
      stage_index?: number;
      stage_total?: number;
    }
  | {
      type: "progress";
      done: number;
      total: number;
      /** 全程加权总百分比（引擎带阶段上下文时单调递增） */
      percent: number;
      message: string;
      stage_index?: number;
      stage_total?: number;
      /** 当前阶段内的百分比（0-100） */
      stage_percent?: number;
    }
  | { type: "log"; level: string; message: string }
  | {
      type: "done";
      model_dir: string;
      meta_path?: string;
      speaker_id: number;
      sample_rate: number;
      n_speakers: number;
      score: number;
      preview_wav?: string;
      seconds: number;
      verdict?: string;
      pitch?: PitchReport;
      /** 统一质量门禁（音区 + 相似度 + 绝对谱形 + 噪声底）；旧引擎无此字段 */
      quality_ok?: boolean;
    }
  | { type: "error"; message: string; traceback?: string };

/** 音区诊断：判断参考音频的音高是否落在底模能力内 */
export interface PitchReport {
  reference_f0: number;
  model_best_f0: number;
  model_range: [number, number];
  gap_semitones: number;
  reachable: boolean;
  verdict: string;
}

/** 底模声纹库的配对统计，用于把原始余弦换算成有区分度的 z 分数 */
export interface BankCalibration {
  mu: number;
  sigma: number;
  p50: number;
  p75: number;
  p95: number;
  n_pairs: number;
}

export interface BuildResult {
  model_dir: string;
  meta_path: string | null;
  speaker_id: number;
  sample_rate: number;
  n_speakers: number;
  /** 校准 z 分数（z>3 才算显著；原始余弦在该底模上没有区分度） */
  score: number;
  preview_wav: string | null;
  seconds: number;
  /** 人话裁定：匹配良好 / 微调完成，音区与音色均已达目标 / 音区差距等 */
  verdict?: string | null;
  /** 音区诊断 */
  pitch?: PitchReport | null;
  /** 交付态音色相似度旧 z 分数（同句合成配对分布校准；2026-11-22 起仅作诊断，
   *  正式裁定改用语料锚定余弦：corpus_ref_cos / best_base_cos / similarity_cos） */
  similarity_z?: number | null;
  /** 语料渲染对目标声纹的余弦中位数（音色可达天花板） */
  corpus_ref_cos?: number | null;
  /** 底模最相似说话人的余弦（音色地板） */
  best_base_cos?: number | null;
  /** 交付态模型对目标声纹的余弦中位数（与上两项同口径） */
  similarity_cos?: number | null;
  /** 统一质量门禁（音区 + 相似度 + 绝对谱形 + 噪声底）；null/undefined = 旧引擎 */
  quality_ok?: boolean | null;
  /** 本次构建的日志文件路径（`logs/build/*.jsonl`）；不可用时为 null */
  log_path?: string | null;
}

// ============================================================
// 构建日志（离线语音包制作全过程留证）
// ============================================================

/** 构建日志中的一条记录（与 Rust `build_log::BuildLogRecord` 对齐） */
export interface BuildLogRecord {
  /** 写入时刻（RFC3339） */
  ts: string;
  /** 相对构建开始的毫秒数 */
  elapsed_ms: number;
  level: "info" | "warn" | "error" | "debug" | string;
  /** lifecycle/spec/stage/progress/log/stderr/stdout/result/done/error */
  kind: string;
  message: string;
  /** 结构化附加信息（度量、路径、分数、traceback 等） */
  detail?: Record<string, unknown> | null;
}

/** 历史日志文件摘要 */
export interface BuildLogFile {
  name: string;
  path: string;
  size_bytes: number;
  /** Unix 秒时间戳（字符串），前端换算本地时间 */
  modified: string;
  voice_code: string;
  task_id: string;
  started_at: string;
  lines: number;
  error_count: number;
  warn_count: number;
  finished: boolean;
  duration_s: number;
  summary: string;
}

/** 日志读取结果（只返回尾部，避免超大文件卡死） */
export interface BuildLogPage {
  records: BuildLogRecord[];
  total: number;
  skipped: number;
  path: string;
}

/** 列出历史构建日志（新→旧） */
export async function listBuildLogs(dataDir?: string): Promise<BuildLogFile[]> {
  return call<BuildLogFile[]>("list_build_logs", { dataDirOverride: dataDir ?? null }, []);
}

/** 读取单个构建日志（默认尾部 5000 条） */
export async function readBuildLog(
  path: string,
  dataDir?: string,
  limit = 5000,
): Promise<BuildLogPage | null> {
  return call<BuildLogPage | null>(
    "read_build_log",
    { path, dataDirOverride: dataDir ?? null, limit },
    null,
  );
}

/** 构建日志目录（用于展示位置） */
export async function getBuildLogDir(dataDir?: string): Promise<string> {
  return call<string>("build_log_dir", { dataDirOverride: dataDir ?? null }, "");
}

/** 清空构建日志（删除 `logs/build` 下全部 *.jsonl）。
 *  正在进行的构建持有文件句柄，其日志文件会被跳过（Windows 删除占用文件失败）；
 *  实时会话内存条目由 `buildLog` store 的 `clear()` 单独清理。 */
export async function clearBuildLogs(
  dataDir?: string,
): Promise<{ deleted: number; skipped: string[] }> {
  return call<{ deleted: number; skipped: string[] }>(
    "clear_build_logs",
    { dataDirOverride: dataDir ?? null },
    { deleted: 0, skipped: [] },
  );
}

export interface VoiceEngineProbe {
  python: string;
  engine_dir: string;
  data_dir: string;
  probe: {
    deps?: Record<string, string>;
    gpu?: { available: boolean; name: string | null };
    ffmpeg?: string;
    base_model?: Record<string, unknown>;
    [k: string]: unknown;
  };
}

/** 探测 Python 引擎与底模是否齐备（只读） */
export async function probeVoiceEngine(dataDir?: string): Promise<VoiceEngineProbe | null> {
  return call<VoiceEngineProbe | null>("probe_voice_engine", { dataDirOverride: dataDir ?? null }, null);
}

/** 列出四种音色来源及其真实可用性 */
export async function listVoiceSources(spec: Partial<VoiceBuildSpec>): Promise<VoiceSourceOption[]> {
  return call<VoiceSourceOption[]>("list_voice_sources", { spec }, []);
}

/** 从音频/引擎音色生成模型目录（长任务，逐条走 Channel 进度） */
export async function buildVoiceModel(
  spec: VoiceBuildSpec,
  taskId: string,
  onEvent: (e: BuildEvent) => void,
): Promise<BuildResult> {
  const channel = await makeChannel<BuildEvent>(onEvent);
  return callStrict<BuildResult>(
    "build_voice_model",
    { spec, taskId, onEvent: channel },
    { model_dir: "", meta_path: null, speaker_id: 0, sample_rate: 8000, n_speakers: 0, score: 0, preview_wav: null, seconds: 0 },
  );
}

/** 取消构建（终止 Python 子进程树） */
export async function cancelVoiceBuild(taskId: string): Promise<boolean> {
  return call<boolean>("cancel_voice_build", { taskId }, false);
}

/** 用交付态 model.onnx 合成一句试听，返回 wav 绝对路径 */
export async function synthVoicePreview(spec: {
  model: string; model_dir?: string; sid: number; text?: string; out: string;
}): Promise<string> {
  return callStrict<string>("synth_voice_preview", { spec }, "");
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
 * RFC3339 UTC 时间戳 → **本地时区**的 `YYYY-MM-DD`（失败时原样截断返回）。
 *
 * 后端为保持时区无关性，统一存储 UTC（见 Rust `now_rfc3339` 的说明）；
 * 面向用户展示时必须在**前端**换算成本地时间，否则用户会看到"创建时间差 8 小时"。
 * 此前 `VoiceAssetCard` 直接 `created_at.slice(0, 10)` 取字符串，
 * 等于把 UTC 日期当本地日期显示 —— 这是本函数要解决的问题。
 */
export function formatLocalDate(rfc3339: string | null | undefined): string {
  if (!rfc3339) return "";
  const d = new Date(rfc3339);
  if (Number.isNaN(d.getTime())) {
    // 兜底：无法解析时退回字符串前 10 位，至少不显示空白
    return rfc3339.slice(0, 10);
  }
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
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
