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
  // 向导页隐藏（§2 按路由元信息挂载）
  // 注：页面自带右栏时由骨架层 App.vue 决定不挂载，此处不感知，避免连页面自己的实例一起隐藏
  if (route.meta.hideInspector === true) return false;
  return store.inspectorOpen;
});
</script>

<template>
  <!-- 检查器：仅宽屏（≥1024px）显示；窄屏时页面内容已自适应，无需右栏 -->
  <aside
    v-if="visible"
    class="z-(--z-fixed-col) hidden w-[300px] shrink-0 flex-col gap-4 overflow-y-auto border-l border-border bg-sidebar p-3 lg:flex"
  >
    <slot />
  </aside>
</template>