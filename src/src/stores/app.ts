import { defineStore } from "pinia";
import { ref, computed } from "vue";
import {
  fetchHardwareInfo,
  fetchEngineStatus,
  fetchMaterials,
  importMaterial as apiImportMaterial,
  removeMaterial as apiRemoveMaterial,
  fetchVoices,
  fetchResourceUsage,
  fetchAppDataDir,
  fetchSettings,
  fetchDefaultDataDir,
  fetchLegacyDataDir,
  fetchDownloadCatalog,
  updateDownloadMirror,
  updateKeepPartialDownloads,
  updateDenoiseEnabled,
  updateTimbreMatchEnabled,
  updateProxy,
  updateProxyEnabled,
  updateAutoDetectProxy,
  fetchEffectiveProxy,
  fetchProxyResolution,
  setDataDir as apiSetDataDir,
  downloadEngineWeights,
  cancelEngineDownload,
  fetchEngineEnvStatus,
  fetchEngineEnvs,
  removeEngineEnv,
  installEngineEnv,
  cancelEngineEnvInstall,
  EMPTY_ENV_STATUS,
  createVoice,
  deleteVoice,
  EMPTY_HARDWARE,
  EMPTY_SETTINGS,
  type HardwareInfo,
  type EngineStatus,
  type MaterialItem,
  type VoiceAsset,
  type Settings,
  type DownloadMirror,
  type DownloadCatalogItem,
  type MigrateEvent,
  type MigrateReport,
  type ProxyResolution,
  type EngineEnvStatus,
  type EngineEnvInfo,
} from "@/api";

/** 平台类型（三平台适配架构：项目级单平台锁定；asr 是引擎中心的辅助资产） */
export type Platform =
  | "offline"
  | "gsv"
  | "index"
  | "dots"
  | "breeze"
  | "asr";

export interface PlatformMeta {
  id: Platform;
  name: string;
  tagline: string;
  recommend?: boolean;
  /**
   * 是否作为**创作平台**对外展示（首页平台卡 / 命令面板「新建」）。
   *
   * ## 为什么 "offline" 不再是创作平台（2026-11-07 按需求下线）
   *
   * 旧「离线语音包」向导用**单段参考音频直接出包**（声纹适配路线），
   * 实测音色质量完全不达标（音区/相似度都不在可用范围，见 2026-11-06 记忆文档第五轮）。
   * 离线包的**唯一**制作路线改为：三大模型克隆音色 → 合成语料 → VITS 微调转译 → 打包。
   * 但 `offline` 这个引擎**本身仍是资产**：它是转译所需的 VITS 底模
   * （当前为 MeloTTS 中文 44.1kHz 单音色导出版，引擎中心继续提供权重
   * 下载），故保留在 PLATFORMS 里、只摘掉创作入口。
   */
  creation?: boolean;
  /** 建议显存（GB）：性能建议值，**非准入门槛**——低于该值仍可运行，只是较慢 */
  recommendVram: number;
  licenseNote?: "non-commercial";
  /**
   * **是否支持纯 CPU 推理**（无独显用户的关键信息）。
   *
   * 这是引擎的**固有技术属性**，与"是否已安装"无关，因此放在静态元数据里 ——
   * 这样即使引擎尚未安装，UI 也能如实告知"这个能不能用 CPU 跑"。
   * 必须与 Rust 侧 `assets.rs` 的 `EngineSpec::cpu_capable` 保持一致。
   */
  cpuCapable: boolean;
  /** CPU 可用性的人话说明（与 Rust `EngineSpec::cpu_note` 一致） */
  cpuNote: string;
}

