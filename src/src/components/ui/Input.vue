<script setup lang="ts">
import { cn } from "@/lib/utils";

/**
 * L1 原子层 · Input（v4.0 · TDesign 对齐）
 * TDesign Input：高 32px、圆角 3px、左右内边距 8px；
 * 默认边框 border-default，hover 转品牌色，focus 转品牌色 + 2px 浅色外环。
 */
const props = withDefaults(
  defineProps<{
    class?: string;
    modelValue?: string;
    placeholder?: string;
    readonly?: boolean;
    disabled?: boolean;
    /** 错误态 */
    error?: boolean;
  }>(),
  { readonly: false, disabled: false, error: false },
);
const emit = defineEmits<{ (e: "update:modelValue", v: string): void }>();
</script>

<template>
  <input
    :value="modelValue"
    :placeholder="placeholder"
    :readonly="readonly"
    :disabled="disabled"
    :aria-invalid="error || undefined"
    :class="
      cn(
        'flex h-8 w-full rounded-[var(--radius-control)] border bg-card px-2 text-sm text-foreground transi-feedback placeholder:text-faint-foreground',
        error ? 'border-destructive' : 'border-input hover:border-primary',
        'focus-visible:border-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring',
        readonly && 'bg-muted text-muted-foreground',
        disabled && 'cursor-not-allowed border-border bg-muted text-faint-foreground hover:border-border',
        props.class,
      )
    "
    @input="emit('update:modelValue', ($event.target as HTMLInputElement).value)"
  />
</template>
