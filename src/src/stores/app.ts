import { defineStore } from "pinia";
import { ref, computed } from "vue";
import {
  fetchHardwareInfo,
  fetchEngineStatus,
  fetchMaterials,
  fetchVoices,
  fetchResourceUsage,
  fetchAppDataDir,
  createVoice,
  deleteVoice,
  EMPTY_HARDWARE,
  type HardwareInfo,
  type EngineStatus,
  type MaterialItem,
  type VoiceAsset,
} from "@/api";

/** 平台类型（三平台适配架构：项目级单平台锁定） */
export type Platform = "offline" | "gsv" | "index" | "breeze";

export interface PlatformMeta {
  id: Platform;
  name: string;
  tagline: string;
  recommend?: boolean;
  /** 建议显存（GB）：性能建议值，**非准入门槛**——低于该值仍可运行，只是较慢 */
  recommendVram: number;
  licenseNote?: "non-commercial";
}

/** 平台静态元数据（文案与许可证，非"数据"，不属 mock） */
export const PLATFORMS: PlatformMeta[] = [
  {
    id: "offline",
    name: "离线语音包",
    tagline: "做一个手机离线语音包 · 断网可用 · 导入即用",
    recommend: true,
    recommendVram: 6,
  },
  { id: "gsv", name: "GPT-SoVITS", tagline: "追求最像的中文音色 · 需训练等待", recommendVram: 6 },
  {
    id: "index",
    name: "IndexTTS-2.5",
    tagline: "五语种即听即用 · 情感与语速可控",
    recommendVram: 6,
  },
  {
    id: "breeze",
    name: "BreezeTTS-2",
    tagline: "用文字造声音 · 零录音",
    recommendVram: 12,
    licenseNote: "non-commercial",
  },
];

/** 数据加载状态（供 UI 区分"加载中 / 已加载 / 不可用"） */
export type LoadState = "idle" | "loading" | "ready" | "unavailable";

/**
 * 应用全局状态。
 *
 * **数据来源原则**：本 store 不持有任何硬编码的资产/硬件数据。
 * 全部真实数据经 `src/api` 从 Rust 侧探测获得；浏览器开发态下
 * API 返回语义正确的空值（未检测到），UI 显示真实空状态。
 */
