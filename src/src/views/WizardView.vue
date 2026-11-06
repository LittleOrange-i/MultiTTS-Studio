<script setup lang="ts">

/**
 * 组件名必须与路由 `name` 一致 —— `App.vue` 的 `<KeepAlive :include>` 按
 * **组件名**匹配，而本项目路由用懒加载（`() => import(...)`），
 * 组件名由文件名推导、打包后可能被压缩，不可靠。显式声明最稳。
 *
 * 该页在路由表里声明了 `meta.keepAlive`，故会被缓存：切走再回来**恢复现场**。
 */
defineOptions({ name: "wizard" });

import { computed, onMounted, onUnmounted, ref, watch } from "vue";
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
  Smartphone,
  Upload,
  X,
  XCircle,
} from "lucide-vue-next";
import { PLATFORMS, useAppStore, type Platform } from "@/stores/app";
import {
  cancelOfflinePack,
  fetchDataFileBytes,
  fetchSherpaEngineCode,
  formatBytes,
  importOfflinePackage,
  isTauri,
  packOfflinePackage,
  synthesizeTts,
  validateOfflinePackage,
  type CheckItem,
  type ImportReport,
  type ValidationReport,
} from "@/api";
import {
  AUDIO_EXTENSIONS,
  IMAGE_EXTENSIONS,
  PACKAGE_EXTENSIONS,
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

/** §4.2 向导页（四平台共用壳，适配器驱动）· v1.2 §5.2
 * 吸顶步骤条 z-20 + 内容区滚动 + 吸底操作栏。
 *
 * v4.7：**离线包五步全部接入真实能力**（此前 Step 2–5 是占位说明）。
 * 对照《离线语音包制作指导-全流程可视化方案》§2 的五步规格：
 *   ① 上传素材（已有）
 *   ② 试听验收 → 真实本地合成（复用引擎环境）
 *   ③ 命名与头像 → 落盘为音色资产（voices.json）
 *   ④ 生成离线包 → 真实组包（config.yaml + 模型目录 + zip，带字节进度）
 *   ⑤ 传到手机 → 导出 zip + 三步图文说明（附在包内 README.txt）
 *
 * 「诚实原则」的落点：引擎代号（config.yaml 顶层键）受 MultiTTS 侧混淆保护，
 * 是**尚未经真机确认**的参数值 —— UI 明确标注「待确认」并允许用户覆盖，
 * 绝不伪造一个看起来像的确定值（详见 Rust `packager` 模块注释）。
 */
const route = useRoute();
const router = useRouter();
const store = useAppStore();

const platform = computed(() => route.params.platform as Platform);
const meta = computed(() => PLATFORMS.find((p) => p.id === platform.value));

/**
 * 该平台的模型是否已就绪：`installed` 自 v4.6 起语义即"有可用资产"
 * （引擎代码目录存在 或 权重已下载），故只需判它一个。
 */
const modelReady = computed(() => !!store.engineOf(platform.value)?.installed);

/** 不能上传时的人话原因（诚实告知，不静默禁用） */
const blockedReason = computed(() => {
  if (modelReady.value) return "";
  if (store.enginesState === "ready") {
    return `${meta.value?.name ?? "该平台"}的引擎与模型权重都还没安装，先在「设置 → 引擎中心」下载后再回来上传素材。`;
  }
  if (store.enginesState === "unavailable") {
    return "未能检测到本机引擎状态（在浏览器中预览属正常现象）—— 请通过桌面应用操作。";
  }
  return "正在检测引擎状态…";
});

/** 向导步骤元数据（各平台差异化） */
const wizards: Record<string, { steps: string[]; uploadHint: string }> = {
  offline: {
    steps: ["上传素材", "试听预览", "命名与头像", "生成离线包", "传到手机"],
    uploadHint: "拖入音频/视频文件 —— 10 条 2~20 秒的干净人声就够了",
  },
  gsv: {
    steps: ["上传素材", "清洗校对", "训练设置", "训练与试听", "验收导出"],
    uploadHint: "追求最像：建议 3~10 分钟的干净人声素材",
  },
  index: {
    steps: ["上传参考音频", "试听调节", "保存音色"],
    uploadHint: "3~10 秒的参考音频即可开始零样本合成",
  },
  breeze: {
    steps: ["描述声音", "试听调节", "保存音色"],
    uploadHint: "无需任何录音 —— 用一句话描述你想要的声音",
  },
};

const wiz = computed(() => wizards[platform.value] ?? wizards.offline);
const step = ref(0);

/**
 * 换平台时**完整重置**向导状态（v4.10）。
 *
 * ## 为什么不能只重置 `step`
 *
 * 此前只有 `step.value = 0`。页面被 `<KeepAlive>` 缓存后，
 * 同一组件实例会**跨平台复用**（`<component :key="route.name">` 的 key 相同），
 * 于是换平台时会出现"步骤回到第 1 步，但上次填的名称/上传的素材还在"的错乱 ——
 * 上一个平台的数据泄漏到下一个平台，属真实的数据串台。
 *
 * ## 为什么换平台必须清空
 *
 * 各平台是**独立的产线**（离线包走 VITS，GSV/Index/Breeze 各有各的流程），
 * 素材与音色档案并不通用。清空是正确语义，不是"丢功能"。
 *
 * ## ⚠️ 只在"真的换了平台"时重置（实测踩到的坑）
 *
 * 最初写成 `watch(platform, resetWizardState)` —— **错的**。
 * 离开向导时 `route.params.platform` 变为 `undefined`（当前路由已不是向导），
 * 回来时又变回 `"offline"` → watch 触发 → **把刚保住的状态又清掉了**。
 * 现象很迷惑：实例没销毁（KeepAlive 生效），但 `step` 归零。
 *
 * 现改为**只在两个平台之间切换时**重置：用独立变量记住上次的平台，
 * 且忽略 `undefined`/空值（那是"离开向导"，不是"换平台"）。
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
  // 试听相关
  refAudio.value = "";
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
  // 打包相关
  modelDir.value = "";
  precheck.value = null;
  checking.value = false;
  packing.value = false;
  packPercent.value = 0;
  packStage.value = "";
  packCurrent.value = "";
  packError.value = "";
  packOutPath.value = "";
  // 导入相关
  importing.value = false;
  importReport.value = null;
  // 引擎代号回到默认候选值（换平台后应重新按平台取）
  engineCodeTouched.value = false;
  void loadEngineCode();
}

/** 释放试听音频的 Blob URL（避免泄漏；重置与卸载都要调） */
function revokeAudioUrl() {
  if (audioUrl.value) {
    URL.revokeObjectURL(audioUrl.value);
    audioUrl.value = "";
  }
}

const isFirst = computed(() => step.value === 0);
const isLast = computed(() => step.value === wiz.value.steps.length - 1);
/** 离线包专线（其余平台仍为部分实现，UI 按平台差异化） */
const isOffline = computed(() => platform.value === "offline");

// ══════════ Step 1 · 上传素材 ══════════
//
// ## v4.8 修正：上传即落盘，切步不丢
//
// 此前把上传的文件存在组件局部的 `files` ref 里 —— 问题有两个：
// 1. **切一步就没了**（组件内 `step` 切换不会卸载，但用户报告的场景是
//    浏览器 File 对象拿不到路径，落库失败后看起来"消失"）；
// 2. **更根本**：HTML5 拖拽给的 `File` 没有本地绝对路径，
//    而"上传素材"的本质是把它复制进素材库（`import_material` 需要路径）。
//
// 现改为：**上传 → 真实复制进素材库（落盘） → 从 store.materials 读回来**。
// 于是 (a) 切步不丢、(b) 刷新页面不丢、(c) 素材库页也能看到这些文件。
const dragging = ref(false);

/** 正在上传的文件数（真实文件 IO，给个反馈；与 Step5 的「导入语音包」区分开） */
const uploadingCount = ref(0);

/**
 * 已选素材 —— **直接读素材库**（真实落盘的文件），而非组件局部状态。
 *
 * 这就是"切下一步就没了"的修复：数据源从组件内存换成**持久化的素材库**，
 * 无论切步、返回、刷新页面都还在。
 */
const addedMaterials = computed(() => store.materials);

/**
 * 把一批**绝对路径**导入素材库（真实复制落盘）。
 *
 * 所有上传入口（拖拽 / 选择 / 批量选择）都汇聚到这里，
 * 保证"落盘"这一步不会被某个入口漏掉 —— 这正是此前缺陷的教训。
 */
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
 * ## 为什么 DOM 上不再绑 `@dragover`/`@drop`
 *
 * Windows 上 Tauri 会撤销 WebView2 的 drop target（见 `onFileDrop` 注释），
 * 于是 `dragover` / `drop` **完全不触发** —— 之前留在模板上的那几个 DOM 处理器
 * 是**死代码**，高亮依赖它们就永远不亮（用户报告的"拖拽是禁用符号"）。
 * 现全部由原生事件驱动，与落盘同源，悬停高亮与放下行为必然一致。
 *
 * 注意 `enter`/`leave` 成对使用：拖拽过程中 `over` 会高频到达，
 * 只处理 `enter` 置亮、`leave` 熄灭即可，无需在 `over` 里重复置位。
 */
async function onNativeDrag(e: FileDropEvent) {
  switch (e.type) {
    case "enter":
    case "over":
      // 模型未就绪时不亮（与"暂不能上传"的提示一致，不误导用户）
      if (modelReady.value) dragging.value = true;
      break;
    case "leave":
      dragging.value = false;
      break;
    case "drop":
      dragging.value = false;
      await onNativeDrop(e.paths);
      break;
  }
}

/** 原生拖拽的放下：落盘导入（本函数是"拖拽上传"的终点） */
async function onNativeDrop(paths: string[]) {
  if (!modelReady.value) {
    // 明确告知为何被拒，而不是静默吞掉
    toast.error(blockedReason.value || "当前不可上传素材");
    return;
  }
  await importPaths(paths);
}

/** 点击选择：用原生对话框（同样拿得到真实路径，且支持多选） */
async function onPickNative() {
  if (!modelReady.value) return;
  const picked = await pickFiles(AUDIO_EXTENSIONS, "音频");
  await importPaths(picked);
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
  // 刷新**试听引擎**（IndexTTS）的环境状态：用户可能刚在设置页装完回来，
  // 不刷新就会一直显示旧状态。同时也刷离线包自己的（组包权重）。
  void store.loadEngineEnvOf(previewEngineId).catch(() => null);
  void store.loadEngineEnvOf("offline").catch(() => null);
});
onUnmounted(() => {
  unlistenDrop?.();
  // 释放试听音频的 Blob URL（避免内存泄漏）
  revokeAudioUrl();
});

