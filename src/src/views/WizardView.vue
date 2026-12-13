<script setup lang="ts">

/**
 * 组件名必须与路由 `name` 一致 —— `App.vue` 的 `<KeepAlive :include>` 按
 * **组件名**匹配，而本项目路由用懒加载（`() => import(...)`），
 * 组件名由文件名推导、打包后可能被压缩，不可靠。显式声明最稳。
 *
 * 该页在路由表里声明了 `meta.keepAlive`，故会被缓存：切走再回来**恢复现场**。
 */
defineOptions({ name: "wizard" });

import { computed, nextTick, onActivated, onMounted, onUnmounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { toast } from "vue-sonner";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  Download,
  FileAudio2,
  FolderOpen,
  Info,
  Package,
  Play,
  RefreshCw,
  X,
  XCircle,
} from "lucide-vue-next";
import { PLATFORMS, useAppStore, type Platform } from "@/stores/app";
import { useBuildLogStore } from "@/stores/buildLog";
import {
  buildVoiceModel,
  cancelOfflinePack,
  cancelSynthTts,
  cancelVoiceBuild,
  fetchDataFileBytes,
  fetchSherpaEngineCode,
  formatBytes,
  isTauri,
  listVoiceSources,
  packOfflinePackage,
  probeVoiceEngine,
  synthesizeTts,
  validateOfflinePackage,
  type BuildEvent,
  type BuildResult,
  type CheckItem,
  type ValidationReport,
  type VoiceBuildMode,
  type VoiceEngineProbe,
  type VoiceSourceKind,
  type VoiceSourceOption,
} from "@/api";
import {
  AUDIO_EXTENSIONS,
  IMAGE_EXTENSIONS,
  onFileDrop,
  type FileDropEvent,
  pickDirectory,
  pickFile,
  pickFiles,
} from "@/api/dialog";
import Button from "@/components/ui/Button.vue";
import Badge from "@/components/ui/Badge.vue";
import Card from "@/components/ui/Card.vue";
import Progress from "@/components/ui/Progress.vue";
import { cn } from "@/lib/utils";

/**
 * §4.2 向导页（三平台共用壳，适配器驱动）· v1.2 §5.2
 * 吸顶步骤条 z-20 + 内容区滚动 + 吸底操作栏。
 *
 * ## v5.0 架构调整（2026-11-07，按需求执行）
 *
 * - **「离线语音包」独立向导已下线**：旧五步向导用单段参考音频直接出包
 *   （AISHELL3 声纹适配，无训练），实测音色质量完全不达标（音区/相似度
 *   双双超出可用范围，见 2026-11-06 记忆文档第四、五轮的自我更正）。
 *   离线包的**唯一**制作路线改为：**三大模型克隆音色 → 合成语料 →
 *   VITS 微调转译 → ONNX → 打包 zip**（后端 packager / mtts_engine 全部复用）。
 * - 因此三平台向导统一为四步：音色来源 → 试听预览 → 命名与头像 →
 *   **导出离线包（转译）**。第 4 步用 `build_voice_model(mode="finetune",
 *   source.kind=<本平台模型>)`：由该模型按语料文本合成带转写的语料，
 *   微调进离线 VITS 底模，最后组包 —— "克隆完成的音色转译成离线包给手机"。
 * - 试听预览当前仅 IndexTTS 有本地推理链路；GSV / Breeze 的服务接入前，
 *   该步如实标注"暂不可用、可跳过"，不影响导出。
 */
const route = useRoute();
const router = useRouter();
const store = useAppStore();
/** 构建日志（实时会话）：写入门户在 startBuild 的事件回调，展示在「构建日志」页 */
const buildLog = useBuildLogStore();

const platform = computed(() => route.params.platform as Platform);
const meta = computed(() => PLATFORMS.find((p) => p.id === platform.value));

/** 是否三大模型平台（路由兜底已保证不会出现 offline，这里仍显式判一次） */
const isModelPlatform = computed(() =>
  platform.value === "gsv" || platform.value === "index" || platform.value === "dots" || platform.value === "breeze",
);

/** 向导步骤元数据（各平台差异化） */
const wizards: Record<string, { steps: string[]; uploadHint: string }> = {
  gsv: {
    steps: ["上传参考音频", "试听预览", "命名与头像", "导出离线包"],
    uploadHint: "试听：3~10 秒干净人声 + 对应文字。导出离线包建议 3~10 分钟本人朗读——3~10 秒只能做近似，做不出完整克隆",
  },
  index: {
    steps: ["上传参考音频", "试听预览", "命名与头像", "导出离线包"],
    uploadHint: "试听：3~10 秒即可零样本克隆。导出离线包建议 3~10 分钟本人朗读——素材越短，离线包越只能「像」而不能「是」",
  },
  dots: {
    steps: ["上传参考音频", "试听预览", "命名与头像", "导出离线包"],
    uploadHint: "试听：3~10 秒即可零样本克隆（dots.tts 无需参考文本）。导出离线包建议 3~10 分钟本人朗读",
  },
  breeze: {
    steps: ["描述声音", "试听预览", "命名与头像", "导出离线包"],
    uploadHint: "用一句话描述你想要的声音；导出离线包还需要一段本人朗读（建议 3~10 分钟）作为音色样本",
  },
};

const wiz = computed(() => wizards[platform.value] ?? wizards.gsv);
const step = ref(0);

/**
 * 换平台时**完整重置**向导状态。
 *
 * 页面被 `<KeepAlive>` 缓存后，同一组件实例会**跨平台复用**，
 * 不清空会把上一个平台的素材/表单泄漏到下一个平台。
 * ⚠️ 只在"真的换了平台"时重置（离开向导时 platform 变 undefined，不能触发清空）。
 */
const lastPlatform = ref<Platform | null>(null);

watch(platform, (now, prev) => {
  // 离开向导（platform 变为 undefined）不算换平台 —— 这正是"切页签"的场景
  if (!now) return;
  // 首次进入：只记录，不重置
  if (!lastPlatform.value) {
    lastPlatform.value = now;
    return;
  }
  // 真的从 A 平台切到 B 平台 → 清空（prev 为 undefined 时不算，那是重进）
  if (prev && prev !== now) {
    resetWizardState();
  }
  lastPlatform.value = now;
});

/** 清空全部向导状态（换平台 / 完成后调用） */
function resetWizardState() {
  step.value = 0;
  // 上传相关
  dragging.value = false;
  uploadingCount.value = 0;
  // 音色来源
  refAudio.value = "";
  refText.value = "";
  voicePrompt.value = "";
  // 试听相关
  synthText.value = "大家好，这是用我的声音合成的试听样例。";
  synthesizing.value = false;
  synthLogs.value = [];
  synthError.value = "";
  synthOutPath.value = "";
  revokeAudioUrl();
  previewAccepted.value = false;
  // 命名与头像
  voiceName.value = "";
  voiceDesc.value = "";
  voiceCode.value = "";
  avatarPath.value = "";
  avatarEmoji.value = "";
  // 转译导出相关
  buildMode.value = "finetune";
  buildTier.value = "standard";
  modelDir.value = "";
  precheck.value = null;
  checking.value = false;
  packing.value = false;
  packPercent.value = 0;
  packStage.value = "";
  packCurrent.value = "";
  packError.value = "";
  packOutPath.value = "";
  buildResult.value = null;
  // 引擎代号回到默认候选值
  engineCodeTouched.value = false;
  void loadEngineCode();
}

/** 释放试听音频的 Blob URL（避免泄漏；重置与卸载都要调） */
function revokeAudioUrl() {
  if (audioUrl.value) {
    URL.revokeObjectURL(audioUrl.value);
    audioUrl.value = "";
  }
  if (refAudioUrl.value) {
    URL.revokeObjectURL(refAudioUrl.value);
    refAudioUrl.value = "";
  }
}

/** 读取参考音频为 Blob URL（原声对比播放用；素材均落盘在数据目录内）。
 *  MIME 按扩展名给出（素材可能是 mp3/wav/m4a），Audio 元素也能自行嗅探。
 *
 *  旧实现只判断「有没有 Blob」：切换素材后旧 URL 还在，合成完成后的自动加载
 *  与手动按钮全被守卫挡掉，播放器一直放上一次素材的原声（用户实测）。
 *  现在按「URL 对应哪个素材」判断：同素材复用，换了素材就释放旧 URL 重新加载。 */
let refAudioPendingFor = ""; // 正在加载的素材路径（非响应式：只用于并发判重）
async function loadRefAudio() {
  const target = refAudio.value;
  if (!target) {
    // 素材被清空（重置向导等）：原声播放器一并撤下
    if (refAudioUrl.value) {
      URL.revokeObjectURL(refAudioUrl.value);
      refAudioUrl.value = "";
    }
    return;
  }
  // 已是当前素材的原声：无需重读
  if (refAudioUrl.value && refAudioLoadedFor.value === target) return;
  // 同一素材正在加载中：不重复发起（换了素材则继续往下，让旧请求作废）
  if (refAudioLoading.value && refAudioPendingFor === target) return;
  // 换了素材：先释放旧 Blob（播放器随 v-if 消失，加载完成后换新内容）
  if (refAudioUrl.value) {
    URL.revokeObjectURL(refAudioUrl.value);
    refAudioUrl.value = "";
  }
  refAudioLoading.value = true;
  refAudioPendingFor = target;
  try {
    const bytes = await fetchDataFileBytes(target);
    // 读取期间用户又切换了素材：丢弃过期结果（新素材的请求自会写入）
    if (refAudio.value !== target) return;
    const ext = target.split(".").pop()?.toLowerCase() ?? "";
    const mime =
      ext === "mp3" ? "audio/mpeg"
      : ext === "m4a" || ext === "aac" ? "audio/aac"
      : ext === "ogg" ? "audio/ogg"
      : ext === "flac" ? "audio/flac"
      : "audio/wav";
    refAudioUrl.value = URL.createObjectURL(new Blob([new Uint8Array(bytes)], { type: mime }));
    refAudioLoadedFor.value = target;
  } catch (e) {
    toast.error(`读取原声参考失败：${e instanceof Error ? e.message : String(e)}`);
  } finally {
    if (refAudioPendingFor === target) refAudioLoading.value = false;
  }
}

const isFirst = computed(() => step.value === 0);
const isLast = computed(() => step.value === wiz.value.steps.length - 1);

// ══════════ Step 1 · 音色来源 ══════════
//
// 上传即落盘：上传 → 真实复制进素材库（import_material）→ 从 store.materials 读回来。
// 于是 (a) 切步不丢、(b) 刷新页面不丢、(c) 素材库页也能看到这些文件。
// 素材库为**全平台共用**，因此上传不再要求"该平台引擎已装"（旧向导曾把
// gsv/breeze 的上传卡在权重下载上 —— 素材与引擎本就互不依赖）。
const dragging = ref(false);

/** 正在上传的文件数（真实文件 IO，给个反馈） */
const uploadingCount = ref(0);

/** 已选素材 —— 直接读素材库（真实落盘的文件），切步/刷新都不丢 */
const addedMaterials = computed(() => store.materials);

async function importPaths(paths: string[]) {
  if (!paths.length) return;
  if (!isTauri()) {
    toast.error("仅在桌面应用中可上传素材");
    return;
  }
  uploadingCount.value += paths.length;
  let okCount = 0;
  const errors: string[] = [];
  for (const p of paths) {
    const err = await store.importMaterialToLibrary(p);
    if (err) errors.push(`${p.split(/[\\/]/).pop() ?? p}：${err}`);
    else okCount += 1;
  }
  uploadingCount.value = Math.max(0, uploadingCount.value - paths.length);
  if (okCount > 0) toast.success(`已加入 ${okCount} 个素材（已复制到素材库）`);
  if (errors.length) toast.error(errors.join("；"));
}

/**
 * 原生拖拽事件分发（**唯一**的拖拽入口）。
 *
 * Windows 上 Tauri 会撤销 WebView2 的 drop target（见 `onFileDrop` 注释），
 * DOM 层的 `dragover`/`drop` 完全不触发，故全部由原生事件驱动。
 */
async function onNativeDrag(e: FileDropEvent) {
  switch (e.type) {
    case "enter":
    case "over":
      dragging.value = true;
      break;
    case "leave":
      dragging.value = false;
      break;
    case "drop":
      dragging.value = false;
      await importPaths(e.paths);
      break;
  }
}

/** 点击选择：用原生对话框（拿得到真实路径，且支持多选）。
 *  `picking` 提供点击瞬间的按钮反馈 —— 原生对话框弹出前有平台级延迟，
 *  不给状态的话读起来像"点了没反应"。 */
const picking = ref(false);
async function onPickNative() {
  if (picking.value) return;
  picking.value = true;
  try {
    const picked = await pickFiles(AUDIO_EXTENSIONS, "音频");
    await importPaths(picked);
  } finally {
    picking.value = false;
  }
}

/** 从素材库移除（真实删除文件） */
async function removeMaterial(id: string) {
  try {
    await store.removeMaterial(id);
    toast.success("已从素材库移除");
  } catch (e) {
    toast.error(e instanceof Error ? e.message : String(e));
  }
}

