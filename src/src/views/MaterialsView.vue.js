/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { ref, computed } from "vue";
import { toast } from "vue-sonner";
import { Search, Upload, FileAudio2, Trash2 } from "lucide-vue-next";
import Input from "@/components/ui/Input.vue";
import Button from "@/components/ui/Button.vue";
import Badge from "@/components/ui/Badge.vue";
import Table from "@/components/ui/Table.vue";
import Dialog from "@/components/ui/Dialog.vue";
import AppInspector from "@/components/layout/AppInspector.vue";
/** §4.4 素材库（v1.1 §5.4 + v2.0 §6）：36px 行高密集列表 + 搜索/筛选 + 批量操作
 * 表头凹陷底、行 hover 实底、删除键行 hover 才显示（桌面表格惯例）
 * v2.0：filtered 由方法改 computed（消除每次渲染重算）；删除走 Dialog 二次确认 + Toast 反馈 */
const q = ref("");
const rows = ref([
    { name: "我的录音_客厅.wav", duration: "12:36", status: "ready", size: "126MB" },
    { name: "播客第3期.mp3", duration: "45:02", status: "cleaning", size: "61MB" },
    { name: "采访素材.m4a", duration: "08:14", status: "ready", size: "18MB" },
    { name: "游戏解说_片段1.wav", duration: "03:47", status: "noisy", size: "38MB" },
]);
const statusMeta = {
    ready: { label: "已就绪", variant: "success" },
    cleaning: { label: "清洗中", variant: "warning" },
    noisy: { label: "有杂音", variant: "destructive" },
};
/** computed 替代原方法调用（v2.0：避免模板内每次渲染重复过滤） */
const filtered = computed(() => q.value ? rows.value.filter((r) => r.name.includes(q.value)) : rows.value);
// ── 删除（破坏操作二次确认，v1.0 §5 硬要求）──
const pendingDelete = ref(null);
const confirmOpen = ref(false);
function askDelete(row) {
    pendingDelete.value = row;
    confirmOpen.value = true;
}
function doDelete() {
    if (!pendingDelete.value)
        return;
    const name = pendingDelete.value.name;
    rows.value = rows.value.filter((r) => r !== pendingDelete.value);
    confirmOpen.value = false;
    pendingDelete.value = null;
    toast.success(`已删除「${name}」`);
}
const __VLS_ctx = {};
let __VLS_components;
let __VLS_intrinsics;
let __VLS_directives;
void __VLS_ctx, __VLS_components, __VLS_intrinsics, __VLS_directives;
const __VLS_template = () => {
    __VLS_withDotValue(rows, {});
    __VLS_withDotValue(statusMeta, {});
    __VLS_withDotValue(filtered, {});
    __VLS_withDotValue(pendingDelete, {});
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "flex h-full" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['h-full']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.main, __VLS_intrinsics.main)({
        ...{ class: "flex-1 overflow-y-auto" },
    });
    /** @type {__VLS_StyleScopedClasses['flex-1']} */ ;
    /** @type {__VLS_StyleScopedClasses['overflow-y-auto']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "mx-auto max-w-3xl space-y-4 p-6" },
    });
    /** @type {__VLS_StyleScopedClasses['mx-auto']} */ ;
    /** @type {__VLS_StyleScopedClasses['max-w-3xl']} */ ;
    /** @type {__VLS_StyleScopedClasses['space-y-4']} */ ;
    /** @type {__VLS_StyleScopedClasses['p-6']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.header, __VLS_intrinsics.header)({
        ...{ class: "enter-stagger flex items-start justify-between gap-4" },
        ...{ style: {} },
    });
    /** @type {__VLS_StyleScopedClasses['enter-stagger']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-start']} */ ;
    /** @type {__VLS_StyleScopedClasses['justify-between']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-4']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "space-y-1" },
    });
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
    const __VLS_0 = Button || Button;
    // @ts-ignore
    const __VLS_1 = __VLS_asFunctionalComponent1(__VLS_0, new __VLS_0({
    // @ts-ignore
    }));
    const __VLS_2 = __VLS_1({}, ...__VLS_functionalComponentArgsRest(__VLS_1));
    var __VLS_3;
    const { default: __VLS_5 } = __VLS_nonNull(__VLS_3.slots);
    let __VLS_6;
    /** @ts-ignore @type { | typeof Upload} */
    Upload;
    // @ts-ignore
    const __VLS_7 = __VLS_asFunctionalComponent1(__VLS_6, new __VLS_6({
        // @ts-ignore
        ...{ class: "size-4" },
    }));
    const __VLS_8 = __VLS_7({
        ...{ class: "size-4" },
    }, ...__VLS_functionalComponentArgsRest(__VLS_7));
    /** @type {__VLS_StyleScopedClasses['size-4']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "enter-stagger flex items-center gap-2" },
        ...{ style: {} },
    });
    /** @type {__VLS_StyleScopedClasses['enter-stagger']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "relative flex-1" },
    });
    /** @type {__VLS_StyleScopedClasses['relative']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-1']} */ ;
    let __VLS_11;
    /** @ts-ignore @type { | typeof Search} */
    Search;
    // @ts-ignore
    const __VLS_12 = __VLS_asFunctionalComponent1(__VLS_11, new __VLS_11({
        // @ts-ignore
        ...{ class: "absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-faint-foreground" },
    }));
    const __VLS_13 = __VLS_12({
        ...{ class: "absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-faint-foreground" },
    }, ...__VLS_functionalComponentArgsRest(__VLS_12));
    /** @type {__VLS_StyleScopedClasses['absolute']} */ ;
    /** @type {__VLS_StyleScopedClasses['left-2.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['top-1/2']} */ ;
    /** @type {__VLS_StyleScopedClasses['size-4']} */ ;
    /** @type {__VLS_StyleScopedClasses['-translate-y-1/2']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
    const __VLS_16 = Input;
    // @ts-ignore
    const __VLS_17 = __VLS_asFunctionalComponent1(__VLS_16, new __VLS_16({
        // @ts-ignore
        modelValue: (__VLS_unwrap(q, {})), placeholder: "搜索素材… （⌘F）", ...{ class: "pl-8" },
    }));
    const __VLS_18 = __VLS_17({
        modelValue: (__VLS_unwrap(q, {})),
        placeholder: "搜索素材… （⌘F）",
        ...{ class: "pl-8" },
    }, ...__VLS_functionalComponentArgsRest(__VLS_17));
    /** @type {__VLS_StyleScopedClasses['pl-8']} */ ;
    const __VLS_21 = Badge || Badge;
    // @ts-ignore
    const __VLS_22 = __VLS_asFunctionalComponent1(__VLS_21, new __VLS_21({
        // @ts-ignore
        variant: "secondary",
    }));
    const __VLS_23 = __VLS_22({
        variant: "secondary",
    }, ...__VLS_functionalComponentArgsRest(__VLS_22));
    var __VLS_24;
    const { default: __VLS_26 } = __VLS_nonNull(__VLS_24.slots);
    (rows.value.length);
    // @ts-ignore
    [q, rows,];
    const __VLS_27 = Badge || Badge;
    // @ts-ignore
    const __VLS_28 = __VLS_asFunctionalComponent1(__VLS_27, new __VLS_27({
        // @ts-ignore
        variant: "success",
    }));
    const __VLS_29 = __VLS_28({
        variant: "success",
    }, ...__VLS_functionalComponentArgsRest(__VLS_28));
    var __VLS_30;
    const { default: __VLS_32 } = __VLS_nonNull(__VLS_30.slots);
    (rows.value.filter((r) => r.status === 'ready').length);
    // @ts-ignore
    [rows,];
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "enter-stagger" },
        ...{ style: {} },
    });
    /** @type {__VLS_StyleScopedClasses['enter-stagger']} */ ;
    const __VLS_33 = Table || Table;
    // @ts-ignore
    const __VLS_34 = __VLS_asFunctionalComponent1(__VLS_33, new __VLS_33({
    // @ts-ignore
    }));
    const __VLS_35 = __VLS_34({}, ...__VLS_functionalComponentArgsRest(__VLS_34));
    var __VLS_36;
    const { default: __VLS_38 } = __VLS_nonNull(__VLS_36.slots);
    __VLS_asFunctionalElement1(__VLS_intrinsics.thead, __VLS_intrinsics.thead)({});
    __VLS_asFunctionalElement1(__VLS_intrinsics.tr, __VLS_intrinsics.tr)({});
    __VLS_asFunctionalElement1(__VLS_intrinsics.th, __VLS_intrinsics.th)({});
    __VLS_asFunctionalElement1(__VLS_intrinsics.th, __VLS_intrinsics.th)({});
    __VLS_asFunctionalElement1(__VLS_intrinsics.th, __VLS_intrinsics.th)({});
    __VLS_asFunctionalElement1(__VLS_intrinsics.th, __VLS_intrinsics.th)({});
    __VLS_asFunctionalElement1(__VLS_intrinsics.th, __VLS_intrinsics.th)({
        ...{ class: "w-10" },
    });
    /** @type {__VLS_StyleScopedClasses['w-10']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.tbody, __VLS_intrinsics.tbody)({});
    const __VLS_39 = __VLS_tryAsConstant((filtered.value));
    for (const [r, i] of __VLS_vFor(__VLS_nonNull(__VLS_39))) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.tr, __VLS_intrinsics.tr)({
            key: (r.name),
            ...{ class: "group enter-fade" },
            ...{ style: (`animation-delay: ${Math.min(i, 10) * 30}ms`) },
        });
        /** @type {__VLS_StyleScopedClasses['group']} */ ;
        /** @type {__VLS_StyleScopedClasses['enter-fade']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.td, __VLS_intrinsics.td)({});
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "flex items-center gap-2" },
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
        let __VLS_40;
        /** @ts-ignore @type { | typeof FileAudio2} */
        FileAudio2;
        // @ts-ignore
        const __VLS_41 = __VLS_asFunctionalComponent1(__VLS_40, new __VLS_40({
            // @ts-ignore
            ...{ class: "size-3.5 shrink-0 text-faint-foreground" },
        }));
        const __VLS_42 = __VLS_41({
            ...{ class: "size-3.5 shrink-0 text-faint-foreground" },
        }, ...__VLS_functionalComponentArgsRest(__VLS_41));
        /** @type {__VLS_StyleScopedClasses['size-3.5']} */ ;
        /** @type {__VLS_StyleScopedClasses['shrink-0']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
            ...{ class: "truncate" },
        });
        /** @type {__VLS_StyleScopedClasses['truncate']} */ ;
        (r.name);
        __VLS_asFunctionalElement1(__VLS_intrinsics.td, __VLS_intrinsics.td)({
            ...{ class: "text-muted-foreground tnum" },
        });
        /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
        /** @type {__VLS_StyleScopedClasses['tnum']} */ ;
        (r.duration);
        __VLS_asFunctionalElement1(__VLS_intrinsics.td, __VLS_intrinsics.td)({
            ...{ class: "text-muted-foreground tnum" },
        });
        /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
        /** @type {__VLS_StyleScopedClasses['tnum']} */ ;
        (r.size);
        __VLS_asFunctionalElement1(__VLS_intrinsics.td, __VLS_intrinsics.td)({});
        const __VLS_45 = Badge || Badge;
        // @ts-ignore
        const __VLS_46 = __VLS_asFunctionalComponent1(__VLS_45, new __VLS_45({
            // @ts-ignore
            variant: (statusMeta.value[r.status].variant),
        }));
        const __VLS_47 = __VLS_46({
            variant: (statusMeta.value[r.status].variant),
        }, ...__VLS_functionalComponentArgsRest(__VLS_46));
        var __VLS_48;
        const { default: __VLS_50 } = __VLS_nonNull(__VLS_48.slots);
        (statusMeta.value[r.status].label);
        // @ts-ignore
        [filtered, statusMeta, statusMeta,];
        __VLS_asFunctionalElement1(__VLS_intrinsics.td, __VLS_intrinsics.td)({});
        __VLS_asFunctionalElement1(__VLS_intrinsics.button, __VLS_intrinsics.button)({
            ...{ onClick: (...[$event]) => {
                    void $event;
                    return (askDelete(r));
                    // @ts-ignore
                    [];
                } },
            ...{ class: "text-faint-foreground opacity-0 transi-fast hover:text-destructive group-hover:opacity-100 focus-visible:opacity-100 focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring" },
            title: "删除",
        });
        /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
        /** @type {__VLS_StyleScopedClasses['opacity-0']} */ ;
        /** @type {__VLS_StyleScopedClasses['transi-fast']} */ ;
        /** @type {__VLS_StyleScopedClasses['hover:text-destructive']} */ ;
        /** @type {__VLS_StyleScopedClasses['group-hover:opacity-100']} */ ;
        /** @type {__VLS_StyleScopedClasses['focus-visible:opacity-100']} */ ;
        /** @type {__VLS_StyleScopedClasses['focus-visible:outline-2']} */ ;
        /** @type {__VLS_StyleScopedClasses['focus-visible:outline-offset-0']} */ ;
        /** @type {__VLS_StyleScopedClasses['focus-visible:outline-ring']} */ ;
        let __VLS_51;
        /** @ts-ignore @type { | typeof Trash2} */
        Trash2;
        // @ts-ignore
        const __VLS_52 = __VLS_asFunctionalComponent1(__VLS_51, new __VLS_51({
            // @ts-ignore
            ...{ class: "size-3.5" },
        }));
        const __VLS_53 = __VLS_52({
            ...{ class: "size-3.5" },
        }, ...__VLS_functionalComponentArgsRest(__VLS_52));
        /** @type {__VLS_StyleScopedClasses['size-3.5']} */ ;
        // @ts-ignore
        [];
    }
    // @ts-ignore
    [];
    if (!filtered.value.length) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "mt-3 flex flex-col items-center gap-3 py-14" },
        });
        /** @type {__VLS_StyleScopedClasses['mt-3']} */ ;
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['flex-col']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-3']} */ ;
        /** @type {__VLS_StyleScopedClasses['py-14']} */ ;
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
        let __VLS_56;
        /** @ts-ignore @type { | typeof FileAudio2} */
        FileAudio2;
        // @ts-ignore
        const __VLS_57 = __VLS_asFunctionalComponent1(__VLS_56, new __VLS_56({
            // @ts-ignore
            ...{ class: "size-5 text-faint-foreground" },
        }));
        const __VLS_58 = __VLS_57({
            ...{ class: "size-5 text-faint-foreground" },
        }, ...__VLS_functionalComponentArgsRest(__VLS_57));
        /** @type {__VLS_StyleScopedClasses['size-5']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
        __VLS_asFunctionalElement1(__VLS_intrinsics.p, __VLS_intrinsics.p)({
            ...{ class: "text-sm text-muted-foreground" },
        });
        /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
        /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
        const __VLS_61 = Button || Button;
        // @ts-ignore
        const __VLS_62 = __VLS_asFunctionalComponent1(__VLS_61, new __VLS_61({
            // @ts-ignore
            size: "sm",
        }));
        const __VLS_63 = __VLS_62({
            size: "sm",
        }, ...__VLS_functionalComponentArgsRest(__VLS_62));
        var __VLS_64;
        const { default: __VLS_66 } = __VLS_nonNull(__VLS_64.slots);
        let __VLS_67;
        /** @ts-ignore @type { | typeof Upload} */
        Upload;
        // @ts-ignore
        const __VLS_68 = __VLS_asFunctionalComponent1(__VLS_67, new __VLS_67({
            // @ts-ignore
            ...{ class: "size-3.5" },
        }));
        const __VLS_69 = __VLS_68({
            ...{ class: "size-3.5" },
        }, ...__VLS_functionalComponentArgsRest(__VLS_68));
        /** @type {__VLS_StyleScopedClasses['size-3.5']} */ ;
        // @ts-ignore
        [filtered,];
    }
    const __VLS_72 = Dialog || Dialog;
    // @ts-ignore
    const __VLS_73 = __VLS_asFunctionalComponent1(__VLS_72, new __VLS_72({
        // @ts-ignore
        ...{ 'onConfirm': {} }, modelValue: (__VLS_unwrap(confirmOpen, {})), title: "删除素材？", variant: "danger", confirmText: "删除",
    }));
    const __VLS_74 = __VLS_73({
        ...{ 'onConfirm': {} },
        modelValue: (__VLS_unwrap(confirmOpen, {})),
        title: "删除素材？",
        variant: "danger",
        confirmText: "删除",
    }, ...__VLS_functionalComponentArgsRest(__VLS_73));
    let __VLS_77;
    const __VLS_78 = {
        /** @type {typeof __VLS_77.confirm} */
        onConfirm: (doDelete),
    };
    void __VLS_78;
    var __VLS_75;
    var __VLS_76;
    const { default: __VLS_79 } = __VLS_nonNull(__VLS_75.slots);
    __VLS_asFunctionalElement1(__VLS_intrinsics.p, __VLS_intrinsics.p)({});
    (pendingDelete.value?.name);
    __VLS_asFunctionalElement1(__VLS_intrinsics.p, __VLS_intrinsics.p)({
        ...{ class: "mt-1.5 text-xs text-faint-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['mt-1.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-xs']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
    // @ts-ignore
    [confirmOpen, pendingDelete,];
    const __VLS_80 = AppInspector || AppInspector;
    // @ts-ignore
    const __VLS_81 = __VLS_asFunctionalComponent1(__VLS_80, new __VLS_80({
    // @ts-ignore
    }));
    const __VLS_82 = __VLS_81({}, ...__VLS_functionalComponentArgsRest(__VLS_81));
    var __VLS_83;
    const { default: __VLS_85 } = __VLS_nonNull(__VLS_83.slots);
    __VLS_asFunctionalElement1(__VLS_intrinsics.section, __VLS_intrinsics.section)({
        ...{ class: "space-y-2" },
    });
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
        ...{ class: "rounded-[var(--radius-card)] border border-border bg-card p-3 text-xs text-muted-foreground shadow-[var(--shadow-card)]" },
    });
    /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-card)]']} */ ;
    /** @type {__VLS_StyleScopedClasses['border']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
    /** @type {__VLS_StyleScopedClasses['bg-card']} */ ;
    /** @type {__VLS_StyleScopedClasses['p-3']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-xs']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
    /** @type {__VLS_StyleScopedClasses['shadow-[var(--shadow-card)]']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "mt-1.5 text-2xs text-faint-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['mt-1.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
    // @ts-ignore
    [];
    // @ts-ignore
    [];
    return {};
};
void [__VLS_template];
const __VLS_export = (await import('vue')).defineComponent({});
export default {};