// ══════════ Step 2 · 试听验收（真实本地合成）══════════
const refAudio = ref("");
const synthText = ref("大家好，这是用我的声音合成的试听样例。");
const synthesizing = ref(false);
const synthLogs = ref<string[]>([]);
const synthError = ref("");
const synthOutPath = ref("");
const audioUrl = ref("");

/** 视频类扩展名：不适合直接做参考音（需要先提音轨） */
const VIDEO_EXT = ["mp4", "mkv", "mov", "avi", "webm"];

/** 可选参考音频：优先本次上传的，其次素材库 */
const refOptions = computed(() =>
  // 素材库就是唯一数据源（上传即落盘），无需再拼"本次上传"那一路
  store.materials
    .filter((m) => !VIDEO_EXT.includes(m.format) && m.health !== "unreadable")
    .map((m) => ({ id: m.id, name: m.name, path: m.path })),
);

/**
 * **离线包自己的环境状态**（v4.11 修正）。
 *
 * ## 为什么不能读 `store.engineEnvStatus`
 *
 * 那个 ref 装的是 **IndexTTS** 的环境（`WIRED_ENGINE = "index"`）。
 * 离线包走 VITS 路线、有**自己的**权重目录（`models\offline`）与运行环境，
 * 两者是**完全独立的两套**。
 *
 * 此前陷阱：面板读 `engineEnvStatus` → 在"与 IndexTTS 互不依赖"的正上方
 * 显示了 IndexTTS 的体检单（`模型权重未就绪 · 权重目录 ...models\index-2.5`），
 * 用户当场指出"表里不一"。**同屏同时说了两件互相矛盾的事。**
 *
 * 现改为按引擎取（`store.envStatusOf("offline")`）：装的是谁就读谁。
 */
