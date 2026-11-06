<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import { AlertTriangle, CheckCircle2, Copy, Info, RefreshCw, XCircle } from "lucide-vue-next";
import Card from "@/components/ui/Card.vue";
import Button from "@/components/ui/Button.vue";
import Badge from "@/components/ui/Badge.vue";
import { isTauri } from "@/api";
import { onFileDrop, type FileDropEvent } from "@/api/dialog";
import { cn } from "@/lib/utils";

/**
 * 拖放诊断探针（开发工具，非产品功能）。
 *
 * ## 为什么需要它
 *
 * Windows 上「拖拽显示 🚫」有**多个互不相干的原因**，只看现象无法定位：
 *
 * 1. `dragDropEnabled: true`（Tauri 默认）会撤销 WebView2 的 drop target
 *    → 页面内 HTML5 的 `dragover`/`drop` **完全不触发**（官方确认，且维护者
 *    标记为不会修复：Windows 无法同时支持两种拖放）；
 * 2. 原生 OLE 目标只认 `CF_HDROP`，读不到时 wry **不设置光标效果**
 *    → 保持 🚫（`DROPEFFECT_NONE`）。常见成因是**权限不对等**：
 *    应用以管理员运行，而资源管理器是普通权限，Windows 的 UIPI 会直接拦截拖放；
 * 3. 前端订阅时机/路由问题导致原生事件没接上。
 *
 * 本探针把三层证据**同时记录**，并直接给出结论，不用人去比对数字。
 *
 * ## 用法
 *
 * 打开本页 → 拖一个文件进框 → 看「结论」。若仍显示 🚫 但下方三层都没记录，
 * 就是问题 2（权限/系统层拦截），代码无法解决，只能改用「选择文件」。
 */
const dragging = ref(false);
const domCounts = ref({ enter: 0, over: 0, leave: 0, drop: 0 });
const nativeCounts = ref({ enter: 0, over: 0, leave: 0, drop: 0 });
/** DOM 层是否读到过文件（能读到 = HTML5 通路可用） */
const domSawFiles = ref(0);
const domTypes = ref<string[]>([]);
const logs = ref<string[]>([]);
const copied = ref(false);

function log(tag: string, text: string) {
  const t = new Date().toISOString().slice(11, 23);
  logs.value.unshift(`[${t}] ${tag.padEnd(14)} ${text}`);
  if (logs.value.length > 200) logs.value.pop();
}

/** DOM 层事件（HTML5 拖放） */
function domHandler(ev: DragEvent) {
  // 必须 preventDefault，否则浏览器不认为这是有效放置目标（但这只影响 DOM 层）
  ev.preventDefault();
  // DOM 事件名带 drag 前缀，计数键去掉前缀（与原生层对齐，便于对照）
  const map: Record<string, keyof typeof domCounts.value> = {
    dragenter: "enter",
    dragover: "over",
    dragleave: "leave",
    drop: "drop",
  };
  const key = map[ev.type];
  if (!key) return;
  domCounts.value[key] += 1;
  const dt = ev.dataTransfer;
  if (dt) {
    domTypes.value = [...(dt.types || [])];
    if (dt.files?.length) domSawFiles.value = dt.files.length;
  }
  if (key === "enter" || key === "over") dragging.value = true;
  if (key === "leave" || key === "drop") dragging.value = false;
  log(
    `DOM ${ev.type}`,
    dt ? `types=[${domTypes.value.join(",")}] files=${dt.files?.length ?? 0}` : "(无 dataTransfer)",
  );
}

let unlisten: (() => void) | null = null;
onMounted(async () => {
  log("init", `Tauri 运行时 = ${isTauri()}`);
  unlisten = await onFileDrop((e: FileDropEvent) => {
    nativeCounts.value[e.type] += 1;
    const paths = "paths" in e ? `paths=${JSON.stringify(e.paths)}` : "";
    log(`原生 ${e.type}`, paths || "(无路径)");
    if (e.type === "enter" || e.type === "over") dragging.value = true;
    if (e.type === "leave" || e.type === "drop") dragging.value = false;
  });
  log("init", unlisten ? "已订阅原生拖放事件" : "未订阅（非 Tauri 环境）");
});

onUnmounted(() => unlisten?.());

const totalDom = computed(() =>
  Object.values(domCounts.value).reduce((a, b) => a + b, 0),
);
const totalNative = computed(() =>
  Object.values(nativeCounts.value).reduce((a, b) => a + b, 0),
);