// 订阅原生拖拽（组件卸载时取消）
let unlistenDrop: (() => void) | null = null;
onMounted(async () => {
  unlistenDrop = await onFileDrop(onNativeDrag);
  // 刷新试听引擎的环境状态：用户可能刚在设置页装完回来。
  // P1 复审修正：此前写死 "index"，dots 平台的试听状态从未被加载 ——
  // dots 向导的 previewEnv 取 envStatusOf("dots") 恒为 null，
  // 界面永远显示「试听暂不可用 · 状态未知」。按当前平台加载。
  void store.loadEngineEnvOf(previewEngine.value).catch(() => null);
  void loadVoiceEngine().catch(() => null);
});
// KeepAlive 缓存的页面不会重跑 onMounted：从设置页装完环境切回来时，
// 必须在"恢复可见"这个时机重新拉一次试听环境状态，否则一直显示
// 挂载时的旧快照（曾实测：设置页"引擎已就绪"，向导却提示"未就绪"）
onActivated(() => {
  void store.loadEngineEnvOf(previewEngine.value).catch(() => null);
});
onUnmounted(() => {
  unlistenDrop?.();
  revokeAudioUrl();
  // 转译是小时级长任务：离开向导页即取消，别让后台空转占 GPU
  if (building.value) {
    void cancelVoiceBuild(buildTaskId);
  }
  if (buildTimer) clearInterval(buildTimer);
});

// ══════════ Step 2 · 试听预览 ══════════
const refAudio = ref("");
/** GSV 零样本克隆需要的参考文本（与参考音频内容一致） */
const refText = ref("");
/** Breeze 的文字描述（保存进音色档案） */
const voicePrompt = ref("");
const synthText = ref("大家好，这是用我的声音合成的试听样例。");
const synthesizing = ref(false);
const synthLogs = ref<string[]>([]);
const synthError = ref("");
const synthOutPath = ref("");
const audioUrl = ref("");
/** 原声参考的 Blob URL（试听完成后自动加载，供"原声 vs 合成"并排对比） */
const refAudioUrl = ref("");
const refAudioLoading = ref(false);
/** 当前 Blob 对应的素材路径：切换素材据此判断要不要重读（loadRefAudio 使用） */
const refAudioLoadedFor = ref("");
/** 两个 audio 元素的引用：播放互锁用（2026-11-22 用户建议——
 *  原声与合成同时出声会让 A/B 对比失效） */
const synthAudioEl = ref<HTMLAudioElement | null>(null);
const refAudioEl = ref<HTMLAudioElement | null>(null);
function onSynthPlay() {
  refAudioEl.value?.pause();
}
function onRefPlay() {
  synthAudioEl.value?.pause();
}

/** 切换参考素材时自动换原声（对比基准必须跟着素材走）。
 *  此前只在合成完成后加载一次，且旧 Blob 存在时守卫直接返回，
 *  切素材后播放器仍放上一次的原声（用户实测）。
 *  watch 必须在 refAudio 声明之后注册（const 的暂时性死区）。 */
watch(refAudio, () => {
  void loadRefAudio();
});

/** 视频类扩展名：不适合直接做参考音（需要先提音轨） */
const VIDEO_EXT = ["mp4", "mkv", "mov", "avi", "webm"];

/** 可选参考音频：素材库（唯一数据源），且排除视频与解析失败的文件 */
const refOptions = computed(() =>
  store.materials
    .filter((m) => !VIDEO_EXT.includes(m.format) && m.health !== "unreadable")
    .map((m) => ({ id: m.id, name: m.name, path: m.path })),
);

/**
 * 试听对已接好本地推理链路的引擎开放：IndexTTS 与 dots.tts。
 *
 * GSV / Breeze 的试听要等各自推理服务接入 runtime 后开放 —— 在那之前
 * 不渲染"点了必报错"的按钮，而是如实说明"可跳过，不影响导出离线包"。
 */
const previewSupported = computed(() =>
  platform.value === "index" || platform.value === "dots",
);

/** 试听实际使用的引擎 id（收口：标题/警示文案/环境加载共用，不再各自硬编码） */
const previewEngine = computed(() =>
  platform.value === "index" || platform.value === "dots" ? platform.value : "index",
);

/** 试听引擎的展示名（旧模板在标题写三元、警示框硬编码「IndexTTS」，
 *  dots 平台的提示会指错引擎 —— 统一从这一个 computed 出） */
const previewEngineLabel = computed(() =>
  previewEngine.value === "dots" ? "dots.tts" : "IndexTTS",
);

/** 试听引擎（已接入本地推理的引擎）的环境状态 */
const previewEnv = computed(() => store.envStatusOf(previewEngine.value));

/** 试听是否可用（对应引擎的运行环境就绪） */
const previewReady = computed(() => previewEnv.value?.ready ?? false);

/** 试听环境缺什么（按安装链路顺序）：「暂不可用」必须说清缺的是哪层，
 *  否则用户分不清「没装运行环境」和「权重没下」——两者的修法完全不同。 */
const previewMissingText = computed(() => {
  const st = previewEnv.value;
  if (!st) return "状态未知（尚未完成检测）";
  const missing: string[] = [];
  if (!st.uv_ready) missing.push("uv 组件");
  if (!st.python_ready) missing.push("自带 Python");
  if (!st.venv_ready) missing.push("引擎环境");
  if (!st.deps_ready) missing.push("推理依赖");
  if (!st.weights_ready) missing.push("模型权重");
  return missing.length ? missing.join("、") : "未知项";
});

/** 参考音频自动降噪（默认开启，设置页可关；与离线包语料共用同一开关） */
const denoiseOn = computed(() => store.settings.denoise_enabled);

/** 音色对齐（默认开启）：候选择优 + 限幅零相位包络 EQ */
const timbreOn = computed(() => store.settings.timbre_match_enabled);

const canSynth = computed(
  () =>
    previewReady.value &&
    !!refAudio.value &&
    synthText.value.trim().length > 0 &&
    !synthesizing.value,
);

/**
 * 参考音频质量门禁告警（来自子进程 [mt] WARNING 行）。
 * 日志框会在合成后自动滚到底，这条结论容易被其它日志淹没 —— 单独提出来
 * 常驻显示，用户才不会把「错误音频源」误判成模型坏掉。
 * 按前缀匹配（2026-12-05）：脚本端 11-22 起打的是「参考音频净化后仍不合格」，
 * 这里却还在找「参考音频质量不合格」整句 —— 常驻告警因此一直没出现过。
 */
const refQualityWarning = computed(() => {
  const line = synthLogs.value.find((l) => l.includes("[mt] WARNING: 参考音频"));
  return line ? line.replace(/^\[mt\] WARNING:\s*/, "") : "";
});

/**
 * 参考谱门判定（[mt] reference gate 行）：「像不像本人」的第一决定因素。
 * 同样单独常驻一行 —— 也方便一眼确认谱门是否启用（干净素材不谱门才是对的）。
 */
const refGateNote = computed(() => {
  const line = synthLogs.value.find((l) => l.includes("[mt] reference gate:"));
  if (!line) return "";
  if (line.includes("reference gate: off")) {
    return "关 —— 素材没有连成片的底噪，原样喂给模型（强谱门会让音色偏离本人）";
  }
  return "开 —— 素材带稳态底噪，已做轻谱门（保音色优先）";
});

/** 日志框（完整日志可滚动，自动跟随到底部；此前只显示最后 8 行，用户看不到真实报错） */
const synthLogBox = ref<HTMLElement | null>(null);
watch(
  () => synthLogs.value.length,
  () => {
    void nextTick(() => {
      const box = synthLogBox.value;
      if (box) box.scrollTop = box.scrollHeight;
    });
  },
);

// ── 合成过程的读秒与阶段状态 ──
// IndexTTS 不输出百分比进度（自回归生成没有总步数可预知），
// 所以诚实的呈现是：读秒 + 从日志推断的阶段 + 可随时取消。
const synthElapsed = ref(0);
let synthTimer: ReturnType<typeof setInterval> | null = null;

/** 读秒显示（mm:ss） */
const synthElapsedText = computed(() => {
  const s = synthElapsed.value;
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
});

/** 结束后的实际耗时段（成功/取消都保留 —— 读秒随 synthesizing 卸载，
 *  但"这次花了多久"是用户关心的结果信息，不能一起消失） */
const synthFinalText = ref("");

