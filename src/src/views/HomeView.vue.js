/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { useRouter } from "vue-router";
import { useAppStore, PLATFORMS } from "@/stores/app";
import PlatformCard from "@/components/business/PlatformCard.vue";
import VoiceAssetCard from "@/components/business/VoiceAssetCard.vue";
import Badge from "@/components/ui/Badge.vue";
import { FolderOpen, Clock3, ChevronRight } from "lucide-vue-next";
/** §4.1 首页（平台选择）：四卡 + 最近素材/我的音色横滚
 * v1.2：卡片 stagger 入场；区块标题右侧补"查看全部"入口；横滚区 hover 才出滚动条 */
const store = useAppStore();
const router = useRouter();
function onSelect(platform) {
    store.selectPlatform(platform);
    router.push(`/wizard/${platform}`);
}
const __VLS_ctx = {};
let __VLS_components;
let __VLS_intrinsics;
let __VLS_directives;
void __VLS_ctx, __VLS_components, __VLS_intrinsics, __VLS_directives;
const __VLS_template = () => {
    __VLS_withDotValue(store, {});
    __VLS_withDotValue(router, {});
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "mx-auto max-w-4xl space-y-7 p-6" },
    });
    /** @type {__VLS_StyleScopedClasses['mx-auto']} */ ;
    /** @type {__VLS_StyleScopedClasses['max-w-4xl']} */ ;
    /** @type {__VLS_StyleScopedClasses['space-y-7']} */ ;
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
    __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
        ...{ class: "text-gradient" },
    });
    /** @type {__VLS_StyleScopedClasses['text-gradient']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.p, __VLS_intrinsics.p)({
        ...{ class: "text-xs text-muted-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['text-xs']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.section, __VLS_intrinsics.section)({
        'aria-label': "平台选择",
    });
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "grid gap-3 sm:grid-cols-2" },
    });
    /** @type {__VLS_StyleScopedClasses['grid']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-3']} */ ;
    /** @type {__VLS_StyleScopedClasses['sm:grid-cols-2']} */ ;
    const __VLS_0 = __VLS_tryAsConstant((__VLS_unwrap(PLATFORMS, {})));
    for (const [p, i] of __VLS_vFor(__VLS_nonNull(__VLS_0))) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            key: (p.id),
            ...{ class: "enter-stagger" },
            ...{ style: (`--stagger-i: ${i + 1}`) },
        });
        /** @type {__VLS_StyleScopedClasses['enter-stagger']} */ ;
        const __VLS_1 = PlatformCard;
        // @ts-ignore
        const __VLS_2 = __VLS_asFunctionalComponent1(__VLS_1, new __VLS_1({
            // @ts-ignore
            ...{ 'onSelect': {} }, meta: (p), vramTotal: (store.value.vramTotal), active: (store.value.currentPlatform === p.id),
        }));
        const __VLS_3 = __VLS_2({
            ...{ 'onSelect': {} },
            meta: (p),
            vramTotal: (store.value.vramTotal),
            active: (store.value.currentPlatform === p.id),
        }, ...__VLS_functionalComponentArgsRest(__VLS_2));
        let __VLS_6;
        const __VLS_7 = {
            /** @type {typeof __VLS_6.select} */
            onSelect: (...[$event]) => {
                void $event;
                return (onSelect(p.id));
                // @ts-ignore
                [PLATFORMS, store, store,];
            },
        };
        void __VLS_7;
        var __VLS_4;
        var __VLS_5;
        // @ts-ignore
        [];
    }
    __VLS_asFunctionalElement1(__VLS_intrinsics.section, __VLS_intrinsics.section)({
        ...{ class: "enter-stagger" },
        'aria-label': "最近素材",
        ...{ style: {} },
    });
    /** @type {__VLS_StyleScopedClasses['enter-stagger']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "mb-2.5 flex items-center gap-2" },
    });
    /** @type {__VLS_StyleScopedClasses['mb-2.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
    let __VLS_8;
    /** @ts-ignore @type { | typeof FolderOpen} */
    FolderOpen;
    // @ts-ignore
    const __VLS_9 = __VLS_asFunctionalComponent1(__VLS_8, new __VLS_8({
        // @ts-ignore
        ...{ class: "size-4 text-faint-foreground" },
    }));
    const __VLS_10 = __VLS_9({
        ...{ class: "size-4 text-faint-foreground" },
    }, ...__VLS_functionalComponentArgsRest(__VLS_9));
    /** @type {__VLS_StyleScopedClasses['size-4']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.h2, __VLS_intrinsics.h2)({
        ...{ class: "text-sm font-semibold text-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
    /** @type {__VLS_StyleScopedClasses['font-semibold']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
    const __VLS_13 = Badge || Badge;
    // @ts-ignore
    const __VLS_14 = __VLS_asFunctionalComponent1(__VLS_13, new __VLS_13({
        // @ts-ignore
        variant: "secondary",
    }));
    const __VLS_15 = __VLS_14({
        variant: "secondary",
    }, ...__VLS_functionalComponentArgsRest(__VLS_14));
    var __VLS_16;
    const { default: __VLS_18 } = __VLS_nonNull(__VLS_16.slots);
    (store.value.recentMaterials.length);
    // @ts-ignore
    [store,];
    __VLS_asFunctionalElement1(__VLS_intrinsics.button, __VLS_intrinsics.button)({
        ...{ onClick: (...[$event]) => {
                void $event;
                return (router.value.push('/materials'));
                // @ts-ignore
                [router,];
            } },
        ...{ class: "ml-auto inline-flex items-center gap-0.5 text-xs text-muted-foreground transi-feedback hover:text-primary" },
    });
    /** @type {__VLS_StyleScopedClasses['ml-auto']} */ ;
    /** @type {__VLS_StyleScopedClasses['inline-flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-0.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-xs']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
    /** @type {__VLS_StyleScopedClasses['transi-feedback']} */ ;
    /** @type {__VLS_StyleScopedClasses['hover:text-primary']} */ ;
    let __VLS_19;
    /** @ts-ignore @type { | typeof ChevronRight} */
    ChevronRight;
    // @ts-ignore
    const __VLS_20 = __VLS_asFunctionalComponent1(__VLS_19, new __VLS_19({
        // @ts-ignore
        ...{ class: "size-3.5" },
    }));
    const __VLS_21 = __VLS_20({
        ...{ class: "size-3.5" },
    }, ...__VLS_functionalComponentArgsRest(__VLS_20));
    /** @type {__VLS_StyleScopedClasses['size-3.5']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "-mx-1.5 overflow-x-auto px-1.5 pb-2 pt-0.5" },
    });
    /** @type {__VLS_StyleScopedClasses['-mx-1.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['overflow-x-auto']} */ ;
    /** @type {__VLS_StyleScopedClasses['px-1.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['pb-2']} */ ;
    /** @type {__VLS_StyleScopedClasses['pt-0.5']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "flex w-max gap-3" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['w-max']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-3']} */ ;
    const __VLS_24 = __VLS_tryAsConstant((store.value.recentMaterials));
    for (const [m] of __VLS_vFor(__VLS_nonNull(__VLS_24))) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.button, __VLS_intrinsics.button)({
            ...{ onClick: (...[$event]) => {
                    void $event;
                    return (router.value.push('/materials'));
                    // @ts-ignore
                    [store, router,];
                } },
            key: (m.id),
            ...{ class: "flex w-56 shrink-0 flex-col gap-2 rounded-[var(--radius-card)] border border-border bg-card p-3 text-left shadow-[var(--shadow-card)] transi-feedback hover:border-border-card-hover hover:shadow-[var(--shadow-raised)] active:translate-y-px active:shadow-none" },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['w-56']} */ ;
        /** @type {__VLS_StyleScopedClasses['shrink-0']} */ ;
        /** @type {__VLS_StyleScopedClasses['flex-col']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
        /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-card)]']} */ ;
        /** @type {__VLS_StyleScopedClasses['border']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
        /** @type {__VLS_StyleScopedClasses['bg-card']} */ ;
        /** @type {__VLS_StyleScopedClasses['p-3']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-left']} */ ;
        /** @type {__VLS_StyleScopedClasses['shadow-[var(--shadow-card)]']} */ ;
        /** @type {__VLS_StyleScopedClasses['transi-feedback']} */ ;
        /** @type {__VLS_StyleScopedClasses['hover:border-border-card-hover']} */ ;
        /** @type {__VLS_StyleScopedClasses['hover:shadow-[var(--shadow-raised)]']} */ ;
        /** @type {__VLS_StyleScopedClasses['active:translate-y-px']} */ ;
        /** @type {__VLS_StyleScopedClasses['active:shadow-none']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "flex items-center justify-between gap-2" },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['justify-between']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
            ...{ class: "truncate text-sm font-medium text-foreground" },
        });
        /** @type {__VLS_StyleScopedClasses['truncate']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
        /** @type {__VLS_StyleScopedClasses['font-medium']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
        (m.name);
        let __VLS_25;
        /** @ts-ignore @type { | typeof Clock3} */
        Clock3;
        // @ts-ignore
        const __VLS_26 = __VLS_asFunctionalComponent1(__VLS_25, new __VLS_25({
            // @ts-ignore
            ...{ class: "size-3.5 shrink-0 text-faint-foreground" },
        }));
        const __VLS_27 = __VLS_26({
            ...{ class: "size-3.5 shrink-0 text-faint-foreground" },
        }, ...__VLS_functionalComponentArgsRest(__VLS_26));
        /** @type {__VLS_StyleScopedClasses['size-3.5']} */ ;
        /** @type {__VLS_StyleScopedClasses['shrink-0']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "flex items-center justify-between text-2xs" },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['justify-between']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
            ...{ class: "text-muted-foreground tnum" },
        });
        /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
        /** @type {__VLS_StyleScopedClasses['tnum']} */ ;
        (m.duration);
        const __VLS_30 = Badge || Badge;
        // @ts-ignore
        const __VLS_31 = __VLS_asFunctionalComponent1(__VLS_30, new __VLS_30({
            // @ts-ignore
            variant: (m.status === 'ready' ? 'success' : 'warning'),
        }));
        const __VLS_32 = __VLS_31({
            variant: (m.status === 'ready' ? 'success' : 'warning'),
        }, ...__VLS_functionalComponentArgsRest(__VLS_31));
        var __VLS_33;
        const { default: __VLS_35 } = __VLS_nonNull(__VLS_33.slots);
        (m.status === "ready" ? "已就绪" : "清洗中");
        // @ts-ignore
        [];
        // @ts-ignore
        [];
    }
    __VLS_asFunctionalElement1(__VLS_intrinsics.section, __VLS_intrinsics.section)({
        ...{ class: "enter-stagger" },
        'aria-label': "我的音色",
        ...{ style: {} },
    });
    /** @type {__VLS_StyleScopedClasses['enter-stagger']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "mb-2.5 flex items-center gap-2" },
    });
    /** @type {__VLS_StyleScopedClasses['mb-2.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.h2, __VLS_intrinsics.h2)({
        ...{ class: "text-sm font-semibold text-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
    /** @type {__VLS_StyleScopedClasses['font-semibold']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
    const __VLS_36 = Badge || Badge;
    // @ts-ignore
    const __VLS_37 = __VLS_asFunctionalComponent1(__VLS_36, new __VLS_36({
        // @ts-ignore
        variant: "secondary",
    }));
    const __VLS_38 = __VLS_37({
        variant: "secondary",
    }, ...__VLS_functionalComponentArgsRest(__VLS_37));
    var __VLS_39;
    const { default: __VLS_41 } = __VLS_nonNull(__VLS_39.slots);
    (store.value.myVoices.length);
    // @ts-ignore
    [store,];
    __VLS_asFunctionalElement1(__VLS_intrinsics.button, __VLS_intrinsics.button)({
        ...{ onClick: (...[$event]) => {
                void $event;
                return (router.value.push('/voices'));
                // @ts-ignore
                [router,];
            } },
        ...{ class: "ml-auto inline-flex items-center gap-0.5 text-xs text-muted-foreground transi-feedback hover:text-primary" },
    });
    /** @type {__VLS_StyleScopedClasses['ml-auto']} */ ;
    /** @type {__VLS_StyleScopedClasses['inline-flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-0.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-xs']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
    /** @type {__VLS_StyleScopedClasses['transi-feedback']} */ ;
    /** @type {__VLS_StyleScopedClasses['hover:text-primary']} */ ;
    let __VLS_42;
    /** @ts-ignore @type { | typeof ChevronRight} */
    ChevronRight;
    // @ts-ignore
    const __VLS_43 = __VLS_asFunctionalComponent1(__VLS_42, new __VLS_42({
        // @ts-ignore
        ...{ class: "size-3.5" },
    }));
    const __VLS_44 = __VLS_43({
        ...{ class: "size-3.5" },
    }, ...__VLS_functionalComponentArgsRest(__VLS_43));
    /** @type {__VLS_StyleScopedClasses['size-3.5']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "grid grid-cols-[repeat(auto-fill,minmax(220px,1fr))] gap-3" },
    });
    /** @type {__VLS_StyleScopedClasses['grid']} */ ;
    /** @type {__VLS_StyleScopedClasses['grid-cols-[repeat(auto-fill,minmax(220px,1fr))]']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-3']} */ ;
    const __VLS_47 = __VLS_tryAsConstant((store.value.myVoices));
    for (const [v] of __VLS_vFor(__VLS_nonNull(__VLS_47))) {
        const __VLS_48 = VoiceAssetCard;
        // @ts-ignore
        const __VLS_49 = __VLS_asFunctionalComponent1(__VLS_48, new __VLS_48({
            // @ts-ignore
            key: (v.id), voice: (v),
        }));
        const __VLS_50 = __VLS_49({
            key: (v.id),
            voice: (v),
        }, ...__VLS_functionalComponentArgsRest(__VLS_49));
        // @ts-ignore
        [store,];
    }
    // @ts-ignore
    [];
    return {};
};
void [__VLS_template];
const __VLS_export = (await import('vue')).defineComponent({});
export default {};
