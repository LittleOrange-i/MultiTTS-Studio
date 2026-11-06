<script setup lang="ts">

/**
 * 组件名必须与路由 `name` 一致 —— `App.vue` 的 `<KeepAlive :include>` 按
 * **组件名**匹配，而本项目路由用懒加载（`() => import(...)`），
 * 组件名由文件名推导、打包后可能被压缩，不可靠。显式声明最稳。
 *
 * 该页在路由表里声明了 `meta.keepAlive`，故会被缓存：切走再回来**恢复现场**。
 */
defineOptions({ name: "proxy" });

import { computed, ref, watch } from "vue";
import { toast } from "vue-sonner";
import {
  Globe,
  ShieldCheck,
  ShieldOff,
  Zap,
  Info,
  CheckCircle2,
  XCircle,
  Loader2,
  RefreshCw,
  Download,
  AlertTriangle,
} from "lucide-vue-next";
import { useAppStore } from "@/stores/app";
import { testProxy, fetchProxyTestUrl, type DownloadMirror, type ProxyTestResult } from "@/api";
import Card from "@/components/ui/Card.vue";
import Button from "@/components/ui/Button.vue";
import Badge from "@/components/ui/Badge.vue";
import Input from "@/components/ui/Input.vue";
import { cn } from "@/lib/utils";

/**
 * 代理配置页（v4.2 新增）
 *
 * ## 为什么独立成页
 *
 * 此前代理设置挤在「设置 → 网络」卡片里，与引擎管理、设备信息、外观等混在一页，
 * 且**没有总开关** —— 用户没开系统代理，却被自动指向 `127.0.0.1:28080`。
 * 现把代理的全部配置（总开关 / 系统代理 / 端口自动探测 / 手动地址 / 连通性测试）
 * 收拢到本页，设置页只留一个入口。
 *
 * ## 设计原则
 *
 * 1. **不替用户做决定**：总开关默认关闭，关闭时完全不使用任何代理；
 * 2. **可解释**：明确展示"当前走的是哪条路径"（手动/环境变量/系统/自动探测）；
 * 3. **可验证**：提供真实连通性测试，对**当前镜像的目标源**发请求，
 *    让用户自己确认代理到底有没有生效。
 */
const store = useAppStore();

// ── 本地草稿态 ──
const proxyDraft = ref("");
const proxySaving = ref(false);
/** 测试目标 URL（默认取当前镜像端点，可手改） */
const testUrl = ref("");
const testUrlLoading = ref(false);
const testing = ref(false);
const testResult = ref<ProxyTestResult | null>(null);

/** 切换总开关时的 loading（避免连点） */
const togglingEnable = ref(false);
const togglingSystem = ref(false);
const togglingDetect = ref(false);

const enabled = computed(() => store.settings.proxy_enabled);
const resolution = computed(() => store.proxyResolution);
/** 三个开关的当前值（提取为 computed，模板里只读这些派生量） */
const useSystemProxy = computed(() => store.settings.use_system_proxy);
const autoDetectProxy = computed(() => store.settings.auto_detect_proxy);

/** 来源标签（人话） */
const sourceLabel = computed(() => {
  const map: Record<string, string> = {
    manual: "手动填写",
    env: "环境变量",
    system: "系统代理",
    "auto-detect": "端口自动探测",
    disabled: "总开关已关闭",
    none: "未找到可用配置",
  };
  return map[resolution.value.source] ?? resolution.value.source;
});

/** 当前生效代理的展示文案 */
const effectiveText = computed(() => {
  if (!enabled.value) return "直连（代理总开关已关闭）";
  return resolution.value.effective ?? "直连（未找到可用代理配置）";
});

/** 是否有一个真正生效的代理地址 */
const hasEffective = computed(() => Boolean(resolution.value.effective));

const currentMirrorName = computed(
  () => MIRRORS.find((m) => m.id === store.settings.download_mirror)?.label ?? "当前镜像",
);

/** 下载镜像选项（原在设置页引擎中心，此处保留同一份定义用于说明"测试目标"） */
const MIRRORS: { id: DownloadMirror; label: string }[] = [
  { id: "modelscope", label: "魔搭社区" },
  { id: "huggingface", label: "HuggingFace" },
  { id: "hf-mirror", label: "hf-mirror" },
];

/** 同步手动地址草稿 */
watch(
  () => store.settings.proxy_url,
  (value) => {
    proxyDraft.value = value ?? "";
  },
  { immediate: true },
);

