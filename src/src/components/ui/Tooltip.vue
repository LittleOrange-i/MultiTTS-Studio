<script setup lang="ts">
import { cn } from "@/lib/utils";

/** L1 原子层 · Tooltip（z-80 最高层永不遮挡交互，§3）
 * Tauri WebView 环境轻量实现：CSS 悬浮气泡 */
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
    <span
      :class="
        cn(
          'pointer-events-none absolute z-(--z-tooltip) whitespace-nowrap rounded-md border border-border bg-popover px-2 py-1 text-2xs text-popover-foreground shadow-[var(--shadow-pop)] opacity-0 transi-feedback group-hover/tt:opacity-100',
          pos,
        )
      "
    >
      {{ content }}
    </span>
  </span>
</template>
