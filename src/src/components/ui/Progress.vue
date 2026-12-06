<script setup lang="ts">
import { computed } from "vue";
import { cn } from "@/lib/utils";

/**
 * L1 原子层 · Progress（v4.0 · TDesign 对齐；v4.3 增加不确定态）
 * TDesign Progress：轨道高 6px、圆角 3px、品牌色填充；
 * 不使用流光/渐变等装饰性动效（等待态由独立的 spinner 承担）。
 *
 * ## v4.3：`indeterminate`（不确定进度）
 *
 * 安装依赖时，很多项**只知道"在下载"而不知道百分比**（uv 只给出最终体积，
 * 中途不报进度）。此前只能显示 0% 的空轨道，用户误以为卡住。
 *
 * 该态用**一条滑动的色块**表达"正在进行、进度未知"，与"0% 没开始"明确区分：
 * - 只用 `transform: translateX()` 驱动（合成层友好，不重排）；
 * - 尊重 `prefers-reduced-motion`（降级为静态半宽填充，不做无限动画）。
 */
const props = defineProps<{
  modelValue?: number; // 0-100
  class?: string;
  platform?: "offline" | "gsv" | "index" | "dots" | "breeze" | "asr";
  /** 状态：done/running 显示填充；pending 显示灰色等待轨道 */
  status?: "running" | "pending" | "done";
  /** 禁用态：填充转中性灰 */
  disabled?: boolean;
  /**
   * 不确定进度：进度未知但确实在进行中。
   * 传入时忽略 `modelValue`，显示滑动色块而非定值填充。
   */
  indeterminate?: boolean;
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
    :aria-valuenow="indeterminate ? undefined : pct"
    :aria-valuemin="indeterminate ? undefined : 0"
    :aria-valuemax="indeterminate ? undefined : 100"
    :aria-disabled="disabled || undefined"
    :aria-busy="indeterminate || undefined"
    :class="cn('h-1.5 w-full overflow-hidden rounded-[3px] bg-muted', props.class)"
  >
    <!-- 不确定态：呼吸式满宽填充（始终可见，表达"进行中但进度未知"） -->
    <div
      v-if="indeterminate && !disabled"
      :class="cn('indeterminate-bar h-full w-full rounded-[3px]', barColor)"
    />
    <!-- 确定态：按百分比填充 -->
    <div
      v-else
      :class="cn('h-full rounded-[3px] transition-[width] duration-300 ease-out', barColor)"
      :style="{ width: `${pct}%` }"
    />
  </div>
</template>

<style scoped>
/*
 * 不确定态：**呼吸式满宽填充**。
 *
 * 为什么不用"滑动色块"（更常见的 indeterminate 样式）：
 * 滑动条有相当长的时间处于容器之外（本实现往返约占 40% 行程在可视区外），
 * 多个条同时启动还会相位同步 —— 实测截图里 5 个进行中的条**全部恰好不可见**，
 * 读起来就是"卡住了"，恰好与"正在进行"的意图相反。
 *
 * 呼吸式（透明度脉冲）**始终占据整条轨道**，任何时刻截图都能读到"这条在动"，
 * 且与本项目 Skeleton 的呼吸动效同源（见 tokens.css `.anim-breathe`），语言一致。
 * 只改 `opacity`（合成层友好，不重排）。
 */
@keyframes progress-breathe {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.45;
  }
}
.indeterminate-bar {
  animation: progress-breathe 1.5s ease-in-out infinite;
}
/* 尊重系统"减少动态效果"：静态显示（不再脉冲） */
@media (prefers-reduced-motion: reduce) {
  .indeterminate-bar {
    animation: none;
    opacity: 0.7;
  }
}
</style>
