/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { onMounted, computed } from "vue";
import { useRoute } from "vue-router";
import { useAppStore } from "@/stores/app";
import AppTitleBar from "@/components/layout/AppTitleBar.vue";
import AppSidebar from "@/components/layout/AppSidebar.vue";
import AppInspector from "@/components/layout/AppInspector.vue";
import AppStatusBar from "@/components/layout/AppStatusBar.vue";
import CommandPalette from "@/components/business/CommandPalette.vue";
import Toaster from "@/components/ui/Toaster.vue";
import { useGlobalShortcuts } from "@/composables/useGlobalShortcuts";
/** App Shell（§2 三栏布局）
 * ① 标题栏 56px  ② 侧栏 232↔64  ③ 主内容  ④ 检查器 300  ⑤ 状态栏 32
 * v1.1：四层灰阶底座由各骨架组件自带（window / sidebar / background / card） */
const store = useAppStore();
useGlobalShortcuts();
/** 骨架层右栏：仅当路由显式声明 meta.inspector 时挂载
 * 训练/素材页自带右栏（ownInspector），首页/音色库/设置无右栏需求 ——
 * 默认不挂载，避免出现 300px 空槽竖条挤压内容区（识图审计修复） */
const route = useRoute();
const showShellInspector = computed(() => route.meta.inspector === true);
onMounted(() => {
    document.documentElement.classList.toggle("light", store.theme === "light");
});
const __VLS_ctx = {};
let __VLS_components;
let __VLS_intrinsics;
let __VLS_directives;
void __VLS_ctx, __VLS_components, __VLS_intrinsics, __VLS_directives;
const __VLS_template = () => {
    __VLS_withDotValue(showShellInspector, {});
    void {};
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "relative flex h-full flex-col" },
    });
    /** @type {__VLS_StyleScopedClasses['relative']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['h-full']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-col']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div)({
        ...{ class: "app-canvas" },
        'aria-hidden': "true",
    });
    /** @type {__VLS_StyleScopedClasses['app-canvas']} */ ;
    const __VLS_0 = AppTitleBar;
    // @ts-ignore
    const __VLS_1 = __VLS_asFunctionalComponent1(__VLS_0, new __VLS_0({
    // @ts-ignore
    }));
    const __VLS_2 = __VLS_1({}, ...__VLS_functionalComponentArgsRest(__VLS_1));
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "relative z-(--z-content) flex min-h-0 flex-1" },
    });
    /** @type {__VLS_StyleScopedClasses['relative']} */ ;
    /** @type {__VLS_StyleScopedClasses['z-(--z-content)']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['min-h-0']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-1']} */ ;
    const __VLS_5 = AppSidebar;
    // @ts-ignore
    const __VLS_6 = __VLS_asFunctionalComponent1(__VLS_5, new __VLS_5({
    // @ts-ignore
    }));
    const __VLS_7 = __VLS_6({}, ...__VLS_functionalComponentArgsRest(__VLS_6));
    __VLS_asFunctionalElement1(__VLS_intrinsics.main, __VLS_intrinsics.main)({
        ...{ class: "min-w-0 flex-1 overflow-y-auto" },
    });
    /** @type {__VLS_StyleScopedClasses['min-w-0']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-1']} */ ;
    /** @type {__VLS_StyleScopedClasses['overflow-y-auto']} */ ;
    let __VLS_10;
    /** @ts-ignore @type { | typeof __VLS_components.routerView | typeof __VLS_components.RouterView | typeof __VLS_components['router-view'] | typeof __VLS_components.routerView | typeof __VLS_components.RouterView | typeof __VLS_components['router-view']} */
    routerView;
    // @ts-ignore
    const __VLS_11 = __VLS_asFunctionalComponent1(__VLS_10, new __VLS_10({
    // @ts-ignore
    }));
    const __VLS_12 = __VLS_11({}, ...__VLS_functionalComponentArgsRest(__VLS_11));
    var __VLS_13;
    {
        const { default: __VLS_15 } = __VLS_nonNull(__VLS_13.slots);
        const [{ Component }] = __VLS_vSlot(__VLS_nonNull(__VLS_15));
        let __VLS_16;
        /** @ts-ignore @type { | typeof __VLS_components.Transition | typeof __VLS_components.Transition} */
        Transition;
        // @ts-ignore
        const __VLS_17 = __VLS_asFunctionalComponent1(__VLS_16, new __VLS_16({
            // @ts-ignore
            name: "page", mode: "out-in",
        }));
        const __VLS_18 = __VLS_17({
            name: "page",
            mode: "out-in",
        }, ...__VLS_functionalComponentArgsRest(__VLS_17));
        var __VLS_19;
        const { default: __VLS_21 } = __VLS_nonNull(__VLS_19.slots);
        const __VLS_22 = (Component);
        // @ts-ignore
        const __VLS_23 = __VLS_asFunctionalComponent1(__VLS_22, new __VLS_22({
        // @ts-ignore
        }));
        const __VLS_24 = __VLS_23({}, ...__VLS_functionalComponentArgsRest(__VLS_23));
    }
    if (showShellInspector.value) {
        const __VLS_27 = AppInspector || AppInspector;
        // @ts-ignore
        const __VLS_28 = __VLS_asFunctionalComponent1(__VLS_27, new __VLS_27({
        // @ts-ignore
        }));
        const __VLS_29 = __VLS_28({}, ...__VLS_functionalComponentArgsRest(__VLS_28));
        var __VLS_30;
        const { default: __VLS_32 } = __VLS_nonNull(__VLS_30.slots);
        var __VLS_33 = {};
        // @ts-ignore
        [showShellInspector,];
    }
    const __VLS_35 = AppStatusBar;
    // @ts-ignore
    const __VLS_36 = __VLS_asFunctionalComponent1(__VLS_35, new __VLS_35({
    // @ts-ignore
    }));
    const __VLS_37 = __VLS_36({}, ...__VLS_functionalComponentArgsRest(__VLS_36));
    const __VLS_40 = CommandPalette;
    // @ts-ignore
    const __VLS_41 = __VLS_asFunctionalComponent1(__VLS_40, new __VLS_40({
    // @ts-ignore
    }));
    const __VLS_42 = __VLS_41({}, ...__VLS_functionalComponentArgsRest(__VLS_41));
    const __VLS_45 = Toaster;
    // @ts-ignore
    const __VLS_46 = __VLS_asFunctionalComponent1(__VLS_45, new __VLS_45({
    // @ts-ignore
    }));
    const __VLS_47 = __VLS_46({}, ...__VLS_functionalComponentArgsRest(__VLS_46));
    var __VLS_34 = __VLS_33;
    // @ts-ignore
    [];
    return {
        __VLS_Slots: {},
    };
};
void [__VLS_template, {}];
const __VLS_base = (await import('vue')).defineComponent({});
const __VLS_export = {};
export default {};
