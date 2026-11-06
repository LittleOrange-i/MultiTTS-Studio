<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import { AlertTriangle, CheckCircle2, Copy, Info, RefreshCw, XCircle } from "lucide-vue-next";
import Card from "@/components/ui/Card.vue";
import Button from "@/components/ui/Button.vue";
import Badge from "@/components/ui/Badge.vue";
import { isTauri, fetchRuntimeDiagnostics, type RuntimeDiagnostics } from "@/api";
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
/** 运行时诊断（主要是"是否管理员运行"）—— 决定能否排除权限拦截 */
const diag = ref<RuntimeDiagnostics | null>(null);

onMounted(async () => {
  log("init", `Tauri 运行时 = ${isTauri()}`);
  diag.value = await fetchRuntimeDiagnostics();
  if (diag.value) {
    log("init", `管理员运行 = ${diag.value.elevated}（true 会因 UIPI 阻断拖放）`);
  }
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
 *
 * 判定顺序按"证据强度"排列：先看有没有事件到达（通路正常），
 * 再看有没有环境性阻断（权限），最后才给"等拖拽"。
 */
const verdict = computed<{ level: "ok" | "warn" | "bad" | "idle"; title: string; detail: string }>(
  () => {
    const noEvents = totalDom.value === 0 && totalNative.value === 0;

    // ① 原生事件到达 → 通路正常
    if (nativeCounts.value.enter > 0 || nativeCounts.value.drop > 0) {
      return {
        level: "ok",
        title: "拖放通路正常（系统层事件已到达）",
        detail:
          `收到原生 enter=${nativeCounts.value.enter} / drop=${nativeCounts.value.drop} 事件。` +
          "即使拖拽过程中光标显示 🚫，只要放下时这里计数增加，功能就是正常的。",
      };
    }

    // ② HTML5 事件到达且读到文件 → 通路正常
    if (totalDom.value > 0 && domSawFiles.value > 0) {
      return {
        level: "ok",
        title: "拖放通路正常（HTML5 事件已到达）",
        detail: `收到 DOM 事件 ${totalDom.value} 次，读到 ${domSawFiles.value} 个文件。`,
      };
    }

    // ③ HTML5 有事件但读不到文件
    if (totalDom.value > 0) {
      return {
        level: "warn",
        title: "收到拖拽事件，但读不到文件列表",
        detail: `dataTransfer.types=[${domTypes.value.join(",")}]。拖的可能是非文件内容（文本/链接/压缩包内条目）。`,
      };
    }

    // ④ 已订阅、但拖过之后什么都没有 → 环境性阻断
    if (subscribed.value && noEvents && dragged.value) {
      if (diag.value?.elevated) {
        return {
          level: "bad",
          title: "确认是系统权限拦截（应用以管理员运行）",
          detail:
            "Windows 的 UIPI 会阻断从普通权限窗口（资源管理器）到管理员窗口的拖放，" +
            "事件在进入应用之前就被系统拦掉了，**任何代码都无法绕过**。",
        };
      }
      return {
        level: "bad",
        title: "拖放被系统层拦截",
        detail:
          "三层都没有收到事件，说明系统在应用之前就拦截了拖放。" +
          "常见原因：以管理员运行（UIPI）、安全软件拦截、或远程桌面/虚拟机环境。",
      };
    }

    return {
      level: "idle",
      title: "等待拖拽…",
      detail: "把任意文件拖到上面的框里（即使显示 🚫 也请放下），这里会自动给出结论。",
    };
  },
);

/** 是否已成功订阅原生事件（没订阅就没资格判定"被系统拦截"） */
const subscribed = computed(() => logs.value.some((l) => l.includes("已订阅原生")));

/** 用户是否真的拖过一次（用"最近一次拖拽时间"近似：有任一日志含拖拽关键词） */
const dragged = computed(() =>
  logs.value.some((l) => /拖|drag|enter|over|drop|leave/i.test(l) && !l.includes("init")),
);

function copyAll() {
  const text = [
    "=== MultiTTS Studio 拖放诊断 ===",
    `时间: ${new Date().toISOString()}`,
    `Tauri: ${isTauri()}`,
    `管理员运行: ${diag.value?.elevated ?? "(未知)"}`,
    `操作系统: ${diag.value?.os ?? "(未知)"}`,
    `UA: ${navigator.userAgent}`,
    `DOM 计数: ${JSON.stringify(domCounts.value)}`,
    `原生计数: ${JSON.stringify(nativeCounts.value)}`,
    `DOM 读到的文件数: ${domSawFiles.value}`,
    `DOM types: ${JSON.stringify(domTypes.value)}`,
    `结论: ${verdict.value.title}`,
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
          verdict.level === 'bad' && 'border-destructive-line bg-destructive-soft',
        )
      "
    >
      <div class="flex items-start gap-2.5">
        <CheckCircle2 v-if="verdict.level === 'ok'" class="mt-0.5 size-4 shrink-0 text-success" />
        <AlertTriangle
          v-else-if="verdict.level === 'warn'"
          class="mt-0.5 size-4 shrink-0 text-warning"
        />
        <XCircle v-else-if="verdict.level === 'bad'" class="mt-0.5 size-4 shrink-0 text-destructive" />
        <Info v-else class="mt-0.5 size-4 shrink-0 text-faint-foreground" />
        <div class="min-w-0 flex-1 space-y-1.5">
          <div class="text-sm font-semibold text-foreground">{{ verdict.title }}</div>
          <p v-if="verdict.detail" class="text-2xs text-muted-foreground">{{ verdict.detail }}</p>

          <!-- 已确认是权限拦截 → 给可执行的出路 -->
          <div
            v-if="verdict.level === 'bad'"
            class="space-y-1.5 rounded-[var(--radius-control)] border border-border bg-card px-2.5 py-2"
          >
            <div class="text-2xs font-medium text-foreground">怎么办？</div>
            <ul class="ml-4 list-disc space-y-0.5 text-2xs text-muted-foreground">
              <li>
                <span class="text-foreground">改用「选择文件」按钮</span>
                —— 它随时可用，不受拖放限制
              </li>
              <li v-if="diag?.elevated">
                关闭应用后**以普通权限**重新打开（当前是管理员运行，这是被拦的主因）
              </li>
              <li>若在远程桌面 / 虚拟机里使用，拖放可能被环境限制</li>
            </ul>
          </div>
        </div>
      </div>
    </Card>

    <!-- 环境信息 -->
    <Card v-if="diag" class="p-4">
      <div class="mb-2 text-sm font-semibold text-foreground">运行环境</div>
      <table class="w-full text-2xs">
        <tbody>
          <tr class="border-b border-border-subtle">
            <td class="py-1 text-muted-foreground">管理员运行</td>
            <td class="py-1 text-right">
              <span :class="diag.elevated ? 'font-medium text-warning' : 'text-success'">
                {{ diag.elevated ? "是（会导致拖放被系统拦截）" : "否" }}
              </span>
            </td>
          </tr>
          <tr class="border-b border-border-subtle">
            <td class="py-1 text-muted-foreground">操作系统</td>
            <td class="py-1 text-right">{{ diag.os }}</td>
          </tr>
          <tr>
            <td class="py-1 text-muted-foreground">数据目录</td>
            <td class="py-1 text-right break-all">{{ diag.app_data_dir }}</td>
          </tr>
        </tbody>
      </table>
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
