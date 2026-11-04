<script setup lang="ts">
import { cn } from "@/lib/utils";

/** L1 原子层 · Card（shadow-card + 圆角语言，§1） */
const props = defineProps<{ class?: string }>();
</script>

<template>
  <div
    :class="
      cn(
        'rounded-xl border border-border bg-card text-card-foreground shadow-[var(--shadow-card)]',
        props.class,
      )
    "
  >
    <slot />
  </div>
</template>
