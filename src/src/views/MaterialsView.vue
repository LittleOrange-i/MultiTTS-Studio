<script setup lang="ts">
import { computed, ref } from "vue";
import { toast } from "vue-sonner";
import { Search, FolderOpen, FileAudio2, RefreshCw } from "lucide-vue-next";
import { useAppStore } from "@/stores/app";
import { formatBytes, formatDuration, type MaterialItem } from "@/api";
import Input from "@/components/ui/Input.vue";
import Button from "@/components/ui/Button.vue";
import Badge from "@/components/ui/Badge.vue";
import Table from "@/components/ui/Table.vue";
import Skeleton from "@/components/ui/Skeleton.vue";
import AppInspector from "@/components/layout/AppInspector.vue";

/** §4.4 素材库（v2.0）
 * 数据来源：Rust 扫描真实素材目录（含 ffprobe 元数据）。
 * 素材库为空时显示真实空状态并告知目录位置 —— 不再有演示数据。 */
const store = useAppStore();
const q = ref("");
/** 当前选中的行（右侧检查器展示其真实元数据） */
const selected = ref<MaterialItem | null>(null);

const loading = computed(() => store.materialsState === "loading");

const filtered = computed(() => {
  const kw = q.value.trim().toLowerCase();
  if (!kw) return store.materials;
  return store.materials.filter(
    (m) => m.name.toLowerCase().includes(kw) || m.format.includes(kw),
  );
});

/** 状态元数据（基于真实体检结论） */
const healthMeta: Record<string, { label: string; variant: "success" | "warning" | "destructive" }> = {
  ok: { label: "可读取", variant: "success" },
  long: { label: "时长偏长", variant: "warning" },
  unreadable: { label: "无法解析", variant: "destructive" },
};

function healthOf(h: string) {
  return healthMeta[h] ?? { label: h, variant: "secondary" as const };
}

async function rescan() {
  await store.loadMaterials();
  toast.success(`扫描完成，共 ${store.materials.length} 个素材`);
}
</script>

