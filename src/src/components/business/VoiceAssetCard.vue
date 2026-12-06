<script setup lang="ts">
import { computed, ref, onBeforeUnmount } from "vue";
import { Play, Pause } from "lucide-vue-next";
import type { Platform } from "@/stores/app";
import type { VoiceAsset } from "@/api";
import { formatLocalDate } from "@/api";
import { convertFileSrc, isPlayable } from "@/api/audio";
import { cn } from "@/lib/utils";

/** L3 业务层 · VoiceAssetCard
 * 音色资产卡：头像/名称/平台徽标/试听
 * 试听为**真实音频播放**：播放音色自带的参考音频；
 * 无参考音频（如纯文字设计音色）时按钮禁用并说明原因，不假装可播。 */
const props = defineProps<{
  voice: VoiceAsset;
}>();

const platName = computed(
  () =>
    ({
      offline: "离线包",
      gsv: "GSV",
      index: "Index",
      dots: "Dots",
      breeze: "Breeze",
      asr: "ASR",
    })[props.voice.platform as Platform] ?? props.voice.platform,
);

const platColor = computed(
  () =>
    ({
      offline: "text-plat-offline border-plat-offline/40",
      gsv: "text-plat-gsv border-plat-gsv/40",
      index: "text-plat-index border-plat-index/40",
      dots: "text-plat-dots border-plat-dots/40",
      breeze: "text-plat-breeze border-plat-breeze/40",
      asr: "text-plat-asr border-plat-asr/40",
    })[props.voice.platform as Platform] ?? "text-muted-foreground border-border",
);

/** 声波柱底色：按音色所属平台取色 */
const waveColor = computed(
  () =>
    ({
      offline: "bg-plat-offline/60",
      gsv: "bg-plat-gsv/60",
      index: "bg-plat-index/60",
      dots: "bg-plat-dots/60",
      breeze: "bg-plat-breeze/60",
      asr: "bg-plat-asr/60",
    })[props.voice.platform as Platform] ?? "bg-primary/60",
);

// ── 真实音频播放（替代原先的 TODO 占位）──
const audio = ref<HTMLAudioElement | null>(null);
const playing = ref(false);
const playError = ref<string | null>(null);

/** 是否有可播放的参考音频 */
const hasAudio = computed(() => isPlayable(props.voice.ref_audio));

/** 头像：短字符串（emoji/字母）直接渲染，否则视为图片路径 */
const avatarIsImage = computed(() => {
  const a = props.voice.avatar;
  return !!a && a.length > 4;
});
const avatarSrc = computed(() => (props.voice.avatar ? convertFileSrc(props.voice.avatar) : ""));
const avatarText = computed(() =>
  props.voice.avatar && props.voice.avatar.length <= 4
    ? props.voice.avatar
    : props.voice.name.slice(0, 1),
);

async function togglePlay() {
  if (!hasAudio.value) return;
  playError.value = null;

  if (!audio.value) {
    const el = new Audio(convertFileSrc(props.voice.ref_audio as string));
    el.addEventListener("ended", () => (playing.value = false));
    el.addEventListener("error", () => {
      playing.value = false;
      playError.value = "参考音频无法读取（文件可能已移动或删除）";
    });
    audio.value = el;
  }

  try {
    if (playing.value) {
      audio.value.pause();
      playing.value = false;
    } else {
      await audio.value.play();
      playing.value = true;
    }
  } catch {
    playing.value = false;
    playError.value = "播放失败（音频格式不受支持或文件不可访问）";
  }
}

const playTitle = computed(() => {
  if (!hasAudio.value) return "该音色没有可播放的参考音频";
  return playing.value ? "暂停" : "试听参考音频";
});

/** 创建日期（后端存 UTC，此处换算为本地时区展示） */
const createdText = computed(() => formatLocalDate(props.voice.created_at));

onBeforeUnmount(() => {
  audio.value?.pause();
});
</script>

<template>
  <div
    class="group flex flex-col gap-2 rounded-[var(--radius-card)] border border-border bg-card p-3 transi-feedback hover:border-primary"
  >
    <!-- 头像 + 名称 + 平台徽标 -->
    <div class="flex items-center gap-2.5">
      <div
        :class="
          cn(
            'flex size-9 shrink-0 items-center justify-center overflow-hidden rounded-full border bg-card text-sm font-semibold',
            platColor,
          )
        "
      >
        <img v-if="avatarIsImage" :src="avatarSrc" alt="" class="size-full object-cover" />
        <template v-else>{{ avatarText }}</template>
      </div>
      <div class="min-w-0 flex-1">
        <div class="truncate text-sm font-medium text-foreground" :title="voice.name">
          {{ voice.name }}
        </div>
        <div class="flex items-center gap-1.5 text-2xs">
          <span :class="cn('font-medium', platColor.split(' ')[0])">{{ platName }}</span>
          <span v-if="createdText" class="h-2.5 w-px bg-border" aria-hidden="true" />
          <span v-if="createdText" class="text-faint-foreground tnum">{{ createdText }}</span>
        </div>
      </div>

      <!-- 试听：真实播放参考音频；无音频则禁用并说明 -->
      <button
        class="inline-flex size-8 shrink-0 items-center justify-center rounded-[var(--radius-control)] border border-border-strong bg-card text-muted-foreground transi-feedback hover:border-primary hover:text-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:cursor-not-allowed disabled:border-border disabled:bg-muted disabled:text-faint-foreground"
        :disabled="!hasAudio"
        :title="playTitle"
        @click="togglePlay"
      >
        <component :is="playing ? Pause : Play" class="size-3.5" />
      </button>
    </div>

    <!-- 实时波形（播放态） -->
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

    <!-- 播放错误（人话） -->
    <p v-if="playError" class="text-2xs text-destructive">{{ playError }}</p>
    <!-- 无音频说明 -->
    <p v-else-if="!hasAudio" class="text-2xs text-faint-foreground">
      该音色暂无参考音频（如纯文字设计音色），无法试听
    </p>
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
