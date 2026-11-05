/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { Toaster } from "vue-sonner";
import "vue-sonner/style.css";
/**
 * L1 原子层 · Toaster（v2.0 §6.1 P0 新增）
 * 挂载点：App.vue 根级（此前 vue-sonner 已安装但未挂载 —— 依赖空转）
 * 主题化：白底 + 1px 描边 + 彩色双层阴影，闭环 v1.0 §5「失败 → Toast(error)」规范
 * 位置：右下角堆叠；时长 4s；四变体色系与 Badge 一致（success/warning/error/info）
 * 用法：import { toast } from "vue-sonner"; toast.success("已保存")
 */
const __VLS_ctx = {};
let __VLS_components;
let __VLS_intrinsics;
let __VLS_directives;
void __VLS_ctx, __VLS_components, __VLS_intrinsics, __VLS_directives;
const __VLS_template = () => {
    let __VLS_0;
    /** @ts-ignore @type { | typeof Toaster} */
    Toaster;
    // @ts-ignore
    const __VLS_1 = __VLS_asFunctionalComponent1(__VLS_0, new __VLS_0({
        // @ts-ignore
        position: "bottom-right", duration: (4000), visibleToasts: (3), closeButton: true, ...{ class: "toaster-soft" },
    }));
    const __VLS_2 = __VLS_1({
        position: "bottom-right",
        duration: (4000),
        visibleToasts: (3),
        closeButton: true,
        ...{ class: "toaster-soft" },
    }, ...__VLS_functionalComponentArgsRest(__VLS_1));
    /** @type {__VLS_StyleScopedClasses['toaster-soft']} */ ;
    return {};
};
void [__VLS_template];
const __VLS_export = (await import('vue')).defineComponent({});
export default {};
