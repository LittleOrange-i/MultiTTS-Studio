/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
/**
 * L3 业务层 · AppLogo（icons 层）
 * 自绘声波 logo（§3 icons 目录：lucide 重导出 + 自绘 SVG 声波）
 * v1.1：颜色取自平台主色语义（深翡翠），不再裸写 oklch
 */
const color = "var(--color-primary)";
const __VLS_ctx = {};
let __VLS_components;
let __VLS_intrinsics;
let __VLS_directives;
void __VLS_ctx, __VLS_components, __VLS_intrinsics, __VLS_directives;
const __VLS_template = () => {
    __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
        ...{ class: "inline-flex items-center gap-2" },
        'aria-label': "MultiTTS Studio",
    });
    /** @type {__VLS_StyleScopedClasses['inline-flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.svg, __VLS_intrinsics.svg)({
        width: "20",
        height: "20",
        viewBox: "0 0 20 20",
        fill: "none",
        'aria-hidden': "true",
    });
    __VLS_asFunctionalElement1(__VLS_intrinsics.rect)({
        x: "1",
        y: "7",
        width: "2.4",
        height: "6",
        rx: "1.2",
        fill: (__VLS_unwrap(color, {})),
        opacity: "0.45",
    });
    __VLS_asFunctionalElement1(__VLS_intrinsics.rect)({
        x: "5",
        y: "4",
        width: "2.4",
        height: "12",
        rx: "1.2",
        fill: (__VLS_unwrap(color, {})),
        opacity: "0.7",
    });
    __VLS_asFunctionalElement1(__VLS_intrinsics.rect)({
        x: "9",
        y: "1",
        width: "2.4",
        height: "18",
        rx: "1.2",
        fill: (__VLS_unwrap(color, {})),
    });
    __VLS_asFunctionalElement1(__VLS_intrinsics.rect)({
        x: "13",
        y: "4",
        width: "2.4",
        height: "12",
        rx: "1.2",
        fill: (__VLS_unwrap(color, {})),
        opacity: "0.7",
    });
    __VLS_asFunctionalElement1(__VLS_intrinsics.rect)({
        x: "17",
        y: "7",
        width: "2.4",
        height: "6",
        rx: "1.2",
        fill: (__VLS_unwrap(color, {})),
        opacity: "0.45",
    });
    // @ts-ignore
    [color, color, color, color, color,];
    return {};
};
void [__VLS_template];
const __VLS_export = (await import('vue')).defineComponent({});
export default {};
