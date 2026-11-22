<script setup lang="ts">
/**
 * 构建日志页（离线语音包制作全过程留证）
 *
 * ## 为什么单独成页
 *
 * 向导页的进度条只呈现"当前到哪一步"，出错时也只有一行错误文案；
 * 而离线包制作跨 Rust / Python / 三方服务，真正的原因往往藏在
 * stderr、逐 epoch 指标、参数快照里。此前这些信息要么被丢弃，
 * 要么构建结束即消失，排障只能靠猜。
 *
 * 本页提供两种来源：
 * - **实时会话**：本应用会话内的构建事件（来自 `stores/buildLog`，
 *   向导页每收到一条 Channel 事件就写入）；
 * - **历史文件**：Rust 侧落盘的 `<data_dir>/logs/build/*.jsonl`，
 *   应用重启后仍可回放（构建被强杀也不丢已产出的部分）。
 *
 * 两者字段口径一致，故共用一套渲染与筛选逻辑。
 */
defineOptions({ name: "logs" });

import { computed, nextTick, onMounted, ref, watch } from "vue";
import AppInspector from "@/components/layout/AppInspector.vue";
import Badge from "@/components/ui/Badge.vue";
import Button from "@/components/ui/Button.vue";
import Input from "@/components/ui/Input.vue";
import { useAppStore } from "@/stores/app";
import { useBuildLogStore } from "@/stores/buildLog";
import {
  clearBuildLogs,
  getBuildLogDir,
  listBuildLogs,
  readBuildLog,
  type BuildLogFile,
  type BuildLogPage,
  type BuildLogRecord,
} from "@/api";
import { AlertTriangle, Bug, FileText, Info, RefreshCw, Search, Trash2 } from "lucide-vue-next";
import { toast } from "vue-sonner";

const store = useAppStore();
const logs = useBuildLogStore();

/** 数据来源：实时会话 / 历史文件 */
const mode = ref<"live" | "file">(logs.hasSession ? "live" : "file");
const files = ref<BuildLogFile[]>([]);
const loadingFiles = ref(false);
const selectedPath = ref("");
const page = ref<BuildLogPage | null>(null);
const loadingFile = ref(false);
const logDir = ref("");
const loadError = ref("");
const copied = ref(false);

/** 级别开关（debug 默认关：numba / librosa 的噪声行大多落在这里） */
const levelOn = ref<Record<string, boolean>>({ error: true, warn: true, info: true, debug: false });
const keyword = ref("");
const autoScroll = ref(true);
/** 展开 detail 的行（用 `${来源}:${序号}` 作键） */
const expanded = ref<Set<string>>(new Set());

const LEVEL_ORDER = ["error", "warn", "info", "debug"] as const;

/** 统一行模型：实时与历史都能映射到它 */
interface Row {
  key: string;
  ts: string;
  elapsed_ms: number;
  level: string;
  kind: string;
  message: string;
  detail?: Record<string, unknown> | null;
}

const rows = computed<Row[]>(() => {
  if (mode.value === "live") {
    return logs.entries.map((e) => ({
      key: `live-${e.id}`,
      ts: e.ts,
      elapsed_ms: e.elapsed_ms,
      level: e.level,
      kind: e.kind,
      message: e.message,
      detail: e.detail,
    }));
  }
  return (page.value?.records ?? []).map((r: BuildLogRecord, i: number) => ({
    key: `file-${i}`,
    ts: r.ts,
    elapsed_ms: r.elapsed_ms,
    level: r.level || "info",
    kind: r.kind || "log",
    message: r.message,
    detail: r.detail,
  }));
});

/** 关键词 + 级别筛选 */
const filtered = computed(() => {
  const kw = keyword.value.trim().toLowerCase();
  return rows.value.filter((r) => {
    if (levelOn.value[r.level] === false) return false;
    if (!kw) return true;
    if (r.message.toLowerCase().includes(kw)) return true;
    if (r.kind.toLowerCase().includes(kw)) return true;
    if (r.detail && JSON.stringify(r.detail).toLowerCase().includes(kw)) return true;
    return false;
  });
});

/** 单页最多渲染的行数：日志可以是几千条，全量渲染会卡住主线程 */
const RENDER_LIMIT = 800;
const visibleRows = computed(() => filtered.value.slice(-RENDER_LIMIT));
const hiddenCount = computed(() => Math.max(0, filtered.value.length - RENDER_LIMIT));

