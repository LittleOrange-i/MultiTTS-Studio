/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { computed, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { useAppStore, PLATFORMS } from "@/stores/app";
import { Command } from "lucide-vue-next";
import { cn } from "@/lib/utils";
/** L3 业务层 · CommandPalette（v1.1 §5.5）
 * z-70；跳转/切平台/新建项目；训练中钉"查看训练进度"
 * 遮罩纯色半透明（去 backdrop-blur）；面板 8px 圆角 + 双层阴影 */
const store = useAppStore();
const router = useRouter();
const query = ref("");
const commands = computed(() => {
    const nav = [
        { group: "跳转", label: "首页", hint: "平台选择", run: () => router.push("/") },
        { group: "跳转", label: "素材库", hint: "上传/体检素材", run: () => router.push("/materials") },
        { group: "跳转", label: "音色库", hint: "我的音色资产", run: () => router.push("/voices") },
        { group: "跳转", label: "训练监控", hint: "loss/试听", run: () => router.push("/training") },
        { group: "跳转", label: "设置", hint: "引擎/主题", run: () => router.push("/settings") },
    ];
    const plats = PLATFORMS.map((p) => ({
        group: "新建 · 选择平台",
        label: `开始 ${p.name} 项目`,
        hint: p.tagline.split(" · ")[0],
        run: () => router.push(`/wizard/${p.id}`),
    }));
    const misc = [
        {
            group: "操作",
            label: "切换主题（暗/亮）",
            hint: "⌘⇧L",
            run: () => (store.theme = store.theme === "dark" ? "light" : "dark"),
        },
    ];
    const all = [...nav, ...plats, ...misc];
    if (store.training.active) {
        all.unshift({
            group: "钉置",
            label: `查看训练进度 → ${store.training.stage}`,
            run: () => router.push("/training"),
        });
    }
    const q = query.value.trim().toLowerCase();
    return q ? all.filter((c) => c.label.toLowerCase().includes(q)) : all;
});
function run(cmd) {
    cmd.run();
    store.cmdkOpen = false;
    query.value = "";
}
/** 键盘导航（v2.0 §5）：↑↓ 移动高亮、Enter 执行、Esc 关层 —— 消除"仅鼠标可操作"的无障碍缺口 */
const activeIndex = ref(0);
watch(commands, () => (activeIndex.value = 0));
function onKeydown(e) {
    if (e.key === "ArrowDown") {
        e.preventDefault();
        activeIndex.value = (activeIndex.value + 1) % Math.max(commands.value.length, 1);
    }
    else if (e.key === "ArrowUp") {
        e.preventDefault();
        activeIndex.value =
            (activeIndex.value - 1 + commands.value.length) % Math.max(commands.value.length, 1);
    }
    else if (e.key === "Enter") {
        e.preventDefault();
        const cmd = commands.value[activeIndex.value];
        if (cmd)
            run(cmd);
    }
    else if (e.key === "Escape") {
        store.cmdkOpen = false;
    }
}
const __VLS_ctx = {};
let __VLS_components;
let __VLS_intrinsics;
let __VLS_directives;
void __VLS_ctx, __VLS_components, __VLS_intrinsics, __VLS_directives;
const __VLS_template = () => {
    __VLS_withDotValue(store, {});
    __VLS_withDotValue(commands, {});
    __VLS_withDotValue(activeIndex, {});
    void {};
    /** @type {__VLS_StyleScopedClasses['cmdk-enter-active']} */ ;
    /** @type {__VLS_StyleScopedClasses['cmdk-enter-from']} */ ;
    let __VLS_0;
    /** @ts-ignore @type { | typeof __VLS_components.Teleport | typeof __VLS_components.Teleport} */
    Teleport;
    // @ts-ignore
    const __VLS_1 = __VLS_asFunctionalComponent1(__VLS_0, new __VLS_0({
        // @ts-ignore
        to: "body",
    }));
    const __VLS_2 = __VLS_1({
        to: "body",
    }, ...__VLS_functionalComponentArgsRest(__VLS_1));
    var __VLS_3;
    const { default: __VLS_5 } = __VLS_nonNull(__VLS_3.slots);
    let __VLS_6;
    /** @ts-ignore @type { | typeof __VLS_components.Transition | typeof __VLS_components.Transition} */
    Transition;
    // @ts-ignore
    const __VLS_7 = __VLS_asFunctionalComponent1(__VLS_6, new __VLS_6({
        // @ts-ignore
        name: "cmdk",
    }));
    const __VLS_8 = __VLS_7({
        name: "cmdk",
    }, ...__VLS_functionalComponentArgsRest(__VLS_7));
    var __VLS_9;
    const { default: __VLS_11 } = __VLS_nonNull(__VLS_9.slots);
    if (store.value.cmdkOpen) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ onClick: (...[$event]) => {
                    void $event;
                    if (!(store.value.cmdkOpen))
                        throw 0;
                    return (store.value.cmdkOpen = false);
                    // @ts-ignore
                    [store, store,];
                } },
            ...{ onKeydown: (...[$event]) => {
                    void $event;
                    if (!(store.value.cmdkOpen))
                        throw 0;
                    return (store.value.cmdkOpen = false);
                    // @ts-ignore
                    [store,];
                } },
            ...{ class: "fixed inset-0 z-(--z-cmdk) flex items-start justify-center bg-black/35 p-4 pt-[15vh]" },
        });
        /** @type {__VLS_StyleScopedClasses['fixed']} */ ;
        /** @type {__VLS_StyleScopedClasses['inset-0']} */ ;
        /** @type {__VLS_StyleScopedClasses['z-(--z-cmdk)']} */ ;
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-start']} */ ;
        /** @type {__VLS_StyleScopedClasses['justify-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['bg-black/35']} */ ;
        /** @type {__VLS_StyleScopedClasses['p-4']} */ ;
        /** @type {__VLS_StyleScopedClasses['pt-[15vh]']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "w-full max-w-lg overflow-hidden rounded-[var(--radius-menu)] border border-border-strong bg-popover shadow-[var(--shadow-pop)]" },
            role: "dialog",
            'aria-label': "命令面板",
        });
        /** @type {__VLS_StyleScopedClasses['w-full']} */ ;
        /** @type {__VLS_StyleScopedClasses['max-w-lg']} */ ;
        /** @type {__VLS_StyleScopedClasses['overflow-hidden']} */ ;
        /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-menu)]']} */ ;
        /** @type {__VLS_StyleScopedClasses['border']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-border-strong']} */ ;
        /** @type {__VLS_StyleScopedClasses['bg-popover']} */ ;
        /** @type {__VLS_StyleScopedClasses['shadow-[var(--shadow-pop)]']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "flex h-9 items-center gap-2 border-b border-border px-3" },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['h-9']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-b']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
        /** @type {__VLS_StyleScopedClasses['px-3']} */ ;
        let __VLS_12;
        /** @ts-ignore @type { | typeof Command} */
        Command;
        // @ts-ignore
        const __VLS_13 = __VLS_asFunctionalComponent1(__VLS_12, new __VLS_12({
            // @ts-ignore
            ...{ class: "size-4 text-faint-foreground" },
        }));
        const __VLS_14 = __VLS_13({
            ...{ class: "size-4 text-faint-foreground" },
        }, ...__VLS_functionalComponentArgsRest(__VLS_13));
        /** @type {__VLS_StyleScopedClasses['size-4']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.input)({
            ...{ onKeydown: (onKeydown) },
            autofocus: true,
            placeholder: "搜索命令、页面、平台…",
            ...{ class: "h-full flex-1 bg-transparent text-sm text-foreground outline-none placeholder:text-faint-foreground" },
        });
        (__VLS_unwrap(query, {}));
        /** @type {__VLS_StyleScopedClasses['h-full']} */ ;
        /** @type {__VLS_StyleScopedClasses['flex-1']} */ ;
        /** @type {__VLS_StyleScopedClasses['bg-transparent']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
        /** @type {__VLS_StyleScopedClasses['outline-none']} */ ;
        /** @type {__VLS_StyleScopedClasses['placeholder:text-faint-foreground']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.kbd, __VLS_intrinsics.kbd)({
            ...{ class: "rounded-[var(--radius-chip)] border border-border bg-muted px-1.5 py-0.5 text-2xs text-muted-foreground" },
        });
        /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-chip)]']} */ ;
        /** @type {__VLS_StyleScopedClasses['border']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
        /** @type {__VLS_StyleScopedClasses['bg-muted']} */ ;
        /** @type {__VLS_StyleScopedClasses['px-1.5']} */ ;
        /** @type {__VLS_StyleScopedClasses['py-0.5']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "max-h-80 overflow-y-auto p-1" },
            role: "listbox",
        });
        /** @type {__VLS_StyleScopedClasses['max-h-80']} */ ;
        /** @type {__VLS_StyleScopedClasses['overflow-y-auto']} */ ;
        /** @type {__VLS_StyleScopedClasses['p-1']} */ ;
        const __VLS_17 = __VLS_tryAsConstant((commands.value));
        for (const [cmd, i] of __VLS_vFor(__VLS_nonNull(__VLS_17))) {
            __VLS_asFunctionalElement1(__VLS_intrinsics.template)({
                key: (cmd.label),
            });
            if (i === 0 || commands.value[i - 1].group !== cmd.group) {
                __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
                    ...{ class: "px-2 pb-1 pt-2 text-2xs font-semibold text-muted-foreground" },
                });
                /** @type {__VLS_StyleScopedClasses['px-2']} */ ;
                /** @type {__VLS_StyleScopedClasses['pb-1']} */ ;
                /** @type {__VLS_StyleScopedClasses['pt-2']} */ ;
                /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
                /** @type {__VLS_StyleScopedClasses['font-semibold']} */ ;
                /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
                (cmd.group);
            }
            __VLS_asFunctionalElement1(__VLS_intrinsics.button, __VLS_intrinsics.button)({
                ...{ onClick: (...[$event]) => {
                        void $event;
                        if (!(store.value.cmdkOpen))
                            throw 0;
                        return (run(cmd));
                        // @ts-ignore
                        [query, commands, commands,];
                    } },
                ...{ onMouseenter: (...[$event]) => {
                        void $event;
                        if (!(store.value.cmdkOpen))
                            throw 0;
                        return (activeIndex.value = i);
                        // @ts-ignore
                        [activeIndex,];
                    } },
                ...{ class: "group flex h-[30px] w-full items-center justify-between rounded-[var(--radius-chip)] px-2 text-left text-sm text-foreground transi-fast hover:bg-accent active:bg-accent focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring" },
                ...{ class: (__VLS_unwrap(cn, {})((i === activeIndex.value || undefined) && 'bg-accent', cmd.disabled && 'cursor-not-allowed text-faint-foreground hover:bg-transparent')) },
                'aria-selected': (i === activeIndex.value),
                disabled: (cmd.disabled),
            });
            /** @type {__VLS_StyleScopedClasses['group']} */ ;
            /** @type {__VLS_StyleScopedClasses['flex']} */ ;
            /** @type {__VLS_StyleScopedClasses['h-[30px]']} */ ;
            /** @type {__VLS_StyleScopedClasses['w-full']} */ ;
            /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
            /** @type {__VLS_StyleScopedClasses['justify-between']} */ ;
            /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-chip)]']} */ ;
            /** @type {__VLS_StyleScopedClasses['px-2']} */ ;
            /** @type {__VLS_StyleScopedClasses['text-left']} */ ;
            /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
            /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
            /** @type {__VLS_StyleScopedClasses['transi-fast']} */ ;
            /** @type {__VLS_StyleScopedClasses['hover:bg-accent']} */ ;
            /** @type {__VLS_StyleScopedClasses['active:bg-accent']} */ ;
            /** @type {__VLS_StyleScopedClasses['focus-visible:outline-2']} */ ;
            /** @type {__VLS_StyleScopedClasses['focus-visible:outline-offset-0']} */ ;
            /** @type {__VLS_StyleScopedClasses['focus-visible:outline-ring']} */ ;
            __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
                ...{ class: "flex items-center gap-2" },
            });
            /** @type {__VLS_StyleScopedClasses['flex']} */ ;
            /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
            /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
            if (cmd.group === '新建 · 选择平台') {
                __VLS_asFunctionalElement1(__VLS_intrinsics.span)({
                    ...{ class: (__VLS_unwrap(cn, {})('size-1.5 rounded-full bg-plat-' + ['offline', 'gsv', 'index', 'breeze'][i % 4])) },
                });
            }
            (cmd.label);
            if (cmd.hint) {
                __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
                    ...{ class: "text-2xs text-faint-foreground" },
                });
                /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
                /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
                (cmd.hint);
            }
            // @ts-ignore
            [activeIndex, activeIndex, cn, cn,];
        }
        if (!commands.value.length) {
            __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
                ...{ class: "px-3 py-8 text-center text-sm text-muted-foreground" },
            });
            /** @type {__VLS_StyleScopedClasses['px-3']} */ ;
            /** @type {__VLS_StyleScopedClasses['py-8']} */ ;
            /** @type {__VLS_StyleScopedClasses['text-center']} */ ;
            /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
            /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
        }
    }
    // @ts-ignore
    [commands,];
    // @ts-ignore
    [];
    // @ts-ignore
    [];
    return {};
};
void [__VLS_template];
const __VLS_export = (await import('vue')).defineComponent({});
export default {};
