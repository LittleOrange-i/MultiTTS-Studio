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
</script>

<template>
  <header
    data-tauri-drag-region
    class="z-(--z-fixed-col) flex h-14 shrink-0 select-none items-center gap-3 border-b border-border bg-background/80 px-4 backdrop-blur"
  >
    <!-- Traffic 灯（自绘，Tauri 窗口操作经 invoke；浏览器态降级为装饰） -->
    <div class="flex items-center gap-2" aria-hidden="true">
      <span class="group/tl inline-flex" title="最小化">
        <Minus class="size-3.5 text-muted-foreground/60 hover:text-foreground" />
      </span>
      <span class="group/tl inline-flex" title="最大化">
        <Square class="size-3 text-muted-foreground/60 hover:text-foreground" />
      </span>
      <span class="group/tl inline-flex" title="关闭">
        <X class="size-4 text-muted-foreground/60 hover:text-destructive" />
      </span>
    </div>

    <!-- 面包屑 -->
    <nav class="flex items-center gap-1.5 text-sm text-muted-foreground" aria-label="面包屑">
      <span class="font-medium text-foreground">{{ store.projectName }}</span>
      <template v-for="c in crumbs" :key="c">
        <span class="text-muted-foreground/40">/</span>
        <span>{{ c }}</span>
      </template>
    </nav>

    <div class="flex-1" />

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
