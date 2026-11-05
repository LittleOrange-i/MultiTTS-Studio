/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ArrowLeft, Upload, FileAudio2, Check, Loader2 } from "lucide-vue-next";
import { PLATFORMS } from "@/stores/app";
import Button from "@/components/ui/Button.vue";
import Badge from "@/components/ui/Badge.vue";
import { cn } from "@/lib/utils";
/** §4.2 向导页（四平台共用壳，适配器驱动）· v1.1 §5.2
 * 吸顶步骤条 z-20 + 内容区滚动 + 吸底操作栏
 * header/footer 改不透明白底（去 bg-background/80 backdrop-blur）
 * 步骤切换只做 140ms 透明度（删除 translateY 位移） */
const route = useRoute();
const router = useRouter();
const platform = computed(() => route.params.platform);
const meta = computed(() => PLATFORMS.find((p) => p.id === platform.value));
/** 向导步骤元数据（适配器模式：每平台的 wizardSteps；此处为 offline 五步无感向导 + GSV/Index/Breeze 差异化） */
const wizards = {
    offline: {
        steps: ["上传素材", "试听预览", "命名与头像", "生成离线包", "传到手机"],
        uploadHint: "拖入音频/视频文件 —— 10 条 2~20 秒的干净人声就够了",
    },
    gsv: {
        steps: ["上传素材", "清洗校对", "训练设置", "训练与试听", "验收导出"],
        uploadHint: "追求最像：建议 3~10 分钟的干净人声素材",
    },
    index: {
        steps: ["上传参考音频", "试听调节", "保存音色"],
        uploadHint: "3~10 秒的参考音频即可开始零样本合成",
    },
    breeze: {
        steps: ["描述声音", "试听调节", "保存音色"],
        uploadHint: "无需任何录音 —— 用一句话描述你想要的声音",
    },
};
const wiz = computed(() => wizards[platform.value] ?? wizards.offline);
const step = ref(0);
watch(platform, () => (step.value = 0));
const isFirst = computed(() => step.value === 0);
const isLast = computed(() => step.value === wiz.value.steps.length - 1);
/** 上传态（Step 1 内容演示：拖拽区 + 已选文件列表） */
const dragging = ref(false);
const files = ref([]);
function onDrop(e) {
    dragging.value = false;
    const list = Array.from(e.dataTransfer?.files ?? []);
    files.value.push(...list.map((f) => ({ name: f.name, size: `${(f.size / 1e6).toFixed(1)}MB` })));
}
function onPick(e) {
    const list = Array.from(e.target.files ?? []);
    files.value.push(...list.map((f) => ({ name: f.name, size: `${(f.size / 1e6).toFixed(1)}MB` })));
}
function next() {
    if (!isLast.value)
        step.value++;
    else
        router.push("/");
}
const __VLS_ctx = {};
let __VLS_components;
let __VLS_intrinsics;
let __VLS_directives;
void __VLS_ctx, __VLS_components, __VLS_intrinsics, __VLS_directives;
const __VLS_template = () => {
    __VLS_withDotValue(router, {});
    __VLS_withDotValue(meta, {});
    __VLS_withDotValue(wiz, {});
    __VLS_withDotValue(step, {});
    __VLS_withDotValue(dragging, {});
    __VLS_withDotValue(files, {});
    __VLS_withDotValue(isLast, {});
    void {};
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "flex h-full flex-col" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['h-full']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-col']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.header, __VLS_intrinsics.header)({
        ...{ class: "z-(--z-sticky) border-b border-border bg-background" },
    });
    /** @type {__VLS_StyleScopedClasses['z-(--z-sticky)']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-b']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
    /** @type {__VLS_StyleScopedClasses['bg-background']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "mx-auto flex max-w-3xl items-center gap-2.5 px-6 py-2.5" },
    });
    /** @type {__VLS_StyleScopedClasses['mx-auto']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['max-w-3xl']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-2.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['px-6']} */ ;
    /** @type {__VLS_StyleScopedClasses['py-2.5']} */ ;
    const __VLS_0 = Button || Button;
    // @ts-ignore
    const __VLS_1 = __VLS_asFunctionalComponent1(__VLS_0, new __VLS_0({
        // @ts-ignore
        ...{ 'onClick': {} }, variant: "ghost", size: "icon", title: "返回首页",
    }));
    const __VLS_2 = __VLS_1({
        ...{ 'onClick': {} },
        variant: "ghost",
        size: "icon",
        title: "返回首页",
    }, ...__VLS_functionalComponentArgsRest(__VLS_1));
    let __VLS_5;
    const __VLS_6 = {
        /** @type {typeof __VLS_5.click} */
        onClick: (...[$event]) => {
            void $event;
            return (router.value.push('/'));
            // @ts-ignore
            [router,];
        },
    };
    void __VLS_6;
    var __VLS_3;
    var __VLS_4;
    const { default: __VLS_7 } = __VLS_nonNull(__VLS_3.slots);
    let __VLS_8;
    /** @ts-ignore @type { | typeof ArrowLeft} */
    ArrowLeft;
    // @ts-ignore
    const __VLS_9 = __VLS_asFunctionalComponent1(__VLS_8, new __VLS_8({
        // @ts-ignore
        ...{ class: "size-4" },
    }));
    const __VLS_10 = __VLS_9({
        ...{ class: "size-4" },
    }, ...__VLS_functionalComponentArgsRest(__VLS_9));
    /** @type {__VLS_StyleScopedClasses['size-4']} */ ;
    // @ts-ignore
    [];
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "flex items-center gap-2" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.span)({
        ...{ class: (__VLS_unwrap(cn, {})('size-2 rounded-full bg-plat-' + __VLS_unwrap(platform, {}))) },
    });
    __VLS_asFunctionalElement1(__VLS_intrinsics.h1, __VLS_intrinsics.h1)({
        ...{ class: "font-display text-lg font-semibold text-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['font-display']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-lg']} */ ;
    /** @type {__VLS_StyleScopedClasses['font-semibold']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
    (meta.value?.name);
    (wiz.value.steps[0]);
    __VLS_asFunctionalElement1(__VLS_intrinsics.div)({
        ...{ class: "flex-1" },
    });
    /** @type {__VLS_StyleScopedClasses['flex-1']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
        ...{ class: "text-2xs text-muted-foreground tnum" },
    });
    /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
    /** @type {__VLS_StyleScopedClasses['tnum']} */ ;
    (step.value + 1);
    (wiz.value.steps.length);
    (wiz.value.steps[step.value]);
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "mx-auto flex max-w-3xl items-center gap-1.5 px-6 pb-3" },
    });
    /** @type {__VLS_StyleScopedClasses['mx-auto']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['max-w-3xl']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-1.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['px-6']} */ ;
    /** @type {__VLS_StyleScopedClasses['pb-3']} */ ;
    const __VLS_13 = __VLS_tryAsConstant((wiz.value.steps));
    for (const [s, i] of __VLS_vFor(__VLS_nonNull(__VLS_13))) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.template)({
            key: (s),
        });
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "flex items-center gap-1.5" },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-1.5']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
            ...{ class: (__VLS_unwrap(cn, {})('flex size-5 items-center justify-center rounded-full border text-2xs font-semibold transi-feedback', i < step.value && 'border-primary bg-primary text-primary-foreground', i === step.value &&
                    'border-primary bg-primary text-primary-foreground ring-2 ring-primary/16', i > step.value && 'border-border-strong bg-card text-faint-foreground')) },
        });
        if (i < step.value) {
            let __VLS_14;
            /** @ts-ignore @type { | typeof Check} */
            Check;
            // @ts-ignore
            const __VLS_15 = __VLS_asFunctionalComponent1(__VLS_14, new __VLS_14({
                // @ts-ignore
                ...{ class: "size-3" },
            }));
            const __VLS_16 = __VLS_15({
                ...{ class: "size-3" },
            }, ...__VLS_functionalComponentArgsRest(__VLS_15));
            /** @type {__VLS_StyleScopedClasses['size-3']} */ ;
        }
        else {
            (i + 1);
        }
        __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
            ...{ class: (__VLS_unwrap(cn, {})('text-xs', i === step.value ? 'font-semibold text-foreground' : 'text-faint-foreground')) },
        });
        (s);
        if (i < wiz.value.steps.length - 1) {
            __VLS_asFunctionalElement1(__VLS_intrinsics.div)({
                ...{ class: (__VLS_unwrap(cn, {})('h-px flex-1', i < step.value ? 'bg-primary/40' : 'bg-border')) },
            });
        }
        // @ts-ignore
        [cn, cn, cn, cn, platform, meta, wiz, wiz, wiz, wiz, wiz, step, step, step, step, step, step, step, step,];
    }
    __VLS_asFunctionalElement1(__VLS_intrinsics.main, __VLS_intrinsics.main)({
        ...{ class: "flex flex-1 flex-col overflow-y-auto" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-1']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-col']} */ ;
    /** @type {__VLS_StyleScopedClasses['overflow-y-auto']} */ ;
    let __VLS_19;
    /** @ts-ignore @type { | typeof __VLS_components.Transition | typeof __VLS_components.Transition} */
    Transition;
    // @ts-ignore
    const __VLS_20 = __VLS_asFunctionalComponent1(__VLS_19, new __VLS_19({
        // @ts-ignore
        name: "step", mode: "out-in",
    }));
    const __VLS_21 = __VLS_20({
        name: "step",
        mode: "out-in",
    }, ...__VLS_functionalComponentArgsRest(__VLS_20));
    var __VLS_22;
    const { default: __VLS_24 } = __VLS_nonNull(__VLS_22.slots);
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        key: (step.value),
        ...{ class: "mx-auto flex w-full max-w-3xl flex-1 flex-col justify-center space-y-4 p-6" },
    });
    /** @type {__VLS_StyleScopedClasses['mx-auto']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['w-full']} */ ;
    /** @type {__VLS_StyleScopedClasses['max-w-3xl']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-1']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-col']} */ ;
    /** @type {__VLS_StyleScopedClasses['justify-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['space-y-4']} */ ;
    /** @type {__VLS_StyleScopedClasses['p-6']} */ ;
    if (step.value === 0) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.p, __VLS_intrinsics.p)({
            ...{ class: "text-sm text-muted-foreground" },
        });
        /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
        (wiz.value.uploadHint);
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ onDragover: (...[$event]) => {
                    void $event;
                    if (!(step.value === 0))
                        throw 0;
                    return (dragging.value = true);
                    // @ts-ignore
                    [wiz, step, step, dragging,];
                } },
            ...{ onDragleave: (...[$event]) => {
                    void $event;
                    if (!(step.value === 0))
                        throw 0;
                    return (dragging.value = false);
                    // @ts-ignore
                    [dragging,];
                } },
            ...{ onDrop: (onDrop) },
            ...{ class: "flex flex-col items-center justify-center gap-2.5 rounded-[var(--radius-card)] border-[1.5px] border-dashed p-10 shadow-[var(--shadow-inset-top)] transi-feedback" },
            ...{ class: (dragging.value
                    ? 'border-primary bg-primary-soft'
                    : 'border-border-strong bg-card hover:border-border-hover') },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['flex-col']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['justify-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-2.5']} */ ;
        /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-card)]']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-[1.5px]']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-dashed']} */ ;
        /** @type {__VLS_StyleScopedClasses['p-10']} */ ;
        /** @type {__VLS_StyleScopedClasses['shadow-[var(--shadow-inset-top)]']} */ ;
        /** @type {__VLS_StyleScopedClasses['transi-feedback']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "float-soft flex size-11 items-center justify-center rounded-[var(--radius-menu)] border border-border bg-background" },
        });
        /** @type {__VLS_StyleScopedClasses['float-soft']} */ ;
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['size-11']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['justify-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-menu)]']} */ ;
        /** @type {__VLS_StyleScopedClasses['border']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
        /** @type {__VLS_StyleScopedClasses['bg-background']} */ ;
        let __VLS_25;
        /** @ts-ignore @type { | typeof Upload} */
        Upload;
        // @ts-ignore
        const __VLS_26 = __VLS_asFunctionalComponent1(__VLS_25, new __VLS_25({
            // @ts-ignore
            ...{ class: "size-5 text-faint-foreground" },
        }));
        const __VLS_27 = __VLS_26({
            ...{ class: "size-5 text-faint-foreground" },
        }, ...__VLS_functionalComponentArgsRest(__VLS_26));
        /** @type {__VLS_StyleScopedClasses['size-5']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.p, __VLS_intrinsics.p)({
            ...{ class: "text-sm font-medium text-foreground" },
        });
        /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
        /** @type {__VLS_StyleScopedClasses['font-medium']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.p, __VLS_intrinsics.p)({
            ...{ class: "text-2xs text-faint-foreground" },
        });
        /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.label, __VLS_intrinsics.label)({
            ...{ class: "mt-1 cursor-pointer" },
        });
        /** @type {__VLS_StyleScopedClasses['mt-1']} */ ;
        /** @type {__VLS_StyleScopedClasses['cursor-pointer']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
            ...{ class: "inline-flex h-8 items-center rounded-[var(--radius-control)] border border-input bg-card px-3 text-sm text-foreground shadow-[var(--shadow-control)] transi-feedback hover:border-border-hover hover:bg-accent-subtle" },
        });
        /** @type {__VLS_StyleScopedClasses['inline-flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['h-8']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-control)]']} */ ;
        /** @type {__VLS_StyleScopedClasses['border']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-input']} */ ;
        /** @type {__VLS_StyleScopedClasses['bg-card']} */ ;
        /** @type {__VLS_StyleScopedClasses['px-3']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
        /** @type {__VLS_StyleScopedClasses['shadow-[var(--shadow-control)]']} */ ;
        /** @type {__VLS_StyleScopedClasses['transi-feedback']} */ ;
        /** @type {__VLS_StyleScopedClasses['hover:border-border-hover']} */ ;
        /** @type {__VLS_StyleScopedClasses['hover:bg-accent-subtle']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.input)({
            ...{ onChange: (onPick) },
            type: "file",
            multiple: true,
            accept: "audio/*,video/*",
            ...{ class: "hidden" },
        });
        /** @type {__VLS_StyleScopedClasses['hidden']} */ ;
        if (files.value.length) {
            __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
                ...{ class: "space-y-1.5" },
            });
            /** @type {__VLS_StyleScopedClasses['space-y-1.5']} */ ;
            const __VLS_30 = __VLS_tryAsConstant((files.value));
            for (const [f, i] of __VLS_vFor(__VLS_nonNull(__VLS_30))) {
                __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
                    key: (f.name),
                    ...{ class: "flex h-10 items-center gap-3 rounded-[var(--radius-card)] border border-border bg-card px-3" },
                });
                /** @type {__VLS_StyleScopedClasses['flex']} */ ;
                /** @type {__VLS_StyleScopedClasses['h-10']} */ ;
                /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
                /** @type {__VLS_StyleScopedClasses['gap-3']} */ ;
                /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-card)]']} */ ;
                /** @type {__VLS_StyleScopedClasses['border']} */ ;
                /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
                /** @type {__VLS_StyleScopedClasses['bg-card']} */ ;
                /** @type {__VLS_StyleScopedClasses['px-3']} */ ;
                let __VLS_31;
                /** @ts-ignore @type { | typeof FileAudio2} */
                FileAudio2;
                // @ts-ignore
                const __VLS_32 = __VLS_asFunctionalComponent1(__VLS_31, new __VLS_31({
                    // @ts-ignore
                    ...{ class: "size-4 shrink-0 text-plat-offline" },
                }));
                const __VLS_33 = __VLS_32({
                    ...{ class: "size-4 shrink-0 text-plat-offline" },
                }, ...__VLS_functionalComponentArgsRest(__VLS_32));
                /** @type {__VLS_StyleScopedClasses['size-4']} */ ;
                /** @type {__VLS_StyleScopedClasses['shrink-0']} */ ;
                /** @type {__VLS_StyleScopedClasses['text-plat-offline']} */ ;
                __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
                    ...{ class: "min-w-0 flex-1 truncate text-sm text-foreground" },
                });
                /** @type {__VLS_StyleScopedClasses['min-w-0']} */ ;
                /** @type {__VLS_StyleScopedClasses['flex-1']} */ ;
                /** @type {__VLS_StyleScopedClasses['truncate']} */ ;
                /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
                /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
                (f.name);
                __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
                    ...{ class: "text-2xs text-muted-foreground tnum" },
                });
                /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
                /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
                /** @type {__VLS_StyleScopedClasses['tnum']} */ ;
                (f.size);
                if (i < 2) {
                    const __VLS_36 = Badge || Badge;
                    // @ts-ignore
                    const __VLS_37 = __VLS_asFunctionalComponent1(__VLS_36, new __VLS_36({
                        // @ts-ignore
                        variant: "success",
                    }));
                    const __VLS_38 = __VLS_37({
                        variant: "success",
                    }, ...__VLS_functionalComponentArgsRest(__VLS_37));
                    var __VLS_39;
                    const { default: __VLS_41 } = __VLS_nonNull(__VLS_39.slots);
                    // @ts-ignore
                    [dragging, files, files,];
                }
                else if (i === 2) {
                    const __VLS_42 = Badge || Badge;
                    // @ts-ignore
                    const __VLS_43 = __VLS_asFunctionalComponent1(__VLS_42, new __VLS_42({
                        // @ts-ignore
                        variant: "warning",
                    }));
                    const __VLS_44 = __VLS_43({
                        variant: "warning",
                    }, ...__VLS_functionalComponentArgsRest(__VLS_43));
                    var __VLS_45;
                    const { default: __VLS_47 } = __VLS_nonNull(__VLS_45.slots);
                    let __VLS_48;
                    /** @ts-ignore @type { | typeof Loader2} */
                    Loader2;
                    // @ts-ignore
                    const __VLS_49 = __VLS_asFunctionalComponent1(__VLS_48, new __VLS_48({
                        // @ts-ignore
                        ...{ class: "size-3 animate-spin" },
                    }));
                    const __VLS_50 = __VLS_49({
                        ...{ class: "size-3 animate-spin" },
                    }, ...__VLS_functionalComponentArgsRest(__VLS_49));
                    /** @type {__VLS_StyleScopedClasses['size-3']} */ ;
                    /** @type {__VLS_StyleScopedClasses['animate-spin']} */ ;
                    // @ts-ignore
                    [];
                }
                else {
                    const __VLS_53 = Badge || Badge;
                    // @ts-ignore
                    const __VLS_54 = __VLS_asFunctionalComponent1(__VLS_53, new __VLS_53({
                        // @ts-ignore
                        variant: "secondary",
                    }));
                    const __VLS_55 = __VLS_54({
                        variant: "secondary",
                    }, ...__VLS_functionalComponentArgsRest(__VLS_54));
                    var __VLS_56;
                    const { default: __VLS_58 } = __VLS_nonNull(__VLS_56.slots);
                    // @ts-ignore
                    [];
                }
                // @ts-ignore
                [];
            }
        }
    }
    else {
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "flex flex-col items-center justify-center gap-2.5 rounded-[var(--radius-card)] border border-dashed border-border-strong bg-card p-14 text-center" },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['flex-col']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['justify-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-2.5']} */ ;
        /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-card)]']} */ ;
        /** @type {__VLS_StyleScopedClasses['border']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-dashed']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-border-strong']} */ ;
        /** @type {__VLS_StyleScopedClasses['bg-card']} */ ;
        /** @type {__VLS_StyleScopedClasses['p-14']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-center']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "flex size-11 items-center justify-center rounded-[var(--radius-menu)] border border-border bg-background" },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['size-11']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['justify-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-menu)]']} */ ;
        /** @type {__VLS_StyleScopedClasses['border']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
        /** @type {__VLS_StyleScopedClasses['bg-background']} */ ;
        let __VLS_59;
        /** @ts-ignore @type { | typeof Loader2} */
        Loader2;
        // @ts-ignore
        const __VLS_60 = __VLS_asFunctionalComponent1(__VLS_59, new __VLS_59({
            // @ts-ignore
            ...{ class: "size-5 animate-spin text-faint-foreground" },
        }));
        const __VLS_61 = __VLS_60({
            ...{ class: "size-5 animate-spin text-faint-foreground" },
        }, ...__VLS_functionalComponentArgsRest(__VLS_60));
        /** @type {__VLS_StyleScopedClasses['size-5']} */ ;
        /** @type {__VLS_StyleScopedClasses['animate-spin']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.p, __VLS_intrinsics.p)({
            ...{ class: "text-sm font-medium text-foreground" },
        });
        /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
        /** @type {__VLS_StyleScopedClasses['font-medium']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
        (wiz.value.steps[step.value]);
        __VLS_asFunctionalElement1(__VLS_intrinsics.p, __VLS_intrinsics.p)({
            ...{ class: "max-w-sm text-2xs text-faint-foreground" },
        });
        /** @type {__VLS_StyleScopedClasses['max-w-sm']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
        (meta.value?.name);
    }
    // @ts-ignore
    [meta, wiz, step,];
    __VLS_asFunctionalElement1(__VLS_intrinsics.footer, __VLS_intrinsics.footer)({
        ...{ class: "border-t border-border bg-background" },
    });
    /** @type {__VLS_StyleScopedClasses['border-t']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
    /** @type {__VLS_StyleScopedClasses['bg-background']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "mx-auto flex max-w-3xl items-center justify-between px-6 py-2.5" },
    });
    /** @type {__VLS_StyleScopedClasses['mx-auto']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['max-w-3xl']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['justify-between']} */ ;
    /** @type {__VLS_StyleScopedClasses['px-6']} */ ;
    /** @type {__VLS_StyleScopedClasses['py-2.5']} */ ;
    const __VLS_64 = Button || Button;
    // @ts-ignore
    const __VLS_65 = __VLS_asFunctionalComponent1(__VLS_64, new __VLS_64({
        // @ts-ignore
        ...{ 'onClick': {} }, variant: "outline", disabled: (__VLS_unwrap(isFirst, {})),
    }));
    const __VLS_66 = __VLS_65({
        ...{ 'onClick': {} },
        variant: "outline",
        disabled: (__VLS_unwrap(isFirst, {})),
    }, ...__VLS_functionalComponentArgsRest(__VLS_65));
    let __VLS_69;
    const __VLS_70 = {
        /** @type {typeof __VLS_69.click} */
        onClick: (...[$event]) => {
            void $event;
            return (step.value--);
            // @ts-ignore
            [step, isFirst,];
        },
    };
    void __VLS_70;
    var __VLS_67;
    var __VLS_68;
    const { default: __VLS_71 } = __VLS_nonNull(__VLS_67.slots);
    let __VLS_72;
    /** @ts-ignore @type { | typeof ArrowLeft} */
    ArrowLeft;
    // @ts-ignore
    const __VLS_73 = __VLS_asFunctionalComponent1(__VLS_72, new __VLS_72({
        // @ts-ignore
        ...{ class: "size-4" },
    }));
    const __VLS_74 = __VLS_73({
        ...{ class: "size-4" },
    }, ...__VLS_functionalComponentArgsRest(__VLS_73));
    /** @type {__VLS_StyleScopedClasses['size-4']} */ ;
    // @ts-ignore
    [];
    const __VLS_77 = Button || Button;
    // @ts-ignore
    const __VLS_78 = __VLS_asFunctionalComponent1(__VLS_77, new __VLS_77({
        // @ts-ignore
        ...{ 'onClick': {} }, disabled: (step.value === 0 && !files.value.length),
    }));
    const __VLS_79 = __VLS_78({
        ...{ 'onClick': {} },
        disabled: (step.value === 0 && !files.value.length),
    }, ...__VLS_functionalComponentArgsRest(__VLS_78));
    let __VLS_82;
    const __VLS_83 = {
        /** @type {typeof __VLS_82.click} */
        onClick: (next),
    };
    void __VLS_83;
    var __VLS_80;
    var __VLS_81;
    const { default: __VLS_84 } = __VLS_nonNull(__VLS_80.slots);
    (isLast.value ? "完成" : "继续");
    // @ts-ignore
    [step, files, isLast,];
    // @ts-ignore
    [];
    return {};
};
void [__VLS_template];
const __VLS_export = (await import('vue')).defineComponent({});
export default {};