/** 各级别条数（当前来源） */
const counts = computed(() => {
  const out: Record<string, number> = { error: 0, warn: 0, info: 0, debug: 0 };
  for (const r of rows.value) {
    out[r.level] = (out[r.level] ?? 0) + 1;
  }
  return out;
});

/** 当前是否处于实时构建中 */
const liveRunning = computed(() => logs.running);

/** 列表滚动容器 */
const listEl = ref<HTMLElement | null>(null);

/** 新增行时自动滚到底（用户手动上滚则暂停） */
watch(
  () => visibleRows.value.length,
  async () => {
    if (!autoScroll.value) return;
    await nextTick();
    if (listEl.value) listEl.value.scrollTop = listEl.value.scrollHeight;
  },
);

/** 用户上滚即暂停跟随；滚回底部自动恢复 */
function onScroll() {
  const el = listEl.value;
  if (!el) return;
  autoScroll.value = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
}

/** 本地时间显示（Rust 侧时间戳统一为 UTC，这里转本地） */
function localTime(ts: string): string {
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return ts;
  return d.toLocaleTimeString("zh-CN", { hour12: false });
}

/** 相对构建开始的耗时 */
function elapsedText(ms: number): string {
  const s = ms / 1000;
  if (s < 60) return `+${s.toFixed(1)}s`;
  const m = Math.floor(s / 60);
  return `+${m}m${(s - m * 60).toFixed(0)}s`;
}

/** 文件修改时间（Rust 给 Unix 秒字符串） */
function fileTime(f: BuildLogFile): string {
  const secs = Number(f.modified);
  if (!Number.isFinite(secs) || secs <= 0) return f.started_at || "—";
  return new Date(secs * 1000).toLocaleString("zh-CN", { hour12: false });
}

/** kind → 中文徽标（未知 kind 原样显示，不臆造） */
const KIND_LABEL: Record<string, string> = {
  lifecycle: "生命周期",
  spec: "参数",
  stage: "阶段",
  progress: "进度",
  log: "日志",
  stderr: "stderr",
  stdout: "stdout",
  result: "结果",
  done: "完成",
  error: "错误",
};

function kindLabel(kind: string): string {
  return KIND_LABEL[kind] ?? kind;
}

/** 行文字颜色 */
function levelClass(level: string): string {
  if (level === "error") return "text-destructive";
  if (level === "warn") return "text-warning";
  if (level === "debug") return "text-faint-foreground";
  return "text-muted-foreground";
}

function toggleDetail(key: string) {
  const next = new Set(expanded.value);
  if (next.has(key)) next.delete(key);
  else next.add(key);
  expanded.value = next;
}

async function loadFiles() {
  loadingFiles.value = true;
  loadError.value = "";
  try {
    files.value = await listBuildLogs(store.appDataDir || undefined);
    if (!selectedPath.value && files.value.length) {
      selectedPath.value = files.value[0].path;
    }
  } catch (err) {
    loadError.value = err instanceof Error ? err.message : String(err);
  } finally {
    loadingFiles.value = false;
  }
}

async function loadFile(path: string) {
  if (!path) return;
  loadingFile.value = true;
  loadError.value = "";
  try {
    page.value = await readBuildLog(path, store.appDataDir || undefined, 5000);
    if (!page.value) loadError.value = "读取日志失败（文件可能已被删除或不在日志目录内）";
  } catch (err) {
    loadError.value = err instanceof Error ? err.message : String(err);
  } finally {
    loadingFile.value = false;
  }
}

async function selectFile(path: string) {
  selectedPath.value = path;
  mode.value = "file";
  await loadFile(path);
}

async function refresh() {
  await loadFiles();
  if (mode.value === "file" && selectedPath.value) await loadFile(selectedPath.value);
}

async function copyDir() {
  if (!logDir.value) return;
  try {
    await navigator.clipboard.writeText(logDir.value);
    copied.value = true;
    window.setTimeout(() => (copied.value = false), 1500);
  } catch {
    copied.value = false;
  }
}

/** 选中的历史文件摘要 */
const selectedFile = computed(() => files.value.find((f) => f.path === selectedPath.value));

