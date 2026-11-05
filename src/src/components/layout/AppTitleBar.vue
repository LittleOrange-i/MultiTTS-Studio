<script setup lang="ts">
import { computed } from "vue";
import { useRoute } from "vue-router";
import { Minus, Square, X, Command } from "lucide-vue-next";
import { useAppStore } from "@/stores/app";

/** L2 骨架层 · AppTitleBar（v1.1 §3.1）
 * 56px 无边框自绘标题栏：窗口按钮组 + 面包屑 + ⌘K
 * 不透明实底 #EBEBEB（删除 v1.0 的 /80 + backdrop-blur） */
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

/** 窗口操作（§6 无边框窗自绘）：仅 Tauri 运行时生效，浏览器态降级为装饰 */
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
    class="z-(--z-fixed-col) flex h-14 shrink-0 select-none items-center gap-3 border-b border-border bg-window px-3"
  >
    <!-- 窗口按钮组：28×20 方按钮，贴合 Windows 原生 caption button（§3.1）
         子元素不带 data-tauri-drag-region，保证点击不被拖拽区吞掉 -->
    <div class="flex items-center gap-0.5">
      <button
        type="button"
        class="inline-flex h-5 w-7 items-center justify-center rounded-[var(--radius-chip)] text-muted-foreground transi-fast hover:bg-caption-hover hover:text-foreground active:bg-caption-hover focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
        title="最小化"
        @click="winAction('minimize')"
      >
        <Minus class="size-3" />
      </button>
      <button
        type="button"
        class="inline-flex h-5 w-7 items-center justify-center rounded-[var(--radius-chip)] text-muted-foreground transi-fast hover:bg-caption-hover hover:text-foreground active:bg-caption-hover focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
        title="最大化"
        @click="winAction('toggleMaximize')"
      >
        <Square class="size-2.5" />
      </button>
      <button
        type="button"
        class="inline-flex h-5 w-7 items-center justify-center rounded-[var(--radius-chip)] text-muted-foreground transi-fast hover:bg-caption-close hover:text-white active:bg-caption-close focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
        title="关闭"
        @click="winAction('close')"
      >
        <X class="size-3.5" />
      </button>
    </div>

    <!-- 面包屑（同时作为拖拽区） -->
    <nav
      data-tauri-drag-region
      class="flex items-center gap-1.5 text-xs"
      aria-label="面包屑"
    >
      <span class="font-semibold text-foreground">{{ store.projectName }}</span>
      <template v-for="c in crumbs" :key="c">
        <span class="text-faint-foreground">/</span>
        <span class="text-muted-foreground">{{ c }}</span>
      </template>
    </nav>

    <!-- 弹性空白区：同样声明拖拽区，避免标题栏中段无法拖窗 -->
    <div class="flex-1 self-stretch" data-tauri-drag-region />

    <!-- ⌘K 命令面板入口 -->
    <button
      class="inline-flex h-7 items-center gap-1.5 rounded-[var(--radius-control)] border border-border-strong bg-card px-2 text-xs text-muted-foreground shadow-[var(--shadow-control)] transi-feedback hover:border-border-hover hover:bg-accent-subtle hover:text-foreground active:translate-y-px active:shadow-none"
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
  </header>
</template>