<script setup lang="ts">
import { cn } from "@/lib/utils";

/** L1 原子层 · Card（v1.1 §4.1）
 * 实体面板三件套：1px 描边 + 双层阴影 + 顶部 1px 内高光（含在 shadow-card 内） */
const props = defineProps<{ class?: string }>();
</script>

<template>
  <div
    :class="
      cn(
        'rounded-[var(--radius-card)] border border-border bg-card text-card-foreground shadow-[var(--shadow-card)]',
        props.class,
      )
    "
  >
    <slot />
  </div>
</template>