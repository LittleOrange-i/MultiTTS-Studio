<script setup lang="ts">
import { cn } from "@/lib/utils";

/** L1 原子层 · Skeleton（列表加载脉冲，§5 禁止全屏白屏 loading） */
const props = defineProps<{ class?: string }>();
</script>

<template>
  <div :class="cn('animate-pulse rounded-md bg-muted', props.class)" />
</template>