export const useAppStore = defineStore("app", () => {
  // ── 主题（浅色为主推，暗色保底可切）──
  const theme = ref<"dark" | "light">("light");

  // ── 项目与平台锁定 ──
  const currentPlatform = ref<Platform | null>(null);
  const projectName = ref("未命名项目");

  // ── 侧栏/检查器折叠（桌面）与移动抽屉 ──
  const sidebarCollapsed = ref(false);
  const inspectorOpen = ref(true);
  /** 移动端（<768px）抽屉导航是否展开 */
  const mobileNavOpen = ref(false);

  // ── 硬件（真实检测；初始为"未检测到"，而非编造数值）──
  const hardware = ref<HardwareInfo>({ ...EMPTY_HARDWARE });
  const hardwareState = ref<LoadState>("idle");
  /** CPU 占用（轮询刷新；硬化快照里的 cpu_usage 仅首帧） */
  const cpuUsage = ref(0);
  const memTotalMb = ref(0);
  const memUsedMb = ref(0);
  const appDataDir = ref("");

  // ── 引擎状态（真实扫描）──
  const engines = ref<EngineStatus[]>([]);
  const enginesState = ref<LoadState>("idle");

  // ── 素材（真实扫描）──
  const materials = ref<MaterialItem[]>([]);
  const materialsState = ref<LoadState>("idle");

  // ── 音色资产（真实落盘读取）──
  const voices = ref<VoiceAsset[]>([]);
  const voicesState = ref<LoadState>("idle");

  // ── 训练状态（由后续 aggregator_svc 推送；无训练时不活跃）──
  const training = ref({
    active: false,
    stage: "",
    progress: 0,
    eta: "",
  });

  // ── ⌘K 命令面板 ──
  const cmdkOpen = ref(false);

  // ============================================================
  // 派生数据
  // ============================================================

  /** 主显卡（优先加速卡） */
  const primaryGpu = computed(() => {
    const list = hardware.value.gpus;
    return (
      list.find((g) => g.is_accelerator && g.vram_total_mb !== null) ??
      list.find((g) => g.is_accelerator) ??
      list[0]
    );
  });

  /** 硬件是否已成功检测（用于区分"检测中"与真实值） */
  const hardwareReady = computed(
    () => hardwareState.value === "ready" && hardware.value.cpu_name !== "",
  );

  /** 主显卡人类可读描述 */
  const gpuLabel = computed(() => {
    if (hardwareState.value === "loading") return "检测中…";
    if (!hardwareReady.value) return "未检测到";
    return primaryGpu.value?.name ?? "未检测到显卡";
  });

  /** 显存总量（GB，保留 1 位）；未知返回 null */
  const vramTotalGb = computed<number | null>(() => {
    const mb = hardware.value.primary_vram_total_mb;
    return mb === null ? null : Math.round((mb / 1024) * 10) / 10;
  });

  /** 显存是否为共享内存（核显）——影响措辞 */
  const vramIsShared = computed(() => primaryGpu.value?.vram_kind === "shared");

  const platformMeta = computed(() =>
    PLATFORMS.find((p) => p.id === currentPlatform.value),
  );

  /** 某平台引擎的安装状态 */
  function engineOf(id: Platform): EngineStatus | undefined {
    return engines.value.find((e) => e.id === id);
  }

  // ============================================================
  // 动作：数据加载
  // ============================================================

  /** 加载硬件快照（真实检测，含 GPU 三级降级） */
  async function loadHardware() {
    hardwareState.value = "loading";
    const hw = await fetchHardwareInfo();
    // 判定"可用"：CPU 名称非空 —— 空值即浏览器态/检测失败，保持 unavailable
    if (hw.cpu_name) {
      hardware.value = hw;
      hardwareState.value = "ready";
      memTotalMb.value = hw.mem_total_mb;
      memUsedMb.value = hw.mem_used_mb;
      cpuUsage.value = hw.cpu_usage;
    } else {
      hardwareState.value = "unavailable";
    }
  }

  /** 刷新资源占用（状态栏轮询用；仅更新占用，不重跑 GPU 探测） */
  async function refreshUsage() {
    const [cpu, total, used] = await fetchResourceUsage();
    if (total > 0) {
      cpuUsage.value = cpu;
      memTotalMb.value = total;
      memUsedMb.value = used;
    }
  }

  /** 加载引擎安装状态 */
  async function loadEngines() {
    enginesState.value = "loading";
    const list = await fetchEngineStatus();
    engines.value = list;
    // 空数组 = 浏览器态或检测失败；非空 = 真实结果（即便全为未安装）
    enginesState.value = list.length ? "ready" : "unavailable";
  }

  /** 加载素材清单 */
  async function loadMaterials() {
    materialsState.value = "loading";
    materials.value = await fetchMaterials();
    materialsState.value = "ready"; // 空数组是合法结果（素材库为空）
  }

  /** 加载音色资产 */
  async function loadVoices() {
    voicesState.value = "loading";
    voices.value = await fetchVoices();
    voicesState.value = "ready";
  }

  /** 加载应用数据目录 */
  async function loadAppDataDir() {
    appDataDir.value = await fetchAppDataDir();
  }

  /** 首次启动总加载 */
  async function bootstrap() {
    await Promise.all([
      loadHardware(),
      loadEngines(),
      loadMaterials(),
      loadVoices(),
      loadAppDataDir(),
    ]);
  }

  /** 新增音色（落盘） */
  async function addVoice(voice: VoiceAsset) {
    voices.value = await createVoice(voice);
  }

  /** 删除音色（落盘） */
  async function removeVoice(id: string) {
    voices.value = await deleteVoice(id);
  }

  // ── 平台切换 ──
  function selectPlatform(p: Platform | null) {
    currentPlatform.value = p;
  }

  return {
    // 主题与骨架
    theme,
    currentPlatform,
    projectName,
    sidebarCollapsed,
    inspectorOpen,
    mobileNavOpen,
    // 硬件
    hardware,
    hardwareState,
    hardwareReady,
    cpuUsage,
    memTotalMb,
    memUsedMb,
    appDataDir,
    primaryGpu,
    gpuLabel,
    vramTotalGb,
    vramIsShared,
    // 引擎
    engines,
    enginesState,
    engineOf,
    // 素材
    materials,
    materialsState,
    // 音色
    voices,
    voicesState,
    // 训练 / 命令面板
    training,
    cmdkOpen,
    // 派生
    platformMeta,
    // 动作
    loadHardware,
    refreshUsage,
    loadEngines,
    loadMaterials,
    loadVoices,
    loadAppDataDir,
    bootstrap,
    addVoice,
    removeVoice,
    selectPlatform,
  };
});
