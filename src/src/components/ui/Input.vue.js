/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { cn } from "@/lib/utils";
const { defineProps, defineEmits, withDefaults, } = {};
const props = withDefaults(defineProps(), { readonly: false, disabled: false, error: false });
const emit = defineEmits();
const __VLS_defaults = { readonly: false, disabled: false, error: false };
void __VLS_defaults;
const __VLS_ctx = {
    ...{},
    ...{},
    ...{},
    ...{},
};
let __VLS_components;
let __VLS_intrinsics;
let __VLS_directives;
void __VLS_ctx, __VLS_components, __VLS_intrinsics, __VLS_directives;
const __VLS_template = () => {
    __VLS_asFunctionalElement1(__VLS_intrinsics.input)({
        ...{ onInput: (...[$event]) => {
                void $event;
                return (__VLS_unwrap(emit, {})('update:modelValue', $event.target.value));
                // @ts-ignore
                [emit,];
            } },
        value: (__VLS_ctx.modelValue),
        placeholder: (__VLS_ctx.placeholder),
        readonly: (__VLS_ctx.readonly),
        disabled: (__VLS_ctx.disabled),
        'aria-invalid': (__VLS_ctx.error || undefined),
        ...{ class: (__VLS_unwrap(cn, {})('flex h-8 w-full rounded-[var(--radius-control)] border bg-card px-2.5 text-sm text-foreground shadow-[inset_0_1px_2px_rgb(0_0_0/0.04)] transi-feedback placeholder:text-faint-foreground', __VLS_ctx.error
                ? 'border-destructive hover:border-destructive focus-visible:outline-destructive'
                : 'border-input hover:border-border-hover focus-visible:outline-ring', 'focus-visible:outline-2 focus-visible:outline-offset-0', __VLS_ctx.readonly && 'bg-accent-subtle text-muted-foreground', __VLS_ctx.disabled &&
                'cursor-not-allowed border-border-subtle bg-muted text-faint-foreground', props.class)) },
    });
    // @ts-ignore
    [modelValue, placeholder, readonly, readonly, disabled, disabled, error, error, cn,];
    return {};
};
void [__VLS_template];
const __VLS_export = (await import('vue')).defineComponent({
    __typeEmits: {},
    __defaults: __VLS_defaults,
    __typeProps: {},
});
export default {};
