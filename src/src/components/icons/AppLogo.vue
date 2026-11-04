<script setup lang="ts">
/**
 * L3 业务层 · AppLogo（icons 层）
 * 自绘声波 logo（§3 icons 目录：lucide 重导出 + 自绘 SVG 声波）
 * v1.1：颜色取自平台主色语义（深翡翠），不再裸写 oklch
 */
const color = "var(--color-primary)";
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