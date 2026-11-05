/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/template-helpers.d.ts" />
/// <reference types="C:/Users/PC_/AppData/Local/npm-cache/_npx/2db181330ea4b15b/node_modules/@vue/language-core/types/props-fallback.d.ts" />
import { computed, ref } from "vue";
import { Play, Pause } from "lucide-vue-next";
import { useAppStore } from "@/stores/app";
import { cn } from "@/lib/utils";
const { defineProps, } = {};
const props = defineProps();
const store = useAppStore();
const platName = computed(() => ({
    offline: "离线包",
    gsv: "GSV",
    index: "Index",
    breeze: "Breeze",
})[props.voice.platform]);
const platColor = computed(() => ({
    offline: "text-plat-offline border-plat-offline/40",
    gsv: "text-plat-gsv border-plat-gsv/40",
    index: "text-plat-index border-plat-index/40",
    breeze: "text-plat-breeze border-plat-breeze/40",
})[props.voice.platform]);
/** 声波柱底色：按音色所属平台取色（修正原先硬编码 plat-offline 的 bug） */
const waveColor = computed(() => ({
    offline: "bg-plat-offline/60",
    gsv: "bg-plat-gsv/60",
    index: "bg-plat-index/60",
    breeze: "bg-plat-breeze/60",
})[props.voice.platform]);
const localPlaying = ref("");
const playing = computed(() => store.training.active ? "" : localPlaying.value === props.voice.id);
function togglePlay() {
    localPlaying.value = localPlaying.value === props.voice.id ? "" : props.voice.id;
    // TODO: 接 aggregator_svc /tts 试听
}
const __VLS_ctx = {
    ...{},
    ...{},
    ...{},
};
let __VLS_components;
let __VLS_intrinsics;
let __VLS_directives;
void __VLS_ctx, __VLS_components, __VLS_intrinsics, __VLS_directives;
const __VLS_template = () => {
    __VLS_withDotValue(platColor, {});
    __VLS_withDotValue(playing, {});
    void {};
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "group flex flex-col gap-2 rounded-[var(--radius-card)] border border-border bg-card p-3 shadow-[var(--shadow-card)] transi-feedback hover:border-border-card-hover hover:shadow-[var(--shadow-raised)]" },
    });
    /** @type {__VLS_StyleScopedClasses['group']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-col']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-2']} */ ;
    /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-card)]']} */ ;
    /** @type {__VLS_StyleScopedClasses['border']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-border']} */ ;
    /** @type {__VLS_StyleScopedClasses['bg-card']} */ ;
    /** @type {__VLS_StyleScopedClasses['p-3']} */ ;
    /** @type {__VLS_StyleScopedClasses['shadow-[var(--shadow-card)]']} */ ;
    /** @type {__VLS_StyleScopedClasses['transi-feedback']} */ ;
    /** @type {__VLS_StyleScopedClasses['hover:border-border-card-hover']} */ ;
    /** @type {__VLS_StyleScopedClasses['hover:shadow-[var(--shadow-raised)]']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "flex items-center gap-2.5" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-2.5']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: (__VLS_unwrap(cn, {})('flex size-9 shrink-0 items-center justify-center rounded-full border bg-card text-sm font-semibold', platColor.value)) },
    });
    (__VLS_ctx.voice.name.slice(0, 1));
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "min-w-0 flex-1" },
    });
    /** @type {__VLS_StyleScopedClasses['min-w-0']} */ ;
    /** @type {__VLS_StyleScopedClasses['flex-1']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "truncate text-sm font-medium text-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['truncate']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-sm']} */ ;
    /** @type {__VLS_StyleScopedClasses['font-medium']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-foreground']} */ ;
    (__VLS_ctx.voice.name);
    __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
        ...{ class: "flex items-center gap-1.5 text-2xs" },
    });
    /** @type {__VLS_StyleScopedClasses['flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['gap-1.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-2xs']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
        ...{ class: (__VLS_unwrap(cn, {})('font-medium', platColor.value.split(' ')[0])) },
    });
    (__VLS_unwrap(platName, {}));
    __VLS_asFunctionalElement1(__VLS_intrinsics.span)({
        ...{ class: "h-2.5 w-px bg-border" },
        'aria-hidden': "true",
    });
    /** @type {__VLS_StyleScopedClasses['h-2.5']} */ ;
    /** @type {__VLS_StyleScopedClasses['w-px']} */ ;
    /** @type {__VLS_StyleScopedClasses['bg-border']} */ ;
    __VLS_asFunctionalElement1(__VLS_intrinsics.span, __VLS_intrinsics.span)({
        ...{ class: "text-faint-foreground" },
    });
    /** @type {__VLS_StyleScopedClasses['text-faint-foreground']} */ ;
    (__VLS_ctx.voice.quality);
    __VLS_asFunctionalElement1(__VLS_intrinsics.button, __VLS_intrinsics.button)({
        ...{ onClick: (togglePlay) },
        ...{ class: "inline-flex size-7 shrink-0 items-center justify-center rounded-[var(--radius-control)] border border-border-strong bg-card text-muted-foreground shadow-[var(--shadow-control)] transi-feedback hover:border-border-hover hover:bg-accent-subtle hover:text-foreground active:translate-y-px active:shadow-none" },
        title: (playing.value ? '暂停' : '试听'),
    });
    /** @type {__VLS_StyleScopedClasses['inline-flex']} */ ;
    /** @type {__VLS_StyleScopedClasses['size-7']} */ ;
    /** @type {__VLS_StyleScopedClasses['shrink-0']} */ ;
    /** @type {__VLS_StyleScopedClasses['items-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['justify-center']} */ ;
    /** @type {__VLS_StyleScopedClasses['rounded-[var(--radius-control)]']} */ ;
    /** @type {__VLS_StyleScopedClasses['border']} */ ;
    /** @type {__VLS_StyleScopedClasses['border-border-strong']} */ ;
    /** @type {__VLS_StyleScopedClasses['bg-card']} */ ;
    /** @type {__VLS_StyleScopedClasses['text-muted-foreground']} */ ;
    /** @type {__VLS_StyleScopedClasses['shadow-[var(--shadow-control)]']} */ ;
    /** @type {__VLS_StyleScopedClasses['transi-feedback']} */ ;
    /** @type {__VLS_StyleScopedClasses['hover:border-border-hover']} */ ;
    /** @type {__VLS_StyleScopedClasses['hover:bg-accent-subtle']} */ ;
    /** @type {__VLS_StyleScopedClasses['hover:text-foreground']} */ ;
    /** @type {__VLS_StyleScopedClasses['active:translate-y-px']} */ ;
    /** @type {__VLS_StyleScopedClasses['active:shadow-none']} */ ;
    const __VLS_0 = (playing.value ? __VLS_unwrap(Pause, {}) : __VLS_unwrap(Play, {}));
    // @ts-ignore
    const __VLS_1 = __VLS_asFunctionalComponent1(__VLS_0, new __VLS_0({
        // @ts-ignore
        ...{ class: "size-3.5" },
    }));
    const __VLS_2 = __VLS_1({
        ...{ class: "size-3.5" },
    }, ...__VLS_functionalComponentArgsRest(__VLS_1));
    /** @type {__VLS_StyleScopedClasses['size-3.5']} */ ;
    if (playing.value) {
        __VLS_asFunctionalElement1(__VLS_intrinsics.div, __VLS_intrinsics.div)({
            ...{ class: "flex h-4 items-end gap-0.5 px-1" },
            'aria-hidden': "true",
        });
        /** @type {__VLS_StyleScopedClasses['flex']} */ ;
        /** @type {__VLS_StyleScopedClasses['h-4']} */ ;
        /** @type {__VLS_StyleScopedClasses['items-end']} */ ;
        /** @type {__VLS_StyleScopedClasses['gap-0.5']} */ ;
        /** @type {__VLS_StyleScopedClasses['px-1']} */ ;
        const __VLS_5 = __VLS_tryAsConstant((24));
        for (const [i] of __VLS_vFor(__VLS_nonNull(__VLS_5))) {
            __VLS_asFunctionalElement1(__VLS_intrinsics.span)({
                key: (i),
                ...{ class: (__VLS_unwrap(cn, {})('w-0.5 rounded-full', __VLS_unwrap(waveColor, {}))) },
                ...{ style: ({
                        height: `${6 + Math.abs(Math.sin(i * 1.7)) * 10}px`,
                        animation: `pulse 900ms ease-in-out ${i * 60}ms infinite alternate`,
                    }) },
            });
            // @ts-ignore
            [cn, cn, cn, platColor, platColor, voice, voice, voice, platName, playing, playing, playing, Pause, Play, waveColor,];
        }
    }
    // @ts-ignore
    [];
    return {};
};
void [__VLS_template];
const __VLS_export = (await import('vue')).defineComponent({
    __typeProps: {},
});
export default {};