/** 毫秒 → 与读秒同口径的人话（<60s 显示 42.3 秒，否则 1:23） */
function formatElapsedMs(ms: number): string {
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} 秒`;
  const s = Math.round(ms / 1000);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** 阶段状态：从最近的日志行推断（权重加载 / 推理 / 保存） */
const synthPhase = computed(() => {
  const lines = synthLogs.value;
  for (let i = lines.length - 1; i >= 0; i--) {
    const l = lines[i];
    if (l.includes("starting inference")) return "推理中（自回归生成，文本越长越久）…";
    if (l.includes("wav file saved") || l.includes("[mt] done")) return "保存音频…";
    if (/restored|Loading weights|Removing weight norm|cfm loaded|length_regulator|bigvgan/.test(l))
      return "加载模型权重…";
  }
  return "启动引擎…";
});

/** 本次合成实际使用的设备：来自子进程 [mt] 诊断行（比环境状态更实时） */
const synthDevice = ref<{ torch: string; cuda: string | null; device: string } | null>(null);

/** 推理步数进度（0-100，来自子进程 tqdm 帧的真实步数；新一段推理开始时归零） */
const synthProgress = ref(0);

/**
 * 是否正在补下载辅助模型（仅首次合成会出现一次）。
 *
 * 2026-12-05 用户实测：IndexTTS 首次合成时官方代码在推理进程里静默联网下载约 4.7GB，
 * 界面上只有一条停在 67% 的进度、没有任何说明 —— 看上去就是「试听卡住」。
 * 现在后端先用自己的下载器补齐再启动合成，日志行带固定前缀 `[mt] aux download:`，
 * 这里据此前缀切阶段文案，并把下载的真实百分比显示出来。
 */
const auxDownloading = ref(false);

/** 状态行文案：下载辅助模型 / 推理段有真实步数时展示百分比，否则退回阶段文案 */
const synthStatusText = computed(() => {
  if (auxDownloading.value) {
    return synthProgress.value > 0
      ? `下载辅助模型（仅首次）${Math.round(synthProgress.value)}%`
      : "准备下载辅助模型（仅首次）…";
  }
  if (synthProgress.value > 0 && synthPhase.value.startsWith("推理中")) {
    return `推理中 ${Math.round(synthProgress.value)}%`;
  }
  return synthPhase.value;
});

/** 展示用的设备信息：优先本次运行的实测值，否则用环境状态的文件检测结果 */
const activeTorch = computed(() => {
  if (synthDevice.value) {
    return { version: synthDevice.value.torch, cuda: synthDevice.value.cuda };
  }
  return previewEnv.value?.torch ?? null;
});

/** 本机是否有 NVIDIA 独显（决定"CPU 构建"是否算装错了需要提示修复） */
const hasNvidiaGpu = computed(() =>
  store.hardwareReady
    ? store.hardware.gpus.some((g) => /nvidia/i.test(`${g.vendor} ${g.name}`))
    : false,
);

/** 用户是否点了取消（用于把"已取消"从红色报错里区分出来） */
const synthCancelled = ref(false);

/** 执行试听合成：真实子进程 → 读取产物字节 → Blob 播放（读秒 + 阶段状态，可取消） */
async function runSynth() {
  synthesizing.value = true;
  synthError.value = "";
  synthCancelled.value = false;
  synthLogs.value = [];
  synthOutPath.value = "";
  synthDevice.value = null;
  synthElapsed.value = 0;
  synthProgress.value = 0;
  // 上次若在下载辅助模型途中取消，「完成」行不会到达，这里显式复位阶段
  auxDownloading.value = false;
  synthFinalText.value = "";
  synthTimer = setInterval(() => {
    synthElapsed.value += 1;
  }, 1000);
  try {
    // 试听引擎 = 当前平台（dots / index 是仅有的两个已接入本地推理的引擎）
    const res = await synthesizeTts(platform.value, refAudio.value, synthText.value, (e) => {
      if (e.kind === "log") {
        const m = e.line.match(/^\[mt\] torch=(\S+) cuda=(\S+) device=(\S+)/);
        if (m) {
          synthDevice.value = {
            torch: m[1],
            cuda: m[2] === "None" ? null : m[2],
            device: m[3],
          };
        }
        // 低显存分块/多段推理会逐段重启进度条：新一段开始时归零
        if (e.line.includes("starting inference")) synthProgress.value = 0;
        // 辅助模型补下载（仅首次）：按后端日志行的固定前缀切换阶段，进度事件显示为下载百分比
        if (
          e.line.includes("[mt] aux download: 首次") ||
          e.line.includes("[mt] aux download: 开始")
        ) {
          auxDownloading.value = true;
        } else if (
          e.line.includes("[mt] aux download: 完成，") ||
          e.line.includes("[mt] aux download: 辅助模型全部就位") ||
          e.line.includes("[mt] aux download: 失败")
        ) {
          auxDownloading.value = false;
        }
        synthLogs.value.push(e.line);
        if (synthLogs.value.length > 200) synthLogs.value.shift();
      } else if (e.kind === "progress") {
        synthProgress.value = e.percent;
      } else if (e.kind === "done") {
        synthOutPath.value = e.out_path;
      }
    });
    if (!res) throw new Error("合成未返回结果");
    synthOutPath.value = res.out_path;
    // 后端计时（子进程启动到退出）是权威值：本地读秒跨 await 有累积偏差
    synthFinalText.value = `本次合成耗时 ${formatElapsedMs(res.elapsed_ms)}`;
    const bytes = await fetchDataFileBytes(res.out_path);
    const blob = new Blob([new Uint8Array(bytes)], { type: "audio/wav" });
    if (audioUrl.value) URL.revokeObjectURL(audioUrl.value);
    // 原声参考同步就绪：合成结果出来时，"原声 vs 合成"即可并排对比播放
    void loadRefAudio();
    audioUrl.value = URL.createObjectURL(blob);
    toast.success(`试听合成完成，耗时 ${formatElapsedMs(res.elapsed_ms)}`);
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    if (msg.includes("已取消")) {
      synthCancelled.value = true;
      synthFinalText.value = `已取消（用时 ${synthElapsedText.value}）`;
      synthError.value = "";
    } else {
      synthError.value = msg;
    }
  } finally {
    if (synthTimer) {
      clearInterval(synthTimer);
      synthTimer = null;
    }
    synthesizing.value = false;
  }
}

/** 取消当前合成（后端终止子进程，事件流以"已取消"收尾） */
async function cancelSynth() {
  if (!synthesizing.value) return;
  try {
    await cancelSynthTts();
  } catch {
    // 后端没有进行中的合成等情况下忽略；UI 状态由事件流收尾
  }
}

onUnmounted(() => {
  // 离开向导页时若仍在合成：终止子进程 —— 否则它会占着互斥闸门，
  // 让下次合成报"已有合成任务正在进行"
  if (synthesizing.value) {
    void cancelSynthTts();
  }
  if (synthTimer) clearInterval(synthTimer);
});

/** 试听是否满意（决定是否允许进入下一步） */
const previewAccepted = ref(false);

// ══════════ Step 3 · 命名与头像 ══════════
const voiceName = ref("");
const voiceDesc = ref("");
const voiceGender = ref<0 | 1>(0);
/** 音色代号：默认由名称派生（MultiTTS 限制字母数字下划线） */
const voiceCode = ref("");
/** 头像：本地图片路径，或 emoji 文本 */
const avatarPath = ref("");
const avatarEmoji = ref("");

/** 从名称派生一个合法的 code（ASCII 化：中文名 → code_ + 时间戳后缀） */
function deriveCode(name: string): string {
  const ascii = name
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, "_")
    .replace(/^_+|_+$/g, "");
  if (ascii.length >= 2) return ascii;
  // 全中文等无法 ASCII 化时，用时间戳保证唯一且合法
  return `voice_${Date.now().toString(36)}`;
}

watch(voiceName, (n) => {
  if (!voiceCode.value) voiceCode.value = deriveCode(n);
});

const codeValid = computed(() => /^[A-Za-z0-9_]+$/.test(voiceCode.value));
const step3Ready = computed(() => voiceName.value.trim().length > 0 && codeValid.value);

const pickingAvatar = ref(false);
async function pickAvatar() {
  if (!isTauri()) {
    toast.error("仅在桌面应用中可选择本地图片");
    return;
  }
  if (pickingAvatar.value) return;
  pickingAvatar.value = true;
  try {
    const p = await pickFile(IMAGE_EXTENSIONS, "选择头像图片");
    if (!p) return;
    avatarPath.value = p;
    avatarEmoji.value = "";
  } finally {
    pickingAvatar.value = false;
  }
}

/** 保存音色档案到音色库（真实落盘 voices.json） */
async function saveVoiceProfile() {
  await store.addVoice({
    id: voiceCode.value,
    name: voiceName.value.trim(),
    platform: platform.value,
    created_at: new Date().toISOString(),
    ref_audio: refAudio.value || null,
    description: (voicePrompt.value || voiceDesc.value).trim() || null,
    avatar: avatarEmoji.value || avatarPath.value || null,
  });
}

// ══════════ Step 4 · 导出离线包（三大模型转译）══════════
//
// 链路：本平台模型按语料文本合成带转写的语料 → VITS 微调（学会目标音色）→
// 完整导出 ONNX → 组包（config.yaml + engines.yaml + sherpa/<code>/model.onnx）。
// 后端全部复用已验证的 packager / mtts_engine，此处只做编排与如实展示。

/** 引擎代号：已静态实证为 sherpa，仍允许覆盖以兼容其它版本 */
const engineCode = ref("");
const engineCodeTouched = ref(false);
/** 引擎代号会进入 config.yaml 顶层键与 zip 路径，必须与 Rust 侧校验一致 */
const engineCodeValid = computed(() => /^[A-Za-z0-9_]+$/.test(engineCode.value));

const packing = ref(false);
const packPercent = ref(0);
const packStage = ref("");
const packCurrent = ref("");
const packError = ref("");
const packOutPath = ref("");
const packTaskId = `pack-${Date.now()}`;
/** 模型目录（打包输入） */
const modelDir = ref("");
/** 打包前的预检报告 */
const precheck = ref<ValidationReport | null>(null);
const checking = ref(false);

/** 拉取默认引擎代号（浏览器态返回 null，由 UI 回退到占位提示） */
async function loadEngineCode() {
  const c = await fetchSherpaEngineCode();
  if (c && !engineCodeTouched.value) engineCode.value = c;
}

async function pickModelDir() {
  if (!isTauri()) {
    toast.error("仅在桌面应用中可选择文件夹");
    return;
  }
  const d = await pickDirectory("选择模型目录（含 model.onnx 与 tokens.txt）");
  if (!d) return;
  modelDir.value = d;
  // 手动换目录后，上一次构建的 speaker_id/sample_rate 不再对应当前模型；
  // 清空后由后端从 ONNX metadata（mtts_speaker_id/sample_rate）重新推断。
  buildResult.value = null;
  await runPrecheck();
}

/** 打包前预检（真实校验，不修改文件） */
async function runPrecheck() {
  if (!modelDir.value) return;
  checking.value = true;
  precheck.value = null;
  try {
    precheck.value = await validateOfflinePackage(modelDir.value, engineCode.value);
  } finally {
    checking.value = false;
  }
}

// ───────── 音色模型构建（三大模型语料 → VITS 微调 → ONNX）─────────
const buildMode = ref<VoiceBuildMode>("finetune");
/** 转译档位：影响微调轮数（时间与质量的取舍，全部如实标注预估耗时） */
type BuildTier = "fast" | "standard" | "quality";
const buildTier = ref<BuildTier>("standard");
/** 体积优先：交付静态 int8（默认关；fp32 噪声底更好，Phase 0 起默认 fp32） */
const quantize = ref(false);
// 预估按设备分档：历史 GPU 实测 6 分 36 秒是「30 句 + 12 epochs」的旧档位；
// Phase 1 规格把标准档提到 100 句、高质量档 200 句，实际耗时显著更长，
// 不要沿用旧数字。语料分档（2026-12-12）：fast 30 / standard 100 / quality 200。
const TIERS: Record<
  BuildTier,
  { epochs: number; corpusSize: number; hint: { gpu: string; cpu: string } }
> = {
  fast: {
    epochs: 3,
    corpusSize: 30,
    hint: {
      gpu: "快速验证 · 音色初步成形 · 高音区目标会自动延长训练（耗时随之增加）",
      cpu: "快速验证 · CPU 较慢 · 音色初步成形 · 高音区目标会自动延长训练",
    },
  },
  standard: {
    epochs: 12,
    // P1 规格：标准档 60 → 100 句；5–10 分钟真声 + 100 句是「很像」的最低配置
    corpusSize: 100,
    hint: {
      gpu: "标准转译 · 日常使用推荐 · 高音区目标会自动延长训练（耗时随之增加）",
      cpu: "标准转译 · CPU 很慢 · 日常使用推荐 · 高音区目标会自动延长训练",
    },
  },
  quality: {
    epochs: 40,
    // P1 规格：高质量档 100 → 200 句
    corpusSize: 200,
    hint: {
      gpu: "高质量 · 全量语料 · 音色最接近试听（耗时最长）",
      cpu: "高质量 · CPU 很慢 · 音色最接近试听",
    },
  },
};
/** 是否把参考音频（真声）经 ASR 转写后混入微调集（ASR 未就绪时后端自动跳过） */
const useReference = ref(true);
/** 素材策略（2026-12-11）：真声优先/纯真声/TTS 为主；后端按此决定语料来源。
 *  2026-12-12 Phase 1：默认改 real_first —— 真声是唯一身份来源，TTS 只补覆盖。 */
type SourceMode = "auto" | "tts_first" | "real_first" | "real_only";
const sourceMode = ref<SourceMode>("real_first");

/** 各策略的说明（P1 复审：随下拉联动，不再恒显 real_first 的文案 ——
 *  旧版选「纯真声」时用户看不到该模式的代价，uuu 实测 123s 纯真声构建
 *  15 分钟后崩在可懂度回验）。 */
const SOURCE_MODE_HINTS: Record<SourceMode, string> = {
  real_first:
    "推荐：有效人声 ≥3 分钟时只用真声；不足时用当前平台 TTS 补齐语料覆盖。5–10 分钟真声 + 100 句语料是「很像」的最低配置；3 分钟以下只能「有点像」。",
  real_only:
    "只用真声切片 + ASR 转写训练，不生成 TTS 语料。语料量完全取决于素材：有效人声 <3 分钟时切片偏少，对训练集外文本发音泛化差，可懂度门禁很可能不通过 —— 仅建议 5 分钟以上朗读素材使用。",
  auto: "平台 TTS 克隆语料 + 真声切片混训（真声占比 70%）。素材短时的兜底路线，音色贴合度以克隆质量为上限。",
  tts_first:
    "以平台 TTS 克隆语料为主，真声只做声纹/F0 锚点：适合素材极短（<1 分钟）但有清晰参考的场景。",
};
/** 真声在微调集中的目标占比（仅 auto/tts_first/real_first 生效） */
const realRatio = ref(0.7);
/**
 * 两阶段微调（2026-12-12 P2）：阶段 1 学克隆分布、阶段 2 真声收尾。
 * 混合素材（真声优先/auto）下默认开启——同域对照实验证明管线无损耗
 * （96% 达成率），混合训练的分布折中是真实素材相似度的最大损失项；
 * 纯真声模式没有克隆分布问题，两阶段无意义（后端自动跳过）。
 */
const twoStage = ref(true);
const sourceOptions = ref<VoiceSourceOption[]>([]);
const engineProbe = ref<VoiceEngineProbe | null>(null);
/** 微调训练权重是否就位（null = 旧版探测未返回该字段，不阻断） */
const trainWeightReady = computed<boolean | null>(() => {
  const bm = engineProbe.value?.probe?.base_model as Record<string, unknown> | undefined;
  if (!bm || bm.ok === false) return null;
  return typeof bm.train_weight === "boolean" ? bm.train_weight : null;
});
const building = ref(false);
const buildPercent = ref(0);
const buildStage = ref("");
const buildMessage = ref("");
// 分阶段真实进度（2026-11-21）：总条 = 全程加权百分比（引擎折算，单调）；
// 细条 = 当前阶段内部百分比；序号用于「阶段 N/M」展示。
// 旧版引擎不带这些字段 → 保持 0/0，界面自动退回单条进度条（新旧兼容）。
const buildStageIndex = ref(0);
const buildStageTotal = ref(0);
const buildStagePercent = ref(0);
const buildError = ref("");
/** 转译读秒（1~2 小时的长任务必须有"活着"信号）与结束后的实际耗时 */
const buildElapsed = ref(0);
let buildTimer: ReturnType<typeof setInterval> | null = null;
const buildFinalText = ref("");

const buildElapsedText = computed(() => {
  const s = buildElapsed.value;
  return `${Math.floor(s / 3600) > 0 ? `${Math.floor(s / 3600)}:` : ""}${String(
    Math.floor(s / 60) % 60,
  ).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
});
const buildResult = ref<BuildResult | null>(null);
const buildTaskId = `voice-${Date.now()}`;
const showManualDir = ref(false);
const previewLoading = ref(false);
const buildPreviewUrl = ref("");

/** 平台 id → 音色来源 kind（绕开 Platform 含 "offline" 导致的直接转型失败） */
const MODEL_SOURCE_KINDS: Record<string, VoiceSourceKind> = {
  gsv: "gsv",
  index: "index",
  dots: "dots",
  breeze: "breeze",
};

/** 本平台模型作为音色来源的可用性（服务/权重/运行时，全部来自真实检测） */
const ownSource = computed(
  () => sourceOptions.value.find((s) => s.kind === MODEL_SOURCE_KINDS[platform.value]),
);

