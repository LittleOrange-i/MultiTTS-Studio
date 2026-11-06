<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { toast } from "vue-sonner";
import {
  ArrowLeft,
  Upload,
  FileAudio2,
  Check,
  Info,
  AlertTriangle,
  Download,
  Play,
  FolderOpen,
} from "lucide-vue-next";
import { PLATFORMS, useAppStore, type Platform } from "@/stores/app";
import { synthesizeTts, fetchDataFileBytes, isTauri } from "@/api";
import { AUDIO_EXTENSIONS, pickFile } from "@/api/dialog";
import Button from "@/components/ui/Button.vue";
import Badge from "@/components/ui/Badge.vue";
import Card from "@/components/ui/Card.vue";
import { cn } from "@/lib/utils";

/** §4.2 向导页（四平台共用壳，适配器驱动）· v1.1 §5.2
 * 吸顶步骤条 z-20 + 内容区滚动 + 吸底操作栏
 * header/footer 改不透明白底（去 bg-background/80 backdrop-blur）
 * 步骤切换只做 140ms 透明度（删除 translateY 位移）
 * v1.2：引擎/权重未就绪时**关闭上传**并说明原因，避免用户误以为上传后即可使用 */
const route = useRoute();
const router = useRouter();
const store = useAppStore();

const platform = computed(() => route.params.platform as Platform);
const meta = computed(() => PLATFORMS.find((p) => p.id === platform.value));

/**
 * 该平台的模型是否已就绪：引擎代码包或模型权重任一到位，才允许上传素材。
 *
 * `installed` 自 v4.6 起语义就是"**有可用资产**"（代码目录存在 或 权重已下载），
 * 故此处**只需判它一个** —— 此前写作 `installed || weights_installed`，
 * 是对当时 `installed`（仅看 engines 目录）的补丁；两套口径并存会导致
 * 日后改判定时只改一处、另一处失效。现统一收口到 `installed`。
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

/** 向导步骤元数据（适配器模式：每平台的 wizardSteps；此处为 offline 五步无感向导 + GSV/Index/Breeze 差异化） */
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
watch(platform, () => (step.value = 0));

const isFirst = computed(() => step.value === 0);
const isLast = computed(() => step.value === wiz.value.steps.length - 1);

/** 上传态（Step 1 内容演示：拖拽区 + 已选文件列表） */
const dragging = ref(false);
const files = ref<{ name: string; size: string }[]>([]);

function addFiles(list: File[]) {
  files.value.push(
    ...list.map((f) => ({ name: f.name, size: `${(f.size / 1e6).toFixed(1)}MB` })),
  );
}

function onDrop(e: DragEvent) {
  dragging.value = false;
  // 模型未就绪时拒收（与禁用态一致，避免绕过 UI 造成误导）
  if (!modelReady.value) return;
  addFiles(Array.from(e.dataTransfer?.files ?? []));
}

function onPick(e: Event) {
  const input = e.target as HTMLInputElement;
  if (!modelReady.value) {
    input.value = "";
    return;
  }
  addFiles(Array.from(input.files ?? []));
}

function next() {
  if (!isLast.value) step.value++;
  else router.push("/");
}

// ── Index「试听调节」：真实本地合成（其他平台该步骤仍待接入）──
const refAudio = ref("");
const synthText = ref("大家好，这是 IndexTTS 在本地合成的语音。");
const synthesizing = ref(false);
const synthLogs = ref<string[]>([]);
const synthError = ref("");
const synthOutPath = ref("");
const audioUrl = ref("");

/** 视频类扩展名：不适合直接做参考音（需要先提音轨） */
const VIDEO_EXT = ["mp4", "mkv", "mov", "avi", "webm"];

/** 可选参考音频：来自素材库的真实音频文件 */
const refOptions = computed(() =>
  store.materials.filter((m) => !VIDEO_EXT.includes(m.format) && m.health !== "unreadable"),
);

const canSynth = computed(
  () =>
    store.engineEnvStatus.ready &&
    !!refAudio.value &&
    synthText.value.trim().length > 0 &&
    !synthesizing.value,
);

