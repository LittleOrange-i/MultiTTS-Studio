<script setup lang="ts">
import { computed } from "vue";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

/**
 * L1 原子层 · Button（v1.1 §4.1）
 * 主按钮唯一实色；次按钮描边；危险 destructive 实色
 * 按压用 translateY(1px) 表达"按下去"，禁用 scale 缩放
 */
const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-[var(--radius-control)] border text-sm font-medium transi-feedback focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring disabled:pointer-events-none disabled:cursor-not-allowed disabled:border-border-subtle disabled:bg-muted disabled:text-faint-foreground disabled:shadow-none [&_svg]:size-4 [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        // 主按钮：实色 + 1px 深描边 + 顶部内高光
        default:
          "border-primary-active bg-primary text-primary-foreground shadow-[var(--shadow-control)] hover:bg-primary-hover hover:border-primary-hover active:bg-primary-active active:translate-y-px active:shadow-none",
        // 次按钮：白底描边 + 内高光
        outline:
          "border-input bg-card text-foreground shadow-[var(--shadow-control)] hover:border-border-hover hover:bg-accent-subtle active:translate-y-px active:bg-accent active:shadow-none",
        // 幽灵：仍必须有 hover 实体底色，不做"只变色"
        ghost:
          "border-transparent bg-transparent text-foreground hover:border-border-subtle hover:bg-accent-subtle active:bg-accent",
        destructive:
          "border-destructive-active bg-destructive text-destructive-foreground shadow-[var(--shadow-control)] hover:bg-destructive-hover hover:border-destructive-hover active:bg-destructive-active active:translate-y-px active:shadow-none",
        link: "border-transparent bg-transparent text-primary underline-offset-4 hover:underline",
      },
      size: {
        default: "h-8 px-3",
        sm: "h-7 px-2.5 text-xs",
        lg: "h-9 px-4",
        icon: "size-8",
      },
    },
    defaultVariants: { variant: "default", size: "default" },
  },
);
type ButtonVariants = VariantProps<typeof buttonVariants>;

const props = defineProps<{
  variant?: ButtonVariants["variant"];
  size?: ButtonVariants["size"];
  class?: string;
}>();

const classes = computed(() =>
  cn(buttonVariants({ variant: props.variant, size: props.size }), props.class),
);
</script>

<template>
  <button :class="classes">
    <slot />
  </button>
</template>