<script setup lang="ts">
import { computed } from "vue";
import { toast } from "vue-sonner";
import { useAppStore, PLATFORMS } from "@/stores/app";
import {
  HardDrive,
  Palette,
  Moon,
  Sun,
  Cpu,
  MemoryStick,
  MonitorSmartphone,
  FolderCog,
  RefreshCw,
} from "lucide-vue-next";
import Card from "@/components/ui/Card.vue";
import Button from "@/components/ui/Button.vue";
import Badge from "@/components/ui/Badge.vue";
import Skeleton from "@/components/ui/Skeleton.vue";
import LicenseBadge from "@/components/business/LicenseBadge.vue";
import { formatBytes } from "@/api";
import { cn } from "@/lib/utils";

/** 设置页（v2.0）
 * 引擎卡片展示**真实**安装状态（Rust 扫描引擎目录）；
 * 新增"设备信息"卡片展示真实硬件（GPU/CPU/内存/磁盘/系统）；
 * 数据目录可查（便于用户放置引擎与查看落盘位置）。 */
const store = useAppStore();

const engineLoading = computed(() => store.enginesState === "loading");

/** 某个平台的许可证徽标类型 */
function licenseTypeOf(id: string, nonCommercial?: boolean) {
  if (nonCommercial) return "non-commercial" as const;
  return id === "gsv" || id === "offline" ? ("mit" as const) : ("bilibili" as const);
}

/** 引擎体积显示（真实扫描结果；未安装显示 "—"） */
function engineSizeText(id: string): string {
  const e = store.engineOf(id as any);
  if (!e?.installed || e.size_mb === null) return "未安装";
  return formatBytes(e.size_mb * 1024 * 1024);
}

/** 硬件摘要行 */
const hardwareRows = computed(() => {
  const hw = store.hardware;
  const rows: { icon: unknown; label: string; value: string }[] = [];
  if (!store.hardwareReady) return rows;

  rows.push({ icon: Cpu, label: "处理器", value: `${hw.cpu_name} · ${hw.cpu_cores} 核` });
  rows.push({
    icon: MonitorSmartphone,
    label: "显卡",
    value: store.gpuLabel,
  });
  if (store.vramTotalGb !== null) {
    rows.push({
      icon: MonitorSmartphone,
      label: store.vramIsShared ? "共享内存" : "显存",
      value: `${store.vramTotalGb}GB`,
    });
  }
  rows.push({
    icon: MemoryStick,
    label: "内存",
    value: `${(hw.mem_total_mb / 1024).toFixed(1)}GB`,
  });
  if (hw.disk_total_gb !== null) {
    rows.push({
      icon: HardDrive,
      label: "磁盘",
      value: `可用 ${(hw.disk_available_gb ?? 0).toFixed(0)} / ${hw.disk_total_gb.toFixed(0)}GB`,
    });
  }
  rows.push({ icon: Cpu, label: "系统", value: `${hw.os_name} ${hw.os_version}` });
  return rows;
});

async function recheck() {
  await Promise.all([store.loadHardware(), store.loadEngines()]);
  toast.success("已重新检测设备与引擎");
}

/** 复制数据目录路径 */
async function copyDir() {
  if (!store.appDataDir) return;
  try {
    await navigator.clipboard.writeText(store.appDataDir);
    toast.success("已复制数据目录路径");
  } catch {
    toast.error("复制失败，请手动选择复制");
  }
}
</script>