/** 执行合成：真实子进程 → 读取产物字节 → Blob 播放（不做假进度） */
async function runSynth() {
  synthesizing.value = true;
  synthError.value = "";
  synthLogs.value = [];
  synthOutPath.value = "";
  try {
    const res = await synthesizeTts(platform.value, refAudio.value, synthText.value, (e) => {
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
    toast.success(`合成完成，耗时 ${(res.elapsed_ms / 1000).toFixed(1)} 秒`);
  } catch (err) {
    synthError.value = err instanceof Error ? err.message : String(err);
  } finally {
    synthesizing.value = false;
  }
}
/** 从本地导入参考音频（真实复制落盘到素材库，并自动选中） */
async function pickRefFile() {
  if (!isTauri()) {
    toast.error("仅在桌面应用中可导入本地文件");
    return;
  }
  try {
    const picked = await pickFile(AUDIO_EXTENSIONS, "音频");
    if (!picked) return; // 用户取消
    const err = await store.importMaterialToLibrary(picked);
    if (err) {
      toast.error(err);
      return;
    }
    toast.success("已导入素材库");
    const name = picked.split(/[\\/]/).pop() ?? "";
    const found = store.materials.find((m) => m.name === name);
    if (found) refAudio.value = found.path;
  } catch (e) {
    toast.error(`导入失败：${e instanceof Error ? e.message : String(e)}`);
  }
}

/** 未实现步骤的诚实说明（按平台差异化，不复用同一句占位文案） */
const notImplementedWhy = computed(() => {
  const name = meta.value?.name ?? "该平台";
  switch (platform.value) {
    case "offline":
      return `${name} 需要 VITS ONNX 推理与离线包组包（config.yaml + zip），属下一阶段开发内容。`;
    case "gsv":
      return `${name} 需要「数据预处理 → 特征提取 → 微调训练 → 导出」GPU 训练链路，尚未接入。`;
    case "breeze":
      return `${name} 需要文字描述驱动的推理服务（官方仅提供 Linux / WSL2 运行方式），尚未接入。`;
    default:
      return "该步骤需要音色资产落盘与推理服务管线，尚未接入。";
  }
});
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

      <!-- 步骤条三态（v1.1 §5.2）：未来=白底描边 / 当前=主色实心+外环 / 完成=主色实心+对勾 -->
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

    <!-- 内容区（滚动；步骤卡垂直居中，避免下方大面积死空间） -->
    <main class="flex flex-1 flex-col overflow-y-auto">
      <Transition name="step" mode="out-in">
        <div :key="step" class="mx-auto flex w-full max-w-3xl flex-1 flex-col justify-center space-y-4 p-6">
          <!-- Step 1：上传素材（三平台差异化首步演示） -->
          <template v-if="step === 0">
            <p class="text-sm text-muted-foreground">{{ wiz.uploadHint }}</p>

            <!-- 模型未就绪：明确禁用上传并说明原因，避免"传了却用不了"的误导 -->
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
              @dragover.prevent="modelReady && (dragging = true)"
              @dragleave="dragging = false"
              @drop.prevent="onDrop"
            >
              <!-- 中心图标：44px 方形 / 6px 圆角 / 1px 描边
                   （v4.0 纯平面：已移除 v1.0 的 float-soft 浮动动效） -->
              <div
                class="flex size-11 items-center justify-center rounded-[var(--radius-menu)] border border-border bg-background"
              >
                <Upload class="size-5 text-faint-foreground" />
              </div>
              <p class="text-sm font-medium text-foreground">拖拽文件到这里，或点击选择</p>
              <p class="text-2xs text-faint-foreground">
                支持 wav / mp3 / m4a / mp4 / mkv（自动提音轨）
              </p>
              <!-- 文件选择触发器：此处**刻意**用 <span> 而非 <Button> ——
                   它需要嵌在 <label> 内借用 label 的原生"点击唤起文件对话框"行为，
                   而 <button> 嵌在 <label> 中会产生事件冲突（且触发两次）。
                   故这是"标签样式化"而非"按钮仿制品"，勿按假按钮处理。 -->
              <label :class="cn('mt-1', modelReady ? 'cursor-pointer' : 'cursor-not-allowed')">
                <span
                  :class="
                    cn(
                      'inline-flex h-8 items-center rounded-[var(--radius-control)] border border-border-strong bg-card px-4 text-sm transi-feedback',
                      modelReady
                        ? 'text-foreground hover:border-primary hover:text-primary'
                        : 'text-faint-foreground',
                    )
                  "
                >
                  选择文件
                </span>
                <input
                  type="file"
                  multiple
                  accept="audio/*,video/*"
                  class="hidden"
                  :disabled="!modelReady"
                  @change="onPick"
                />
              </label>
            </div>

            <!-- 已选文件：仅读取浏览器的文件名与大小（真实），
                 音频质检（降噪/切片/声纹聚类）依赖尚未实现的 Python 管线，
                 因此统一标注"待质检"，不伪造"体检通过"结论 -->
            <div v-if="files.length" class="space-y-1.5">
              <div
                v-for="f in files"
                :key="f.name"
                class="flex h-10 items-center gap-3 rounded-[var(--radius-card)] border border-border bg-card px-3"
              >
                <FileAudio2 class="size-4 shrink-0 text-plat-offline" />
                <span class="min-w-0 flex-1 truncate text-sm text-foreground" :title="f.name">
                  {{ f.name }}
                </span>
                <span class="text-2xs text-muted-foreground tnum">{{ f.size }}</span>
                <Badge variant="secondary">待质检</Badge>
              </div>
              <p class="text-2xs text-faint-foreground">
                音频质检与自动切片将在引擎接入后自动执行（当前尚未接入）。
              </p>
            </div>
          </template>

          <!-- Index 第 2 步「试听调节」= 真实本地合成；其余步骤如实说明（不再是转圈占位） -->
          <template v-else>
            <Card v-if="platform === 'index' && step === 1" class="enter-fade p-4">
              <div class="space-y-3">
                <div class="flex items-center justify-between gap-2">
                  <div class="text-sm font-semibold text-foreground">试听调节（本地真实合成）</div>
                  <Badge :variant="store.engineEnvStatus.ready ? 'success' : 'warning'">
                    {{ store.engineEnvStatus.ready ? "引擎已就绪" : "引擎未就绪" }}
                  </Badge>
                </div>

                <!-- 引擎/权重未就绪：给出明确下一步 -->
                <div
                  v-if="!store.engineEnvStatus.ready"
                  class="space-y-2 rounded-[var(--radius-control)] border border-warning-line bg-warning-soft px-3 py-2"
                >
                  <p class="text-2xs text-warning">{{ store.engineEnvStatus.note }}</p>
                  <Button size="sm" variant="outline" @click="router.push('/settings')">
                    <Download class="size-3.5" /> 去设置安装环境 / 下载权重
                  </Button>
                </div>

                <!-- 参考音频：来自素材库真实文件，可直接从本地导入 -->
                <div class="space-y-1.5">
                  <div class="flex items-center justify-between gap-2">
                    <div class="text-xs text-muted-foreground">
                      参考音频（3~10 秒干净人声，素材库位于 {{ store.appDataDir }}\materials）
                    </div>
                    <Button size="sm" variant="outline" @click="pickRefFile">
                      <FolderOpen class="size-3.5" /> 从本地导入
                    </Button>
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
                    素材库暂无音频：把参考人声放进上面的 materials 目录，再到「素材库」点重新扫描。
                  </p>
                </div>

                <!-- 合成文本 -->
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
                    首次合成要加载模型（约 10~60 秒），之后会快很多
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

            <!-- 其余步骤：如实说明依赖什么，不再用转圈动画糊弄 -->
            <div
              v-else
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

    <!-- 吸底操作栏（§4.2 主按钮唯一） -->
    <footer class="border-t border-border bg-background">
      <div class="mx-auto flex max-w-3xl items-center justify-between px-6 py-2.5">
        <Button variant="outline" :disabled="isFirst" @click="step--">
          <ArrowLeft class="size-4" /> 上一步
        </Button>
        <!-- 首步必须"模型就绪 + 已选素材"才能继续，避免带着空素材/无引擎进入后续步骤 -->
        <Button :disabled="step === 0 && (!modelReady || !files.length)" @click="next">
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