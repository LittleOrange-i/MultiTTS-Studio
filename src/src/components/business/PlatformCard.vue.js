/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { computed } from "vue";
import { Package, Target, Zap, Palette, ArrowRight, Info } from "lucide-vue-next";
import Badge from "@/components/ui/Badge.vue";
import Tooltip from "@/components/ui/Tooltip.vue";
import { cn } from "@/lib/utils";
const { defineProps, defineEmits, } = {};
const props = defineProps();
const emit = defineEmits();
const icons = {
    offline: Package,
    gsv: Target,
    index: Zap,
    breeze: Palette,
};
const icon = computed(() => icons[props.meta.id]);
/** 显存是否达到建议值：仅影响提示文案与颜色，不参与可用性判定 */
const vramEnough = computed(() => props.vramTotal >= props.meta.recommendVram);
const topBar = computed(() => ({
    offline: "bg-plat-offline",
    gsv: "bg-plat-gsv",
    index: "bg-plat-index",
    breeze: "bg-plat-breeze",
})[props.meta.id]);
const iconColor = computed(() => ({
    offline: "text-plat-offline",
    gsv: "text-plat-gsv",
    index: "text-plat-index",
    breeze: "text-plat-breeze",
})[props.meta.id]);
const chips = computed(() => {
    switch (props.meta.id) {
        case "offline":
            return ["断网可用", "导入即用", "真离线"];
        case "gsv":
            return ["微调训练", "最像", "中文最强"];
        case "index":
            return ["五语种", "零样本", "情感控制"];
        case "breeze":
            return ["声音设计", "免录音", "50+语言"];
    }
});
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
    __VLS_withDotValue(vramEnough, {});
    __VLS_asFunctionalElement1(__VLS_intrinsics.button, __VLS_intrinsics.button)({
        ...{ onClick: (...[$event]) => {
                void $event;
                return (__VLS_unwrap(emit, {})('select'));
                // @ts-ignore
                [emit,];
            } },
        ...{ class: (__VLS_unwrap(cn, {})('group relative flex h-full w-full flex-col overflow-hidden rounded-[var(--radius-card)] border bg-card text-left transi-feedback active:translate-y-px active:shadow-none', __VLS_ctx.active
                ? 'border-primary shadow-[var(--shadow-raised)] ring-1 ring-primary/25'
                : 'border-border shadow-[var(--shadow-card)] hover:border-border-card-hover hover:shadow-[var(--shadow-raised)]')) },
    });
    __VLS_asFunctionalElement1(__VLS_intrinsics.span)({
        ...{ class: (__VLS_unwrap(cn, {})('h-1 w-full', __VLS_unwrap(topBar, {}), __VLS_ctx.active ? '' : 'opacity-90')) },
    });
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "flex flex-col gap-2.5 p-3.5" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-col']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-2.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['p-3.5']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "flex items-start justify-between gap-2" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-start']} */ ;
    /** @type {__VLS_StyleScopedClasses['justify-between']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "flex items-center gap-2.5" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-2.5']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "flex size-9 shrink-0 items-center justify-center rounded-[var(--radius-control)] border border-border bg-card shadow-[var(--shadow-control)] transi-feedback group-hover:border-border-card-hover" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['size-9']} */ ;
    /** @type {__VLS_StyleScopedClasses['shrink-0']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['justify-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-control)]']} */ ;
    /** @type {__VLS_StyleScopedClasses['border']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
    /** @type {__VLS_StyleScopedClasses['bg-card']} */ ;
    /** @type {__VLS_StyleScopedClasses['shadow-[var(--shadow-control)]']} */ ;
    /** @type {__VLS_StyleScopedClasses['transi-feedback']} */ ;
    /** @type {__VLS_StyleScopedClasses['group-hover:border-border-card-hover']} */ ;
    const __VLS_0 = (__VLS_unwrap(icon, {}));
    // @ts-ignore
    const __VLS_1 = __VLS_asFunctionalComponent1(__VLS_0, new __VLS_0({
        // @ts-ignore
        ...{ class: "size-[18px]" }, ...{ class: (__VLS_unwrap(iconColor, {})) },
    }));
    const __VLS_2 = __VLS_1({
        ...{ class: "size-[18px]" },
        ...{ class: (__VLS_unwrap(iconColor, {})) },
    }, ...__VLS_functionalComponentArgsRest(__VLS_1));
    /** @type {__VLS_StyleScopedClasses['size-[18px]']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "min-w-0" },
    });
    /** @type {__VLS_StyleScopedClasses['min-w-0']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "flex items-center gap-1.5" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-1.5']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
        ...{ class: "truncate text-[15px] font-semibold leading-[20px]" },
    });
    /** @type {__VLS_StyleScopedClasses['truncate']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-[15px]']} */ ;
    /** @type {__VLS_StyleScopedClasses['font-semibold']} */ ;
    /** @type {__VLS_StyleScopedClasses['leading-[20px]']} */ ;
    (__VLS_ctx.meta.name);
    if (__VLS_ctx.meta.recommend) {
        const __VLS_5 = Badge || Badge;
        // @ts-ignore
        const __VLS_6 = __VLS_asFunctionalComponent1(__VLS_5, new __VLS_5({
        // @ts-ignore
        }));
        const __VLS_7 = __VLS_6({}, ...__VLS_functionalComponentArgsRest(__VLS_6));
        var __VLS_8;
        const { default: __VLS_10 } = __VLS_nonNull(__VLS_8.slots);
        // @ts-ignore
        [cn, cn, active, active, topBar, icon, iconColor, meta, meta,];
    }
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "truncate text-xs text-muted-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['truncate']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-xs']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
    (__VLS_ctx.meta.tagline);
    let __VLS_11;
    /** @ts-ignore @type { | typeof ArrowRight} */
    ArrowRight;
    // @ts-ignore
    const __VLS_12 = __VLS_asFunctionalComponent1(__VLS_11, new __VLS_11({
        // @ts-ignore
        ...{ class: "mt-1 size-3.5 shrink-0 text-faint-foreground transi-feedback group-hover:text-foreground" },
    }));
    const __VLS_13 = __VLS_12({
        ...{ class: "mt-1 size-3.5 shrink-0 text-faint-foreground transi-feedback group-hover:text-foreground" },
    }, ...__VLS_functionalComponentArgsRest(__VLS_12));
    /** @type {__VLS_StyleScopedClasses['mt-1']} */ ;
    /** @type {__VLS_StyleScopedClasses['size-3.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['shrink-0']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
    /** @type {__VLS_StyleScopedClasses['transi-feedback']} */ ;
    /** @type {__VLS_StyleScopedClasses['group-hover:text-foreground']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "flex flex-wrap gap-1" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-wrap']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-1']} */ ;
    const __VLS_16 = __VLS_tryAsConstant((__VLS_unwrap(chips, {})));
    for (const [c] of __VLS_vFor(__VLS_nonNull(__VLS_16))) {
        const __VLS_17 = Badge || Badge;
        // @ts-ignore
        const __VLS_18 = __VLS_asFunctionalComponent1(__VLS_17, new __VLS_17({
            // @ts-ignore
            key: (c), variant: "secondary",
        }));
        const __VLS_19 = __VLS_18({
            key: (c),
            variant: "secondary",
        }, ...__VLS_functionalComponentArgsRest(__VLS_18));
        var __VLS_20;
        const { default: __VLS_22 } = __VLS_nonNull(__VLS_20.slots);
        (c);
        // @ts-ignore
        [meta, chips,];
        // @ts-ignore
        [];
    }
    if (__VLS_ctx.meta.licenseNote === 'non-commercial') {
        const __VLS_23 = Badge || Badge;
        // @ts-ignore
        const __VLS_24 = __VLS_asFunctionalComponent1(__VLS_23, new __VLS_23({
            // @ts-ignore
            variant: "warning",
        }));
        const __VLS_25 = __VLS_24({
            variant: "warning",
        }, ...__VLS_functionalComponentArgsRest(__VLS_24));
        var __VLS_26;
        const { default: __VLS_28 } = __VLS_nonNull(__VLS_26.slots);
        // @ts-ignore
        [meta,];
    }
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "flex items-center gap-1 text-2xs" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-1']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
    let __VLS_29;
    /** @ts-ignore @type { | typeof Info} */
    Info;
    // @ts-ignore
    const __VLS_30 = __VLS_asFunctionalComponent1(__VLS_29, new __VLS_29({
        // @ts-ignore
        ...{ class: "size-3 shrink-0" }, ...{ class: (vramEnough.value ? 'text-faint-foreground' : 'text-warning') },
    }));
    const __VLS_31 = __VLS_30({
        ...{ class: "size-3 shrink-0" },
        ...{ class: (vramEnough.value ? 'text-faint-foreground' : 'text-warning') },
    }, ...__VLS_functionalComponentArgsRest(__VLS_30));
    /** @type {__VLS_StyleScopedClasses['size-3']} */ ;
    /** @type {__VLS_StyleScopedClasses['shrink-0']} */ ;
    const __VLS_34 = Tooltip || Tooltip;
    // @ts-ignore
    const __VLS_35 = __VLS_asFunctionalComponent1(__VLS_34, new __VLS_34({
        // @ts-ignore
        content: (`建议 ${__VLS_ctx.meta.recommendVram}GB 以获得流畅体验 · 当前 ${__VLS_ctx.vramTotal}GB`),
    }));
    const __VLS_36 = __VLS_35({
        content: (`建议 ${__VLS_ctx.meta.recommendVram}GB 以获得流畅体验 · 当前 ${__VLS_ctx.vramTotal}GB`),
    }, ...__VLS_functionalComponentArgsRest(__VLS_35));
    var __VLS_37;
    const { default: __VLS_39 } = __VLS_nonNull(__VLS_37.slots);
    __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
        ...{ class: (vramEnough.value ? 'text-faint-foreground' : 'font-medium text-warning') },
    });
    (__VLS_ctx.meta.recommendVram);
    (vramEnough.value ? "" : " · 可运行，较慢");
    // @ts-ignore
    [meta, meta, vramEnough, vramEnough, vramEnough, vramTotal,];
    // @ts-ignore
    [];
    return {};
};
void [__VLS_template];
const __VLS_export = (await import('vue')).defineComponent({
    __typeEmits: {},
    __typeProps: {},
});
export default {};
