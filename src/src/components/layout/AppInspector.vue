<script setup lang="ts">
import { computed } from "vue";
import { useAppStore } from "@/stores/app";

/**
 * L2 骨架层 · AppInspector（v4.1）
 *
 * 300px 右栏：`--color-sidebar` 实底 + 左侧 1px 描边 + 内距 12px（TDesign 平面分层）。
 * 内容槽位由**页面自行填充**（素材详情 / 训练监控 / 资源占用）。
 *
 * 挂载职责（v4.1 重构）：由页面在需要时直接使用本组件，骨架层不再代渲染。
 * 因此这里**不再读 `route.meta`** —— 此前 `hideInspector` 反向抑制逻辑与
 * `App.vue` 的 `meta.inspector` 判断交叉引用，职责重叠且互相矛盾
 * （详见 `router.ts` 的 `InspectorMode` 注释）。
 *
 * 仅剩一项骨架级控制：用户在设置/快捷键里折叠面板时用 `store.inspectorOpen` 统一收起。
 */
const store = useAppStore();

const visible = computed(() => store.inspectorOpen);
</script>

<template>
  <!-- 仅宽屏（≥1024px）显示；窄屏时页面内容已自适应，无需右栏 -->
  <aside
    v-if="visible"
    class="z-(--z-fixed-col) hidden w-[300px] shrink-0 flex-col gap-4 overflow-y-auto border-l border-border bg-sidebar p-3 lg:flex"
  >
    <slot />
  </aside>
</template>
