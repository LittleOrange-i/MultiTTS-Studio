<script setup lang="ts">
import { computed } from "vue";
import { useRoute } from "vue-router";
import { useAppStore } from "@/stores/app";

/** L2 骨架层 · AppInspector（v1.1 §3.3）
 * 300px 右栏：#F0F0F0 实底（去 /60 半透明），左侧 1px 描边，内距 12px
 * 内容槽位由各页面填充（素材详情/音色参数/训练监控/合规信息） */
const store = useAppStore();
const route = useRoute();

const visible = computed(() => {
  // 向导页隐藏（§2 v-if 按路由元信息挂载）
  const hidden = route.meta.hideInspector === true;
  return store.inspectorOpen && !hidden;
});
</script>

<template>
  <aside
    v-if="visible"
    class="z-(--z-fixed-col) flex w-[300px] shrink-0 flex-col gap-4 overflow-y-auto border-l border-border bg-sidebar p-3"
  >
    <slot />
  </aside>
</template>