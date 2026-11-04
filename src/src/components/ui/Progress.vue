<script setup lang="ts">
import { computed } from "vue";
import { cn } from "@/lib/utils";

/** L1 原子层 · Progress（训练/下载/安装进度，§4.3） */
const props = defineProps<{
  modelValue?: number; // 0-100
  class?: string;
  platform?: "offline" | "gsv" | "index" | "breeze";
}>();

const pct = computed(() => Math.min(100, Math.max(0, props.modelValue ?? 0)));
const barColor = computed(() => {
  switch (props.platform) {
    case "gsv":
      return "bg-plat-gsv";
    case "index":
      return "bg-plat-index";
    case "breeze":
      return "bg-plat-breeze";
    default:
      return "bg-plat-offline";
  }
});
</script>

<template>
  <div
    role="progressbar"
    :aria-valuenow="pct"
    aria-valuemin="0"
    aria-valuemax="100"
    :class="cn('relative h-1.5 w-full overflow-hidden rounded-full bg-muted', props.class)"
  >
    <div
      :class="cn('h-full rounded-full transi-feedback', barColor)"
      :style="{ width: `${pct}%` }"
    />
  </div>
</template>
