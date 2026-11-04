<script setup lang="ts">
import { computed } from "vue";
import { Play, Pause } from "lucide-vue-next";
import { useAppStore, type Platform } from "@/stores/app";
import { cn } from "@/lib/utils";

/** L3 业务层 · VoiceAssetCard（§3 业务组件清单）
 * 音色资产卡：头像/名称/平台徽标/试听按钮 */
const props = defineProps<{
  voice: { id: string; name: string; platform: Platform; quality: string };
}>();

const store = useAppStore();

const platName = computed(
  () =>
    ({
      offline: "离线包",
      gsv: "GSV",
      index: "Index",
      breeze: "Breeze",
    })[props.voice.platform],
);

const platColor = computed(
  () =>
    ({
      offline: "text-plat-offline bg-plat-offline/10",
      gsv: "text-plat-gsv bg-plat-gsv/10",
      index: "text-plat-index bg-plat-index/10",
      breeze: "text-plat-breeze bg-plat-breeze/10",
    })[props.voice.platform],
);

const playing = computed(() => playingId.value === props.voice.id);
const playingId = computed(() => store.training.active ? "" : localPlaying.value);

import { ref } from "vue";
const localPlaying = ref("");

function togglePlay() {
  localPlaying.value = localPlaying.value === props.voice.id ? "" : props.voice.id;
  // TODO: 接 aggregator_svc /tts 试听
}
</script>

<template>
  <div
    class="group flex flex-col gap-2 rounded-xl border border-border bg-card p-3 shadow-[var(--shadow-card)] transi-feedback hover:-translate-y-0.5 hover:shadow-[var(--shadow-pop)]"
  >
    <!-- 头像 + 名称 + 平台徽标 -->
    <div class="flex items-center gap-3">
      <div
        :class="
          cn(
            'flex size-10 items-center justify-center rounded-full text-sm font-semibold text-primary-foreground',
            platColor,
          )
        "
      >
        {{ voice.name.slice(0, 1) }}
      </div>
      <div class="min-w-0 flex-1">
        <div class="truncate text-sm font-medium">{{ voice.name }}</div>
        <div class="flex items-center gap-1.5 text-2xs text-muted-foreground">
          <span :class="cn('rounded px-1 py-0.5 font-medium', platColor)">{{ platName }}</span>
          <span>质量 {{ voice.quality }}</span>
        </div>
      </div>

      <!-- 试听按钮 -->
      <button
        class="inline-flex size-8 shrink-0 items-center justify-center rounded-full border border-border text-muted-foreground transi-feedback hover:bg-accent hover:text-accent-foreground"
        :title="playing ? '暂停' : '试听'"
        @click="togglePlay"
      >
        <component :is="playing ? Pause : Play" class="size-3.5" />
      </button>
    </div>

    <!-- 声波动画（播放态） -->
    <div v-if="playing" class="flex h-4 items-end gap-0.5 px-1" aria-hidden="true">
      <span
        v-for="i in 24"
        :key="i"
        class="w-0.5 rounded-full bg-plat-offline/70"
        :style="{
          height: `${6 + Math.abs(Math.sin(i * 1.7)) * 10}px`,
          animation: `pulse 900ms ease-in-out ${i * 60}ms infinite alternate`,
        }"
      />
    </div>
  </div>
</template>

<style scoped>
@keyframes pulse {
  from {
    opacity: 0.4;
    transform: scaleY(0.6);
  }
  to {
    opacity: 1;
    transform: scaleY(1);
  }
}
</style>
