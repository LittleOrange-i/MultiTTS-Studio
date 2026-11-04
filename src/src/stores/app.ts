import { defineStore } from "pinia";
import { ref, computed } from "vue";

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

/** 应用全局状态（§2 骨架层支撑） */
export const useAppStore = defineStore("app", () => {
  // ── 主题（浅色为主推，暗色保底可切，§2）──
  const theme = ref<"dark" | "light">("light");

  // ── 项目与平台锁定（三平台适配架构：单选）──
  const currentPlatform = ref<Platform | null>(null);
  const projectName = ref("未命名项目");

  // ── 侧栏/检查器折叠 ──
  const sidebarCollapsed = ref(false);
  const inspectorOpen = ref(true);

  // ── 引擎/硬件状态（§2 侧栏底部迷你仪表）──
  const gpuName = ref("NVIDIA RTX（检测中…）");
  const vramTotal = ref(12);
  const vramUsed = ref(0);
  const engineStatus = ref<Record<Platform, "not-installed" | "ready" | "running">>({
    offline: "not-installed",
    gsv: "not-installed",
    index: "not-installed",
    breeze: "not-installed",
  });

  // ── 训练状态（§2 状态栏常驻）──
  const training = ref({
    active: false,
    stage: "",
    progress: 0,
    eta: "",
  });

  // ── 资产（首页最近区/资产库 mock，后续接 aggregator_svc）──
  const recentMaterials = ref([
    { id: "m1", name: "我的录音_客厅.wav", duration: "12:36", status: "ready" },
    { id: "m2", name: "播客第3期.mp3", duration: "45:02", status: "cleaning" },
    { id: "m3", name: "采访素材.m4a", duration: "8:14", status: "ready" },
  ]);
  const myVoices = ref([
    { id: "v1", name: "我的声音", platform: "offline" as Platform, quality: "A" },
    { id: "v2", name: "温柔女声", platform: "index" as Platform, quality: "B+" },
  ]);

  // ── ⌘K 命令面板 ──
  const cmdkOpen = ref(false);

  // ── 平台切换函数（三平台适配架构 §切换状态机 S3 简化呈现）──
  function selectPlatform(p: Platform | null) {
    currentPlatform.value = p;
  }

  const platformMeta = computed(() =>
    PLATFORMS.find((p) => p.id === currentPlatform.value),
  );

  return {
    theme,
    currentPlatform,
    projectName,
    sidebarCollapsed,
    inspectorOpen,
    gpuName,
    vramTotal,
    vramUsed,
    engineStatus,
    training,
    recentMaterials,
    myVoices,
    cmdkOpen,
    selectPlatform,
    platformMeta,
  };
});
