<script setup lang="ts">
import { computed } from "vue";
import { Activity, CircleAlert } from "lucide-vue-next";
import { useAppStore } from "@/stores/app";
import Badge from "@/components/ui/Badge.vue";
import Progress from "@/components/ui/Progress.vue";

/** L2 骨架层 · AppStatusBar
 * 32px 常驻；项目名 · 平台徽标 · 训练中(spinner+ETA) · 许可证提示
 * 全部数据来自真实检测（无 mock） */
const store = useAppStore();

/** 内存占用描述（真实） */
const memText = computed(() => {
  if (!store.memTotalMb) return null;
  const usedGb = (store.memUsedMb / 1024).toFixed(1);
  const totalGb = (store.memTotalMb / 1024).toFixed(1);
  return `内存 ${usedGb}/${totalGb}GB`;
});

/** CPU 占用（真实） */
const cpuText = computed(() => (store.hardwareReady ? `CPU ${store.cpuUsage.toFixed(0)}%` : null));

/** 许可证提示：当前平台为 Breeze（非商用）时警示 */
const licenseWarning = computed(() => store.platformMeta?.licenseNote === "non-commercial");
</script>

<template>
  <footer
    class="z-(--z-fixed-col) flex h-8 shrink-0 items-center gap-2.5 overflow-hidden whitespace-nowrap border-t border-border bg-window px-3 text-2xs text-muted-foreground"
  >
    <span class="shrink-0 font-medium text-foreground">{{ store.projectName }}</span>

    <span class="h-3 w-px shrink-0 bg-border-strong" aria-hidden="true" />

    <Badge v-if="store.platformMeta" variant="secondary" class="shrink-0 gap-1">
      <span class="size-1.5 rounded-full" :class="`bg-plat-${store.currentPlatform}`" />
      {{ store.platformMeta.name }}
    </Badge>

    <!-- 训练中常驻（spinner + ETA） -->
    <template v-if="store.training.active">
      <span class="h-3 w-px shrink-0 bg-border-strong" aria-hidden="true" />
      <div class="flex shrink-0 items-center gap-1.5 text-primary">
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

    <!-- 真实资源占用（桌面端展示；窄屏隐藏以免拥挤） -->
    <span v-if="cpuText" class="tnum max-sm:hidden">{{ cpuText }}</span>
    <span v-if="memText" class="tnum max-sm:hidden">{{ memText }}</span>

    <!-- 许可证链提示（Breeze 项目琥珀警示） -->
    <span
      v-if="licenseWarning"
      class="inline-flex shrink-0 items-center gap-1 font-medium text-warning max-sm:hidden"
    >
      <CircleAlert class="size-3" />
      BreezeTTS-2 权重仅限研究与非商业用途
    </span>

    <span class="h-3 w-px shrink-0 bg-border-strong max-sm:hidden" aria-hidden="true" />

    <span class="shrink-0 text-faint-foreground max-sm:hidden">MultiTTS Studio · v0.1.0</span>
  </footer>
</template>
