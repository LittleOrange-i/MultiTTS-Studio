<script setup lang="ts">
import { computed } from "vue";
import { ShieldCheck, ShieldAlert } from "lucide-vue-next";
import { cn } from "@/lib/utils";

/**
 * L3 业务层 · LicenseBadge（v2.0 §6.2 P0 新增）
 * 合规硬要求统一出口：BreezeTTS 非商用徽标此前散落为各处 Badge 变体，无单一可审计来源
 * 依据《三引擎集成方案》许可证矩阵 + v1.0 §8「Breeze 相关页面/产物均带非商用琥珀徽标」
 * 非商用态带 tooltip 文案，用于资产卡/设置页/状态栏/交付产物清单
 */
const props = withDefaults(
  defineProps<{
    /** 许可证类型：mit=可商用 / bilibili=附许可证文本 / non-commercial=仅研究非商用 */
    type?: "mit" | "bilibili" | "non-commercial";
    /** 紧凑模式：只显示图标（用于状态栏等窄位） */
    compact?: boolean;
    class?: string;
  }>(),
  { type: "mit", compact: false },
);

const meta = computed(
  () =>
    ({
      mit: {
        label: "MIT · 可商用",
        short: "可商用",
        icon: ShieldCheck,
        cls: "border-success-line bg-success-soft text-success",
      },
      bilibili: {
        label: "Bilibili Model License",
        short: "B站许可",
        icon: ShieldCheck,
        cls: "border-border bg-muted text-muted-foreground",
      },
      "non-commercial": {
        label: "仅限研究与非商业用途",
        short: "非商用",
        icon: ShieldAlert,
        cls: "border-warning-line bg-warning-soft text-warning",
      },
    })[props.type],
);
</script>

<template>
  <span
    :class="
      cn(
        'inline-flex h-5 items-center gap-1 rounded-[var(--radius-chip)] border px-1.5 text-2xs font-medium whitespace-nowrap',
        meta.cls,
        props.class,
      )
    "
    :title="meta.label"
  >
    <component :is="meta.icon" class="size-3" />
    <span v-if="!compact">{{ meta.short }}</span>
  </span>
</template>
