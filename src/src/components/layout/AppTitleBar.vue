<script setup lang="ts">
import { computed, ref, onMounted, onBeforeUnmount } from "vue";
import { useRoute } from "vue-router";
import { Minus, X, Command, Menu, Search } from "lucide-vue-next";
import { useAppStore } from "@/stores/app";
import { detectOS, type DesktopOS } from "@/composables/usePlatform";
import AppLogo from "@/components/icons/AppLogo.vue";

/**
 * L2 骨架层 · AppTitleBar（v3.1 · 平台差异化窗口装饰）
 *
 * 关键修正：窗口控件的位置随操作系统惯例不同 ——
 * - **Windows / Linux：右上角**（最小化 · 最大化 · 关闭），紧贴窗口右边缘、占满标题栏高度，
 *   是标准 caption button 形态（此前误置左上角，属 macOS 交通灯位置，不符合 Windows 规范）
 * - **macOS：左上角**（红 · 黄 · 绿 交通灯），其余内容右移让位
 *
 * 其他 Windows 语义：最大化时图标切为"还原"、悬停关闭键变红 `#C42B1C`、
 * 双击拖拽区最大化/还原、拖拽区不含交互子元素。
 */
const store = useAppStore();
const route = useRoute();

const os = ref<DesktopOS>("windows");
onMounted(() => {
  os.value = detectOS();
});

/** 窗口控件在右侧（Windows/Linux）；macOS 在左侧 */
const controlsRight = computed(() => os.value !== "macos");
const isMac = computed(() => os.value === "macos");

const crumbs = computed(() => {
  const names: Record<string, string[]> = {
    home: [],
    wizard: ["向导"],
    training: ["训练监控"],
    materials: ["素材库"],
    voices: ["音色库"],
    settings: ["设置"],
  };
  return names[route.name as string] ?? [];
});

/** 仅 Tauri 运行时具备真实窗口；浏览器态降级为装饰 */
const isTauriRuntime = "__TAURI_INTERNALS__" in window;

/** 最大化状态（决定图标为"最大化"还是"还原"） */
const isMaximized = ref(false);

let unlistenResize: (() => void) | undefined;

onMounted(async () => {
  if (!isTauriRuntime) return;
  try {
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    const win = getCurrentWindow();
    isMaximized.value = await win.isMaximized();
    // 窗口尺寸/状态变化时同步图标（拖拽边缘最大化、系统快捷键等都会触发）
    unlistenResize = await win.onResized(async () => {
      isMaximized.value = await win.isMaximized();
    });
  } catch {
    /* 权限缺失时保持默认图标，不阻断界面 */
  }
});

onBeforeUnmount(() => {
  unlistenResize?.();
});

async function winAction(action: "minimize" | "toggleMaximize" | "close") {
  if (!isTauriRuntime) return;
  try {
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    const win = getCurrentWindow();
    if (action === "minimize") await win.minimize();
    else if (action === "toggleMaximize") {
      await win.toggleMaximize();
      isMaximized.value = await win.isMaximized();
    } else await win.close();
  } catch {
    /* 权限缺失时不阻断界面交互 */
  }
}

/** 双击标题栏空白处最大化由 Tauri 内置处理（drag.js 监听 detail===2 →
 *  internal_toggle_maximize，该权限已在 core:window:default 中），
 *  故此处**不再自行绑定 dblclick** —— 否则会与内置行为叠加成双重切换。 */

/** macOS 交通灯配色 */
const MAC_COLORS = {
  close: "bg-[#ff5f57] hover:bg-[#ff5f57]/85",
  minimize: "bg-[#febc2e] hover:bg-[#febc2e]/85",
  maximize: "bg-[#28c840] hover:bg-[#28c840]/85",
} as const;
</script>

