<script setup lang="ts">
import { onMounted, computed } from "vue";
import { useRoute } from "vue-router";
import { useAppStore } from "@/stores/app";
import AppTitleBar from "@/components/layout/AppTitleBar.vue";
import AppSidebar from "@/components/layout/AppSidebar.vue";
import AppInspector from "@/components/layout/AppInspector.vue";
import AppStatusBar from "@/components/layout/AppStatusBar.vue";
import CommandPalette from "@/components/business/CommandPalette.vue";
import { useGlobalShortcuts } from "@/composables/useGlobalShortcuts";

/** App Shell（§2 三栏布局）
 * ① 标题栏 56px  ② 侧栏 232↔64  ③ 主内容  ④ 检查器 300  ⑤ 状态栏 32
 * v1.1：四层灰阶底座由各骨架组件自带（window / sidebar / background / card） */
const store = useAppStore();
useGlobalShortcuts();

/** 页面自带右栏内容时不重复挂载骨架检查器，避免出现两个 300px 面板 */
const route = useRoute();
const showShellInspector = computed(() => route.meta.ownInspector !== true);

onMounted(() => {
  document.documentElement.classList.toggle("light", store.theme === "light");
});
</script>

<template>
  <div class="flex h-full flex-col bg-background">
    <AppTitleBar />

    <div class="flex min-h-0 flex-1">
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
  </div>
</template>

<style scoped>
/* 页面切换：仅 140ms 透明度（v1.1 §5 去位移） */
.page-enter-active,
.page-leave-active {
  transition: opacity 140ms cubic-bezier(0.2, 0, 0, 1);
}
.page-enter-from,
.page-leave-to {
  opacity: 0;
}
</style>