/** 平台静态元数据（文案与许可证，非"数据"，不属 mock） */
export const PLATFORMS: PlatformMeta[] = [
  {
    id: "offline",
    name: "离线包底模（VITS）",
    tagline: "离线包转译底模（MeloTTS 中文 44.1kHz）· 在引擎中心下载",
    // 不再是创作平台：仅作为引擎中心的底模资产出现
    creation: false,
    recommendVram: 6,
    cpuCapable: true,
    cpuNote: "ONNX Runtime 支持 CPU 推理；VITS 模型体积小，CPU 可跑但速度较慢",
  },
  {
    id: "gsv",
    name: "GPT-SoVITS",
    tagline: "追求最像的中文音色 · 需训练等待",
    recommendVram: 6,
    cpuCapable: true,
    cpuNote: "官方支持 CPU 推理，但训练与合成速度显著慢于 GPU",
  },
  {
    id: "index",
    name: "IndexTTS-2.5",
    tagline: "五语种零样本克隆 · 情感与语速可控",
    recommendVram: 6,
    cpuCapable: true,
    cpuNote: "PyTorch 可在 CPU 运行，但速度极慢（官方基准基于 GPU）",
  },
  {
    id: "dots",
    name: "dots.tts",
    tagline: "2B 全自动连续自回归 · 零样本克隆 · Apache-2.0",
    recommendVram: 8,
    cpuCapable: true,
    cpuNote: "PyTorch 可在 CPU 运行，但速度极慢（官方基准基于 GPU）",
  },
  {
    id: "breeze",
    name: "BreezeTTS-2",
    tagline: "用文字造声音 · 零录音",
    recommendVram: 12,
    licenseNote: "non-commercial",
    // 官方未提供 CPU 路径，Windows 下需 WSL2 —— 诚实标为不支持
    cpuCapable: false,
    cpuNote: "官方未提供 CPU 推理路径，需要 GPU（Windows 下走 WSL2）",
  },
  {
    id: "asr",
    name: "语音识别（ASR）",
    tagline: "给参考音频切片补转写 · 真声混入微调训练，提升转译音色贴合度",
    // 纯辅助资产：不作为创作平台（同 offline），只在引擎中心出现
    creation: false,
    recommendVram: 0,
    cpuCapable: true,
    cpuNote: "纯 CPU 推理即可（int8 Paraformer 约 230MB）",
  },
];

/** 数据加载状态（供 UI 区分"加载中 / 已加载 / 不可用"） */
export type LoadState = "idle" | "loading" | "ready" | "unavailable";

/** 单个引擎的权重下载状态（驱动进度条与按钮） */
export interface DownloadState {
  status: "idle" | "running" | "done" | "error";
  percent: number;
  filesDone: number;
  filesTotal: number;
  bytesDone: number;
  bytesTotal: number;
  error: string;
}