/**
 * 自动结论 —— 用户不需要理解原理，看这一行就够。
 */
const verdict = computed<{ level: "ok" | "warn" | "bad" | "idle"; text: string; detail: string }>(
  () => {
    if (totalDom.value === 0 && totalNative.value === 0) {
      return {
        level: "idle",
        text: "等待拖拽…",
        detail: "把任意文件拖到上面的框里，这里会自动给出结论。",
      };
    }
    // 原生事件到达 → 通路正常
    if (nativeCounts.value.enter > 0 || nativeCounts.value.drop > 0) {
      return {
        level: "ok",
        text: "拖放通路正常（原生事件已到达）",
        detail: `收到原生 enter=${nativeCounts.value.enter} / drop=${nativeCounts.value.drop} 事件。若界面仍显示 🚫，那是 Windows 在拖拽过程中的光标反馈（DropEffect），不影响实际放下——放下时会正常触发 drop。`,
      };
    }
    // DOM 事件到达且有文件 → HTML5 通路可用
    if (totalDom.value > 0 && domSawFiles.value > 0) {
      return {
        level: "ok",
        text: "拖放通路正常（HTML5 事件已到达）",
        detail: `收到 DOM 事件 ${totalDom.value} 次，读到 ${domSawFiles.value} 个文件。`,
      };
    }
    // DOM 有事件但读不到文件
    if (totalDom.value > 0) {
      return {
        level: "warn",
        text: "HTML5 事件到达但读不到文件列表",
        detail: `types=[${domTypes.value.join(",")}]。拖的可能是非文件内容（如文本/链接/压缩包内条目），或被系统过滤了。`,
      };
    }
    return {
      level: "idle",
      text: "等待拖拽…",
      detail: "",
    };
  },
);

/** 拖了但什么都没有 → 系统层拦截（权限等），代码无法解决 */
const systemBlocked = computed(
  () =>
    totalDom.value === 0 &&
    totalNative.value === 0 &&
    Object.values(nativeCounts.value).every((v) => v === 0) &&
    dragging.value === false &&
    logs.value.some((l) => l.includes("已订阅")) === true,
);

function copyAll() {
  const text = [
    "=== MultiTTS Studio 拖放诊断 ===",
    `时间: ${new Date().toISOString()}`,
    `Tauri: ${isTauri()}`,
    `UA: ${navigator.userAgent}`,
    `DOM 计数: ${JSON.stringify(domCounts.value)}`,
    `原生计数: ${JSON.stringify(nativeCounts.value)}`,
    `DOM 读到的文件数: ${domSawFiles.value}`,
    `DOM types: ${JSON.stringify(domTypes.value)}`,
    `结论: ${verdict.value.text}`,
    "",
    "--- 事件明细 ---",
    ...logs.value,
  ].join("\n");
  navigator.clipboard.writeText(text).then(() => {
    copied.value = true;
    setTimeout(() => (copied.value = false), 2000);
  });
}

function reset() {
  domCounts.value = { enter: 0, over: 0, leave: 0, drop: 0 };
  nativeCounts.value = { enter: 0, over: 0, leave: 0, drop: 0 };
  domSawFiles.value = 0;
  domTypes.value = [];
  logs.value = [];
  log("reset", "已清空");
}
</script>