const engineReady = computed(() => {
  const p = engineProbe.value?.probe;
  const bm = p?.base_model as Record<string, unknown> | undefined;
  // 底模可加载即就绪（2026-11-22 底座更新）：theresa 系底座不含训练权重，
  // 微调路线会在构建时自动如实降级为声纹适配（adapt），不再作为硬门槛。
  return !!(p && bm && bm.ok !== false && !String(bm.error || ""));
});

/** 底座不含训练权重（theresa 系）：微调不可用，构建自动降级为声纹适配 */
const finetuneDegraded = computed(() => trainWeightReady.value === false);

/**
 * 底模身份信息（P1 复审）：来自真实探测的 ONNX metadata，不再写死
 * 「AISHELL-3」。旧文案会误导（melo 底模 256 行预留表里只有 1 行真实
 * 训练过，显示「256 位说话人」是错的）。
 */
const baseModelInfo = computed(() => {
  const bm = engineProbe.value?.probe?.base_model as
    | Record<string, unknown>
    | undefined;
  if (!bm || bm.ok === false || bm.error) return null;
  const meta = (bm.meta as Record<string, string> | undefined) || {};
  const modelType = String(meta.model_type || "vits");
  const isMelo = modelType.includes("melo");
  return {
    name: isMelo
      ? "MeloTTS 中文（44.1kHz 单音色底模）"
      : modelType === "vits"
        ? "VITS 底模"
        : modelType,
    sampleRate: Number(meta.sample_rate || 0),
    /** melo 系：预留表只训练过 speaker_id 一行；其余底座按 metadata 计 */
    trainedSpeakers: isMelo ? 1 : Number(meta.n_speakers || 0),
    isMelo,
  };
});
const baseModelName = computed(() => baseModelInfo.value?.name || "VITS 底模");
const baseTrainedSpeakers = computed(() => {
  const bi = baseModelInfo.value;
  if (bi) return bi.trainedSpeakers;
  const n = buildResult.value?.n_speakers || 0;
  return Math.max(1, n - 1);
});

async function loadVoiceEngine() {
  const [probe, sources] = await Promise.all([
    probeVoiceEngine(store.appDataDir || undefined),
    listVoiceSources({
      source: { kind: MODEL_SOURCE_KINDS[platform.value] },
      data_dir: store.appDataDir || undefined,
    }),
  ]);
  engineProbe.value = probe;
  sourceOptions.value = sources;
}

/**
 * 转译前置条件是否齐备（底模 + 本平台模型来源可用 + 音色样本）。
 * Breeze 的 Voice Design 模式只凭文字描述即可生成音色，参考音频非必需。
 */
const exportReady = computed(
  () =>
    engineReady.value &&
    trainWeightReady.value !== false &&
    (ownSource.value?.available ?? false) &&
    (!!refAudio.value || (platform.value === "breeze" && !!voicePrompt.value.trim())),
);

/** 生成音色模型；返回是否成功 */
async function startBuild(): Promise<boolean> {
  const ref = refAudio.value;
  if (!ref && !(platform.value === "breeze" && voicePrompt.value.trim())) {
    toast.error("请先在「音色来源」里选一段参考音频（Breeze 也可只填声音描述）");
    return false;
  }
  if (!engineReady.value) {
    toast.error("离线包底模未就绪，请在「设置 → 引擎中心」下载离线包底模");
    return false;
  }
  if (trainWeightReady.value === false) {
    toast.error(
      "当前底模缺训练权重（melo 需 checkpoint.pth，vendor 需 G_*.pth）：微调路线不可用。" +
        "请到引擎中心下载训练权重，或换带训练权重的底模。",
    );
    return false;
  }
  if (!ownSource.value?.available) {
    toast.error(ownSource.value?.reason || "本平台模型来源当前不可用");
    return false;
  }
  building.value = true;
  buildError.value = "";
  buildPercent.value = 0;
  buildStage.value = "准备中";
  buildMessage.value = "";
  // 分阶段进度状态一并清零，避免上一次构建的「阶段 N/M」残留进本次
  buildStageIndex.value = 0;
  buildStageTotal.value = 0;
  buildStagePercent.value = 0;
  buildResult.value = null;
  buildFinalText.value = "";
  buildElapsed.value = 0;
  // 开启一条实时会话：此后每个 Channel 事件都会进「构建日志」页，
  // 向导页只展示进度，完整证据（含 detail 与 stderr）留给日志页。
  buildLog.start(buildTaskId, voiceCode.value || "voice");
  buildTimer = setInterval(() => {
    buildElapsed.value += 1;
  }, 1000);
  try {
    const source: { kind: VoiceSourceKind; [k: string]: unknown } = {
      kind: MODEL_SOURCE_KINDS[platform.value],
    };
    // GSV 零样本合成需要参考文本；Breeze 的描述一并传给适配器（可用时直接生效）
    if (platform.value === "gsv" && refText.value.trim()) source.ref_text = refText.value.trim();
    if (platform.value === "breeze" && voicePrompt.value.trim()) {
      source.description = voicePrompt.value.trim();
    }
    const res = await buildVoiceModel(
      {
        mode: buildMode.value,
        voice_code: voiceCode.value || "voice",
        data_dir: store.appDataDir || undefined,
        work_dir: store.appDataDir
          ? `${store.appDataDir}\\build\\${voiceCode.value || "voice"}`
          : undefined,
        ref_audio: ref,
        source,
        epochs: TIERS[buildTier.value].epochs,
        corpus_size: TIERS[buildTier.value].corpusSize,
        use_reference: useReference.value,
        source_mode: sourceMode.value,
        real_ratio: realRatio.value,
        two_stage: twoStage.value,
        provider: "auto",
        include_rule_far: true,
        // 2026-12-12 Phase 0：默认 fp32（噪声底更好）；int8 需显式开启并过质量门。
        quantize: quantize.value,
        // 2026-12-11：微调不可用时默认不再静默降级为声纹适配——那只会产出
        // 底模原声。确需诊断时由后端/CLI 显式传 allow_degrade=true。
        allow_degrade: false,
      },
      buildTaskId,
      (e: BuildEvent) => {
        // 先写日志再更新界面：即使下面的分支抛错，事件也已留证
        buildLog.pushEvent(e);
        if (e.type === "stage") {
          buildStage.value = e.message;
          buildStageIndex.value = e.stage_index ?? 0;
          buildStageTotal.value = e.stage_total ?? 0;
          buildStagePercent.value = 0;
          buildMessage.value = "";
        } else if (e.type === "progress") {
          buildPercent.value = e.percent;
          buildMessage.value = e.message;
          if (e.stage_percent != null) buildStagePercent.value = e.stage_percent;
          if (e.stage_index != null) buildStageIndex.value = e.stage_index;
          if (e.stage_total != null) buildStageTotal.value = e.stage_total;
        } else if (e.type === "error") {
          buildError.value = e.message;
        }
      },
    );
    if (!res.model_dir) throw new Error("构建未返回模型目录");
    buildResult.value = res;
    modelDir.value = res.model_dir;
    buildPercent.value = 100;
    buildFinalText.value = `本次转译耗时 ${buildElapsedText.value}`;
    await runPrecheck();
    // 如实提示：质量不达标时不能让用户以为"转译成功"
    if (!qualityOkOf(res)) {
      toast.warning(`模型已转译，但质量门禁未通过：${res.verdict || "未知裁定"}`);
    } else {
      toast.success(`音色已转译进离线模型（sid=${res.speaker_id}）`);
    }
    return true;
  } catch (err) {
    buildError.value = err instanceof Error ? err.message : String(err);
    buildFinalText.value = `转译未完成（用时 ${buildElapsedText.value}）`;
    // Rust 命令本身失败（如找不到 Python）不会有 error 事件，这里补一条终态
    buildLog.fail(buildError.value);
    return false;
  } finally {
    if (buildTimer) {
      clearInterval(buildTimer);
      buildTimer = null;
    }
    building.value = false;
    // 正常结束时收尾；出错时 fail 已把会话标记为 finished
    buildLog.stop(`转译结束（用时 ${buildElapsedText.value}）`);
  }
}

/**
 * 裁定是否算成功：旧"声纹适配"路线的成功词是「匹配良好」，
 * 微调路线（音区 + 相似度双门槛）是「微调完成，音区与音色均已达目标」。
 * 其余（音区缺口、相似度不足等）一律视为不达标 —— 注意用词必须与
 * Python 侧 build.py 的裁定文案保持一致，非成功裁定不得含「均已达目标」。
 */
function verdictOk(verdict: string | null | undefined): boolean {
  if (!verdict) return false;
  return verdict.includes("匹配良好") || verdict.includes("均已达目标");
}

/**
 * 统一质量门禁（2026-12-12 Phase 0）：优先用 build meta 的 `quality_ok`
 * （音区 + 相似度 + 绝对谱形 + 噪声底四联）；旧引擎没有该字段时回退到
 * 裁定字符串。UI 的展示与「能否打包」都必须走这一个口径，不能再出现
 * 「顶部显示质量不达标、底部仍能一键生成」的分裂。
 */
function qualityOkOf(result: BuildResult | null | undefined): boolean {
  if (!result) return false;
  if (result.quality_ok != null) return result.quality_ok;
  return verdictOk(result.verdict);
}

const buildQualityOk = computed(() => qualityOkOf(buildResult.value));

async function cancelBuild() {
  buildLog.stop("用户取消构建（已请求终止子进程）");
  await cancelVoiceBuild(buildTaskId);
}

/** 一键闭环：克隆 → 转译 → config.yaml/engines.yaml → zip */
async function generatePackage() {
  if (!step3Ready.value) {
    toast.error("请先完成「命名与头像」，填写合法的音色代号");
    return;
  }
  if (!engineCodeValid.value) {
    toast.error("引擎代号非法：只允许字母、数字、下划线，且不能为空");
    return;
  }
  if (!buildResult.value) {
    const ok = await startBuild();
    if (!ok) return;
  }
  if (!packReady.value) {
    toast.error("模型目录或音色代号未就绪，请检查上方预检结果");
    return;
  }
  await startPack();
}

/** 用交付态 model.onnx 再合成一句，确认手机上会听到什么 */
async function playBuildPreview() {
  const r = buildResult.value;
  if (!r?.preview_wav) return;
  previewLoading.value = true;
  try {
    const bytes = await fetchDataFileBytes(r.preview_wav);
    if (buildPreviewUrl.value) URL.revokeObjectURL(buildPreviewUrl.value);
    buildPreviewUrl.value = URL.createObjectURL(new Blob([new Uint8Array(bytes)], { type: "audio/wav" }));
    const a = new Audio(buildPreviewUrl.value);
    void a.play();
  } catch (e) {
    toast.error(`试听失败：${e instanceof Error ? e.message : String(e)}`);
  } finally {
    previewLoading.value = false;
  }
}

const packReady = computed(() => {
  if (!modelDir.value || !codeValid.value || !engineCodeValid.value) return false;
  if (!voiceName.value.trim() || packing.value || building.value) return false;
  // 2026-12-12 Phase 0：有构建结果时必须过统一质量门禁；手动选目录
  // （无 buildResult）允许打包，由预检 + Rust 边界兜底。
  if (buildResult.value && !buildQualityOk.value) return false;
  return true;
});

async function startPack() {
  if (!packReady.value) return;
  packing.value = true;
  packError.value = "";
  packPercent.value = 0;
  packOutPath.value = "";
  try {
    // 头像：优先图片路径；emoji 无法进 zip，故仅图片作为 avatar_path
    const out = await packOfflinePackage(
      {
        voice_name: voiceName.value.trim(),
        voice_code: voiceCode.value,
        engine_code: engineCode.value,
        model_dir: modelDir.value,
        avatar_path: avatarPath.value || null,
        // 0 = 让后端读 model.onnx 的 metadata；构建产物直接采用实测采样率
        sample_rate: buildResult.value?.sample_rate ?? 0,
        // 微调把新音色烘焙成最后一个 sid，不传会退回 0 号（底模音色）
        speaker_id: buildResult.value ? String(buildResult.value.speaker_id) : null,
        // Phase 0：把统一质量门禁结果传给 Rust 边界；false 会被拒绝打包。
        quality_ok: buildResult.value?.quality_ok ?? null,
        gender: voiceGender.value,
        desc: (voicePrompt.value || voiceDesc.value).trim() || null,
        out_dir: store.appDataDir ? `${store.appDataDir}\\packages` : ".",
      },
      packTaskId,
      (e) => {
        if (e.kind === "stage") {
          packStage.value = e.message;
        } else if (e.kind === "progress") {
          packPercent.value = e.percent;
          packCurrent.value = e.current;
        } else if (e.kind === "done") {
          packOutPath.value = e.out_path;
          packPercent.value = 100;
          toast.success("离线语音包已生成");
        }
      },
    );
    if (!out) throw new Error("打包未返回产出路径");
    packOutPath.value = out;
    // 打包完成后把音色档案落盘（此时才算真正产出）
    await saveVoiceProfile();
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    packError.value = msg.includes("已取消") ? "已取消打包" : msg;
  } finally {
    packing.value = false;
  }
}

