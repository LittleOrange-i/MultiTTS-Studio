<script setup lang="ts">
import { computed, ref, watch, nextTick } from "vue";
import {
  Check,
  Loader2,
  Package,
  Hammer,
  AlertTriangle,
  Terminal,
  ChevronDown,
  ChevronRight,
} from "lucide-vue-next";
import Progress from "@/components/ui/Progress.vue";
import Badge from "@/components/ui/Badge.vue";
import Button from "@/components/ui/Button.vue";
import { cn } from "@/lib/utils";
import {
  summarizeInstallLog,
  type InstallItem,
  type InstallItemStatus,
} from "@/lib/installLog";

/**
 * L3 业务层 · InstallTaskList（v4.3 新增）
 *
 * 把 `uv`/`pip` 的流水日志渲染为**结构化任务列表**，每项一条独立进度条。
 *
 * ## 为什么替代原来的 `<pre>` 滚动块
 *
 * 原实现是一个固定高度、带滚动条的 `<pre>`，问题是：
 * 1. 用户看不到"总共要装多少、到哪一项了"；
 * 2. 安装耗时的绝大部分是逐个下载大包（torch 可达 3.2GB），却没有单项进度；
 * 3. 刷屏快、无层级，异常行淹没在正常行里。
 *
 * ## 三条行为约定（对应用户明确要求）
 *
 * 1. **单项进度条**：每个依赖项一条，状态由 `installLog.ts` 归约得出；
 *    体积已知时按体积算确定进度，未知时用不确定态（滑动色块）；
 * 2. **关闭滚动条 → 自动展开**：整体高度随内容自然增长（`max-h` 只作安全上限），
 *    不再出现内部滚动条；用户可手动折叠；
 * 3. **下载完自动收起**：`active=false`（安装结束）时自动折叠为一行摘要，
 *    需要时点开回看。
 */
const props = withDefaults(
  defineProps<{
    /** 原始日志行（来自 RuntimeEvent::Log） */
    logs: readonly string[];
    /** 是否正在安装（由 store.runtimeInstalling 驱动） */
    active?: boolean;
    /** 已知依赖清单，用于预先铺出"待办项" */
    knownPackages?: readonly string[];
    /** 安装是否成功结束（active 转 false 时由父组件传入，决定摘要措辞与配色） */
    succeeded?: boolean;
    /** 被安装的引擎展示名（摘要文案用） */
    engineLabel?: string;
    /**
     * 后端推送的**真实下载字节**（来自 `RuntimeEvent::Progress`）。
     *
     * 这是本组件的**首选**进度来源 —— 由 Rust 侧解析 uv 的
     * `Downloading X (N)` / `Downloaded X` 行还原，比按项数/按体积估算更精确，
     * 且已做单调化（不会回退）。为空时回退到 `summary.bytesPercent` 的估算值。
     */
    bytes?: { downloaded: number; total: number } | null;
    /** 后端给出的百分比（0–100）。**优先用它**而非重算，避免 total 突变导致回退 */
    percent?: number | null;
  }>(),
  { active: false, succeeded: true, engineLabel: "", bytes: null, percent: null },
);

/** 归约结果 */
const summary = computed(() =>
  summarizeInstallLog(props.logs, { knownPackages: props.knownPackages }),
);

/**
 * 进度条采用的百分比（0–100）与是否为确定态。
 *
 * 优先级：
 * 1. **后端真实字节进度**（`percent` prop）—— 最准确；
 * 2. 前端按体积/项数估算（`summary.bytesPercent`）—— 兜底；
 * 3. 都没有 → 不确定态（呼吸条）。
 */
const progressView = computed<{ percent: number; determinate: boolean; label: string }>(() => {
  const p = props.percent;
  if (p !== null && p !== undefined && props.bytes && props.bytes.total > 0) {
    return {
      percent: Math.max(0, Math.min(100, p)),
      determinate: true,
      label: `${fmtBytes(props.bytes.downloaded)} / ${fmtBytes(props.bytes.total)}`,
    };
  }
  const est = summary.value.bytesPercent;
  if (est !== null) {
    return {
      percent: est,
      determinate: true,
      // 估算值：不附字节明细，避免让人以为是精确的新鲜数据
      label: summary.value.percentByCount
        ? `${summary.value.doneCount}/${summary.value.totalCount} 项`
        : "",
    };
  }
  return { percent: 0, determinate: false, label: "" };
});