const offlineEnv = computed(() => store.envStatusOf("offline"));

/**
 * 离线包**权重**是否就绪。
 *
 * 判据优先级：
 * 1. 有环境状态 → 用它（`weights_ready`，与设置页同口径）；
 * 2. 没有（尚未加载/浏览器态）→ 回落到 `assets` 层的
 *    `inference_weights_ready`（同一事实的另一处真实检测，不会串台）。
 *
 * 都不撒谎：两者都是**真实检测**的结果，只是数据来源不同。
 */
const offlineWeightsReady = computed(() => {
  const e = store.engineOf("offline" as Platform);
  return offlineEnv.value?.weights_ready ?? e?.inference_weights_ready ?? false;
});

/** 离线包**权重目录**（真实路径，来自离线包自己的检测） */
const offlineWeightsDir = computed(() => {
  const fromEnv = offlineEnv.value?.weights_dir;
  if (fromEnv) return fromEnv;
  // 回落：从 assets 层的 weights_path 取（同样只针对 offline）
  return store.engineOf("offline" as Platform)?.weights_path ?? "";
});

/**
 * **试听**用的是哪个引擎（v4.11 修正了此前一个错误的说法）。
 *
 * ## 事实（读代码与文档得出，不是推测）
 *
 * 文档《离线语音包制作指导》§Step 2 写明：
 *
 * > 预览 = **零样本参考音频拼接方案**（后台用素材最佳一句做参考，快速合成 3 句）
 *
 * 而"零样本"能力在四家里只有 IndexTTS 有
 * （《三平台适配架构设计》§1.1：`IndexTTS：仅参考音频（零样本，无模型文件）`）。
 * VITS 恰恰**不能**零样本 —— 它是"一个音色一个模型"，必须先训练出 `G_latest.pth`
 * 才能合成；而训练（§3.2）尚未接入。
 *
 * ## 所以
 *
 * - **离线包组包**（Step 4）用 VITS/ONNX —— 与三引擎无关 ✅
 * - **试听**（Step 2）用 IndexTTS 的零样本 —— **确实要它** ✅
 *
 * 这两件事用的是**两套完全不同的东西**，此前被混为一谈：
 * 我上一轮甚至写下"试听与三引擎毫无关系"——那是**错的**，
 * 正确说法是"**组包**与三引擎无关，**试听**要靠 IndexTTS"。
 *
 * ## 为什么不能像组包那样绕开
 *
 * 组包能绕开，是因为它只做"打包文件"；试听要**真的合成出声音**，
 * 就必须有个能零样本发声的模型。当前已实现的只有 IndexTTS，
 * 故试听的前置条件 = IndexTTS 环境就绪。
 */
const previewEngineId = "index" as const;

/** 试听引擎（IndexTTS）的环境状态 —— 与离线包自己的环境分开管理 */
const previewEnv = computed(() => store.envStatusOf(previewEngineId));

/**
 * **试听**是否可用。
 *
 * 判据：试听引擎（IndexTTS）的运行环境就绪。
 * 未加载时回落到 `engineEnvStatus`（它装的正是 index 的环境，**这里用是对口的**）。
 */
const offlinePreviewReady = computed(
  () => (previewEnv.value ?? store.engineEnvStatus).ready,
);

const canSynth = computed(
  () =>
    offlinePreviewReady.value &&
    !!refAudio.value &&
    synthText.value.trim().length > 0 &&
    !synthesizing.value,
);

/**
 * 执行试听合成：真实子进程 → 读取产物字节 → Blob 播放（不做假进度）。
 *
 * ⚠️ 引擎用 `previewEngineId`（IndexTTS）而**不是** `platform.value`（"offline"）。
 *
 * 原因：离线包线自己**没有**合成规格（`ENV_SPECS` 无 `offline` 条目），
 * 试听靠的是 IndexTTS 的零样本能力（见 `offlinePreviewReady` 注释）。
 * 此前传 `platform.value` ⇒ 必报「offline 暂未配置运行环境，无法合成」，
 * 一个永远走不通的调用。
 */
async function runSynth() {
  synthesizing.value = true;
  synthError.value = "";
  synthLogs.value = [];
  synthOutPath.value = "";
  try {
    const res = await synthesizeTts(previewEngineId, refAudio.value, synthText.value, (e) => {
      if (e.kind === "log") {
        synthLogs.value.push(e.line);
        if (synthLogs.value.length > 200) synthLogs.value.shift();
      } else if (e.kind === "done") {
        synthOutPath.value = e.out_path;
      }
    });
    if (!res) throw new Error("合成未返回结果");
    synthOutPath.value = res.out_path;
    const bytes = await fetchDataFileBytes(res.out_path);
    const blob = new Blob([new Uint8Array(bytes)], { type: "audio/wav" });
    if (audioUrl.value) URL.revokeObjectURL(audioUrl.value);
    audioUrl.value = URL.createObjectURL(blob);
    toast.success(`试听合成完成，耗时 ${(res.elapsed_ms / 1000).toFixed(1)} 秒`);
  } catch (err) {
    synthError.value = err instanceof Error ? err.message : String(err);
  } finally {
    synthesizing.value = false;
  }
}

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

