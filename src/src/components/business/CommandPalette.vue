<script setup lang="ts">
import { computed, ref } from "vue";
import { useRouter } from "vue-router";
import { useAppStore, PLATFORMS } from "@/stores/app";
import { Command } from "lucide-vue-next";
import { cn } from "@/lib/utils";

/** L3 业务层 · CommandPalette（§4.5 Raycast 式 ⌘K）
 * z-70 层级；跳转/切平台/新建项目；训练中钉"查看训练进度" */
const store = useAppStore();
const router = useRouter();
const query = ref("");

interface Cmd {
  group: string;
  label: string;
  hint?: string;
  run: () => void;
}

const commands = computed<Cmd[]>(() => {
  const nav: Cmd[] = [
    { group: "跳转", label: "首页", hint: "平台选择", run: () => router.push("/") },
    { group: "跳转", label: "素材库", hint: "上传/体检素材", run: () => router.push("/materials") },
    { group: "跳转", label: "音色库", hint: "我的音色资产", run: () => router.push("/voices") },
    { group: "跳转", label: "训练监控", hint: "loss/试听", run: () => router.push("/training") },
    { group: "跳转", label: "设置", hint: "引擎/主题", run: () => router.push("/settings") },
  ];
  const plats: Cmd[] = PLATFORMS.map((p) => ({
    group: "新建 · 选择平台",
    label: `开始 ${p.name} 项目`,
    hint: p.tagline.split(" · ")[0],
    run: () => router.push(`/wizard/${p.id}`),
  }));
  const misc: Cmd[] = [
    {
      group: "操作",
      label: "切换主题（暗/亮）",
      hint: "⌘⇧L",
      run: () => (store.theme = store.theme === "dark" ? "light" : "dark"),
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
</script>

<template>
  <Teleport to="body">
    <div
      v-if="store.cmdkOpen"
      class="fixed inset-0 z-(--z-cmdk) flex items-start justify-center bg-black/50 p-4 pt-[15vh] backdrop-blur-sm"
      @click.self="store.cmdkOpen = false"
      @keydown.esc="store.cmdkOpen = false"
    >
      <div
        class="w-full max-w-lg overflow-hidden rounded-xl border border-border bg-popover shadow-[var(--shadow-pop)]"
        role="dialog"
        aria-label="命令面板"
      >
        <!-- 搜索框 -->
        <div class="flex items-center gap-2 border-b border-border px-3">
          <Command class="size-4 text-muted-foreground" />
          <input
            v-model="query"
            autofocus
            placeholder="搜索命令、页面、平台…"
            class="h-11 flex-1 bg-transparent text-sm outline-none placeholder:text-muted-foreground"
          />
          <kbd class="rounded border border-border px-1.5 py-0.5 text-2xs text-muted-foreground">
            ESC
          </kbd>
        </div>

        <!-- 命令列表 -->
        <div class="max-h-80 overflow-y-auto p-1.5">
          <template v-for="(cmd, i) in commands" :key="cmd.label">
            <div
              v-if="i === 0 || commands[i - 1].group !== cmd.group"
              class="px-2 pb-1 pt-2 text-2xs font-medium text-muted-foreground"
            >
              {{ cmd.group }}
            </div>
            <button
              class="flex w-full items-center justify-between rounded-md px-2 py-1.5 text-left text-sm transi-feedback hover:bg-accent hover:text-accent-foreground"
              @click="run(cmd)"
            >
              <span class="flex items-center gap-2">
                <span
                  v-if="cmd.group === '新建 · 选择平台'"
                  :class="cn('size-1.5 rounded-full bg-plat-' + ['offline','gsv','index','breeze'][i % 4])"
                />
                {{ cmd.label }}
              </span>
              <span v-if="cmd.hint" class="text-2xs text-muted-foreground">{{ cmd.hint }}</span>
            </button>
          </template>
          <div v-if="!commands.length" class="px-3 py-8 text-center text-sm text-muted-foreground">
            没有匹配的命令
          </div>
        </div>
      </div>
    </div>
  </Teleport>
</template>
