<script setup lang="ts">
import { computed } from "vue";
import { cn } from "@/lib/utils";

/** L1 原子层 · Tooltip
 * TDesign 风格：深色浮层 + 小圆角 + 8px 文字；仅透明度过渡，无位移。
 * `block` 用于需要撑满父容器的场景（如侧栏导航项）——
 * 此前固定 `inline-flex` 会让内部 `<a>` 坍缩为内容宽度，导致选中底色无法铺满整行。 */
const props = withDefaults(
  defineProps<{
    content: string;
    side?: "top" | "bottom" | "right";
    /** 撑满父容器宽度（侧栏菜单项等场景必需） */
    block?: boolean;
    class?: string;
  }>(),
  { block: false },
);

const pos = {
  top: "bottom-full left-1/2 -translate-x-1/2 mb-1.5",
  bottom: "top-full left-1/2 -translate-x-1/2 mt-1.5",
  right: "left-full top-1/2 -translate-y-1/2 ml-2",
}[props.side ?? "top"];

const wrapClass = computed(() =>
  cn("group/tt relative", props.block ? "block w-full" : "inline-flex", props.class),
);
</script>

<template>
  <span :class="wrapClass">
    <slot />
    <!-- 悬停与键盘聚焦均触发；仅 100ms 透明度过渡，无位移 -->
    <span
      role="tooltip"
      :class="
        cn(
          'pointer-events-none absolute z-(--z-tooltip) whitespace-nowrap rounded-[var(--radius-chip)] bg-foreground px-2 py-1 text-2xs text-background opacity-0 transi-fast group-hover/tt:opacity-100 group-focus-within/tt:opacity-100',
          pos,
        )
      "
    >
      {{ content }}
    </span>
  </span>
</template>
