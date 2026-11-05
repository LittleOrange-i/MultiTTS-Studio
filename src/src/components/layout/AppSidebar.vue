<script setup lang="ts">
import { useRoute } from "vue-router";
import {
  Home,
  Package,
  Target,
  Zap,
  Palette,
  FolderOpen,
  AudioLines,
  Settings,
  Cpu,
  PanelLeftClose,
  PanelLeft,
} from "lucide-vue-next";
import { useAppStore, PLATFORMS, type Platform } from "@/stores/app";
import Tooltip from "@/components/ui/Tooltip.vue";
import { cn } from "@/lib/utils";

/** L2 骨架层 · AppSidebar（v1.1 §3.2）
 * 232px 可折叠→64px；#F0F0F0 实底
 * 选中态：白底 + 1px 描边 + 左侧 3px 主色指示条 + 600 字重
 * 底部平台状态迷你仪表（GPU/显存/磁盘） */
const store = useAppStore();
const route = useRoute();

const nav = [
  { label: "首页", icon: Home, to: "/" },
  { label: "离线包", icon: Package, to: "/wizard/offline", platform: "offline" },
  { label: "GSV", icon: Target, to: "/wizard/gsv", platform: "gsv" },
  { label: "Index", icon: Zap, to: "/wizard/index", platform: "index" },
  { label: "Breeze", icon: Palette, to: "/wizard/breeze", platform: "breeze" },
  { label: "素材库", icon: FolderOpen, to: "/materials" },
  { label: "音色库", icon: AudioLines, to: "/voices" },
  { label: "设置", icon: Settings, to: "/settings" },
];

const platIcon: Record<Platform, string> = {
  offline: "bg-plat-offline",
  gsv: "bg-plat-gsv",
  index: "bg-plat-index",
  breeze: "bg-plat-breeze",
};

function isActive(item: (typeof nav)[number]) {
  if (item.platform) return route.path === item.to;
  return route.path === item.to;
}
</script>

<template>
  <aside
    class="z-(--z-fixed-col) flex shrink-0 flex-col border-r border-border bg-sidebar transition-[width] duration-200 ease-out"
    :class="store.sidebarCollapsed ? 'w-16' : 'w-[232px]'"
  >
    <!-- 折叠开关 -->
    <div class="flex h-10 items-center px-2">
      <button
        class="inline-flex size-7 items-center justify-center rounded-[var(--radius-control)] text-muted-foreground transi-fast hover:bg-accent hover:text-foreground active:bg-accent"
        :title="store.sidebarCollapsed ? '展开侧栏' : '收起侧栏'"
        @click="store.sidebarCollapsed = !store.sidebarCollapsed"
      >
        <PanelLeftClose v-if="!store.sidebarCollapsed" class="size-4" />
        <PanelLeft v-else class="size-4" />
      </button>
    </div>

    <!-- 导航（项高 32px / 6px 圆角，v1.1 §3.2） -->
    <nav class="flex-1 space-y-0.5 px-2" aria-label="主导航">
      <template v-for="item in nav" :key="item.label">
        <Tooltip :content="item.label" side="right" :class="'w-full'">
          <router-link
            :to="item.to"
            class="relative flex h-8 items-center gap-2.5 rounded-[var(--radius-control)] border px-2 text-sm transi-feedback focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
            :class="
              cn(
                isActive(item)
                  ? 'border-border bg-card font-semibold text-foreground shadow-[var(--shadow-card)]'
                  : 'border-transparent text-muted-foreground hover:bg-accent hover:text-foreground active:bg-accent-subtle',
                store.sidebarCollapsed && 'justify-center px-0',
              )
            "
          >
            <!-- 选中态左侧 3px 主色指示条：scaleY 弹性出现（0.2→1），非淡入 -->
            <Transition name="indicator">
              <span
                v-if="isActive(item)"
                class="absolute left-0 top-1/2 h-4 w-[3px] rounded-r-[2px] bg-primary"
                style="transform: translateY(-50%)"
                aria-hidden="true"
              />
            </Transition>
            <component
              :is="item.icon"
              class="size-4 shrink-0"
              :class="isActive(item) ? 'text-primary' : 'text-faint-foreground'"
            />
            <span v-if="!store.sidebarCollapsed">{{ item.label }}</span>
          </router-link>
        </Tooltip>
      </template>
    </nav>

    <!-- 平台状态迷你仪表（§2 底部） -->
    <div class="border-t border-border p-2.5">
      <div v-if="!store.sidebarCollapsed" class="space-y-1.5">
        <div class="flex items-center gap-1.5 text-2xs text-muted-foreground">
          <Cpu class="size-3 shrink-0 text-faint-foreground" />
          <span class="truncate">{{ store.gpuName }}</span>
        </div>
        <div class="flex items-center gap-1.5 text-2xs text-muted-foreground tnum">
          <span>显存 {{ store.vramUsed }}/{{ store.vramTotal }}GB</span>
        </div>
        <div class="flex items-center gap-2 pt-1">
          <Tooltip
            v-for="p in PLATFORMS"
            :key="p.id"
            :content="`${p.name} · ${store.engineStatus[p.id] === 'ready' ? '就绪' : store.engineStatus[p.id] === 'running' ? '运行中' : '未安装'}`"
            side="right"
          >
            <!-- 未安装：实色灰，不用 25% 透明度（v1.1 §3.2） -->
            <span
              class="size-2 rounded-full transi-feedback"
              :class="
                cn(
                  store.engineStatus[p.id] === 'not-installed'
                    ? 'bg-border-strong'
                    : platIcon[p.id],
                )
              "
            />
          </Tooltip>
        </div>
      </div>
      <div v-else class="flex flex-col items-center gap-2">
        <Cpu class="size-3.5 text-faint-foreground" />
        <span
          v-for="p in PLATFORMS"
          :key="p.id"
          class="size-2 rounded-full"
          :class="
            cn(
              store.engineStatus[p.id] === 'not-installed' ? 'bg-border-strong' : platIcon[p.id],
            )
          "
        />
      </div>
    </div>
  </aside>
</template>

<style scoped>
/* 选中指示条：scaleY 0.2→1 纵向展开（v1.2 微交互），160ms 减速曲线 */
.indicator-enter-active {
  transition: transform 160ms cubic-bezier(0.16, 1, 0.3, 1);
}
.indicator-leave-active {
  transition: transform 100ms cubic-bezier(0.2, 0, 0, 1);
}
.indicator-enter-from {
  transform: translateY(-50%) scaleY(0.2);
  opacity: 0;
}
.indicator-leave-to {
  transform: translateY(-50%) scaleY(0.2);
  opacity: 0;
}
</style>