/** 清空日志：删除磁盘上的构建日志文件 + 清空当前会话的内存记录。
 *  正在进行的构建持有文件句柄，其日志文件会被后端跳过（不做部分截断）。 */
async function clearAll() {
  const liveCount = logs.entries.length;
  const ok = window.confirm(
    "将删除磁盘上的全部构建日志文件（logs/build/*.jsonl）"
    + (liveCount ? `，并清空当前会话的 ${liveCount} 条记录` : "")
    + "。\n正在进行的构建日志会被自动跳过。确定继续？",
  );
  if (!ok) return;
  try {
    const r = await clearBuildLogs(store.appDataDir || undefined);
    logs.clear();
    selectedPath.value = "";
    page.value = null;
    await loadFiles();
    const skippedNote = r.skipped.length
      ? `；${r.skipped.length} 个文件被进行中的构建占用，已跳过`
      : "";
    toast.success(`已删除 ${r.deleted} 个日志文件${skippedNote}`);
  } catch (e) {
    toast.error(`清空日志失败：${e instanceof Error ? e.message : String(e)}`);
  }
}

onMounted(async () => {
  logDir.value = await getBuildLogDir(store.appDataDir || undefined);
  await loadFiles();
  if (mode.value === "file" && selectedPath.value) await loadFile(selectedPath.value);
});
</script>

