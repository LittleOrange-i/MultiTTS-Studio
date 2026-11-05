<script setup lang="ts">
import { computed } from "vue";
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
  HardDrive,
  PanelLeftClose,
  PanelLeft,
} from "lucide-vue-next";
import { useAppStore, PLATFORMS, type Platform } from "@/stores/app";
import Tooltip from "@/components/ui/Tooltip.vue";
import { cn } from "@/lib/utils";

/**
 * L2 骨架层 · AppSidebar（v4.0 · TDesign 对齐 + 修复选中底色缺陷）
 *
 * 关键修复：导航项此前被 Tooltip 的 `<span class="relative inline-flex">` 包裹，
 * 导致 `<a>` 宽度坍缩为**内容宽度**（实测 70–87px，容器 231px），
 * 选中底色因此只包住文字而没有铺满整行。
 * 现改为：Tooltip 的包装 span 显式 `block w-full`，`<a>` 用 `flex w-full` 占满，
 * 使选中态底色完整铺满菜单行。
 *
 * TDesign 规格：侧栏宽 232 ↔ 收起 64px；菜单项高 36px；圆角 3px；
 * 激活项 = primary-light 底色 + primary 文字（不使用多个饱和色区分一级导航）。
 */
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
  return route.path === item.to;
}

/** 引擎状态点：真实安装状态（未安装=实色灰） */
function engineDotClass(id: Platform) {
  const e = store.engineOf(id);
  if (!e || !e.installed) return "bg-border-strong";
  return e.running ? platIcon[id] : "bg-border-strong";
}

const vramText = computed(() => {
  if (store.hardwareState === "loading") return "显存检测中…";
  if (store.vramTotalGb === null) return "显存未检测到";
  return `${store.vramIsShared ? "共享内存" : "显存"} ${store.vramTotalGb}GB`;
});

const diskText = computed(() => {
  const gb = store.hardware.disk_available_gb;
  if (gb === null || gb === undefined) return null;
  return `磁盘可用 ${gb.toFixed(0)}GB`;
});

const engineSummary = computed(() => {
  if (store.enginesState === "loading") return "引擎检测中…";
  if (!store.engines.length) return "引擎未检测到";
  const installed = store.engines.filter((e) => e.installed).length;
  return installed === 0 ? "引擎均未安装" : `${installed}/${store.engines.length} 引擎已安装`;
});
</script>

<template>
  <aside
    class="z-(--z-fixed-col) flex h-full shrink-0 flex-col border-r border-border bg-sidebar transition-[width] duration-200 ease-out max-md:hidden"
    :class="store.sidebarCollapsed ? 'w-16' : 'w-[232px]'"
  >
    <!-- 折叠开关 -->
    <div class="flex h-10 shrink-0 items-center px-2">
      <button
        class="inline-flex size-7 items-center justify-center rounded-[var(--radius-control)] text-muted-foreground transi-fast hover:bg-accent hover:text-foreground active:bg-border focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
        :title="store.sidebarCollapsed ? '展开侧栏' : '收起侧栏'"
        @click="store.sidebarCollapsed = !store.sidebarCollapsed"
      >
        <PanelLeftClose v-if="!store.sidebarCollapsed" class="size-4" />
        <PanelLeft v-else class="size-4" />
      </button>
    </div>

    <!-- 导航（TDesign：菜单项高 36px、圆角 3px、激活项 primary-light 底） -->
    <!-- overflow-x-hidden：仅声明 overflow-y-auto 时 overflow-x 会被计算为 auto，
         导致导航项右侧的 Tooltip 气泡撑出横向可滚动区域、在侧栏底部出现水平滚动条 -->
    <nav
      class="flex min-h-0 flex-1 flex-col gap-0.5 overflow-x-hidden overflow-y-auto px-2 pb-1"
      aria-label="主导航"
    >
      <!-- Tooltip 用 block 撑满（否则 <a> 坍缩为内容宽，选中底色不铺满整行） -->
      <Tooltip
        v-for="item in nav"
        :key="item.label"
        :content="item.label"
        side="right"
        block
      >
        <router-link
          :to="item.to"
          class="flex h-9 w-full items-center gap-2.5 rounded-[var(--radius-control)] px-2.5 text-sm transi-feedback focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
          :class="
            cn(
              isActive(item)
                ? 'bg-primary-soft font-medium text-primary'
                : 'text-muted-foreground hover:bg-accent hover:text-foreground active:bg-border',
              store.sidebarCollapsed && 'justify-center px-0',
            )
          "
        >
          <component
            :is="item.icon"
            class="size-4 shrink-0"
            :class="isActive(item) ? 'text-primary' : 'text-faint-foreground'"
          />
          <span v-if="!store.sidebarCollapsed" class="truncate">{{ item.label }}</span>
        </router-link>
      </Tooltip>
    </nav>

    <!-- 平台状态迷你仪表（真实数据） -->
    <div class="shrink-0 border-t border-border p-2.5">
      <div v-if="!store.sidebarCollapsed" class="space-y-1.5">
        <div class="flex items-center gap-1.5 text-2xs text-muted-foreground">
          <Cpu class="size-3 shrink-0 text-faint-foreground" />
          <span class="truncate" :title="store.gpuLabel">{{ store.gpuLabel }}</span>
        </div>
        <div class="text-2xs text-muted-foreground tnum">{{ vramText }}</div>
        <div v-if="diskText" class="flex items-center gap-1.5 text-2xs text-muted-foreground tnum">
          <HardDrive class="size-3 shrink-0 text-faint-foreground" />
          <span>{{ diskText }}</span>
        </div>
        <div class="text-2xs text-faint-foreground">{{ engineSummary }}</div>
        <div class="flex items-center gap-2 pt-1">
          <Tooltip
            v-for="p in PLATFORMS"
            :key="p.id"
            :content="`${p.name} · ${store.engineOf(p.id)?.installed ? '已安装' : '未安装'}`"
            side="right"
          >
            <span class="size-2 rounded-full transi-feedback" :class="engineDotClass(p.id)" />
          </Tooltip>
        </div>
      </div>
      <div v-else class="flex flex-col items-center gap-2">
        <Cpu class="size-3.5 text-faint-foreground" />
        <span
          v-for="p in PLATFORMS"
          :key="p.id"
          class="size-2 rounded-full"
          :class="engineDotClass(p.id)"
        />
      </div>
    </div>
  </aside>
</template>
