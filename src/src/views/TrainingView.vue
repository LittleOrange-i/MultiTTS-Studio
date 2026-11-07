<script setup lang="ts">

/**
 * 组件名必须与路由 `name` 一致 —— `App.vue` 的 `<KeepAlive :include>` 按
 * **组件名**匹配，而本项目路由用懒加载（`() => import(...)`），
 * 组件名由文件名推导、打包后可能被压缩，不可靠。显式声明最稳。
 *
 * 该页在路由表里声明了 `meta.keepAlive`，故会被缓存：切走再回来**恢复现场**。
 */
defineOptions({ name: "training" });

import { computed, ref } from "vue";
import { useRouter } from "vue-router";
import { useAppStore } from "@/stores/app";
import AppInspector from "@/components/layout/AppInspector.vue";
import Button from "@/components/ui/Button.vue";
import Badge from "@/components/ui/Badge.vue";
import Progress from "@/components/ui/Progress.vue";
import Card from "@/components/ui/Card.vue";
import { LineChart, Activity, Cpu, HardDrive, PlayCircle } from "lucide-vue-next";

/** §4.3 训练监控页（v2.0）
 *
 * **诚实原则**：训练尚未实现（GSV 训练链路接入计划见 docs/开发文档-未实现功能与开发计划.md §3）。
 * 因此本页不伪造训练进度/loss 曲线，而是在无训练时展示真实前置条件
 * （引擎是否已安装），并把右栏资源占用改为**真实** CPU/内存/磁盘采样。 */
const store = useAppStore();
const router = useRouter();

/** 训练是否进行中（当前由 store 状态驱动，无训练时为 false） */
const trainingActive = computed(() => store.training.active);

/** 当前平台引擎是否已安装（真实） */
const currentEngine = computed(() =>
  store.currentPlatform ? store.engineOf(store.currentPlatform) : undefined,
);
const engineInstalled = computed(() => currentEngine.value?.installed ?? false);

/** 真实资源占用（来自 Rust 采样） */
const cpuUsage = computed(() => Math.round(store.cpuUsage));
const memPercent = computed(() => {
  if (!store.memTotalMb) return 0;
  return Math.round((store.memUsedMb / store.memTotalMb) * 100);
});
const memText = computed(() => {
  if (!store.memTotalMb) return "未检测到";
  return `${(store.memUsedMb / 1024).toFixed(1)} / ${(store.memTotalMb / 1024).toFixed(1)}GB`;
});
const diskText = computed(() => {
  const gb = store.hardware.disk_available_gb;
  if (gb === null || gb === undefined) return "未检测到";
  return `可用 ${gb.toFixed(0)}GB`;
});
const diskPercent = computed(() => {
  const { disk_available_gb: a, disk_total_gb: t } = store.hardware;
  if (a === null || !t) return null;
  return Math.round(((t - a) / t) * 100);
});

/** 训练阶段（真实：无训练时不展示任何虚假阶段） */
const stages = ref<{ name: string; progress: number; status: string; eta: string }[]>([]);
</script>