async function cancelPack() {
  await cancelOfflinePack(packTaskId);
}

// ══════════ 导出完成 · 传到手机指引 ══════════
/** 打开 zip 所在目录（复制路径到剪贴板，用户用任意方式传到手机） */
async function copyPath() {
  if (!packOutPath.value) return;
  try {
    await navigator.clipboard.writeText(packOutPath.value);
    toast.success("路径已复制到剪贴板");
  } catch {
    toast.error("复制失败，请手动选择路径");
  }
}

function next() {
  if (!isLast.value) {
    step.value++;
    return;
  }
  // 「完成」＝这条产线走完了：回首页**并清空待办状态**，
  // 否则页面被 KeepAlive 缓存，下次进来还停在上一步、还留着上次的状态。
  resetWizardState();
  router.push("/");
}

/** 首步继续条件：有素材可选；命名步要求名称与代号合法 */
const canGoNext = computed(() => {
  if (step.value === 0) return addedMaterials.value.length > 0;
  if (step.value === 2) return step3Ready.value;
  return true;
});

function checkIcon(item: CheckItem) {
  return item.passed ? CheckCircle2 : AlertTriangle;
}
function checkClass(item: CheckItem) {
  if (item.passed) return "text-success";
  return item.severity === "error" ? "text-destructive" : "text-warning";
}

// 初始化：拉取引擎代号
void loadEngineCode();
</script>

