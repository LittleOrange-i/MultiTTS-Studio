<script setup lang="ts">
import { onMounted, onBeforeUnmount, computed } from "vue";
import { useRoute } from "vue-router";
import { useAppStore } from "@/stores/app";
import AppTitleBar from "@/components/layout/AppTitleBar.vue";
import AppSidebar from "@/components/layout/AppSidebar.vue";
import AppMobileNav from "@/components/layout/AppMobileNav.vue";
import AppInspector from "@/components/layout/AppInspector.vue";
import AppStatusBar from "@/components/layout/AppStatusBar.vue";
import CommandPalette from "@/components/business/CommandPalette.vue";
import Toaster from "@/components/ui/Toaster.vue";
import { useGlobalShortcuts } from "@/composables/useGlobalShortcuts";

/** App Shell（§2 三栏布局）
 * ① 标题栏 40px（Windows caption 标准高度；窗口按钮在**右上角**，见 AppTitleBar）
 * ② 侧栏 232↔64  ③ 主内容  ④ 检查器 300  ⑤ 状态栏 32
 * v2.0：三层背景材质由全局 .app-canvas 承载；启动时拉取真实硬件/引擎/素材/音色
 * v3.1：窗口装饰按操作系统差异化（Windows/Linux 控件在右，macOS 交通灯在左） */
const store = useAppStore();
useGlobalShortcuts();

/** 骨架层右栏：仅当路由显式声明 meta.inspector 时挂载 */
const route = useRoute();
const showShellInspector = computed(() => route.meta.inspector === true);

let usageTimer: number | undefined;

onMounted(() => {
  document.documentElement.classList.toggle("light", store.theme === "light");
  // 首次启动加载真实数据（硬件/引擎/素材/音色）
  void store.bootstrap();
  // 资源占用低频轮询（5s；仅 CPU/内存，不重跑 GPU 探测）
  usageTimer = window.setInterval(() => void store.refreshUsage(), 5000);
});

onBeforeUnmount(() => {
  if (usageTimer) window.clearInterval(usageTimer);
});
</script>

<template>
  <div class="relative flex h-full flex-col">
    <!-- 三层背景材质（v3.0）：底色 + 品牌光带 + 细网格&噪点
         固定层，不参与滚动；三栏骨架以不透明实底压在其上形成层次 -->
    <div class="app-canvas" aria-hidden="true" />

    <AppTitleBar />

    <div class="relative z-(--z-content) flex min-h-0 flex-1">
      <!-- 桌面/平板侧栏（≥768px）；移动端隐藏，改用 AppMobileNav 抽屉 -->
      <AppSidebar />

      <!-- 主内容区（路由出口，页面自身管理滚动） -->
      <main class="min-w-0 flex-1 overflow-y-auto">
        <router-view v-slot="{ Component }">
          <Transition name="page" mode="out-in">
            <component :is="Component" />
          </Transition>
        </router-view>
      </main>

      <!-- 检查器：仅在宽屏（≥1024px）且路由声明时挂载，窄屏自动收起 -->
      <AppInspector v-if="showShellInspector" />
    </div>

    <AppStatusBar />

    <!-- 全局浮层：移动导航抽屉 / ⌘K（z-70） / Toast（z-60） -->
    <AppMobileNav />
    <CommandPalette />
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