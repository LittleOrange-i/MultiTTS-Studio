/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { computed } from "vue";
import { useRoute } from "vue-router";
import { Minus, Square, X, Command } from "lucide-vue-next";
import { useAppStore } from "@/stores/app";
/** L2 骨架层 · AppTitleBar（v1.1 §3.1）
 * 56px 无边框自绘标题栏：窗口按钮组 + 面包屑 + ⌘K
 * 不透明实底 #EBEBEB（删除 v1.0 的 /80 + backdrop-blur） */
const store = useAppStore();
const route = useRoute();
const crumbs = computed(() => {
    const names = {
        home: [],
        wizard: ["离线语音包向导"],
        training: ["训练监控"],
        materials: ["素材库"],
        voices: ["音色库"],
    };
    return names[route.name] ?? [];
});
/** 窗口操作（§6 无边框窗自绘）：仅 Tauri 运行时生效，浏览器态降级为装饰 */
const isTauriRuntime = "__TAURI_INTERNALS__" in window;
async function winAction(action) {
    if (!isTauriRuntime)
        return;
    try {
        const { getCurrentWindow } = await import("@tauri-apps/api/window");
        const win = getCurrentWindow();
        if (action === "minimize")
            await win.minimize();
        else if (action === "toggleMaximize")
            await win.toggleMaximize();
        else
            await win.close();
    }
    catch {
        /* 权限缺失时不阻断界面交互 */
    }
}
const __VLS_ctx = {};
let __VLS_components;
let __VLS_intrinsics;
let __VLS_directives;
void __VLS_ctx, __VLS_components, __VLS_intrinsics, __VLS_directives;
const __VLS_template = () => {
    __VLS_withDotValue(store, {});
    __VLS_asFunctionalElement1(__VLS_intrinsics.header, __VLS_intrinsics.header)({
        'data-tauri-drag-region': true,
        ...{ class: "z-(--z-fixed-col) flex h-14 shrink-0 select-none items-center gap-3 border-b border-border bg-window px-3" },
    });
    /** @type {__VLS_StyleScopedClasses['z-(--z-fixed-col)']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['h-14']} */ ;
    /** @type {__VLS_StyleScopedClasses['shrink-0']} */ ;
    /** @type {__VLS_StyleScopedClasses['select-none']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-3']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-b']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
    /** @type {__VLS_StyleScopedClasses['bg-window']} */ ;
    /** @type {__VLS_StyleScopedClasses['px-3']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "flex items-center gap-0.5" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-0.5']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.button, __VLS_intrinsics.button)({
        ...{ onClick: (...[$event]) => {
                void $event;
                return (winAction('minimize'));
            } },
        type: "button",
        ...{ class: "inline-flex h-5 w-7 items-center justify-center rounded-[var(--radius-chip)] text-muted-foreground transi-fast hover:bg-caption-hover hover:text-foreground active:bg-caption-hover focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring" },
        title: "最小化",
    });
    /** @type {__VLS_StyleScopedClasses['inline-flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['h-5']} */ ;
    /** @type {__VLS_StyleScopedClasses['w-7']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['justify-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-chip)]']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
    /** @type {__VLS_StyleScopedClasses['transi-fast']} */ ;
    /** @type {__VLS_StyleScopedClasses['hover:bg-caption-hover']} */ ;
    /** @type {__VLS_StyleScopedClasses['hover:text-foreground']} */ ;
    /** @type {__VLS_StyleScopedClasses['active:bg-caption-hover']} */ ;
    /** @type {__VLS_StyleScopedClasses['focus-visible:outline-2']} */ ;
    /** @type {__VLS_StyleScopedClasses['focus-visible:outline-offset-0']} */ ;
    /** @type {__VLS_StyleScopedClasses['focus-visible:outline-ring']} */ ;
    let __VLS_0;
    /** @ts-ignore @type { | typeof Minus} */
    Minus;
    // @ts-ignore
    const __VLS_1 = __VLS_asFunctionalComponent1(__VLS_0, new __VLS_0({
        // @ts-ignore
        ...{ class: "size-3" },
    }));
    const __VLS_2 = __VLS_1({
        ...{ class: "size-3" },
    }, ...__VLS_functionalComponentArgsRest(__VLS_1));
    /** @type {__VLS_StyleScopedClasses['size-3']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.button, __VLS_intrinsics.button)({
        ...{ onClick: (...[$event]) => {
                void $event;
                return (winAction('toggleMaximize'));
            } },
        type: "button",
        ...{ class: "inline-flex h-5 w-7 items-center justify-center rounded-[var(--radius-chip)] text-muted-foreground transi-fast hover:bg-caption-hover hover:text-foreground active:bg-caption-hover focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring" },
        title: "最大化",
    });
    /** @type {__VLS_StyleScopedClasses['inline-flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['h-5']} */ ;
    /** @type {__VLS_StyleScopedClasses['w-7']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['justify-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-chip)]']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
    /** @type {__VLS_StyleScopedClasses['transi-fast']} */ ;
    /** @type {__VLS_StyleScopedClasses['hover:bg-caption-hover']} */ ;
    /** @type {__VLS_StyleScopedClasses['hover:text-foreground']} */ ;
    /** @type {__VLS_StyleScopedClasses['active:bg-caption-hover']} */ ;
    /** @type {__VLS_StyleScopedClasses['focus-visible:outline-2']} */ ;
    /** @type {__VLS_StyleScopedClasses['focus-visible:outline-offset-0']} */ ;
    /** @type {__VLS_StyleScopedClasses['focus-visible:outline-ring']} */ ;
    let __VLS_5;
    /** @ts-ignore @type { | typeof Square} */
    Square;
    // @ts-ignore
    const __VLS_6 = __VLS_asFunctionalComponent1(__VLS_5, new __VLS_5({
        // @ts-ignore
        ...{ class: "size-2.5" },
    }));
    const __VLS_7 = __VLS_6({
        ...{ class: "size-2.5" },
    }, ...__VLS_functionalComponentArgsRest(__VLS_6));
    /** @type {__VLS_StyleScopedClasses['size-2.5']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.button, __VLS_intrinsics.button)({
        ...{ onClick: (...[$event]) => {
                void $event;
                return (winAction('close'));
            } },
        type: "button",
        ...{ class: "inline-flex h-5 w-7 items-center justify-center rounded-[var(--radius-chip)] text-muted-foreground transi-fast hover:bg-caption-close hover:text-white active:bg-caption-close focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring" },
        title: "关闭",
    });
    /** @type {__VLS_StyleScopedClasses['inline-flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['h-5']} */ ;
    /** @type {__VLS_StyleScopedClasses['w-7']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['justify-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-chip)]']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
    /** @type {__VLS_StyleScopedClasses['transi-fast']} */ ;
    /** @type {__VLS_StyleScopedClasses['hover:bg-caption-close']} */ ;
    /** @type {__VLS_StyleScopedClasses['hover:text-white']} */ ;
    /** @type {__VLS_StyleScopedClasses['active:bg-caption-close']} */ ;
    /** @type {__VLS_StyleScopedClasses['focus-visible:outline-2']} */ ;
    /** @type {__VLS_StyleScopedClasses['focus-visible:outline-offset-0']} */ ;
    /** @type {__VLS_StyleScopedClasses['focus-visible:outline-ring']} */ ;
    let __VLS_10;
    /** @ts-ignore @type { | typeof X} */
    X;
    // @ts-ignore
    const __VLS_11 = __VLS_asFunctionalComponent1(__VLS_10, new __VLS_10({
        // @ts-ignore
        ...{ class: "size-3.5" },
    }));
    const __VLS_12 = __VLS_11({
        ...{ class: "size-3.5" },
    }, ...__VLS_functionalComponentArgsRest(__VLS_11));
    /** @type {__VLS_StyleScopedClasses['size-3.5']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.nav, __VLS_intrinsics.nav)({
        'data-tauri-drag-region': true,
        ...{ class: "flex items-center gap-1.5 text-xs" },
        'aria-label': "面包屑",
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-1.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-xs']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
        ...{ class: "font-semibold text-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['font-semibold']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
    (store.value.projectName);
    const __VLS_15 = __VLS_tryAsConstant((__VLS_unwrap(crumbs, {})));
    for (const [c] of __VLS_vFor(__VLS_nonNull(__VLS_15))) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.template)({
            key: (c),
        });
        __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
            ...{ class: "text-faint-foreground" },
        });
        /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
            ...{ class: "text-muted-foreground" },
        });
        /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
        (c);
        // @ts-ignore
        [store, crumbs,];
    }
    __VLS_asFunctionalElement1(__VLS_intrinsics.div)({
        ...{ class: "flex-1 self-stretch" },
        'data-tauri-drag-region': true,
    });
    /** @type {__VLS_StyleScopedClasses['flex-1']} */ ;
    /** @type {__VLS_StyleScopedClasses['self-stretch']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.button, __VLS_intrinsics.button)({
        ...{ onClick: (...[$event]) => {
                void $event;
                return (store.value.cmdkOpen = true);
                // @ts-ignore
                [store,];
            } },
        ...{ class: "inline-flex h-7 items-center gap-1.5 rounded-[var(--radius-control)] border border-border-strong bg-card px-2 text-xs text-muted-foreground shadow-[var(--shadow-control)] transi-feedback hover:border-border-hover hover:bg-accent-subtle hover:text-foreground active:translate-y-px active:shadow-none" },
    });
    /** @type {__VLS_StyleScopedClasses['inline-flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['h-7']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-1.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-control)]']} */ ;
    /** @type {__VLS_StyleScopedClasses['border']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-border-strong']} */ ;
    /** @type {__VLS_StyleScopedClasses['bg-card']} */ ;
    /** @type {__VLS_StyleScopedClasses['px-2']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-xs']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
    /** @type {__VLS_StyleScopedClasses['shadow-[var(--shadow-control)]']} */ ;
    /** @type {__VLS_StyleScopedClasses['transi-feedback']} */ ;
    /** @type {__VLS_StyleScopedClasses['hover:border-border-hover']} */ ;
    /** @type {__VLS_StyleScopedClasses['hover:bg-accent-subtle']} */ ;
    /** @type {__VLS_StyleScopedClasses['hover:text-foreground']} */ ;
    /** @type {__VLS_StyleScopedClasses['active:translate-y-px']} */ ;
    /** @type {__VLS_StyleScopedClasses['active:shadow-none']} */ ;
    let __VLS_16;
    /** @ts-ignore @type { | typeof Command} */
    Command;
    // @ts-ignore
    const __VLS_17 = __VLS_asFunctionalComponent1(__VLS_16, new __VLS_16({
        // @ts-ignore
        ...{ class: "size-3" },
    }));
    const __VLS_18 = __VLS_17({
        ...{ class: "size-3" },
    }, ...__VLS_functionalComponentArgsRest(__VLS_17));
    /** @type {__VLS_StyleScopedClasses['size-3']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.kbd, __VLS_intrinsics.kbd)({
        ...{ class: "rounded-[var(--radius-chip)] border border-border bg-muted px-1 text-2xs text-muted-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-chip)]']} */ ;
    /** @type {__VLS_StyleScopedClasses['border']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
    /** @type {__VLS_StyleScopedClasses['bg-muted']} */ ;
    /** @type {__VLS_StyleScopedClasses['px-1']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({});
    // @ts-ignore
    [];
    return {};
};
void [__VLS_template];
const __VLS_export = (await import('vue')).defineComponent({});
export default {};