<template>
  <div class="flex h-full flex-col">
    <!-- 吸顶：返回 + 标题 + 步骤条（z-20，§4.2） -->
    <header class="z-(--z-sticky) border-b border-border bg-background">
      <div class="mx-auto flex max-w-3xl items-center gap-2.5 px-6 py-2.5">
        <Button variant="text" size="icon" title="返回首页" @click="router.push('/')">
          <ArrowLeft class="size-4" />
        </Button>
        <div class="flex items-center gap-2">
          <span :class="cn('size-2 rounded-full bg-plat-' + platform)" />
          <h1 class="font-display text-lg font-semibold text-foreground">
            {{ meta?.name }} · {{ wiz.steps[step] }}
          </h1>
        </div>
        <div class="flex-1" />
        <span class="text-2xs text-muted-foreground tnum">
          Step {{ step + 1 }}/{{ wiz.steps.length }} · {{ wiz.steps[step] }}
        </span>
      </div>

      <!-- 步骤条三态：未来=白底描边 / 当前=主色实心+外环 / 完成=主色实心+对勾 -->
      <div class="mx-auto flex max-w-3xl items-center gap-1.5 px-6 pb-3">
        <template v-for="(s, i) in wiz.steps" :key="s">
          <div class="flex items-center gap-1.5">
            <span
              :class="
                cn(
                  'flex size-5 items-center justify-center rounded-full border text-2xs font-semibold transi-feedback',
                  i < step && 'border-primary bg-primary text-primary-foreground',
                  i === step &&
                    'border-primary bg-primary text-primary-foreground ring-2 ring-primary-soft',
                  i > step && 'border-border-strong bg-card text-faint-foreground',
                )
              "
            >
              <Check v-if="i < step" class="size-3" />
              <template v-else>{{ i + 1 }}</template>
            </span>
            <span
              :class="
                cn(
                  'text-xs',
                  i === step ? 'font-semibold text-foreground' : 'text-faint-foreground',
                )
              "
            >
              {{ s }}
            </span>
          </div>
          <div
            v-if="i < wiz.steps.length - 1"
            :class="cn('h-px flex-1', i < step ? 'bg-primary' : 'bg-border')"
          />
        </template>
      </div>
    </header>

    <!-- 内容区 -->
    <main class="flex flex-1 flex-col overflow-y-auto">
      <Transition name="step" mode="out-in">
        <div
          v-if="!isModelPlatform"
          :key="'invalid'"
          class="mx-auto my-auto w-full max-w-3xl p-6"
        >
          <div
            class="flex flex-col items-center gap-2.5 rounded-[var(--radius-card)] border border-dashed border-border-strong bg-card p-14 text-center"
          >
            <Info class="size-5 text-faint-foreground" />
            <p class="text-sm font-medium text-foreground">该平台不存在</p>
            <p class="text-2xs text-faint-foreground">
              旧「离线语音包」独立向导已下线：离线包改为三大模型克隆后转译导出。
            </p>
            <Button size="sm" variant="outline" @click="router.push('/')">回首页</Button>
          </div>
        </div>
        <div
          v-else
          :key="step"
          class="mx-auto my-auto flex w-full max-w-3xl flex-col space-y-4 p-6"
        >
          <!-- ══════ Step 1 · 音色来源 ══════ -->
          <template v-if="step === 0">
            <p class="text-sm text-muted-foreground">{{ wiz.uploadHint }}</p>

            <div
              class="flex flex-col items-center justify-center gap-2.5 rounded-[var(--radius-card)] border-[1.5px] border-dashed p-10 shadow-[var(--shadow-inset-top)] transi-feedback"
              :class="
                dragging
                  ? 'border-primary bg-primary-soft'
                  : 'border-border-strong bg-card hover:border-border-hover'
              "
            >
              <div
                class="flex size-11 items-center justify-center rounded-[var(--radius-menu)] border border-border bg-background"
              >
                <FileAudio2 class="size-5 text-faint-foreground" />
              </div>
              <p class="text-sm font-medium text-foreground">拖拽文件到这里，或点击选择</p>
              <p class="text-2xs text-faint-foreground">
                支持 wav / mp3 / m4a / mp4 / mkv（自动提音轨）
              </p>
              <Button
                size="sm"
                variant="outline"
                class="mt-1"
                :disabled="uploadingCount > 0 || picking"
                @click="onPickNative"
              >
                <FolderOpen class="size-3.5" />
                {{ picking
                  ? "等待选择…"
                  : uploadingCount > 0
                    ? `正在导入 ${uploadingCount} 个…`
                    : "选择文件" }}
              </Button>
            </div>

            <!-- GSV：零样本克隆需要参考文本 -->
            <Card v-if="platform === 'gsv'" class="space-y-2 p-4">
              <div class="text-xs font-medium text-foreground">
                参考文本 <span class="text-faint-foreground">（这段音频逐字说了什么）</span>
              </div>
              <textarea
                v-model="refText"
                rows="2"
                class="w-full resize-y rounded-[var(--radius-control)] border border-border bg-card px-2 py-1.5 text-sm text-foreground placeholder:text-faint-foreground focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
                placeholder="把参考音频里说的话原样写在这里（GSV 合成语料时需要）"
              />
            </Card>

            <!-- Breeze：文字描述声音 -->
            <Card v-if="platform === 'breeze'" class="space-y-2 p-4">
              <div class="text-xs font-medium text-foreground">
                用文字描述声音
              </div>
              <textarea
                v-model="voicePrompt"
                rows="2"
                class="w-full resize-y rounded-[var(--radius-control)] border border-border bg-card px-2 py-1.5 text-sm text-foreground placeholder:text-faint-foreground focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
                placeholder="例如：一个温柔的年轻女声，语速偏慢，带一点气声"
              />
              <p class="text-2xs text-faint-foreground">
                描述会保存进音色档案；BreezeTTS 的"描述生成音色"服务接入后可直接用它合成语料。
              </p>
            </Card>

            <!-- 素材库内容（**读写同一份真实数据**，切步/刷新都不丢） -->
            <div v-if="addedMaterials.length" class="space-y-1.5">
              <div class="flex items-center justify-between">
                <span class="text-xs font-medium text-foreground">
                  素材库共 {{ addedMaterials.length }} 个文件
                </span>
                <span class="text-2xs text-faint-foreground">
                  已复制落盘 · 切步不会丢
                </span>
              </div>
              <div
                v-for="m in addedMaterials"
                :key="m.id"
                class="flex h-10 items-center gap-3 rounded-[var(--radius-card)] border border-border bg-card px-3"
              >
                <FileAudio2 class="size-4 shrink-0" :class="'text-plat-' + platform" />
                <span class="min-w-0 flex-1 truncate text-sm text-foreground" :title="m.path">
                  {{ m.name }}
                </span>
                <span
                  v-if="m.duration_sec !== null"
                  class="shrink-0 text-2xs text-muted-foreground tnum"
                >
                  {{ m.duration_sec.toFixed(1) }}s
                </span>
                <span class="shrink-0 text-2xs text-muted-foreground tnum">
                  {{ formatBytes(m.size_bytes) }}
                </span>
                <Button
                  variant="text"
                  size="icon"
                  title="从素材库移除"
                  @click="removeMaterial(m.id)"
                >
                  <X class="size-3.5" />
                </Button>
              </div>

              <!-- 选定参考音频：克隆与转译都以它为音色样本（Breeze 纯描述模式可不用） -->
              <div class="space-y-1.5 border-t border-border-subtle pt-2.5">
                <div class="text-xs text-muted-foreground">
                  参考音频
                  <span v-if="platform === 'breeze'" class="text-faint-foreground">
                    （只走「文字描述」时可不选）
                  </span>
                </div>
                <div v-if="refOptions.length" class="flex flex-wrap gap-1.5">
                  <button
                    v-for="m in refOptions"
                    :key="m.id"
                    :class="
                      cn(
                        'rounded-[var(--radius-chip)] border px-2 py-1 text-2xs transi-feedback',
                        refAudio === m.path
                          ? 'border-primary bg-primary-soft text-primary'
                          : 'border-border text-muted-foreground hover:border-border-hover',
                      )
                    "
                    @click="refAudio = m.path"
                  >
                    {{ m.name }}
                  </button>
                </div>
                <p v-else class="text-2xs text-faint-foreground">
                  暂无可用音频（视频与解析失败的文件不会出现在这里）。
                </p>
              </div>
            </div>
          </template>

          <!-- ══════ Step 2 · 试听预览 ══════ -->
          <template v-else-if="step === 1">
            <p class="text-sm text-muted-foreground">
              这一步是**可选的**：真正决定离线包声音的是第 4 步的「模型转译」。
            </p>

            <Card v-if="previewSupported" class="p-4">
              <div class="space-y-3">
                <div class="flex items-center justify-between gap-2">
                  <div class="text-sm font-semibold text-foreground">
                    试听预览（{{ previewEngineLabel }} 本地合成）
                  </div>
                  <div class="flex items-center gap-1.5">
                    <!-- 实际使用的 PyTorch 构建：GPU/CPU 一眼可见（本次运行实测优先）。
                         仅"NVIDIA 显卡机器上出现 CPU 版"才标警告色 —— AMD/Intel 独显
                         没有官方 GPU 版 torch 轮子，CPU 版就是正确选择。
                         P1 复审：试听环境未就绪时该徽标是探测缓存，与「暂不可用」
                         并排出现会被读成矛盾信息 —— 不可用时隐藏。 -->
                    <Badge
                      v-if="previewReady && activeTorch"
                      :variant="activeTorch.cuda || !hasNvidiaGpu ? 'success' : 'warning'"
                      :title="
                        activeTorch.cuda
                          ? `PyTorch ${activeTorch.version}（CUDA ${activeTorch.cuda} 构建，推理走独立显卡）`
                          : hasNvidiaGpu
                            ? `PyTorch ${activeTorch.version}（CPU 构建：本机有 NVIDIA 显卡，推理慢数倍）`
                            : `PyTorch ${activeTorch.version}（CPU 构建：本机未检测到 NVIDIA 显卡，这就是正确选择）`
                      "
                    >
                      {{
                        activeTorch.cuda
                          ? `GPU · CUDA ${activeTorch.cuda}`
                          : hasNvidiaGpu
                            ? "CPU 模式（慢）"
                            : "CPU 模式"
                      }}
                    </Badge>
                    <Badge :variant="previewReady ? 'success' : 'secondary'">
                      {{ previewReady ? "可试听" : "试听暂不可用" }}
                    </Badge>
                    <!-- 降噪状态：IndexTTS 自身不降噪，靠本项目在克隆前净化参考音频 -->
                    <Badge
                      :variant="denoiseOn ? 'success' : 'secondary'"
                      :title="
                        denoiseOn
                          ? '已默认开启：合成前净化参考音频，合成后去直流/低频轰鸣/削波，并抑制换气喘息、对齐分段响度（可在设置页关闭）'
                          : '自动降噪已关闭：参考音频里的背景声会被克隆进试听样例'
                      "
                    >
                      {{ denoiseOn ? "自动降噪 · 开" : "自动降噪 · 关" }}
                    </Badge>
                    <Badge
                      :variant="timbreOn ? 'success' : 'secondary'"
                      :title="
                        timbreOn
                          ? '已默认开启：多候选择优 + 零相位限幅包络 EQ，让厚度/明亮度/共振更贴近原声（设置页可关）'
                          : '音色对齐已关闭：将直接使用模型原始输出，可能出现音色偏移'
                      "
                    >
                      {{ timbreOn ? "音色对齐 · 开" : "音色对齐 · 关" }}
                    </Badge>
                  </div>
                </div>

                <!-- 有独立显卡但装的是 CPU 版 torch：这是"试听特别慢"的根因，给出直达修复 -->
                <div
                  v-if="previewReady && activeTorch && !activeTorch.cuda && hasNvidiaGpu"
                  class="space-y-2 rounded-[var(--radius-control)] border border-warning-line bg-warning-soft px-3 py-2"
                >
                  <p class="text-2xs text-warning">
                    当前 PyTorch 是 <strong>CPU 构建（{{ activeTorch.version }}）</strong>：
                    合成不会用到你的独立显卡，速度慢数倍。
                    到设置页对「PyTorch TTS 环境」点「补齐 / 重新安装」换 GPU 版（约 3.2GB），
                    装完回来重试，徽标会变成 GPU · CUDA。
                  </p>
                  <Button
                    size="sm"
                    variant="outline"
                    @click="router.push({ path: '/settings', query: { focus: 'runtime' } })"
                  >
                    <Download class="size-3.5" /> 去补齐 GPU 版
                  </Button>
                </div>

                <!-- 试听环境未就绪：如实说明，并且**不阻断**后续步骤。
                     P1 复审：①引擎名按平台收口（dots 不再被说成 IndexTTS）；
                     ②给出缺失明细（uv/Python/依赖/权重哪层没就绪）；
                     ③跳转带 ?focus=runtime，设置页自动滚动到运行环境卡 ——
                     旧跳转落在页面顶部的权重列表，IndexTTS 卡亮着
                     「权重已就绪」，与「无法试听」互相矛盾，用户找不到入口。 -->
                <div
                  v-if="!previewReady"
                  class="space-y-2 rounded-[var(--radius-control)] border border-warning-line bg-warning-soft px-3 py-2"
                >
                  <p class="text-2xs text-warning">
                    试听环境（{{ previewEngineLabel }} 运行时）{{ previewEnv ? "未就绪" : "状态未知" }}，
                    <span class="font-medium">本机暂时无法试听</span>。
                    缺少：{{ previewMissingText }}。
                    <strong>这不影响导出离线包</strong> —— 可以跳过试听直接继续，
                    或到「设置」安装运行环境后再回来。
                  </p>
                  <div class="flex items-center gap-2">
                    <Button
                      size="sm"
                      variant="outline"
                      @click="router.push({ path: '/settings', query: { focus: 'runtime' } })"
                    >
                      <Download class="size-3.5" /> 去安装试听环境
                    </Button>
                    <Button size="sm" variant="text" @click="step = 2">
                      跳过试听，直接继续 <ArrowRight class="size-3.5" />
                    </Button>
                  </div>
                </div>

                <!-- 参考音频 -->
                <div class="space-y-1.5">
                  <div class="text-xs text-muted-foreground">
                    参考音频（3~10 秒干净人声，取自素材库）
                  </div>
                  <div v-if="refOptions.length" class="flex flex-wrap gap-1.5">
                    <button
                      v-for="m in refOptions"
                      :key="m.id"
                      :class="
                        cn(
                          'rounded-[var(--radius-chip)] border px-2 py-1 text-2xs transi-feedback',
                          refAudio === m.path
                            ? 'border-primary bg-primary-soft text-primary'
                            : 'border-border text-muted-foreground hover:border-border-hover',
                        )
                      "
                      @click="refAudio = m.path"
                    >
                      {{ m.name }}
                    </button>
                  </div>
                  <p v-else class="text-2xs text-faint-foreground">
                    暂无可用参考音频：回到上一步上传，或到「素材库」导入音频后重新扫描。
                  </p>
                  <!-- P1 复审：两段 120+ 字的处理说明压成一行摘要，细节进 tooltip
                       —— 此前整卡被说明文字淹没，真正的操作项（选素材、看告警）
                       反而不显眼。 -->
                  <p
                    class="text-2xs text-faint-foreground"
                    :title="
                      denoiseOn
                        ? '克隆前整理：压掉笑声/喷麦等异常爆发、按质量削弱情感参考、去直流与低频轰鸣；仅当素材带连成片的背景声时才谱门（干净素材原样保留，强谱门会让音色偏离本人）。产物另做去直流、修削波、换气声抑制与分段响度对齐。若下方出现「参考音频…」橙色告警，请换 3~10 秒纯净人声。'
                        : '自动降噪已在设置页关闭：参考音频里的背景声会被一起克隆。'
                    "
                  >
                    {{
                      denoiseOn
                        ? "参考音频会在克隆前自动整理（降噪 / 修削波 / 响度对齐）；干净素材不做强谱门，避免音色偏离本人。"
                        : "自动降噪已在设置页关闭：参考音频里的背景声会被一起克隆。"
                    }}
                  </p>
                  <p
                    v-if="timbreOn"
                    class="text-2xs text-faint-foreground"
                    title="已默认开启音色对齐：连续合成多个候选按「包络 RMS 差 + F0 半音差 + 声纹相似度」择优，再做限幅 ±4dB 零相位 EQ，让厚度/明亮度/共振更贴近原声（合成会多花十几秒；设置页可关）。"
                  >
                    音色对齐已开启：多候选择优 + 限幅 EQ，更贴近原声（多花十几秒）。
                  </p>
                </div>

                <div class="space-y-1.5">
                  <div class="text-xs text-muted-foreground">试听文本</div>
                  <!--
                    试听是短句预览：低显存模式下超过 40 字会触发官方分段拼接，
                    段间电平/音色容易错乱。限制 120 字并给出提示，避免粘贴长文。
                  -->
                  <textarea
                    v-model="synthText"
                    rows="2"
                    maxlength="120"
                    class="w-full resize-y rounded-[var(--radius-control)] border border-border bg-card px-2 py-1.5 text-sm text-foreground placeholder:text-faint-foreground focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
                    placeholder="输入要试听的文本（建议 40 字以内）…"
                  />
                </div>

                <div class="flex items-center gap-2">
                  <Button size="sm" :disabled="!canSynth" @click="runSynth">
                    <Play class="size-3.5" /> {{ synthesizing ? "合成中…" : "开始试听" }}
                  </Button>
                  <!-- 合成期间可取消：IndexTTS 没有百分比进度，死等不可接受 -->
                  <Button v-if="synthesizing" size="sm" variant="outline" @click="cancelSynth">
                    <X class="size-3.5" /> 取消
                  </Button>
                  <!-- 读秒 + 阶段状态：合成期间唯一的"活着"信号 -->
                  <span
                    v-if="synthesizing"
                    class="flex items-center gap-2 text-2xs text-muted-foreground"
                  >
                    <span class="font-mono text-foreground">{{ synthElapsedText }}</span>
                    <span>{{ synthStatusText }}</span>
                  </span>
                  <!-- 结束后保留实际耗时（成功=后端权威计时；取消=本地读秒） -->
                  <span v-else-if="synthFinalText" class="text-2xs text-muted-foreground">
                    {{ synthFinalText }}
                  </span>
                  <span v-else class="text-2xs text-muted-foreground">
                    首次合成要加载模型（约 10~60 秒）
                  </span>
                </div>

                <p v-if="synthError" class="text-2xs text-destructive">{{ synthError }}</p>
                <p
                  v-if="refQualityWarning"
                  class="rounded-[var(--radius-control)] border border-amber-500/40 bg-amber-500/10 px-2 py-1.5 text-2xs text-amber-700 dark:text-amber-300"
                >
                  {{ refQualityWarning }}
                </p>
                <!-- 谱门判定常驻：日志框会滚到底，这一行是「像不像本人」最直接的线索 -->
                <p v-if="refGateNote" class="text-2xs text-muted-foreground">
                  参考谱门：{{ refGateNote }}
                </p>
                <p v-if="synthCancelled" class="text-2xs text-muted-foreground">
                  已取消本次合成。
                </p>

                <!--
                  完整日志（可滚动、自动跟随底部）。
                  排错靠的就是它 —— 此前 slice(-8) 只留尾巴，报错栈上半截全被吃掉，
                  用户只能看到 "exit code" 而看不到为什么。
                -->
                <pre
                  v-if="synthLogs.length"
                  ref="synthLogBox"
                  class="max-h-48 overflow-y-auto whitespace-pre-wrap break-all rounded-[var(--radius-control)] border border-border bg-muted p-2 text-2xs text-faint-foreground"
                  >{{ synthLogs.join("\n") }}</pre
                >

                <div v-if="audioUrl" class="space-y-2 border-t border-border-subtle pt-2.5">
                  <!-- 原声 vs 合成 并排对比（2026-11-22 用户建议）：判断"像不像"
                       必须回听参考本身，光凭记忆对比不可靠 -->
                  <div class="space-y-1">
                    <div class="flex items-center justify-between gap-2">
                      <span class="text-2xs font-medium text-foreground">原声参考（对比基准）</span>
                      <Button
                        v-if="!refAudioUrl"
                        size="sm"
                        variant="outline"
                        :disabled="refAudioLoading"
                        @click="loadRefAudio"
                      >
                        <Play class="size-3" :class="refAudioLoading && 'animate-pulse'" />
                        {{ refAudioLoading ? "加载中…" : "加载原声" }}
                      </Button>
                    </div>
                    <audio
                      v-if="refAudioUrl"
                      ref="refAudioEl"
                      :src="refAudioUrl"
                      controls
                      class="w-full"
                      @play="onRefPlay"
                    />
                  </div>
                  <div class="space-y-1">
                    <div class="text-2xs text-muted-foreground">合成试听</div>
                    <audio
                      ref="synthAudioEl"
                      :src="audioUrl"
                      controls
                      class="w-full"
                      @play="onSynthPlay"
                    />
                  </div>
                  <div class="flex items-center gap-2">
                    <Button
                      size="sm"
                      :variant="previewAccepted ? 'primary' : 'outline'"
                      @click="previewAccepted = true"
                    >
                      <Check class="size-3.5" /> {{ previewAccepted ? "已确认满意" : "满意，继续" }}
                    </Button>
                    <Button size="sm" variant="text" @click="step = 0">
                      <ArrowLeft class="size-3.5" /> 回去调整素材
                    </Button>
                  </div>
                </div>
              </div>
            </Card>

            <!-- GSV / Breeze：试听链路尚未接入，如实说明（不渲染必报错的按钮） -->
            <Card v-else class="p-4">
              <div class="flex items-start gap-2.5">
                <Info class="mt-0.5 size-4 shrink-0 text-faint-foreground" />
                <div class="min-w-0 flex-1 space-y-1.5">
                  <div class="text-xs font-medium text-foreground">
                    {{ meta?.name }} 的本地试听链路接入中
                  </div>
                  <p class="text-2xs text-muted-foreground">
                    试听要真的"合成出声音"，需要该模型的本地推理服务；接入后这一步会自动可用。
                    <strong class="text-foreground">跳过试听不影响导出离线包</strong> ——
                    导出步骤会用真实的服务可用性检测说话。
                  </p>
                  <Button size="sm" variant="text" @click="step = 2">
                    跳过试听，直接继续 <ArrowRight class="size-3.5" />
                  </Button>
                </div>
              </div>
            </Card>
          </template>

          <!-- ══════ Step 3 · 命名与头像 ══════ -->
          <template v-else-if="step === 2">
            <p class="text-sm text-muted-foreground">
              给这个音色起个名字 —— 它会出现在手机的发音人列表里。
            </p>

            <Card class="space-y-3.5 p-4">
              <div class="space-y-1.5">
                <label class="text-xs font-medium text-foreground">
                  名称 <span class="text-destructive">*</span>
                </label>
                <input
                  v-model="voiceName"
                  type="text"
                  maxlength="24"
                  placeholder="例如：小明的声音"
                  class="w-full rounded-[var(--radius-control)] border border-border bg-card px-2 py-1.5 text-sm text-foreground placeholder:text-faint-foreground focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
                />
              </div>

              <div class="space-y-1.5">
                <label class="text-xs font-medium text-foreground">标识代号</label>
                <input
                  v-model="voiceCode"
                  type="text"
                  placeholder="xiaoming"
                  :class="
                    cn(
                      'w-full rounded-[var(--radius-control)] border bg-card px-2 py-1.5 font-mono text-sm text-foreground placeholder:text-faint-foreground focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring',
                      codeValid ? 'border-border' : 'border-destructive',
                    )
                  "
                />
                <p :class="cn('text-2xs', codeValid ? 'text-faint-foreground' : 'text-destructive')">
                  {{
                    codeValid
                      ? "仅字母、数字、下划线；同时用作模型目录名，重名会覆盖"
                      : "只能包含字母、数字、下划线"
                  }}
                </p>
              </div>

              <div class="space-y-1.5">
                <label class="text-xs font-medium text-foreground">描述（可选）</label>
                <input
                  v-model="voiceDesc"
                  type="text"
                  maxlength="60"
                  :placeholder="platform === 'breeze' ? voicePrompt || '例如：给家人的睡前故事专用' : '例如：给家人的睡前故事专用'"
                  class="w-full rounded-[var(--radius-control)] border border-border bg-card px-2 py-1.5 text-sm text-foreground placeholder:text-faint-foreground focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
                />
              </div>

              <div class="space-y-1.5">
                <label class="text-xs font-medium text-foreground">
                  性别 <span class="text-faint-foreground">（仅影响手机里的排序图标）</span>
                </label>
                <div class="flex items-center gap-3">
                  <label class="flex cursor-pointer items-center gap-1.5 text-sm text-foreground">
                    <input v-model="voiceGender" type="radio" :value="0" class="accent-primary" />
                    女
                  </label>
                  <label class="flex cursor-pointer items-center gap-1.5 text-sm text-foreground">
                    <input v-model="voiceGender" type="radio" :value="1" class="accent-primary" />
                    男
                  </label>
                </div>
              </div>

                <div class="space-y-1.5">
                <label class="text-xs font-medium text-foreground">头像（可选）</label>
                <div class="flex items-center gap-2">
                  <Button size="sm" variant="outline" :disabled="pickingAvatar" @click="pickAvatar">
                    <FolderOpen class="size-3.5" /> {{ pickingAvatar ? "等待选择…" : "选择图片" }}
                  </Button>
                  <span class="min-w-0 flex-1 truncate text-2xs text-faint-foreground">
                    {{ avatarPath || "未选择（沿用默认头像）" }}
                  </span>
                  <Button
                    v-if="avatarPath"
                    variant="text"
                    size="icon"
                    title="清除"
                    @click="avatarPath = ''"
                  >
                    <X class="size-3.5" />
                  </Button>
                </div>
                <div class="flex items-center gap-1.5">
                  <span class="text-2xs text-faint-foreground">或用 emoji：</span>
                  <button
                    v-for="e in ['🎤', '😊', '🐱', '🌟', '🎧']"
                    :key="e"
                    :class="
                      cn(
                        'size-7 rounded-[var(--radius-control)] border text-sm transi-feedback',
                        avatarEmoji === e
                          ? 'border-primary bg-primary-soft'
                          : 'border-border hover:border-border-hover',
                      )
                    "
                    @click="
                      avatarEmoji = e;
                      avatarPath = '';
                    "
                  >
                    {{ e }}
                  </button>
                </div>
              </div>
            </Card>
          </template>

          <!-- ══════ Step 4 · 导出离线包（三大模型转译）══════ -->
          <template v-else-if="step === 3">
            <p class="text-sm text-muted-foreground">
              用 {{ meta?.name }} 克隆音色并**转译**成手机能直接导入的离线包：
              模型按语料合成带转写的语料 → 微调进离线 VITS 底模 → 打包 zip。
            </p>

            <!-- 引擎代号：已静态实证，保留覆盖入口 -->
            <div
              class="flex items-start gap-2.5 rounded-[var(--radius-card)] border border-border bg-muted/40 px-3.5 py-3"
            >
              <AlertTriangle class="mt-0.5 size-4 shrink-0 text-muted-foreground" />
              <div class="min-w-0 flex-1 space-y-2">
                <div class="text-xs font-medium text-foreground">
                  引擎代号：sherpa（已静态实证，可按需覆盖）
                </div>
                <p class="text-2xs text-muted-foreground">
                  它是 config.yaml 的顶层键，已通过 IDA 反编译 + Unicorn 模拟
                  <code>initCodeMap</code> 还原出 MultiTTS 1.8.3 的全部 36 个代号，
                  sherpa-onnx 引擎对应 <code>sherpa</code>（工厂 case 21）。
                  若换用其它版本/分支的 MultiTTS，可在此覆盖。
                </p>
                <input
                  v-model="engineCode"
                  type="text"
                  placeholder="sherpa"
                  class="w-full max-w-xs rounded-[var(--radius-control)] border border-warning-line bg-card px-2 py-1.5 font-mono text-sm text-foreground focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
                  @input="engineCodeTouched = true"
                />
              </div>
            </div>

            <!-- ① 克隆与转译 -->
            <Card class="space-y-3 p-4">
              <div class="flex items-center justify-between gap-2">
                <div class="text-sm font-semibold text-foreground">① 克隆音色并转译为模型</div>
                <Badge :variant="engineReady ? (finetuneDegraded ? 'warning' : 'success') : 'warning'">
                  {{ engineReady ? (finetuneDegraded ? "底模缺训练权重" : "转译底模就绪") : "底模待检查" }}
                </Badge>
              </div>

              <!-- 前置条件清单（全部真实检测，缺什么亮什么） -->
              <div
                class="space-y-1 rounded-[var(--radius-control)] border border-border bg-surface-secondary px-3 py-2"
              >
                <div class="text-2xs font-medium text-muted-foreground">转译前置条件</div>
                <div class="flex flex-wrap gap-x-4 gap-y-1">
                  <span class="flex items-center gap-1 text-2xs">
                    <component
                      :is="engineReady ? CheckCircle2 : XCircle"
                      :class="cn('size-3 shrink-0', engineReady ? 'text-success' : 'text-warning')"
                    />
                    <span :class="engineReady ? 'text-success' : 'text-muted-foreground'">
                      离线包底模：{{ baseModelName
                      }}<template v-if="baseModelInfo">
                        · {{ baseModelInfo.sampleRate }} Hz · 有效说话人
                        {{ baseModelInfo.trainedSpeakers }}</template
                      >
                    </span>
                  </span>
                  <span
                    v-if="finetuneDegraded"
                    class="flex items-center gap-1 text-2xs"
                  >
                    <Info class="size-3 shrink-0 text-warning" />
                    <span class="text-warning">
                      当前底座不含训练权重：微调路线不可用（melo 需 checkpoint.pth，
                      vendor 需 G_*.pth）。请在引擎中心下载训练权重或换带权重的底模；
                      声纹适配只会产出底模本人，不能替代克隆。
                    </span>
                  </span>
                  <span class="flex items-center gap-1 text-2xs">
                    <component
                      :is="(ownSource?.available ?? false) ? CheckCircle2 : XCircle"
                      :class="
                        cn('size-3 shrink-0', ownSource?.available ? 'text-success' : 'text-warning')
                      "
                    />
                    <span :class="ownSource?.available ? 'text-success' : 'text-muted-foreground'">
                      {{ meta?.name }} 可用（服务/权重/运行时）
                    </span>
                  </span>
                  <span class="flex items-center gap-1 text-2xs">
                    <component
                      :is="refAudio ? CheckCircle2 : XCircle"
                      :class="cn('size-3 shrink-0', refAudio ? 'text-success' : 'text-warning')"
                    />
                    <span :class="refAudio ? 'text-success' : 'text-muted-foreground'">
                      参考音频已选择
                    </span>
                  </span>
                </div>
                <p v-if="ownSource && !ownSource.available" class="text-2xs text-warning">
                  {{ ownSource.reason }}
                  <span v-if="typeof ownSource.details?.fix === 'string'" class="block">
                    建议：{{ ownSource.details.fix }}
                  </span>
                </p>
              </div>

              <!-- 转译档位 -->
              <div class="space-y-1.5 border-t border-border-subtle pt-2.5">
                <div class="text-2xs font-medium text-muted-foreground">转译档位</div>
                <div class="flex flex-wrap gap-1.5">
                  <button
                    v-for="(t, key) in TIERS"
                    :key="key"
                    type="button"
                    :disabled="building"
                    :class="cn('rounded-[var(--radius-control)] border px-2.5 py-1.5 text-2xs',
                      buildTier === key ? 'border-primary bg-primary/10 text-primary' : 'border-border text-muted-foreground')"
                    @click="buildTier = key as BuildTier"
                  >
                    {{ t.hint[hasNvidiaGpu ? "gpu" : "cpu"].split(" · ")[0] }}
                  </button>
                </div>
                <p class="text-2xs text-faint-foreground">
                  {{ TIERS[buildTier].hint[hasNvidiaGpu ? "gpu" : "cpu"] }} ——
                  微调轮数与语料量共同决定音色贴合度（本档 {{ TIERS[buildTier].corpusSize }}
                  句语料）；语料由 {{ meta?.name }} 按内置语料文本合成。
                </p>
              </div>

              <!-- 交付体积/音质（2026-12-12 Phase 0）：默认 fp32；int8 需过噪声底质量门。 -->
              <div
                class="flex items-center justify-between gap-3 border-t border-border-subtle pt-2.5"
              >
                <div class="space-y-0.5">
                  <div class="text-xs text-foreground">体积优先（int8 交付）</div>
                  <div class="text-2xs text-muted-foreground">
                    默认关闭 = fp32（约 157 MB，噪声底更好）。开启后约 39 MB；
                    int8 会先过噪声底质量门，不达标自动回退 fp32。
                  </div>
                </div>
                <button
                  role="switch"
                  :aria-checked="quantize"
                  :disabled="building"
                  class="relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border border-border-strong transi-feedback focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring disabled:opacity-50"
                  :class="quantize ? 'bg-primary' : 'bg-muted'"
                  @click="quantize = !quantize"
                >
                  <span
                    class="inline-block size-3.5 rounded-full bg-card shadow-sm transition-transform duration-150"
                    :class="quantize ? 'translate-x-[18px]' : 'translate-x-[2px]'"
                  />
                </button>
              </div>

              <!-- 真声入训：参考音频切片经本地 ASR 转写后混进微调集。
                   语料是三大模型的"仿音"，参考音频是唯一真声 —— 2026-11-08 新增。
                   ASR 模型未下载时后端自动跳过，绝不阻断转译。 -->
              <div
                class="flex items-center justify-between gap-3 border-t border-border-subtle pt-2.5"
              >
                <div class="space-y-0.5">
                  <div class="text-xs text-foreground">参考音频也用于训练（真声入训）</div>
                  <div class="text-2xs text-muted-foreground">
                    试听的效果来自克隆模型，离线包则要重新学一遍音色 ——
                    把你的参考音频经本地 ASR 转写后混进训练集，转译结果更贴试听。
                    需在引擎中心下载「语音识别（ASR）」，未就绪时自动跳过。
                  </div>
                </div>
                <button
                  role="switch"
                  :aria-checked="useReference"
                  :disabled="building"
                  class="relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border border-border-strong transi-feedback focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring disabled:opacity-50"
                  :class="useReference ? 'bg-primary' : 'bg-muted'"
                  @click="useReference = !useReference"
                >
                  <span
                    class="inline-block size-3.5 rounded-full bg-card shadow-sm transition-transform duration-150"
                    :class="useReference ? 'translate-x-[18px]' : 'translate-x-[2px]'"
                  />
                </button>
              </div>

              <!-- 素材策略（2026-12-11）：真声是唯一身份来源，TTS 只补覆盖。
                   real_first：真声有效时长 ≥3 分钟时只用真声；不足时 TTS 补齐。 -->
              <div
                class="flex items-center justify-between gap-3 border-t border-border-subtle pt-2.5"
              >
                <div class="space-y-0.5">
                  <div class="text-xs text-foreground">素材策略</div>
                  <!-- P1 复审：说明随所选策略联动 —— 旧版恒显 real_first 的说明，
                       选「纯真声」时用户看不到该模式的代价（语料少、可懂度门禁
                       可能不过），uuu 实测 123s 纯真声构建 15 分钟后崩在回验。 -->
                  <div class="text-2xs text-muted-foreground">
                    {{ SOURCE_MODE_HINTS[sourceMode] }}
                  </div>
                </div>
                <select
                  v-model="sourceMode"
                  :disabled="building"
                  class="h-8 shrink-0 rounded-md border border-border-strong bg-card px-2 text-xs text-foreground disabled:opacity-50"
                >
                  <option value="auto">自动（TTS + 真声混训）</option>
                  <option value="real_first">真声优先</option>
                  <option value="real_only">纯真声</option>
                  <option value="tts_first">TTS 为主</option>
                </select>
              </div>

              <div v-if="building" class="space-y-1.5">
                <!-- 主条 = 全程加权总百分比（引擎按阶段权重折算，单调递增，
                     语料 100% 后微调不会再"从 0 重来"） -->
                <Progress :model-value="buildPercent" status="running" />
                <!-- 细条 = 当前阶段内部进度（让"这一步走到哪了"也可见） -->
                <Progress
                  v-if="buildStageTotal > 0"
                  :model-value="buildStagePercent"
                  status="running"
                  class="h-1 opacity-70"
                />
                <div class="flex items-center justify-between gap-2 text-2xs text-faint-foreground">
                  <span class="truncate">
                    {{
                      buildStageTotal > 0
                        ? `阶段 ${buildStageIndex}/${buildStageTotal} · ${buildStage} · ${buildMessage || "进行中…"}`
                        : `${buildStage} · ${buildMessage || "准备中…"}`
                    }}
                  </span>
                  <span class="tnum shrink-0">
                    已用时 {{ buildElapsedText }} · {{ buildPercent.toFixed(0) }}%
                  </span>
                </div>
              </div>
              <!-- 结束后保留实际耗时（1~2 小时的任务，"花了多久"是结果信息） -->
              <p v-else-if="buildFinalText" class="text-2xs text-muted-foreground">
                {{ buildFinalText }}
              </p>

              <!-- 构建失败：错误信息 + 日志入口（P1 复审）。
                   长任务失败只给一行红字，用户不知道「为什么」与「接下来看哪」——
                   完整证据在「构建日志」页，这里给出直达入口与常见原因提示。 -->
              <div
                v-if="buildError"
                class="space-y-1.5 rounded-[var(--radius-control)] border border-destructive/40 bg-destructive/5 px-3 py-2.5"
              >
                <p class="text-2xs text-destructive">{{ buildError }}</p>
                <div class="flex flex-wrap items-center gap-x-3 gap-y-1 text-2xs text-muted-foreground">
                  <button
                    type="button"
                    class="inline-flex items-center gap-1 underline hover:text-foreground"
                    @click="router.push('/logs')"
                  >
                    查看完整构建日志
                  </button>
                  <span>常见原因：参考音频是唱歌/配乐（人声占比低）、有效人声不足 3 分钟、或语料转写质量差。</span>
                </div>
                <div class="text-2xs text-muted-foreground">
                  若日志显示「可懂度回验未通过」，试听文件已保留在工作目录
                  preview-*.wav —— 可先试听判断是否真的不可用，再决定重试或换素材。
                </div>
              </div>

              <div
                v-if="buildResult"
                class="space-y-1.5 rounded-[var(--radius-control)] border px-3 py-2.5"
                :class="
                  !buildQualityOk
                    ? 'border-warning-line bg-warning-soft'
                    : 'border-success-line bg-success-soft'
                "
              >
                <div
                  class="flex items-center gap-1.5 text-xs font-medium"
                  :class="!buildQualityOk ? 'text-warning' : 'text-success'"
                >
                  <component
                    :is="!buildQualityOk ? AlertTriangle : CheckCircle2"
                    class="size-3.5"
                  />
                  {{ !buildQualityOk
                    ? "模型已转译，但质量门禁未通过"
                    : "音色已转译进离线模型并通过质量门禁" }}
                </div>

                <div
                  v-if="buildResult.verdict"
                  class="text-2xs"
                  :class="!buildQualityOk ? 'font-medium text-warning' : 'text-success'"
                >
                  门禁：{{ buildResult.verdict }}
                </div>

                <div class="text-2xs text-muted-foreground">
                  说话人 sid={{ buildResult.speaker_id }} / 共 {{ buildResult.n_speakers }} 个 ·
                  {{ buildResult.sample_rate }} Hz · 耗时 {{ buildResult.seconds.toFixed(0) }}s
                </div>
                <div class="text-2xs text-faint-foreground">
                  说话人位说明：底模有效说话人 {{ baseTrainedSpeakers }} 位
                  （{{ baseModelName }}）；你的音色是微调追加的
                  sid={{ buildResult.speaker_id }}。
                  <template v-if="buildResult.n_speakers - baseTrainedSpeakers > 1">
                    其余
                    {{ buildResult.n_speakers - baseTrainedSpeakers - 1 }}
                    行为预留未训练行（发声为静音/噪声，端侧不会使用）。
                  </template>
                </div>

                <!-- 音区诊断：解释"为什么还不够像" -->
                <div v-if="buildResult.pitch" class="space-y-0.5 text-2xs text-muted-foreground">
                  <div>
                    音区：参考 {{ buildResult.pitch.reference_f0 }}Hz ／ 转译后
                    {{ buildResult.pitch.model_best_f0 }}Hz ／ 底模范围
                    {{ buildResult.pitch.model_range[0] }}–{{ buildResult.pitch.model_range[1] }}Hz
                    <span
                      v-if="!buildResult.pitch.reachable"
                      class="font-medium text-warning"
                    >（差 {{ buildResult.pitch.gap_semitones }} 个半音）</span>
                  </div>
                </div>

                <div class="break-all font-mono text-2xs text-faint-foreground">
                  {{ buildResult.model_dir }}
                </div>
                <Button
                  v-if="buildResult.preview_wav"
                  size="sm"
                  variant="text"
                  :disabled="previewLoading"
                  @click="playBuildPreview"
                >
                  <Play class="size-3.5" /> 试听转译后的音色
                </Button>
              </div>

              <div class="flex items-center gap-2">
                <Button size="sm" :disabled="building || !exportReady" @click="startBuild">
                  <RefreshCw :class="cn('size-3.5', building && 'animate-spin')" />
                  {{ building ? "转译中…" : buildResult ? "重新转译" : "开始克隆转译" }}
                </Button>
                <Button v-if="building" size="sm" variant="outline" @click="cancelBuild">
                  <X class="size-3.5" /> 取消
                </Button>
                <Button size="sm" variant="text" @click="loadVoiceEngine">
                  <RefreshCw class="size-3.5" /> 刷新环境
                </Button>
                <Button
                  v-if="buildResult && !buildQualityOk && buildTier !== 'quality'"
                  size="sm"
                  variant="outline"
                  :disabled="building"
                  title="轮数 40：用更充分的训练对齐音区与相似度"
                  @click="buildTier = 'quality'; startBuild()"
                >
                  <RefreshCw class="size-3.5" /> 用高质量档重转（40 轮）
                </Button>
              </div>
            </Card>

            <!-- ② 模型目录与预检 -->
            <Card class="space-y-3 p-4">
              <div class="flex items-center justify-between gap-2">
                <div class="text-sm font-semibold text-foreground">② 模型目录与预检</div>
                <button
                  type="button"
                  class="text-2xs text-muted-foreground underline"
                  @click="showManualDir = !showManualDir"
                >
                  {{ showManualDir ? "收起高级选项" : "手动指定模型目录" }}
                </button>
              </div>
              <p class="break-all text-2xs text-faint-foreground">
                {{ modelDir || "尚未转译（点上方「开始克隆转译」）" }}
              </p>
              <div v-if="showManualDir" class="flex items-center gap-2">
                <Button size="sm" variant="outline" @click="pickModelDir">
                  <FolderOpen class="size-3.5" /> 选择已有模型目录
                </Button>
              </div>
              <div class="flex items-center gap-2">
                <Button size="sm" variant="text" :disabled="!modelDir || checking" @click="runPrecheck">
                  <RefreshCw :class="cn('size-3.5', checking && 'animate-spin')" /> 重新检查
                </Button>
              </div>

              <!-- 预检报告：如实展示每一项 -->
              <div v-if="precheck" class="space-y-1.5 border-t border-border-subtle pt-2.5">
                <div class="text-2xs font-medium text-muted-foreground">
                  打包前检查（{{ precheck.ok ? "通过" : "有问题" }}）
                </div>
                <div v-for="item in precheck.items" :key="item.id" class="flex items-start gap-1.5">
                  <component
                    :is="checkIcon(item)"
                    :class="cn('mt-0.5 size-3 shrink-0', checkClass(item))"
                  />
                  <span
                    class="text-2xs"
                    :class="
                      item.passed
                        ? 'text-muted-foreground'
                        : item.severity === 'error'
                          ? 'text-destructive'
                          : 'text-warning'
                    "
                  >
                    {{ item.message }}
                  </span>
                </div>
              </div>
            </Card>

            <!-- ③ 打包 -->
            <Card class="space-y-3 p-4">
              <div class="text-sm font-semibold text-foreground">③ 生成离线包</div>
              <div
                v-if="!packing && !packOutPath"
                class="text-2xs text-muted-foreground"
              >
                一键完成「克隆 → 转译 → config.yaml / engines.yaml →
                <span class="font-mono">{{ voiceName || "音色名" }}.zip</span>」；
                已经转译过模型时可直接打包。
              </div>
              <p class="text-2xs text-warning">
                注意：包内 engines.yaml 会整体替换手机端引擎表（逆向实证 K6.d.i：DELETE ALL + INSERT）。
                导入后仅保留 sherpa 引擎入口，请确认后再导入。
              </p>

              <div v-if="packing" class="space-y-1.5">
                <Progress :model-value="packPercent" status="running" />
                <div class="flex items-center justify-between text-2xs text-faint-foreground">
                  <span class="truncate">{{ packStage }} · {{ packCurrent }}</span>
                  <span class="tnum shrink-0">{{ packPercent.toFixed(0) }}%</span>
                </div>
              </div>

              <p v-if="packError" class="text-2xs text-destructive">{{ packError }}</p>
              <p v-if="buildResult && !buildQualityOk" class="text-2xs text-warning">
                质量门禁未通过：已禁用导出。请重新转译、增加参考音频时长/质量，
                或到「构建日志」查看相似度 / 谱形 / 噪声底的具体指标。
              </p>

              <!-- 产出 -->
              <div
                v-if="packOutPath"
                class="space-y-1.5 rounded-[var(--radius-control)] border border-success-line bg-success-soft px-3 py-2.5"
              >
                <div class="flex items-center gap-1.5 text-xs font-medium text-success">
                  <CheckCircle2 class="size-3.5" /> 语音包已生成并通过结构校验
                </div>
                <div class="break-all font-mono text-2xs text-muted-foreground">
                  {{ packOutPath }}
                </div>
                <Button size="sm" variant="outline" @click="copyPath">复制路径</Button>
              </div>

              <div class="flex items-center gap-2">
                <Button
                  size="sm"
                  :disabled="!packReady || building || packing"
                  @click="generatePackage"
                >
                  <Package class="size-3.5" />
                  {{ packing ? "打包中…" : building ? "转译模型中…" : "一键生成离线包" }}
                </Button>
                <Button
                  v-if="buildResult && !packing"
                  size="sm"
                  variant="text"
                  :disabled="!packReady"
                  @click="startPack"
                >
                  仅重新打包
                </Button>
                <Button v-if="packing" size="sm" variant="outline" @click="cancelPack">
                  <X class="size-3.5" /> 取消
                </Button>
              </div>
            </Card>

            <!-- 手机端三步（与包内 README.txt 内容一致） -->
            <Card class="space-y-3 p-4">
              <div class="text-sm font-semibold text-foreground">手机上的最后三步</div>
              <ol class="space-y-2.5">
                <li class="flex items-start gap-2.5">
                  <span
                    class="flex size-5 shrink-0 items-center justify-center rounded-full bg-primary text-2xs font-semibold text-primary-foreground"
                    >1</span
                  >
                  <div class="text-xs text-muted-foreground">
                    把 zip 传到手机（微信/数据线/U盘都行），然后打开
                    <span class="font-medium text-foreground">MultiTTS → 右上角 ⋮ → 导入数据</span>
                    ，选择这个 zip（<span class="text-foreground">不要解压</span>）。
                  </div>
                </li>
                <li class="flex items-start gap-2.5">
                  <span
                    class="flex size-5 shrink-0 items-center justify-center rounded-full bg-primary text-2xs font-semibold text-primary-foreground"
                    >2</span
                  >
                  <div class="text-xs text-muted-foreground">等提示「新增发音人」。</div>
                </li>
                <li class="flex items-start gap-2.5">
                  <span
                    class="flex size-5 shrink-0 items-center justify-center rounded-full bg-primary text-2xs font-semibold text-primary-foreground"
                    >3</span
                  >
                  <div class="text-xs text-muted-foreground">
                    打开听书 App → 朗读引擎选
                    <span class="font-medium text-foreground">MultiTTS</span> → 发音人选
                    <span class="font-medium text-foreground">{{ voiceName || "你的音色" }}</span
                    >。
                  </div>
                </li>
              </ol>
              <p class="border-t border-border-subtle pt-2.5 text-2xs text-faint-foreground">
                同样的三步图文已随包附在 <span class="font-mono">README.txt</span> 里，手机上随时可查。
              </p>
            </Card>
          </template>
        </div>
      </Transition>
    </main>

    <!-- 吸底操作栏（主按钮唯一） -->
    <footer class="border-t border-border bg-background">
      <div class="mx-auto flex max-w-3xl items-center justify-between px-6 py-2.5">
        <Button variant="outline" :disabled="isFirst" @click="step--">
          <ArrowLeft class="size-4" /> 上一步
        </Button>
        <span v-if="step === 0" class="text-2xs text-faint-foreground">
          {{ canGoNext ? "可以继续" : "请先上传一段音频" }}
        </span>
        <span v-else-if="step === 2" class="text-2xs text-faint-foreground">
          {{ step3Ready ? "可以继续" : "请填写名称" }}
        </span>
        <span v-else-if="step === 1 && !previewSupported" class="text-2xs text-faint-foreground">
          试听链路接入中，可直接继续
        </span>
        <Button :disabled="!canGoNext" @click="next">
          {{ isLast ? "完成" : "继续" }}
        </Button>
      </div>
    </footer>
  </div>
</template>

<style scoped>
/* 步骤切换：仅 140ms 透明度（v1.1 §5.2 删除位移） */
.step-enter-active,
.step-leave-active {
  transition: opacity 140ms cubic-bezier(0.2, 0, 0, 1);
}
.step-enter-from,
.step-leave-to {
  opacity: 0;
}
</style>
