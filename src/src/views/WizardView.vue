<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ArrowLeft, Upload, FileAudio2, CheckCircle2, Loader2 } from "lucide-vue-next";
import { useAppStore, PLATFORMS } from "@/stores/app";
import Button from "@/components/ui/Button.vue";
import Badge from "@/components/ui/Badge.vue";
import { cn } from "@/lib/utils";

/** §4.2 向导页（四平台共用壳，适配器驱动）
 * 吸顶步骤条 z-20 + 内容区滚动 + 吸底操作栏
 * 步骤元数据 = adapter.wizardSteps（前端 Adapter 接口的落地）
 * 步骤切换 150ms 淡入位移（translate-y-1 → 0） */
const route = useRoute();
const router = useRouter();
const store = useAppStore();

const platform = computed(() => route.params.platform as string);
const meta = computed(() => PLATFORMS.find((p) => p.id === platform.value));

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
function onDrop(e: DragEvent) {
  dragging.value = false;
  const list = Array.from(e.dataTransfer?.files ?? []);
  files.value.push(
    ...list.map((f) => ({ name: f.name, size: `${(f.size / 1e6).toFixed(1)}MB` })),
  );
}
function onPick(e: Event) {
  const list = Array.from((e.target as HTMLInputElement).files ?? []);
  files.value.push(
    ...list.map((f) => ({ name: f.name, size: `${(f.size / 1e6).toFixed(1)}MB` })),
  );
}

function next() {
  if (!isLast.value) step.value++;
  else router.push("/");
}
</script>

<template>
  <div class="flex h-full flex-col">
    <!-- 吸顶：返回 + 标题 + 步骤条（z-20，§4.2） -->
    <header class="z-(--z-sticky) border-b border-border bg-background/80 backdrop-blur">
      <div class="mx-auto flex max-w-3xl items-center gap-3 px-6 py-3">
        <Button variant="ghost" size="icon" title="返回首页" @click="router.push('/')">
          <ArrowLeft class="size-4" />
        </Button>
        <div class="flex items-center gap-2">
          <span :class="cn('size-2 rounded-full bg-plat-' + platform)" />
          <h1 class="text-lg font-semibold">{{ meta?.name }} · {{ wiz.steps[0] }}</h1>
        </div>
        <div class="flex-1" />
        <span class="text-2xs text-muted-foreground tnum">
          Step {{ step + 1 }}/{{ wiz.steps.length }} · {{ wiz.steps[step] }}
        </span>
      </div>
      <!-- 步骤条 -->
      <div class="mx-auto flex max-w-3xl items-center gap-1.5 px-6 pb-4">
        <template v-for="(s, i) in wiz.steps" :key="s">
          <div class="flex items-center gap-1.5">
            <span
              :class="
                cn(
                  'flex size-5 items-center justify-center rounded-full text-2xs font-semibold transi-feedback',
                  i < step && 'bg-primary/20 text-primary',
                  i === step && 'bg-primary text-primary-foreground',
                  i > step && 'bg-muted text-muted-foreground',
                )
              "
            >
              <CheckCircle2 v-if="i < step" class="size-3" />
              <template v-else>{{ i + 1 }}</template>
            </span>
            <span
              :class="
                cn('text-2xs', i === step ? 'font-medium text-foreground' : 'text-muted-foreground')
              "
            >
              {{ s }}
            </span>
          </div>
          <div v-if="i < wiz.steps.length - 1" :class="cn('h-px flex-1', i < step ? 'bg-primary/40' : 'bg-border')" />
        </template>
      </div>
    </header>

    <!-- 内容区（滚动，步骤切换 150ms 淡入位移） -->
    <main class="flex-1 overflow-y-auto">
      <Transition name="step" mode="out-in">
        <div :key="step" class="mx-auto max-w-3xl space-y-6 p-6">
          <!-- Step 1：上传素材（三平台差异化首步演示） -->
          <template v-if="step === 0">
            <p class="text-sm text-muted-foreground">{{ wiz.uploadHint }}</p>
            <div
              class="flex flex-col items-center justify-center gap-3 rounded-xl border-2 border-dashed p-10 transi-feedback"
              :class="
                dragging
                  ? 'border-primary bg-primary/5'
                  : 'border-border hover:border-primary/50 hover:bg-accent/30'
              "
              @dragover.prevent="dragging = true"
              @dragleave="dragging = false"
              @drop.prevent="onDrop"
            >
              <div class="flex size-12 items-center justify-center rounded-full bg-muted/60">
                <Upload class="size-5 text-muted-foreground" />
              </div>
              <p class="text-sm font-medium">拖拽文件到这里，或点击选择</p>
              <p class="text-2xs text-muted-foreground">支持 wav / mp3 / m4a / mp4 / mkv（自动提音轨）</p>
              <label class="cursor-pointer">
                <span
                  class="inline-flex h-9 items-center rounded-lg border border-border px-4 text-sm transi-feedback hover:bg-accent"
                >
                  选择文件
                </span>
                <input type="file" multiple accept="audio/*,video/*" class="hidden" @change="onPick" />
              </label>
            </div>

            <!-- 已选文件（体检状态演示） -->
            <div v-if="files.length" class="space-y-1.5">
              <div
                v-for="(f, i) in files"
                :key="f.name"
                class="flex items-center gap-3 rounded-lg border border-border bg-card px-3 py-2"
              >
                <FileAudio2 class="size-4 shrink-0 text-plat-offline" />
                <span class="min-w-0 flex-1 truncate text-sm">{{ f.name }}</span>
                <span class="text-2xs text-muted-foreground tnum">{{ f.size }}</span>
                <Badge v-if="i < 2" variant="success">体检通过</Badge>
                <Badge v-else-if="i === 2" variant="warning">
                  <Loader2 class="size-3 animate-spin" /> 检测中
                </Badge>
                <Badge v-else variant="secondary">待检测</Badge>
              </div>
            </div>
          </template>

          <!-- 后续步骤占位（各平台适配器元数据驱动渲染） -->
          <template v-else>
            <div class="flex flex-col items-center justify-center gap-3 rounded-xl border border-dashed border-border p-16 text-center">
              <div class="flex size-12 items-center justify-center rounded-full bg-muted/60">
                <Loader2 class="size-5 text-muted-foreground" />
              </div>
              <p class="text-sm font-medium">{{ wiz.steps[step] }}</p>
              <p class="max-w-sm text-2xs text-muted-foreground">
                此步骤由「{{ meta?.name }}」适配器的 wizardSteps 元数据驱动渲染 —— 接入 aggregator_svc 后替换为真实交互。
              </p>
            </div>
          </template>
        </div>
      </Transition>
    </main>

    <!-- 吸底操作栏（§4.2 主按钮唯一） -->
    <footer class="border-t border-border bg-background/80 backdrop-blur">
      <div class="mx-auto flex max-w-3xl items-center justify-between px-6 py-3">
        <Button variant="outline" :disabled="isFirst" @click="step--">
          <ArrowLeft class="size-4" /> 上一步
        </Button>
        <Button :disabled="step === 0 && !files.length" @click="next">
          {{ isLast ? "完成" : "继续" }}
        </Button>
      </div>
    </footer>
  </div>
</template>

<style scoped>
/* 步骤切换：150ms 淡入位移（§4.2 translate-y-1 → 0） */
.step-enter-active,
.step-leave-active {
  transition: all 150ms ease-out;
}
.step-enter-from {
  opacity: 0;
  transform: translateY(4px);
}
.step-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}
</style>
