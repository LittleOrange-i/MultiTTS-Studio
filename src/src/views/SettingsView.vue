<script setup lang="ts">
import { useAppStore, PLATFORMS } from "@/stores/app";
import { Download, HardDrive, Palette, Moon, Sun } from "lucide-vue-next";
import Card from "@/components/ui/Card.vue";
import Button from "@/components/ui/Button.vue";
import Badge from "@/components/ui/Badge.vue";
import LicenseBadge from "@/components/business/LicenseBadge.vue";
import { cn } from "@/lib/utils";

/** 设置页（v1.1 §5.6 + v1.2 动效/排版）
 * 引擎行 stagger 入场 + hover 边界反馈；主题分段控件滑块动画 */
const store = useAppStore();

const engineNames: Record<string, string> = {
  offline: "sherpa-onnx 离线引擎",
  gsv: "GPT-SoVITS",
  index: "IndexTTS-2.5",
  breeze: "BreezeTTS-2",
};

const engineSize: Record<string, string> = {
  offline: "约 300MB",
  gsv: "约 3.2GB",
  index: "约 2.8GB",
  breeze: "约 6.9GB（WSL2）",
};
</script>

<template>
  <!-- 垂直居中：设置项少时消除底部空旷感 -->
  <main class="flex flex-1 flex-col overflow-y-auto">
    <div class="mx-auto flex w-full max-w-2xl flex-1 flex-col justify-center space-y-6 p-6">
    <header class="enter-stagger space-y-1" style="--stagger-i: 0">
      <h1 class="font-display text-display font-semibold text-foreground">设置</h1>
      <p class="text-xs text-muted-foreground">引擎管理与外观偏好</p>
    </header>

    <!-- 引擎中心 -->
    <Card class="enter-stagger p-4" style="--stagger-i: 1">
      <div
        class="mb-3 flex items-center gap-2 border-b border-border pb-2.5 text-sm font-semibold text-foreground"
      >
        <HardDrive class="size-4 text-faint-foreground" /> 引擎中心
      </div>
      <div class="space-y-1.5">
        <div
          v-for="p in PLATFORMS"
          :key="p.id"
          class="group flex min-h-12 items-center gap-3 rounded-[var(--radius-control)] border border-transparent bg-card px-2.5 py-2 transi-feedback hover:border-border hover:bg-accent-subtle"
        >
          <span :class="cn('size-2.5 shrink-0 rounded-full bg-plat-' + p.id)" />
          <div class="min-w-0 flex-1">
            <div class="flex items-center gap-2 text-sm font-medium text-foreground">
              {{ engineNames[p.id] }}
              <!-- 合规统一出口：非商用用 LicenseBadge（v2.0 §6.2），其余显示可商用/许可 -->
              <LicenseBadge
                :type="
                  p.licenseNote === 'non-commercial'
                    ? 'non-commercial'
                    : p.id === 'gsv' || p.id === 'offline'
                      ? 'mit'
                      : 'bilibili'
                "
              />
            </div>
            <div class="text-2xs text-muted-foreground">
              {{ engineSize[p.id] }} · 建议 {{ p.recommendVram }}GB 显存
            </div>
          </div>
          <template v-if="store.engineStatus[p.id] === 'not-installed'">
            <Button size="sm" variant="outline">
              <Download class="size-3.5" /> 安装
            </Button>
          </template>
          <Badge v-else-if="store.engineStatus[p.id] === 'ready'" variant="success">已就绪</Badge>
          <Badge v-else>运行中</Badge>
        </div>
      </div>
    </Card>

    <!-- 外观 -->
    <Card class="enter-stagger p-4" style="--stagger-i: 2">
      <div
        class="mb-3 flex items-center gap-2 border-b border-border pb-2.5 text-sm font-semibold text-foreground"
      >
        <Palette class="size-4 text-faint-foreground" /> 外观
      </div>
      <div class="flex items-center justify-between">
        <div class="space-y-0.5">
          <div class="text-sm text-foreground">主题</div>
          <div class="text-2xs text-muted-foreground">浅色为主推 · 暗色随时可切</div>
        </div>
        <!-- 分段控件：滑块用白底实块表达选中（v1.1 §5.6） -->
        <div
          class="flex gap-0.5 rounded-[var(--radius-control)] border border-border-strong bg-muted p-0.5"
        >
          <button
            v-for="t in ['dark', 'light'] as const"
            :key="t"
            class="inline-flex h-6 items-center gap-1.5 rounded-[var(--radius-chip)] px-2.5 text-xs transi-feedback"
            :class="
              store.theme === t
                ? 'bg-card font-semibold text-foreground shadow-[var(--shadow-control)]'
                : 'text-muted-foreground hover:text-foreground'
            "
            @click="store.theme = t"
          >
            <Moon v-if="t === 'dark'" class="size-3.5" />
            <Sun v-else class="size-3.5" />
            {{ t === "dark" ? "暗色" : "亮色" }}
          </button>
        </div>
      </div>
    </Card>
    </div>
  </main>
</template>