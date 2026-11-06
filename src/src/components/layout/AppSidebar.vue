<script setup lang="ts">
import { computed } from "vue";
import { useRoute } from "vue-router";
import { Cpu, HardDrive, PanelLeft, PanelLeftClose } from "lucide-vue-next";
import { useAppStore, PLATFORMS } from "@/stores/app";
import { NAV_GROUPS, engineDot, navTooltip, type NavItem } from "@/lib/navigation";
import Tooltip from "@/components/ui/Tooltip.vue";
import { cn } from "@/lib/utils";

/**
 * L2 骨架层 · AppSidebar（v4.4 · 分组层级 + 真实状态点）
 *
 * ## 本版修掉的三处实测缺陷
 *
 * 1. **折叠态折叠按钮偏离中轴 9.5px**（实测按钮 centerX=22，而侧栏中轴 32、
 *    导航图标中轴 31.5）。原因是头部固定 `px-2 + 左对齐`，而导航项是 `justify-center`，
 *    两套对齐基准不一致 → 收起的侧栏顶部按钮**孤零零挂在左侧**。
 *    现：折叠态头部 `justify-center`（按钮落在 32 中轴上），展开态 `justify-between`（按钮贴右缘）。
 *
 * 2. **四个状态点恒为灰色**（永久不亮）。根因是判据用了 `engine.running`，
 *    而 Rust 侧 `running` **恒为 false**（无进程探测实现，且引擎是按需子进程、
 *    本就不存在常驻"运行中"态）。现改用真实的
 *    `installed` + `inference_weights_ready` 两个已实现字段（详见 `lib/navigation.ts`）。
 *
 * 3. **40px 头部只有一个小按钮**，读作空条。现改为「分组标题 + 折叠按钮」，
 *    并在导航里引入分组（工作台 / 创作平台 / 资产 / 系统），让九项菜单有信息架构而非平铺。
 *
 * 另：平台状态点从"底部四个常驻点"**移到各自导航项右侧** ——
 * 底部那份是脱离语境的四颗点，看的人不知道哪颗对应哪个平台；贴到菜单项上后
 * 无需图例即可理解（且底部那份与本页底部文字摘要重复）。
 */
const store = useAppStore();
const route = useRoute();

/**
 * 精确判定当前项是否选中。
 *
 * 用 `startsWith` 而非相等：`/wizard/offline` 等子路径也应点亮父项
 * （此前用 `route.path === item.to`，向导页的任意子步骤都会导致导航**整体无选中项**）。
 * 首页 `/` 单独处理，否则它会匹配所有路径。
 */
function isActive(item: NavItem) {
  if (item.to === "/") return route.path === "/";
  return route.path === item.to || route.path.startsWith(item.to + "/");
}

function dotOf(item: NavItem) {
  return engineDot(item.platform ? store.engineOf(item.platform) : undefined);
}

function tipOf(item: NavItem) {
  return navTooltip(item, item.platform ? store.engineOf(item.platform) : undefined);
}

const vramText = computed(() => {
  if (store.hardwareState === "loading") return "显存检测中…";
  if (store.vramTotalGb === null) return "显存未检测到";
  return `${store.vramIsShared ? "共享内存" : "显存"} ${store.vramTotalGb}GB`;
});

const diskText = computed(() => {
  const gb = store.hardware.disk_available_gb;
  if (gb === null || gb === undefined) return null;
  return `磁盘可用 ${gb.toFixed(0)}GB`;
});

/** 就绪引擎数（与导航项上的色点同源，口径一致） */
const readyCount = computed(
  () => PLATFORMS.filter((p) => engineDot(store.engineOf(p.id)).ready).length,
);

const engineSummary = computed(() => {
  if (store.enginesState === "loading") return "引擎检测中…";
  if (!store.engines.length) return "引擎未检测到";
  return readyCount.value === 0
    ? `${store.engines.length} 个引擎尚未就绪`
    : `${readyCount.value}/${store.engines.length} 引擎已就绪`;
});
</script>

