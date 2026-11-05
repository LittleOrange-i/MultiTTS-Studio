<script setup lang="ts">
import { computed } from "vue";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

/** L1 原子层 · Badge（v1.1 §4.1 + v2.0 §5.1）
 * 状态列/能力 chips/平台徽标：全部 1px 同色描边，4px 圆角，20px 高
 * 底色由 v1.0 的 15% 透明降到 9% 淡底，避免"软萌马卡龙"观感
 * 可交互徽标（如筛选 chip）：interactive=true 补 hover（描边加深，不位移）；disabled 用中性灰 */
const badgeVariants = cva(
  "inline-flex h-5 items-center gap-1 rounded-[var(--radius-chip)] border px-1.5 text-2xs font-medium whitespace-nowrap",
  {
    variants: {
      variant: {
        default: "border-success-line bg-success-soft text-primary",
        secondary: "border-border bg-muted text-muted-foreground",
        success: "border-success-line bg-success-soft text-success",
        warning: "border-warning-line bg-warning-soft text-warning",
        destructive: "border-destructive-line bg-destructive-soft text-destructive",
        outline: "border-border bg-card text-muted-foreground",
      },
      interactive: {
        true: "transi-fast cursor-pointer hover:border-border-hover active:bg-accent focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring",
        false: "",
      },
    },
    defaultVariants: { variant: "default", interactive: false },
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
    badgeVariants({ variant: props.variant, interactive: props.interactive }),
    props.disabled &&
      "cursor-not-allowed border-border-subtle bg-muted text-faint-foreground hover:border-border-subtle",
    props.class,
  ),
);
</script>

<template>
  <span :class="classes">
    <slot />
  </span>
</template>