/** 载入默认测试地址（当前镜像的真实端点） */
async function loadTestUrl() {
  testUrlLoading.value = true;
  const url = await fetchProxyTestUrl();
  testUrlLoading.value = false;
  if (url) testUrl.value = url;
}

// 首次进入时拉取默认测试地址
void loadTestUrl();
// 镜像变化后测试目标应跟着变（用户下载的就是这个源）
watch(
  () => store.settings.download_mirror,
  () => void loadTestUrl(),
);

/** 切换总开关 */
async function toggleEnabled() {
  togglingEnable.value = true;
  const err = await store.setProxyEnabled(!enabled.value);
  togglingEnable.value = false;
  testResult.value = null; // 配置变了，旧的测试结论作废
  if (err) toast.error(err);
  else toast.success(enabled.value ? "代理已开启" : "代理已关闭，所有请求直连");
}

/** 切换「自动使用系统代理」 */
async function toggleSystemProxy() {
  togglingSystem.value = true;
  const err = await store.setProxy(store.settings.proxy_url, !store.settings.use_system_proxy);
  togglingSystem.value = false;
  testResult.value = null;
  if (err) toast.error(err);
}

/** 切换「自动探测本机端口」 */
async function toggleAutoDetect() {
  togglingDetect.value = true;
  const err = await store.setAutoDetectProxy(!store.settings.auto_detect_proxy);
  togglingDetect.value = false;
  testResult.value = null;
  if (err) toast.error(err);
}

/** 保存手动代理地址 */
async function saveProxy() {
  proxySaving.value = true;
  const err = await store.setProxy(proxyDraft.value.trim() || null, store.settings.use_system_proxy);
  proxySaving.value = false;
  testResult.value = null;
  if (err) toast.error(err);
  else toast.success("手动代理地址已保存");
}

/** 执行真实连通性测试 */
async function runTest() {
  const url = testUrl.value.trim();
  if (!url) {
    toast.warning("请先填写要测试的目标地址");
    return;
  }
  testing.value = true;
  testResult.value = null;
  try {
    testResult.value = await testProxy(url);
    if (testResult.value.ok) {
      toast.success(`连通成功（HTTP ${testResult.value.status}，${testResult.value.elapsed_ms}ms）`);
    } else {
      toast.error("连通失败，详见下方结论");
    }
  } catch (err) {
    toast.error(err instanceof Error ? err.message : String(err));
  } finally {
    testing.value = false;
  }
}

/** 重新解析代理解析详情 */
async function refreshResolution() {
  await store.loadEffectiveProxy();
  testResult.value = null;
}

/** 开关按钮样式 */
function switchClass(on: boolean) {
  return cn(
    "relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border border-border-strong transi-feedback focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring disabled:opacity-50",
    on ? "bg-primary" : "bg-muted",
  );
}

/** 开关滑块位移 */
function knobClass(on: boolean) {
  return cn(
    "inline-block size-3.5 rounded-full bg-card shadow-sm transition-transform duration-150",
    on ? "translate-x-[18px]" : "translate-x-[2px]",
  );
}
</script>

