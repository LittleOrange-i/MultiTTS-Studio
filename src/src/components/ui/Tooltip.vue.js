/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { cn } from "@/lib/utils";
const { defineProps, } = {};
const props = defineProps();
const pos = {
    top: "bottom-full left-1/2 -translate-x-1/2 mb-1.5",
    bottom: "top-full left-1/2 -translate-x-1/2 mt-1.5",
    right: "left-full top-1/2 -translate-y-1/2 ml-2",
}[props.side ?? "top"];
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
        ...{ class: (__VLS_unwrap(cn, {})('relative inline-flex group/tt', props.class)) },
    });
    var __VLS_0 = {};
    __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
        role: "tooltip",
        ...{ class: (__VLS_unwrap(cn, {})('pointer-events-none absolute z-(--z-tooltip) whitespace-nowrap rounded-[var(--radius-control)] border border-border-strong bg-popover px-2 py-1 text-2xs text-popover-foreground shadow-[var(--shadow-pop)] opacity-0 transi-fast group-hover/tt:opacity-100 group-focus-within/tt:opacity-100', __VLS_unwrap(pos, {}))) },
    });
    (__VLS_ctx.content);
    var __VLS_1 = __VLS_0;
    // @ts-ignore
    [cn, cn, pos, content,];
    return {
        __VLS_Slots: {},
    };
};
void [__VLS_template, {}];
const __VLS_base = (await import('vue')).defineComponent({
    __typeProps: {},
});
const __VLS_export = {};
export default {};
