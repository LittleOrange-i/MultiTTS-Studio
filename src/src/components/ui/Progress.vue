<script setup lang="ts">
import { computed } from "vue";
import { cn } from "@/lib/utils";

/**
 * L1 原子层 · Progress（v4.0 · TDesign 对齐）
 * TDesign Progress：轨道高 6px、圆角 3px、品牌色填充；
 * 不使用流光/渐变等装饰性动效（等待态由独立的 spinner 承担）。
 */
const props = defineProps<{
  modelValue?: number; // 0-100
  class?: string;
  platform?: "offline" | "gsv" | "index" | "breeze";
  /** 状态：done/running 显示填充；pending 显示灰色等待轨道 */
  status?: "running" | "pending" | "done";
  /** 禁用态：填充转中性灰 */
  disabled?: boolean;
}>();

const pct = computed(() => Math.min(100, Math.max(0, props.modelValue ?? 0)));

/** 填充色：优先平台色；禁用/等待态用中性色 */
const barColor = computed(() => {
  if (props.disabled || props.status === "pending") return "bg-border-strong";
  switch (props.platform) {
    case "gsv":
      return "bg-plat-gsv";
    case "index":
      return "bg-plat-index";
    case "breeze":
      return "bg-plat-breeze";
    default:
      return "bg-primary";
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
    :class="cn('h-1.5 w-full overflow-hidden rounded-[3px] bg-muted', props.class)"
  >
    <div
      :class="cn('h-full rounded-[3px] transition-[width] duration-300 ease-out', barColor)"
      :style="{ width: `${pct}%` }"
    />
  </div>
</template>
