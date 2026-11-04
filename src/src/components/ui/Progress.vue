<script setup lang="ts">
import { computed } from "vue";
import { cn } from "@/lib/utils";

/** L1 原子层 · Progress（v1.1 §4.1）
 * 轨道 6px + 内阴影，3px 圆角（非 rounded-full）；填充带顶部高光 */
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
    :class="
      cn(
        'relative h-1.5 w-full overflow-hidden rounded-[3px] border border-border-subtle bg-muted shadow-[inset_0_1px_2px_rgb(0_0_0/0.10)]',
        props.class,
      )
    "
  >
    <div
      :class="
        cn(
          'h-full rounded-[2px] transi-feedback shadow-[inset_0_1px_0_rgb(255_255_255/0.35)]',
          barColor,
        )
      "
      :style="{ width: `${pct}%` }"
    />
  </div>
</template>