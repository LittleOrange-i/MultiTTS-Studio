/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { computed } from "vue";
import { cva } from "class-variance-authority";
import { cn } from "@/lib/utils";
const { defineProps, withDefaults, } = {};
/** L1 原子层 · Badge（v1.1 §4.1 + v2.0 §5.1）
 * 状态列/能力 chips/平台徽标：全部 1px 同色描边，4px 圆角，20px 高
 * 底色由 v1.0 的 15% 透明降到 9% 淡底，避免"软萌马卡龙"观感
 * 可交互徽标（如筛选 chip）：interactive=true 补 hover（描边加深，不位移）；disabled 用中性灰 */
const badgeVariants = cva("inline-flex h-5 items-center gap-1 rounded-[var(--radius-chip)] border px-1.5 text-2xs font-medium whitespace-nowrap", {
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
});
const props = withDefaults(defineProps(), { interactive: false, disabled: false });
const classes = computed(() => cn(badgeVariants({ variant: props.variant, interactive: props.interactive }), props.disabled &&
    "cursor-not-allowed border-border-subtle bg-muted text-faint-foreground hover:border-border-subtle", props.class));
const __VLS_defaults = { interactive: false, disabled: false };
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
    __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
        ...{ class: (__VLS_unwrap(classes, {})) },
    });
    var __VLS_0 = {};
    var __VLS_1 = __VLS_0;
    // @ts-ignore
    [classes,];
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
