<script setup lang="ts">
import { useRouter } from "vue-router";
import { useAppStore, PLATFORMS } from "@/stores/app";
import PlatformCard from "@/components/business/PlatformCard.vue";
import VoiceAssetCard from "@/components/business/VoiceAssetCard.vue";
import Badge from "@/components/ui/Badge.vue";
import { FolderOpen, Clock3 } from "lucide-vue-next";

/** §4.1 首页（平台选择）：四卡 + 最近素材/我的音色横滚
 * v1.1 §5.1：容器内距 24、区块间距 24、H1 用 20px 阶梯 */
const store = useAppStore();
const router = useRouter();

function onSelect(platform: string) {
  store.selectPlatform(platform as any);
  router.push(`/wizard/${platform}`);
}
</script>

<template>
  <div class="mx-auto max-w-4xl space-y-6 p-6">
    <!-- Hero -->
    <header class="space-y-1">
      <h1 class="font-display text-display font-semibold text-foreground">欢迎回来。今天想做什么？</h1>
      <p class="text-xs text-muted-foreground">
        选择一个平台开始 —— 之后随时可以换，素材不会丢。
      </p>
    </header>

    <!-- 四平台卡（grid 自适应，§4.1） -->
    <section aria-label="平台选择">
      <div class="grid gap-3 sm:grid-cols-2">
        <PlatformCard
          v-for="p in PLATFORMS"
          :key="p.id"
          :meta="p"
          :vram-total="store.vramTotal"
          :active="store.currentPlatform === p.id"
          @select="onSelect(p.id)"
        />
      </div>
    </section>

    <!-- 最近素材 -->
    <section aria-label="最近素材">
      <div class="mb-2.5 flex items-center gap-2">
        <FolderOpen class="size-4 text-faint-foreground" />
        <h2 class="text-sm font-semibold text-foreground">最近素材</h2>
        <Badge variant="secondary">{{ store.recentMaterials.length }}</Badge>
      </div>
      <div class="flex gap-3 overflow-x-auto pb-2">
        <div
          v-for="m in store.recentMaterials"
          :key="m.id"
          class="flex w-56 shrink-0 flex-col gap-2 rounded-[var(--radius-card)] border border-border bg-card p-3 shadow-[var(--shadow-card)] transi-feedback hover:border-border-card-hover"
        >
          <div class="flex items-center justify-between gap-2">
            <span class="truncate text-sm font-medium text-foreground">{{ m.name }}</span>
            <Clock3 class="size-3.5 shrink-0 text-faint-foreground" />
          </div>
          <div class="flex items-center justify-between text-2xs">
            <span class="text-muted-foreground tnum">{{ m.duration }}</span>
            <Badge :variant="m.status === 'ready' ? 'success' : 'warning'">
              {{ m.status === "ready" ? "已就绪" : "清洗中" }}
            </Badge>
          </div>
        </div>
      </div>
    </section>

    <!-- 我的音色 -->
    <section aria-label="我的音色">
      <div class="mb-2.5 flex items-center gap-2">
        <h2 class="text-sm font-semibold text-foreground">我的音色</h2>
        <Badge variant="secondary">{{ store.myVoices.length }}</Badge>
      </div>
      <div class="grid grid-cols-[repeat(auto-fill,minmax(220px,1fr))] gap-3">
        <VoiceAssetCard v-for="v in store.myVoices" :key="v.id" :voice="v" />
      </div>
    </section>
  </div>
</template>