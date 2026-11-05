/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { computed } from "vue";
import { ShieldCheck, ShieldAlert } from "lucide-vue-next";
import { cn } from "@/lib/utils";
const { defineProps, withDefaults, } = {};
const props = withDefaults(defineProps(), { type: "mit", compact: false });
const meta = computed(() => ({
    mit: {
        label: "MIT · 可商用",
        short: "可商用",
        icon: ShieldCheck,
        cls: "border-success-line bg-success-soft text-success",
    },
    bilibili: {
        label: "Bilibili Model License",
        short: "B站许可",
        icon: ShieldCheck,
        cls: "border-border bg-muted text-muted-foreground",
    },
    "non-commercial": {
        label: "仅限研究与非商业用途",
        short: "非商用",
        icon: ShieldAlert,
        cls: "border-warning-line bg-warning-soft text-warning",
    },
})[props.type]);
const __VLS_defaults = { type: "mit", compact: false };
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
    __VLS_withDotValue(meta, {});
    __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
        ...{ class: (__VLS_unwrap(cn, {})('inline-flex h-5 items-center gap-1 rounded-[var(--radius-chip)] border px-1.5 text-2xs font-medium whitespace-nowrap', meta.value.cls, props.class)) },
        title: (meta.value.label),
    });
    const __VLS_0 = (meta.value.icon);
    // @ts-ignore
    const __VLS_1 = __VLS_asFunctionalComponent1(__VLS_0, new __VLS_0({
        // @ts-ignore
        ...{ class: "size-3" },
    }));
    const __VLS_2 = __VLS_1({
        ...{ class: "size-3" },
    }, ...__VLS_functionalComponentArgsRest(__VLS_1));
    /** @type {__VLS_StyleScopedClasses['size-3']} */ ;
    if (!__VLS_ctx.compact) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({});
        (meta.value.short);
    }
    // @ts-ignore
    [cn, meta, meta, meta, meta, compact,];
    return {};
};
void [__VLS_template];
const __VLS_export = (await import('vue')).defineComponent({
    __defaults: __VLS_defaults,
    __typeProps: {},
});
export default {};
