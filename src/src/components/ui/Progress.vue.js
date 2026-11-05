/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { computed } from "vue";
import { cn } from "@/lib/utils";
const { defineProps, } = {};
const props = defineProps();
const pct = computed(() => Math.min(100, Math.max(0, props.modelValue ?? 0)));
const barColor = computed(() => {
    if (props.disabled)
        return "bg-border-strong";
    switch (props.platform) {
        case "gsv":
            return "bg-plat-gsv";
        case "index":
            return "bg-plat-index";
        case "breeze":
            return "bg-plat-breeze";
        default:
            return "bg-plat-offline";
    }
});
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
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        role: "progressbar",
        'aria-valuenow': (__VLS_unwrap(pct, {})),
        'aria-valuemin': "0",
        'aria-valuemax': "100",
        'aria-disabled': (__VLS_ctx.disabled || undefined),
        ...{ class: (__VLS_unwrap(cn, {})('relative h-1.5 w-full overflow-hidden rounded-[3px] border border-border-subtle bg-muted shadow-[inset_0_1px_2px_rgb(0_0_0/0.10)]', __VLS_ctx.status === 'pending' && !__VLS_ctx.disabled && 'progress-indeterminate border-0', __VLS_ctx.disabled && 'opacity-70', props.class)) },
    });
    if (__VLS_ctx.status !== 'pending' || __VLS_ctx.disabled) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.div)({
            ...{ class: (__VLS_unwrap(cn, {})('relative h-full overflow-hidden rounded-[2px] shadow-[inset_0_1px_0_rgb(255_255_255/0.35)] transition-[width] duration-300 ease-out', __VLS_unwrap(barColor, {}), __VLS_ctx.status === 'running' && !__VLS_ctx.disabled && 'progress-shimmer')) },
            ...{ style: ({ width: `${__VLS_unwrap(pct, {})}%` }) },
        });
    }
    // @ts-ignore
    [pct, pct, disabled, disabled, disabled, disabled, disabled, cn, cn, status, status, status, barColor,];
    return {};
};
void [__VLS_template];
const __VLS_export = (await import('vue')).defineComponent({
    __typeProps: {},
});
export default {};
