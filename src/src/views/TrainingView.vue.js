/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { ref } from "vue";
import { useAppStore } from "@/stores/app";
import AppInspector from "@/components/layout/AppInspector.vue";
import Button from "@/components/ui/Button.vue";
import Badge from "@/components/ui/Badge.vue";
import Progress from "@/components/ui/Progress.vue";
import { Loader2, Play, ShieldCheck, LineChart } from "lucide-vue-next";
/** §4.3 训练监控页（v1.1 §5.3 + v1.2 动效）
 * 主区阶段卡片列（stagger 入场）+ 右栏 Inspector（loss 曲线描边动画 + 试听时间轴） */
const store = useAppStore();
const stages = ref([
    { name: "素材清洗", progress: 100, status: "done", eta: "" },
    { name: "VITS 微调训练", progress: 42, status: "running", eta: "约 18 分钟" },
    { name: "ONNX 导出", progress: 0, status: "pending", eta: "" },
    { name: "组包与试合成", progress: 0, status: "pending", eta: "" },
]);
/** loss 迷你图数据（ECharts 暗色主题的轻量替代：SVG polyline，接网关后换真实数据） */
const loss = [3.2, 2.7, 2.4, 2.1, 1.9, 2.0, 1.7, 1.5, 1.4, 1.3, 1.2, 1.15];
// 折线点序列 + 面积填充闭合路径（渐变面积图比裸折线更有"体量感"）
const points = loss
    .map((v, i) => `${(i / (loss.length - 1)) * 260},${44 - (v / 3.5) * 36}`)
    .join(" ");
const areaPath = `M0,44 ${points
    .split(" ")
    .map((pt) => `L${pt}`)
    .join(" ")} L260,44 Z`;
