<script setup lang="ts">

/**
 * 组件名必须与路由 `name` 一致 —— `App.vue` 的 `<KeepAlive :include>` 按
 * **组件名**匹配，而本项目路由用懒加载（`() => import(...)`），
 * 组件名由文件名推导、打包后可能被压缩，不可靠。显式声明最稳。
 *
 * 该页在路由表里声明了 `meta.keepAlive`，故会被缓存：切走再回来**恢复现场**。
 */
defineOptions({ name: "materials" });

import { computed, ref, watch, onMounted, nextTick } from "vue";
import { toast } from "vue-sonner";
import { Search, FolderOpen, FileAudio2, RefreshCw, Upload } from "lucide-vue-next";
import { useAppStore } from "@/stores/app";
import { formatBytes, formatDuration, isTauri, type MaterialItem } from "@/api";
import { MEDIA_EXTENSIONS, pickFiles } from "@/api/dialog";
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
/** 搜索输入框（⌘F 聚焦用；Input 通过 defineExpose 暴露 focus/select） */
const searchInput = ref<{ focus: () => void; select: () => void } | null>(null);

/**
 * 响应全局 ⌘F 的聚焦请求。
 *
 * 需要**两处**触发点，缺一不可：
 * - `onMounted`：覆盖"从别的页面按 ⌘F 跳转过来"——此时组件刚挂载，
 *   标志早已被置位（若只监听变化则永远等不到）；
 * - `watch`：覆盖"已在素材库页面再次按 ⌘F"——此时组件已挂载，标志需重新置位才响应。
 *
 * 标志是**可消费**的（`consumeSearchFocus` 读取后立即清零），
 * 因此不会出现"每次进素材库都抢焦点"的副作用。
 */
async function applySearchFocus() {
  if (!store.consumeSearchFocus()) return;
  await nextTick();
  searchInput.value?.focus();
  searchInput.value?.select();
}

onMounted(applySearchFocus);
watch(() => store.pendingSearchFocus, applySearchFocus);

const loading = computed(() => store.materialsState === "loading");

const filtered = computed(() => {
  const kw = q.value.trim().toLowerCase();
  if (!kw) return store.materials;
  return store.materials.filter(
    (m) => m.name.toLowerCase().includes(kw) || m.format.includes(kw),
  );
});

/** 状态元数据（基于真实体检结论；unknown = 工具缺失/元数据缺失，**不是文件坏了**） */
const healthMeta: Record<
  string,
  { label: string; variant: "success" | "warning" | "destructive" | "secondary" }
> = {
  ok: { label: "可读取", variant: "success" },
  long: { label: "时长偏长", variant: "warning" },
  unreadable: { label: "无法解析", variant: "destructive" },
  unknown: { label: "未检测", variant: "secondary" },
};

function healthOf(h: string) {
  return healthMeta[h] ?? { label: h, variant: "secondary" as const };
}

/**
 * 添加素材（真实复制落盘）。
 *
 * ## 为什么要有这个按钮
 *
 * 此前素材库页只有「重新扫描」，导入素材只能回向导拖拽 ——
 * 用户想单独补一段素材却找不到入口。后端 `import_material` 早已实现，
 * 纯属前端没跟上（2026-11-07 前后端对齐修复）。
 */
const importing = ref(false);
/** 原生对话框弹出前有平台级延迟，`picking` 提供点击瞬间的按钮反馈 */
const picking = ref(false);
async function addMaterials() {
  if (!isTauri()) {
    toast.error("仅在桌面应用中可添加素材");
    return;
  }
  if (picking.value || importing.value) return;
  picking.value = true;
  let picked: string[] = [];
  try {
    picked = await pickFiles(MEDIA_EXTENSIONS, "选择音频/视频");
  } finally {
    picking.value = false;
  }
  if (!picked.length) return;
  importing.value = true;
  try {
    let okCount = 0;
    const errors: string[] = [];
    for (const p of picked) {
      const err = await store.importMaterialToLibrary(p);
      if (err) errors.push(`${p.split(/[\\/]/).pop() ?? p}：${err}`);
      else okCount += 1;
    }
    if (okCount > 0) toast.success(`已添加 ${okCount} 个素材`);
    if (errors.length) toast.error(errors.join("；"));
  } finally {
    importing.value = false;
  }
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
          <div class="flex items-center gap-2">
            <Button variant="outline" :loading="importing || picking" @click="addMaterials">
              <Upload class="size-4" />
              {{ picking ? "等待选择…" : importing ? "导入中…" : "添加素材" }}
            </Button>
            <Button variant="outline" :loading="loading" @click="rescan">
              <RefreshCw class="size-4" /> 重新扫描
            </Button>
          </div>
        </header>

        <!-- 工具栏 -->
        <div class="enter-stagger flex items-center gap-2" style="--stagger-i: 1">
          <div class="relative flex-1">
            <Search class="absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-faint-foreground" />
            <Input
              ref="searchInput"
              v-model="q"
              placeholder="搜索素材… （⌘F）"
              class="pl-8"
            />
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
          class="space-y-2 rounded-[var(--radius-card)] border border-border bg-surface-secondary p-3 text-xs"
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
          class="rounded-[var(--radius-card)] border border-border bg-surface-secondary p-3 text-xs text-muted-foreground"
        >
          点击一行素材查看真实元数据（格式/时长/采样率/声道）。
        </div>
      </section>
    </AppInspector>
  </div>
</template>
