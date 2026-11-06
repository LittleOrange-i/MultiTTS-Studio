<script setup lang="ts">
import { onMounted, onBeforeUnmount } from "vue";
import { useAppStore } from "@/stores/app";
import AppTitleBar from "@/components/layout/AppTitleBar.vue";
import AppSidebar from "@/components/layout/AppSidebar.vue";
import AppMobileNav from "@/components/layout/AppMobileNav.vue";
import AppStatusBar from "@/components/layout/AppStatusBar.vue";
import CommandPalette from "@/components/business/CommandPalette.vue";
import Toaster from "@/components/ui/Toaster.vue";
import { useGlobalShortcuts } from "@/composables/useGlobalShortcuts";

/** App Shell（§2 三栏布局）
 * ① 标题栏 40px（Windows caption 标准高度；窗口按钮在**右上角**，见 AppTitleBar）
 * ② 侧栏 232↔64  ③ 主内容  ④ 页面自带右栏（见 router.ts 的 InspectorMode）  ⑤ 状态栏 32
 * v2.0：三层背景材质由全局 .app-canvas 承载；启动时拉取真实硬件/引擎/素材/音色
 * v3.1：窗口装饰按操作系统差异化（Windows/Linux 控件在右，macOS 交通灯在左）
 * v4.1：主题切换统一收口到 useTheme（此前此处重复 toggle，属冗余逻辑）
 *       右栏不再由骨架层代渲染空槽位，改由页面自持（详见 router.ts 注释） */
const store = useAppStore();
/** 全局快捷键：持有注销函数，组件卸载时摘除监听（此前只挂不摘） */
const disposeShortcuts = useGlobalShortcuts();

let usageTimer: number | undefined;

onMounted(() => {
  // 首次启动加载真实数据（硬件/引擎/素材/音色）
  void store.bootstrap();
  // 资源占用低频轮询（5s；仅 CPU/内存，不重跑 GPU 探测）
  usageTimer = window.setInterval(() => void store.refreshUsage(), 5000);
});

onBeforeUnmount(() => {
  if (usageTimer) window.clearInterval(usageTimer);
  disposeShortcuts();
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

      <!-- 主内容区（路由出口，页面自身管理滚动；需要右栏的页面自行挂载 AppInspector） -->
      <main class="min-w-0 flex-1 overflow-y-auto">
        <router-view v-slot="{ Component }">
          <Transition name="page" mode="out-in">
            <component :is="Component" />
          </Transition>
        </router-view>
      </main>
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