<script setup lang="ts">
import { computed } from "vue";
import { useRoute } from "vue-router";
import { Cpu, X } from "lucide-vue-next";
import { useAppStore, PLATFORMS } from "@/stores/app";
import { NAV_GROUPS, engineDot } from "@/lib/navigation";
import { cn } from "@/lib/utils";

/**
 * L2 骨架层 · AppMobileNav（v3.0 响应式新增 / v4.4 改用共享分组定义）
 * 移动端（<768px）抽屉导航：汉堡唤起、点击遮罩/选路由后自动收起。
 *
 * v4.4：`nav` 数组与平台色映射**删除**，改读 `lib/navigation.ts` 的 `NAV_GROUPS` ——
 * 此前与桌面侧栏各存一份，且命名已分歧（这里写 `GPT-SoVITS`、侧栏写 `GSV`）。
 * 现在两侧同源，触屏无 Tooltip 故用 `fullName` 全称。
 */
const store = useAppStore();
const route = useRoute();

/**
 * 精确选中判定（与桌面侧栏同源逻辑）。
 * 移动端此前用 `route.path === item.to`，向导页任意子步骤都会导致**整个抽屉无高亮项**。
 */
function isActive(to: string) {
  if (to === "/") return route.path === "/";
  return route.path === to || route.path.startsWith(to + "/");
}

function dotClass(id: (typeof PLATFORMS)[number]["id"]) {
  return engineDot(store.engineOf(id)).cls;
}

const vramText = computed(() => {
  if (store.hardwareState === "loading") return "显存检测中…";
  if (store.vramTotalGb === null) return "显存未检测到";
  return `${store.vramIsShared ? "共享内存" : "显存"} ${store.vramTotalGb}GB`;
});

const readyCount = computed(
  () => PLATFORMS.filter((p) => engineDot(store.engineOf(p.id)).ready).length,
);

function close() {
  store.mobileNavOpen = false;
}
</script>

<template>
  <Teleport to="body">
    <Transition name="mn-fade">
      <div v-if="store.mobileNavOpen" class="fixed inset-0 z-(--z-modal) md:hidden">
        <!-- 遮罩（点击关闭） -->
        <div class="absolute inset-0 bg-black/40" @click="close" />

        <!-- 抽屉：从左滑入 -->
        <Transition name="mn-slide" appear>
          <nav
            class="absolute inset-y-0 left-0 flex w-[264px] max-w-[82vw] flex-col border-r border-border bg-sidebar shadow-[var(--shadow-pop)]"
            aria-label="移动端主导航"
          >
            <!-- 头部 -->
            <div class="flex h-12 shrink-0 items-center justify-between border-b border-border px-3">
              <span class="type-title text-sm text-foreground">导航</span>
              <button
                class="inline-flex size-7 items-center justify-center rounded-[var(--radius-control)] text-muted-foreground transi-fast hover:bg-accent hover:text-foreground active:bg-accent focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
                title="关闭"
                @click="close"
              >
                <X class="size-4" />
              </button>
            </div>

            <!-- 导航项（分组结构，与桌面侧栏同源；高度 40px 适应触控） -->
            <div class="min-h-0 flex-1 overflow-y-auto p-2">
              <template v-for="(group, gi) in NAV_GROUPS" :key="group.title">
                <!-- 首组（首页）不显示标题：它已是首位独立项，
                     再叠一个「工作台」标题会与抽屉头部「导航」形成两层标签。
                     桌面侧栏同样跳过首组标题 —— 两端表现必须一致。 -->
                <div
                  v-if="gi > 0"
                  class="px-3 pb-1 pt-4 text-2xs font-medium tracking-wide text-faint-foreground"
                >
                  {{ group.title }}
                </div>
                <div class="space-y-0.5" :class="gi === 0 && 'pt-1'">
                  <router-link
                    v-for="item in group.items"
                    :key="item.to"
                    :to="item.to"
                    class="flex h-10 items-center gap-3 rounded-[var(--radius-control)] px-3 text-sm transi-feedback focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
                    :class="
                      cn(
                        isActive(item.to)
                          ? 'bg-primary-soft font-semibold text-primary'
                          : 'text-muted-foreground active:bg-accent',
                      )
                    "
                    @click="close"
                  >
                    <component
                      :is="item.icon"
                      class="size-4 shrink-0"
                      :class="isActive(item.to) ? 'text-primary' : 'text-faint-foreground'"
                    />
                    <span class="truncate">{{ item.fullName }}</span>
                    <!-- 引擎真实状态点（已就绪才亮，判据同桌面侧栏） -->
                    <span
                      v-if="item.platform"
                      class="ml-auto size-1.5 shrink-0 rounded-full"
                      :class="dotClass(item.platform)"
                    />
                  </router-link>
                </div>
              </template>
            </div>

            <!-- 底部真实状态摘要 -->
            <div class="shrink-0 space-y-1.5 border-t border-border p-3 text-2xs text-muted-foreground">
              <div class="flex items-center gap-1.5">
                <Cpu class="size-3 shrink-0 text-faint-foreground" />
                <span class="truncate" :title="store.gpuLabel">{{ store.gpuLabel }}</span>
              </div>
              <div class="tnum">{{ vramText }}</div>
              <div class="text-faint-foreground">
                {{ store.engines.length ? `${readyCount}/${store.engines.length} 引擎已就绪` : "引擎未检测到" }}
              </div>
            </div>
          </nav>
        </Transition>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.mn-fade-enter-active,
.mn-fade-leave-active {
  transition: opacity 200ms var(--ease-fluent);
}
.mn-fade-enter-from,
.mn-fade-leave-to {
  opacity: 0;
}
.mn-slide-enter-active {
  transition: transform 240ms var(--ease-enter);
}
.mn-slide-leave-active {
  transition: transform 180ms var(--ease-fluent);
}
.mn-slide-enter-from,
.mn-slide-leave-to {
  transform: translateX(-100%);
}
@media (prefers-reduced-motion: reduce) {
  .mn-slide-enter-active,
  .mn-slide-leave-active {
    transition: none;
  }
}
</style>
