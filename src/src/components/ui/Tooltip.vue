<script setup lang="ts">
import { computed } from "vue";
import { cn } from "@/lib/utils";

/** L1 原子层 · Tooltip
 * TDesign 风格：深色浮层 + 小圆角 + 8px 文字；仅透明度过渡，无位移。
 * `block` 用于需要撑满父容器的场景（如侧栏导航项）——
 * 此前固定 `inline-flex` 会让内部 `<a>` 坍缩为内容宽度，导致选中底色无法铺满整行。
 *
 * ## 键盘焦点用 `:focus-visible` 而非 `:focus-within`（v4.6 修复）
 *
 * 此前触发条件是 `group-focus-within`，而 **鼠标点击按钮同样会让它获得焦点** ——
 * 于是点一次之后气泡**永久驻留**、再也收不回去（用户报告："单击后悬浮会一直停留"，
 * 典型场景就是点侧栏折叠按钮，气泡一直挂在旁边）。
 *
 * 改用 `:has(:focus-visible)` 后：
 * - **鼠标点击** → 不匹配 `:focus-visible`（浏览器启发式规则），气泡照常消失；
 * - **键盘 Tab**  → 匹配，气泡正常出现（不牺牲无障碍：键盘用户仍需知道按钮用途）。
 *
 * 用 `:has()` 而不是 `group-focus-visible:` —— 后者的 `&` 指向包装 `<span>`，
 * 而该 span 自身永不可聚焦，条件永不成立。
 */
const props = withDefaults(
  defineProps<{
    content: string;
    side?: "top" | "bottom" | "right";
    /** 撑满父容器宽度（侧栏菜单项等场景必需） */
    block?: boolean;
    class?: string;
  }>(),
  { block: false },
);

const pos = {
  top: "bottom-full left-1/2 -translate-x-1/2 mb-1.5",
  bottom: "top-full left-1/2 -translate-x-1/2 mt-1.5",
  right: "left-full top-1/2 -translate-y-1/2 ml-2",
}[props.side ?? "top"];

const wrapClass = computed(() =>
  cn(
    "group/tt relative",
    props.block ? "block w-full" : "inline-flex",
    // 键盘焦点（非鼠标点击）时显示气泡
    "has-[:focus-visible]:[&>[role=tooltip]]:opacity-100",
    props.class,
  ),
);
</script>

<template>
  <span :class="wrapClass">
    <slot />
    <!-- 悬停与**键盘**聚焦均触发；仅 100ms 透明度过渡，无位移。
         注意：鼠标点击不触发（见组件注释）。 -->
    <span
      role="tooltip"
      :class="
        cn(
          'pointer-events-none absolute z-(--z-tooltip) whitespace-nowrap rounded-[var(--radius-chip)] bg-foreground px-2 py-1 text-2xs text-background opacity-0 transi-fast group-hover/tt:opacity-100',
          pos,
        )
      "
    >
      {{ content }}
    </span>
  </span>
</template>
