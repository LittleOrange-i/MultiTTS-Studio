<script setup lang="ts">
import { ref } from "vue";
import { cn } from "@/lib/utils";

/**
 * L1 原子层 · Input（v4.0 · TDesign 对齐）
 * TDesign Input：高 32px、圆角 3px、左右内边距 8px；
 * 默认边框 border-default，hover 转品牌色，focus 转品牌色 + 2px 浅色外环。
 *
 * ## v4.1 变更：暴露 `focus()` / `select()`
 *
 * 此前 `<Input ref="x">` 拿到的是**组件实例**而非内部 `<input>`，
 * 导致「⌘F 聚焦搜索框」这类需求无法实现。
 * 现通过 `defineExpose` 对外暴露聚焦方法，**根元素仍是 `<input>` 本身**，
 * 因此 `class` 的语义（作用于 input）对所有既有调用点保持不变 ——
 * 例如 `class="pl-8"`（左侧留出图标位）、`class="flex-1"`（在 flex 行内伸展）
 * 都无需改动调用方。
 *
 * 注：错误提示文案未实现 —— TDesign 要求在控件下方渲染 11px 红字，
 * 而本项目当前无任何调用方使用（仅 `error` 布尔态用于描边变色）。
 * 按「不提供无消费方的 API」原则，此处只保留 `error` 描边态。
 */
const props = withDefaults(
  defineProps<{
    class?: string;
    modelValue?: string;
    placeholder?: string;
    readonly?: boolean;
    disabled?: boolean;
    /** 错误态：描边转 destructive */
    error?: boolean;
  }>(),
  { readonly: false, disabled: false, error: false },
);

const emit = defineEmits<{ (e: "update:modelValue", v: string): void }>();

/** 内部原生 input 元素 */
const el = ref<HTMLInputElement | null>(null);

/** 聚焦输入框（供全局 ⌘F 等场景调用） */
function focus() {
  el.value?.focus();
}

/** 聚焦并全选（便于直接覆盖输入） */
function select() {
  el.value?.focus();
  el.value?.select();
}

defineExpose({ el, focus, select });
</script>

<template>
  <input
    ref="el"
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