function emptyDownload(): DownloadState {
  return {
    status: "idle",
    percent: 0,
    filesDone: 0,
    filesTotal: 0,
    bytesDone: 0,
    bytesTotal: 0,
    error: "",
  };
}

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

  // ── 应用设置（数据目录 + 下载镜像）──
  const settings = ref<Settings>({ ...EMPTY_SETTINGS });
  /** 默认数据目录（桌面/MultiTTS-Studio），供设置页展示 */
  const defaultDataDir = ref("");
  /** 旧版本数据目录（存在且有数据时非空），用于提示迁移 */
  const legacyDataDir = ref<string | null>(null);
  /** 当前镜像下各引擎的可下载状态 */
  const catalog = ref<DownloadCatalogItem[]>([]);
  /** 当前实际生效的代理（用于确认"有没有被代理到"） */
  const effectiveProxy = ref<string | null>(null);
  /** 代理解析详情（含来源，用于解释"为什么是这个地址"） */
  const proxyResolution = ref<ProxyResolution>({
    enabled: false,
    effective: null,
    source: "disabled",
    note: "",
  });

  // ── 引擎权重下载状态（进度条驱动）──
  const downloads = ref<Record<Platform, DownloadState>>({
    offline: emptyDownload(),
    gsv: emptyDownload(),
    index: emptyDownload(),
    dots: emptyDownload(),
    breeze: emptyDownload(),
    asr: emptyDownload(),
  });
  /** 各引擎当前下载任务 id（供取消） */
  const downloadTaskIds = ref<Record<Platform, string>>({
    offline: "",
    gsv: "",
    index: "",
    dots: "",
    breeze: "",
    asr: "",
  });

  // ── 引擎运行环境（uv / Python / 隔离环境 / 依赖 / 权重，全部真实检测）──
  /**
   * 当前关注引擎（index）的环境状态。
   *
   * ## ⚠️ 它**只属于 IndexTTS**，不是"通用引擎状态"
   *
   * 这个 ref 的内容由 `fetchEngineEnvStatus(WIRED_ENGINE)` 而来，
   * 而 `WIRED_ENGINE = "index"`。也就是说：
   *
   * - 它里面的 `weights_ready` / `weights_dir` 是 **IndexTTS 的权重**；
   * - 离线包（`offline`）走 VITS 路线，有**自己的**权重目录与运行环境，
   *   绝不能读这个 ref —— 否则会在"与 IndexTTS 互不依赖"的旁边
   *   展示 IndexTTS 的体检单（曾发生：离线包面板显示了
   *   `模型权重未就绪 · 权重目录 ...models\index-2.5`，用户当场指出自相矛盾）。
   *
   * 需要别的引擎状态请用 {@link envStatusOf}，不要复用本 ref。
   */
  const engineEnvStatus = ref<EngineEnvStatus>({ ...EMPTY_ENV_STATUS });
  /**
   * **按引擎**缓存的环境状态（`engine_id → status`）。
   *
   * 存在的理由：`engineEnvStatus` 是单值、且只装 index，任何需要
   * "该引擎自己的环境"的页面复用它都会串台。这里按引擎隔离存放，
   * 谁用谁取（{@link envStatusOf} / {@link loadEngineEnvOf}）。
   */
  const envStatusByEngine = ref<Record<string, EngineEnvStatus>>({});
  /** 全部环境（展示隔离与共用情况） */
  const engineEnvs = ref<EngineEnvInfo[]>([]);
  /** 安装阶段说明（人话） */
  const runtimeStage = ref("");
  /**
   * 安装进度百分比（0–100）。
   *
   * 数据来源见 `runtimeProgress` —— 由后端从 uv 输出还原的**真实下载字节**算出。
   * 若后端未给出（纯阶段推进阶段），保持 0 并由 UI 走不确定态。
   */
  const runtimePercent = ref(0);
  /**
   * 下载进度的真实字节数（后端 `RuntimeEvent::Progress` 推送）。
   *
   * - `downloaded` 已由 Rust 侧**单调化**，可安全直接驱动进度条；
   * - `total` 是"已播报体积的项之和"，会随日志推进变大 ——
   *   因此百分比应取每次事件的 `percent`，而不是用 `downloaded/total` 重算
   *   （重算会在 total 突变时产生回退）。
   */
  const runtimeBytes = ref<{ downloaded: number; total: number } | null>(null);
  /** 安装日志尾部（真实子进程输出，供用户排查） */
  const runtimeLogs = ref<string[]>([]);
  /** 是否正在安装 */
  const runtimeInstalling = ref(false);
  /** 上次安装是否成功结束（驱动 InstallTaskList 的摘要配色与措辞） */
  const runtimeSucceeded = ref(true);

  // ── 训练状态（由后续 aggregator_svc 推送；无训练时不活跃）──
  const training = ref({
    active: false,
    stage: "",
    progress: 0,
    eta: "",
  });

  // ── ⌘K 命令面板 ──
  const cmdkOpen = ref(false);

  /**
   * "待聚焦搜索框"标志（一次性、可消费）。
   *
   * `⌘F` 在全局快捷键层触发，但搜索框是素材库页面的局部状态，
   * 为避免全局层直接持有页面 DOM 引用，改用**信号标志**解耦。
   *
   * ## 为什么是布尔标志而不是递增计数器
   *
   * ⌘F 有两种触发场景：① 用户已在素材库；② 用户在别的页面（需先跳转）。
   * 场景②下，`router.push` 与标志置位在同一 tick 完成，而素材库组件是
   * **导航之后**才挂载的 —— 若用"监听计数器变化"实现，watcher 注册时值早已变化，
   * 永远等不到下一次触发（实测：⌘F 跳转成功但搜索框未聚焦）。
   *
   * 改为可消费标志后，组件**挂载时主动检查**该标志即可覆盖两种场景；
   * 处理完立刻清零，保证只消费一次（不会每次进页面都抢焦点）。
   */
  const pendingSearchFocus = ref(false);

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

  /** 导入本地文件到素材库（真实复制落盘），返回错误文案或 null */
  async function importMaterialToLibrary(path: string): Promise<string | null> {
    try {
      materials.value = await apiImportMaterial(path);
      materialsState.value = "ready";
      return null;
    } catch (err) {
      return err instanceof Error ? err.message : String(err);
    }
  }

  /** 从素材库移除一个素材（真实删除文件） */
  async function removeMaterial(id: string): Promise<void> {
    materials.value = await apiRemoveMaterial(id);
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

  /** 加载应用设置与默认/旧数据目录信息 */
  async function loadSettings() {
    const [s, def, legacy] = await Promise.all([
      fetchSettings(),
      fetchDefaultDataDir(),
      fetchLegacyDataDir(),
    ]);
    settings.value = s;
    defaultDataDir.value = def;
    legacyDataDir.value = legacy;
  }

  /** 加载当前镜像下的下载清单 */
  async function loadCatalog() {
    catalog.value = await fetchDownloadCatalog();
  }

  /** 某引擎在当前镜像下的可下载信息 */
  function catalogOf(id: Platform): DownloadCatalogItem | undefined {
    return catalog.value.find((c) => c.engine_id === id);
  }

  // ── 引擎运行环境（真实安装流程；环境按依赖集合隔离/共用）──

  /** 当前已接入运行环境的引擎（其余引擎尚未接入推理链路） */
  const WIRED_ENGINE: Platform = "index";

  /**
   * 刷新某引擎的环境状态。
   *
   * **同时写入两个槽**：`engineEnvStatus`（设置页读，只装 index）与
   * `envStatusByEngine[engineId]`（各页面按引擎读，向导试听预览用的正是它）。
   * 两份数据源相同（`runtime::status`），不同步就会漂移——曾实测：设置页
   * 装完环境显示"引擎已就绪"，向导（KeepAlive 缓存、读旧快照）却显示
   * "试听环境未就绪"，同一事实两个矛盾结论。
   */
  async function loadEngineEnv(engineId: Platform = WIRED_ENGINE) {
    const st = await fetchEngineEnvStatus(engineId);
    if (engineId === WIRED_ENGINE) {
      engineEnvStatus.value = st;
    }
    envStatusByEngine.value = { ...envStatusByEngine.value, [engineId]: st };
  }

  /**
   * 刷新**指定引擎**的环境状态并写入 {@link envStatusByEngine}（不影响
   * `engineEnvStatus`，避免把 index 那份覆盖掉）。
   *
   * 用于"页面需要该引擎自己的环境"的场景，典型是离线包向导 Step 2：
   * 它要的是 `offline` 的权重与运行环境，而非 IndexTTS 的。
   */
  async function loadEngineEnvOf(engineId: string): Promise<EngineEnvStatus> {
    const st = await fetchEngineEnvStatus(engineId);
    envStatusByEngine.value = { ...envStatusByEngine.value, [engineId]: st };
    return st;
  }

  /**
   * 取某引擎的环境状态。
   *
   * **未加载过返回 `null`**，而不是回落到 `engineEnvStatus`
   * —— 回落会导致"离线包面板显示 IndexTTS 数据"这类串台，
   * 是本函数刻意避免的。调用方据此显示"检测中"或按引擎自己判断。
   *
   * ## 为什么要把"未加载"识别出来（曾因此踩坑）
   *
   * `EMPTY_ENV_STATUS` 的各字段是**值**（如 `weights_ready: false`），
   * 不是"未知"。若原样返回它，调用方写
   * `env?.weights_ready ?? 别的来源` 时 `??` **永不触发**
   * —— 因为 `false` 不是 `nullish`，于是"还没检测"被当成了"检测了、不合格"。
   *
   * 实测症状：面板显示"组包所需权重未下载"，而资产层明明检测到权重已就绪。
   *
   * 判据：真实检测（`runtime::status`）**总会**填 `weights_dir`
   * （即便权重没下也会填规范路径），故 `weights_dir === ""` 可靠地表示
   * "这份状态是占位默认值，尚未真正检测"。
   */
  function envStatusOf(engineId: string): EngineEnvStatus | null {
    const st = envStatusByEngine.value[engineId];
    if (!st) return null;
    // 占位默认值（未真正检测过）→ 视为"未知"，交给调用方回落
    if (!st.engine_id || !st.weights_dir) return null;
    return st;
  }

  /** 刷新环境列表（隔离与共用情况） */
  async function loadEngineEnvs() {
    engineEnvs.value = await fetchEngineEnvs();
  }

  /** 安装某引擎的环境：真实下载 uv → Python → 依赖，日志原样展示。
   *  依赖集合相同的引擎会复用同一个环境，不重复下载。
   *  返回 null 表示成功（含用户取消），否则为错误文案。 */
  async function installEnv(engineId: Platform = WIRED_ENGINE): Promise<string | null> {
    runtimeInstalling.value = true;
    runtimeStage.value = "准备中…";
    runtimePercent.value = 0;
    runtimeBytes.value = null;
    runtimeLogs.value = [];
    runtimeSucceeded.value = true;

    try {
      await installEngineEnv(engineId, (e) => {
        if (e.kind === "stage") {
          runtimeStage.value = e.message;
        } else if (e.kind === "progress") {
          // 真实字节进度（后端从 uv 的 Downloading/Downloaded 行还原）。
          // 阶段文案按 source 区分 —— 否则依赖包下载时会被错误地写成"下载 uv 组件"
          runtimePercent.value = e.percent;
          runtimeBytes.value = { downloaded: e.downloaded, total: e.total };
          runtimeStage.value =
            e.source === "uv"
              ? `正在下载 uv 组件（${e.percent.toFixed(0)}%）`
              : "正在下载依赖包…";
        } else if (e.kind === "log") {
          runtimeLogs.value.push(e.line);
          // 上限放宽到 2000 行：结构化列表会用它们重建完整任务状态，
          // 截断过短会导致早期下载项在列表中"消失"
          if (runtimeLogs.value.length > 2000) runtimeLogs.value.shift();
        } else if (e.kind === "done") {
          runtimeStage.value = e.message;
        }
      });
      // 统一走 loadEngineEnv 刷新：它会同时写入 engineEnvStatus 与
      // envStatusByEngine，向导（KeepAlive 缓存）读的槽也拿到安装后的新状态
      await loadEngineEnv(engineId);
      await Promise.all([loadEngines(), loadEngineEnvs()]);
      return null;
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      // 用户主动取消不算失败
      if (message.includes("已取消")) {
        runtimeStage.value = "已取消安装";
        runtimeSucceeded.value = false;
        await loadEngineEnv(engineId);
        return null;
      }
      runtimeStage.value = message;
      runtimeSucceeded.value = false;
      return message;
    } finally {
      runtimeInstalling.value = false;
    }
  }

  /** 取消正在进行的运行时安装 */
  async function cancelEnvInstall() {
    await cancelEngineEnvInstall();
  }

  /** 删除某个环境（释放空间）；返回 null 成功，否则错误文案 */
  async function removeEnv(envId: string): Promise<string | null> {
    try {
      await removeEngineEnv(envId);
      await Promise.all([loadEngineEnvs(), loadEngineEnv()]);
      return null;
    } catch (err) {
      return err instanceof Error ? err.message : String(err);
    }
  }

  /** 切换权重下载镜像（镜像变了，可下载清单随之变化） */
  async function setMirror(mirror: DownloadMirror) {
    const next = await updateDownloadMirror(mirror);
    if (next) settings.value = next;
    await loadCatalog();
  }

  /** 设置"取消下载时是否保留已下载分片"的默认策略 */
  async function setKeepPartial(keep: boolean) {
    const next = await updateKeepPartialDownloads(keep);
    if (next) settings.value = next;
  }

  /** 开关参考音频自动降噪（默认开启；同时影响试听与语料合成） */
  async function setDenoiseEnabled(enabled: boolean) {
    const next = await updateDenoiseEnabled(enabled);
    if (next) settings.value = next;
  }

  /** 开关音色对齐（默认开启；同时影响试听与语料合成） */
  async function setTimbreMatchEnabled(enabled: boolean) {
    const next = await updateTimbreMatchEnabled(enabled);
    if (next) settings.value = next;
  }

  /** 刷新当前生效的代理 + 解析详情（两者一起更新，避免 UI 出现不一致） */
  async function loadEffectiveProxy() {
    const [effective, detail] = await Promise.all([
      fetchEffectiveProxy(),
      fetchProxyResolution(),
    ]);
    effectiveProxy.value = effective;
    proxyResolution.value = detail;
  }

  /** 设置网络代理；返回 null 成功，否则错误文案 */
  async function setProxy(proxyUrl: string | null, useSystemProxy: boolean): Promise<string | null> {
    try {
      const next = await updateProxy(proxyUrl, useSystemProxy);
      if (next) settings.value = next;
      await loadEffectiveProxy();
      return null;
    } catch (err) {
      return err instanceof Error ? err.message : String(err);
    }
  }

  /** 代理总开关；返回 null 成功，否则错误文案 */
  async function setProxyEnabled(enabled: boolean): Promise<string | null> {
    try {
      const next = await updateProxyEnabled(enabled);
      if (next) settings.value = next;
      await loadEffectiveProxy();
      return null;
    } catch (err) {
      return err instanceof Error ? err.message : String(err);
    }
  }

  /** 端口自动探测开关；返回 null 成功，否则错误文案 */
  async function setAutoDetectProxy(enabled: boolean): Promise<string | null> {
    try {
      const next = await updateAutoDetectProxy(enabled);
      if (next) settings.value = next;
      await loadEffectiveProxy();
      return null;
    } catch (err) {
      return err instanceof Error ? err.message : String(err);
    }
  }

  /**
   * 切换数据目录（可选迁移旧数据）；成功后刷新所有与路径相关的数据。
   * 返回**真实迁移报告**，供页面告知用户实际复制了多少（而非笼统的"完成"）。
   */
  async function changeDataDir(
    dir: string,
    migrate: boolean,
    onEvent?: (e: MigrateEvent) => void,
  ): Promise<MigrateReport> {
    const result = await apiSetDataDir(dir, migrate, onEvent);
    settings.value = result.settings;
    // 迁移成功后旧目录不再提示（后端已记录标记，这里同步刷新前端状态）
    legacyDataDir.value = result.legacy_pending ? legacyDataDir.value : null;
    // 路径全变：引擎、素材、音色、数据目录展示都要重取
    await Promise.all([loadAppDataDir(), loadEngines(), loadMaterials(), loadVoices()]);
    await loadSettings();
    return result.report;
  }

  /** 下载某引擎权重；返回 null 表示成功（含用户取消），否则为错误文案 */
  async function startDownload(id: Platform): Promise<string | null> {
    const taskId = `${id}-${Date.now()}`;
    downloadTaskIds.value[id] = taskId;
    downloads.value[id] = { ...emptyDownload(), status: "running" };

    try {
      await downloadEngineWeights(id, taskId, (e) => {
        const d = downloads.value[id];
        if (e.kind === "started") {
          d.filesTotal = e.files_total;
          d.bytesTotal = e.bytes_total;
        } else if (e.kind === "progress") {
          d.percent = e.percent;
          d.filesDone = e.files_done;
          d.filesTotal = e.files_total;
          d.bytesDone = e.bytes_done;
          d.bytesTotal = e.bytes_total;
        } else if (e.kind === "finished") {
          d.status = "done";
          d.percent = 100;
        } else if (e.kind === "error") {
          d.status = "error";
          d.error = e.message;
        }
      });
      downloads.value[id] = { ...downloads.value[id], status: "done", percent: 100 };
      // 权重状态变化会影响引擎列表与环境就绪状态，一起刷新
      await Promise.all([loadEngines(), loadEngineEnv()]);
      return null;
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      // 用户主动取消不算失败：回到未下载状态
      if (message.includes("已取消")) {
        downloads.value[id] = emptyDownload();
        await loadEngines();
        return null;
      }
      downloads.value[id] = { ...downloads.value[id], status: "error", error: message };
      return message;
    } finally {
      downloadTaskIds.value[id] = "";
    }
  }

  /** 取消某引擎正在进行的下载；keepPartial 决定是否保留已下载分片（可续传） */
  async function cancelDownload(id: Platform, keepPartial?: boolean) {
    const taskId = downloadTaskIds.value[id];
    if (!taskId) return;
    await cancelEngineDownload(taskId, keepPartial);
  }

  /** 首次启动总加载 */
  async function bootstrap() {
    await Promise.all([
      loadHardware(),
      loadEngines(),
      loadMaterials(),
      loadVoices(),
      loadAppDataDir(),
      loadSettings(),
      loadCatalog(),
      loadEngineEnv(),
      loadEngineEnvs(),
      loadEffectiveProxy(),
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

  /** 请求聚焦素材库搜索框（由 ⌘F 触发） */
  function requestSearchFocus() {
    pendingSearchFocus.value = true;
  }

  /**
   * 消费"待聚焦搜索框"标志：返回是否需要聚焦，并把标志清零。
   * 供素材库页面在**挂载时与标志变化时**调用，覆盖"同页"与"跨页跳转"两种场景。
   */
  function consumeSearchFocus(): boolean {
    if (!pendingSearchFocus.value) return false;
    pendingSearchFocus.value = false;
    return true;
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
    // 设置与下载
    settings,
    defaultDataDir,
    legacyDataDir,
    catalog,
    downloads,
    catalogOf,
    effectiveProxy,
    proxyResolution,
    // 引擎运行环境
    engineEnvStatus,
    /**
     * 按引擎隔离的环境状态表（`engine_id → status`）。
     *
     * 导出理由：与 `engines` / `materials` 同为 state，按项目惯例应可观测
     * （也便于自动化验证注入与断言）。消费请优先用 `envStatusOf`。
     */
    envStatusByEngine,
    engineEnvs,
    runtimeStage,
    runtimePercent,
    runtimeBytes,
    runtimeLogs,
    runtimeInstalling,
    runtimeSucceeded,
    // 训练 / 命令面板
    training,
    cmdkOpen,
    pendingSearchFocus,
    // 派生
    platformMeta,
    // 动作
    loadHardware,
    refreshUsage,
    loadEngines,
    loadMaterials,
    importMaterialToLibrary,
    removeMaterial,
    loadVoices,
    loadAppDataDir,
    loadSettings,
    loadCatalog,
    loadEngineEnv,
    loadEngineEnvOf,
    envStatusOf,
    loadEngineEnvs,
    installEnv,
    cancelEnvInstall,
    removeEnv,
    setMirror,
    setKeepPartial,
    setDenoiseEnabled,
    setTimbreMatchEnabled,
    setProxy,
    setProxyEnabled,
    setAutoDetectProxy,
    loadEffectiveProxy,
    changeDataDir,
    startDownload,
    cancelDownload,
    bootstrap,
    addVoice,
    removeVoice,
    selectPlatform,
    requestSearchFocus,
    consumeSearchFocus,
  };
});