<template>
  <div class="flex h-full">
    <main class="min-w-0 flex-1 overflow-y-auto">
      <div class="mx-auto flex w-full max-w-2xl flex-1 flex-col justify-center space-y-5 p-6 max-md:p-4">
        <header class="enter-stagger space-y-1" style="--stagger-i: 0">
          <h1 class="font-display text-display font-semibold text-foreground">训练监控</h1>
          <p class="text-xs text-muted-foreground">
            {{ store.projectName }}<template v-if="store.platformMeta"> · {{ store.platformMeta.name }}</template>
          </p>
        </header>

        <!-- 有训练：展示真实阶段（当前无实现，保留结构） -->
        <template v-if="trainingActive && stages.length">
          <div
            v-for="(s, i) in stages"
            :key="s.name"
            class="enter-stagger space-y-2.5 rounded-[var(--radius-card)] border border-border bg-card p-3.5"
            :style="`--stagger-i: ${i + 1}`"
          >
            <div class="flex items-center justify-between gap-2">
              <div class="flex items-center gap-2">
                <Activity v-if="s.status === 'running'" class="size-4 animate-pulse text-primary" />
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
            <Progress :model-value="s.progress" :platform="store.currentPlatform ?? 'offline'" />
          </div>

          <Button variant="destructive" class="w-full">
            安全停止并保存
          </Button>
        </template>

        <!-- 无训练：真实前置条件说明（不伪造进度） -->
        <Card v-else class="enter-stagger space-y-3 p-5" style="--stagger-i: 1">
          <div class="flex items-center gap-2">
            <Activity class="size-4 text-faint-foreground" />
            <h2 class="text-sm font-semibold text-foreground">当前没有正在进行的训练</h2>
          </div>

          <p class="text-xs text-muted-foreground">
            训练功能（GSV 少样本微调链路）尚在开发中（计划见 docs/开发文档）。当前可先完成前置准备。
          </p>

          <!-- 真实前置条件清单 -->
          <dl class="space-y-2 border-t border-border-subtle pt-3 text-xs">
            <div class="flex items-center justify-between gap-3">
              <dt class="text-muted-foreground">推理引擎</dt>
              <dd class="flex items-center gap-2">
                <Badge :variant="engineInstalled ? 'success' : 'warning'">
                  {{ engineInstalled ? "已安装" : "未安装" }}
                </Badge>
                <span
                  v-if="currentEngine"
                  class="text-2xs text-faint-foreground"
                  :title="currentEngine.detection"
                >
                  {{ currentEngine.id }}
                </span>
              </dd>
            </div>
            <div class="flex items-center justify-between gap-3">
              <dt class="text-muted-foreground">素材就绪</dt>
              <dd>
                <Badge :variant="store.materials.length ? 'success' : 'secondary'">
                  {{ store.materials.length ? `${store.materials.length} 个素材` : "暂无素材" }}
                </Badge>
              </dd>
            </div>
          </dl>

          <div class="flex gap-2 border-t border-border-subtle pt-3">
            <Button size="sm" @click="router.push('/wizard/index')">
              <PlayCircle class="size-3.5" /> 去走制作向导
            </Button>
            <Button size="sm" variant="outline" @click="router.push('/settings')">
              查看引擎状态
            </Button>
          </div>
        </Card>
      </div>
    </main>

    <!-- 右栏：真实资源占用（替代原 mock 采样） -->
    <AppInspector>
      <section class="enter-stagger space-y-2" style="--stagger-i: 1">
        <div class="flex items-center gap-1.5 border-b border-border pb-2 text-2xs font-semibold text-muted-foreground">
          <LineChart class="size-3.5" /> 训练曲线
        </div>
        <div
          class="rounded-[var(--radius-card)] border border-border bg-surface-secondary p-3 text-2xs text-faint-foreground"
        >
          尚无训练数据 —— 训练开始后这里会显示真实 loss 曲线。
        </div>
      </section>

      <section class="enter-stagger space-y-2" style="--stagger-i: 2">
        <div class="border-b border-border pb-2 text-2xs font-semibold text-muted-foreground">
          资源占用（实时）
        </div>
        <div class="space-y-3 rounded-[var(--radius-card)] border border-border bg-surface-secondary p-3">
          <div class="space-y-1">
            <div class="flex items-center justify-between text-2xs">
              <span class="flex items-center gap-1 text-muted-foreground">
                <Cpu class="size-3" /> CPU
              </span>
              <span class="font-medium text-foreground tnum">
                {{ store.hardwareReady ? `${cpuUsage}%` : "未检测到" }}
              </span>
            </div>
            <Progress :model-value="cpuUsage" :platform="store.currentPlatform ?? 'offline'" />
          </div>

          <div class="space-y-1">
            <div class="flex items-center justify-between text-2xs">
              <span class="text-muted-foreground">内存</span>
              <span class="font-medium text-foreground tnum">{{ memText }}</span>
            </div>
            <Progress :model-value="memPercent" :platform="store.currentPlatform ?? 'offline'" />
          </div>

          <div class="space-y-1">
            <div class="flex items-center justify-between text-2xs">
              <span class="flex items-center gap-1 text-muted-foreground">
                <HardDrive class="size-3" /> 磁盘
              </span>
              <span class="font-medium text-foreground tnum">{{ diskText }}</span>
            </div>
            <Progress
              :model-value="diskPercent ?? 0"
              :platform="store.currentPlatform ?? 'offline'"
            />
          </div>
        </div>
      </section>
    </AppInspector>
  </div>
</template>
