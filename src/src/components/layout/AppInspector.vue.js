/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { computed } from "vue";
import { useRoute } from "vue-router";
import { useAppStore } from "@/stores/app";
/** L2 骨架层 · AppInspector（v1.1 §3.3）
 * 300px 右栏：#F0F0F0 实底（去 /60 半透明），左侧 1px 描边，内距 12px
 * 内容槽位由各页面填充（素材详情/音色参数/训练监控/合规信息） */
const store = useAppStore();
const route = useRoute();
const visible = computed(() => {
    // 向导页隐藏（§2 按路由元信息挂载）
    // 注：页面自带右栏时由骨架层 App.vue 决定不挂载，此处不感知，避免连页面自己的实例一起隐藏
    if (route.meta.hideInspector === true)
        return false;
    return store.inspectorOpen;
});
const __VLS_ctx = {};
let __VLS_components;
let __VLS_intrinsics;
let __VLS_directives;
void __VLS_ctx, __VLS_components, __VLS_intrinsics, __VLS_directives;
const __VLS_template = () => {
    __VLS_withDotValue(visible, {});
    if (visible.value) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.aside, __VLS_intrinsics.aside)({
            ...{ class: "z-(--z-fixed-col) flex w-[300px] shrink-0 flex-col gap-4 overflow-y-auto border-l border-border bg-sidebar p-3" },
        });
        /** @type {__VLS_StyleScopedClasses['z-(--z-fixed-col)']} */ ;
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['w-[300px]']} */ ;
        /** @type {__VLS_StyleScopedClasses['shrink-0']} */ ;
        /** @type {__VLS_StyleScopedClasses['flex-col']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-4']} */ ;
        /** @type {__VLS_StyleScopedClasses['overflow-y-auto']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-l']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
        /** @type {__VLS_StyleScopedClasses['bg-sidebar']} */ ;
        /** @type {__VLS_StyleScopedClasses['p-3']} */ ;
        var __VLS_0 = {};
    }
    var __VLS_1 = __VLS_0;
    // @ts-ignore
    [visible,];
    return {
        __VLS_Slots: {},
    };
};
void [__VLS_template, {}];
const __VLS_base = (await import('vue')).defineComponent({});
const __VLS_export = {};
export default {};
