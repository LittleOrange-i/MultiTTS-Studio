<script setup lang="ts">
import { computed } from "vue";
import { useRoute } from "vue-router";
import { Minus, Square, X, Command } from "lucide-vue-next";
import { useAppStore } from "@/stores/app";
import { cn } from "@/lib/utils";

/** L2 骨架层 · AppTitleBar（§2 ①）
 * 56px 无边框自绘标题栏：Traffic 灯 + 面包屑 + ⌘K + 主题切换
 * Tauri 集成：data-tauri-drag-region 拖拽区（§6.1） */
const store = useAppStore();
const route = useRoute();

const crumbs = computed(() => {
  const names: Record<string, string[]> = {
    home: [],
    wizard: ["离线语音包向导"],
    training: ["训练监控"],
    materials: ["素材库"],
    voices: ["音色库"],
  };
  return names[route.name as string] ?? [];
});

function toggleTheme() {
  store.theme = store.theme === "dark" ? "light" : "dark";
}

/** 窗口操作（§6.1 无边框窗自绘）：仅在 Tauri 运行时生效，浏览器态自动降级为装饰 */
const isTauriRuntime = "__TAURI_INTERNALS__" in window;

async function winAction(action: "minimize" | "toggleMaximize" | "close") {
  if (!isTauriRuntime) return;
  try {
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    const win = getCurrentWindow();
    if (action === "minimize") await win.minimize();
    else if (action === "toggleMaximize") await win.toggleMaximize();
    else await win.close();
  } catch {
    /* 权限缺失时不阻断界面交互 */
  }
}
</script>

<template>
  <header
    data-tauri-drag-region
    class="z-(--z-fixed-col) flex h-14 shrink-0 select-none items-center gap-3 border-b border-border bg-background/80 px-4 backdrop-blur"
  >
    <!-- Traffic 灯（自绘，Tauri 窗口操作经 invoke；浏览器态降级为装饰）
       子元素不加 data-tauri-drag-region，保证点击事件不被拖拽区吞掉 -->
    <div class="flex items-center gap-2">
      <button type="button" class="group/tl inline-flex" title="最小化" @click="winAction('minimize')">
        <Minus class="size-3.5 text-muted-foreground/60 hover:text-foreground" />
      </button>
      <button type="button" class="group/tl inline-flex" title="最大化" @click="winAction('toggleMaximize')">
        <Square class="size-3 text-muted-foreground/60 hover:text-foreground" />
      </button>
      <button type="button" class="group/tl inline-flex" title="关闭" @click="winAction('close')">
        <X class="size-4 text-muted-foreground/60 hover:text-destructive" />
      </button>
    </div>

    <!-- 面包屑（同时作为拖拽区，双击可最大化） -->
    <nav
      data-tauri-drag-region
      class="flex items-center gap-1.5 text-sm text-muted-foreground"
      aria-label="面包屑"
    >
      <span class="font-medium text-foreground">{{ store.projectName }}</span>
      <template v-for="c in crumbs" :key="c">
        <span class="text-muted-foreground/40">/</span>
        <span>{{ c }}</span>
      </template>
    </nav>

    <!-- 弹性空白区：同样声明拖拽区，避免标题栏中段无法拖窗 -->
    <div class="flex-1 self-stretch" data-tauri-drag-region />

    <!-- ⌘K 命令面板入口 -->
    <button
      class="inline-flex h-7 items-center gap-2 rounded-md border border-border bg-card px-2.5 text-xs text-muted-foreground transi-feedback hover:bg-accent hover:text-accent-foreground"
      @click="store.cmdkOpen = true"
    >
      <Command class="size-3" />
      <span>K</span>
      <kbd class="rounded border border-border px-1 text-2xs">Ctrl</kbd>
    </button>
  </header>
</template>