<template>
  <div class="mx-auto max-w-3xl space-y-4 p-6">
    <div class="flex items-center gap-2">
      <h1 class="font-display text-lg font-semibold text-foreground">拖放诊断</h1>
      <Badge variant="secondary">开发工具</Badge>
    </div>
    <p class="text-sm text-muted-foreground">
      把任意文件拖到下面的框里 —— 三层证据会同时记录，并自动给出结论。
    </p>

    <!-- 拖放区 -->
    <div
      class="flex flex-col items-center justify-center gap-2 rounded-[var(--radius-card)] border-[1.5px] border-dashed p-10 text-center transi-feedback"
      :class="dragging ? 'border-primary bg-primary-soft' : 'border-border-strong bg-card'"
      @dragenter="domHandler"
      @dragover="domHandler"
      @dragleave="domHandler"
      @drop="domHandler"
    >
      <p class="text-sm font-medium text-foreground">拖文件到这里</p>
      <p class="text-2xs text-faint-foreground">
        即使显示 🚫 也请继续放下 —— 放下动作本身会记录
      </p>
    </div>

    <!-- 自动结论 -->
    <Card
      class="p-4"
      :class="
        cn(
          verdict.level === 'ok' && 'border-success-line bg-success-soft',
          verdict.level === 'warn' && 'border-warning-line bg-warning-soft',
        )
      "
    >
      <div class="flex items-start gap-2.5">
        <CheckCircle2 v-if="verdict.level === 'ok'" class="mt-0.5 size-4 shrink-0 text-success" />
        <AlertTriangle v-else-if="verdict.level === 'warn'" class="mt-0.5 size-4 shrink-0 text-warning" />
        <Info v-else class="mt-0.5 size-4 shrink-0 text-faint-foreground" />
        <div class="min-w-0 flex-1 space-y-1.5">
          <div class="text-sm font-semibold text-foreground">{{ verdict.text }}</div>
          <p v-if="verdict.detail" class="text-2xs text-muted-foreground">{{ verdict.detail }}</p>

          <!-- 系统层拦截的额外说明（这种情况代码无法解决） -->
          <div
            v-if="systemBlocked"
            class="space-y-1.5 rounded-[var(--radius-control)] border border-warning-line bg-card px-2.5 py-2"
          >
            <div class="flex items-center gap-1.5 text-2xs font-medium text-warning">
              <XCircle class="size-3" /> 三层都没有记录 → 拖放被系统层拦截
            </div>
            <p class="text-2xs text-muted-foreground">
              Windows 在拖拽进入窗口**之前**就拦截了（常见原因：应用以管理员身份运行，
              而资源管理器是普通权限，UIPI 会阻断跨权限拖放）。
              这种情况**代码层面无法绕过**，请：
            </p>
            <ul class="ml-4 list-disc space-y-0.5 text-2xs text-muted-foreground">
              <li>改用「选择文件」按钮（始终可用）</li>
              <li>或关闭应用后以**普通权限**重新打开，再试拖拽</li>
            </ul>
          </div>
        </div>
      </div>
    </Card>

    <!-- 三层证据 -->
    <div class="grid gap-3 md:grid-cols-2">
      <Card class="p-4">
        <div class="mb-2 text-sm font-semibold text-foreground">DOM 层（HTML5 拖放）</div>
        <table class="w-full text-2xs">
          <tbody>
            <tr v-for="(v, k) in domCounts" :key="k" class="border-b border-border-subtle">
              <td class="py-1 text-muted-foreground">{{ k }}</td>
              <td class="py-1 text-right tnum">
                <span :class="v > 0 ? 'text-success font-medium' : 'text-faint-foreground'">{{ v }}</span>
              </td>
            </tr>
            <tr>
              <td class="py-1 text-muted-foreground">读到的文件数</td>
              <td class="py-1 text-right tnum">
                <span :class="domSawFiles > 0 ? 'text-success font-medium' : 'text-faint-foreground'">
                  {{ domSawFiles }}
                </span>
              </td>
            </tr>
          </tbody>
        </table>
      </Card>

      <Card class="p-4">
        <div class="mb-2 text-sm font-semibold text-foreground">原生层（Tauri 事件）</div>
        <table class="w-full text-2xs">
          <tbody>
            <tr v-for="(v, k) in nativeCounts" :key="k" class="border-b border-border-subtle">
              <td class="py-1 text-muted-foreground">{{ k }}</td>
              <td class="py-1 text-right tnum">
                <span :class="v > 0 ? 'text-success font-medium' : 'text-faint-foreground'">{{ v }}</span>
              </td>
            </tr>
          </tbody>
        </table>
      </Card>
    </div>

    <!-- 明细 -->
    <Card class="p-4">
      <div class="mb-2 flex items-center justify-between">
        <span class="text-sm font-semibold text-foreground">事件明细</span>
        <div class="flex items-center gap-2">
          <Button size="sm" variant="outline" @click="copyAll">
            <Copy class="size-3.5" /> {{ copied ? "已复制" : "复制诊断结果" }}
          </Button>
          <Button size="sm" variant="text" @click="reset">
            <RefreshCw class="size-3.5" /> 清空
          </Button>
        </div>
      </div>
      <pre
        class="max-h-72 overflow-auto rounded-[var(--radius-control)] border border-border bg-muted p-2 font-mono text-2xs leading-relaxed text-faint-foreground"
        >{{ logs.length ? logs.join("\n") : "（等待事件…）" }}</pre
      >
    </Card>

    <p class="text-2xs text-faint-foreground">
      提示：把「复制诊断结果」的内容发我，即可定位到具体是哪一层被拦截。
    </p>
  </div>
</template>