<template>
  <aside
    class="z-(--z-fixed-col) flex h-full shrink-0 flex-col border-r border-border bg-sidebar transition-[width] duration-200 ease-out max-md:hidden"
    :class="store.sidebarCollapsed ? 'w-16' : 'w-[232px]'"
  >
    <!-- ══ 头部：分组标题 + 折叠开关 ══
         展开态：标题靠左、按钮贴右缘；折叠态：仅按钮，**居中于 32px 图标中轴** -->
    <div
      class="flex h-10 shrink-0 items-center border-b border-border-subtle"
      :class="store.sidebarCollapsed ? 'justify-center' : 'justify-between pl-3.5 pr-2'"
    >
      <span v-if="!store.sidebarCollapsed" class="text-2xs font-medium tracking-wide text-faint-foreground">
        导航
      </span>
      <Tooltip :content="store.sidebarCollapsed ? '展开侧栏' : '收起侧栏'" side="right">
        <button
          type="button"
          class="inline-flex size-7 shrink-0 items-center justify-center rounded-[var(--radius-control)] text-muted-foreground transi-fast hover:bg-accent hover:text-foreground active:bg-border focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
          @click="store.sidebarCollapsed = !store.sidebarCollapsed"
        >
          <PanelLeftClose v-if="!store.sidebarCollapsed" class="size-4" />
          <PanelLeft v-else class="size-4" />
        </button>
      </Tooltip>
    </div>

    <!-- ══ 导航（分组；TDesign：菜单项高 36px、圆角 3px、激活项 primary-soft 底）══
         overflow-x-hidden 必需：仅声明 overflow-y-auto 时 overflow-x 会被计算为 auto，
         导致右侧 Tooltip 气泡撑出横向滚动区域、侧栏底部出现水平滚动条 -->
    <nav
      class="flex min-h-0 flex-1 flex-col overflow-x-hidden overflow-y-auto px-2 py-1.5"
      aria-label="主导航"
    >
      <template v-for="(group, gi) in NAV_GROUPS" :key="group.title">
        <!-- 分组间分隔。首组（首页）不渲染标题 —— 它已是首位独立项，
             再叠一个小标题就多了一层无信息量的标签（移动端同步此规则）。 -->
        <div
          v-if="gi > 0"
          class="shrink-0"
          :class="store.sidebarCollapsed ? 'mx-auto my-2 h-px w-6 bg-border' : 'px-2.5 pb-1 pt-3.5 text-2xs font-medium tracking-wide text-faint-foreground'"
        >
          <span v-if="!store.sidebarCollapsed">{{ group.title }}</span>
        </div>

        <!-- Tooltip 用 block 撑满（否则 <a> 坍缩为内容宽，选中底色不铺满整行） -->
        <Tooltip v-for="item in group.items" :key="item.to" :content="tipOf(item)" side="right" block>
          <router-link
            :to="item.to"
            class="relative flex h-9 w-full items-center gap-2.5 rounded-[var(--radius-control)] px-2.5 text-sm transi-feedback focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
            :class="
              cn(
                isActive(item)
                  ? 'bg-primary-soft font-medium text-primary'
                  : 'text-muted-foreground hover:bg-accent hover:text-foreground active:bg-border',
                store.sidebarCollapsed && 'justify-center px-0',
              )
            "
          >
            <!-- 图标：折叠态叠加状态点（否则收起后完全看不到就绪情况） -->
            <span class="relative shrink-0">
              <component
                :is="item.icon"
                class="size-4"
                :class="isActive(item) ? 'text-primary' : 'text-faint-foreground'"
              />
              <span
                v-if="store.sidebarCollapsed && item.platform"
                class="absolute -right-1 -top-1 size-1.5 rounded-full ring-2 ring-sidebar"
                :class="dotOf(item).cls"
              />
            </span>

            <span v-if="!store.sidebarCollapsed" class="truncate">{{ item.label }}</span>

            <!-- 引擎真实状态点（展开态，贴右缘）。
                 不设原生 title —— 外层 Tooltip 的文案已含状态（见 navTooltip），
                 再挂 title 会同时弹出原生提示与样式化气泡，两套提示打架 -->
            <span
              v-if="!store.sidebarCollapsed && item.platform"
              class="ml-auto size-1.5 shrink-0 rounded-full"
              :class="dotOf(item).cls"
            />
          </router-link>
        </Tooltip>
      </template>
    </nav>

    <!-- ══ 底部：真实硬件摘要 ══
         原来的「四个常驻状态点」已移除 —— 状态点现贴在各自导航项上，
         这里若再放一份，同一信息出现两次且脱离平台语境 -->
    <div class="shrink-0 border-t border-border px-3 py-2.5">
      <div v-if="!store.sidebarCollapsed" class="space-y-1">
        <div class="flex items-center gap-1.5 text-2xs text-muted-foreground">
          <Cpu class="size-3 shrink-0 text-faint-foreground" />
          <span class="truncate" :title="store.gpuLabel">{{ store.gpuLabel }}</span>
        </div>
        <div class="text-2xs text-muted-foreground tnum">{{ vramText }}</div>
        <div v-if="diskText" class="flex items-center gap-1.5 text-2xs text-muted-foreground tnum">
          <HardDrive class="size-3 shrink-0 text-faint-foreground" />
          <span>{{ diskText }}</span>
        </div>
        <div class="text-2xs text-faint-foreground">{{ engineSummary }}</div>
      </div>

      <!-- 折叠态：垂直堆叠四个真实状态点（含 Tooltip 说明） -->
      <div v-else class="flex flex-col items-center gap-2">
        <Cpu class="size-3.5 text-faint-foreground" />
        <Tooltip
          v-for="p in PLATFORMS"
          :key="p.id"
          :content="`${p.name} · ${engineDot(store.engineOf(p.id)).text}`"
          side="right"
        >
          <span class="size-2 rounded-full" :class="engineDot(store.engineOf(p.id)).cls" />
        </Tooltip>
      </div>
    </div>
  </aside>
</template>
