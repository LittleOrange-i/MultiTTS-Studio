<script setup lang="ts">
import { computed } from "vue";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

/** L1 原子层 · Badge（v1.1 §4.1）
 * 状态列/能力 chips/平台徽标：全部 1px 同色描边，4px 圆角，20px 高
 * 底色由 v1.0 的 15% 透明降到 9% 淡底，避免"软萌马卡龙"观感 */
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
    },
    defaultVariants: { variant: "default" },
  },
);
type BadgeVariants = VariantProps<typeof badgeVariants>;

const props = defineProps<{
  variant?: BadgeVariants["variant"];
  class?: string;
}>();

const classes = computed(() => cn(badgeVariants({ variant: props.variant }), props.class));
</script>

<template>
  <span :class="classes">
    <slot />
  </span>
</template>