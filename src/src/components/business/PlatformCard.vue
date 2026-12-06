<script setup lang="ts">
import { computed } from "vue";
import { Package, Target, Zap, Palette, AudioLines, ArrowRight, Info, Cpu } from "lucide-vue-next";
import { useAppStore, type PlatformMeta } from "@/stores/app";
import { meetsRecommendedVram } from "@/api";
import Badge from "@/components/ui/Badge.vue";
import Tooltip from "@/components/ui/Tooltip.vue";
import { cn } from "@/lib/utils";

/** L3 业务层 · PlatformCard（v2.0）
 * 顶部 4px 平台色条 + 方形图标 + 一句人话 + 能力 chips + 显存建议
 * 显存为**建议值**：低于建议仅弱提示「可运行，较慢」，绝不置灰/禁用/拦截。
 * 显存数据来自真实硬件检测；未检测到时不显示数值，只显示"显存未知"。 */
const props = defineProps<{
  meta: PlatformMeta;
  active?: boolean;
}>();

const emit = defineEmits<{ (e: "select"): void }>();

const store = useAppStore();

const icons = {
  offline: Package,
  gsv: Target,
  index: Zap,
  dots: Zap,
  breeze: Palette,
  asr: AudioLines,
} as const;

const icon = computed(() => icons[props.meta.id]);

/** 是否达到建议显存：null = 未知（不提示不足），true/false = 实测比较 */
const vramMeets = computed(() => meetsRecommendedVram(store.hardware, props.meta.recommendVram));

/** 显存建议文案（诚实措辞；核显标注共享内存） */
const vramNote = computed(() => {
  if (store.hardwareState === "loading") return "显存检测中…";
  if (store.vramTotalGb === null) {
    return `建议 ${props.meta.recommendVram}GB 显存 · 当前未检测到`;
  }
  const kind = store.vramIsShared ? "共享内存" : "显存";
  const base = `建议 ${props.meta.recommendVram}GB 显存 · 当前 ${kind} ${store.vramTotalGb}GB`;
  return vramMeets.value === false ? `${base} · 可运行，较慢` : base;
});

const topBar = computed(
  () =>
    ({
      offline: "bg-plat-offline",
      gsv: "bg-plat-gsv",
      index: "bg-plat-index",
      dots: "bg-plat-dots",
      breeze: "bg-plat-breeze",
      asr: "bg-plat-asr",
    })[props.meta.id],
);

const iconColor = computed(
  () =>
    ({
      offline: "text-plat-offline",
      gsv: "text-plat-gsv",
      index: "text-plat-index",
      dots: "text-plat-dots",
      breeze: "text-plat-breeze",
      asr: "text-plat-asr",
    })[props.meta.id],
);

const chips = computed(() => {
  switch (props.meta.id) {
    case "offline":
      return ["断网可用", "导入即用", "真离线"];
    case "gsv":
      return ["微调训练", "最像", "中文最强"];
    case "index":
      return ["五语种", "零样本", "情感控制"];
    case "dots":
      return ["2B 自回归", "零样本", "Apache-2.0"];
    case "breeze":
      return ["声音设计", "免录音", "50+语言"];
  }
});
</script>

<template>
  <button
    :class="
      cn(
        'group relative flex h-full w-full flex-col overflow-hidden rounded-[var(--radius-card)] border bg-card text-left transi-feedback ',
        active
          ? 'border-primary ring-1 ring-primary'
          : 'border-border hover:border-primary',
      )
    "
    @click="emit('select')"
  >
    <!-- 顶部 4px 平台色条（§2.5 降饱和平台色；选中态 100% 不透明） -->
    <span :class="cn('h-1 w-full', topBar, active ? '' : 'opacity-90')" />

    <div class="flex flex-col gap-2.5 p-3.5">
      <div class="flex items-start justify-between gap-2">
        <div class="flex items-center gap-2.5">
          <!-- 方形图标块：36px / 6px 圆角 / 白底 + 1px 描边 + 顶部内高光（v2.0 §4）
               hover 时描边转平台色（删除 v1.0 残留的 -translate-y-0.5 位移，v1.1 §5.1 禁用） -->
          <div
            class="flex size-9 shrink-0 items-center justify-center rounded-[var(--radius-control)] border border-border bg-card transi-feedback group-hover:border-primary"
          >
            <component :is="icon" class="size-[18px]" :class="iconColor" />
          </div>
          <div class="min-w-0">
            <div class="flex items-center gap-1.5">
              <span class="truncate text-[15px] font-semibold leading-[20px]">{{
                meta.name
              }}</span>
              <Badge v-if="meta.recommend">推荐</Badge>
            </div>
            <div class="truncate text-xs text-muted-foreground">{{ meta.tagline }}</div>
          </div>
        </div>
        <ArrowRight
          class="mt-1 size-3.5 shrink-0 text-faint-foreground transi-feedback group-hover:text-foreground"
        />
      </div>

      <!-- 能力 chips -->
      <div class="flex flex-wrap gap-1">
        <Badge v-for="c in chips" :key="c" variant="secondary">{{ c }}</Badge>
        <Badge v-if="meta.licenseNote === 'non-commercial'" variant="warning">非商用</Badge>
        <!-- CPU 可用性：无独显用户在**选择平台时**就需要知道，不能等下载完才发现 -->
        <Tooltip :content="meta.cpuNote">
          <Badge :variant="meta.cpuCapable ? 'success' : 'outline'" class="gap-1">
            <Cpu class="size-2.5" />{{ meta.cpuCapable ? "支持 CPU" : "需 GPU" }}
          </Badge>
        </Tooltip>
      </div>

      <!-- 显存建议（真实数据；最低信息层级，不表达"门槛"） -->
      <div class="flex items-center gap-1 text-2xs">
        <Info
          class="size-3 shrink-0"
          :class="vramMeets === false ? 'text-warning' : 'text-faint-foreground'"
        />
        <Tooltip :content="vramNote">
          <span
            :class="vramMeets === false ? 'font-medium text-warning' : 'text-faint-foreground'"
          >
            建议 {{ meta.recommendVram }}GB 显存
            <template v-if="store.vramTotalGb !== null && vramMeets === false">
              · 可运行，较慢
            </template>
          </span>
        </Tooltip>
      </div>
    </div>
  </button>
</template>