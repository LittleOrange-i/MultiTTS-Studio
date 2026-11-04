<script setup lang="ts">
import { cn } from "@/lib/utils";

/** L1 原子层 · Input（v1.1 §4.1）
 * 32px 高、白底、1px 描边、6px 圆角、内阴影；focus 2px 实线环 */
const props = defineProps<{ class?: string; modelValue?: string; placeholder?: string }>();
const emit = defineEmits<{ (e: "update:modelValue", v: string): void }>();
</script>

<template>
  <input
    :value="modelValue"
    :placeholder="placeholder"
    :class="
      cn(
        'flex h-8 w-full rounded-[var(--radius-control)] border border-input bg-card px-2.5 text-sm text-foreground shadow-[inset_0_1px_2px_rgb(0_0_0/0.04)] transi-feedback placeholder:text-faint-foreground hover:border-border-hover focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring disabled:cursor-not-allowed disabled:border-border-subtle disabled:bg-muted disabled:text-faint-foreground',
        props.class,
      )
    "
    @input="emit('update:modelValue', ($event.target as HTMLInputElement).value)"
  />
</template>