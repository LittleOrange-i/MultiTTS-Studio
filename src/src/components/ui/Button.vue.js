/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { computed } from "vue";
import { cva } from "class-variance-authority";
import { Loader2 } from "lucide-vue-next";
import { cn } from "@/lib/utils";
const { defineProps, withDefaults, } = {};
/**
 * L1 原子层 · Button（v1.1 §4.1 + v2.0 §5 四态矩阵）
 * 四态：默认 / 悬停（实底+描边加深，不位移）/ 激活（translateY(1px)+去外影）/ 禁用（中性灰，非半透明）
 * 补充态：focus-visible（2px 实线环）/ loading（spinner + 自动禁用交互）
 * 主按钮内高光 .18 表达"顶面受光"（v2.0 §4）
 */
const buttonVariants = cva("inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-[var(--radius-control)] border text-sm font-medium transi-feedback focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring disabled:pointer-events-none disabled:cursor-not-allowed disabled:border-border-subtle disabled:bg-muted disabled:text-faint-foreground disabled:shadow-none [&_svg]:size-4 [&_svg]:shrink-0", {
    variants: {
        variant: {
            // 主按钮：实色 + 1px 深描边 + 顶部内高光
            default: "border-primary-active bg-primary text-primary-foreground shadow-[var(--shadow-control),var(--shadow-inset-primary)] hover:bg-primary-hover hover:border-primary-hover hover:shadow-[var(--shadow-raised)] active:bg-primary-active active:translate-y-px active:shadow-none",
            // 次按钮：白底描边 + 内高光
            outline: "border-input bg-card text-foreground shadow-[var(--shadow-control)] hover:border-border-hover hover:bg-accent-subtle active:translate-y-px active:bg-accent active:shadow-none",
            // 幽灵：仍必须有 hover 实体底色，不做"只变色"
            ghost: "border-transparent bg-transparent text-foreground hover:border-border-subtle hover:bg-accent-subtle active:bg-accent",
            destructive: "border-destructive-active bg-destructive text-destructive-foreground shadow-[var(--shadow-control),var(--shadow-inset-primary)] hover:bg-destructive-hover hover:border-destructive-hover active:bg-destructive-active active:translate-y-px active:shadow-none",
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
});
const props = withDefaults(defineProps(), { loading: false, disabled: false });
const isDisabled = computed(() => props.disabled || props.loading);
const classes = computed(() => cn(buttonVariants({ variant: props.variant, size: props.size }), props.loading && "cursor-wait", props.class));
const __VLS_defaults = { loading: false, disabled: false };
void __VLS_defaults;
const __VLS_ctx = {
    ...{},
    ...{},
    ...{},
};
let __VLS_components;
let __VLS_intrinsics;
let __VLS_directives;
void __VLS_ctx, __VLS_components, __VLS_intrinsics, __VLS_directives;
const __VLS_template = () => {
    __VLS_asFunctionalElement1(__VLS_intrinsics.button, __VLS_intrinsics.button)({
        ...{ class: (__VLS_unwrap(classes, {})) },
        disabled: (__VLS_unwrap(isDisabled, {})),
        'aria-busy': (__VLS_ctx.loading || undefined),
    });
    if (__VLS_ctx.loading) {
        let __VLS_0;
        /** @ts-ignore @type { | typeof Loader2} */
        Loader2;
        // @ts-ignore
        const __VLS_1 = __VLS_asFunctionalComponent1(__VLS_0, new __VLS_0({
            // @ts-ignore
            ...{ class: "size-4 animate-spin" },
        }));
        const __VLS_2 = __VLS_1({
            ...{ class: "size-4 animate-spin" },
        }, ...__VLS_functionalComponentArgsRest(__VLS_1));
        /** @type {__VLS_StyleScopedClasses['size-4']} */ ;
        /** @type {__VLS_StyleScopedClasses['animate-spin']} */ ;
    }
    var __VLS_5 = {};
    var __VLS_6 = __VLS_5;
    // @ts-ignore
    [classes, isDisabled, loading, loading,];
    return {
        __VLS_Slots: {},
    };
};
void [__VLS_template, {}];
const __VLS_base = (await import('vue')).defineComponent({
    __defaults: __VLS_defaults,
    __typeProps: {},
});
const __VLS_export = {};
export default {};
