<script setup lang="ts">
import { ref } from "vue";
import { useAppStore } from "@/stores/app";
import { Search, Upload, FileAudio2, Trash2 } from "lucide-vue-next";
import Input from "@/components/ui/Input.vue";
import Button from "@/components/ui/Button.vue";
import Badge from "@/components/ui/Badge.vue";
import AppInspector from "@/components/layout/AppInspector.vue";

/** §4.4 素材库：36px 行高密集列表 + 搜索/筛选 + 批量操作
 * （虚拟滚动 @tanstack/vue-virtual 于万级数据时接入，当前 mock 展示规格） */
const store = useAppStore();
const q = ref("");

interface Row {
  name: string;
  duration: string;
  status: "ready" | "cleaning" | "noisy";
  size: string;
}

const rows = ref<Row[]>([
  { name: "我的录音_客厅.wav", duration: "12:36", status: "ready", size: "126MB" },
  { name: "播客第3期.mp3", duration: "45:02", status: "cleaning", size: "61MB" },
  { name: "采访素材.m4a", duration: "08:14", status: "ready", size: "18MB" },
  { name: "游戏解说_片段1.wav", duration: "03:47", status: "noisy", size: "38MB" },
]);

const statusMeta = {
  ready: { label: "已就绪", variant: "success" as const },
  cleaning: { label: "清洗中", variant: "warning" as const },
  noisy: { label: "有杂音", variant: "destructive" as const },
};

const filtered = () => (q.value ? rows.value.filter((r) => r.name.includes(q.value)) : rows.value);
</script>

<template>
  <div class="flex h-full">
    <main class="flex-1 overflow-y-auto">
      <div class="mx-auto max-w-3xl space-y-4 p-6">
        <header class="flex items-center justify-between">
          <div>
            <h1 class="text-xl font-semibold">素材库</h1>
            <p class="text-xs text-muted-foreground">所有平台的素材资产共用一处</p>
          </div>
          <Button>
            <Upload class="size-4" /> 上传素材
          </Button>
        </header>

        <!-- 工具栏：搜索 ⌘F + 筛选 chips（§4.4） -->
        <div class="flex items-center gap-2">
          <div class="relative flex-1">
            <Search class="absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input v-model="q" placeholder="搜索素材… （⌘F）" class="pl-8" />
          </div>
          <Badge variant="secondary">全部 {{ rows.length }}</Badge>
          <Badge variant="success">就绪 {{ rows.filter((r) => r.status === 'ready').length }}</Badge>
        </div>

        <!-- 密集表格：36px 行高、hover accent、无斑马纹（§4.4） -->
        <div class="overflow-hidden rounded-xl border border-border bg-card shadow-[var(--shadow-card)]">
          <table class="w-full text-sm">
            <thead>
              <tr class="border-b border-border text-left text-2xs text-muted-foreground">
                <th class="px-3 py-2 font-medium">文件名</th>
                <th class="px-3 py-2 font-medium">时长</th>
                <th class="px-3 py-2 font-medium">大小</th>
                <th class="px-3 py-2 font-medium">体检</th>
                <th class="w-10 px-3 py-2"></th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="r in filtered()"
                :key="r.name"
                class="h-9 border-b border-border/50 transi-feedback last:border-0 hover:bg-accent/50"
              >
                <td class="flex items-center gap-2 px-3">
                  <FileAudio2 class="size-3.5 shrink-0 text-muted-foreground" />
                  <span class="truncate">{{ r.name }}</span>
                </td>
                <td class="px-3 text-muted-foreground tnum">{{ r.duration }}</td>
                <td class="px-3 text-muted-foreground tnum">{{ r.size }}</td>
                <td class="px-3">
                  <Badge :variant="statusMeta[r.status].variant">
                    {{ statusMeta[r.status].label }}
                  </Badge>
                </td>
                <td class="px-3">
                  <button
                    class="text-muted-foreground/50 transi-feedback hover:text-destructive"
                    title="删除"
                  >
                    <Trash2 class="size-3.5" />
                  </button>
                </td>
              </tr>
            </tbody>
          </table>

          <!-- 空状态（§5：插图 + 一句话 + 主行动） -->
          <div v-if="!filtered().length" class="flex flex-col items-center gap-3 py-16">
            <div class="flex size-12 items-center justify-center rounded-full bg-muted/60">
              <FileAudio2 class="size-5 text-muted-foreground" />
            </div>
            <p class="text-sm text-muted-foreground">还没有素材 —— 上传一段声音开始</p>
            <Button size="sm"><Upload class="size-3.5" /> 上传素材</Button>
          </div>
        </div>
      </div>
    </main>

    <AppInspector>
      <section class="space-y-2">
        <div class="text-sm font-medium">素材体检报告</div>
        <div class="rounded-lg border border-border bg-card p-3 text-xs text-muted-foreground">
          选择一行素材查看体检详情（底噪/削波/切片建议）。<br />
          <span class="text-2xs">所有结论都是人话，不会出现 SNR 这类术语。</span>
        </div>
      </section>
    </AppInspector>
  </div>
</template>
