<script setup lang="ts">
import { cn } from "@/lib/utils";

/** L1 原子层 · Input（v1.1 §4.1 + v2.0 §5 四态矩阵）
 * 32px 高、白底、1px 描边、6px 圆角、内阴影
 * 四态：默认 / 悬停（描边加深）/ 聚焦（2px 实线环）/ 禁用（中性灰+not-allowed）
 * 补充态：readonly（浅底，无描边响应）/ error（危险描边 + 下方提示位）
 */
const props = withDefaults(
  defineProps<{
    class?: string;
    modelValue?: string;
    placeholder?: string;
    readonly?: boolean;
    disabled?: boolean;
    /** 错误态：描边转危险色（v2.0 §5.1） */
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
        'flex h-8 w-full rounded-[var(--radius-control)] border bg-card px-2.5 text-sm text-foreground shadow-[inset_0_1px_2px_rgb(0_0_0/0.04)] transi-feedback placeholder:text-faint-foreground',
        error
          ? 'border-destructive hover:border-destructive focus-visible:outline-destructive'
          : 'border-input hover:border-border-hover focus-visible:outline-ring',
        'focus-visible:outline-2 focus-visible:outline-offset-0',
        readonly && 'bg-accent-subtle text-muted-foreground',
        disabled &&
          'cursor-not-allowed border-border-subtle bg-muted text-faint-foreground',
        props.class,
      )
    "
    @input="emit('update:modelValue', ($event.target as HTMLInputElement).value)"
  />
</template>
