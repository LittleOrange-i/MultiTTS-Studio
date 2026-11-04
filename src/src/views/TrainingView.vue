<script setup lang="ts">
import { ref } from "vue";
import { useAppStore } from "@/stores/app";
import AppInspector from "@/components/layout/AppInspector.vue";
import Button from "@/components/ui/Button.vue";
import Badge from "@/components/ui/Badge.vue";
import Progress from "@/components/ui/Progress.vue";
import { Loader2, Play, ShieldCheck, LineChart } from "lucide-vue-next";

/** §4.3 训练监控页（v1.1 §5.3 + v1.2 动效）
 * 主区阶段卡片列（stagger 入场）+ 右栏 Inspector（loss 曲线描边动画 + 试听时间轴） */
const store = useAppStore();

const stages = ref([
  { name: "素材清洗", progress: 100, status: "done", eta: "" },
  { name: "VITS 微调训练", progress: 42, status: "running", eta: "约 18 分钟" },
  { name: "ONNX 导出", progress: 0, status: "pending", eta: "" },
  { name: "组包与试合成", progress: 0, status: "pending", eta: "" },
]);

/** loss 迷你图数据（ECharts 暗色主题的轻量替代：SVG polyline，接网关后换真实数据） */
const loss = [3.2, 2.7, 2.4, 2.1, 1.9, 2.0, 1.7, 1.5, 1.4, 1.3, 1.2, 1.15];
// 折线点序列 + 面积填充闭合路径（渐变面积图比裸折线更有"体量感"）
const points = loss
  .map((v, i) => `${(i / (loss.length - 1)) * 260},${44 - (v / 3.5) * 36}`)
  .join(" ");
const areaPath = `M0,44 ${points
  .split(" ")
  .map((pt) => `L${pt}`)
  .join(" ")} L260,44 Z`;

const epochs = [5, 10, 15];

/** 右栏资源占用 mock（接网关后换真实采样） */
const resources = [
  { label: "显存", value: 68, text: "8.2 / 12GB" },
  { label: "CPU", value: 42, text: "42%" },
];
</script>