<template>
  <div class="flex h-full">
    <main class="min-w-0 flex-1 overflow-y-auto">
      <div class="mx-auto max-w-3xl space-y-4 p-6 max-md:p-4">
        <header class="enter-stagger flex items-start justify-between gap-4" style="--stagger-i: 0">
          <div class="space-y-1">
            <h1 class="font-display text-display font-semibold text-foreground">素材库</h1>
            <p class="text-xs text-muted-foreground">
              所有平台的素材资产共用一处 · 自动扫描应用数据目录
            </p>
          </div>
          <Button variant="outline" :loading="loading" @click="rescan">
            <RefreshCw class="size-4" /> 重新扫描
          </Button>
        </header>

        <!-- 工具栏 -->
        <div class="enter-stagger flex items-center gap-2" style="--stagger-i: 1">
          <div class="relative flex-1">
            <Search class="absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-faint-foreground" />
            <Input v-model="q" placeholder="搜索素材… （⌘F）" class="pl-8" />
          </div>
          <Badge variant="secondary">全部 {{ store.materials.length }}</Badge>
          <Badge variant="success">
            可读取 {{ store.materials.filter((m) => m.health === "ok").length }}
          </Badge>
        </div>

        <!-- 表格（加载中骨架） -->
        <div class="enter-stagger" style="--stagger-i: 2">
          <div v-if="loading" class="space-y-2">
            <Skeleton v-for="i in 4" :key="i" class="h-9" />
          </div>

          <Table v-else-if="filtered.length">
            <thead>
              <tr>
                <th>文件名</th>
                <th class="max-sm:hidden">时长</th>
                <th class="max-sm:hidden">大小</th>
                <th>体检</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="(m, i) in filtered"
                :key="m.id"
                class="cursor-pointer enter-fade"
                :data-selected="selected?.id === m.id"
                :style="`animation-delay: ${Math.min(i, 10) * 30}ms`"
                @click="selected = m"
              >
                <td>
                  <div class="flex items-center gap-2">
                    <FileAudio2 class="size-3.5 shrink-0 text-faint-foreground" />
                    <span class="truncate" :title="m.name">{{ m.name }}</span>
                  </div>
                </td>
                <td class="text-muted-foreground tnum max-sm:hidden">
                  {{ formatDuration(m.duration_sec) }}
                </td>
                <td class="text-muted-foreground tnum max-sm:hidden">
                  {{ formatBytes(m.size_bytes) }}
                </td>
                <td>
                  <Badge :variant="healthOf(m.health).variant">{{ healthOf(m.health).label }}</Badge>
                </td>
              </tr>
            </tbody>
          </Table>

          <!-- 真实空状态（区分"无素材"与"搜索无结果"） -->
          <div
            v-else
            class="flex flex-col items-center gap-3 rounded-[var(--radius-card)] border border-dashed border-border-strong bg-card py-14"
          >
            <div
              class="flex size-11 items-center justify-center rounded-[var(--radius-menu)] border border-border bg-background"
            >
              <FolderOpen class="size-5 text-faint-foreground" />
            </div>
            <template v-if="q">
              <p class="text-sm text-muted-foreground">没有匹配「{{ q }}」的素材</p>
              <Button size="sm" variant="outline" @click="q = ''">清空搜索</Button>
            </template>
            <template v-else>
              <p class="text-sm text-muted-foreground">素材库为空</p>
              <p v-if="store.appDataDir" class="max-w-md text-center text-2xs text-faint-foreground">
                把音频/视频文件放进：<br />
                <code class="select-all break-all rounded bg-muted px-1 py-0.5"
                  >{{ store.appDataDir }}\materials</code
                >
              </p>
              <Button size="sm" @click="rescan"><RefreshCw class="size-3.5" /> 重新扫描</Button>
            </template>
          </div>
        </div>
      </div>
    </main>

    <!-- 右栏：真实元数据 -->
    <AppInspector>
      <section class="space-y-2">
        <div class="border-b border-border pb-2 text-2xs font-semibold text-muted-foreground">
          素材详情
        </div>
        <div
          v-if="selected"
          class="space-y-2 rounded-[var(--radius-card)] border border-border bg-card p-3 text-xs"
        >
          <div class="break-all font-medium text-foreground">{{ selected.name }}</div>
          <dl class="space-y-1 text-2xs text-muted-foreground">
            <div class="flex justify-between gap-2">
              <dt>格式</dt>
              <dd class="tnum text-foreground">{{ selected.format.toUpperCase() }}</dd>
            </div>
            <div class="flex justify-between gap-2">
              <dt>大小</dt>
              <dd class="tnum text-foreground">{{ formatBytes(selected.size_bytes) }}</dd>
            </div>
            <div class="flex justify-between gap-2">
              <dt>时长</dt>
              <dd class="tnum text-foreground">{{ formatDuration(selected.duration_sec) }}</dd>
            </div>
            <div class="flex justify-between gap-2">
              <dt>采样率</dt>
              <dd class="tnum text-foreground">
                {{ selected.sample_rate ? `${selected.sample_rate} Hz` : "未知" }}
              </dd>
            </div>
            <div class="flex justify-between gap-2">
              <dt>声道</dt>
              <dd class="tnum text-foreground">{{ selected.channels ?? "未知" }}</dd>
            </div>
          </dl>
          <p class="border-t border-border-subtle pt-1.5 text-2xs text-faint-foreground">
            {{ selected.health_note }}
          </p>
        </div>
        <div
          v-else
          class="rounded-[var(--radius-card)] border border-border bg-card p-3 text-xs text-muted-foreground"
        >
          点击一行素材查看真实元数据（格式/时长/采样率/声道）。
        </div>
      </section>
    </AppInspector>
  </div>
</template>
