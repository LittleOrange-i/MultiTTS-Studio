/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { ref, watch, nextTick, onBeforeUnmount } from "vue";
import { X } from "lucide-vue-next";
import Button from "@/components/ui/Button.vue";
const { defineProps, defineEmits, withDefaults, } = {};
const props = withDefaults(defineProps(), {
    title: "",
    variant: "default",
    confirmText: "确认",
    cancelText: "取消",
    loading: false,
    maskClosable: false,
});
const emit = defineEmits();
const panel = ref(null);
function close() {
    emit("update:modelValue", false);
    emit("cancel");
}
/** Esc 关层 + Tab 焦点陷阱（无障碍硬要求） */
function onKeydown(e) {
    if (e.key === "Escape" && !props.loading) {
        e.stopPropagation();
        close();
        return;
    }
    if (e.key !== "Tab" || !panel.value)
        return;
    const focusables = panel.value.querySelectorAll('button:not([disabled]), [href], input:not([disabled]), select, textarea, [tabindex]:not([tabindex="-1"])');
    if (!focusables.length)
        return;
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
    }
    else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
    }
}
watch(() => props.modelValue, async (open) => {
    if (open) {
        document.body.style.overflow = "hidden";
        await nextTick();
        // 聚焦首个可聚焦元素，键盘可达（v1.0 §8）
        panel.value
            ?.querySelector('button:not([disabled]), input, [tabindex]:not([tabindex="-1"])')
            ?.focus();
    }
    else {
        document.body.style.overflow = "";
    }
});
onBeforeUnmount(() => {
    document.body.style.overflow = "";
});
const __VLS_defaults = {
    title: "",
    variant: "default",
    confirmText: "确认",
    cancelText: "取消",
    loading: false,
    maskClosable: false,
};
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
    void {};
    /** @type {__VLS_StyleScopedClasses['dlg-enter-active']} */ ;
    /** @type {__VLS_StyleScopedClasses['dlg-enter-from']} */ ;
    let __VLS_0;
    /** @ts-ignore @type { | typeof __VLS_components.Teleport | typeof __VLS_components.Teleport} */
    Teleport;
    // @ts-ignore
    const __VLS_1 = __VLS_asFunctionalComponent1(__VLS_0, new __VLS_0({
        // @ts-ignore
        to: "body",
    }));
    const __VLS_2 = __VLS_1({
        to: "body",
    }, ...__VLS_functionalComponentArgsRest(__VLS_1));
    var __VLS_3;
    const { default: __VLS_5 } = __VLS_nonNull(__VLS_3.slots);
    let __VLS_6;
    /** @ts-ignore @type { | typeof __VLS_components.Transition | typeof __VLS_components.Transition} */
    Transition;
    // @ts-ignore
    const __VLS_7 = __VLS_asFunctionalComponent1(__VLS_6, new __VLS_6({
        // @ts-ignore
        name: "dlg",
    }));
    const __VLS_8 = __VLS_7({
        name: "dlg",
    }, ...__VLS_functionalComponentArgsRest(__VLS_7));
    var __VLS_9;
    const { default: __VLS_11 } = __VLS_nonNull(__VLS_9.slots);
    if (__VLS_ctx.modelValue) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ onClick: (...[$event]) => {
                    void $event;
                    if (!(__VLS_ctx.modelValue))
                        throw 0;
                    return (__VLS_ctx.maskClosable && !__VLS_ctx.loading && close());
                    // @ts-ignore
                    [modelValue, maskClosable, loading,];
                } },
            ...{ onKeydown: (onKeydown) },
            ...{ class: "fixed inset-0 z-(--z-modal) flex items-center justify-center bg-black/35 p-4" },
            role: "presentation",
        });
        /** @type {__VLS_StyleScopedClasses['fixed']} */ ;
        /** @type {__VLS_StyleScopedClasses['inset-0']} */ ;
        /** @type {__VLS_StyleScopedClasses['z-(--z-modal)']} */ ;
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['justify-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['bg-black/35']} */ ;
        /** @type {__VLS_StyleScopedClasses['p-4']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ref: "panel",
            ...{ class: "w-full max-w-sm overflow-hidden rounded-[var(--radius-card)] border border-border-strong bg-popover shadow-[var(--shadow-pop)]" },
            role: "dialog",
            'aria-modal': "true",
            'aria-label': (__VLS_ctx.title),
        });
        /** @type {__VLS_StyleScopedClasses['w-full']} */ ;
        /** @type {__VLS_StyleScopedClasses['max-w-sm']} */ ;
        /** @type {__VLS_StyleScopedClasses['overflow-hidden']} */ ;
        /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-card)]']} */ ;
        /** @type {__VLS_StyleScopedClasses['border']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-border-strong']} */ ;
        /** @type {__VLS_StyleScopedClasses['bg-popover']} */ ;
        /** @type {__VLS_StyleScopedClasses['shadow-[var(--shadow-pop)]']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "flex items-start gap-2 border-b border-border px-4 py-3" },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-start']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-b']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
        /** @type {__VLS_StyleScopedClasses['px-4']} */ ;
        /** @type {__VLS_StyleScopedClasses['py-3']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.h2, __VLS_intrinsics.h2)({
            ...{ class: "flex-1 text-sm font-semibold text-foreground" },
        });
        /** @type {__VLS_StyleScopedClasses['flex-1']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
        /** @type {__VLS_StyleScopedClasses['font-semibold']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
        (__VLS_ctx.title);
        __VLS_asFunctionalElement1(__VLS_intrinsics.button, __VLS_intrinsics.button)({
            ...{ onClick: (close) },
            type: "button",
            ...{ class: "inline-flex size-6 shrink-0 items-center justify-center rounded-[var(--radius-chip)] text-faint-foreground transi-fast hover:bg-accent hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring" },
            title: "关闭",
        });
        /** @type {__VLS_StyleScopedClasses['inline-flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['size-6']} */ ;
        /** @type {__VLS_StyleScopedClasses['shrink-0']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['justify-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-chip)]']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
        /** @type {__VLS_StyleScopedClasses['transi-fast']} */ ;
        /** @type {__VLS_StyleScopedClasses['hover:bg-accent']} */ ;
        /** @type {__VLS_StyleScopedClasses['hover:text-foreground']} */ ;
        /** @type {__VLS_StyleScopedClasses['focus-visible:outline-2']} */ ;
        /** @type {__VLS_StyleScopedClasses['focus-visible:outline-offset-0']} */ ;
        /** @type {__VLS_StyleScopedClasses['focus-visible:outline-ring']} */ ;
        let __VLS_12;
        /** @ts-ignore @type { | typeof X} */
        X;
        // @ts-ignore
        const __VLS_13 = __VLS_asFunctionalComponent1(__VLS_12, new __VLS_12({
            // @ts-ignore
            ...{ class: "size-3.5" },
        }));
        const __VLS_14 = __VLS_13({
            ...{ class: "size-3.5" },
        }, ...__VLS_functionalComponentArgsRest(__VLS_13));
        /** @type {__VLS_StyleScopedClasses['size-3.5']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "px-4 py-3.5 text-sm text-muted-foreground" },
        });
        /** @type {__VLS_StyleScopedClasses['px-4']} */ ;
        /** @type {__VLS_StyleScopedClasses['py-3.5']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
        var __VLS_17 = {};
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "flex items-center justify-end gap-2 border-t border-border bg-sidebar px-4 py-3" },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['justify-end']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-t']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
        /** @type {__VLS_StyleScopedClasses['bg-sidebar']} */ ;
        /** @type {__VLS_StyleScopedClasses['px-4']} */ ;
        /** @type {__VLS_StyleScopedClasses['py-3']} */ ;
        const __VLS_19 = Button || Button;
        // @ts-ignore
        const __VLS_20 = __VLS_asFunctionalComponent1(__VLS_19, new __VLS_19({
            // @ts-ignore
            ...{ 'onClick': {} }, variant: "outline", disabled: (__VLS_ctx.loading),
        }));
        const __VLS_21 = __VLS_20({
            ...{ 'onClick': {} },
            variant: "outline",
            disabled: (__VLS_ctx.loading),
        }, ...__VLS_functionalComponentArgsRest(__VLS_20));
        let __VLS_24;
        const __VLS_25 = {
            /** @type {typeof __VLS_24.click} */
            onClick: (close),
        };
        void __VLS_25;
        var __VLS_22;
        var __VLS_23;
        const { default: __VLS_26 } = __VLS_nonNull(__VLS_22.slots);
        (__VLS_ctx.cancelText);
        // @ts-ignore
        [loading, title, title, cancelText,];
        const __VLS_27 = Button || Button;
        // @ts-ignore
        const __VLS_28 = __VLS_asFunctionalComponent1(__VLS_27, new __VLS_27({
            // @ts-ignore
            ...{ 'onClick': {} }, variant: (__VLS_ctx.variant === 'danger' ? 'destructive' : 'default'), loading: (__VLS_ctx.loading),
        }));
        const __VLS_29 = __VLS_28({
            ...{ 'onClick': {} },
            variant: (__VLS_ctx.variant === 'danger' ? 'destructive' : 'default'),
            loading: (__VLS_ctx.loading),
        }, ...__VLS_functionalComponentArgsRest(__VLS_28));
        let __VLS_32;
        const __VLS_33 = {
            /** @type {typeof __VLS_32.click} */
            onClick: (...[$event]) => {
                void $event;
                if (!(__VLS_ctx.modelValue))
                    throw 0;
                return (__VLS_unwrap(emit, {})('confirm'));
                // @ts-ignore
                [loading, variant, emit,];
            },
        };
        void __VLS_33;
        var __VLS_30;
        var __VLS_31;
        const { default: __VLS_34 } = __VLS_nonNull(__VLS_30.slots);
        (__VLS_ctx.confirmText);
        // @ts-ignore
        [confirmText,];
    }
    // @ts-ignore
    [];
    // @ts-ignore
    [];
    var __VLS_18 = __VLS_17;
    // @ts-ignore
    [];
    return {
        __VLS_Slots: {},
    };
};
void [__VLS_template, {}];
const __VLS_base = (await import('vue')).defineComponent({
    __typeEmits: {},
    __defaults: __VLS_defaults,
    __typeProps: {},
});
const __VLS_export = {};
export default {};
