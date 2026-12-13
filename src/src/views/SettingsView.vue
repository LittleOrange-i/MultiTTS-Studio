<script setup lang="ts">

/**
 * 组件名必须与路由 `name` 一致 —— `App.vue` 的 `<KeepAlive :include>` 按
 * **组件名**匹配，而本项目路由用懒加载（`() => import(...)`），
 * 组件名由文件名推导、打包后可能被压缩，不可靠。显式声明最稳。
 *
 * 该页在路由表里声明了 `meta.keepAlive`，故会被缓存：切走再回来**恢复现场**。
 */
defineOptions({ name: "settings" });

import { computed, nextTick, onMounted, reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { toast } from "vue-sonner";
import { useAppStore, PLATFORMS, type Platform } from "@/stores/app";
import {
  HardDrive,
  Palette,
  Moon,
  Sun,
  Cpu,
  MemoryStick,
  MonitorSmartphone,
  FolderCog,
  FolderOpen,
  RefreshCw,
  Download,
  X,
  Box,
  Globe,
  Settings2,
  Volume2,
  AlertTriangle,
  CheckCircle2,
  PackageOpen,
  ExternalLink,
  // Stethoscope, // 诊断功能已按需求关闭（2026-11-07）—— 恢复时连同下方「诊断」卡片一起取消注释
} from "lucide-vue-next";
import Card from "@/components/ui/Card.vue";
import Button from "@/components/ui/Button.vue";
import Badge from "@/components/ui/Badge.vue";
import Skeleton from "@/components/ui/Skeleton.vue";
import Progress from "@/components/ui/Progress.vue";
import Dialog from "@/components/ui/Dialog.vue";
import LicenseBadge from "@/components/business/LicenseBadge.vue";
import InstallTaskList from "@/components/business/InstallTaskList.vue";
import { formatBytes, isTauri, type DownloadMirror, type MigrateReport, torchImportRecommendation, importTorchWheels, openExternalUrl, type TorchImportRecommendation, fetchGpuAccelGuide, type GpuAccelGuide, fetchOfflineTrainingWeight } from "@/api";
import { pickDirectory, pickFiles } from "@/api/dialog";
import { cn } from "@/lib/utils";

/** 设置页（v3.0）
 * 引擎卡片展示**真实**安装状态与**权重下载状态**（Rust 扫描引擎目录与权重目录）；
 * 下载镜像可切换（魔搭社区 / HuggingFace / hf-mirror）；
 * 数据目录可在桌面端更改（默认系统桌面，改目录时可选择迁移旧数据）。 */
const store = useAppStore();

/** 本机是否有 NVIDIA 独显（决定"CPU 构建"是否算装错需要修复）。
 *  AMD/Intel 独显没有对应的 torch GPU 构建（Windows 无 ROCm/DirectML 官方轮子），
 *  这类机器上 CPU 版就是正确选择，不能再引导用户去"换 GPU 版"。 */
const hasNvidiaGpu = computed(() =>
  store.hardwareReady
    ? store.hardware.gpus.some((g) => /nvidia/i.test(`${g.vendor} ${g.name}`))
    : false,
);

/** 下载镜像选项（默认魔搭社区，与 Rust DownloadMirror 对齐） */
const MIRRORS: { id: DownloadMirror; label: string; hint: string }[] = [
  { id: "modelscope", label: "魔搭社区", hint: "魔搭社区（国内直连 · 默认）" },
  { id: "huggingface", label: "HuggingFace", hint: "HuggingFace 官方源（海外访问）" },
  { id: "hf-mirror", label: "hf-mirror", hint: "HuggingFace 国内镜像（hf-mirror.com）" },
];

// ── 数据目录更改（二次确认 + 可选迁移）──
const confirmOpen = ref(false);
const pickedDir = ref("");
const migrateOld = ref(true);
const changing = ref(false);
const migratePercent = ref(0);
const migrateText = ref("");

// ── 取消下载确认（是否保留已下载分片）──
const cancelOpen = ref(false);
const cancelTargetId = ref<Platform | null>(null);
const cancelTargetName = ref("");
const cancelKeep = ref(true);

// ── 旧数据迁移结果（真实统计，供用户核对"到底迁了什么"）──
const migrateResult = ref<MigrateReport | null>(null);

const engineLoading = computed(() => store.enginesState === "loading");

/** 某个平台的许可证徽标类型 */
function licenseTypeOf(id: string, nonCommercial?: boolean) {
  if (nonCommercial) return "non-commercial" as const;
  return id === "gsv" || id === "offline" ? ("mit" as const) : ("bilibili" as const);
}

/**
 * 引擎占盘显示（真实扫描结果）。
 *
 * 取 `size_mb`（引擎代码目录）优先，回退 `weights_size_mb`（权重目录）——
 * 本项目的引擎代码多为随运行环境安装的 Python 包，
 * 代码目录通常为空，此时**必须回退到权重体积**，
 * 否则权重下完了还显示"未安装"（实测踩到）。
 *
 * ## P1 复审重构：尺寸只允许出现一次
 *
 * 旧实现把 `weights_size_mb` 同时塞进本函数（回退分支）与
 * `weightsText`（权重文案尾部），引擎卡上出现
 * 「260.0MB · ONNX 权重已就绪 · 260.0MB」的双重尺寸。现在本函数
 * **只在存在独立代码目录时**输出「代码 xxxMB」，权重尺寸一律由
 * `weightsText` 独家承载 —— 两个来源不再重叠。
 */
function engineSizeText(id: string): string {
  const e = store.engineOf(id as Platform);
  if (!e?.code_installed || e.size_mb === null || e.size_mb === undefined) return "";
  return `代码 ${formatBytes(e.size_mb * 1024 * 1024)}`;
}

/** 权重状态文案（真实扫描结果；区分"有权重"与"推理可用"；尺寸独家来源） */
function weightsText(id: string): string {
  const e = store.engineOf(id as Platform);
  if (!e) return "权重状态未知";
  const size =
    e.weights_size_mb !== null ? ` · ${formatBytes(e.weights_size_mb * 1024 * 1024)}` : "";
  return `${e.weights_note}${size}`;
}

/** 当前已接入运行环境的引擎展示名（InstallTaskList 摘要用） */
const wiredEngineLabel = computed(() => {
  const id = store.engineEnvStatus.engine_id;
  return PLATFORMS.find((p) => p.id === id)?.name ?? "运行环境";
});

/** Index 运行时各项就绪情况（全部来自真实检测） */
const runtimeRows = computed(() => [
  { label: "uv 组件", ok: store.engineEnvStatus.uv_ready },
  { label: "自带 Python 3.10", ok: store.engineEnvStatus.python_ready },
  { label: "引擎环境", ok: store.engineEnvStatus.venv_ready },
  { label: "推理依赖", ok: store.engineEnvStatus.deps_ready },
  { label: "模型权重", ok: store.engineEnvStatus.weights_ready },
]);

/** 硬件摘要行 */
const hardwareRows = computed(() => {
  const hw = store.hardware;
  const rows: { icon: unknown; label: string; value: string }[] = [];
  if (!store.hardwareReady) return rows;

  rows.push({ icon: Cpu, label: "处理器", value: `${hw.cpu_name} · ${hw.cpu_cores} 核` });
  rows.push({
    icon: MonitorSmartphone,
    label: "显卡",
    value: store.gpuLabel,
  });
  if (store.vramTotalGb !== null) {
    rows.push({
      icon: MonitorSmartphone,
      label: store.vramIsShared ? "共享内存" : "显存",
      value: `${store.vramTotalGb}GB`,
    });
  }
  rows.push({
    icon: MemoryStick,
    label: "内存",
    value: `${(hw.mem_total_mb / 1024).toFixed(1)}GB`,
  });
  if (hw.disk_total_gb !== null) {
    rows.push({
      icon: HardDrive,
      label: "磁盘",
      value: `可用 ${(hw.disk_available_gb ?? 0).toFixed(0)} / ${hw.disk_total_gb.toFixed(0)}GB`,
    });
  }
  rows.push({ icon: Cpu, label: "系统", value: `${hw.os_name} ${hw.os_version}` });
  return rows;
});

async function recheck() {
  await Promise.all([store.loadHardware(), store.loadEngines(), loadGpuGuide()]);
  toast.success("已重新检测设备与引擎");
}

/** 复制数据目录路径 */
async function copyDir() {
  if (!store.appDataDir) return;
  try {
    await navigator.clipboard.writeText(store.appDataDir);
    toast.success("已复制数据目录路径");
  } catch {
    toast.error("复制失败，请手动选择复制");
  }
}

// ── GPU 推理加速（ONNX Runtime · CUDA 13）────────────────────────────
// 只展示「怎么装 + 本机驱动是否满足」；ORT 是否真的启用 CUDA EP 由引擎侧
// `python -m mtts_engine gpu-check` 实测（available ≠ usable）。
const gpuGuide = ref<GpuAccelGuide | null>(null);

async function loadGpuGuide() {
  try {
    gpuGuide.value = await fetchGpuAccelGuide();
  } catch {
    gpuGuide.value = null; // 浏览器预览 / 后端异常：不渲染该卡片
  }
}

async function copyText(text: string, label: string) {
  try {
    await navigator.clipboard.writeText(text);
    toast.success(`已复制${label}`);
  } catch {
    toast.error("复制失败，请手动选择复制");
  }
}

/** 步骤文案形如「说明：命令」，复制时只取冒号后的命令部分 */
function cmdOf(step: string): string {
  const i = step.lastIndexOf("：");
  return i >= 0 ? step.slice(i + 1).trim() : step.trim();
}

/** 某引擎的下载状态 */
function dlOf(id: string) {
  return store.downloads[id as Platform];
}

/** 该引擎在当前镜像下能否下载 */
function canDownload(id: string): boolean {
  return store.catalogOf(id as Platform)?.available ?? false;
}

/** 下载按钮提示（未收录原因等人话说明） */
function downloadHint(id: string): string {
  return store.catalogOf(id as Platform)?.note ?? "";
}

/** 下载引擎权重（进度由 store 维护） */
async function downloadEngine(id: string, name: string) {
  if (!canDownload(id)) {
    toast.warning(downloadHint(id) || "当前镜像未收录该引擎，请切换镜像");
    return;
  }
  const err = await store.startDownload(id as Platform);
  if (err) toast.error(err);
  else toast.success(`${name} 权重下载完成`);
}

// ── 离线包微调训练权重（P1 复审补的 UI 入口）────────────────────────
// 推理 ONNX 仓库不带训练权重；melo 微调（向导「克隆转译」）硬需
// checkpoint.pth + config.json（→ models/melo-train/，约 208MB）。
// 此前该命令只在 API 层存在、无任何 UI 通道，用户只能手工搬运文件。
const trainWeight = reactive({ active: false, percent: 0, note: "" });

async function fetchTrainWeight() {
  if (trainWeight.active) return;
  trainWeight.active = true;
  trainWeight.percent = 0;
  trainWeight.note = "";
  try {
    await fetchOfflineTrainingWeight(`tw-${Date.now()}`, (e) => {
      if (e.kind === "progress") trainWeight.percent = e.percent;
      else if (e.kind === "error") trainWeight.note = e.message;
    });
    if (trainWeight.note) {
      toast.warning(`训练权重下载有问题：${trainWeight.note}`);
    } else {
      toast.success("微调训练权重已就绪（models/melo-train/）");
    }
  } catch (err) {
    toast.error(String(err));
  } finally {
    trainWeight.active = false;
  }
}

/** 取消下载（弹窗让用户决定是否保留已下载分片） */
function askCancel(id: Platform, name: string) {
  cancelTargetId.value = id;
  cancelTargetName.value = name;
  // 默认选中设置里的策略（默认"保留"）
  cancelKeep.value = store.settings.keep_partial_downloads;
  cancelOpen.value = true;
}

/** 确认取消下载：keepPartial 决定保留还是删除已下载分片 */
async function confirmCancel() {
  const id = cancelTargetId.value;
  if (!id) return;
  await store.cancelDownload(id, cancelKeep.value);
  cancelOpen.value = false;
  toast.success(
    cancelKeep.value ? "已取消下载，分片已保留，可随时续传" : "已取消下载，临时分片已删除",
  );
}

/** 修改"取消下载时保留分片"的默认策略 */
async function changeKeepPartial(keep: boolean) {
  try {
    await store.setKeepPartial(keep);
    toast.success(keep ? "取消下载时将保留分片" : "取消下载时将删除分片");
  } catch (err) {
    toast.error(err instanceof Error ? err.message : String(err));
  }
}

/** 开关「参考音频自动降噪」（默认开启；同时影响试听与离线包语料） */
async function changeDenoise(enabled: boolean) {
  try {
    await store.setDenoiseEnabled(enabled);
    toast.success(
      enabled
        ? "已开启自动降噪：克隆前净化参考音频，产物去直流/轰鸣/削波"
        : "已关闭自动降噪：将直接使用原始参考音频（背景声会被克隆）",
    );
  } catch (err) {
    toast.error(err instanceof Error ? err.message : String(err));
  }
}

/** 开关「音色对齐」（默认开启；候选择优 + 零相位限幅包络 EQ） */
async function changeTimbreMatch(enabled: boolean) {
  try {
    await store.setTimbreMatchEnabled(enabled);
    toast.success(
      enabled
        ? "已开启音色对齐：多候选择优 + 限幅包络 EQ，更贴近原声"
        : "已关闭音色对齐：将直接使用模型原始输出",
    );
  } catch (err) {
    toast.error(err instanceof Error ? err.message : String(err));
  }
}

/** 安装某引擎的运行环境（真实下载 uv → Python → 依赖，需要数分钟） */
async function installRuntime() {
  const err = await store.installEnv();
  if (err) toast.error(err);
  else toast.success("运行环境安装完成，可以开始合成试听");
}

/** 取消正在进行的运行时安装 */
async function cancelRuntime() {
  await store.cancelEnvInstall();
}

/** 删除某个环境（释放空间；相同依赖的引擎共用同一环境） */
async function removeEnv(env: { id: string; label: string; engines: string[] }) {
  const err = await store.removeEnv(env.id);
  if (err) {
    toast.error(err);
    return;
  }
  const shared = env.engines.length > 1 ? `（${env.engines.length} 个引擎共用该环境，均会回到未就绪）` : "";
  toast.success(`已删除「${env.label}」${shared}`);
}

// ── torch 轮子离线导入 ──
// 第三方渠道（网盘/镜像/别的电脑）下载一次 → 多台设备导入 → 安装跳过 3.2GB 下载。
// 推荐什么构建（CUDA/CPU/macOS）由后端按实际硬件评估，UI 只负责如实展示。
const torchRec = ref<TorchImportRecommendation | null>(null);
const importingTorch = ref(false);

/** 当前导入细节：正在校验/复制哪个轮子、复制进度（后端 Channel 实时推送） */
const importDetail = ref<{
  file: string;
  phase: "validating" | "copying" | "done";
  copied: number;
  total: number;
} | null>(null);

/** 导入细节文案：校验阶段无确定进度，复制阶段给字节与百分比 */
const importDetailText = computed(() => {
  const d = importDetail.value;
  if (!d) return "";
  if (d.phase === "validating") return `正在校验 ${d.file}（版本 / 平台 / 包结构）…`;
  if (d.phase === "copying") {
    const pct = d.total > 0 ? Math.round((d.copied / d.total) * 100) : 0;
    return `正在复制 ${d.file}：${formatBytes(d.copied)} / ${formatBytes(d.total)}（${pct}%）`;
  }
  return d.file + " 处理完成";
});

/** 复制进度百分比；null = 不确定态（校验阶段），进度条走 indeterminate */
const importPercent = computed(() => {
  const d = importDetail.value;
  if (!d || d.phase !== "copying" || d.total === 0) return null;
  return Math.min(100, (d.copied / d.total) * 100);
});

/** 导入分型的展示名（与 api 的 variant 标识对应） */
const VARIANT_LABELS: Record<string, string> = {
  "cuda128-windows": "GPU · CUDA 12.8",
  "cpu-windows": "CPU 版",
  "mps-macos": "macOS · MPS/CPU",
  "cpu-linux": "Linux · PyPI",
  "unsupported-macos-intel": "不可用（Intel Mac）",
};

async function refreshTorchRec() {
  try {
    torchRec.value = await torchImportRecommendation();
  } catch {
    torchRec.value = null; // 非桌面环境 / 后端异常：不渲染导入卡
  }
}

async function importWheels() {
  if (importingTorch.value) return;
  const files = await pickFiles(["whl"], "选择 torch 轮子（.whl）");
  if (!files.length) return;
  importingTorch.value = true;
  importDetail.value = null;
  try {
    const out = await importTorchWheels(files, (e) => {
      // 实时细节：校验阶段走不确定态，复制阶段推字节进度与百分比
      if (e.kind === "start") {
        importDetail.value = { file: e.file, phase: "validating", copied: 0, total: e.size ?? 0 };
      } else if (e.kind === "copying") {
        importDetail.value = { file: e.file, phase: "copying", copied: 0, total: e.total ?? 0 };
      } else if (e.kind === "progress" && importDetail.value?.file === e.file) {
        importDetail.value.copied = e.copied ?? 0;
        importDetail.value.total = e.total ?? importDetail.value.total;
      } else if (e.kind === "done") {
        importDetail.value = {
          file: e.file,
          phase: "done",
          copied: 0,
          total: 0,
        };
      }
    });
    if (out.imported.length) toast.success(`已导入 ${out.imported.length} 个轮子`);
    if (out.skipped.length) toast.info(`${out.skipped.length} 个轮子已存在，跳过复制`);
    if (out.ready) {
      toast.success("所需轮子已齐备 —— 下次安装将跳过 torch 下载");
    } else if (out.missing.length) {
      toast.warning(`还缺：${out.missing.join("、")}（补齐安装只会下载缺失部分）`);
    }
  } catch (err) {
    toast.error(err instanceof Error ? err.message : String(err));
  } finally {
    importingTorch.value = false;
    importDetail.value = null;
    await refreshTorchRec();
    await Promise.all([store.loadEngineEnvs(), store.loadEngineEnv()]);
  }
}

/** 打开手动下载链接：Tauri webview 不响应 target="_blank"，必须交给系统浏览器 */
async function openLink(url: string) {
  if (isTauri()) {
    try {
      await openExternalUrl(url);
      return;
    } catch (err) {
      toast.error(err instanceof Error ? err.message : String(err));
      return;
    }
  }
  window.open(url, "_blank", "noopener");
}

void refreshTorchRec();

// ── 网络代理：配置已移入独立「代理」页，这里只做状态摘要 ──
const router = useRouter();
const route = useRoute();

// ── 跨页定位（P1 复审）────────────────────────────────────────────
// 向导「去安装试听环境」跳过来时，页面停在顶部的引擎中心权重列表，
// 而 IndexTTS 卡亮着「权重已就绪」——与「无法试听」自相矛盾的观感，
// 真正的入口「引擎运行环境」卡在屏幕外。`?focus=runtime` 时滚动到
// 运行环境卡并短暂高亮，让跳转有落点。
const runtimeHighlight = ref(false);

function scrollToRuntimeCard() {
  document
    .getElementById("runtime-card")
    ?.scrollIntoView({ behavior: "smooth", block: "start" });
  runtimeHighlight.value = true;
  window.setTimeout(() => (runtimeHighlight.value = false), 2400);
}

onMounted(async () => {
  void loadGpuGuide();
  if (route.query.focus === "runtime") {
    // 等首屏数据渲染完再滚，避免定位到滚动前的高度
    await nextTick();
    scrollToRuntimeCard();
  }
});

/** IndexTTS 权重已就绪但运行环境未装：试听/克隆需要的其实是后者。
 *  此时引擎卡的绿色「权重已就绪」与向导的「无法试听」互相矛盾，
 *  必须在这里给出缺失的是什么、以及直达安装动作。 */
const runtimeGuideNeeded = computed(
  () =>
    !store.engineEnvStatus.ready &&
    !store.runtimeInstalling &&
    (store.engineEnvStatus.weights_ready || store.engineOf("index")?.weights_installed),
);

/** 运行环境缺什么的明细（按安装链路顺序，人话列举） */
const missingRuntimeText = computed(() => {
  const st = store.engineEnvStatus;
  const missing: string[] = [];
  if (!st.uv_ready) missing.push("uv 组件");
  if (!st.python_ready) missing.push("自带 Python");
  if (!st.venv_ready) missing.push("引擎环境");
  if (!st.deps_ready) missing.push("推理依赖");
  if (!missing.length) missing.push("运行环境");
  return missing.join("、");
});

function focusRuntimeCard() {
  scrollToRuntimeCard();
}
/** 代理状态摘要（人话，一眼看懂当前是否走代理） */
const proxySummary = computed(() => {
  if (!store.settings.proxy_enabled) return "代理总开关已关闭，所有网络请求直连";
  const addr = store.proxyResolution.effective;
  return addr ? `当前生效：${addr}` : "代理已开启，但未找到可用配置（当前直连）";
});

/** 主题读写（经 computed 收口，避免模板里直接给 store 的 state 赋值） */
const currentTheme = computed({
  get: () => store.theme,
  set: (value: "dark" | "light") => {
    store.theme = value;
  },
});

/** 切换下载镜像 */
async function chooseMirror(mirror: DownloadMirror) {
  if (store.settings.download_mirror === mirror) return;
  try {
    await store.setMirror(mirror);
    toast.success("下载镜像已切换");
  } catch (err) {
    toast.error(err instanceof Error ? err.message : String(err));
  }
}

/** 打开系统文件夹选择器（浏览器态经 api 层返回 null） */
async function pickDir() {
  try {
    const picked = await pickDirectory("选择数据目录");
    if (!picked) {
      // null = 用户取消，或当前不在桌面应用中
      if (!isTauri()) toast.error("仅在桌面应用中可更改数据目录");
      return;
    }
    pickedDir.value = picked;
    migrateOld.value = true;
    migratePercent.value = 0;
    migrateText.value = "";
    confirmOpen.value = true;
  } catch (err) {
    toast.error(`打开目录选择器失败：${err instanceof Error ? err.message : String(err)}`);
  }
}

/** 确认更改目录（可选迁移旧数据） */
async function confirmChangeDir() {
  changing.value = true;
  migratePercent.value = 0;
  migrateText.value = "";
  try {
    await store.changeDataDir(pickedDir.value, migrateOld.value, (e) => {
      if (e.kind === "scanning") {
        migrateText.value = e.files_total ? `正在迁移 ${e.files_total} 个文件…` : "正在迁移…";
      } else if (e.kind === "progress") {
        migratePercent.value = e.percent;
        migrateText.value = `已复制 ${e.files_done}/${e.files_total} 个文件`;
      }
    });
    toast.success("数据目录已切换");
    confirmOpen.value = false;
  } catch (err) {
    toast.error(err instanceof Error ? err.message : String(err));
  } finally {
    changing.value = false;
  }
}

/** 把旧版本数据目录里的数据迁移到当前目录（展示**真实**迁移统计） */
async function migrateLegacy() {
  changing.value = true;
  migratePercent.value = 0;
  migrateText.value = "";
  try {
    const report = await store.changeDataDir(store.appDataDir, true, (e) => {
      if (e.kind === "scanning") {
        migrateText.value = e.files_total ? `正在迁移 ${e.files_total} 个文件…` : "正在迁移…";
      } else if (e.kind === "progress") {
        migratePercent.value = e.percent;
        migrateText.value = `已复制 ${e.files_done}/${e.files_total} 个文件`;
      }
    });
    // 展示真实结果（复制了多少），而不是笼统的"完成"
    migrateResult.value = report;
    if (report.skipped) {
      toast.warning(report.message);
    } else {
      toast.success(
        `迁移完成：复制 ${report.files_copied} 个文件（${formatBytes(report.bytes_copied)}）`,
      );
    }
  } catch (err) {
    toast.error(err instanceof Error ? err.message : String(err));
  } finally {
    changing.value = false;
  }
}

/** 镜像分段按钮样式（与主题分段保持一致） */
function segClass(active: boolean) {
  return cn(
    "inline-flex h-6 items-center rounded-[var(--radius-chip)] px-2 text-xs transi-feedback focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring",
    active ? "bg-card font-medium text-foreground" : "text-muted-foreground hover:text-foreground",
  );
}
</script>

<template>
  <main class="flex flex-1 flex-col overflow-y-auto">
    <div class="mx-auto w-full max-w-2xl space-y-6 p-6 max-md:p-4">
      <header class="enter-stagger flex items-start justify-between gap-4" style="--stagger-i: 0">
        <div class="space-y-1">
          <h1 class="font-display text-display font-semibold text-foreground">设置</h1>
          <p class="text-xs text-muted-foreground">引擎管理、设备信息与外观偏好</p>
        </div>
        <Button variant="outline" size="sm" @click="recheck">
          <RefreshCw class="size-3.5" /> 重新检测
        </Button>
      </header>

      <!-- 引擎中心（真实安装状态 + 权重下载） -->
      <Card class="enter-stagger p-4" style="--stagger-i: 1">
        <div
          class="mb-3 flex items-center justify-between gap-3 border-b border-border pb-2.5"
        >
          <div class="flex items-center gap-2 text-sm font-semibold text-foreground">
            <HardDrive class="size-4 text-faint-foreground" /> 引擎中心
          </div>
          <!-- 权重下载镜像（默认魔搭社区） -->
          <div class="flex items-center gap-1.5">
            <span class="text-2xs text-muted-foreground">下载镜像</span>
            <div
              class="flex gap-0.5 rounded-[var(--radius-control)] border border-border-strong bg-muted p-0.5"
            >
              <button
                v-for="m in MIRRORS"
                :key="m.id"
                :title="m.hint"
                :class="segClass(store.settings.download_mirror === m.id)"
                @click="chooseMirror(m.id)"
              >
                {{ m.label }}
              </button>
            </div>
          </div>
        </div>

        <div v-if="engineLoading" class="space-y-2">
          <Skeleton v-for="i in 4" :key="i" class="h-12" />
        </div>

        <div v-else class="space-y-1.5">
          <div
            v-for="p in PLATFORMS"
            :key="p.id"
            class="flex min-h-12 items-center gap-3 rounded-[var(--radius-control)] border border-transparent bg-card px-2.5 py-2 transi-feedback hover:border-border hover:bg-accent-subtle"
          >
            <span :class="cn('size-2.5 shrink-0 rounded-full bg-plat-' + p.id)" />
            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-2 text-sm font-medium text-foreground">
                <span class="truncate">{{ p.name }}</span>
                <LicenseBadge :type="licenseTypeOf(p.id, p.licenseNote === 'non-commercial')" />
                <!-- CPU 可用性标识：引擎的固有技术属性，**与是否安装无关** ——
                     未安装时也要如实告知"这个能不能用 CPU 跑"，
                     否则无独显用户要等下载完才发现跑不动 -->
                <span
                  class="inline-flex h-[18px] shrink-0 items-center gap-1 rounded-[var(--radius-chip)] border px-1.5 text-2xs font-medium"
                  :class="
                    p.cpuCapable
                      ? 'border-success-line bg-success-soft text-success'
                      : 'border-border bg-muted text-faint-foreground'
                  "
                  :title="p.cpuNote"
                >
                  <Cpu class="size-2.5" />
                  {{ p.cpuCapable ? "支持 CPU" : "需 GPU" }}
                </span>
              </div>
              <div class="text-2xs text-muted-foreground">
                建议 {{ p.recommendVram }}GB 显存 · {{ weightsText(p.id)
                }}<template v-if="engineSizeText(p.id)">
                  · {{ engineSizeText(p.id) }}</template>
              </div>
              <!-- 检测依据：只在**异常态**展示（权重未下载 / 有权重但推理不可用）。
                   P1 复审：正常态它重复 badge 已说的「已就绪」，且对纯权重资产
                   会打出「未放置引擎源码目录」这类噪音（本项目引擎代码随运行
                   环境安装，源码目录缺席是常态而非缺陷）。 -->
              <div
                v-if="store.engineOf(p.id) && !store.engineOf(p.id)?.inference_weights_ready"
                class="truncate text-2xs text-faint-foreground"
                :title="store.engineOf(p.id)!.detection"
              >
                {{ store.engineOf(p.id)!.detection }}
              </div>
              <!-- 已有权重但推理用不了：明确告知并给出下载入口 -->
              <div
                v-if="
                  store.engineOf(p.id)?.weights_installed &&
                  !store.engineOf(p.id)?.inference_weights_ready
                "
                class="truncate text-2xs text-warning"
                :title="store.engineOf(p.id)!.weights_note"
              >
                {{ store.engineOf(p.id)!.weights_note }} —— 点右侧按钮下载可用的 ONNX 权重
              </div>

              <!-- IndexTTS 权重就绪但运行环境未装（P1 复审）：向导说「无法试听」、
                   这里却亮绿灯 —— 用户不知道缺的是什么。给出缺失项与直达安装。 -->
              <div v-if="p.id === 'index' && runtimeGuideNeeded" class="mt-0.5 flex items-center gap-2">
                <span class="text-2xs text-warning">
                  权重已就绪，但
                  {{ missingRuntimeText }}未安装 —— 本地试听与克隆合成需要它
                </span>
                <Button size="sm" variant="text" @click="focusRuntimeCard">
                  <Download class="size-3.5" /> 去安装（下方运行环境卡）
                </Button>
              </div>

              <!-- 离线包专属：微调训练权重（推理 ONNX 仓库不带；向导「克隆转译」硬前置）。
                   P1 复审：状态来自后端真实文件检测（train_weight_ready），已就绪
                   显示对勾而不是恒挂一个「补齐」按钮。 -->
              <div v-if="p.id === 'offline'" class="mt-0.5 flex items-center gap-2">
                <template v-if="store.engineOf('offline')?.train_weight_ready">
                  <CheckCircle2 class="size-3 shrink-0 text-success" />
                  <span class="text-2xs text-success">
                    微调训练权重已就绪（models/melo-train/，checkpoint + config）
                  </span>
                </template>
                <template v-else>
                  <Button
                    size="sm"
                    variant="text"
                    :disabled="trainWeight.active"
                    @click="fetchTrainWeight"
                  >
                    <Download class="size-3.5" />
                    {{ trainWeight.active ? "下载训练权重中…" : "补齐微调训练权重" }}
                  </Button>
                  <span
                    v-if="trainWeight.active"
                    class="text-2xs text-muted-foreground tnum"
                  >{{ trainWeight.percent.toFixed(0) }}%</span>
                  <span
                    v-else-if="trainWeight.note"
                    class="truncate text-2xs text-destructive"
                    :title="trainWeight.note"
                  >{{ trainWeight.note }}</span>
                  <span v-else class="text-2xs text-faint-foreground">
                    未下载 —— melo 微调需 checkpoint.pth + config.json（约 208MB →
                    models/melo-train/）
                  </span>
                </template>
              </div>

              <!-- 下载进度（真实字节/文件计数） -->
              <div v-if="dlOf(p.id).status === 'running'" class="mt-1.5 space-y-1">
                <Progress
                  :model-value="dlOf(p.id).percent"
                  :platform="p.id"
                  status="running"
                />
                <div class="text-2xs text-muted-foreground tnum">
                  {{ dlOf(p.id).filesDone }}/{{ dlOf(p.id).filesTotal }} 文件 ·
                  {{ formatBytes(dlOf(p.id).bytesDone) }} /
                  {{ formatBytes(dlOf(p.id).bytesTotal) }}
                </div>
              </div>
              <div
                v-else-if="dlOf(p.id).status === 'error'"
                class="mt-1 truncate text-2xs text-destructive"
                :title="dlOf(p.id).error"
              >
                下载失败：{{ dlOf(p.id).error }}
              </div>
            </div>

            <div class="flex shrink-0 items-center gap-1.5">
              <Badge :variant="store.engineOf(p.id)?.inference_weights_ready ? 'success' : 'outline'">
                {{ store.engineOf(p.id)?.inference_weights_ready ? "权重已就绪" : "权重未就绪" }}
              </Badge>
              <template v-if="dlOf(p.id).status === 'running'">
                <Button size="sm" variant="outline" @click="askCancel(p.id, p.name)">
                  <X class="size-3.5" /> 取消
                </Button>
              </template>
              <template v-else-if="!store.engineOf(p.id)?.inference_weights_ready">
                <Button
                  size="sm"
                  variant="outline"
                  :disabled="!canDownload(p.id)"
                  :title="downloadHint(p.id)"
                  @click="downloadEngine(p.id, p.name)"
                >
                  <Download class="size-3.5" />
                  {{
                    dlOf(p.id).status === "error"
                      ? "重试"
                      : store.engineOf(p.id)?.weights_installed
                        ? "重下 ONNX"
                        : "下载"
                  }}
                </Button>
              </template>
            </div>
          </div>
        </div>
      </Card>

      <!-- 引擎运行环境（真实：uv → Python → 隔离环境 → 依赖 → 权重）。
           P1 复审：向导「去安装试听环境」的落地锚点 —— ?focus=runtime 时
           自动滚动到本卡并短暂高亮（id=runtime-card + ring）。 -->
      <Card
        id="runtime-card"
        class="enter-stagger scroll-mt-6 transi-shadow"
        :class="runtimeHighlight ? 'ring-2 ring-primary ring-offset-2 ring-offset-background' : ''"
        style="--stagger-i: 2"
      >
        <div class="mb-3 flex items-center justify-between gap-3 border-b border-border pb-2.5">
          <div class="flex items-center gap-2 text-sm font-semibold text-foreground">
            <Box class="size-4 text-faint-foreground" /> 引擎运行环境
          </div>
          <div class="flex items-center gap-1.5">
            <!-- 运行策略标识：无独显用户最关心的信息 -->
            <span
              class="inline-flex h-[18px] items-center gap-1 rounded-[var(--radius-chip)] border border-success-line bg-success-soft px-1.5 text-2xs font-medium text-success"
              title="本环境可直接在纯 CPU 上运行推理（速度较慢），无需独立显卡"
            >
              <Cpu class="size-2.5" /> 支持 CPU 运行
            </span>
            <Badge :variant="store.engineEnvStatus.ready ? 'success' : 'secondary'">
              {{ store.engineEnvStatus.ready ? "已就绪" : "未就绪" }}
            </Badge>
          </div>
        </div>

        <div class="space-y-2.5">
          <dl class="grid grid-cols-2 gap-x-4 gap-y-1.5 text-xs max-sm:grid-cols-1">
            <div
              v-for="row in runtimeRows"
              :key="row.label"
              class="flex items-center justify-between gap-2"
            >
              <dt class="text-muted-foreground">{{ row.label }}</dt>
              <dd>
                <Badge :variant="row.ok ? 'success' : 'secondary'">
                  {{ row.ok ? "已就绪" : "未安装" }}
                </Badge>
              </dd>
            </div>
            <!-- 实际安装的 PyTorch 构建：GPU/CPU 一眼可见（解析自 torch/version.py）。
                 CPU 版在有独显的机器上意味着推理慢数倍，用警告色提示去「补齐 / 重新安装」 -->
            <div
              v-if="store.engineEnvStatus.torch"
              class="flex items-center justify-between gap-2"
            >
              <dt class="text-muted-foreground">PyTorch 构建</dt>
              <dd class="flex items-center gap-1.5">
                <Badge
                  :variant="
                    store.engineEnvStatus.torch.cuda || !hasNvidiaGpu ? 'success' : 'warning'
                  "
                  :title="
                    store.engineEnvStatus.torch.cuda
                      ? `CUDA ${store.engineEnvStatus.torch.cuda} 构建，推理走独立显卡（IndexTTS 官方要求 cu128；引擎侧 ONNX 推理走 CUDA 13，见下方「GPU 推理加速」）`
                      : hasNvidiaGpu
                        ? 'CPU 构建：本机有 NVIDIA 显卡，推理会慢数倍，点「补齐 / 重新安装」换 GPU 版'
                        : 'CPU 构建：本机未检测到 NVIDIA 显卡，这就是正确选择（AMD/Intel 显卡暂无官方 GPU 版 torch 轮子）'
                  "
                >
                  {{
                    store.engineEnvStatus.torch.cuda
                      ? `GPU · CUDA ${store.engineEnvStatus.torch.cuda}`
                      : "CPU 版"
                  }}
                </Badge>
                <span class="text-2xs text-faint-foreground">
                  {{ store.engineEnvStatus.torch.version }}
                </span>
              </dd>
            </div>
          </dl>

          <p class="text-2xs text-muted-foreground">{{ store.engineEnvStatus.note }}</p>

          <!--
            安装进度（v4.3 重构）：
            - uv 组件下载：有精确百分比，用确定进度条
            - 依赖安装：改用 InstallTaskList 呈现**单项进度**（每项一条），
              自动展开、完成后自动收起为摘要（替代原先固定高度带滚动条的 <pre>）
          -->
          <!--
            安装进度说明（v4.5 收敛）：
            进度条与字节明细**统一由下面的 InstallTaskList 呈现**（含单项进度、
            自动展开、完成自动收起）。此处只保留一行阶段文案 ——
            它承担"还没进入依赖下载"的阶段说明（如 uv 组件、自带 Python、引擎源码），
            那些阶段没有依赖项列表，需要这行文字告知"现在在做什么"。

            此前这里另有一条 Progress + 阶段文案，与卡片内的进度条**完全重叠**，
            同一屏出现两条进度条（实测截图里可见），属冗余，已移除。
          -->
          <div v-if="store.runtimeInstalling" class="text-2xs text-muted-foreground">
            {{ store.runtimeStage }}
          </div>

          <!-- 结构化安装任务列表（安装中展开；结束后保留摘要可回看） -->
          <InstallTaskList
            v-if="store.runtimeLogs.length || store.runtimeInstalling"
            :logs="store.runtimeLogs"
            :active="store.runtimeInstalling"
            :succeeded="store.runtimeSucceeded"
            :engine-label="wiredEngineLabel"
            :bytes="store.runtimeBytes"
            :percent="store.runtimePercent"
          />

          <!-- 环境清单：按依赖集合隔离；相同集合共用同一环境，不重复下载 -->
          <div
            v-if="store.engineEnvs.length"
            class="space-y-1.5 border-t border-border-subtle pt-2.5"
          >
            <div class="text-xs text-muted-foreground">
              运行环境（依赖集合相同则共用同一环境，共享 Python 与包缓存，不重复占空间）
            </div>
            <div
              v-for="env in store.engineEnvs"
              :key="env.id"
              class="flex items-center justify-between gap-2 rounded-[var(--radius-control)] border border-border bg-card px-2.5 py-2"
            >
              <div class="min-w-0 flex-1 space-y-0.5">
                <div class="flex items-center gap-2 text-xs text-foreground">
                  <span class="font-medium">{{ env.label }}</span>
                  <Badge :variant="env.ready ? 'success' : 'secondary'">
                    {{ env.ready ? "已安装" : "未安装" }}
                  </Badge>
                  <!-- 实测安装的 PyTorch 构建：仅"NVIDIA 显卡机器上出现 CPU 版"才算装错需要补齐；
                       AMD/Intel 独显与无卡机器的 CPU 版就是正确选择，不误导用户去换 GPU 版 -->
                  <Badge
                    v-if="env.torch"
                    :variant="env.torch.cuda || !hasNvidiaGpu ? 'success' : 'warning'"
                    :title="
                      env.torch.cuda
                        ? `PyTorch ${env.torch.version}（GPU · CUDA ${env.torch.cuda} 构建；IndexTTS 官方要求 cu128，引擎侧 ONNX 推理走 CUDA 13）`
                        : hasNvidiaGpu
                          ? `PyTorch ${env.torch.version}（CPU 构建：本机有 NVIDIA 显卡，推理慢数倍，点「补齐 / 重新安装」换 GPU 版）`
                          : `PyTorch ${env.torch.version}（CPU 构建：本机未检测到 NVIDIA 显卡，这就是正确选择）`
                    "
                  >
                    {{ env.torch.cuda ? `GPU · CUDA ${env.torch.cuda}` : "CPU 版 torch" }}
                  </Badge>
                  <span class="text-2xs text-faint-foreground">Python {{ env.python }}</span>
                </div>
                <div
                  class="truncate text-2xs text-faint-foreground"
                  :title="
                    env.source_repo ??
                    (env.packages.length ? env.packages.join(' + ') : '（依赖来自官方源码安装）')
                  "
                >
                  {{
                    env.source_repo
                      ? `源码：${env.source_repo}`
                      : env.packages.length
                        ? `依赖：${env.packages.join(" + ")}`
                        : "依赖：随官方源码安装（无显式包列表）"
                  }}
                </div>
                <div class="text-2xs text-faint-foreground">
                  使用者：{{ env.engines.join("、") }}
                  <template v-if="env.engines.length > 1">（共用）</template>
                  <template v-if="env.size_mb !== null">
                    · 占 {{ formatBytes(env.size_mb * 1024 * 1024) }}
                  </template>
                </div>
              </div>
              <Button
                size="sm"
                variant="outline"
                :disabled="!env.ready || store.runtimeInstalling"
                :title="`删除环境目录：${env.path}`"
                @click="removeEnv(env)"
              >
                删除环境
              </Button>
            </div>
          </div>

          <!--
            torch 轮子离线导入：第三方渠道（网盘/镜像/别的电脑）下载一次 → 多台设备导入。
            推荐什么构建由后端按实际硬件评估（有 N 卡 → CUDA；无 → CPU；Apple Silicon → MPS；
            Intel Mac → 如实评估为不可本地推理）。导入齐备后安装跳过对应下载。
          -->
          <div
            v-if="torchRec"
            class="space-y-2 rounded-[var(--radius-control)] border border-border bg-muted/40 px-2.5 py-2"
          >
            <div class="flex items-center justify-between gap-2">
              <div class="text-xs text-muted-foreground">
                torch 离线导入（第三方渠道下载一次、多台设备复用；导入齐备后安装跳过下载）
              </div>
              <Badge
                v-if="torchRec.wheels.length"
                :variant="torchRec.all_ready ? 'success' : 'outline'"
              >
                {{ torchRec.all_ready ? "轮子已齐备" : "未齐备" }}
              </Badge>
            </div>
            <p class="text-2xs text-muted-foreground">
              <strong>设备评估（{{ VARIANT_LABELS[torchRec.variant] ?? torchRec.variant }}）：</strong
              >{{ torchRec.reason }}
            </p>
            <div
              v-for="w in torchRec.wheels"
              :key="w.file"
              class="flex flex-wrap items-center gap-x-2 gap-y-1 text-2xs"
            >
              <Badge :variant="w.present ? 'success' : 'warning'">
                {{ w.present ? "已就绪" : "未导入" }}
              </Badge>
              <span class="font-mono text-foreground" :title="w.file">{{ w.file }}</span>
              <span class="text-faint-foreground">{{ w.size_text }}</span>
              <a
                v-for="(u, i) in w.urls"
                :key="u"
                :href="u"
                target="_blank"
                rel="noopener noreferrer"
                class="inline-flex items-center gap-0.5 text-primary hover:underline"
                title="手动下载地址：下载后点下方「导入」"
                @click.prevent="openLink(u)"
              >
                <ExternalLink class="size-3" />
                {{ i === 0 ? "阿里云镜像" : "PyTorch 官方" }}
              </a>
            </div>
            <div class="flex items-center gap-2">
              <Button
                size="sm"
                variant="outline"
                :disabled="importingTorch || torchRec.variant === 'unsupported-macos-intel'"
                @click="importWheels"
              >
                <PackageOpen class="size-3.5" />
                {{ importingTorch ? "导入中…" : "选择 .whl 文件导入" }}
              </Button>
              <span class="min-w-0 truncate text-2xs text-faint-foreground" :title="torchRec.import_dir">
                导入目录：{{ torchRec.import_dir }}
              </span>
            </div>
            <!-- 导入细节：正在处理哪个轮子、校验/复制到哪了（复制几 GB 的大文件不再是黑盒） -->
            <div v-if="importingTorch && importDetailText" class="space-y-1">
              <Progress
                :model-value="importPercent ?? 0"
                :indeterminate="importPercent === null"
                platform="index"
                status="running"
              />
              <div class="truncate text-2xs text-muted-foreground tnum">{{ importDetailText }}</div>
            </div>
          </div>

          <div class="flex items-center gap-2">
            <Button
              v-if="!store.runtimeInstalling"
              size="sm"
              variant="outline"
              @click="installRuntime"
            >
              <Download class="size-3.5" />
              {{ store.engineEnvStatus.uv_ready ? "补齐 / 重新安装" : "一键安装运行时" }}
            </Button>
            <Button v-else size="sm" variant="outline" @click="cancelRuntime">
              <X class="size-3.5" /> 取消安装
            </Button>
            <span class="text-2xs text-faint-foreground">
              安装内容：uv + 自带 Python 3.10 + 官方 IndexTTS 源码与依赖（有 N 卡会装 CUDA 版
              PyTorch，约 3.2GB，也可在上方离线导入；已导入/已缓存的轮子补齐时不会重新下载）
            </span>
          </div>
        </div>
      </Card>

      <!-- GPU 推理加速（ONNX Runtime · CUDA 13） -->
      <Card
        v-if="gpuGuide && gpuGuide.steps.length && (gpuGuide.has_nvidia || gpuGuide.driver_version)"
        class="enter-stagger p-4"
        style="--stagger-i: 3"
      >
        <div class="mb-3 flex items-center justify-between gap-3 border-b border-border pb-2.5">
          <div class="flex items-center gap-2 text-sm font-semibold text-foreground">
            <Cpu class="size-4 text-faint-foreground" /> GPU 推理加速
            <span class="text-2xs font-normal text-faint-foreground">
              ONNX Runtime · CUDA {{ gpuGuide.cuda_version }}
            </span>
          </div>
          <Badge :variant="gpuGuide.driver_ok ? 'success' : 'warning'">
            {{ gpuGuide.driver_version ? `驱动 ${gpuGuide.driver_version}` : "未检测到驱动" }}
          </Badge>
        </div>

        <div class="space-y-2.5">
          <dl class="grid grid-cols-2 gap-x-4 gap-y-1.5 text-xs max-sm:grid-cols-1">
            <div class="flex items-center justify-between gap-2">
              <dt class="text-muted-foreground">CUDA / cuDNN</dt>
              <dd class="text-foreground">
                {{ gpuGuide.cuda_version }} / {{ gpuGuide.cudnn_version }}
              </dd>
            </div>
            <div class="flex items-center justify-between gap-2">
              <dt class="text-muted-foreground">onnxruntime-gpu</dt>
              <dd class="text-foreground">{{ gpuGuide.ort_gpu_version }}</dd>
            </div>
            <div class="flex items-center justify-between gap-2">
              <dt class="text-muted-foreground">引擎侧 torch</dt>
              <dd class="text-foreground">cu130（{{ gpuGuide.torch_cu130_spec }}）</dd>
            </div>
            <div class="flex items-center justify-between gap-2">
              <dt class="text-muted-foreground">最低驱动</dt>
              <dd :class="gpuGuide.driver_ok ? 'text-success' : 'text-warning'">
                ≥ {{ gpuGuide.driver_min }} {{ gpuGuide.driver_ok ? "（满足）" : "（需更新）" }}
              </dd>
            </div>
          </dl>

          <ol class="space-y-1.5">
            <li
              v-for="(step, i) in gpuGuide.steps"
              :key="i"
              class="flex items-start gap-2 text-2xs text-muted-foreground"
            >
              <span
                class="mt-0.5 inline-flex size-4 shrink-0 items-center justify-center rounded-full bg-muted text-[10px]"
              >
                {{ i + 1 }}
              </span>
              <code class="min-w-0 break-all rounded bg-muted px-1.5 py-0.5 text-foreground">
                {{ step }}
              </code>
            </li>
          </ol>

          <div class="flex flex-wrap items-center gap-2">
            <Button size="sm" variant="outline" @click="copyText(cmdOf(gpuGuide.steps[0] || ''), '安装命令')">
              复制安装命令
            </Button>
            <Button size="sm" variant="text" @click="openLink(gpuGuide.links.onnxruntime_gpu)">
              <ExternalLink class="size-3.5" /> PyPI
            </Button>
            <Button size="sm" variant="text" @click="openLink(gpuGuide.links.cuda_toolkit)">
              <ExternalLink class="size-3.5" /> CUDA Toolkit {{ gpuGuide.cuda_version }}
            </Button>
            <Button size="sm" variant="text" @click="openLink(gpuGuide.links.cudnn)">
              <ExternalLink class="size-3.5" /> cuDNN
            </Button>
            <Button size="sm" variant="text" @click="openLink(gpuGuide.links.driver)">
              <ExternalLink class="size-3.5" /> NVIDIA 驱动
            </Button>
            <Button size="sm" variant="text" @click="openLink(gpuGuide.links.cuda_toolkit_direct)">
              <ExternalLink class="size-3.5" /> CUDA 直链
            </Button>
            <Button size="sm" variant="text" @click="openLink(gpuGuide.links.cudnn_direct)">
              <ExternalLink class="size-3.5" /> cuDNN 直链
            </Button>
            <Button size="sm" variant="text" @click="openLink(gpuGuide.links.torch_cu130)">
              <ExternalLink class="size-3.5" /> torch cu130
            </Button>
          </div>

          <p v-for="(note, i) in gpuGuide.notes" :key="i" class="text-2xs text-faint-foreground">
            · {{ note }}
          </p>
        </div>
      </Card>

      <!-- 设备信息（真实硬件） -->
      <Card class="enter-stagger p-4" style="--stagger-i: 4">
        <div
          class="mb-3 flex items-center gap-2 border-b border-border pb-2.5 text-sm font-semibold text-foreground"
        >
          <MonitorSmartphone class="size-4 text-faint-foreground" /> 设备信息
        </div>

        <div v-if="store.hardwareState === 'loading'" class="space-y-2">
          <Skeleton v-for="i in 4" :key="i" class="h-6" />
        </div>

        <dl v-else-if="hardwareRows.length" class="space-y-2">
          <div
            v-for="row in hardwareRows"
            :key="row.label"
            class="flex items-center justify-between gap-3 text-xs"
          >
            <dt class="flex shrink-0 items-center gap-1.5 text-muted-foreground">
              <component :is="row.icon" class="size-3.5" />
              {{ row.label }}
            </dt>
            <dd class="truncate text-right text-foreground" :title="row.value">{{ row.value }}</dd>
          </div>
        </dl>

        <p v-else class="text-xs text-faint-foreground">
          未能获取硬件信息（在浏览器中预览时属正常现象 —— 请通过桌面应用启动以启用真实检测）。
        </p>
      </Card>

      <!-- 数据目录 -->
      <Card class="enter-stagger p-4" style="--stagger-i: 5">
        <div
          class="mb-3 flex items-center gap-2 border-b border-border pb-2.5 text-sm font-semibold text-foreground"
        >
          <FolderCog class="size-4 text-faint-foreground" /> 数据目录
        </div>
        <div class="space-y-2">
          <p class="text-xs text-muted-foreground">
            素材、音色资产、引擎与权重都存放在此目录，便于备份与迁移。
          </p>
          <div class="flex items-center gap-2">
            <code
              class="min-w-0 flex-1 truncate rounded-[var(--radius-control)] border border-border bg-muted px-2 py-1.5 text-2xs text-foreground"
              :title="store.appDataDir"
            >
              {{ store.appDataDir || "（仅在桌面应用中可用）" }}
            </code>
            <Button size="sm" variant="outline" :disabled="!store.appDataDir" @click="copyDir">
              复制
            </Button>
            <Button size="sm" variant="outline" :disabled="!isTauri()" @click="pickDir">
              <FolderOpen class="size-3.5" /> 更改目录
            </Button>
          </div>
          <p
            v-if="store.defaultDataDir"
            class="truncate text-2xs text-faint-foreground"
            :title="store.defaultDataDir"
          >
            默认位置：{{ store.defaultDataDir }}
          </p>

          <!-- 旧版本数据目录提示（避免升级后数据"静默失联"）。
               迁移成功后会显示真实统计，且提示自动消失（后端记录迁移标记） -->
          <div
            v-if="store.legacyDataDir"
            class="space-y-1.5 rounded-[var(--radius-control)] border border-warning-line bg-warning-soft px-2.5 py-2 text-2xs text-warning"
          >
            <div class="flex items-start gap-2">
              <AlertTriangle class="mt-0.5 size-3.5 shrink-0" />
              <div class="min-w-0 flex-1 space-y-1.5">
                <div class="truncate" :title="store.legacyDataDir">
                  检测到旧数据目录：{{ store.legacyDataDir }}
                </div>
                <div>其中已有的引擎、素材与音色不会自动出现在当前目录。</div>
              </div>
            </div>

            <!-- 迁移进度（真实文件计数） -->
            <div v-if="changing" class="space-y-1">
              <Progress :model-value="migratePercent" status="running" />
              <div class="text-warning">{{ migrateText || "正在准备…" }}</div>
            </div>

            <Button
              v-else
              size="sm"
              variant="outline"
              :disabled="changing"
              @click="migrateLegacy"
            >
              迁移到当前目录
            </Button>
          </div>

          <!-- 迁移结果（真实统计）：让用户看到"到底迁了多少"，而非笼统的"完成" -->
          <div
            v-if="migrateResult"
            class="space-y-1 rounded-[var(--radius-control)] border px-2.5 py-2 text-2xs"
            :class="
              migrateResult.skipped
                ? 'border-border bg-muted text-muted-foreground'
                : 'border-success-line bg-success-soft text-success'
            "
          >
            <div class="font-medium">
              {{ migrateResult.skipped ? "未执行迁移" : "迁移完成" }}
            </div>
            <div class="break-all">{{ migrateResult.message }}</div>
            <div v-if="!migrateResult.skipped" class="tnum">
              文件 {{ migrateResult.files_copied }} 个 ·
              {{ formatBytes(migrateResult.bytes_copied) }}
            </div>
          </div>

          <!-- 下载临时分片的保留策略（取消下载时的默认选项） -->
          <div class="flex items-center justify-between gap-3 border-t border-border pt-2.5">
            <div class="space-y-0.5">
              <div class="text-xs text-foreground">取消下载时保留已下载分片</div>
              <div class="text-2xs text-muted-foreground">
                分片存放在 models/ 下；保留后可续传，不必从头重下（默认开启）
              </div>
            </div>
            <button
              role="switch"
              :aria-checked="store.settings.keep_partial_downloads"
              class="relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border border-border-strong transi-feedback focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
              :class="store.settings.keep_partial_downloads ? 'bg-primary' : 'bg-muted'"
              @click="changeKeepPartial(!store.settings.keep_partial_downloads)"
            >
              <span
                class="inline-block size-3.5 rounded-full bg-card shadow-sm transition-transform duration-150"
                :class="
                  store.settings.keep_partial_downloads
                    ? 'translate-x-[18px]'
                    : 'translate-x-[2px]'
                "
              />
            </button>
          </div>
        </div>
      </Card>

      <!-- 音频处理：IndexTTS-2.5 没有内置降噪，参考音频背景声会被克隆 -->
      <Card class="enter-stagger p-4" style="--stagger-i: 6">
        <div
          class="mb-3 flex items-center gap-2 border-b border-border pb-2.5 text-sm font-semibold text-foreground"
        >
          <Volume2 class="size-4 text-faint-foreground" /> 音频处理
        </div>
        <div class="space-y-3">
          <div class="flex items-start justify-between gap-3">
            <div class="space-y-0.5">
              <div class="flex items-center gap-2">
                <span class="text-xs text-foreground">参考音频自动降噪</span>
                <Badge :variant="store.settings.denoise_enabled ? 'success' : 'secondary'">
                  {{ store.settings.denoise_enabled ? "已开启（默认）" : "已关闭" }}
                </Badge>
              </div>
              <p class="max-w-xl text-2xs text-muted-foreground">
                IndexTTS-2.5 不会自动去除参考音频里的背景声，零样本克隆会把音乐/环境噪声
                一起学进音色。开启后：合成前净化参考音频，合成后去直流、去低频轰鸣、
                修复削波并做轻度谱门；同时抑制句首/句间的换气喘息声（-24dB 平滑衰减 +
                首尾裁剪），并按语音段对齐响度，修掉分段合成造成的「忽高忽低」。
                试听预览与离线包语料同时生效；关闭仅建议用于
                已自备干净素材或排障（也可用环境变量 MTTS_DENOISE=0 临时覆盖）。
              </p>
            </div>
            <button
              role="switch"
              :aria-checked="store.settings.denoise_enabled"
              class="relative mt-0.5 inline-flex h-5 w-9 shrink-0 items-center rounded-full border border-border-strong transi-feedback focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
              :class="store.settings.denoise_enabled ? 'bg-primary' : 'bg-muted'"
              @click="changeDenoise(!store.settings.denoise_enabled)"
            >
              <span
                class="inline-block size-3.5 rounded-full bg-card shadow-sm transition-transform duration-150"
                :class="
                  store.settings.denoise_enabled ? 'translate-x-[18px]' : 'translate-x-[2px]'
                "
              />
            </button>
          </div>

          <div class="flex items-start justify-between gap-3 border-t border-border pt-3">
            <div class="space-y-0.5">
              <div class="flex items-center gap-2">
                <span class="text-xs text-foreground">音色对齐（贴近原声）</span>
                <Badge :variant="store.settings.timbre_match_enabled ? 'success' : 'secondary'">
                  {{ store.settings.timbre_match_enabled ? "已开启（默认）" : "已关闭" }}
                </Badge>
              </div>
              <p class="max-w-xl text-2xs text-muted-foreground">
                零样本克隆会把频谱包络拉向模型先验，听起来偏薄、偏亮，音区还会随机漂移。
                开启后：多随机种子合成候选，按「包络差 + 音区差」挑最像原声的一个，
                再用零相位、限幅 ±4dB 的静态 EQ 补齐厚度与共振、收敛过亮高频。
                不改基频/时长/相位，不放大 8kHz 以上嘶声；试听与语料同时生效。
                可用环境变量 MTTS_TIMBRE_MATCH=0 或 MTTS_TIMBRE_CANDIDATES 调整。
              </p>
            </div>
            <button
              role="switch"
              :aria-checked="store.settings.timbre_match_enabled"
              class="relative mt-0.5 inline-flex h-5 w-9 shrink-0 items-center rounded-full border border-border-strong transi-feedback focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
              :class="store.settings.timbre_match_enabled ? 'bg-primary' : 'bg-muted'"
              @click="changeTimbreMatch(!store.settings.timbre_match_enabled)"
            >
              <span
                class="inline-block size-3.5 rounded-full bg-card shadow-sm transition-transform duration-150"
                :class="
                  store.settings.timbre_match_enabled ? 'translate-x-[18px]' : 'translate-x-[2px]'
                "
              />
            </button>
          </div>
        </div>
      </Card>

      <!-- 网络（代理）：配置已移入独立的「代理」页，此处仅保留入口与状态摘要 -->
      <Card class="enter-stagger p-4" style="--stagger-i: 7">
        <div
          class="mb-3 flex items-center gap-2 border-b border-border pb-2.5 text-sm font-semibold text-foreground"
        >
          <Globe class="size-4 text-faint-foreground" /> 网络代理
        </div>
        <div class="space-y-2.5">
          <p class="text-xs text-muted-foreground">
            环境安装与权重下载都会走代理设置。国内镜像已默认启用（pip 走清华、PyTorch 走阿里云、
            GitHub 走 gh-proxy、HuggingFace 走 hf-mirror），多数情况下无需代理。
          </p>

          <div class="flex items-center justify-between gap-3">
            <div class="min-w-0 space-y-0.5">
              <div class="flex items-center gap-2">
                <span class="text-xs text-foreground">代理状态</span>
                <Badge :variant="store.settings.proxy_enabled ? 'success' : 'secondary'">
                  {{ store.settings.proxy_enabled ? "已开启" : "已关闭（直连）" }}
                </Badge>
              </div>
              <div class="truncate text-2xs text-muted-foreground" :title="proxySummary">
                {{ proxySummary }}
              </div>
            </div>
            <Button size="sm" variant="outline" @click="router.push('/proxy')">
              <Settings2 class="size-3.5" /> 配置代理
            </Button>
          </div>
        </div>
      </Card>

      <!-- 外观 -->
      <Card class="enter-stagger p-4" style="--stagger-i: 8">
        <div
          class="mb-3 flex items-center gap-2 border-b border-border pb-2.5 text-sm font-semibold text-foreground"
        >
          <Palette class="size-4 text-faint-foreground" /> 外观
        </div>
        <div class="flex items-center justify-between">
          <div class="space-y-0.5">
            <div class="text-sm text-foreground">主题</div>
            <div class="text-2xs text-muted-foreground">浅色为主推 · 暗色随时可切</div>
          </div>
          <div
            class="flex gap-0.5 rounded-[var(--radius-control)] border border-border-strong bg-muted p-0.5"
          >
            <button
              v-for="t in ['dark', 'light'] as const"
              :key="t"
              :class="segClass(currentTheme === t)"
              @click="currentTheme = t"
            >
              <Moon v-if="t === 'dark'" class="size-3.5" />
              <Sun v-else class="size-3.5" />
              {{ t === "dark" ? "暗色" : "亮色" }}
            </button>
          </div>
        </div>
      </Card>

      <!--
        【已按需求关闭（2026-11-07）】诊断工具（v4.9 新增）。
        加这一节是因为：应用**没有地址栏**，`/drag-probe` 这类开发页
        若不从界面给入口，用户根本到不了 —— 而拖放问题又必须靠它定位。
        恢复方法：取消本卡片注释 + 取消上方 Stethoscope 图标导入 +
        取消 router/index.ts 里 /drag-probe 路由的注释。

      <Card class="enter-stagger p-4" style="--stagger-i: 9">
        <div
          class="mb-3 flex items-center gap-2 border-b border-border pb-2.5 text-sm font-semibold text-foreground"
        >
          <Stethoscope class="size-4 text-faint-foreground" /> 诊断
        </div>
        <div class="flex items-center justify-between gap-3">
          <div class="min-w-0 space-y-0.5">
            <div class="text-sm text-foreground">拖放诊断</div>
            <div class="text-2xs text-muted-foreground">
              拖拽上传不工作时用它定位：记录 DOM 层与系统层的事件，并直接给出结论
            </div>
          </div>
          <Button size="sm" variant="outline" @click="router.push('/drag-probe')">
            <Stethoscope class="size-3.5" /> 打开
          </Button>
        </div>
      </Card>
      -->
    </div>

    <!-- 更改数据目录确认（默认迁移旧数据） -->
    <Dialog
      v-model="confirmOpen"
      title="更改数据目录"
      confirm-text="确认更改"
      :loading="changing"
      @confirm="confirmChangeDir"
    >
      <div class="space-y-3">
        <p class="text-xs text-muted-foreground">将把数据目录切换到：</p>
        <code
          class="block truncate rounded-[var(--radius-control)] border border-border bg-muted px-2 py-1.5 text-2xs text-foreground"
          :title="pickedDir"
        >
          {{ pickedDir }}
        </code>
        <div
          class="flex gap-0.5 rounded-[var(--radius-control)] border border-border-strong bg-muted p-0.5"
        >
          <button :class="segClass(migrateOld)" @click="migrateOld = true">
            迁移旧数据（推荐）
          </button>
          <button :class="segClass(!migrateOld)" @click="migrateOld = false">
            仅切换不迁移
          </button>
        </div>
        <p v-if="migrateOld" class="text-2xs text-muted-foreground">
          将把当前数据目录的全部内容复制到新目录，视体积可能需要数分钟，期间请勿关闭应用。
        </p>
        <p v-else class="text-2xs text-warning">
          新目录将为空：引擎、素材与音色都不会出现在这里（旧数据仍保留在原处）。
        </p>
        <div v-if="changing" class="space-y-1">
          <Progress :model-value="migratePercent" status="running" />
          <div class="text-2xs text-muted-foreground">{{ migrateText || "正在准备…" }}</div>
        </div>
      </div>
    </Dialog>

    <!-- 取消下载确认（保留分片可续传 / 删除分片从头下） -->
    <Dialog v-model="cancelOpen" title="取消下载" confirm-text="确认取消" @confirm="confirmCancel">
      <div class="space-y-3">
        <p class="text-xs text-muted-foreground">
          正在下载 {{ cancelTargetName }} 的模型权重，确认要取消吗？
        </p>
        <div
          class="flex gap-0.5 rounded-[var(--radius-control)] border border-border-strong bg-muted p-0.5"
        >
          <button :class="segClass(cancelKeep)" @click="cancelKeep = true">保留已下载分片</button>
          <button :class="segClass(!cancelKeep)" @click="cancelKeep = false">删除已下载分片</button>
        </div>
        <p v-if="cancelKeep" class="text-2xs text-muted-foreground">
          已下载的分片会保留，下次点「下载」可直接续传，不重复下载。
        </p>
        <p v-else class="text-2xs text-warning">
          已下载的分片会被删除，下次下载需要从头开始。
        </p>
      </div>
    </Dialog>
  </main>
</template>
