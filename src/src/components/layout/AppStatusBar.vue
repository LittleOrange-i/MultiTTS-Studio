<script setup lang="ts">
import { Activity, CircleAlert } from "lucide-vue-next";
import { useAppStore } from "@/stores/app";
import Badge from "@/components/ui/Badge.vue";
import Progress from "@/components/ui/Progress.vue";

/** L2 骨架层 · AppStatusBar（v1.1 §3.4）
 * 32px 常驻：#EBEBEB 实底 + 上描边；段间 1px 竖分隔；11px 文本
 * 项目名 · 平台徽标 · 训练中(spinner+ETA) · 许可证提示（Breeze 琥珀） */
const store = useAppStore();
</script>

<template>
  <footer
    class="z-(--z-fixed-col) flex h-8 shrink-0 items-center gap-2.5 border-t border-border bg-window px-3 text-2xs text-muted-foreground"
  >
    <span class="font-medium text-foreground">{{ store.projectName }}</span>

    <span class="h-3 w-px bg-border-strong" aria-hidden="true" />

    <Badge v-if="store.platformMeta" variant="secondary" class="gap-1">
      <span class="size-1.5 rounded-full" :class="`bg-plat-${store.currentPlatform}`" />
      {{ store.platformMeta.name }}
    </Badge>

    <!-- 训练中常驻（spinner + ETA） -->
    <template v-if="store.training.active">
      <span class="h-3 w-px bg-border-strong" aria-hidden="true" />
      <div class="flex items-center gap-1.5 text-primary">
        <Activity class="size-3 animate-pulse" />
        <span class="font-medium">{{ store.training.stage }}</span>
        <Progress
          :model-value="store.training.progress"
          class="h-1 w-24"
          :platform="store.currentPlatform ?? 'offline'"
        />
        <span v-if="store.training.eta" class="tnum">ETA {{ store.training.eta }}</span>
      </div>
    </template>

    <div class="flex-1" />

    <!-- 许可证链提示（Breeze 项目琥珀警示，§8 合规走查） -->
    <span
      v-if="store.platformMeta?.licenseNote === 'non-commercial'"
      class="inline-flex items-center gap-1 font-medium text-warning"
    >
      <CircleAlert class="size-3" />
      BreezeTTS-2 权重仅限研究与非商业用途
    </span>

    <span class="h-3 w-px bg-border-strong" aria-hidden="true" />

    <span class="text-faint-foreground">MultiTTS Studio · v0.1.0</span>
  </footer>
</template>