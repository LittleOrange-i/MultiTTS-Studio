/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { computed } from "vue";
import { cn } from "@/lib/utils";
const { defineProps, withDefaults, } = {};
const props = withDefaults(defineProps(), { interactive: false, variant: "default" });
const variantClass = computed(() => ({
    default: "",
    warning: "border-warning-line",
    danger: "border-destructive-line",
})[props.variant]);
const __VLS_defaults = { interactive: false, variant: "default" };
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
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: (__VLS_unwrap(cn, {})('rounded-[var(--radius-card)] border border-border bg-card text-card-foreground shadow-[var(--shadow-card)]', __VLS_unwrap(variantClass, {}), __VLS_ctx.interactive &&
                'transi-feedback cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring hover:border-border-card-hover hover:shadow-[var(--shadow-raised)] active:translate-y-px active:shadow-none', props.class)) },
        tabindex: (props.interactive ? 0 : undefined),
    });
    var __VLS_0 = {};
    var __VLS_1 = __VLS_0;
    // @ts-ignore
    [cn, variantClass, interactive,];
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
