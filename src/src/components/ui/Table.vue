<script setup lang="ts">
import { cn } from "@/lib/utils";

/**
 * L1 原子层 · Table（v4.0 · TDesign 对齐）
 * TDesign Table：白色容器 + 1px 描边 + 6px 圆角，**无阴影**；
 * 表头底 #f5f5f5（比容器略深）、行高 48px（基础）/ 36px（紧凑）、
 * 行 hover 用中性 hover 底；选中行用品牌浅色底。
 */
const props = withDefaults(
  defineProps<{
    class?: string;
    /** 紧凑行高 36px（默认 48px） */
    compact?: boolean;
  }>(),
  { compact: false },
);
</script>

<template>
  <!-- 表格容器：白底 + 1px 描边 + 6px 圆角（无阴影，TDesign 阴影只用于浮层） -->
  <div
    :class="
      cn(
        'overflow-hidden rounded-[var(--radius-card)] border border-border bg-card',
        props.compact && 'compact',
        props.class,
      )
    "
  >
    <table class="w-full border-collapse text-sm">
      <slot />
    </table>
  </div>
</template>

<style scoped>
/* 表头：TDesign 用中性浅底 + 次级文字色 */
:deep(thead tr) {
  height: 40px;
  background: var(--color-muted);
  text-align: left;
}
:deep(thead th) {
  padding: 0 16px;
  font-size: var(--text-sm);
  font-weight: 500;
  color: var(--color-muted-foreground);
  white-space: nowrap;
}

/* 行：48px（TDesign 基础），分隔线用最浅描边，hover 中性底 */
:deep(tbody tr) {
  height: 48px;
  border-top: 1px solid var(--color-border-subtle);
  transition: background-color var(--dur-fast) var(--ease-fluent);
}
:deep(tbody tr:hover) {
  background: var(--color-muted);
}
:deep(tbody td) {
  padding: 0 16px;
  color: var(--color-foreground);
}

/* 紧凑模式：36px 行高（数据密集场景） */
.compact :deep(thead tr) {
  height: 36px;
}
.compact :deep(tbody tr) {
  height: 36px;
}
.compact :deep(thead th),
.compact :deep(tbody td) {
  padding: 0 12px;
}

/* 选中行：品牌浅色底（TDesign 选中态不用左侧色条，改用整行底色） */
:deep(tbody tr[data-selected="true"]) {
  background: var(--color-primary-soft);
}
:deep(tbody tr[data-selected="true"]:hover) {
  background: var(--color-primary-soft);
}

/* 禁用行 */
:deep(tbody tr[data-disabled="true"]) {
  color: var(--color-faint-foreground);
  cursor: not-allowed;
}
</style>
