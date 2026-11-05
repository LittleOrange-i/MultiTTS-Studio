<script setup lang="ts">
import { computed, ref } from "vue";
import { Play, Pause } from "lucide-vue-next";
import { useAppStore, type Platform } from "@/stores/app";
import { cn } from "@/lib/utils";

/** L3 业务层 · VoiceAssetCard（v1.1 §5.4）
 * 音色资产卡：头像/名称/平台徽标/试听按钮
 * 头像改白底 + 平台色描边；试听按钮 28×28 / 6px 圆角；去上浮动画 */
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
      offline: "text-plat-offline border-plat-offline/40",
      gsv: "text-plat-gsv border-plat-gsv/40",
      index: "text-plat-index border-plat-index/40",
      breeze: "text-plat-breeze border-plat-breeze/40",
    })[props.voice.platform],
);

/** 声波柱底色：按音色所属平台取色（修正原先硬编码 plat-offline 的 bug） */
const waveColor = computed(
  () =>
    ({
      offline: "bg-plat-offline/60",
      gsv: "bg-plat-gsv/60",
      index: "bg-plat-index/60",
      breeze: "bg-plat-breeze/60",
    })[props.voice.platform],
);

const localPlaying = ref("");

const playing = computed(() => store.training.active ? "" : localPlaying.value === props.voice.id);

function togglePlay() {
  localPlaying.value = localPlaying.value === props.voice.id ? "" : props.voice.id;
  // TODO: 接 aggregator_svc /tts 试听
}
</script>

<template>
  <div
    class="group flex flex-col gap-2 rounded-[var(--radius-card)] border border-border bg-card p-3 shadow-[var(--shadow-card)] transi-feedback hover:border-border-card-hover hover:shadow-[var(--shadow-raised)]"
  >
    <!-- 头像 + 名称 + 平台徽标 -->
    <div class="flex items-center gap-2.5">
      <!-- 头像：白底 + 1px 平台色描边 + 平台色文字（替代纯色填充圆） -->
      <div
        :class="
          cn(
            'flex size-9 shrink-0 items-center justify-center rounded-full border bg-card text-sm font-semibold',
            platColor,
          )
        "
      >
        {{ voice.name.slice(0, 1) }}
      </div>
      <div class="min-w-0 flex-1">
        <div class="truncate text-sm font-medium text-foreground">{{ voice.name }}</div>
        <div class="flex items-center gap-1.5 text-2xs">
          <span :class="cn('font-medium', platColor.split(' ')[0])">{{ platName }}</span>
          <span class="h-2.5 w-px bg-border" aria-hidden="true" />
          <span class="text-faint-foreground">质量 {{ voice.quality }}</span>
        </div>
      </div>

      <!-- 试听按钮：28×28 / 6px 圆角 -->
      <button
        class="inline-flex size-7 shrink-0 items-center justify-center rounded-[var(--radius-control)] border border-border-strong bg-card text-muted-foreground shadow-[var(--shadow-control)] transi-feedback hover:border-border-hover hover:bg-accent-subtle hover:text-foreground active:translate-y-px active:shadow-none"
        :title="playing ? '暂停' : '试听'"
        @click="togglePlay"
      >
        <component :is="playing ? Pause : Play" class="size-3.5" />
      </button>
    </div>

    <!-- 声波动画（播放态，平台色 60%） -->
    <div v-if="playing" class="flex h-4 items-end gap-0.5 px-1" aria-hidden="true">
      <span
        v-for="i in 24"
        :key="i"
        :class="cn('w-0.5 rounded-full', waveColor)"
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