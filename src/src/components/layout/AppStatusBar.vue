<script setup lang="ts">
import { computed } from "vue";
import { useRoute } from "vue-router";
import { Activity, CircleAlert } from "lucide-vue-next";
import { useAppStore } from "@/stores/app";
import Badge from "@/components/ui/Badge.vue";
import Progress from "@/components/ui/Progress.vue";

/** L2 骨架层 · AppStatusBar（§2 ⑤）
 * 32px 常驻：项目名 · 平台徽标 · 训练中(spinner+ETA) · 许可证提示（Breeze 琥珀） */
const store = useAppStore();
const route = useRoute();

const showTraining = computed(() => store.training.active);
</script>

<template>
  <footer
    class="z-(--z-fixed-col) flex h-8 shrink-0 items-center gap-3 border-t border-border bg-background px-3 text-2xs text-muted-foreground"
  >
    <span class="font-medium">{{ store.projectName }}</span>

    <Badge v-if="store.platformMeta" variant="secondary" class="gap-1">
      <span
        class="size-1.5 rounded-full"
        :class="`bg-plat-${store.currentPlatform}`"
      />
      {{ store.platformMeta.name }}
    </Badge>

    <!-- 训练中常驻（spinner + ETA） -->
    <div v-if="showTraining" class="flex items-center gap-1.5 text-primary">
      <Activity class="size-3 animate-pulse" />
      <span>{{ store.training.stage }}</span>
      <Progress
        :model-value="store.training.progress"
        class="h-1 w-24"
        :platform="store.currentPlatform ?? 'offline'"
      />
      <span v-if="store.training.eta" class="tnum">ETA {{ store.training.eta }}</span>
    </div>

    <div class="flex-1" />

    <!-- 许可证链提示（Breeze 项目琥珀警示，§8 合规走查） -->
    <span
      v-if="store.platformMeta?.licenseNote === 'non-commercial'"
      class="inline-flex items-center gap-1 text-warning"
    >
      <CircleAlert class="size-3" />
      BreezeTTS-2 权重仅限研究与非商业用途
    </span>

    <span class="text-muted-foreground/50">MultiTTS Studio · v0.1.0</span>
  </footer>
</template>
