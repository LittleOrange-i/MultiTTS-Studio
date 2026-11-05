<script setup lang="ts">
import { computed } from "vue";
import { useRouter } from "vue-router";
import { useAppStore, PLATFORMS } from "@/stores/app";
import VoiceAssetCard from "@/components/business/VoiceAssetCard.vue";
import Badge from "@/components/ui/Badge.vue";
import Skeleton from "@/components/ui/Skeleton.vue";
import { Plus, Mic } from "lucide-vue-next";

/** §4.4 音色库（v2.0）
 * 数据来源：Rust 读取落盘的 voices.json（真实资产）。
 * 为空时显示真实空状态并提供创建入口。 */
const store = useAppStore();
const router = useRouter();

const loading = computed(() => store.voicesState === "loading");

/** 按平台分组的真实统计 */
const byPlatform = computed(() =>
  PLATFORMS.map((p) => ({
    ...p,
    count: store.voices.filter((v) => v.platform === p.id).length,
  })).filter((p) => p.count > 0),
);
</script>

<template>
  <div class="mx-auto max-w-4xl space-y-4 p-6 max-md:p-4">
    <header class="enter-stagger flex items-start justify-between gap-4" style="--stagger-i: 0">
      <div class="space-y-1">
        <h1 class="font-display text-display font-semibold text-foreground">音色库</h1>
        <p class="text-xs text-muted-foreground">所有平台的音色资产（本地落盘）</p>
      </div>
      <div class="flex items-center gap-2">
        <Badge v-if="!loading" variant="secondary">共 {{ store.voices.length }} 个</Badge>
        <button
          class="inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-control)] border border-border-strong bg-card px-4 text-sm text-foreground transi-feedback hover:border-primary hover:text-primary"
          @click="router.push('/wizard/offline')"
        >
          <Plus class="size-3.5" /> 新建
        </button>
      </div>
    </header>

    <!-- 平台分布（真实统计；无资产时不显示） -->
    <div v-if="byPlatform.length" class="flex flex-wrap items-center gap-2">
      <Badge v-for="p in byPlatform" :key="p.id" variant="secondary" class="gap-1">
        <span class="size-1.5 rounded-full" :class="`bg-plat-${p.id}`" />
        {{ p.name }} {{ p.count }}
      </Badge>
    </div>

    <!-- 加载中 -->
    <div v-if="loading" class="grid grid-cols-[repeat(auto-fill,minmax(220px,1fr))] gap-3">
      <Skeleton v-for="i in 4" :key="i" class="h-[76px]" />
    </div>

    <!-- 真实数据 -->
    <div
      v-else-if="store.voices.length"
      class="enter-stagger grid grid-cols-[repeat(auto-fill,minmax(220px,1fr))] gap-3 max-sm:grid-cols-1"
      style="--stagger-i: 1"
    >
      <VoiceAssetCard v-for="v in store.voices" :key="v.id" :voice="v" />

      <!-- 新建卡 -->
      <button
        class="flex min-h-[80px] flex-col items-center justify-center gap-1.5 rounded-[var(--radius-card)] border-[1.5px] border-dashed border-border-strong bg-transparent text-muted-foreground transi-feedback hover:border-primary hover:bg-primary-soft hover:text-primary focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
        @click="router.push('/wizard/offline')"
      >
        <Plus class="size-4" />
        <span class="text-xs">新建音色</span>
      </button>
    </div>

    <!-- 真实空状态 -->
    <div
      v-else
      class="enter-stagger flex flex-col items-center gap-3 rounded-[var(--radius-card)] border border-dashed border-border-strong bg-card py-14"
      style="--stagger-i: 1"
    >
      <div
        class="flex size-11 items-center justify-center rounded-[var(--radius-menu)] border border-border bg-background"
      >
        <Mic class="size-5 text-faint-foreground" />
      </div>
      <p class="text-sm text-muted-foreground">还没有音色资产</p>
      <p class="max-w-sm text-center text-2xs text-faint-foreground">
        走一次离线语音包向导，或在音色设计平台用一段参考音频/文字描述创建音色。
      </p>
      <button
        class="inline-flex h-8 items-center gap-1.5 rounded-[var(--radius-control)] bg-primary px-4 text-sm text-primary-foreground transi-feedback hover:bg-primary-hover"
        @click="router.push('/wizard/offline')"
      >
        <Plus class="size-3.5" /> 开始创建音色
      </button>
    </div>
  </div>
</template>