<template>
  <header
    class="z-(--z-fixed-col) flex h-10 shrink-0 select-none items-stretch border-b border-border bg-window max-md:h-12"
  >
    <!-- ══════ macOS：交通灯在左（红黄绿）══════ -->
    <div v-if="isMac" class="flex shrink-0 items-center gap-2 pl-4 pr-3">
      <button
        type="button"
        class="size-3 rounded-full transition-colors duration-150 max-md:hidden"
        :class="MAC_COLORS.close"
        title="关闭"
        @click="winAction('close')"
      />
      <button
        type="button"
        class="size-3 rounded-full transition-colors duration-150 max-md:hidden"
        :class="MAC_COLORS.minimize"
        title="最小化"
        @click="winAction('minimize')"
      />
      <button
        type="button"
        class="size-3 rounded-full transition-colors duration-150 max-md:hidden"
        :class="MAC_COLORS.maximize"
        :title="isMaximized ? '还原' : '最大化'"
        @click="winAction('toggleMaximize')"
      />
    </div>

    <!-- 移动端汉堡（触屏无窗口控件） -->
    <button
      type="button"
      class="my-1 ml-2 hidden size-8 shrink-0 items-center justify-center self-center rounded-[var(--radius-control)] text-muted-foreground transi-fast hover:bg-accent hover:text-foreground active:bg-accent focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring max-md:inline-flex"
      title="打开导航"
      @click="store.mobileNavOpen = true"
    >
      <Menu class="size-4" />
    </button>

    <!-- Logo + 项目名 + 面包屑（拖拽区；双击最大化由 Tauri 内置处理） -->
    <div
      data-tauri-drag-region
      class="flex min-w-0 flex-1 items-center gap-2.5 pl-3 max-md:pl-1"
    >
      <span class="hidden shrink-0 items-center gap-2 md:inline-flex">
        <AppLogo />
      </span>
      <nav class="flex min-w-0 items-center gap-1.5 text-xs" aria-label="面包屑">
        <span class="type-title shrink-0 truncate text-foreground max-md:hidden">
          {{ store.projectName }}
        </span>
        <template v-for="c in crumbs" :key="c">
          <span class="shrink-0 text-faint-foreground max-md:hidden">/</span>
          <span class="truncate text-muted-foreground">{{ c }}</span>
        </template>
      </nav>
    </div>

    <!-- ⌘K 入口（贴在窗口控件左侧，与 Windows 应用一致） -->
    <div class="flex shrink-0 items-center gap-2 pr-2">
      <button
        class="hidden h-7 items-center gap-1.5 rounded-[var(--radius-control)] border border-border-strong bg-card px-2 text-xs text-muted-foreground transi-feedback hover:border-primary hover:text-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring md:inline-flex"
        @click="store.cmdkOpen = true"
      >
        <Command class="size-3" />
        <kbd
          class="rounded-[var(--radius-chip)] border border-border bg-muted px-1 text-2xs text-muted-foreground"
        >
          Ctrl
        </kbd>
        <span>K</span>
      </button>
      <button
        class="hidden size-8 items-center justify-center rounded-[var(--radius-control)] border border-border-strong bg-card text-muted-foreground transi-fast hover:border-primary hover:text-primary max-md:inline-flex"
        title="搜索命令"
        @click="store.cmdkOpen = true"
      >
        <Search class="size-4" />
      </button>
    </div>

    <!-- ══════ Windows / Linux：caption 按钮在右上角 ══════
         紧贴窗口右缘、占满标题栏高度、无圆角无间距 —— 标准 Windows 形态 -->
    <div
      v-if="controlsRight"
      class="flex shrink-0 items-stretch max-md:hidden"
      role="group"
      aria-label="窗口控制"
    >
      <!-- 最小化 -->
      <button
        type="button"
        class="flex w-[46px] items-center justify-center text-muted-foreground transi-fast hover:bg-caption-hover hover:text-foreground active:bg-border focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring"
        title="最小化"
        @click="winAction('minimize')"
      >
        <Minus class="size-3.5" stroke-width="1.4" />
      </button>

      <!-- 最大化 / 还原（图标随状态切换，Windows 语义） -->
      <button
        type="button"
        class="flex w-[46px] items-center justify-center text-muted-foreground transi-fast hover:bg-caption-hover hover:text-foreground active:bg-border focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring"
        :title="isMaximized ? '向下还原' : '最大化'"
        @click="winAction('toggleMaximize')"
      >
        <!-- 还原态：两个错位方框（Windows 特有形制） -->
        <svg
          v-if="isMaximized"
          width="10"
          height="10"
          viewBox="0 0 10 10"
          fill="none"
          aria-hidden="true"
        >
          <path d="M2.5 2.5V1.6a1 1 0 0 1 1-1h4.8a1 1 0 0 1 1 1v4.8a1 1 0 0 1-1 1h-.9" stroke="currentColor" />
          <rect x="1" y="2.9" width="6.1" height="6.1" rx="1" stroke="currentColor" />
        </svg>
        <!-- 最大化态：单个方框 -->
        <svg v-else width="10" height="10" viewBox="0 0 10 10" fill="none" aria-hidden="true">
          <rect x="0.7" y="0.7" width="8.6" height="8.6" rx="1.2" stroke="currentColor" />
        </svg>
      </button>

      <!-- 关闭（悬停变红，Windows 标准 #C42B1C） -->
      <button
        type="button"
        class="flex w-[46px] items-center justify-center text-muted-foreground transi-fast hover:bg-caption-close hover:text-white active:bg-caption-close active:brightness-90 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring"
        title="关闭"
        @click="winAction('close')"
      >
        <X class="size-4" stroke-width="1.4" />
      </button>
    </div>
  </header>
</template>
