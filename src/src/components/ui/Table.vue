<script setup lang="ts">
import { cn } from "@/lib/utils";

/**
 * L1 原子层 · Table（v2.0 §6.1 P0 新增）
 * TDesign 对齐：容器卡片化（1px 描边 + 彩色双层阴影 + 10px 圆角）
 * 表头凹陷（底 #F7F7F7，比卡片浅一档）+ 36px 行高 + hover 实底
 * 行四态：默认 / hover(#F7F7F7) / selected(主色淡底 + 左侧 3px 主色条) / disabled(灰字)
 * 本组件为「表现壳」：列定义与数据由调用方传入（P1 的 MaterialTable 在此之上加虚拟滚动）
 */
const props = withDefaults(
  defineProps<{
    class?: string;
  }>(),
  {},
);
</script>

<template>
  <!-- 表格容器：卡片三件套 + 隐藏溢出保证圆角裁切 -->
  <div
    :class="
      cn(
        'overflow-hidden rounded-[var(--radius-card)] border border-border bg-card shadow-[var(--shadow-card)]',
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
/* 表头：凹陷底 + 11px/600 + 下描边（v1.1 §5.4） */
:deep(thead tr) {
  height: 32px;
  background: var(--color-accent-subtle);
  border-bottom: 1px solid var(--color-border);
  text-align: left;
}
:deep(thead th) {
  padding: 0 12px;
  font-size: var(--text-2xs);
  font-weight: 600;
  color: var(--color-muted-foreground);
  white-space: nowrap;
}

/* 行：36px 行高 + 细分隔线 + hover 实底（禁用斑马纹，v1.0 §4.4） */
:deep(tbody tr) {
  height: 36px;
  border-bottom: 1px solid var(--color-border-subtle);
  transition:
    background-color var(--dur-fast) var(--ease-fluent),
    box-shadow var(--dur-fast) var(--ease-fluent);
}
:deep(tbody tr:last-child) {
  border-bottom: 0;
}
:deep(tbody tr:hover) {
  background: var(--color-accent-subtle);
}
:deep(tbody td) {
  padding: 0 12px;
  color: var(--color-foreground);
}

/* 选中行：主色淡底 + 左侧 3px 主色指示条 */
:deep(tbody tr[data-selected="true"]) {
  background: var(--color-primary-soft);
  box-shadow: inset 3px 0 0 0 var(--color-primary);
}

/* 禁用行 */
:deep(tbody tr[data-disabled="true"]) {
  color: var(--color-faint-foreground);
  cursor: not-allowed;
}
:deep(tbody tr[data-disabled="true"]:hover) {
  background: transparent;
}
</style>
