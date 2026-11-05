<script setup lang="ts">
import { computed } from "vue";
import { cva, type VariantProps } from "class-variance-authority";
import { Loader2 } from "lucide-vue-next";
import { cn } from "@/lib/utils";

/**
 * L1 原子层 · Button（v4.0 · TDesign 对齐）
 *
 * TDesign Button 规格：
 * - 高度 32px（medium）/ 24px（small）/ 40px（large）
 * - 水平内边距 16px（medium）/ 8px（small）
 * - 圆角 3px
 * - **纯色实底填充，无描边、无内高光、无阴影**（这是与 v1.1~v3.0 最大差异：
 *   此前叠了 1px 深色描边 + 顶部内高光，在深色底上形成"双层边框"观感，已全部移除）
 * - 状态：hover 提亮一档 / active 压深一档 / disabled 弱化底色与文字
 * - theme：primary（品牌色实底）/ default（中性组件底）/ danger / light（浅色底）
 * - variant：base（实心）/ outline（线框）/ text（文字）
 */
const buttonVariants = cva(
  "inline-flex select-none items-center justify-center gap-1.5 whitespace-nowrap rounded-[var(--radius-control)] text-sm font-medium transi-feedback focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:pointer-events-none disabled:cursor-not-allowed [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        // primary：品牌色实底（TDesign button--theme-primary variant--base）
        primary: "bg-primary text-primary-foreground hover:bg-primary-hover active:bg-primary-active",
        // default：中性组件底 + 主文本色（TDesign button--theme-default）
        default: "bg-muted text-foreground hover:bg-accent active:bg-border",
        // outline：白底 + 描边（TDesign button--variant-outline）
        outline:
          "border border-border-strong bg-card text-foreground hover:border-primary hover:text-primary active:bg-primary-soft",
        // dashed：虚线描边（用于"新建/添加"占位）
        dashed:
          "border border-dashed border-border-strong bg-card text-muted-foreground hover:border-primary hover:text-primary",
        // text：文字按钮（无边框无底色）
        text: "bg-transparent text-primary hover:bg-primary-soft active:bg-primary-soft",
        // danger：错误色实底
        destructive:
          "bg-destructive text-destructive-foreground hover:bg-destructive-hover active:bg-destructive-active",
      },
      size: {
        // TDesign：medium 32px / small 24px / large 40px
        default: "h-8 px-4",
        sm: "h-6 px-2 text-xs",
        lg: "h-10 px-5",
        icon: "size-8 px-0",
      },
      block: {
        true: "w-full",
        false: "",
      },
    },
    defaultVariants: { variant: "primary", size: "default", block: false },
  },
);
type ButtonVariants = VariantProps<typeof buttonVariants>;

const props = withDefaults(
  defineProps<{
    variant?: ButtonVariants["variant"];
    size?: ButtonVariants["size"];
    /** 撑满父容器宽度 */
    block?: boolean;
    /** 加载态：显示 spinner 并阻断交互 */
    loading?: boolean;
    disabled?: boolean;
    class?: string;
  }>(),
  { loading: false, disabled: false, block: false },
);

const isDisabled = computed(() => props.disabled || props.loading);

const classes = computed(() =>
  cn(
    buttonVariants({ variant: props.variant, size: props.size, block: props.block }),
    // 禁用态：TDesign 用弱化底色 + 弱化文字，不做整块半透明
    isDisabled.value &&
      "bg-muted text-faint-foreground hover:bg-muted active:bg-muted",
    props.loading && "cursor-wait",
    props.class,
  ),
);
</script>

<template>
  <button :class="classes" :disabled="isDisabled" :aria-busy="loading || undefined">
    <Loader2 v-if="loading" class="size-4 anim-spin" />
    <slot />
  </button>
</template>
