<script setup lang="ts">
import { ref, computed } from "vue";
import { toast } from "vue-sonner";
import { Search, Upload, FileAudio2, Trash2 } from "lucide-vue-next";
import Input from "@/components/ui/Input.vue";
import Button from "@/components/ui/Button.vue";
import Badge from "@/components/ui/Badge.vue";
import Table from "@/components/ui/Table.vue";
import Dialog from "@/components/ui/Dialog.vue";
import AppInspector from "@/components/layout/AppInspector.vue";

/** §4.4 素材库（v1.1 §5.4 + v2.0 §6）：36px 行高密集列表 + 搜索/筛选 + 批量操作
 * 表头凹陷底、行 hover 实底、删除键行 hover 才显示（桌面表格惯例）
 * v2.0：filtered 由方法改 computed（消除每次渲染重算）；删除走 Dialog 二次确认 + Toast 反馈 */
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

/** computed 替代原方法调用（v2.0：避免模板内每次渲染重复过滤） */
const filtered = computed(() =>
  q.value ? rows.value.filter((r) => r.name.includes(q.value)) : rows.value,
);

// ── 删除（破坏操作二次确认，v1.0 §5 硬要求）──
const pendingDelete = ref<Row | null>(null);
const confirmOpen = ref(false);

function askDelete(row: Row) {
  pendingDelete.value = row;
  confirmOpen.value = true;
}

function doDelete() {
  if (!pendingDelete.value) return;
  const name = pendingDelete.value.name;
  rows.value = rows.value.filter((r) => r !== pendingDelete.value);
  confirmOpen.value = false;
  pendingDelete.value = null;
  toast.success(`已删除「${name}」`);
}
</script>

<template>
  <div class="flex h-full">
    <main class="flex-1 overflow-y-auto">
      <div class="mx-auto max-w-3xl space-y-4 p-6">
        <header class="enter-stagger flex items-start justify-between gap-4" style="--stagger-i: 0">
          <div class="space-y-1">
            <h1 class="font-display text-display font-semibold text-foreground">素材库</h1>
            <p class="text-xs text-muted-foreground">所有平台的素材资产共用一处</p>
          </div>
          <Button>
            <Upload class="size-4" /> 上传素材
          </Button>
        </header>

        <!-- 工具栏：搜索 ⌘F + 筛选 chips（§4.4） -->
        <div class="enter-stagger flex items-center gap-2" style="--stagger-i: 1">
          <div class="relative flex-1">
            <Search class="absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-faint-foreground" />
            <Input v-model="q" placeholder="搜索素材… （⌘F）" class="pl-8" />
          </div>
          <Badge variant="secondary">全部 {{ rows.length }}</Badge>
          <Badge variant="success">就绪 {{ rows.filter((r) => r.status === 'ready').length }}</Badge>
        </div>

        <!-- 密集表格：Table 原子组件（表头凹陷底、36px 行高、hover 实底、无斑马纹） -->
        <div class="enter-stagger" style="--stagger-i: 2">
          <Table>
            <thead>
              <tr>
                <th>文件名</th>
                <th>时长</th>
                <th>大小</th>
                <th>体检</th>
                <th class="w-10"></th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="(r, i) in filtered"
                :key="r.name"
                class="group enter-fade"
                :style="`animation-delay: ${Math.min(i, 10) * 30}ms`"
              >
                <td>
                  <!-- 首列内容包一层 flex，保持 td 的 table-cell 语义不被破坏 -->
                  <div class="flex items-center gap-2">
                    <FileAudio2 class="size-3.5 shrink-0 text-faint-foreground" />
                    <span class="truncate">{{ r.name }}</span>
                  </div>
                </td>
                <td class="text-muted-foreground tnum">{{ r.duration }}</td>
                <td class="text-muted-foreground tnum">{{ r.size }}</td>
                <td>
                  <Badge :variant="statusMeta[r.status].variant">
                    {{ statusMeta[r.status].label }}
                  </Badge>
                </td>
                <td>
                  <!-- 删除键：默认隐藏，行 hover 才出现（桌面表格惯例） -->
                  <button
                    class="text-faint-foreground opacity-0 transi-fast hover:text-destructive group-hover:opacity-100 focus-visible:opacity-100 focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
                    title="删除"
                    @click="askDelete(r)"
                  >
                    <Trash2 class="size-3.5" />
                  </button>
                </td>
              </tr>
            </tbody>
          </Table>

          <!-- 空状态（§5：插图 + 一句话 + 主行动） -->
          <div v-if="!filtered.length" class="mt-3 flex flex-col items-center gap-3 py-14">
            <div
              class="flex size-11 items-center justify-center rounded-[var(--radius-menu)] border border-border bg-background"
            >
              <FileAudio2 class="size-5 text-faint-foreground" />
            </div>
            <p class="text-sm text-muted-foreground">还没有素材 —— 上传一段声音开始</p>
            <Button size="sm"><Upload class="size-3.5" /> 上传素材</Button>
          </div>
        </div>
      </div>
    </main>

    <!-- 删除二次确认（破坏操作：红色按钮 + 影响清单，v1.0 §5） -->
    <Dialog
      v-model="confirmOpen"
      title="删除素材？"
      variant="danger"
      confirm-text="删除"
      @confirm="doDelete"
    >
      <p>将删除素材「{{ pendingDelete?.name }}」。</p>
      <p class="mt-1.5 text-xs text-faint-foreground">已用于训练任务的素材不受影响；此操作不可撤销。</p>
    </Dialog>

    <AppInspector>
      <section class="space-y-2">
        <div class="border-b border-border pb-2 text-2xs font-semibold text-muted-foreground">
          素材体检报告
        </div>
        <div
          class="rounded-[var(--radius-card)] border border-border bg-card p-3 text-xs text-muted-foreground shadow-[var(--shadow-card)]"
        >
          选择一行素材查看体检详情（底噪/削波/切片建议）。
          <div class="mt-1.5 text-2xs text-faint-foreground">
            所有结论都是人话，不会出现 SNR 这类术语。
          </div>
        </div>
      </section>
    </AppInspector>
  </div>
</template>