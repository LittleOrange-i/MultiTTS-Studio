<script setup lang="ts">
import { computed } from "vue";
import { useRouter } from "vue-router";
import { useAppStore, PLATFORMS } from "@/stores/app";
import { formatBytes, formatDuration } from "@/api";
import PlatformCard from "@/components/business/PlatformCard.vue";
import VoiceAssetCard from "@/components/business/VoiceAssetCard.vue";
import Badge from "@/components/ui/Badge.vue";
import Skeleton from "@/components/ui/Skeleton.vue";
import { FolderOpen, Clock3, ChevronRight, Upload, Mic } from "lucide-vue-next";

/** §4.1 首页（平台选择）
 * v2.0：最近素材/我的音色改为**真实数据**（Rust 扫描文件系统 + 读取落盘资产）；
 * 加载中显示骨架屏，为空显示真实空状态（不再有演示数据） */
const store = useAppStore();
const router = useRouter();

function onSelect(platform: string) {
  store.selectPlatform(platform as any);
  router.push(`/wizard/${platform}`);
}

/** 最近素材：真实扫描结果，取前 6 条 */
const recentMaterials = computed(() => store.materials.slice(0, 6));
const materialLoading = computed(() => store.materialsState === "loading");
const voicesLoading = computed(() => store.voicesState === "loading");
</script>

<template>
  <!-- 背景材质由全局 .app-canvas 承载 -->
  <div class="mx-auto max-w-4xl space-y-7 p-6 max-md:p-4">
    <!-- Hero -->
    <header class="enter-stagger space-y-1" style="--stagger-i: 0">
      <h1 class="font-display text-display font-semibold text-foreground max-sm:text-[17px]">
        欢迎回来。<span class="text-gradient">今天想做什么？</span>
      </h1>
      <p class="text-xs text-muted-foreground">
        选择一个平台开始 —— 之后随时可以换，素材不会丢。
      </p>
    </header>

    <!-- 四平台卡（响应式：桌面 2 列 / 移动 1 列） -->
    <section aria-label="平台选择">
      <div class="grid gap-3 sm:grid-cols-2 max-sm:grid-cols-1">
        <div
          v-for="(p, i) in PLATFORMS"
          :key="p.id"
          class="enter-stagger"
          :style="`--stagger-i: ${i + 1}`"
        >
          <PlatformCard
            :meta="p"
            :active="store.currentPlatform === p.id"
            @select="onSelect(p.id)"
          />
        </div>
      </div>
    </section>

    <!-- 最近素材（真实） -->
    <section class="enter-stagger" aria-label="最近素材" style="--stagger-i: 5">
      <div class="mb-2.5 flex items-center gap-2">
        <FolderOpen class="size-4 text-faint-foreground" />
        <h2 class="text-sm font-semibold text-foreground">素材库</h2>
        <Badge v-if="!materialLoading" variant="secondary">{{ store.materials.length }}</Badge>
        <button
          class="ml-auto inline-flex items-center gap-0.5 text-xs text-muted-foreground transi-feedback hover:text-primary"
          @click="router.push('/materials')"
        >
          全部素材 <ChevronRight class="size-3.5" />
        </button>
      </div>

      <!-- 加载中：骨架屏（禁止全屏 loading） -->
      <div v-if="materialLoading" class="flex gap-3">
        <Skeleton v-for="i in 3" :key="i" class="h-[68px] w-56 shrink-0" />
      </div>

      <!-- 有数据 -->
      <div v-else-if="recentMaterials.length" class="-mx-1.5 overflow-x-auto px-1.5 pb-2 pt-0.5">
        <div class="flex w-max gap-3">
          <button
            v-for="m in recentMaterials"
            :key="m.id"
            class="flex w-56 shrink-0 flex-col gap-2 rounded-[var(--radius-card)] border border-border bg-card p-3 text-left transi-feedback hover:border-primary "
            @click="router.push('/materials')"
          >
            <div class="flex items-center justify-between gap-2">
              <span class="truncate text-sm font-medium text-foreground" :title="m.name">
                {{ m.name }}
              </span>
              <Clock3 class="size-3.5 shrink-0 text-faint-foreground" />
            </div>
            <div class="flex items-center justify-between text-2xs">
              <span class="text-muted-foreground tnum">
                {{ formatDuration(m.duration_sec) }} · {{ formatBytes(m.size_bytes) }}
              </span>
              <Badge :variant="m.health === 'ok' ? 'success' : 'warning'">
                {{ m.health === "ok" ? "可读取" : m.health === "long" ? "时长偏长" : "无法解析" }}
              </Badge>
            </div>
          </button>
        </div>
      </div>

      <!-- 真实空状态 -->
      <div
        v-else
        class="flex flex-col items-center gap-2.5 rounded-[var(--radius-card)] border border-dashed border-border-strong bg-card py-8"
      >
        <FolderOpen class="size-5 text-faint-foreground" />
        <p class="text-sm text-muted-foreground">素材库还是空的</p>
        <button
          class="inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-control)] bg-primary px-4 text-sm text-primary-foreground transi-feedback hover:bg-primary-hover"
          @click="router.push('/materials')"
        >
          <Upload class="size-3.5" /> 去添加素材
        </button>
      </div>
    </section>

    <!-- 我的音色（真实） -->
    <section class="enter-stagger" aria-label="我的音色" style="--stagger-i: 6">
      <div class="mb-2.5 flex items-center gap-2">
        <h2 class="text-sm font-semibold text-foreground">我的音色</h2>
        <Badge v-if="!voicesLoading" variant="secondary">{{ store.voices.length }}</Badge>
        <button
          class="ml-auto inline-flex items-center gap-0.5 text-xs text-muted-foreground transi-feedback hover:text-primary"
          @click="router.push('/voices')"
        >
          全部音色 <ChevronRight class="size-3.5" />
        </button>
      </div>

      <div v-if="voicesLoading" class="grid grid-cols-[repeat(auto-fill,minmax(220px,1fr))] gap-3">
        <Skeleton v-for="i in 2" :key="i" class="h-[76px]" />
      </div>

      <div
        v-else-if="store.voices.length"
        class="grid grid-cols-[repeat(auto-fill,minmax(220px,1fr))] gap-3 max-sm:grid-cols-1"
      >
        <VoiceAssetCard v-for="v in store.voices" :key="v.id" :voice="v" />
      </div>

      <!-- 真实空状态 -->
      <div
        v-else
        class="flex flex-col items-center gap-2.5 rounded-[var(--radius-card)] border border-dashed border-border-strong bg-card py-8"
      >
        <Mic class="size-5 text-faint-foreground" />
        <p class="text-sm text-muted-foreground">还没有音色 —— 走一次向导就能创建</p>
        <button
          class="inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-control)] border border-border-strong bg-card px-4 text-sm text-foreground transi-feedback hover:border-primary hover:text-primary"
          @click="router.push('/wizard/offline')"
        >
          开始创建
        </button>
      </div>
    </section>
  </div>
</template>
