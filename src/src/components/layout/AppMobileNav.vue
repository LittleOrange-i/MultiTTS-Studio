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
  X,
  Cpu,
} from "lucide-vue-next";
import { useAppStore, PLATFORMS, type Platform } from "@/stores/app";
import { cn } from "@/lib/utils";

/**
 * L2 骨架层 · AppMobileNav（v3.0 响应式新增）
 * 移动端（<768px）抽屉导航：汉堡唤起、点击遮罩/选路由后自动收起。
 * 数据与桌面侧栏同源，保持行为一致。
 */
const store = useAppStore();
const route = useRoute();

const nav = [
  { label: "首页", icon: Home, to: "/" },
  { label: "离线包", icon: Package, to: "/wizard/offline" },
  { label: "GPT-SoVITS", icon: Target, to: "/wizard/gsv" },
  { label: "IndexTTS-2.5", icon: Zap, to: "/wizard/index" },
  { label: "BreezeTTS-2", icon: Palette, to: "/wizard/breeze" },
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

function close() {
  store.mobileNavOpen = false;
}
</script>

<template>
  <Teleport to="body">
    <Transition name="mn-fade">
      <div v-if="store.mobileNavOpen" class="fixed inset-0 z-(--z-modal) md:hidden">
        <!-- 遮罩（点击关闭） -->
        <div class="absolute inset-0 bg-black/40" @click="close" />

        <!-- 抽屉：从左滑入 -->
        <Transition name="mn-slide" appear>
          <nav
            class="absolute inset-y-0 left-0 flex w-[264px] max-w-[82vw] flex-col border-r border-border bg-sidebar shadow-[var(--shadow-pop)]"
            aria-label="移动端主导航"
          >
            <!-- 头部 -->
            <div class="flex h-12 shrink-0 items-center justify-between border-b border-border px-3">
              <span class="type-title text-sm text-foreground">导航</span>
              <button
                class="inline-flex size-7 items-center justify-center rounded-[var(--radius-control)] text-muted-foreground transi-fast hover:bg-accent hover:text-foreground active:bg-accent focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
                title="关闭"
                @click="close"
              >
                <X class="size-4" />
              </button>
            </div>

            <!-- 导航项（高度加大到 40px 以适应触控） -->
            <div class="min-h-0 flex-1 space-y-0.5 overflow-y-auto p-2">
              <router-link
                v-for="item in nav"
                :key="item.label"
                :to="item.to"
                class="flex h-10 items-center gap-3 rounded-[var(--radius-control)] border px-3 text-sm transi-feedback focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
                :class="
                  cn(
                    route.path === item.to
                      ? 'border-border bg-card font-semibold text-foreground'
                      : 'border-transparent text-muted-foreground active:bg-accent',
                  )
                "
                @click="close"
              >
                <component
                  :is="item.icon"
                  class="size-4 shrink-0"
                  :class="route.path === item.to ? 'text-primary' : 'text-faint-foreground'"
                />
                {{ item.label }}
              </router-link>
            </div>

            <!-- 底部真实状态摘要 -->
            <div class="shrink-0 space-y-1.5 border-t border-border p-3 text-2xs text-muted-foreground">
              <div class="flex items-center gap-1.5">
                <Cpu class="size-3 shrink-0 text-faint-foreground" />
                <span class="truncate" :title="store.gpuLabel">{{ store.gpuLabel }}</span>
              </div>
              <div class="tnum">{{ vramText }}</div>
              <div class="flex items-center gap-2 pt-0.5">
                <span
                  v-for="p in PLATFORMS"
                  :key="p.id"
                  class="size-2 rounded-full"
                  :class="engineDotClass(p.id)"
                />
                <span class="text-faint-foreground">
                  {{ store.engines.filter((e) => e.installed).length }}/{{ store.engines.length }} 引擎
                </span>
              </div>
            </div>
          </nav>
        </Transition>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.mn-fade-enter-active,
.mn-fade-leave-active {
  transition: opacity 200ms var(--ease-fluent);
}
.mn-fade-enter-from,
.mn-fade-leave-to {
  opacity: 0;
}
.mn-slide-enter-active {
  transition: transform 240ms var(--ease-enter);
}
.mn-slide-leave-active {
  transition: transform 180ms var(--ease-fluent);
}
.mn-slide-enter-from,
.mn-slide-leave-to {
  transform: translateX(-100%);
}
@media (prefers-reduced-motion: reduce) {
  .mn-slide-enter-active,
  .mn-slide-leave-active {
    transition: none;
  }
}
</style>
