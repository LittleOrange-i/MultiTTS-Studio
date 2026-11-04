<script setup lang="ts">
import { useAppStore, PLATFORMS } from "@/stores/app";
import { Download, HardDrive, Palette, Moon, Sun } from "lucide-vue-next";
import Card from "@/components/ui/Card.vue";
import Button from "@/components/ui/Button.vue";
import Badge from "@/components/ui/Badge.vue";
import Progress from "@/components/ui/Progress.vue";
import { cn } from "@/lib/utils";

/** 设置页：引擎中心（安装状态/下载）+ 外观 */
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
  <div class="mx-auto max-w-2xl space-y-6 p-6">
    <header>
      <h1 class="text-xl font-semibold">设置</h1>
      <p class="text-xs text-muted-foreground">引擎管理与外观偏好</p>
    </header>

    <!-- 引擎中心 -->
    <Card class="p-4">
      <div class="mb-3 flex items-center gap-2 text-sm font-medium">
        <HardDrive class="size-4 text-muted-foreground" /> 引擎中心
      </div>
      <div class="space-y-2">
        <div
          v-for="p in PLATFORMS"
          :key="p.id"
          class="flex items-center gap-3 rounded-lg border border-border p-3"
        >
          <span :class="cn('size-2.5 shrink-0 rounded-full bg-plat-' + p.id)" />
          <div class="min-w-0 flex-1">
            <div class="flex items-center gap-2 text-sm font-medium">
              {{ engineNames[p.id] }}
              <Badge v-if="p.licenseNote === 'non-commercial'" variant="warning">非商用</Badge>
            </div>
            <div class="text-2xs text-muted-foreground">
              {{ engineSize[p.id] }} · 需 {{ p.requiresVram }}GB 显存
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
    <Card class="p-4">
      <div class="mb-3 flex items-center gap-2 text-sm font-medium">
        <Palette class="size-4 text-muted-foreground" /> 外观
      </div>
      <div class="flex items-center justify-between">
        <div>
          <div class="text-sm">主题</div>
          <div class="text-2xs text-muted-foreground">暗色优先 · 亮色随时可切</div>
        </div>
        <div class="flex gap-1 rounded-lg border border-border p-1">
          <button
            v-for="t in ['dark', 'light'] as const"
            :key="t"
            class="inline-flex h-7 items-center gap-1.5 rounded-md px-3 text-xs transi-feedback"
            :class="store.theme === t ? 'bg-accent font-medium text-accent-foreground' : 'text-muted-foreground'"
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
</template>