<template>
  <div class="flex h-full">
    <!-- 主内容：阶段卡片列（垂直居中，消除下方空旷感） -->
    <main class="flex flex-1 flex-col overflow-y-auto">
      <div
        class="mx-auto flex w-full max-w-2xl flex-1 flex-col justify-center space-y-5 p-6"
      >
        <header class="enter-stagger space-y-1" style="--stagger-i: 0">
          <h1 class="font-display text-display font-semibold text-foreground">训练监控</h1>
          <p class="text-xs text-muted-foreground">
            {{ store.projectName }} · {{ store.platformMeta?.name }}
          </p>
        </header>

        <!-- 阶段卡：stagger 交错入场（55ms/张） -->
        <div
          v-for="(s, i) in stages"
          :key="s.name"
          class="enter-stagger space-y-2.5 rounded-[var(--radius-card)] border border-border bg-card p-3.5 shadow-[var(--shadow-card)]"
          :style="`--stagger-i: ${i + 1}`"
        >
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-2">
              <Loader2
                v-if="s.status === 'running'"
                class="size-4 animate-spin text-primary"
              />
              <ShieldCheck v-else-if="s.status === 'done'" class="size-4 text-success" />
              <span class="text-sm font-semibold text-foreground">{{ s.name }}</span>
            </div>
            <div class="flex items-center gap-2 text-2xs">
              <Badge
                :variant="s.status === 'done' ? 'success' : s.status === 'running' ? 'default' : 'secondary'"
              >
                {{ s.status === "done" ? "完成" : s.status === "running" ? "进行中" : "等待" }}
              </Badge>
              <span v-if="s.eta" class="text-muted-foreground tnum">{{ s.eta }}</span>
            </div>
          </div>
          <Progress
            :model-value="s.progress"
            :platform="store.currentPlatform ?? 'offline'"
            :status="s.status as 'running' | 'pending' | 'done'"
          />
        </div>

        <Button variant="destructive" class="enter-stagger w-full" style="--stagger-i: 5">
          安全停止并保存
        </Button>
      </div>
    </main>

    <!-- 右栏 Inspector：loss 曲线 + 试听时间轴（§4.3） -->
    <AppInspector>
      <section class="enter-stagger space-y-2" style="--stagger-i: 1">
        <div
          class="flex items-center gap-1.5 border-b border-border pb-2 text-2xs font-semibold text-muted-foreground"
        >
          <LineChart class="size-3.5" /> loss 曲线
        </div>
        <div class="rounded-[var(--radius-card)] border border-border bg-card p-3 shadow-[var(--shadow-card)]">
          <svg viewBox="0 0 260 48" class="w-full">
            <defs>
              <!-- 面积渐变：主色 18% → 0，向下消散 -->
              <linearGradient id="loss-area" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stop-color="var(--color-primary)" stop-opacity="0.18" />
                <stop offset="100%" stop-color="var(--color-primary)" stop-opacity="0" />
              </linearGradient>
            </defs>
            <!-- 网格基线 -->
            <line
              v-for="y in [20, 40]"
              :key="y"
              x1="0"
              :y1="y"
              x2="260"
              :y2="y"
              stroke="var(--color-border-subtle)"
              stroke-width="1"
            />
            <!-- 面积填充：跟随曲线描边淡入 -->
            <path :d="areaPath" fill="url(#loss-area)" class="loss-area" />
            <!-- 曲线描边入场动画：1s 内从无到有"画"出来 -->
            <polyline
              :points="points"
              fill="none"
              stroke="var(--color-primary)"
              stroke-width="1.5"
              stroke-linejoin="round"
              class="loss-line"
            />
          </svg>
          <div class="mt-1 flex justify-between text-2xs text-muted-foreground tnum">
            <span>e1</span><span>loss {{ loss[loss.length - 1].toFixed(2) }}</span>
          </div>
        </div>
      </section>

      <section class="enter-stagger space-y-2" style="--stagger-i: 2">
        <div
          class="border-b border-border pb-2 text-2xs font-semibold text-muted-foreground"
        >
          训练试听
        </div>
        <div class="space-y-1.5">
          <button
            v-for="(e, i) in epochs"
            :key="e"
            class="flex h-8 w-full items-center gap-2 rounded-[var(--radius-control)] border border-border bg-card px-2.5 text-left text-sm text-foreground transi-feedback hover:border-border-hover hover:bg-accent-subtle hover:shadow-[var(--shadow-control)] active:translate-y-px active:bg-accent active:shadow-none"
          >
            <Play class="size-3.5 text-plat-offline" />
            <span>第 {{ e }} 轮试听</span>
            <span v-if="i === epochs.length - 1" class="ml-auto">
              <Badge>最新</Badge>
            </span>
          </button>
        </div>
      </section>
      <section class="enter-stagger space-y-2" style="--stagger-i: 3">
        <div class="border-b border-border pb-2 text-2xs font-semibold text-muted-foreground">
          资源占用
        </div>
        <div
          class="space-y-2.5 rounded-[var(--radius-card)] border border-border bg-card p-3 shadow-[var(--shadow-card)]"
        >
          <div v-for="r in resources" :key="r.label" class="space-y-1">
            <div class="flex items-center justify-between text-2xs">
              <span class="text-muted-foreground">{{ r.label }}</span>
              <span class="font-medium text-foreground tnum">{{ r.text }}</span>
            </div>
            <Progress :model-value="r.value" :platform="store.currentPlatform ?? 'offline'" />
          </div>
        </div>
      </section>
    </AppInspector>
  </div>
</template>

<style scoped>
/* loss 曲线描边动画：路径总长按 400 估（polyline 无 getTotalLength，CSS 估算即可） */
.loss-line {
  stroke-dasharray: 400;
  stroke-dashoffset: 400;
  animation: draw-line 900ms cubic-bezier(0.16, 1, 0.3, 1) 200ms forwards;
}
@keyframes draw-line {
  to {
    stroke-dashoffset: 0;
  }
}
/* 面积填充跟随曲线淡入（比曲线晚 300ms，形成"先画线后铺色"层次） */
.loss-area {
  opacity: 0;
  animation: area-fade 500ms ease-out 500ms forwards;
}
@keyframes area-fade {
  to {
    opacity: 1;
  }
}
</style>