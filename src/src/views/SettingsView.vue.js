/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { useAppStore, PLATFORMS } from "@/stores/app";
import { Download, HardDrive, Palette, Moon, Sun } from "lucide-vue-next";
import Card from "@/components/ui/Card.vue";
import Button from "@/components/ui/Button.vue";
import Badge from "@/components/ui/Badge.vue";
import LicenseBadge from "@/components/business/LicenseBadge.vue";
import { cn } from "@/lib/utils";
/** 设置页（v1.1 §5.6 + v1.2 动效/排版）
 * 引擎行 stagger 入场 + hover 边界反馈；主题分段控件滑块动画 */
const store = useAppStore();
const engineNames = {
    offline: "sherpa-onnx 离线引擎",
    gsv: "GPT-SoVITS",
    index: "IndexTTS-2.5",
    breeze: "BreezeTTS-2",
};
const engineSize = {
    offline: "约 300MB",
    gsv: "约 3.2GB",
    index: "约 2.8GB",
    breeze: "约 6.9GB（WSL2）",
};
const __VLS_ctx = {};
let __VLS_components;
let __VLS_intrinsics;
let __VLS_directives;
void __VLS_ctx, __VLS_components, __VLS_intrinsics, __VLS_directives;
const __VLS_template = () => {
    __VLS_withDotValue(engineNames, {});
    __VLS_withDotValue(engineSize, {});
    __VLS_withDotValue(store, {});
    __VLS_asFunctionalElement1(__VLS_intrinsics.main, __VLS_intrinsics.main)({
        ...{ class: "flex flex-1 flex-col overflow-y-auto" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-1']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-col']} */ ;
    /** @type {__VLS_StyleScopedClasses['overflow-y-auto']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "mx-auto flex w-full max-w-2xl flex-1 flex-col justify-center space-y-6 p-6" },
    });
    /** @type {__VLS_StyleScopedClasses['mx-auto']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['w-full']} */ ;
    /** @type {__VLS_StyleScopedClasses['max-w-2xl']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-1']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-col']} */ ;
    /** @type {__VLS_StyleScopedClasses['justify-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['space-y-6']} */ ;
    /** @type {__VLS_StyleScopedClasses['p-6']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.header, __VLS_intrinsics.header)({
        ...{ class: "enter-stagger space-y-1" },
        ...{ style: {} },
    });
    /** @type {__VLS_StyleScopedClasses['enter-stagger']} */ ;
    /** @type {__VLS_StyleScopedClasses['space-y-1']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.h1, __VLS_intrinsics.h1)({
        ...{ class: "font-display text-display font-semibold text-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['font-display']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-display']} */ ;
    /** @type {__VLS_StyleScopedClasses['font-semibold']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.p, __VLS_intrinsics.p)({
        ...{ class: "text-xs text-muted-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['text-xs']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
    const __VLS_0 = Card || Card;
    // @ts-ignore
    const __VLS_1 = __VLS_asFunctionalComponent1(__VLS_0, new __VLS_0({
        // @ts-ignore
        ...{ class: "enter-stagger p-4" }, ...{ style: {} },
    }));
    const __VLS_2 = __VLS_1({
        ...{ class: "enter-stagger p-4" },
        ...{ style: {} },
    }, ...__VLS_functionalComponentArgsRest(__VLS_1));
    /** @type {__VLS_StyleScopedClasses['enter-stagger']} */ ;
    /** @type {__VLS_StyleScopedClasses['p-4']} */ ;
    var __VLS_3;
    const { default: __VLS_5 } = __VLS_nonNull(__VLS_3.slots);
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "mb-3 flex items-center gap-2 border-b border-border pb-2.5 text-sm font-semibold text-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['mb-3']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-b']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
    /** @type {__VLS_StyleScopedClasses['pb-2.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
    /** @type {__VLS_StyleScopedClasses['font-semibold']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
    let __VLS_6;
    /** @ts-ignore @type { | typeof HardDrive} */
    HardDrive;
    // @ts-ignore
    const __VLS_7 = __VLS_asFunctionalComponent1(__VLS_6, new __VLS_6({
        // @ts-ignore
        ...{ class: "size-4 text-faint-foreground" },
    }));
    const __VLS_8 = __VLS_7({
        ...{ class: "size-4 text-faint-foreground" },
    }, ...__VLS_functionalComponentArgsRest(__VLS_7));
    /** @type {__VLS_StyleScopedClasses['size-4']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "space-y-1.5" },
    });
    /** @type {__VLS_StyleScopedClasses['space-y-1.5']} */ ;
    const __VLS_11 = __VLS_tryAsConstant((__VLS_unwrap(PLATFORMS, {})));
    for (const [p] of __VLS_vFor(__VLS_nonNull(__VLS_11))) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            key: (p.id),
            ...{ class: "group flex min-h-12 items-center gap-3 rounded-[var(--radius-control)] border border-transparent bg-card px-2.5 py-2 transi-feedback hover:border-border hover:bg-accent-subtle" },
        });
        /** @type {__VLS_StyleScopedClasses['group']} */ ;
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['min-h-12']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-3']} */ ;
        /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-control)]']} */ ;
        /** @type {__VLS_StyleScopedClasses['border']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-transparent']} */ ;
        /** @type {__VLS_StyleScopedClasses['bg-card']} */ ;
        /** @type {__VLS_StyleScopedClasses['px-2.5']} */ ;
        /** @type {__VLS_StyleScopedClasses['py-2']} */ ;
        /** @type {__VLS_StyleScopedClasses['transi-feedback']} */ ;
        /** @type {__VLS_StyleScopedClasses['hover:border-border']} */ ;
        /** @type {__VLS_StyleScopedClasses['hover:bg-accent-subtle']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.span)({
            ...{ class: (__VLS_unwrap(cn, {})('size-2.5 shrink-0 rounded-full bg-plat-' + p.id)) },
        });
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "min-w-0 flex-1" },
        });
        /** @type {__VLS_StyleScopedClasses['min-w-0']} */ ;
        /** @type {__VLS_StyleScopedClasses['flex-1']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "flex items-center gap-2 text-sm font-medium text-foreground" },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
        /** @type {__VLS_StyleScopedClasses['font-medium']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
        (engineNames.value[p.id]);
        const __VLS_12 = LicenseBadge;
        // @ts-ignore
        const __VLS_13 = __VLS_asFunctionalComponent1(__VLS_12, new __VLS_12({
            // @ts-ignore
            type: (p.licenseNote === 'non-commercial' ? 'non-commercial' : p.id === 'gsv' ? 'mit' : 'bilibili'),
        }));
        const __VLS_14 = __VLS_13({
            type: (p.licenseNote === 'non-commercial' ? 'non-commercial' : p.id === 'gsv' ? 'mit' : 'bilibili'),
        }, ...__VLS_functionalComponentArgsRest(__VLS_13));
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "text-2xs text-muted-foreground" },
        });
        /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
        (engineSize.value[p.id]);
        (p.recommendVram);
        if (store.value.engineStatus[p.id] === 'not-installed') {
            const __VLS_17 = Button || Button;
            // @ts-ignore
            const __VLS_18 = __VLS_asFunctionalComponent1(__VLS_17, new __VLS_17({
                // @ts-ignore
                size: "sm", variant: "outline",
            }));
            const __VLS_19 = __VLS_18({
                size: "sm",
                variant: "outline",
            }, ...__VLS_functionalComponentArgsRest(__VLS_18));
            var __VLS_20;
            const { default: __VLS_22 } = __VLS_nonNull(__VLS_20.slots);
            let __VLS_23;
            /** @ts-ignore @type { | typeof Download} */
            Download;
            // @ts-ignore
            const __VLS_24 = __VLS_asFunctionalComponent1(__VLS_23, new __VLS_23({
                // @ts-ignore
                ...{ class: "size-3.5" },
            }));
            const __VLS_25 = __VLS_24({
                ...{ class: "size-3.5" },
            }, ...__VLS_functionalComponentArgsRest(__VLS_24));
            /** @type {__VLS_StyleScopedClasses['size-3.5']} */ ;
            // @ts-ignore
            [PLATFORMS, cn, engineNames, engineSize, store,];
        }
        else if (store.value.engineStatus[p.id] === 'ready') {
            const __VLS_28 = Badge || Badge;
            // @ts-ignore
            const __VLS_29 = __VLS_asFunctionalComponent1(__VLS_28, new __VLS_28({
                // @ts-ignore
                variant: "success",
            }));
            const __VLS_30 = __VLS_29({
                variant: "success",
            }, ...__VLS_functionalComponentArgsRest(__VLS_29));
            var __VLS_31;
            const { default: __VLS_33 } = __VLS_nonNull(__VLS_31.slots);
            // @ts-ignore
            [store,];
        }
        else {
            const __VLS_34 = Badge || Badge;
            // @ts-ignore
            const __VLS_35 = __VLS_asFunctionalComponent1(__VLS_34, new __VLS_34({
            // @ts-ignore
            }));
            const __VLS_36 = __VLS_35({}, ...__VLS_functionalComponentArgsRest(__VLS_35));
            var __VLS_37;
            const { default: __VLS_39 } = __VLS_nonNull(__VLS_37.slots);
            // @ts-ignore
            [];
        }
        // @ts-ignore
        [];
    }
    // @ts-ignore
    [];
    const __VLS_40 = Card || Card;
    // @ts-ignore
    const __VLS_41 = __VLS_asFunctionalComponent1(__VLS_40, new __VLS_40({
        // @ts-ignore
        ...{ class: "enter-stagger p-4" }, ...{ style: {} },
    }));
    const __VLS_42 = __VLS_41({
        ...{ class: "enter-stagger p-4" },
        ...{ style: {} },
    }, ...__VLS_functionalComponentArgsRest(__VLS_41));
    /** @type {__VLS_StyleScopedClasses['enter-stagger']} */ ;
    /** @type {__VLS_StyleScopedClasses['p-4']} */ ;
    var __VLS_43;
    const { default: __VLS_45 } = __VLS_nonNull(__VLS_43.slots);
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "mb-3 flex items-center gap-2 border-b border-border pb-2.5 text-sm font-semibold text-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['mb-3']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-b']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
    /** @type {__VLS_StyleScopedClasses['pb-2.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
    /** @type {__VLS_StyleScopedClasses['font-semibold']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
    let __VLS_46;
    /** @ts-ignore @type { | typeof Palette} */
    Palette;
    // @ts-ignore
    const __VLS_47 = __VLS_asFunctionalComponent1(__VLS_46, new __VLS_46({
        // @ts-ignore
        ...{ class: "size-4 text-faint-foreground" },
    }));
    const __VLS_48 = __VLS_47({
        ...{ class: "size-4 text-faint-foreground" },
    }, ...__VLS_functionalComponentArgsRest(__VLS_47));
    /** @type {__VLS_StyleScopedClasses['size-4']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "flex items-center justify-between" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['justify-between']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "space-y-0.5" },
    });
    /** @type {__VLS_StyleScopedClasses['space-y-0.5']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "text-sm text-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "text-2xs text-muted-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "flex gap-0.5 rounded-[var(--radius-control)] border border-border-strong bg-muted p-0.5" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-0.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-control)]']} */ ;
    /** @type {__VLS_StyleScopedClasses['border']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-border-strong']} */ ;
    /** @type {__VLS_StyleScopedClasses['bg-muted']} */ ;
    /** @type {__VLS_StyleScopedClasses['p-0.5']} */ ;
    const __VLS_51 = __VLS_tryAsConstant(['dark', 'light']);
    for (const [t] of __VLS_vFor(__VLS_nonNull(__VLS_51))) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.button, __VLS_intrinsics.button)({
            ...{ onClick: (...[$event]) => {
                    void $event;
                    return (store.value.theme = t);
                    // @ts-ignore
                    [store,];
                } },
            key: (t),
            ...{ class: "inline-flex h-6 items-center gap-1.5 rounded-[var(--radius-chip)] px-2.5 text-xs transi-feedback" },
            ...{ class: (store.value.theme === t
                    ? 'bg-card font-semibold text-foreground shadow-[var(--shadow-control)]'
                    : 'text-muted-foreground hover:text-foreground') },
        });
        /** @type {__VLS_StyleScopedClasses['inline-flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['h-6']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-1.5']} */ ;
        /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-chip)]']} */ ;
        /** @type {__VLS_StyleScopedClasses['px-2.5']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-xs']} */ ;
        /** @type {__VLS_StyleScopedClasses['transi-feedback']} */ ;
        if (t === 'dark') {
            let __VLS_52;
            /** @ts-ignore @type { | typeof Moon} */
            Moon;
            // @ts-ignore
            const __VLS_53 = __VLS_asFunctionalComponent1(__VLS_52, new __VLS_52({
                // @ts-ignore
                ...{ class: "size-3.5" },
            }));
            const __VLS_54 = __VLS_53({
                ...{ class: "size-3.5" },
            }, ...__VLS_functionalComponentArgsRest(__VLS_53));
            /** @type {__VLS_StyleScopedClasses['size-3.5']} */ ;
        }
        else {
            let __VLS_57;
            /** @ts-ignore @type { | typeof Sun} */
            Sun;
            // @ts-ignore
            const __VLS_58 = __VLS_asFunctionalComponent1(__VLS_57, new __VLS_57({
                // @ts-ignore
                ...{ class: "size-3.5" },
            }));
            const __VLS_59 = __VLS_58({
                ...{ class: "size-3.5" },
            }, ...__VLS_functionalComponentArgsRest(__VLS_58));
            /** @type {__VLS_StyleScopedClasses['size-3.5']} */ ;
        }
        (t === "dark" ? "暗色" : "亮色");
        // @ts-ignore
        [store,];
    }
    // @ts-ignore
    [];
    // @ts-ignore
    [];
    return {};
};
void [__VLS_template];
const __VLS_export = (await import('vue')).defineComponent({});
export default {};