/** 字节 → 人话（与前端其它处的口径一致：KiB/MiB/GiB） */
function fmtBytes(n: number): string {
  if (!Number.isFinite(n) || n <= 0) return "0";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let v = n;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${v < 10 ? v.toFixed(1) : Math.round(v)} ${units[i]}`;
}

/** 用户手动折叠/展开（未手动操作时为 null，表示"跟随后端状态自动决定"） */
const manualOpen = ref<boolean | null>(null);

/**
 * 展开状态：
 * - 用户手动操作过 → 尊重用户选择（`manualOpen` 非 null）；
 * - 否则 → 安装中自动展开，结束后自动收起。
 *
 * 这就是"下载完自动关闭"的实现：`active` 由父组件跟随安装状态，
 * 变为 false 时自动折叠，无需额外事件。
 *
 * 注：`manualOpen` 一旦被设置就永久生效（本组件的生命周期内），
 * 因此"用户在安装中主动折叠"与"结束后主动展开"两种意图都不会被自动行为覆盖。
 */
const open = computed(() => manualOpen.value ?? props.active);

/** 仅展示"有意义的项"：过滤 raw 噪声（除非用户主动看原始日志） */
const showRaw = ref(false);

const visibleItems = computed(() => {
  const items = summary.value.items;
  if (showRaw.value) return items;
  // 默认隐藏纯噪声行，但**保留失败行**（异常必须可见）
  return items.filter((i) => i.status !== "raw");
});

const rawCount = computed(() => summary.value.items.filter((i) => i.status === "raw").length);

/** 列表容器（自动滚到底部用） */
const listEl = ref<HTMLElement | null>(null);

/**
 * 自动滚到底部 —— 只在**展开且用户没有向上翻阅**时执行。
 *
 * 简单实现"每次新日志都滚到底"会打断用户向上查看历史条目的操作，
 * 因此先判断当前是否已接近底部。
 */
watch(
  () => props.logs.length,
  async () => {
    if (!open.value) return;
    await nextTick();
    const el = listEl.value;
    if (!el) return;
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    if (nearBottom) el.scrollTop = el.scrollHeight;
  },
);

/** 状态 → 图标与文案 */
function statusMeta(status: InstallItemStatus): {
  icon: unknown;
  label: string;
  cls: string;
  spinning?: boolean;
} {
  switch (status) {
    case "pending":
      return { icon: Package, label: "待安装", cls: "text-faint-foreground" };
    case "downloading":
      return { icon: Loader2, label: "下载中", cls: "text-primary", spinning: true };
    case "downloaded":
      return { icon: Check, label: "已下载", cls: "text-success" };
    case "building":
      return { icon: Hammer, label: "构建中", cls: "text-primary", spinning: true };
    case "built":
      return { icon: Check, label: "已构建", cls: "text-success" };
    case "installing":
      return { icon: Loader2, label: "安装中", cls: "text-primary", spinning: true };
    case "installed":
      return { icon: Check, label: "已安装", cls: "text-success" };
    case "failed":
      return { icon: AlertTriangle, label: "失败", cls: "text-destructive" };
    default:
      return { icon: Terminal, label: "日志", cls: "text-faint-foreground" };
  }
}

/** 项是否已完成 */
function isDone(status: InstallItemStatus): boolean {
  return status === "downloaded" || status === "built" || status === "installed";
}

/** 项是否在进行中 */
function isRunning(status: InstallItemStatus): boolean {
  return status === "downloading" || status === "building" || status === "installing";
}

/**
 * 单项进度：
 * - 已完成 → 100（确定态）
 * - 失败 → 100 但用错误色（由 statusMeta 表达）
 * - 进行中 → 体积已知则给"该项正在下载"的不确定态（因为 uv 不报单项百分比，
 *   编造一个数字属"作假"），体积未知同样不确定态
 * - 待办 → 0
 */
function itemPercent(item: InstallItem): number {
  if (isDone(item.status) || item.status === "failed") return 100;
  return 0;
}

/** 单项是否用不确定态 */
function itemIndeterminate(item: InstallItem): boolean {
  return isRunning(item.status);
}

/** 摘要主文案 */
const summaryTitle = computed(() => {
  const s = summary.value;
  if (props.active) {
    if (s.totalCount === 0) return "正在准备安装…";
    /**
     * 有**真实字节进度**时以字节为准。
     *
     * 为什么不混用两项指标：进度条按字节，标题若按项数，会出现
     * "已完成 6/6" 配 40% 进度条这种自相矛盾的画面（实测遇到过 ——
     * `Downloaded` 标记项数与字节进度是两条不同的时间线）。
     * 同一行只讲一件事，才不会让人怀疑哪个是真的。
     */
    if (props.bytes && props.bytes.total > 0) {
      // 字节明细已由进度条下方那行承担，标题只说"在做什么"，不重复数字
      return "正在下载依赖包…";
    }
    if (s.inProgressCount > 1) {
      return `正在并行下载 ${s.inProgressCount} 项 · 已完成 ${s.doneCount}/${s.totalCount}`;
    }
    if (s.active) return `正在处理 ${s.active.name} · 已完成 ${s.doneCount}/${s.totalCount}`;
    return `安装进行中 · 已完成 ${s.doneCount}/${s.totalCount}`;
  }
  if (s.allDone) {
    return `${props.engineLabel || "运行环境"} 安装完成 · 共 ${s.totalCount} 项`;
  }
  if (s.totalCount === 0) return "安装未产生日志";
  // 结束但未全部完成：区分"安装失败"与"中途取消/部分完成"，措辞不夸大也不掩盖
  const failed = s.items.some((i) => i.status === "failed");
  if (failed) {
    return `安装失败 · 完成 ${s.doneCount}/${s.totalCount} 项（详见展开列表）`;
  }
  return `安装已结束 · 完成 ${s.doneCount}/${s.totalCount} 项`;
});

/** 摘要徽标 */
const summaryVariant = computed<"success" | "destructive" | "secondary">(() => {
  if (props.active) return "secondary";
  if (summary.value.allDone) return "success";
  return props.succeeded ? "secondary" : "destructive";
});

/** 手动切换展开（记录用户意图，此后不再跟随自动行为） */
function toggle() {
  manualOpen.value = !open.value;
}
</script>

<template>
  <div
    class="overflow-hidden rounded-[var(--radius-card)] border border-border bg-card"
    :aria-busy="active || undefined"
  >
    <!-- ── 头部：摘要 + 展开/收起（点击整行可切换） ── -->
    <button
      type="button"
      class="flex w-full items-center gap-2 px-3 py-2.5 text-left transi-feedback hover:bg-accent-subtle focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring"
      :aria-expanded="open"
      @click="toggle"
    >
      <!-- 状态图标：进行中转圈 / 完成后对勾 / 失败警告 -->
      <Loader2
        v-if="active"
        class="size-4 shrink-0 animate-spin text-primary"
        aria-hidden="true"
      />
      <Check v-else-if="summary.allDone" class="size-4 shrink-0 text-success" aria-hidden="true" />
      <AlertTriangle
        v-else
        class="size-4 shrink-0"
        :class="succeeded ? 'text-faint-foreground' : 'text-destructive'"
        aria-hidden="true"
      />

      <span class="min-w-0 flex-1 truncate text-xs font-medium text-foreground">
        {{ summaryTitle }}
      </span>

      <!--
        徽标：显示**已完成项数**（不显示百分比 —— 百分比已在进度条下方那行给出，
        同一屏出现两个 24% 是多余的）。
        失败态不显示：此时用户关心的是"哪一步错了"，数字只会误导。
      -->
      <Badge
        v-if="active || summary.allDone"
        variant="secondary"
        class="tnum shrink-0"
        :title="`已完成 ${summary.doneCount}/${summary.totalCount} 项`"
      >
        {{ summary.doneCount }}/{{ summary.totalCount }} 项
      </Badge>
      <Badge :variant="summaryVariant" class="shrink-0">
        {{ active ? "进行中" : summary.allDone ? "已完成" : "已结束" }}
      </Badge>

      <component
        :is="open ? ChevronDown : ChevronRight"
        class="size-4 shrink-0 text-faint-foreground"
        aria-hidden="true"
      />
    </button>

    <!-- ── 总体进度条 ──
         优先用后端真实字节进度（确定态 + 字节明细）；
         后端没给时回退前端估算；两者都无才用不确定态。
         字节明细只在条下方显示一次（标题里不再重复，避免同一信息出现两遍） -->
    <div v-if="active" class="space-y-1 px-3 pb-2">
      <Progress
        :model-value="progressView.percent"
        :indeterminate="!progressView.determinate"
        status="running"
      />
      <div
        v-if="progressView.determinate && progressView.label"
        class="flex items-center justify-between text-2xs text-faint-foreground"
      >
        <span class="tnum">{{ progressView.label }}</span>
        <span class="tnum">{{ progressView.percent.toFixed(0) }}%</span>
      </div>
    </div>

    <!-- ── 展开区：任务列表（自动展开，无内部滚动条） ── -->
    <Transition name="expand">
      <div v-if="open" class="border-t border-border-subtle">
        <!-- 任务列表：高度随内容自然增长（max-h 仅作极端情况的安全上限） -->
        <ul
          ref="listEl"
          class="max-h-[420px] overflow-y-auto px-3 py-2"
          aria-label="安装任务列表"
        >
          <!-- 空状态 -->
          <li v-if="!visibleItems.length" class="py-3 text-center text-2xs text-muted-foreground">
            {{ active ? "正在准备…" : "没有可展示的安装项" }}
          </li>

          <li
            v-for="(item, idx) in visibleItems"
            :key="`${item.key}-${idx}`"
            class="space-y-1 py-1.5"
          >
            <!-- 行：状态图标 + 名称 + 体积 + 状态文案 -->
            <div class="flex items-center gap-2">
              <component
                :is="statusMeta(item.status).icon"
                class="size-3.5 shrink-0"
                :class="[
                  statusMeta(item.status).cls,
                  statusMeta(item.status).spinning && 'animate-spin',
                ]"
                aria-hidden="true"
              />
              <span
                class="min-w-0 flex-1 truncate text-xs"
                :class="isDone(item.status) ? 'text-muted-foreground' : 'text-foreground'"
                :title="item.name"
              >
                {{ item.name }}
              </span>
              <span v-if="item.size" class="tnum shrink-0 text-2xs text-faint-foreground">
                {{ item.size }}
              </span>
              <span
                class="shrink-0 text-2xs"
                :class="statusMeta(item.status).cls"
              >
                {{ statusMeta(item.status).label }}
              </span>
            </div>

            <!--
              单项进度条（语义分层：**粗细 + 颜色双重区分**）：
              - 进行中 → h-1 + 满饱和品牌色（"在动、要注意"）
              - 已完成 → h-0.5 + **中性灰**（读作"已归档"，而非"进度满"）
              - 失败 → h-0.5 + 红
              注：进度条**不表达具体百分比**（uv 不报单项进度，编造数字属"作假"），
              只表达"进行中 / 已完成"这一状态事实。
              ⚠️ 已完成项**不能用满格的绿色** —— 它上方就是总进度条（可能只有 24%），
              一排满格绿条与"24%"并列会被读成"这些项各自 100% 完成"，
              与总进度自相矛盾。中性灰明确表示"这一项结束了"，不承担进度语义。
              实现上走 Progress 的 `disabled` 属性（其语义正是"填充转中性灰"），
              而不是覆写 class —— 填充色的类与 `barColor` 同权重，靠 class 覆盖不可靠。
            -->
            <Progress
              v-if="item.status !== 'pending'"
              :model-value="itemPercent(item)"
              :indeterminate="itemIndeterminate(item)"
              :disabled="isDone(item.status)"
              :class="cn(isDone(item.status) || item.status === 'failed' ? 'h-0.5' : 'h-1', item.status === 'failed' && '[&>div]:!bg-destructive')"
            />
          </li>
        </ul>

        <!-- 底部：原始日志开关（默认隐藏噪声行，需要时展开看全量） -->
        <div
          v-if="rawCount > 0 || logs.length > 0"
          class="flex items-center justify-between gap-2 border-t border-border-subtle px-3 py-2"
        >
          <span class="text-2xs text-faint-foreground">
            <template v-if="rawCount > 0">
              已隐藏 {{ rawCount }} 行无关输出
            </template>
            <template v-else> 共 {{ logs.length }} 行日志 </template>
          </span>
          <Button size="sm" variant="text" @click="showRaw = !showRaw">
            <Terminal class="size-3" />
            {{ showRaw ? "隐藏原始日志" : "查看原始日志" }}
          </Button>
        </div>

        <!-- 原始日志（可选查看；仍不使用内部滚动条，与列表共用自然滚动） -->
        <pre
          v-if="showRaw"
          class="border-t border-border-subtle bg-muted px-3 py-2 font-mono text-2xs leading-relaxed text-faint-foreground"
          >{{ logs.join("\n") }}</pre
        >
      </div>
    </Transition>
  </div>
</template>

<style scoped>
/* 展开/收起：只做透明度 + 高度过渡，120ms（TDesign 克制动效） */
.expand-enter-active,
.expand-leave-active {
  transition:
    opacity var(--dur-base) var(--ease-fluent),
    max-height var(--dur-slow, 280ms) var(--ease-fluent);
  overflow: hidden;
}
.expand-enter-from,
.expand-leave-to {
  opacity: 0;
  max-height: 0;
}
.expand-enter-to,
.expand-leave-from {
  opacity: 1;
  max-height: 2000px;
}

/* 尊重系统"减少动态效果" */
@media (prefers-reduced-motion: reduce) {
  .expand-enter-active,
  .expand-leave-active {
    transition: none;
  }
}
</style>
