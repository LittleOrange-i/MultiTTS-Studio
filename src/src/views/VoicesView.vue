<script setup lang="ts">
import { useRouter } from "vue-router";
import { useAppStore } from "@/stores/app";
import VoiceAssetCard from "@/components/business/VoiceAssetCard.vue";
import Badge from "@/components/ui/Badge.vue";
import { Plus } from "lucide-vue-next";

/** §4.4 音色库（v1.1 §5.4）：卡墙 grid auto-fill 220px */
const store = useAppStore();
const router = useRouter();
</script>

<template>
  <div class="mx-auto max-w-4xl space-y-4 p-6">
    <header class="enter-stagger flex items-start justify-between gap-4" style="--stagger-i: 0">
      <div class="space-y-1">
        <h1 class="font-display text-display font-semibold text-foreground">音色库</h1>
        <p class="text-xs text-muted-foreground">所有平台的音色资产</p>
      </div>
      <Badge variant="secondary">共 {{ store.myVoices.length }} 个</Badge>
    </header>

    <div class="enter-stagger grid grid-cols-[repeat(auto-fill,minmax(220px,1fr))] gap-3" style="--stagger-i: 1">
      <VoiceAssetCard v-for="v in store.myVoices" :key="v.id" :voice="v" />

      <!-- 新建卡（1.5px 虚线占位，hover 转主色） -->
      <button
        class="flex min-h-[80px] flex-col items-center justify-center gap-1.5 rounded-[var(--radius-card)] border-[1.5px] border-dashed border-border-strong bg-transparent text-muted-foreground transi-feedback hover:border-primary hover:bg-primary-soft hover:text-primary"
        @click="router.push('/')"
      >
        <Plus class="size-4" />
        <span class="text-xs">新建音色</span>
      </button>
    </div>
  </div>
</template>