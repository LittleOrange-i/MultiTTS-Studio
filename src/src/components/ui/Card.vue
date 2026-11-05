<script setup lang="ts">
import { computed } from "vue";
import { cn } from "@/lib/utils";

/**
 * L1 原子层 · Card（v4.0 · TDesign 对齐）
 * TDesign 容器：白底 + 1px 描边 + 6px 圆角，**默认无阴影**
 * （TDesign："视觉层级主要依赖背景、描边和留白，阴影集中用于浮层，不铺满所有卡片"）
 * interactive=true 才挂 hover/active。
 */
const props = withDefaults(
  defineProps<{
    class?: string;
    /** 可点击卡片：补 hover（描边转品牌色）与 active 态 */
    interactive?: boolean;
    /** 语义变体：warning/danger 时描边转对应语义色 */
    variant?: "default" | "warning" | "danger";
  }>(),
  { interactive: false, variant: "default" },
);

const variantClass = computed(
  () =>
    ({
      default: "border-border",
      warning: "border-warning-line",
      danger: "border-destructive-line",
    })[props.variant],
);
</script>

<template>
  <div
    :class="
      cn(
        'rounded-[var(--radius-card)] border bg-card text-card-foreground',
        variantClass,
        interactive &&
          'cursor-pointer transi-feedback focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring hover:border-primary active:bg-primary-soft',
        props.class,
      )
    "
    :tabindex="props.interactive ? 0 : undefined"
  >
    <slot />
  </div>
</template>
