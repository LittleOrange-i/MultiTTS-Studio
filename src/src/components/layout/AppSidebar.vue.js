/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { useRoute } from "vue-router";
import { Home, Package, Target, Zap, Palette, FolderOpen, AudioLines, Settings, Cpu, PanelLeftClose, PanelLeft, } from "lucide-vue-next";
import { useAppStore, PLATFORMS } from "@/stores/app";
import Tooltip from "@/components/ui/Tooltip.vue";
import { cn } from "@/lib/utils";
/** L2 骨架层 · AppSidebar（v1.1 §3.2）
 * 232px 可折叠→64px；#F0F0F0 实底
 * 选中态：白底 + 1px 描边 + 左侧 3px 主色指示条 + 600 字重
 * 底部平台状态迷你仪表（GPU/显存/磁盘） */
const store = useAppStore();
const route = useRoute();
const nav = [
    { label: "首页", icon: Home, to: "/" },
    { label: "离线包", icon: Package, to: "/wizard/offline", platform: "offline" },
    { label: "GSV", icon: Target, to: "/wizard/gsv", platform: "gsv" },
    { label: "Index", icon: Zap, to: "/wizard/index", platform: "index" },
    { label: "Breeze", icon: Palette, to: "/wizard/breeze", platform: "breeze" },
    { label: "素材库", icon: FolderOpen, to: "/materials" },
    { label: "音色库", icon: AudioLines, to: "/voices" },
    { label: "设置", icon: Settings, to: "/settings" },
];
const platIcon = {
    offline: "bg-plat-offline",
    gsv: "bg-plat-gsv",
    index: "bg-plat-index",
    breeze: "bg-plat-breeze",
};
function isActive(item) {
    if (item.platform)
        return route.path === item.to;
    return route.path === item.to;
}
const __VLS_ctx = {};
let __VLS_components;
let __VLS_intrinsics;
let __VLS_directives;
void __VLS_ctx, __VLS_components, __VLS_intrinsics, __VLS_directives;
const __VLS_template = () => {
    __VLS_withDotValue(store, {});
    __VLS_withDotValue(platIcon, {});
    void {};
    __VLS_asFunctionalElement1(__VLS_intrinsics.aside, __VLS_intrinsics.aside)({
        ...{ class: "z-(--z-fixed-col) flex shrink-0 flex-col border-r border-border bg-sidebar transition-[width] duration-200 ease-out" },
        ...{ class: (store.value.sidebarCollapsed ? 'w-16' : 'w-[232px]') },
    });
    /** @type {__VLS_StyleScopedClasses['z-(--z-fixed-col)']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['shrink-0']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-col']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-r']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
    /** @type {__VLS_StyleScopedClasses['bg-sidebar']} */ ;
    /** @type {__VLS_StyleScopedClasses['transition-[width]']} */ ;
    /** @type {__VLS_StyleScopedClasses['duration-200']} */ ;
    /** @type {__VLS_StyleScopedClasses['ease-out']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "flex h-10 items-center px-2" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['h-10']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['px-2']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.button, __VLS_intrinsics.button)({
        ...{ onClick: (...[$event]) => {
                void $event;
                return (store.value.sidebarCollapsed = !store.value.sidebarCollapsed);
                // @ts-ignore
                [store, store, store,];
            } },
        ...{ class: "inline-flex size-7 items-center justify-center rounded-[var(--radius-control)] text-muted-foreground transi-fast hover:bg-accent hover:text-foreground active:bg-accent" },
        title: (store.value.sidebarCollapsed ? '展开侧栏' : '收起侧栏'),
    });
    /** @type {__VLS_StyleScopedClasses['inline-flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['size-7']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['justify-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-control)]']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
    /** @type {__VLS_StyleScopedClasses['transi-fast']} */ ;
    /** @type {__VLS_StyleScopedClasses['hover:bg-accent']} */ ;
    /** @type {__VLS_StyleScopedClasses['hover:text-foreground']} */ ;
    /** @type {__VLS_StyleScopedClasses['active:bg-accent']} */ ;
    if (!store.value.sidebarCollapsed) {
        let __VLS_0;
        /** @ts-ignore @type { | typeof PanelLeftClose} */
        PanelLeftClose;
        // @ts-ignore
        const __VLS_1 = __VLS_asFunctionalComponent1(__VLS_0, new __VLS_0({
            // @ts-ignore
            ...{ class: "size-4" },
        }));
        const __VLS_2 = __VLS_1({
            ...{ class: "size-4" },
        }, ...__VLS_functionalComponentArgsRest(__VLS_1));
        /** @type {__VLS_StyleScopedClasses['size-4']} */ ;
    }
    else {
        let __VLS_5;
        /** @ts-ignore @type { | typeof PanelLeft} */
        PanelLeft;
        // @ts-ignore
        const __VLS_6 = __VLS_asFunctionalComponent1(__VLS_5, new __VLS_5({
            // @ts-ignore
            ...{ class: "size-4" },
        }));
        const __VLS_7 = __VLS_6({
            ...{ class: "size-4" },
        }, ...__VLS_functionalComponentArgsRest(__VLS_6));
        /** @type {__VLS_StyleScopedClasses['size-4']} */ ;
    }
    __VLS_asFunctionalElement1(__VLS_intrinsics.nav, __VLS_intrinsics.nav)({
        ...{ class: "flex-1 space-y-0.5 px-2" },
        'aria-label': "主导航",
    });
    /** @type {__VLS_StyleScopedClasses['flex-1']} */ ;
    /** @type {__VLS_StyleScopedClasses['space-y-0.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['px-2']} */ ;
    const __VLS_10 = __VLS_tryAsConstant((__VLS_unwrap(nav, {})));
    for (const [item] of __VLS_vFor(__VLS_nonNull(__VLS_10))) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.template)({
            key: (item.label),
        });
        const __VLS_11 = Tooltip || Tooltip;
        // @ts-ignore
        const __VLS_12 = __VLS_asFunctionalComponent1(__VLS_11, new __VLS_11({
            // @ts-ignore
            content: (item.label), side: "right", ...{ class: ('w-full') },
        }));
        const __VLS_13 = __VLS_12({
            content: (item.label),
            side: "right",
            ...{ class: ('w-full') },
        }, ...__VLS_functionalComponentArgsRest(__VLS_12));
        /** @type {__VLS_StyleScopedClasses['w-full']} */ ;
        var __VLS_14;
        const { default: __VLS_16 } = __VLS_nonNull(__VLS_14.slots);
        let __VLS_17;
        /** @ts-ignore @type { | typeof __VLS_components.routerLink | typeof __VLS_components.RouterLink | typeof __VLS_components['router-link'] | typeof __VLS_components.routerLink | typeof __VLS_components.RouterLink | typeof __VLS_components['router-link']} */
        routerLink;
        // @ts-ignore
        const __VLS_18 = __VLS_asFunctionalComponent1(__VLS_17, new __VLS_17({
            // @ts-ignore
            to: (item.to), ...{ class: "relative flex h-8 items-center gap-2.5 rounded-[var(--radius-control)] border px-2 text-sm transi-feedback focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring" }, ...{ class: (__VLS_unwrap(cn, {})(isActive(item)
                    ? 'border-border bg-card font-semibold text-foreground shadow-[var(--shadow-card)]'
                    : 'border-transparent text-muted-foreground hover:bg-accent hover:text-foreground active:bg-accent-subtle', store.value.sidebarCollapsed && 'justify-center px-0')) },
        }));
        const __VLS_19 = __VLS_18({
            to: (item.to),
            ...{ class: "relative flex h-8 items-center gap-2.5 rounded-[var(--radius-control)] border px-2 text-sm transi-feedback focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring" },
            ...{ class: (__VLS_unwrap(cn, {})(isActive(item)
                    ? 'border-border bg-card font-semibold text-foreground shadow-[var(--shadow-card)]'
                    : 'border-transparent text-muted-foreground hover:bg-accent hover:text-foreground active:bg-accent-subtle', store.value.sidebarCollapsed && 'justify-center px-0')) },
        }, ...__VLS_functionalComponentArgsRest(__VLS_18));
        /** @type {__VLS_StyleScopedClasses['relative']} */ ;
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['h-8']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-2.5']} */ ;
        /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-control)]']} */ ;
        /** @type {__VLS_StyleScopedClasses['border']} */ ;
        /** @type {__VLS_StyleScopedClasses['px-2']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
        /** @type {__VLS_StyleScopedClasses['transi-feedback']} */ ;
        /** @type {__VLS_StyleScopedClasses['focus-visible:outline-2']} */ ;
        /** @type {__VLS_StyleScopedClasses['focus-visible:outline-offset-0']} */ ;
        /** @type {__VLS_StyleScopedClasses['focus-visible:outline-ring']} */ ;
        var __VLS_20;
        const { default: __VLS_22 } = __VLS_nonNull(__VLS_20.slots);
        let __VLS_23;
        /** @ts-ignore @type { | typeof __VLS_components.Transition | typeof __VLS_components.Transition} */
        Transition;
        // @ts-ignore
        const __VLS_24 = __VLS_asFunctionalComponent1(__VLS_23, new __VLS_23({
            // @ts-ignore
            name: "indicator",
        }));
        const __VLS_25 = __VLS_24({
            name: "indicator",
        }, ...__VLS_functionalComponentArgsRest(__VLS_24));
        var __VLS_26;
        const { default: __VLS_28 } = __VLS_nonNull(__VLS_26.slots);
        if (isActive(item)) {
            __VLS_asFunctionalElement1(__VLS_intrinsics.span)({
                ...{ class: "absolute left-0 top-1/2 h-4 w-[3px] rounded-r-[2px] bg-primary" },
                ...{ style: {} },
                'aria-hidden': "true",
            });
            /** @type {__VLS_StyleScopedClasses['absolute']} */ ;
            /** @type {__VLS_StyleScopedClasses['left-0']} */ ;
            /** @type {__VLS_StyleScopedClasses['top-1/2']} */ ;
            /** @type {__VLS_StyleScopedClasses['h-4']} */ ;
            /** @type {__VLS_StyleScopedClasses['w-[3px]']} */ ;
            /** @type {__VLS_StyleScopedClasses['rounded-r-[2px]']} */ ;
            /** @type {__VLS_StyleScopedClasses['bg-primary']} */ ;
        }
        // @ts-ignore
        [store, store, store, nav, cn,];
        const __VLS_29 = (item.icon);
        // @ts-ignore
        const __VLS_30 = __VLS_asFunctionalComponent1(__VLS_29, new __VLS_29({
            // @ts-ignore
            ...{ class: "size-4 shrink-0" }, ...{ class: (isActive(item) ? 'text-primary' : 'text-faint-foreground') },
        }));
        const __VLS_31 = __VLS_30({
            ...{ class: "size-4 shrink-0" },
            ...{ class: (isActive(item) ? 'text-primary' : 'text-faint-foreground') },
        }, ...__VLS_functionalComponentArgsRest(__VLS_30));
        /** @type {__VLS_StyleScopedClasses['size-4']} */ ;
        /** @type {__VLS_StyleScopedClasses['shrink-0']} */ ;
        if (!store.value.sidebarCollapsed) {
            __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({});
            (item.label);
        }
        // @ts-ignore
        [store,];
        // @ts-ignore
        [];
        // @ts-ignore
        [];
    }
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "border-t border-border p-2.5" },
    });
    /** @type {__VLS_StyleScopedClasses['border-t']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
    /** @type {__VLS_StyleScopedClasses['p-2.5']} */ ;
    if (!store.value.sidebarCollapsed) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "space-y-1.5" },
        });
        /** @type {__VLS_StyleScopedClasses['space-y-1.5']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "flex items-center gap-1.5 text-2xs text-muted-foreground" },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-1.5']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
        let __VLS_34;
        /** @ts-ignore @type { | typeof Cpu} */
        Cpu;
        // @ts-ignore
        const __VLS_35 = __VLS_asFunctionalComponent1(__VLS_34, new __VLS_34({
            // @ts-ignore
            ...{ class: "size-3 shrink-0 text-faint-foreground" },
        }));
        const __VLS_36 = __VLS_35({
            ...{ class: "size-3 shrink-0 text-faint-foreground" },
        }, ...__VLS_functionalComponentArgsRest(__VLS_35));
        /** @type {__VLS_StyleScopedClasses['size-3']} */ ;
        /** @type {__VLS_StyleScopedClasses['shrink-0']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
            ...{ class: "truncate" },
        });
        /** @type {__VLS_StyleScopedClasses['truncate']} */ ;
        (store.value.gpuName);
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "flex items-center gap-1.5 text-2xs text-muted-foreground tnum" },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-1.5']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
        /** @type {__VLS_StyleScopedClasses['tnum']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({});
        (store.value.vramUsed);
        (store.value.vramTotal);
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "flex items-center gap-2 pt-1" },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
        /** @type {__VLS_StyleScopedClasses['pt-1']} */ ;
        const __VLS_39 = __VLS_tryAsConstant((__VLS_unwrap(PLATFORMS, {})));
        for (const [p] of __VLS_vFor(__VLS_nonNull(__VLS_39))) {
            const __VLS_40 = Tooltip || Tooltip;
            // @ts-ignore
            const __VLS_41 = __VLS_asFunctionalComponent1(__VLS_40, new __VLS_40({
                // @ts-ignore
                key: (p.id), content: (`${p.name} · ${store.value.engineStatus[p.id] === 'ready' ? '就绪' : store.value.engineStatus[p.id] === 'running' ? '运行中' : '未安装'}`), side: "right",
            }));
            const __VLS_42 = __VLS_41({
                key: (p.id),
                content: (`${p.name} · ${store.value.engineStatus[p.id] === 'ready' ? '就绪' : store.value.engineStatus[p.id] === 'running' ? '运行中' : '未安装'}`),
                side: "right",
            }, ...__VLS_functionalComponentArgsRest(__VLS_41));
            var __VLS_43;
            const { default: __VLS_45 } = __VLS_nonNull(__VLS_43.slots);
            __VLS_asFunctionalElement1(__VLS_intrinsics.span)({
                ...{ class: "size-2 rounded-full transi-feedback" },
                ...{ class: (__VLS_unwrap(cn, {})(store.value.engineStatus[p.id] === 'not-installed'
                        ? 'bg-border-strong'
                        : platIcon.value[p.id])) },
            });
            /** @type {__VLS_StyleScopedClasses['size-2']} */ ;
            /** @type {__VLS_StyleScopedClasses['rounded-full']} */ ;
            /** @type {__VLS_StyleScopedClasses['transi-feedback']} */ ;
            // @ts-ignore
            [store, store, store, store, store, store, store, cn, PLATFORMS, platIcon,];
            // @ts-ignore
            [];
        }
    }
    else {
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "flex flex-col items-center gap-2" },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['flex-col']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
        let __VLS_46;
        /** @ts-ignore @type { | typeof Cpu} */
        Cpu;
        // @ts-ignore
        const __VLS_47 = __VLS_asFunctionalComponent1(__VLS_46, new __VLS_46({
            // @ts-ignore
            ...{ class: "size-3.5 text-faint-foreground" },
        }));
        const __VLS_48 = __VLS_47({
            ...{ class: "size-3.5 text-faint-foreground" },
        }, ...__VLS_functionalComponentArgsRest(__VLS_47));
        /** @type {__VLS_StyleScopedClasses['size-3.5']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
        const __VLS_51 = __VLS_tryAsConstant((__VLS_unwrap(PLATFORMS, {})));
        for (const [p] of __VLS_vFor(__VLS_nonNull(__VLS_51))) {
            __VLS_asFunctionalElement1(__VLS_intrinsics.span)({
                key: (p.id),
                ...{ class: "size-2 rounded-full" },
                ...{ class: (__VLS_unwrap(cn, {})(store.value.engineStatus[p.id] === 'not-installed' ? 'bg-border-strong' : platIcon.value[p.id])) },
            });
            /** @type {__VLS_StyleScopedClasses['size-2']} */ ;
            /** @type {__VLS_StyleScopedClasses['rounded-full']} */ ;
            // @ts-ignore
            [store, cn, PLATFORMS, platIcon,];
        }
    }
    // @ts-ignore
    [];
    return {};
};
void [__VLS_template];
const __VLS_export = (await import('vue')).defineComponent({});
export default {};
