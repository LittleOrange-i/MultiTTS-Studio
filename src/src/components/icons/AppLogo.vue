<script setup lang="ts">
import { computed } from "vue";
import { AudioLines } from "lucide-vue-next";
import { useAppStore } from "@/stores/app";

/** L3 业务层 · AppLogo（icons 层）
 * 自绘声波 logo（§3 icons 目录：lucide 重导出 + 自绘 SVG 声波） */
const store = useAppStore();
const color = computed(() =>
  store.theme === "dark" ? "oklch(0.696 0.17 162.48)" : "oklch(0.596 0.145 163.225)",
);
</script>

<template>
  <span class="inline-flex items-center gap-2" aria-label="MultiTTS Studio">
    <svg width="20" height="20" viewBox="0 0 20 20" fill="none" aria-hidden="true">
      <rect x="1" y="7" width="2.4" height="6" rx="1.2" :fill="color" opacity="0.45" />
      <rect x="5" y="4" width="2.4" height="12" rx="1.2" :fill="color" opacity="0.7" />
      <rect x="9" y="1" width="2.4" height="18" rx="1.2" :fill="color" />
      <rect x="13" y="4" width="2.4" height="12" rx="1.2" :fill="color" opacity="0.7" />
      <rect x="17" y="7" width="2.4" height="6" rx="1.2" :fill="color" opacity="0.45" />
    </svg>
  </span>
</template>
