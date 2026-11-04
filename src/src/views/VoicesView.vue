<script setup lang="ts">
import { useAppStore } from "@/stores/app";
import VoiceAssetCard from "@/components/business/VoiceAssetCard.vue";
import Badge from "@/components/ui/Badge.vue";
import { Plus } from "lucide-vue-next";

/** §4.4 音色库：卡墙 grid auto-fill 220px */
const store = useAppStore();
</script>

<template>
  <div class="mx-auto max-w-4xl space-y-4 p-6">
    <header class="flex items-center justify-between">
      <div>
        <h1 class="text-xl font-semibold">音色库</h1>
        <p class="text-xs text-muted-foreground">所有平台的音色资产</p>
      </div>
      <Badge variant="secondary">共 {{ store.myVoices.length }} 个</Badge>
    </header>

    <div class="grid gap-3 grid-cols-[repeat(auto-fill,minmax(220px,1fr))]">
      <VoiceAssetCard v-for="v in store.myVoices" :key="v.id" :voice="v" />

      <!-- 新建卡（虚线占位） -->
      <button
        class="flex min-h-[84px] flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed border-border text-muted-foreground transi-feedback hover:border-primary/50 hover:text-primary"
        @click="$router.push('/')"
      >
        <Plus class="size-5" />
        <span class="text-xs">新建音色</span>
      </button>
    </div>
  </div>
</template>
