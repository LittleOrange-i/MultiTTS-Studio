<script setup lang="ts">
import { useRouter } from "vue-router";
import { useAppStore, PLATFORMS } from "@/stores/app";
import PlatformCard from "@/components/business/PlatformCard.vue";
import VoiceAssetCard from "@/components/business/VoiceAssetCard.vue";
import Badge from "@/components/ui/Badge.vue";
import { FolderOpen, Clock3, ChevronRight } from "lucide-vue-next";

/** §4.1 首页（平台选择）：四卡 + 最近素材/我的音色横滚
 * v1.2：卡片 stagger 入场；区块标题右侧补"查看全部"入口；横滚区 hover 才出滚动条 */
const store = useAppStore();
const router = useRouter();

function onSelect(platform: string) {
  store.selectPlatform(platform as any);
  router.push(`/wizard/${platform}`);
}
</script>

<template>
  <!-- 相对定位容器：承载背景光斑装饰（pointer-events:none 不影响交互） -->
  <div class="relative mx-auto max-w-4xl space-y-7 p-6">
    <!-- 背景光斑：平台色柔光点缀右上/左下，打破纯灰底单调 -->
    <div aria-hidden="true" class="pointer-events-none absolute inset-0 overflow-hidden">
      <div
        class="aurora-blob blob-drift right-[-60px] top-[-40px] size-64 bg-plat-offline/12"
      />
      <div
        class="aurora-blob blob-drift-slow bottom-[120px] left-[-80px] size-72 bg-plat-gsv/10"
      />
    </div>

    <!-- Hero：关键词渐变强调 -->
    <header class="enter-stagger relative space-y-1" style="--stagger-i: 0">
      <h1 class="font-display text-display font-semibold text-foreground">
        欢迎回来。<span class="text-gradient">今天想做什么？</span>
      </h1>
      <p class="text-xs text-muted-foreground">
        选择一个平台开始 —— 之后随时可以换，素材不会丢。
      </p>
    </header>

    <!-- 四平台卡（grid 自适应，§4.1；stagger 交错入场） -->
    <section aria-label="平台选择">
      <div class="grid gap-3 sm:grid-cols-2">
        <div
          v-for="(p, i) in PLATFORMS"
          :key="p.id"
          class="enter-stagger"
          :style="`--stagger-i: ${i + 1}`"
        >
          <PlatformCard
            :meta="p"
            :vram-total="store.vramTotal"
            :active="store.currentPlatform === p.id"
            @select="onSelect(p.id)"
          />
        </div>
      </div>
    </section>

    <!-- 最近素材 -->
    <section class="enter-stagger" aria-label="最近素材" style="--stagger-i: 5">
      <div class="mb-2.5 flex items-center gap-2">
        <FolderOpen class="size-4 text-faint-foreground" />
        <h2 class="text-sm font-semibold text-foreground">最近素材</h2>
        <Badge variant="secondary">{{ store.recentMaterials.length }}</Badge>
        <button
          class="ml-auto inline-flex items-center gap-0.5 text-xs text-muted-foreground transi-feedback hover:text-primary"
          @click="router.push('/materials')"
        >
          全部素材 <ChevronRight class="size-3.5" />
        </button>
      </div>
      <!-- 横滚区：负外距 + 容器补内距，滚动条与卡片悬停阴影不被视口裁切 -->
      <div class="-mx-1.5 overflow-x-auto px-1.5 pb-2 pt-0.5">
        <div class="flex w-max gap-3">
          <button
            v-for="m in store.recentMaterials"
            :key="m.id"
            class="flex w-56 shrink-0 flex-col gap-2 rounded-[var(--radius-card)] border border-border bg-card p-3 text-left shadow-[var(--shadow-card)] transi-feedback hover:border-border-card-hover hover:shadow-[var(--shadow-raised)] active:translate-y-px active:shadow-none"
            @click="router.push('/materials')"
          >
            <div class="flex items-center justify-between gap-2">
              <span class="truncate text-sm font-medium text-foreground">{{ m.name }}</span>
              <Clock3 class="size-3.5 shrink-0 text-faint-foreground" />
            </div>
            <div class="flex items-center justify-between text-2xs">
              <span class="text-muted-foreground tnum">{{ m.duration }}</span>
              <Badge :variant="m.status === 'ready' ? 'success' : 'warning'">
                {{ m.status === "ready" ? "已就绪" : "清洗中" }}
              </Badge>
            </div>
          </button>
        </div>
      </div>
    </section>

    <!-- 我的音色 -->
    <section class="enter-stagger" aria-label="我的音色" style="--stagger-i: 6">
      <div class="mb-2.5 flex items-center gap-2">
        <h2 class="text-sm font-semibold text-foreground">我的音色</h2>
        <Badge variant="secondary">{{ store.myVoices.length }}</Badge>
        <button
          class="ml-auto inline-flex items-center gap-0.5 text-xs text-muted-foreground transi-feedback hover:text-primary"
          @click="router.push('/voices')"
        >
          全部音色 <ChevronRight class="size-3.5" />
        </button>
      </div>
      <div class="grid grid-cols-[repeat(auto-fill,minmax(220px,1fr))] gap-3">
        <VoiceAssetCard v-for="v in store.myVoices" :key="v.id" :voice="v" />
      </div>
    </section>
  </div>
</template>