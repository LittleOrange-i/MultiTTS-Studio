<script setup lang="ts">
import { computed } from "vue";
import { cn } from "@/lib/utils";

/** L1 原子层 · Card（v1.1 §4.1 + v2.0 §4/§5）
 * 实体面板三件套：1px 描边 + 彩色双层阴影 + 顶部 1px 内高光（含在 shadow-card 内）
 * interactive=true 才挂 hover/active（静态卡片无悬停反馈，避免"假可点"）
 */
const props = withDefaults(
  defineProps<{
    class?: string;
    /** 可点击卡片：补 hover（提阴影+描边加深）与 active（下压）态 */
    interactive?: boolean;
    /** 危险操作卡：hover/focus 时描边转危险色 */
    variant?: "default" | "warning" | "danger";
  }>(),
  { interactive: false, variant: "default" },
);

const variantClass = computed(
  () =>
    ({
      default: "",
      warning: "border-warning-line",
      danger: "border-destructive-line",
    })[props.variant],
);
</script>

<template>
  <div
    :class="
      cn(
        'rounded-[var(--radius-card)] border border-border bg-card text-card-foreground shadow-[var(--shadow-card)]',
        variantClass,
        interactive &&
          'transi-feedback cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring hover:border-border-card-hover hover:shadow-[var(--shadow-raised)] active:translate-y-px active:shadow-none',
        props.class,
      )
    "
    :tabindex="props.interactive ? 0 : undefined"
  >
    <slot />
  </div>
</template>
