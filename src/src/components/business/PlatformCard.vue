<script setup lang="ts">
import { computed } from "vue";
import { Package, Target, Zap, Palette, ArrowRight } from "lucide-vue-next";
import type { PlatformMeta } from "@/stores/app";
import Badge from "@/components/ui/Badge.vue";
import Tooltip from "@/components/ui/Tooltip.vue";
import { cn } from "@/lib/utils";

/** L3 业务层 · PlatformCard（§4.1 首页四平台入口卡）
 * 顶部 4px 平台色条 + 图标 + 一句人话 + 能力 chips + GPU 状态灯
 * 显存不满足：显灰 + tooltip 说明，不渲染禁用按钮 */
const props = defineProps<{
  meta: PlatformMeta;
  vramTotal: number;
  active?: boolean;
}>();

const emit = defineEmits<{ (e: "select"): void }>();

const icons = {
  offline: Package,
  gsv: Target,
  index: Zap,
  breeze: Palette,
} as const;

const icon = computed(() => icons[props.meta.id]);

const vramOk = computed(() => props.vramTotal >= props.meta.requiresVram);

const topBar = computed(
  () =>
    ({
      offline: "bg-plat-offline",
      gsv: "bg-plat-gsv",
      index: "bg-plat-index",
      breeze: "bg-plat-breeze",
    })[props.meta.id],
);

const iconColor = computed(
  () =>
    ({
      offline: "text-plat-offline",
      gsv: "text-plat-gsv",
      index: "text-plat-index",
      breeze: "text-plat-breeze",
    })[props.meta.id],
);

const chips = computed(() => {
  switch (props.meta.id) {
    case "offline":
      return ["断网可用", "导入即用", "真离线"];
    case "gsv":
      return ["微调训练", "最像", "中文最强"];
    case "index":
      return ["五语种", "零样本", "情感控制"];
    case "breeze":
      return ["声音设计", "免录音", "50+语言"];
  }
});
</script>

<template>
  <button
    :class="
      cn(
        'group relative flex w-full flex-col overflow-hidden rounded-xl border border-border bg-card text-left shadow-[var(--shadow-card)] transi-feedback',
        'hover:-translate-y-0.5 hover:shadow-[var(--shadow-pop)]',
        active && 'border-primary/60 ring-1 ring-primary/30',
        !vramOk && 'opacity-50 saturate-50',
      )
    "
    @click="emit('select')"
  >
    <!-- 顶部 4px 平台色条（§4.1 严格取 --color-plat-*） -->
    <span :class="cn('h-1 w-full', topBar)" />

    <div class="flex flex-col gap-3 p-4">
      <div class="flex items-start justify-between">
        <div class="flex items-center gap-3">
          <div
            :class="
              cn('flex size-10 items-center justify-center rounded-lg bg-muted/60', iconColor)
            "
          >
            <component :is="icon" class="size-5" />
          </div>
          <div>
            <div class="flex items-center gap-2">
              <span class="text-lg font-semibold">{{ meta.name }}</span>
              <Badge v-if="meta.recommend">推荐</Badge>
            </div>
            <div class="text-xs text-muted-foreground">{{ meta.tagline }}</div>
          </div>
        </div>
        <ArrowRight
          class="size-4 text-muted-foreground/40 transi-feedback group-hover:translate-x-0.5 group-hover:text-foreground"
        />
      </div>

      <!-- 能力 chips -->
      <div class="flex flex-wrap gap-1.5">
        <Badge v-for="c in chips" :key="c" variant="secondary">{{ c }}</Badge>
        <Badge v-if="meta.licenseNote === 'non-commercial'" variant="warning">
          ⚠ 非商用
        </Badge>
      </div>

      <!-- GPU 状态灯：不满足 → 显灰 + tooltip（不渲染禁用，§4.1） -->
      <div class="flex items-center justify-between text-2xs text-muted-foreground">
        <Tooltip
          :content="
            vramOk
              ? `显存满足（需 ${meta.requiresVram}GB / 你有 ${vramTotal}GB）`
              : `需要 ${meta.requiresVram}GB 显存，当前 ${vramTotal}GB`
          "
        >
          <span class="inline-flex items-center gap-1">
            <span
              class="size-1.5 rounded-full"
              :class="vramOk ? 'bg-success' : 'bg-warning'"
            />
            {{ vramOk ? `需 ${meta.requiresVram}GB 显存` : `需 ${meta.requiresVram}GB 显存（不足）` }}
          </span>
        </Tooltip>
      </div>
    </div>
  </button>
</template>