<template>
  <div class="flex min-h-0 items-start">
    <div class="min-w-0 flex-1 space-y-3 p-6 max-md:p-4">
      <header class="enter-stagger flex items-start justify-between gap-4" style="--stagger-i: 0">
        <div class="space-y-1">
          <h1 class="font-display text-display font-semibold text-foreground">构建日志</h1>
          <p class="text-xs text-muted-foreground">
            离线语音包制作全过程留证 —— 参数快照、阶段、逐轮指标、stderr 与退出状态
          </p>
        </div>
        <div class="flex items-center gap-2">
          <Badge v-if="liveRunning" variant="primary" class="gap-1">
            <span class="size-1.5 animate-pulse rounded-full bg-primary" /> 构建中
          </Badge>
          <Button variant="outline" @click="clearAll">
            <Trash2 class="size-3.5" /> 清空日志
          </Button>
          <Button variant="outline" :disabled="loadingFiles" @click="refresh">
            <RefreshCw class="size-3.5" :class="loadingFiles && 'animate-spin'" /> 刷新
          </Button>
        </div>
      </header>

      <!-- 来源切换 + 筛选 -->
      <div class="enter-stagger space-y-2" style="--stagger-i: 1">
        <div class="flex flex-wrap items-center gap-2">
          <div class="inline-flex rounded-[var(--radius-control)] border border-border bg-card p-0.5">
            <button
              type="button"
              class="h-7 rounded-[var(--radius-control)] px-2.5 text-xs transi-fast"
              :class="mode === 'live' ? 'bg-primary-soft font-medium text-primary' : 'text-muted-foreground hover:text-foreground'"
              :disabled="!logs.hasSession"
              :title="logs.hasSession ? '本会话内的构建事件' : '本次会话还没有构建记录'"
              @click="mode = 'live'"
            >
              实时会话
              <span v-if="logs.hasSession" class="ml-1 tnum text-2xs">{{ logs.entries.length }}</span>
            </button>
            <button
              type="button"
              class="h-7 rounded-[var(--radius-control)] px-2.5 text-xs transi-fast"
              :class="mode === 'file' ? 'bg-primary-soft font-medium text-primary' : 'text-muted-foreground hover:text-foreground'"
              @click="mode = 'file'"
            >
              历史文件
              <span v-if="files.length" class="ml-1 tnum text-2xs">{{ files.length }}</span>
            </button>
          </div>

          <!-- 级别开关 -->
          <div class="flex items-center gap-1">
            <button
              v-for="lv in LEVEL_ORDER"
              :key="lv"
              type="button"
              class="inline-flex h-7 items-center gap-1 rounded-[var(--radius-control)] border px-2 text-2xs transi-fast"
              :class="
                levelOn[lv]
                  ? 'border-border-strong bg-accent text-foreground'
                  : 'border-border bg-card text-faint-foreground'
              "
              @click="levelOn[lv] = !levelOn[lv]"
            >
              <span
                class="size-1.5 rounded-full"
                :class="
                  lv === 'error'
                    ? 'bg-destructive'
                    : lv === 'warn'
                      ? 'bg-warning'
                      : lv === 'debug'
                        ? 'bg-faint-foreground'
                        : 'bg-primary'
                "
              />
              {{ lv === "error" ? "错误" : lv === "warn" ? "警告" : lv === "info" ? "信息" : "调试" }}
              <span class="tnum">{{ counts[lv] ?? 0 }}</span>
            </button>
          </div>

          <div class="relative min-w-[180px] flex-1">
            <Search class="pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-faint-foreground" />
            <Input v-model="keyword" placeholder="搜索日志内容 / 字段 / 结构化数据…" class="pl-7 text-xs" />
          </div>
        </div>

        <!-- 历史文件选择 -->
        <div v-if="mode === 'file'" class="flex items-center gap-2">
          <select
            :value="selectedPath"
            class="h-8 min-w-0 flex-1 rounded-[var(--radius-control)] border border-input bg-card px-2 text-xs text-foreground"
            @change="selectFile(($event.target as HTMLSelectElement).value)"
          >
            <option value="" disabled>选择一次构建记录…</option>
            <option v-for="f in files" :key="f.path" :value="f.path">
              {{ fileTime(f) }} · {{ f.voice_code || "voice" }} · {{ f.lines }} 条 ·
              {{ f.finished ? (f.error_count ? `失败/含 ${f.error_count} 错误` : "完成") : "未完成" }}
            </option>
          </select>
          <Badge v-if="!files.length && !loadingFiles" variant="secondary">尚无历史日志</Badge>
        </div>
      </div>

      <p v-if="loadError" class="rounded-[var(--radius-card)] border border-destructive/40 bg-destructive-soft px-3 py-2 text-xs text-destructive">
        {{ loadError }}
      </p>

      <!-- 日志流 -->
      <div class="enter-stagger overflow-hidden rounded-[var(--radius-card)] border border-border bg-card" style="--stagger-i: 2">
        <div class="flex items-center justify-between border-b border-border px-3 py-1.5 text-2xs text-faint-foreground">
          <span class="flex items-center gap-1.5">
            <FileText class="size-3" />
            {{ mode === "live" ? "本会话实时日志" : selectedFile?.name || "历史日志" }}
            <span class="tnum">（{{ filtered.length }} 条匹配）</span>
          </span>
          <div class="flex items-center gap-2">
            <span v-if="hiddenCount" class="text-warning">仅显示最近 {{ RENDER_LIMIT }} 条，更早 {{ hiddenCount }} 条未渲染</span>
            <button
              type="button"
              class="transi-fast hover:text-foreground"
              :class="autoScroll ? 'text-primary' : ''"
              @click="autoScroll = !autoScroll"
            >
              {{ autoScroll ? "跟随最新" : "已暂停跟随" }}
            </button>
          </div>
        </div>

        <div
          ref="listEl"
          class="max-h-[calc(100vh-300px)] min-h-[280px] overflow-y-auto font-mono text-2xs leading-relaxed"
          @scroll.passive="onScroll"
        >
          <p v-if="mode === 'file' && page && page.skipped" class="border-b border-border-subtle px-3 py-1.5 text-warning">
            文件共 {{ page.total }} 行，仅载入最后 {{ page.records.length }} 行
          </p>

          <p v-if="!visibleRows.length" class="px-3 py-10 text-center text-xs text-faint-foreground">
            {{
              mode === "live"
                ? logs.hasSession
                  ? "当前筛选条件下没有日志"
                  : "本次会话还没有构建记录 —— 去向导页发起一次离线包制作即可看到全过程"
                : files.length
                  ? "当前筛选条件下没有日志"
                  : "尚无历史构建日志 —— 首次制作离线包后会自动写入"
            }}
          </p>

          <div
            v-for="r in visibleRows"
            :key="r.key"
            class="group flex items-start gap-2 border-b border-border-subtle px-3 py-1 hover:bg-accent/40"
          >
            <span class="w-14 shrink-0 select-none text-faint-foreground tnum">{{ elapsedText(r.elapsed_ms) }}</span>
            <span class="w-14 shrink-0 select-none text-faint-foreground tnum" :title="r.ts">{{ localTime(r.ts) }}</span>
            <span
              class="w-14 shrink-0 select-none text-2xs"
              :class="levelClass(r.level)"
            >{{ r.kind === "stage" ? "阶段" : r.level === "error" ? "错误" : r.level === "warn" ? "警告" : kindLabel(r.kind) }}</span>
            <div class="min-w-0 flex-1">
              <p class="whitespace-pre-wrap break-words" :class="levelClass(r.level)">{{ r.message }}</p>
              <button
                v-if="r.detail && Object.keys(r.detail).length"
                type="button"
                class="mt-0.5 text-2xs text-primary opacity-0 transi-fast group-hover:opacity-100"
                @click="toggleDetail(r.key)"
              >
                {{ expanded.has(r.key) ? "收起结构化数据" : "展开结构化数据" }}
              </button>
              <pre
                v-if="expanded.has(r.key) && r.detail"
                class="mt-1 overflow-x-auto rounded-[var(--radius-control)] border border-border bg-surface-secondary p-2 text-2xs text-muted-foreground"
              >{{ JSON.stringify(r.detail, null, 2) }}</pre>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 右栏：统计与位置 -->
    <AppInspector>
      <section class="enter-stagger space-y-2" style="--stagger-i: 1">
        <div class="flex items-center gap-1.5 border-b border-border pb-2 text-2xs font-semibold text-muted-foreground">
          <Info class="size-3.5" /> 当前来源
        </div>
        <div class="space-y-1.5 rounded-[var(--radius-card)] border border-border bg-surface-secondary p-3 text-2xs">
          <div class="flex items-center justify-between">
            <span class="text-muted-foreground">来源</span>
            <span class="font-medium text-foreground">{{ mode === "live" ? "实时会话" : "历史文件" }}</span>
          </div>
          <div class="flex items-center justify-between">
            <span class="text-muted-foreground">总条数</span>
            <span class="font-medium text-foreground tnum">{{ rows.length }}</span>
          </div>
          <div class="flex items-center justify-between">
            <span class="text-muted-foreground">错误 / 警告</span>
            <span class="tnum" :class="counts.error ? 'text-destructive' : 'text-foreground'">
              {{ counts.error }} / {{ counts.warn }}
            </span>
          </div>
          <div v-if="mode === 'live'" class="flex items-center justify-between">
            <span class="text-muted-foreground">任务</span>
            <span class="max-w-[140px] truncate text-foreground" :title="logs.taskId">{{ logs.taskId || "—" }}</span>
          </div>
          <div v-if="mode === 'file' && selectedFile" class="flex items-center justify-between">
            <span class="text-muted-foreground">耗时</span>
            <span class="text-foreground tnum">{{ selectedFile.duration_s }}s</span>
          </div>
        </div>
      </section>

      <section class="enter-stagger space-y-2" style="--stagger-i: 2">
        <div class="flex items-center gap-1.5 border-b border-border pb-2 text-2xs font-semibold text-muted-foreground">
          <Bug class="size-3.5" /> 排障提示
        </div>
        <ul class="space-y-1.5 rounded-[var(--radius-card)] border border-border bg-surface-secondary p-3 text-2xs text-muted-foreground">
          <li>· 先看级别「错误」，stderr 里的 traceback 会标为错误。</li>
          <li>· 「阶段」记录每一步边界，可判断卡在哪一环。</li>
          <li>· 微调每轮日志含 mel / kl / dur / gan / grad 分项，用于判断训练是否失衡。</li>
          <li>· 搜索框支持结构化字段（如 metrics、traceback）。</li>
        </ul>
      </section>

      <section class="enter-stagger space-y-2" style="--stagger-i: 3">
        <div class="flex items-center gap-1.5 border-b border-border pb-2 text-2xs font-semibold text-muted-foreground">
          <AlertTriangle class="size-3.5" /> 日志位置
        </div>
        <div class="rounded-[var(--radius-card)] border border-border bg-surface-secondary p-3 text-2xs">
          <p class="break-all text-muted-foreground">{{ logDir || "未获取到" }}</p>
          <button
            v-if="logDir"
            type="button"
            class="mt-1.5 text-primary transi-fast hover:underline"
            @click="copyDir"
          >
            {{ copied ? "已复制" : "复制路径" }}
          </button>
        </div>
      </section>
    </AppInspector>
  </div>
</template>