async function pickAvatar() {
  if (!isTauri()) {
    toast.error("仅在桌面应用中可选择本地图片");
    return;
  }
  const p = await pickFile(IMAGE_EXTENSIONS, "图片");
  if (!p) return;
  avatarPath.value = p;
  avatarEmoji.value = "";
}

/** 保存音色档案到音色库（真实落盘 voices.json） */
async function saveVoiceProfile() {
  await store.addVoice({
    id: voiceCode.value,
    name: voiceName.value.trim(),
    platform: platform.value,
    created_at: new Date().toISOString(),
    ref_audio: refAudio.value || null,
    description: voiceDesc.value.trim() || null,
    avatar: avatarEmoji.value || avatarPath.value || null,
  });
}

// ══════════ Step 4 · 生成离线包（真实组包）══════════
/** 引擎代号：待真机确认项，UI 标注并允许覆盖 */
const engineCode = ref("");
const engineCodeTouched = ref(false);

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

/** 拉取默认引擎代号（待确认项，浏览器态返回 null） */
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

const packReady = computed(
  () => !!modelDir.value && codeValid.value && voiceName.value.trim().length > 0 && !packing.value,
);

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
        sample_rate: 44100,
        gender: voiceGender.value,
        desc: voiceDesc.value.trim() || null,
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

// ══════════ Step 5 · 传到手机 ══════════
/** 打开 zip 所在目录（复用原生对话框的目录能力受限，这里给出路径与复制） */
async function copyPath() {
  if (!packOutPath.value) return;
  try {
    await navigator.clipboard.writeText(packOutPath.value);
    toast.success("路径已复制到剪贴板");
  } catch {
    toast.error("复制失败，请手动选择路径");
  }
}

// ══════════ 导入已有语音包（§0 进阶入口）══════════
const importing = ref(false);
const importReport = ref<ImportReport | null>(null);

async function doImport() {
  if (!isTauri()) {
    toast.error("仅在桌面应用中可导入语音包");
    return;
  }
  const p = await pickFile(PACKAGE_EXTENSIONS, "语音包");
  if (!p) return;
  importing.value = true;
  importReport.value = null;
  try {
    const r = await importOfflinePackage(p);
    if (!r) throw new Error("导入未返回结果");
    importReport.value = r;
    if (r.voices.length) {
      // 直接用导入的音色填充后续步骤，走"改名换头像 → 重新打包"轻流程
      const v0 = r.voices[0];
      voiceName.value = v0.name;
      voiceCode.value = v0.code;
      voiceDesc.value = v0.desc ?? "";
      voiceGender.value = v0.gender === 1 ? 1 : 0;
      if (v0.model_dir) modelDir.value = v0.model_dir;
      if (v0.engine_code) engineCode.value = v0.engine_code;
      toast.success(`已导入 ${r.voices.length} 个音色，可直接改名后重新打包`);
    } else {
      toast.warning("包解析成功，但没读到音色条目");
    }
  } catch (err) {
    toast.error(err instanceof Error ? err.message : String(err));
  } finally {
    importing.value = false;
  }
}

/** 导入报告里的错误/警告分组（供 UI 如实展示） */
const importErrors = computed(
  () => importReport.value?.validation.items.filter((i) => !i.passed) ?? [],
);

// ══════════ 未实现说明（其余平台）══════════
const notImplementedWhy = computed(() => {
  const name = meta.value?.name ?? "该平台";
  switch (platform.value) {
    case "gsv":
      return `${name} 需要「数据预处理 → 特征提取 → 微调训练 → 导出」GPU 训练链路，尚未接入。`;
    case "breeze":
      return `${name} 需要文字描述驱动的推理服务（官方仅提供 Linux / WSL2 运行方式），尚未接入。`;
    default:
      return "该步骤需要音色资产落盘与推理服务管线，尚未接入。";
  }
});

/** 当前步是否可见（离线包专线用五步；Index 第 2 步是真实合成） */
const showIndexSynth = computed(() => platform.value === "index" && step.value === 1);

function next() {
  if (!isLast.value) {
    step.value++;
    return;
  }
  // 「完成」＝这条产线走完了：回首页**并清空待办状态**，
  // 否则页面被 KeepAlive 缓存，下次进来还停在第 5 步、还留着上次的素材，
  // 读起来像"上次没做完"（实际是已完成）。
  resetWizardState();
  router.push("/");
}

