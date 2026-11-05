/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { Activity, CircleAlert } from "lucide-vue-next";
import { useAppStore } from "@/stores/app";
import Badge from "@/components/ui/Badge.vue";
import Progress from "@/components/ui/Progress.vue";
/** L2 骨架层 · AppStatusBar（v1.1 §3.4）
 * 32px 常驻：#EBEBEB 实底 + 上描边；段间 1px 竖分隔；11px 文本
 * 项目名 · 平台徽标 · 训练中(spinner+ETA) · 许可证提示（Breeze 琥珀） */
const store = useAppStore();
const __VLS_ctx = {};
let __VLS_components;
let __VLS_intrinsics;
let __VLS_directives;
void __VLS_ctx, __VLS_components, __VLS_intrinsics, __VLS_directives;
const __VLS_template = () => {
    __VLS_withDotValue(store, {});
    __VLS_asFunctionalElement1(__VLS_intrinsics.footer, __VLS_intrinsics.footer)({
        ...{ class: "z-(--z-fixed-col) flex h-8 shrink-0 items-center gap-2.5 border-t border-border bg-window px-3 text-2xs text-muted-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['z-(--z-fixed-col)']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['h-8']} */ ;
    /** @type {__VLS_StyleScopedClasses['shrink-0']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-2.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-t']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
    /** @type {__VLS_StyleScopedClasses['bg-window']} */ ;
    /** @type {__VLS_StyleScopedClasses['px-3']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
        ...{ class: "font-medium text-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['font-medium']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
    (store.value.projectName);
    __VLS_asFunctionalElement1(__VLS_intrinsics.span)({
        ...{ class: "h-3 w-px bg-border-strong" },
        'aria-hidden': "true",
    });
    /** @type {__VLS_StyleScopedClasses['h-3']} */ ;
    /** @type {__VLS_StyleScopedClasses['w-px']} */ ;
    /** @type {__VLS_StyleScopedClasses['bg-border-strong']} */ ;
    if (store.value.platformMeta) {
        const __VLS_0 = Badge || Badge;
        // @ts-ignore
        const __VLS_1 = __VLS_asFunctionalComponent1(__VLS_0, new __VLS_0({
            // @ts-ignore
            variant: "secondary", ...{ class: "gap-1" },
        }));
        const __VLS_2 = __VLS_1({
            variant: "secondary",
            ...{ class: "gap-1" },
        }, ...__VLS_functionalComponentArgsRest(__VLS_1));
        /** @type {__VLS_StyleScopedClasses['gap-1']} */ ;
        var __VLS_3;
        const { default: __VLS_5 } = __VLS_nonNull(__VLS_3.slots);
        __VLS_asFunctionalElement1(__VLS_intrinsics.span)({
            ...{ class: "size-1.5 rounded-full" },
            ...{ class: (`bg-plat-${store.value.currentPlatform}`) },
        });
        /** @type {__VLS_StyleScopedClasses['size-1.5']} */ ;
        /** @type {__VLS_StyleScopedClasses['rounded-full']} */ ;
        (store.value.platformMeta.name);
        // @ts-ignore
        [store, store, store, store,];
    }
    if (store.value.training.active) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.span)({
            ...{ class: "h-3 w-px bg-border-strong" },
            'aria-hidden': "true",
        });
        /** @type {__VLS_StyleScopedClasses['h-3']} */ ;
        /** @type {__VLS_StyleScopedClasses['w-px']} */ ;
        /** @type {__VLS_StyleScopedClasses['bg-border-strong']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "flex items-center gap-1.5 text-primary" },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-1.5']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-primary']} */ ;
        let __VLS_6;
        /** @ts-ignore @type { | typeof Activity} */
        Activity;
        // @ts-ignore
        const __VLS_7 = __VLS_asFunctionalComponent1(__VLS_6, new __VLS_6({
            // @ts-ignore
            ...{ class: "size-3 animate-pulse" },
        }));
        const __VLS_8 = __VLS_7({
            ...{ class: "size-3 animate-pulse" },
        }, ...__VLS_functionalComponentArgsRest(__VLS_7));
        /** @type {__VLS_StyleScopedClasses['size-3']} */ ;
        /** @type {__VLS_StyleScopedClasses['animate-pulse']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
            ...{ class: "font-medium" },
        });
        /** @type {__VLS_StyleScopedClasses['font-medium']} */ ;
        (store.value.training.stage);
        const __VLS_11 = Progress;
        // @ts-ignore
        const __VLS_12 = __VLS_asFunctionalComponent1(__VLS_11, new __VLS_11({
            // @ts-ignore
            modelValue: (store.value.training.progress), ...{ class: "h-1 w-24" }, platform: (store.value.currentPlatform ?? 'offline'),
        }));
        const __VLS_13 = __VLS_12({
            modelValue: (store.value.training.progress),
            ...{ class: "h-1 w-24" },
            platform: (store.value.currentPlatform ?? 'offline'),
        }, ...__VLS_functionalComponentArgsRest(__VLS_12));
        /** @type {__VLS_StyleScopedClasses['h-1']} */ ;
        /** @type {__VLS_StyleScopedClasses['w-24']} */ ;
        if (store.value.training.eta) {
            __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
                ...{ class: "tnum" },
            });
            /** @type {__VLS_StyleScopedClasses['tnum']} */ ;
            (store.value.training.eta);
        }
    }
    __VLS_asFunctionalElement1(__VLS_intrinsics.div)({
        ...{ class: "flex-1" },
    });
    /** @type {__VLS_StyleScopedClasses['flex-1']} */ ;
    if (store.value.platformMeta?.licenseNote === 'non-commercial') {
        __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
            ...{ class: "inline-flex items-center gap-1 font-medium text-warning" },
        });
        /** @type {__VLS_StyleScopedClasses['inline-flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-1']} */ ;
        /** @type {__VLS_StyleScopedClasses['font-medium']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-warning']} */ ;
        let __VLS_16;
        /** @ts-ignore @type { | typeof CircleAlert} */
        CircleAlert;
        // @ts-ignore
        const __VLS_17 = __VLS_asFunctionalComponent1(__VLS_16, new __VLS_16({
            // @ts-ignore
            ...{ class: "size-3" },
        }));
        const __VLS_18 = __VLS_17({
            ...{ class: "size-3" },
        }, ...__VLS_functionalComponentArgsRest(__VLS_17));
        /** @type {__VLS_StyleScopedClasses['size-3']} */ ;
    }
    __VLS_asFunctionalElement1(__VLS_intrinsics.span)({
        ...{ class: "h-3 w-px bg-border-strong" },
        'aria-hidden': "true",
    });
    /** @type {__VLS_StyleScopedClasses['h-3']} */ ;
    /** @type {__VLS_StyleScopedClasses['w-px']} */ ;
    /** @type {__VLS_StyleScopedClasses['bg-border-strong']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
        ...{ class: "text-faint-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
    // @ts-ignore
    [store, store, store, store, store, store, store,];
    return {};
};
void [__VLS_template];
const __VLS_export = (await import('vue')).defineComponent({});
export default {};
