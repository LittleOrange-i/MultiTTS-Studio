<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { useAppStore, PLATFORMS, type Platform } from "@/stores/app";
import { Command } from "lucide-vue-next";
import { cn } from "@/lib/utils";

/** L3 业务层 · CommandPalette（v1.1 §5.5）
 * z-70；跳转/切平台/新建项目；训练中钉"查看训练进度"
 * 遮罩纯色半透明（去 backdrop-blur）；面板 8px 圆角 + 双层阴影 */
const store = useAppStore();
const router = useRouter();
const query = ref("");

interface Cmd {
  group: string;
  label: string;
  hint?: string;
  /** 禁用态（v2.0 §5）：置灰且不可执行 */
  disabled?: boolean;
  /**
   * 所属平台（仅"新建平台"类命令有值）。
   *
   * v4.1 修复：此前模板用**全局索引** `['offline','gsv','index','breeze'][i % 4]` 取色，
   * 但 `i` 是全部命令的序号，前面已占 5 条"跳转"命令 —— 导致第一条平台命令（GSV）
   * 取到 index 的天蓝色，四个色点整体错位。现改为在数据上直接标注平台，取色不再依赖位置。
   */
  platform?: Platform;
  run: () => void;
}

const commands = computed<Cmd[]>(() => {
  const nav: Cmd[] = [
    { group: "跳转", label: "首页", hint: "平台选择", run: () => router.push("/") },
    { group: "跳转", label: "素材库", hint: "扫描本地素材", run: () => router.push("/materials") },
    { group: "跳转", label: "音色库", hint: "我的音色资产", run: () => router.push("/voices") },
    { group: "跳转", label: "训练监控", hint: "资源与训练", run: () => router.push("/training") },
    { group: "跳转", label: "构建日志", hint: "离线包制作全过程", run: () => router.push("/logs") },
    { group: "跳转", label: "设置", hint: "引擎/设备", run: () => router.push("/settings") },
  ];
  const plats: Cmd[] = PLATFORMS
    // 只列出创作平台；底模资产（offline）没有"新建项目"语义
    .filter((p) => p.creation !== false)
    .map((p) => ({
      group: "新建 · 选择平台",
      label: `开始 ${p.name} 项目`,
      hint: p.tagline.split(" · ")[0],
      platform: p.id,
      run: () => router.push(`/wizard/${p.id}`),
    }));
  const misc: Cmd[] = [
    {
      group: "操作",
      label: "切换主题（暗/亮）",
      hint: "⌘⇧L",
      run: () => (store.theme = store.theme === "dark" ? "light" : "dark"),
    },
    {
      group: "操作",
      label: "重新检测设备与引擎",
      hint: "刷新硬件/引擎状态",
      run: () => void Promise.all([store.loadHardware(), store.loadEngines()]),
    },
  ];
  const all = [...nav, ...plats, ...misc];
  if (store.training.active) {
    all.unshift({
      group: "钉置",
      label: `查看训练进度 → ${store.training.stage}`,
      run: () => router.push("/training"),
    });
  }
  const q = query.value.trim().toLowerCase();
  return q ? all.filter((c) => c.label.toLowerCase().includes(q)) : all;
});

function run(cmd: Cmd) {
  cmd.run();
  store.cmdkOpen = false;
  query.value = "";
}

/** 键盘导航（v2.0 §5）：↑↓ 移动高亮、Enter 执行、Esc 关层 —— 消除"仅鼠标可操作"的无障碍缺口 */
const activeIndex = ref(0);
watch(commands, () => (activeIndex.value = 0));

function onKeydown(e: KeyboardEvent) {
  if (e.key === "ArrowDown") {
    e.preventDefault();
    activeIndex.value = (activeIndex.value + 1) % Math.max(commands.value.length, 1);
  } else if (e.key === "ArrowUp") {
    e.preventDefault();
    activeIndex.value =
      (activeIndex.value - 1 + commands.value.length) % Math.max(commands.value.length, 1);
  } else if (e.key === "Enter") {
    e.preventDefault();
    const cmd = commands.value[activeIndex.value];
    if (cmd) run(cmd);
  } else if (e.key === "Escape") {
    store.cmdkOpen = false;
  }
}
</script>

