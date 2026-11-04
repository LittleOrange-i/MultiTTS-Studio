<script setup lang="ts">
import { useRoute, useRouter } from "vue-router";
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

/** L2 骨架层 · AppSidebar（§2 ②）
 * 232px 可折叠→64px（只显图标+tooltip）；
 * 底部平台状态迷你仪表（GPU/显存/磁盘） */
const store = useAppStore();
const route = useRoute();
const router = useRouter();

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
    class="z-(--z-fixed-col) flex shrink-0 flex-col border-r border-border bg-background transi-feedback"
    :class="store.sidebarCollapsed ? 'w-16' : 'w-[232px]'"
  >
    <!-- 折叠开关 -->
    <div class="flex h-10 items-center px-2">
      <button
        class="inline-flex size-7 items-center justify-center rounded-md text-muted-foreground transi-feedback hover:bg-accent hover:text-accent-foreground"
        :title="store.sidebarCollapsed ? '展开侧栏' : '收起侧栏'"
        @click="store.sidebarCollapsed = !store.sidebarCollapsed"
      >
        <PanelLeftClose v-if="!store.sidebarCollapsed" class="size-4" />
        <PanelLeft v-else class="size-4" />
      </button>
    </div>

    <!-- 导航 -->
    <nav class="flex-1 space-y-0.5 px-2" aria-label="主导航">
      <template v-for="item in nav" :key="item.label">
        <Tooltip :content="item.label" side="right" :class="'w-full'">
          <router-link
            :to="item.to"
            class="flex h-8 items-center gap-2.5 rounded-md px-2 text-sm text-muted-foreground transi-feedback hover:bg-accent hover:text-accent-foreground"
            :class="
              cn(
                isActive(item) &&
                  'bg-accent/60 font-medium text-accent-foreground hover:bg-accent',
                store.sidebarCollapsed && 'justify-center px-0',
              )
            "
          >
            <component :is="item.icon" class="size-4 shrink-0" />
            <span v-if="!store.sidebarCollapsed">{{ item.label }}</span>
          </router-link>
        </Tooltip>
      </template>
    </nav>

    <!-- 平台状态迷你仪表（§2 底部） -->
    <div class="border-t border-border p-2">
      <div v-if="!store.sidebarCollapsed" class="space-y-1.5">
        <div class="flex items-center gap-1.5 text-2xs text-muted-foreground">
          <Cpu class="size-3" />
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
            <span
              class="size-2 rounded-full transi-feedback"
              :class="
                cn(
                  platIcon[p.id],
                  store.engineStatus[p.id] === 'not-installed' && 'opacity-25',
                )
              "
            />
          </Tooltip>
        </div>
      </div>
      <div v-else class="flex flex-col items-center gap-2">
        <Cpu class="size-3.5 text-muted-foreground" />
        <span
          v-for="p in PLATFORMS"
          :key="p.id"
          class="size-2 rounded-full"
          :class="cn(platIcon[p.id], store.engineStatus[p.id] === 'not-installed' && 'opacity-25')"
        />
      </div>
    </div>
  </aside>
</template>
