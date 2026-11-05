<script setup lang="ts">
import { computed } from "vue";
import { cn } from "@/lib/utils";

/** L1 原子层 · Progress（v1.1 §4.1 + v1.2 动效）
 * 轨道 6px + 内阴影，3px 圆角（非 rounded-full）；填充带顶部高光
 * running：流光光带表达"进行中"；pending：不确定轨道流光 */
const props = defineProps<{
  modelValue?: number; // 0-100
  class?: string;
  platform?: "offline" | "gsv" | "index" | "breeze";
  /** 状态驱动动效：running=流光 / pending=不确定轨道 / done=静止 */
  status?: "running" | "pending" | "done";
  /** 禁用态：填充降为中性灰，去流光（v2.0 §5.1） */
  disabled?: boolean;
}>();

const pct = computed(() => Math.min(100, Math.max(0, props.modelValue ?? 0)));
const barColor = computed(() => {
  if (props.disabled) return "bg-border-strong";
  switch (props.platform) {
    case "gsv":
      return "bg-plat-gsv";
    case "index":
      return "bg-plat-index";
    case "breeze":
      return "bg-plat-breeze";
    default:
      return "bg-plat-offline";
  }
});
</script>

<template>
  <div
    role="progressbar"
    :aria-valuenow="pct"
    aria-valuemin="0"
    aria-valuemax="100"
    :aria-disabled="disabled || undefined"
    :class="
      cn(
        'relative h-1.5 w-full overflow-hidden rounded-[3px] border border-border-subtle bg-muted shadow-[inset_0_1px_2px_rgb(0_0_0/0.10)]',
        status === 'pending' && !disabled && 'progress-indeterminate border-0',
        disabled && 'opacity-70',
        props.class,
      )
    "
  >
    <!-- 填充条：宽度变化 300ms 减速过渡；运行态叠加流光（禁用态关闭） -->
    <div
      v-if="status !== 'pending' || disabled"
      :class="
        cn(
          'relative h-full overflow-hidden rounded-[2px] shadow-[inset_0_1px_0_rgb(255_255_255/0.35)] transition-[width] duration-300 ease-out',
          barColor,
          status === 'running' && !disabled && 'progress-shimmer',
        )
      "
      :style="{ width: `${pct}%` }"
    />
  </div>
</template>