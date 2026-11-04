<script setup lang="ts">
import { cn } from "@/lib/utils";

/** L1 原子层 · Skeleton（v1.1 §4.1）
 * 4px 圆角 + 中性灰底 + 透明度脉冲（不做渐变扫光） */
const props = defineProps<{ class?: string }>();
</script>

<template>
  <div :class="cn('animate-pulse rounded-[var(--radius-chip)] bg-muted', props.class)" />
</template>