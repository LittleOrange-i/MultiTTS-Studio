<script setup lang="ts">
import { cn } from "@/lib/utils";

/** L1 原子层 · Tooltip（v1.1 §4.1 / §3 z-80）
 * 白底 + 1px 描边 + 6px 圆角 + 双层阴影；仅 100ms 透明度过渡，无位移动画 */
const props = defineProps<{
  content: string;
  side?: "top" | "bottom" | "right";
  class?: string;
}>();

const pos = {
  top: "bottom-full left-1/2 -translate-x-1/2 mb-1.5",
  bottom: "top-full left-1/2 -translate-x-1/2 mt-1.5",
  right: "left-full top-1/2 -translate-y-1/2 ml-2",
}[props.side ?? "top"];
</script>

<template>
  <span :class="cn('relative inline-flex group/tt', props.class)">
    <slot />
    <!-- 悬停与键盘聚焦均触发（v2.0 §5.1）：仅 100ms 透明度过渡，无位移 -->
    <span
      role="tooltip"
      :class="
        cn(
          'pointer-events-none absolute z-(--z-tooltip) whitespace-nowrap rounded-[var(--radius-control)] border border-border-strong bg-popover px-2 py-1 text-2xs text-popover-foreground shadow-[var(--shadow-pop)] opacity-0 transi-fast group-hover/tt:opacity-100 group-focus-within/tt:opacity-100',
          pos,
        )
      "
    >
      {{ content }}
    </span>
  </span>
</template>