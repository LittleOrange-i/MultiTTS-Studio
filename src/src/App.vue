<script setup lang="ts">
import { onMounted, computed } from "vue";
import { useRoute } from "vue-router";
import { useAppStore } from "@/stores/app";
import AppTitleBar from "@/components/layout/AppTitleBar.vue";
import AppSidebar from "@/components/layout/AppSidebar.vue";
import AppInspector from "@/components/layout/AppInspector.vue";
import AppStatusBar from "@/components/layout/AppStatusBar.vue";
import CommandPalette from "@/components/business/CommandPalette.vue";
import Toaster from "@/components/ui/Toaster.vue";
import { useGlobalShortcuts } from "@/composables/useGlobalShortcuts";

/** App Shell（§2 三栏布局）
 * ① 标题栏 56px  ② 侧栏 232↔64  ③ 主内容  ④ 检查器 300  ⑤ 状态栏 32
 * v1.1：四层灰阶底座由各骨架组件自带（window / sidebar / background / card） */
const store = useAppStore();
useGlobalShortcuts();

/** 骨架层右栏：仅当路由显式声明 meta.inspector 时挂载
 * 训练/素材页自带右栏（ownInspector），首页/音色库/设置无右栏需求 ——
 * 默认不挂载，避免出现 300px 空槽竖条挤压内容区（识图审计修复） */
const route = useRoute();
const showShellInspector = computed(() => route.meta.inspector === true);

onMounted(() => {
  document.documentElement.classList.toggle("light", store.theme === "light");
});
</script>

<template>
  <div class="relative flex h-full flex-col">
    <!-- 三层背景材质（v2.0 §2）：底色 + 品牌 wash + 细噪点
         固定层，不参与滚动；三栏骨架以不透明实底压在其上形成层次 -->
    <div class="app-canvas" aria-hidden="true" />

    <AppTitleBar />

    <div class="relative z-(--z-content) flex min-h-0 flex-1">
      <AppSidebar />

      <!-- 主内容区（路由出口，页面自身管理滚动） -->
      <main class="min-w-0 flex-1 overflow-y-auto">
        <router-view v-slot="{ Component }">
          <Transition name="page" mode="out-in">
            <component :is="Component" />
          </Transition>
        </router-view>
      </main>

      <AppInspector v-if="showShellInspector">
        <slot name="inspector" />
      </AppInspector>
    </div>

    <AppStatusBar />

    <!-- 全局浮层：⌘K（z-70） -->
    <CommandPalette />

    <!-- 全局 Toast 挂载点（z-60，右下角堆叠） -->
    <Toaster />
  </div>
</template>

<style scoped>
/* 页面切换：160ms 淡入 + 6px 上移（v1.2 动效基建，ease-enter 减速曲线） */
.page-enter-active {
  transition:
    opacity 160ms cubic-bezier(0.16, 1, 0.3, 1),
    transform 160ms cubic-bezier(0.16, 1, 0.3, 1);
}
.page-leave-active {
  transition: opacity 100ms cubic-bezier(0.2, 0, 0, 1);
}
.page-enter-from {
  opacity: 0;
  transform: translateY(6px);
}
.page-leave-to {
  opacity: 0;
}
</style>