<script setup lang="ts">
import { computed } from "vue";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

/**
 * L1 原子层 · Badge / Tag（v4.0 · TDesign 对齐）
 * TDesign Tag：默认**浅色底 + 同色文字**，无描边（描边仅用于 outline 变体）；
 * 高度 22px、圆角 3px、内边距 8px、12px 字号。
 * 语义色仅承担对应语义（不拿成功绿/警告橙做装饰）。
 *
 * ## 关于 `interactive` / `disabled`
 *
 * 这两个属性来自 UI 设计方案 v2.0 §5.1「Badge 补 hover/disabled」，
 * 属**规格交付物**，当前业务侧尚无调用方（21 处 `<Badge>` 全部为静态徽标）。
 * 保留原因：v2.0 §5 的四态矩阵是已确认的设计基线，删除后回加属无效往返。
 * 若后续确认不再需要可交互徽标，应连同 `--variant` 的交互态一并移除。
 */
const badgeVariants = cva(
  "inline-flex h-[22px] items-center gap-1 rounded-[var(--radius-control)] px-2 text-xs font-normal whitespace-nowrap",
  {
    variants: {
      variant: {
        // 默认：中性组件底（TDesign tag--theme-default）
        default: "bg-muted text-muted-foreground",
        // 兼容别名：旧代码使用 variant="secondary" 表示中性徽标
        secondary: "bg-muted text-muted-foreground",
        // 品牌浅色底（TDesign tag--theme-primary variant--light）
        primary: "bg-primary-soft text-primary",
        success: "bg-success-soft text-success",
        warning: "bg-warning-soft text-warning",
        destructive: "bg-destructive-soft text-destructive",
        // 线框变体
        outline: "border border-border-strong text-muted-foreground",
      },
    },
    defaultVariants: { variant: "default" },
  },
);
type BadgeVariants = VariantProps<typeof badgeVariants>;

const props = withDefaults(
  defineProps<{
    variant?: BadgeVariants["variant"];
    interactive?: boolean;
    disabled?: boolean;
    class?: string;
  }>(),
  { interactive: false, disabled: false },
);

const classes = computed(() =>
  cn(
    badgeVariants({ variant: props.variant }),
    props.interactive &&
      "cursor-pointer transi-fast hover:opacity-80 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
    props.disabled && "cursor-not-allowed opacity-50",
    props.class,
  ),
);
</script>

<template>
  <span :class="classes">
    <slot />
  </span>
</template>