<template>
  <main class="flex flex-1 flex-col overflow-y-auto">
    <div class="mx-auto w-full max-w-2xl space-y-6 p-6 max-md:p-4">
      <header class="enter-stagger flex items-start justify-between gap-4" style="--stagger-i: 0">
        <div class="space-y-1">
          <h1 class="font-display text-display font-semibold text-foreground">设置</h1>
          <p class="text-xs text-muted-foreground">引擎管理、设备信息与外观偏好</p>
        </div>
        <Button variant="outline" size="sm" @click="recheck">
          <RefreshCw class="size-3.5" /> 重新检测
        </Button>
      </header>

      <!-- 引擎中心（真实安装状态） -->
      <Card class="enter-stagger p-4" style="--stagger-i: 1">
        <div
          class="mb-3 flex items-center gap-2 border-b border-border pb-2.5 text-sm font-semibold text-foreground"
        >
          <HardDrive class="size-4 text-faint-foreground" /> 引擎中心
        </div>

        <div v-if="engineLoading" class="space-y-2">
          <Skeleton v-for="i in 4" :key="i" class="h-12" />
        </div>

        <div v-else class="space-y-1.5">
          <div
            v-for="p in PLATFORMS"
            :key="p.id"
            class="flex min-h-12 items-center gap-3 rounded-[var(--radius-control)] border border-transparent bg-card px-2.5 py-2 transi-feedback hover:border-border hover:bg-accent-subtle"
          >
            <span :class="cn('size-2.5 shrink-0 rounded-full bg-plat-' + p.id)" />
            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-2 text-sm font-medium text-foreground">
                <span class="truncate">{{ p.name }}</span>
                <LicenseBadge :type="licenseTypeOf(p.id, p.licenseNote === 'non-commercial')" />
              </div>
              <div class="text-2xs text-muted-foreground">
                建议 {{ p.recommendVram }}GB 显存 · {{ engineSizeText(p.id) }}
              </div>
              <!-- 检测依据（诚实告知判断标准） -->
              <div
                v-if="store.engineOf(p.id)"
                class="truncate text-2xs text-faint-foreground"
                :title="store.engineOf(p.id)!.detection"
              >
                {{ store.engineOf(p.id)!.detection }}
              </div>
            </div>
            <Badge v-if="store.engineOf(p.id)?.installed" variant="success">已安装</Badge>
            <Badge v-else variant="secondary">未安装</Badge>
          </div>
        </div>
      </Card>

      <!-- 设备信息（真实硬件） -->
      <Card class="enter-stagger p-4" style="--stagger-i: 2">
        <div
          class="mb-3 flex items-center gap-2 border-b border-border pb-2.5 text-sm font-semibold text-foreground"
        >
          <MonitorSmartphone class="size-4 text-faint-foreground" /> 设备信息
        </div>

        <div v-if="store.hardwareState === 'loading'" class="space-y-2">
          <Skeleton v-for="i in 4" :key="i" class="h-6" />
        </div>

        <dl v-else-if="hardwareRows.length" class="space-y-2">
          <div
            v-for="row in hardwareRows"
            :key="row.label"
            class="flex items-center justify-between gap-3 text-xs"
          >
            <dt class="flex shrink-0 items-center gap-1.5 text-muted-foreground">
              <component :is="row.icon" class="size-3.5" />
              {{ row.label }}
            </dt>
            <dd class="truncate text-right text-foreground" :title="row.value">{{ row.value }}</dd>
          </div>
        </dl>

        <p v-else class="text-xs text-faint-foreground">
          未能获取硬件信息（在浏览器中预览时属正常现象 —— 请通过桌面应用启动以启用真实检测）。
        </p>
      </Card>

      <!-- 数据目录 -->
      <Card class="enter-stagger p-4" style="--stagger-i: 3">
        <div
          class="mb-3 flex items-center gap-2 border-b border-border pb-2.5 text-sm font-semibold text-foreground"
        >
          <FolderCog class="size-4 text-faint-foreground" /> 数据目录
        </div>
        <div class="space-y-2">
          <p class="text-xs text-muted-foreground">
            素材、音色资产与引擎都存放在此目录，便于备份与迁移。
          </p>
          <div class="flex items-center gap-2">
            <code
              class="min-w-0 flex-1 truncate rounded-[var(--radius-control)] border border-border bg-muted px-2 py-1.5 text-2xs text-foreground"
              :title="store.appDataDir"
            >
              {{ store.appDataDir || "（仅在桌面应用中可用）" }}
            </code>
            <Button size="sm" variant="outline" :disabled="!store.appDataDir" @click="copyDir">
              复制
            </Button>
          </div>
        </div>
      </Card>

      <!-- 外观 -->
      <Card class="enter-stagger p-4" style="--stagger-i: 4">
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
          <div class="flex gap-0.5 rounded-[var(--radius-control)] border border-border-strong bg-muted p-0.5">
            <button
              v-for="t in ['dark', 'light'] as const"
              :key="t"
              class="inline-flex h-6 items-center gap-1.5 rounded-[var(--radius-chip)] px-2.5 text-xs transi-feedback focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
              :class="
                store.theme === t
                  ? 'bg-card font-medium text-foreground'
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
