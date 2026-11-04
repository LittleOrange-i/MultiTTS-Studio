<script setup lang="ts">
import { computed } from "vue";
import { Package, Target, Zap, Palette, ArrowRight, Info } from "lucide-vue-next";
import type { PlatformMeta } from "@/stores/app";
import Badge from "@/components/ui/Badge.vue";
import Tooltip from "@/components/ui/Tooltip.vue";
import { cn } from "@/lib/utils";

/** L3 业务层 · PlatformCard（v1.1 §5.1）
 * 顶部 4px 平台色条 + 方形图标 + 一句人话 + 能力 chips + 显存建议
 * 显存为**建议值**（§7）：低于建议仅弱提示「可运行，较慢」，绝不置灰/禁用/拦截 */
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

/** 显存是否达到建议值：仅影响提示文案与颜色，不参与可用性判定 */
const vramEnough = computed(() => props.vramTotal >= props.meta.recommendVram);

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
        'group relative flex h-full w-full flex-col overflow-hidden rounded-[var(--radius-card)] border bg-card text-left shadow-[var(--shadow-card)] transi-feedback active:translate-y-px active:shadow-[var(--shadow-card)]',
        active
          ? 'border-primary ring-1 ring-primary/25'
          : 'border-border hover:border-border-card-hover hover:shadow-[var(--shadow-raised)]',
      )
    "
    @click="emit('select')"
  >
    <!-- 顶部 4px 平台色条（§2.5 降饱和平台色；选中态 100% 不透明） -->
    <span :class="cn('h-1 w-full', topBar, active ? '' : 'opacity-90')" />

    <div class="flex flex-col gap-2.5 p-3.5">
      <div class="flex items-start justify-between gap-2">
        <div class="flex items-center gap-2.5">
          <!-- 方形图标块：36px / 6px 圆角 / 白底 + 1px 描边（替代灰底方块）；
               hover 时上浮 2px（transform 微动效，无重排） -->
          <div
            class="flex size-9 shrink-0 items-center justify-center rounded-[var(--radius-control)] border border-border bg-card shadow-[var(--shadow-control)] transition-transform duration-200 ease-out group-hover:-translate-y-0.5"
          >
            <component :is="icon" class="size-[18px]" :class="iconColor" />
          </div>
          <div class="min-w-0">
            <div class="flex items-center gap-1.5">
              <span class="truncate text-[15px] font-semibold leading-[20px]">{{
                meta.name
              }}</span>
              <Badge v-if="meta.recommend">推荐</Badge>
            </div>
            <div class="truncate text-xs text-muted-foreground">{{ meta.tagline }}</div>
          </div>
        </div>
        <ArrowRight
          class="mt-1 size-3.5 shrink-0 text-faint-foreground transition-transform duration-200 ease-out group-hover:translate-x-0.5 group-hover:text-foreground"
        />
      </div>

      <!-- 能力 chips -->
      <div class="flex flex-wrap gap-1">
        <Badge v-for="c in chips" :key="c" variant="secondary">{{ c }}</Badge>
        <Badge v-if="meta.licenseNote === 'non-commercial'" variant="warning">非商用</Badge>
      </div>

      <!-- 显存建议（§7.2）：最低信息层级，中性 Info 图标，不表达"门槛" -->
      <div class="flex items-center gap-1 text-2xs">
        <Info class="size-3 shrink-0" :class="vramEnough ? 'text-faint-foreground' : 'text-warning'" />
        <Tooltip :content="`建议 ${meta.recommendVram}GB 以获得流畅体验 · 当前 ${vramTotal}GB`">
          <span :class="vramEnough ? 'text-faint-foreground' : 'font-medium text-warning'">
            建议 {{ meta.recommendVram }}GB 显存{{ vramEnough ? "" : " · 可运行，较慢" }}
          </span>
        </Tooltip>
      </div>
    </div>
  </button>
</template>