const epochs = [5, 10, 15];
/** 右栏资源占用 mock（接网关后换真实采样） */
const resources = [
    { label: "显存", value: 68, text: "8.2 / 12GB" },
    { label: "CPU", value: 42, text: "42%" },
];
const __VLS_ctx = {};
let __VLS_components;
let __VLS_intrinsics;
let __VLS_directives;
void __VLS_ctx, __VLS_components, __VLS_intrinsics, __VLS_directives;
const __VLS_template = () => {
    __VLS_withDotValue(store, {});
    __VLS_withDotValue(loss, {});
    __VLS_withDotValue(epochs, {});
    void {};
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "flex h-full" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['h-full']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.main, __VLS_intrinsics.main)({
        ...{ class: "flex flex-1 flex-col overflow-y-auto" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-1']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-col']} */ ;
    /** @type {__VLS_StyleScopedClasses['overflow-y-auto']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "mx-auto flex w-full max-w-2xl flex-1 flex-col justify-center space-y-5 p-6" },
    });
    /** @type {__VLS_StyleScopedClasses['mx-auto']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['w-full']} */ ;
    /** @type {__VLS_StyleScopedClasses['max-w-2xl']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-1']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-col']} */ ;
    /** @type {__VLS_StyleScopedClasses['justify-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['space-y-5']} */ ;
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
    __VLS_asFunctionalElement1(__VLS_intrinsics.p, __VLS_intrinsics.p)({
        ...{ class: "text-xs text-muted-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['text-xs']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
    (store.value.projectName);
    (store.value.platformMeta?.name);
    const __VLS_0 = __VLS_tryAsConstant((__VLS_unwrap(stages, {})));
    for (const [s, i] of __VLS_vFor(__VLS_nonNull(__VLS_0))) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            key: (s.name),
            ...{ class: "enter-stagger space-y-2.5 rounded-[var(--radius-card)] border border-border bg-card p-3.5 shadow-[var(--shadow-card)]" },
            ...{ style: (`--stagger-i: ${i + 1}`) },
        });
        /** @type {__VLS_StyleScopedClasses['enter-stagger']} */ ;
        /** @type {__VLS_StyleScopedClasses['space-y-2.5']} */ ;
        /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-card)]']} */ ;
        /** @type {__VLS_StyleScopedClasses['border']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
        /** @type {__VLS_StyleScopedClasses['bg-card']} */ ;
        /** @type {__VLS_StyleScopedClasses['p-3.5']} */ ;
        /** @type {__VLS_StyleScopedClasses['shadow-[var(--shadow-card)]']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "flex items-center justify-between gap-2" },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['justify-between']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "flex items-center gap-2" },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
        if (s.status === 'running') {
            let __VLS_1;
            /** @ts-ignore @type { | typeof Loader2} */
            Loader2;
            // @ts-ignore
            const __VLS_2 = __VLS_asFunctionalComponent1(__VLS_1, new __VLS_1({
                // @ts-ignore
                ...{ class: "size-4 animate-spin text-primary" },
            }));
            const __VLS_3 = __VLS_2({
                ...{ class: "size-4 animate-spin text-primary" },
            }, ...__VLS_functionalComponentArgsRest(__VLS_2));
            /** @type {__VLS_StyleScopedClasses['size-4']} */ ;
            /** @type {__VLS_StyleScopedClasses['animate-spin']} */ ;
            /** @type {__VLS_StyleScopedClasses['text-primary']} */ ;
        }
        else if (s.status === 'done') {
            let __VLS_6;
            /** @ts-ignore @type { | typeof ShieldCheck} */
            ShieldCheck;
            // @ts-ignore
            const __VLS_7 = __VLS_asFunctionalComponent1(__VLS_6, new __VLS_6({
                // @ts-ignore
                ...{ class: "size-4 text-success" },
            }));
            const __VLS_8 = __VLS_7({
                ...{ class: "size-4 text-success" },
            }, ...__VLS_functionalComponentArgsRest(__VLS_7));
            /** @type {__VLS_StyleScopedClasses['size-4']} */ ;
            /** @type {__VLS_StyleScopedClasses['text-success']} */ ;
        }
        __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
            ...{ class: "text-sm font-semibold text-foreground" },
        });
        /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
        /** @type {__VLS_StyleScopedClasses['font-semibold']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
        (s.name);
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "flex items-center gap-2 text-2xs" },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
        const __VLS_11 = Badge || Badge;
        // @ts-ignore
        const __VLS_12 = __VLS_asFunctionalComponent1(__VLS_11, new __VLS_11({
            // @ts-ignore
            variant: (s.status === 'done' ? 'success' : s.status === 'running' ? 'default' : 'secondary'),
        }));
        const __VLS_13 = __VLS_12({
            variant: (s.status === 'done' ? 'success' : s.status === 'running' ? 'default' : 'secondary'),
        }, ...__VLS_functionalComponentArgsRest(__VLS_12));
        var __VLS_14;
        const { default: __VLS_16 } = __VLS_nonNull(__VLS_14.slots);
        (s.status === "done" ? "完成" : s.status === "running" ? "进行中" : "等待");
        // @ts-ignore
        [store, store, stages,];
        if (s.eta) {
            __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
                ...{ class: "text-muted-foreground tnum" },
            });
            /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
            /** @type {__VLS_StyleScopedClasses['tnum']} */ ;
            (s.eta);
        }
        const __VLS_17 = Progress;
        // @ts-ignore
        const __VLS_18 = __VLS_asFunctionalComponent1(__VLS_17, new __VLS_17({
            // @ts-ignore
            modelValue: (s.progress), platform: (store.value.currentPlatform ?? 'offline'), status: s.status,
        }));
        const __VLS_19 = __VLS_18({
            modelValue: (s.progress),
            platform: (store.value.currentPlatform ?? 'offline'),
            status: s.status,
        }, ...__VLS_functionalComponentArgsRest(__VLS_18));
        // @ts-ignore
        [store,];
    }
    const __VLS_22 = Button || Button;
    // @ts-ignore
    const __VLS_23 = __VLS_asFunctionalComponent1(__VLS_22, new __VLS_22({
        // @ts-ignore
        variant: "destructive", ...{ class: "enter-stagger w-full" }, ...{ style: {} },
    }));
    const __VLS_24 = __VLS_23({
        variant: "destructive",
        ...{ class: "enter-stagger w-full" },
        ...{ style: {} },
    }, ...__VLS_functionalComponentArgsRest(__VLS_23));
    /** @type {__VLS_StyleScopedClasses['enter-stagger']} */ ;
    /** @type {__VLS_StyleScopedClasses['w-full']} */ ;
    var __VLS_25;
    const { default: __VLS_27 } = __VLS_nonNull(__VLS_25.slots);
    // @ts-ignore
    [];
    const __VLS_28 = AppInspector || AppInspector;
    // @ts-ignore
    const __VLS_29 = __VLS_asFunctionalComponent1(__VLS_28, new __VLS_28({
    // @ts-ignore
    }));
    const __VLS_30 = __VLS_29({}, ...__VLS_functionalComponentArgsRest(__VLS_29));
    var __VLS_31;
    const { default: __VLS_33 } = __VLS_nonNull(__VLS_31.slots);
    __VLS_asFunctionalElement1(__VLS_intrinsics.section, __VLS_intrinsics.section)({
        ...{ class: "enter-stagger space-y-2" },
        ...{ style: {} },
    });
    /** @type {__VLS_StyleScopedClasses['enter-stagger']} */ ;
    /** @type {__VLS_StyleScopedClasses['space-y-2']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "flex items-center gap-1.5 border-b border-border pb-2 text-2xs font-semibold text-muted-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-1.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-b']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
    /** @type {__VLS_StyleScopedClasses['pb-2']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
    /** @type {__VLS_StyleScopedClasses['font-semibold']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
    let __VLS_34;
    /** @ts-ignore @type { | typeof LineChart} */
    LineChart;
    // @ts-ignore
    const __VLS_35 = __VLS_asFunctionalComponent1(__VLS_34, new __VLS_34({
        // @ts-ignore
        ...{ class: "size-3.5" },
    }));
    const __VLS_36 = __VLS_35({
        ...{ class: "size-3.5" },
    }, ...__VLS_functionalComponentArgsRest(__VLS_35));
    /** @type {__VLS_StyleScopedClasses['size-3.5']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "rounded-[var(--radius-card)] border border-border bg-card p-3 shadow-[var(--shadow-card)]" },
    });
    /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-card)]']} */ ;
    /** @type {__VLS_StyleScopedClasses['border']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
    /** @type {__VLS_StyleScopedClasses['bg-card']} */ ;
    /** @type {__VLS_StyleScopedClasses['p-3']} */ ;
    /** @type {__VLS_StyleScopedClasses['shadow-[var(--shadow-card)]']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.svg, __VLS_intrinsics.svg)({
        viewBox: "0 0 260 48",
        ...{ class: "w-full" },
    });
    /** @type {__VLS_StyleScopedClasses['w-full']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.defs, __VLS_intrinsics.defs)({});
    __VLS_asFunctionalElement1(__VLS_intrinsics.linearGradient, __VLS_intrinsics.linearGradient)({
        id: "loss-area",
        x1: "0",
        y1: "0",
        x2: "0",
        y2: "1",
    });
    __VLS_asFunctionalElement1(__VLS_intrinsics.stop)({
        offset: "0%",
        'stop-color': "var(--color-primary)",
        'stop-opacity': "0.18",
    });
    __VLS_asFunctionalElement1(__VLS_intrinsics.stop)({
        offset: "100%",
        'stop-color': "var(--color-primary)",
        'stop-opacity': "0",
    });
    const __VLS_39 = __VLS_tryAsConstant(([20, 40]));
    for (const [y] of __VLS_vFor(__VLS_nonNull(__VLS_39))) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.line)({
            key: (y),
            x1: "0",
            y1: (y),
            x2: "260",
            y2: (y),
            stroke: "var(--color-border-subtle)",
            'stroke-width': "1",
        });
        // @ts-ignore
        [];
    }
    __VLS_asFunctionalElement1(__VLS_intrinsics.path)({
        d: (__VLS_unwrap(areaPath, {})),
        fill: "url(#loss-area)",
        ...{ class: "loss-area" },
    });
    /** @type {__VLS_StyleScopedClasses['loss-area']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.polyline)({
        points: (__VLS_unwrap(points, {})),
        fill: "none",
        stroke: "var(--color-primary)",
        'stroke-width': "1.5",
        'stroke-linejoin': "round",
        ...{ class: "loss-line" },
    });
    /** @type {__VLS_StyleScopedClasses['loss-line']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "mt-1 flex justify-between text-2xs text-muted-foreground tnum" },
    });
    /** @type {__VLS_StyleScopedClasses['mt-1']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['justify-between']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
    /** @type {__VLS_StyleScopedClasses['tnum']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({});
    __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({});
    (loss.value[loss.value.length - 1].toFixed(2));
    __VLS_asFunctionalElement1(__VLS_intrinsics.section, __VLS_intrinsics.section)({
        ...{ class: "enter-stagger space-y-2" },
        ...{ style: {} },
    });
    /** @type {__VLS_StyleScopedClasses['enter-stagger']} */ ;
    /** @type {__VLS_StyleScopedClasses['space-y-2']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "border-b border-border pb-2 text-2xs font-semibold text-muted-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['border-b']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
    /** @type {__VLS_StyleScopedClasses['pb-2']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
    /** @type {__VLS_StyleScopedClasses['font-semibold']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "space-y-1.5" },
    });
    /** @type {__VLS_StyleScopedClasses['space-y-1.5']} */ ;
    const __VLS_40 = __VLS_tryAsConstant((epochs.value));
    for (const [e, i] of __VLS_vFor(__VLS_nonNull(__VLS_40))) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.button, __VLS_intrinsics.button)({
            key: (e),
            ...{ class: "flex h-8 w-full items-center gap-2 rounded-[var(--radius-control)] border border-border bg-card px-2.5 text-left text-sm text-foreground transi-feedback hover:border-border-hover hover:bg-accent-subtle hover:shadow-[var(--shadow-control)] active:translate-y-px active:bg-accent active:shadow-none" },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['h-8']} */ ;
        /** @type {__VLS_StyleScopedClasses['w-full']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
        /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-control)]']} */ ;
        /** @type {__VLS_StyleScopedClasses['border']} */ ;
        /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
        /** @type {__VLS_StyleScopedClasses['bg-card']} */ ;
        /** @type {__VLS_StyleScopedClasses['px-2.5']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-left']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
        /** @type {__VLS_StyleScopedClasses['transi-feedback']} */ ;
        /** @type {__VLS_StyleScopedClasses['hover:border-border-hover']} */ ;
        /** @type {__VLS_StyleScopedClasses['hover:bg-accent-subtle']} */ ;
        /** @type {__VLS_StyleScopedClasses['hover:shadow-[var(--shadow-control)]']} */ ;
        /** @type {__VLS_StyleScopedClasses['active:translate-y-px']} */ ;
        /** @type {__VLS_StyleScopedClasses['active:bg-accent']} */ ;
        /** @type {__VLS_StyleScopedClasses['active:shadow-none']} */ ;
        let __VLS_41;
        /** @ts-ignore @type { | typeof Play} */
        Play;
        // @ts-ignore
        const __VLS_42 = __VLS_asFunctionalComponent1(__VLS_41, new __VLS_41({
            // @ts-ignore
            ...{ class: "size-3.5 text-plat-offline" },
        }));
        const __VLS_43 = __VLS_42({
            ...{ class: "size-3.5 text-plat-offline" },
        }, ...__VLS_functionalComponentArgsRest(__VLS_42));
        /** @type {__VLS_StyleScopedClasses['size-3.5']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-plat-offline']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({});
        (e);
        if (i === epochs.value.length - 1) {
            __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
                ...{ class: "ml-auto" },
            });
            /** @type {__VLS_StyleScopedClasses['ml-auto']} */ ;
            const __VLS_46 = Badge || Badge;
            // @ts-ignore
            const __VLS_47 = __VLS_asFunctionalComponent1(__VLS_46, new __VLS_46({
            // @ts-ignore
            }));
            const __VLS_48 = __VLS_47({}, ...__VLS_functionalComponentArgsRest(__VLS_47));
            var __VLS_49;
            const { default: __VLS_51 } = __VLS_nonNull(__VLS_49.slots);
            // @ts-ignore
            [areaPath, points, loss, loss, epochs, epochs,];
        }
        // @ts-ignore
        [];
    }
    __VLS_asFunctionalElement1(__VLS_intrinsics.section, __VLS_intrinsics.section)({
        ...{ class: "enter-stagger space-y-2" },
        ...{ style: {} },
    });
    /** @type {__VLS_StyleScopedClasses['enter-stagger']} */ ;
    /** @type {__VLS_StyleScopedClasses['space-y-2']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "border-b border-border pb-2 text-2xs font-semibold text-muted-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['border-b']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
    /** @type {__VLS_StyleScopedClasses['pb-2']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
    /** @type {__VLS_StyleScopedClasses['font-semibold']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "space-y-2.5 rounded-[var(--radius-card)] border border-border bg-card p-3 shadow-[var(--shadow-card)]" },
    });
    /** @type {__VLS_StyleScopedClasses['space-y-2.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-card)]']} */ ;
    /** @type {__VLS_StyleScopedClasses['border']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
    /** @type {__VLS_StyleScopedClasses['bg-card']} */ ;
    /** @type {__VLS_StyleScopedClasses['p-3']} */ ;
    /** @type {__VLS_StyleScopedClasses['shadow-[var(--shadow-card)]']} */ ;
    const __VLS_52 = __VLS_tryAsConstant((__VLS_unwrap(resources, {})));
    for (const [r] of __VLS_vFor(__VLS_nonNull(__VLS_52))) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            key: (r.label),
            ...{ class: "space-y-1" },
        });
        /** @type {__VLS_StyleScopedClasses['space-y-1']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "flex items-center justify-between text-2xs" },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['justify-between']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
            ...{ class: "text-muted-foreground" },
        });
        /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
        (r.label);
        __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
            ...{ class: "font-medium text-foreground tnum" },
        });
        /** @type {__VLS_StyleScopedClasses['font-medium']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
        /** @type {__VLS_StyleScopedClasses['tnum']} */ ;
        (r.text);
        const __VLS_53 = Progress;
        // @ts-ignore
        const __VLS_54 = __VLS_asFunctionalComponent1(__VLS_53, new __VLS_53({
            // @ts-ignore
            modelValue: (r.value), platform: (store.value.currentPlatform ?? 'offline'),
        }));
        const __VLS_55 = __VLS_54({
            modelValue: (r.value),
            platform: (store.value.currentPlatform ?? 'offline'),
        }, ...__VLS_functionalComponentArgsRest(__VLS_54));
        // @ts-ignore
        [store, resources,];
    }
    // @ts-ignore
    [];
    // @ts-ignore
    [];
    return {};
};
void [__VLS_template];
const __VLS_export = (await import('vue')).defineComponent({});
export default {};