<template>
  <main class="flex flex-1 flex-col overflow-y-auto">
    <div class="mx-auto w-full max-w-2xl space-y-6 p-6 max-md:p-4">
      <header class="flex items-start justify-between gap-4">
        <div class="space-y-1">
          <h1 class="font-display text-display font-semibold text-foreground">代理</h1>
          <p class="text-xs text-muted-foreground">
            网络代理的开启、配置与连通性验证 —— 环境安装与权重下载都会走这里的设置
          </p>
        </div>
        <Badge :variant="enabled ? 'success' : 'secondary'">
          {{ enabled ? "已开启" : "已关闭" }}
        </Badge>
      </header>

      <!-- ── 总开关 ── -->
      <Card class="p-4">
        <div class="mb-3 flex items-center gap-2 border-b border-border pb-2.5 text-sm font-semibold text-foreground">
          <component :is="enabled ? ShieldCheck : ShieldOff" class="size-4 text-faint-foreground" />
          代理总开关
        </div>

        <div class="space-y-3">
          <div class="flex items-center justify-between gap-3">
            <div class="min-w-0 space-y-0.5">
              <div class="text-sm text-foreground">启用代理</div>
              <div class="text-2xs text-muted-foreground">
                关闭时<b class="text-foreground">完全不使用任何代理</b> —— 不读取环境变量、不读系统代理、不探测本机端口
              </div>
            </div>
            <button
              role="switch"
              :aria-checked="enabled"
              :disabled="togglingEnable"
              :class="switchClass(enabled)"
              @click="toggleEnabled"
            >
              <span :class="knobClass(enabled)" />
            </button>
          </div>

          <!-- 关闭态说明：明确告知"现在不会走代理" -->
          <div
            v-if="!enabled"
            class="flex items-start gap-2 rounded-[var(--radius-control)] border border-border bg-muted px-2.5 py-2 text-2xs text-muted-foreground"
          >
            <Info class="mt-0.5 size-3.5 shrink-0 text-faint-foreground" />
            <span>
              当前为直连模式。即使本机有软件在监听 7890 / 28080 等端口，也不会被自动使用 ——
              需要时请打开上面的开关。
            </span>
          </div>
        </div>
      </Card>

      <!-- ── 代理来源配置（总开关关闭时禁用） ── -->
      <Card class="p-4" :class="!enabled ? 'opacity-60' : ''">
        <div class="mb-3 flex items-center gap-2 border-b border-border pb-2.5 text-sm font-semibold text-foreground">
          <Globe class="size-4 text-faint-foreground" />
          代理来源
        </div>

        <div :class="cn('space-y-3.5', !enabled && 'pointer-events-none')">
          <!-- 手动地址 -->
          <div class="space-y-1.5">
            <div class="text-xs text-foreground">手动代理地址（优先级最高）</div>
            <div class="flex items-center gap-2">
              <Input
                v-model="proxyDraft"
                placeholder="http://127.0.0.1:7890（留空则不使用手动代理）"
                class="flex-1"
              />
              <Button
                size="sm"
                variant="outline"
                :loading="proxySaving"
                :disabled="!enabled"
                @click="saveProxy"
              >
                保存
              </Button>
            </div>
            <p class="text-2xs text-faint-foreground">
              填写后优先于下方所有自动来源。支持 http:// 与 socks5:// 前缀。
            </p>
          </div>

          <!-- 自动使用系统代理 -->
          <div class="flex items-center justify-between gap-3 border-t border-border-subtle pt-3">
            <div class="min-w-0 space-y-0.5">
              <div class="text-xs text-foreground">自动使用系统代理</div>
              <div class="text-2xs text-muted-foreground">
                优先读环境变量 HTTP(S)_PROXY；其次读 Windows「Internet 选项 → 局域网设置」
              </div>
            </div>
            <button
              role="switch"
              :aria-checked="useSystemProxy"
              :disabled="!enabled || togglingSystem"
              :class="switchClass(useSystemProxy)"
              @click="toggleSystemProxy"
            >
              <span :class="knobClass(useSystemProxy)" />
            </button>
          </div>

          <!-- 自动探测本机端口 -->
          <div class="flex items-center justify-between gap-3 border-t border-border-subtle pt-3">
            <div class="min-w-0 space-y-0.5">
              <div class="text-xs text-foreground">自动探测本机代理端口</div>
              <div class="text-2xs text-muted-foreground">
                扫描 Clash / v2rayN 等常见默认端口（7890、7897、10809…）。
                <span class="text-warning">默认关闭</span>
                —— 打开后若某端口被其它程序占用，可能被误认为代理。
              </div>
            </div>
            <button
              role="switch"
              :aria-checked="autoDetectProxy"
              :disabled="!enabled || togglingDetect"
              :class="switchClass(autoDetectProxy)"
              @click="toggleAutoDetect"
            >
              <span :class="knobClass(autoDetectProxy)" />
            </button>
          </div>
        </div>
      </Card>

      <!-- ── 当前生效状态（可解释） ── -->
      <Card class="p-4">
        <div class="mb-3 flex items-center gap-2 border-b border-border pb-2.5 text-sm font-semibold text-foreground">
          <Zap class="size-4 text-faint-foreground" />
          当前生效状态
        </div>

        <dl class="space-y-2 text-xs">
          <div class="flex items-start justify-between gap-3">
            <dt class="shrink-0 text-muted-foreground">生效地址</dt>
            <dd
              class="min-w-0 break-all text-right"
              :class="hasEffective ? 'text-foreground' : 'text-faint-foreground'"
            >
              {{ effectiveText }}
            </dd>
          </div>
          <div class="flex items-center justify-between gap-3">
            <dt class="text-muted-foreground">来源</dt>
            <dd>
              <Badge :variant="hasEffective ? 'success' : 'secondary'">{{ sourceLabel }}</Badge>
            </dd>
          </div>
        </dl>

        <p
          v-if="resolution.note"
          class="mt-2.5 rounded-[var(--radius-control)] border border-border bg-muted px-2.5 py-2 text-2xs text-muted-foreground"
        >
          {{ resolution.note }}
        </p>

        <Button size="sm" variant="outline" class="mt-3" @click="refreshResolution">
          <RefreshCw class="size-3.5" /> 重新解析
        </Button>
      </Card>

      <!-- ── 连通性测试（真实请求） ── -->
      <Card class="p-4">
        <div class="mb-3 flex items-center gap-2 border-b border-border pb-2.5 text-sm font-semibold text-foreground">
          <Download class="size-4 text-faint-foreground" />
          连通性测试
        </div>

        <p class="mb-3 text-xs text-muted-foreground">
          对<strong class="text-foreground">目标源</strong>发起一次真实请求，确认代理是否真的可用。
          默认目标为当前下载镜像（{{ currentMirrorName }}）的仓库端点 —— 也就是你下载权重时真正要访问的地址。
        </p>

        <div class="space-y-2.5">
          <div class="space-y-1.5">
            <div class="text-xs text-foreground">测试目标地址</div>
            <div class="flex items-center gap-2">
              <Input
                v-model="testUrl"
                :placeholder="testUrlLoading ? '正在获取当前镜像端点…' : 'https://…'"
                class="flex-1 font-mono text-2xs"
              />
              <Button size="sm" variant="outline" :disabled="testing" @click="loadTestUrl">
                重置为镜像端点
              </Button>
            </div>
          </div>

          <div class="flex items-center gap-2">
            <Button size="sm" :loading="testing" @click="runTest">
              <Zap v-if="!testing" class="size-3.5" />
              {{ testing ? "测试中…" : "开始测试" }}
            </Button>
            <span class="text-2xs text-faint-foreground">
              测试会真实发出网络请求，通常 1~10 秒
            </span>
          </div>

          <!-- 测试结果 -->
          <div
            v-if="testResult"
            class="space-y-2 rounded-[var(--radius-control)] border px-3 py-2.5"
            :class="
              testResult.ok
                ? 'border-success-line bg-success-soft'
                : 'border-destructive-line bg-destructive-soft'
            "
          >
            <div class="flex items-center gap-2">
              <component
                :is="testResult.ok ? CheckCircle2 : XCircle"
                class="size-4 shrink-0"
                :class="testResult.ok ? 'text-success' : 'text-destructive'"
              />
              <span
                class="text-xs font-medium"
                :class="testResult.ok ? 'text-success' : 'text-destructive'"
              >
                {{ testResult.ok ? "连通成功" : "连通失败" }}
              </span>
              <Badge v-if="testResult.status !== null" :variant="testResult.ok ? 'success' : 'destructive'">
                HTTP {{ testResult.status }}
              </Badge>
              <Badge variant="secondary" class="tnum">{{ testResult.elapsed_ms }}ms</Badge>
            </div>
            <p class="break-all text-2xs" :class="testResult.ok ? 'text-success' : 'text-destructive'">
              {{ testResult.message }}
            </p>
          </div>

          <!-- 未测试时的提示 -->
          <div
            v-else-if="!testing"
            class="flex items-start gap-2 rounded-[var(--radius-control)] border border-border bg-muted px-2.5 py-2 text-2xs text-muted-foreground"
          >
            <Info class="mt-0.5 size-3.5 shrink-0 text-faint-foreground" />
            <span>
              尚未测试。测试会经当前生效的代理（若已开启）访问上面的目标地址；
              若代理未开启则测的是直连。
            </span>
          </div>

          <!-- 测试中 -->
          <div
            v-if="testing"
            class="flex items-center gap-2 rounded-[var(--radius-control)] border border-border bg-muted px-2.5 py-2 text-2xs text-muted-foreground"
          >
            <Loader2 class="size-3.5 shrink-0 animate-spin" />
            <span>正在发起真实请求…</span>
          </div>
        </div>
      </Card>

      <!-- ── 说明 ── -->
      <Card class="p-4">
        <div class="mb-2.5 flex items-center gap-2 text-sm font-semibold text-foreground">
          <AlertTriangle class="size-4 text-faint-foreground" />
          关于国内镜像
        </div>
        <p class="text-xs text-muted-foreground">
          环境安装已默认使用国内镜像源（pip 走清华、PyTorch 走阿里云、GitHub 走 gh-proxy、
          HuggingFace 走 hf-mirror），因此<strong class="text-foreground">多数情况下无需开启代理</strong>。
          只有在镜像也不可达时才需要在此启用。
        </p>
      </Card>
    </div>
  </main>
</template>