<template>
  <Teleport to="body">
    <!-- 遮罩淡入；面板 160ms 淡入 + 4px 上浮（v1.2 进出场动效） -->
    <Transition name="cmdk">
      <div
        v-if="store.cmdkOpen"
        class="fixed inset-0 z-(--z-cmdk) flex items-start justify-center bg-black/35 p-4 pt-[15vh]"
        @click.self="store.cmdkOpen = false"
        @keydown.esc="store.cmdkOpen = false"
      >
        <div
          class="w-full max-w-lg overflow-hidden rounded-[var(--radius-menu)] border border-border-strong bg-popover shadow-[var(--shadow-pop)]"
          role="dialog"
          aria-label="命令面板"
        >
          <!-- 搜索框（36px 高 + 1px 下描边） -->
          <div class="flex h-9 items-center gap-2 border-b border-border px-3">
            <Command class="size-4 text-faint-foreground" />
            <input
              v-model="query"
              autofocus
              placeholder="搜索命令、页面、平台…"
              class="h-full flex-1 bg-transparent text-sm text-foreground outline-none placeholder:text-faint-foreground"
              @keydown="onKeydown"
            />
            <kbd
              class="rounded-[var(--radius-chip)] border border-border bg-muted px-1.5 py-0.5 text-2xs text-muted-foreground"
            >
              ESC
            </kbd>
          </div>

          <!-- 命令列表（项高 30px / 4px 圆角；四态 + 键盘高亮） -->
          <div class="max-h-80 overflow-y-auto p-1" role="listbox">
            <template v-for="(cmd, i) in commands" :key="cmd.label">
              <div
                v-if="i === 0 || commands[i - 1].group !== cmd.group"
                class="px-2 pb-1 pt-2 text-2xs font-semibold text-muted-foreground"
              >
                {{ cmd.group }}
              </div>
              <button
                class="group flex h-[30px] w-full items-center justify-between rounded-[var(--radius-chip)] px-2 text-left text-sm text-foreground transi-fast hover:bg-accent active:bg-accent focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
                :class="
                  cn(
                    (i === activeIndex || undefined) && 'bg-accent',
                    cmd.disabled && 'cursor-not-allowed text-faint-foreground hover:bg-transparent',
                  )
                "
                :aria-selected="i === activeIndex"
                :disabled="cmd.disabled"
                @click="run(cmd)"
                @mouseenter="activeIndex = i"
              >
                <span class="flex items-center gap-2">
                  <span
                    v-if="cmd.platform"
                    :class="cn('size-1.5 shrink-0 rounded-full bg-plat-' + cmd.platform)"
                  />
                  {{ cmd.label }}
                </span>
                <span v-if="cmd.hint" class="text-2xs text-faint-foreground">{{ cmd.hint }}</span>
              </button>
            </template>
            <div v-if="!commands.length" class="px-3 py-8 text-center text-sm text-muted-foreground">
              没有匹配的命令
            </div>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
/* 命令面板进出场（v1.2）：遮罩淡入淡出 + 面板 4px 上浮，无缩放 */
.cmdk-enter-active {
  transition: opacity 160ms cubic-bezier(0.16, 1, 0.3, 1);
}
.cmdk-leave-active {
  transition: opacity 100ms cubic-bezier(0.2, 0, 0, 1);
}
.cmdk-enter-active [role="dialog"] {
  transition: transform 160ms cubic-bezier(0.16, 1, 0.3, 1);
}
.cmdk-enter-from {
  opacity: 0;
}
.cmdk-enter-from [role="dialog"] {
  transform: translateY(4px);
}
.cmdk-leave-to {
  opacity: 0;
}
</style>