/** 首步继续条件：模型就绪 + 有素材；命名步要求名称与代号合法 */
const canGoNext = computed(() => {
  if (step.value === 0) return modelReady.value && addedMaterials.value.length > 0;
  // 离线包专线的命名步：名称必填、代号必须合法（它会当模型目录名用）
  if (isOffline.value && step.value === 2) return step3Ready.value;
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
        <!--
          垂直定位用子元素的 `my-auto` 而非父容器的 `justify-center`：
          - 内容短时（如首步空素材）→ `my-auto` 生效，同样居中；
          - 内容长时（如第 4/5 步的多张卡片）→ `my-auto` 退化为 0，
            内容从顶部开始、靠 main 的 overflow-y-auto 正常滚动。
          用 `justify-center` 则不行：内容超出时它会**裁掉顶部**（flexbox 已知行为），
          且内容略短时会在上下留出大片空白，读起来像"页面没加载完"。
        -->
        <div
          :key="step"
          class="mx-auto my-auto flex w-full max-w-3xl flex-col space-y-4 p-6"
        >
          <!-- ══════ Step 1 · 上传素材 ══════ -->
          <template v-if="step === 0">
            <p class="text-sm text-muted-foreground">{{ wiz.uploadHint }}</p>

            <!-- 模型未就绪：明确禁用上传并说明原因 -->
            <div
              v-if="!modelReady"
              class="flex items-start gap-2.5 rounded-[var(--radius-card)] border border-warning-line bg-warning-soft px-3.5 py-3"
            >
              <AlertTriangle class="mt-0.5 size-4 shrink-0 text-warning" />
              <div class="min-w-0 flex-1 space-y-2">
                <div class="text-xs font-medium text-warning">暂不能上传素材</div>
                <p class="text-2xs text-warning">{{ blockedReason }}</p>
                <Button
                  size="sm"
                  variant="outline"
                  :disabled="store.enginesState !== 'ready'"
                  @click="router.push('/settings')"
                >
                  <Download class="size-3.5" /> 去设置下载引擎
                </Button>
              </div>
            </div>

            <div
              class="flex flex-col items-center justify-center gap-2.5 rounded-[var(--radius-card)] border-[1.5px] border-dashed p-10 shadow-[var(--shadow-inset-top)] transi-feedback"
              :class="
                !modelReady
                  ? 'cursor-not-allowed border-border bg-muted opacity-60'
                  : dragging
                    ? 'border-primary bg-primary-soft'
                    : 'border-border-strong bg-card hover:border-border-hover'
              "
              :aria-disabled="!modelReady"
            >
              <div
                class="flex size-11 items-center justify-center rounded-[var(--radius-menu)] border border-border bg-background"
              >
                <Upload class="size-5 text-faint-foreground" />
              </div>
              <p class="text-sm font-medium text-foreground">拖拽文件到这里，或点击选择</p>
              <p class="text-2xs text-faint-foreground">
                支持 wav / mp3 / m4a / mp4 / mkv（自动提音轨）
              </p>
              <!--
                选择文件用普通按钮 + 原生对话框，**不再用 `<label>`+`<input type=file>`**。
                原因：那条路拿不到本地绝对路径（HTML5 安全限制），而上传素材必须落盘，
                落盘必须知道路径 —— 故改为原生对话框（`pickFiles`），可多选且带真实路径。
                （拖拽则由 Tauri 的 `onDragDropEvent` 提供路径，见 onFileDrop 注释。）
              -->
              <Button
                size="sm"
                variant="outline"
                class="mt-1"
                :disabled="!modelReady || uploadingCount > 0"
                @click="onPickNative"
              >
                <FolderOpen class="size-3.5" />
                {{ uploadingCount > 0 ? `正在导入 ${uploadingCount} 个…` : "选择文件" }}
              </Button>
            </div>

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
                <FileAudio2 class="size-4 shrink-0 text-plat-offline" />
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
              <p class="text-2xs text-faint-foreground">
                音频质检与自动切片（降噪/切片/声纹聚类）依赖后续接入的 Python 管线；
                当前版本按原样使用，试听环节可先确认效果。
              </p>
            </div>

            <!-- 导入已有语音包（进阶入口：跳过 ①②，直接改名重打包） -->
            <Card class="p-3.5">
              <div class="flex items-start gap-2.5">
                <Package class="mt-0.5 size-4 shrink-0 text-faint-foreground" />
                <div class="min-w-0 flex-1 space-y-2">
                  <div class="text-xs font-medium text-foreground">
                    已有别人分享的语音包？
                  </div>
                  <p class="text-2xs text-muted-foreground">
                    直接导入 zip 或含 config.yaml 的文件夹 → 自动读出音色，改名换头像后重新打包。
                  </p>
                  <div class="flex items-center gap-2">
                    <Button size="sm" variant="outline" :disabled="importing" @click="doImport">
                      <RefreshCw :class="cn('size-3.5', importing && 'animate-spin')" />
                      {{ importing ? "导入中…" : "导入语音包" }}
                    </Button>
                  </div>
                  <!-- 导入结果：如实展示校验项 -->
                  <div v-if="importReport" class="space-y-1.5 border-t border-border-subtle pt-2">
                    <div class="text-2xs text-muted-foreground">
                      读到 {{ importReport.voices.length }} 个音色
                      <template v-if="importReport.voices.length">
                        （{{ importReport.voices.map((v) => v.name).join("、") }}）
                      </template>
                    </div>
                    <div
                      v-for="item in importErrors"
                      :key="item.id"
                      class="flex items-start gap-1.5 text-2xs"
                    >
                      <component
                        :is="checkIcon(item)"
                        :class="cn('mt-0.5 size-3 shrink-0', checkClass(item))"
                      />
                      <span :class="item.severity === 'error' ? 'text-destructive' : 'text-warning'">
                        {{ item.message }}
                      </span>
                    </div>
                    <div
                      v-if="!importErrors.length"
                      class="flex items-center gap-1.5 text-2xs text-success"
                    >
                      <CheckCircle2 class="size-3" /> 包结构校验全部通过
                    </div>
                  </div>
                </div>
              </div>
            </Card>
          </template>

          <!-- ══════ Step 2 · 试听验收（离线包专线，真实本地合成）══════ -->
          <template v-else-if="isOffline && step === 1">
            <p class="text-sm text-muted-foreground">
              先听一段用你的素材合成的样例，确认方向对再往下走。
            </p>

            <Card class="p-4">
              <div class="space-y-3">
                <div class="flex items-center justify-between gap-2">
                  <div class="text-sm font-semibold text-foreground">试听预览</div>
                  <!--
                    徽标判"试听环境"（IndexTTS 零样本），不判离线包组包权重 ——
                    两者是不同的前置条件，见 offlinePreviewReady 注释。
                  -->
                  <Badge :variant="offlinePreviewReady ? 'success' : 'secondary'">
                    {{ offlinePreviewReady ? "可试听" : "试听暂不可用" }}
                  </Badge>
                </div>

                <!--
                  ══════ 本机环境检测结果（v4.11 修正）══════

                  这里有**两件不同的事**，此前被混在一起讲，造成"表里不一"。
                  现在分行列出、各行读各自的数据源：

                  ① 离线包权重（`offlineWeightsReady` / `offlineWeightsDir`）
                     = VITS/ONNX 模型文件在不在，供 **Step 4 组包**用；
                       数据源是**离线包自己**的环境（`models\offline`）。
                     ⚠️ 曾错误复用 `store.engineEnvStatus`（装的是 IndexTTS 的），
                        于是在"与 IndexTTS 互不依赖"旁边显示了
                        `权重未就绪 · models\index-2.5` —— 用户当场指出矛盾。

                  ② 试听运行环境（`offlinePreviewReady`）
                     = 能否**零样本合成分句**，供 **Step 2 试听**用；
                       它靠 IndexTTS（当前唯一实现零样本的引擎），
                       数据源就是这个引擎的环境。
                -->
                <div
                  class="space-y-1 rounded-[var(--radius-control)] border border-border bg-surface-secondary px-3 py-2"
                >
                  <div class="text-2xs font-medium text-muted-foreground">本机环境检测结果</div>
                  <div class="flex flex-wrap gap-x-4 gap-y-1">
                    <span class="flex items-center gap-1 text-2xs">
                      <component
                        :is="offlineWeightsReady ? CheckCircle2 : XCircle"
                        :class="
                          cn(
                            'size-3 shrink-0',
                            offlineWeightsReady ? 'text-success' : 'text-faint-foreground',
                          )
                        "
                      />
                      <span :class="offlineWeightsReady ? 'text-success' : 'text-muted-foreground'">
                        组包所需权重（VITS）{{ offlineWeightsReady ? "已就绪" : "未下载" }}
                      </span>
                    </span>
                    <span class="flex items-center gap-1 text-2xs">
                      <component
                        :is="offlinePreviewReady ? CheckCircle2 : XCircle"
                        :class="
                          cn(
                            'size-3 shrink-0',
                            offlinePreviewReady ? 'text-success' : 'text-faint-foreground',
                          )
                        "
                      />
                      <span :class="offlinePreviewReady ? 'text-success' : 'text-muted-foreground'">
                        试听环境{{ offlinePreviewReady ? "已就绪" : "未就绪" }}
                      </span>
                    </span>
                  </div>
                  <!-- 权重目录：离线包自己的（models\offline），不是 index-2.5 -->
                  <div
                    v-if="offlineWeightsDir"
                    class="break-all font-mono text-2xs text-faint-foreground"
                    :title="offlineWeightsDir"
                  >
                    权重目录：{{ offlineWeightsDir }}
                  </div>
                </div>

                <!--
                  说清"两件事各靠什么"（回答用户"到底需要不需要"的追问）。

                  ⚠️ 演进记录：这里先写过"与三引擎互不依赖，无需安装任何一个"
                  （对组包成立、对试听不成立），又写过"试听与那三个无关"
                  （同样不成立）—— 两次都因为**把两件事混成一件**而说错。
                  用户一眼看出矛盾。现改为逐件分述，各说各的依赖。
                -->
                <div
                  class="flex items-start gap-2 rounded-[var(--radius-control)] border border-border bg-surface-secondary px-3 py-2"
                >
                  <Info class="mt-0.5 size-3.5 shrink-0 text-faint-foreground" />
                  <div class="space-y-1 text-2xs text-muted-foreground">
                    <p>
                      <strong class="text-foreground">生成离线包</strong>（第 4 步）用
                      <span class="font-medium text-foreground">VITS 音色模型</span>，
                      与 GSV / IndexTTS / BreezeTTS
                      <strong class="text-foreground">无关</strong> ——
                      不需要安装其中任何一个。
                    </p>
                    <p>
                      <strong class="text-foreground">试听</strong>（本步）是另一件事：
                      它要"用你上传的素材当场合成一句"，属于
                      <span class="font-medium text-foreground">零样本</span>能力。
                      VITS 做不到零样本（必须先训练出模型），
                      所以试听需要另找一个零样本引擎 ——
                      当前项目里<strong class="text-foreground">只有 IndexTTS 接好了运行环境</strong>，
                      因此要试听就得先装它。
                    </p>
                    <p>
                      离线包线<strong class="text-foreground">自己的</strong>试听方案
                      （用训练产物 + sherpa-onnx 本地合成，见文档 §3.4）也在计划内，
                      但依赖尚未接入的训练环节，所以暂时用不了。
                      不想装 IndexTTS 完全没问题 ——
                      <strong class="text-foreground">跳过试听即可，不影响出包</strong>。
                    </p>
                  </div>
                </div>

                <!-- 试听环境未就绪：如实说明，并且**不阻断**后续步骤 -->
                <div
                  v-if="!offlinePreviewReady"
                  class="space-y-2 rounded-[var(--radius-control)] border border-warning-line bg-warning-soft px-3 py-2"
                >
                  <p class="text-2xs text-warning">
                    试听环境（IndexTTS 零样本合成）{{ previewEnv ? "未就绪" : "状态未知" }}，
                    <span class="font-medium">本机暂时无法试听</span>。
                    <strong>这不影响生成离线包</strong> —— 可以跳过试听直接继续，
                    或到「设置 → 引擎中心」安装 IndexTTS 运行环境后再回来。
                  </p>
                  <div class="flex items-center gap-2">
                    <Button size="sm" variant="outline" @click="router.push('/settings')">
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
                    参考音频（3~10 秒干净人声，取自本次上传或素材库）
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
                </div>

                <div class="space-y-1.5">
                  <div class="text-xs text-muted-foreground">试听文本</div>
                  <textarea
                    v-model="synthText"
                    rows="2"
                    class="w-full resize-y rounded-[var(--radius-control)] border border-border bg-card px-2 py-1.5 text-sm text-foreground placeholder:text-faint-foreground focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
                    placeholder="输入要试听的文本…"
                  />
                </div>

                <div class="flex items-center gap-2">
                  <Button size="sm" :disabled="!canSynth" @click="runSynth">
                    <Play class="size-3.5" /> {{ synthesizing ? "合成中…" : "开始试听" }}
                  </Button>
                  <span v-if="synthesizing" class="text-2xs text-muted-foreground">
                    首次合成要加载模型（约 10~60 秒）
                  </span>
                </div>

                <p v-if="synthError" class="text-2xs text-destructive">{{ synthError }}</p>

                <pre
                  v-if="synthLogs.length"
                  class="max-h-24 overflow-auto rounded-[var(--radius-control)] border border-border bg-muted p-2 text-2xs text-faint-foreground"
                  >{{ synthLogs.slice(-8).join("\n") }}</pre
                >

                <div v-if="audioUrl" class="space-y-2 border-t border-border-subtle pt-2.5">
                  <audio :src="audioUrl" controls class="w-full" />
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

            <!-- 预期管理（文档 §Step 2：降低训练后差评率） -->
            <div class="flex items-start gap-2 rounded-[var(--radius-card)] border border-border bg-card px-3 py-2.5">
              <Info class="mt-0.5 size-3.5 shrink-0 text-faint-foreground" />
              <p class="text-2xs text-muted-foreground">
                这里只是**快速预览**：素材越多、越干净，最终包里的音色越自然（推荐总时长 3~10 分钟）。
              </p>
            </div>
          </template>

          <!-- ══════ Step 3 · 命名与头像 ══════ -->
          <template v-else-if="isOffline && step === 2">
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
                  placeholder="例如：给家人的睡前故事专用"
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
                  <Button size="sm" variant="outline" @click="pickAvatar">
                    <FolderOpen class="size-3.5" /> 选择图片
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

          <!-- ══════ Step 4 · 生成离线包（真实组包）══════ -->
          <template v-else-if="isOffline && step === 3">
            <p class="text-sm text-muted-foreground">
              把音色模型打成手机能直接导入的 zip 包。
            </p>

            <!-- 引擎代号：诚实标注"待真机确认" -->
            <div
              class="flex items-start gap-2.5 rounded-[var(--radius-card)] border border-warning-line bg-warning-soft px-3.5 py-3"
            >
              <AlertTriangle class="mt-0.5 size-4 shrink-0 text-warning" />
              <div class="min-w-0 flex-1 space-y-2">
                <div class="text-xs font-medium text-warning">
                  引擎代号需真机确认（当前为默认候选值）
                </div>
                <p class="text-2xs text-warning">
                  它是 config.yaml 的顶层键。MultiTTS 侧该字符串受混淆保护，无法从代码还原 ——
                  请用手机 MultiTTS「⋮ → 引擎管理 → 导出数据」读出实际值后在此填入。
                  填错不会损坏包（MultiTTS 对未知代号走兜底分支），但可能不出声。
                </p>
                <input
                  v-model="engineCode"
                  type="text"
                  placeholder="sherpaonnx"
                  class="w-full max-w-xs rounded-[var(--radius-control)] border border-warning-line bg-card px-2 py-1.5 font-mono text-sm text-foreground focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
                  @input="engineCodeTouched = true"
                />
              </div>
            </div>

            <!-- 模型目录（打包输入） -->
            <Card class="space-y-3 p-4">
              <div class="text-sm font-semibold text-foreground">音色模型</div>
              <div class="flex items-center gap-2">
                <Button size="sm" variant="outline" @click="pickModelDir">
                  <FolderOpen class="size-3.5" /> 选择模型目录
                </Button>
                <Button
                  size="sm"
                  variant="text"
                  :disabled="!modelDir || checking"
                  @click="runPrecheck"
                >
                  <RefreshCw :class="cn('size-3.5', checking && 'animate-spin')" /> 重新检查
                </Button>
              </div>
              <p class="break-all text-2xs text-faint-foreground">
                {{ modelDir || "需含 model.onnx 与 tokens.txt（VITS 导出产物）" }}
              </p>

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

            <!-- 打包执行 -->
            <Card class="space-y-3 p-4">
              <div class="text-sm font-semibold text-foreground">开始打包</div>
              <div
                v-if="!packing && !packOutPath"
                class="text-2xs text-muted-foreground"
              >
                将把「{{ voiceName || "未命名" }}」的模型目录 + config.yaml + README.txt
                打成 <span class="font-mono">{{ voiceName || "音色名" }}.zip</span>
              </div>

              <div v-if="packing" class="space-y-1.5">
                <Progress :model-value="packPercent" status="running" />
                <div class="flex items-center justify-between text-2xs text-faint-foreground">
                  <span class="truncate">{{ packStage }} · {{ packCurrent }}</span>
                  <span class="tnum shrink-0">{{ packPercent.toFixed(0) }}%</span>
                </div>
              </div>

              <p v-if="packError" class="text-2xs text-destructive">{{ packError }}</p>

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
              </div>

              <div class="flex items-center gap-2">
                <Button size="sm" :disabled="!packReady" @click="startPack">
                  <Package class="size-3.5" /> {{ packing ? "打包中…" : "开始打包" }}
                </Button>
                <Button v-if="packing" size="sm" variant="outline" @click="cancelPack">
                  <X class="size-3.5" /> 取消
                </Button>
              </div>
            </Card>
          </template>

          <!-- ══════ Step 5 · 传到手机 ══════ -->
          <template v-else-if="isOffline && step === 4">
            <p class="text-sm text-muted-foreground">把包传到手机，跟着三步导入。</p>

            <Card class="space-y-3 p-4">
              <div class="flex items-center justify-between gap-2">
                <div class="text-sm font-semibold text-foreground">语音包文件</div>
                <Badge :variant="packOutPath ? 'success' : 'warning'">
                  {{ packOutPath ? "已就绪" : "尚未生成" }}
                </Badge>
              </div>

              <div
                v-if="packOutPath"
                class="space-y-2 rounded-[var(--radius-control)] border border-border bg-surface-secondary px-3 py-2.5"
              >
                <div class="break-all font-mono text-2xs text-foreground">{{ packOutPath }}</div>
                <Button size="sm" variant="outline" @click="copyPath">复制路径</Button>
              </div>
              <div v-else class="space-y-2">
                <p class="text-2xs text-warning">
                  还没有生成语音包 —— 回到上一步点「开始打包」。
                </p>
                <Button size="sm" variant="outline" @click="step = 3">
                  <ArrowLeft class="size-3.5" /> 去生成
                </Button>
              </div>
            </Card>

            <!-- 手机端三步（与包内 README.txt 内容一致） -->
            <Card class="space-y-3 p-4">
              <div class="flex items-center gap-1.5 text-sm font-semibold text-foreground">
                <Smartphone class="size-4" /> 手机上的最后三步
              </div>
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

            <!-- 没有声音时的排查（诚实告知常见原因） -->
            <div
              class="flex items-start gap-2 rounded-[var(--radius-card)] border border-border bg-card px-3 py-2.5"
            >
              <Info class="mt-0.5 size-3.5 shrink-0 text-faint-foreground" />
              <div class="space-y-1 text-2xs text-muted-foreground">
                <div class="font-medium text-foreground">导入后没有声音？</div>
                <div>· 引擎代号可能不是真机所用的那个 —— 按上一步的说明用手机上「导出数据」读出实际值后重新打包。</div>
                <div>· 确认是直接导入 zip（解压后再导入会报"首层没有 config.yaml"）。</div>
                <div>· 在 MultiTTS 里长按该发音人可调语速与音量。</div>
              </div>
            </div>
          </template>

          <!-- ══════ Index 第 2 步「试听调节」= 真实本地合成 ══════ -->
          <template v-else-if="showIndexSynth">
            <Card class="p-4">
              <div class="space-y-3">
                <div class="flex items-center justify-between gap-2">
                  <div class="text-sm font-semibold text-foreground">试听调节（本地真实合成）</div>
                  <Badge :variant="store.engineEnvStatus.ready ? 'success' : 'warning'">
                    {{ store.engineEnvStatus.ready ? "引擎已就绪" : "引擎未就绪" }}
                  </Badge>
                </div>

                <div
                  v-if="!store.engineEnvStatus.ready"
                  class="space-y-2 rounded-[var(--radius-control)] border border-warning-line bg-warning-soft px-3 py-2"
                >
                  <p class="text-2xs text-warning">{{ store.engineEnvStatus.note }}</p>
                  <Button size="sm" variant="outline" @click="router.push('/settings')">
                    <Download class="size-3.5" /> 去设置安装环境 / 下载权重
                  </Button>
                </div>

                <div class="space-y-1.5">
                  <div class="text-xs text-muted-foreground">
                    参考音频（3~10 秒干净人声）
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
                    素材库暂无音频：把参考人声放进 materials 目录，再到「素材库」点重新扫描。
                  </p>
                </div>

                <div class="space-y-1.5">
                  <div class="text-xs text-muted-foreground">合成文本（中英混读亦可）</div>
                  <textarea
                    v-model="synthText"
                    rows="3"
                    class="w-full resize-y rounded-[var(--radius-control)] border border-border bg-card px-2 py-1.5 text-sm text-foreground placeholder:text-faint-foreground focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
                    placeholder="输入要合成的文本…"
                  />
                </div>

                <div class="flex items-center gap-2">
                  <Button size="sm" :disabled="!canSynth" @click="runSynth">
                    <Play class="size-3.5" /> {{ synthesizing ? "合成中…" : "开始合成" }}
                  </Button>
                  <span v-if="synthesizing" class="text-2xs text-muted-foreground">
                    首次合成要加载模型（约 10~60 秒）
                  </span>
                </div>

                <p v-if="synthError" class="text-2xs text-destructive">{{ synthError }}</p>

                <pre
                  v-if="synthLogs.length"
                  class="max-h-28 overflow-auto rounded-[var(--radius-control)] border border-border bg-muted p-2 text-2xs text-faint-foreground"
                  >{{ synthLogs.slice(-10).join("\n") }}</pre
                >

                <div v-if="audioUrl" class="space-y-1.5 border-t border-border-subtle pt-2.5">
                  <audio :src="audioUrl" controls class="w-full" />
                  <div class="break-all text-2xs text-faint-foreground">
                    已保存：{{ synthOutPath }}
                  </div>
                </div>
              </div>
            </Card>
          </template>

          <!-- ══════ 其余平台：如实说明依赖什么 ══════ -->
          <template v-else>
            <div
              class="flex flex-col items-center justify-center gap-2.5 rounded-[var(--radius-card)] border border-dashed border-border-strong bg-card p-14 text-center"
            >
              <div
                class="flex size-11 items-center justify-center rounded-[var(--radius-menu)] border border-border bg-background"
              >
                <Info class="size-5 text-faint-foreground" />
              </div>
              <p class="text-sm font-medium text-foreground">
                {{ wiz.steps[step] }} · 尚未实现
              </p>
              <p class="max-w-md text-2xs text-faint-foreground">{{ notImplementedWhy }}</p>
            </div>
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
          {{ canGoNext ? "可以继续" : addedMaterials.length ? "等待引擎就绪" : "请先上传素材" }}
        </span>
        <span v-else-if="isOffline && step === 2" class="text-2xs text-faint-foreground">
          {{ step3Ready ? "可以继续" : "请填写名称" }}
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
