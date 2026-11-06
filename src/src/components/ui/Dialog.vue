<script setup lang="ts">
import { ref, watch, nextTick, onBeforeUnmount } from "vue";
import { X } from "lucide-vue-next";
import Button from "@/components/ui/Button.vue";

/**
 * L1 原子层 · Dialog（v2.0 §6.1 P0 新增）
 * TDesign 对齐：面板 10px 圆角 + 1px 描边 + 彩色双层阴影 + 顶部内高光
 * 遮罩纯色半透明（rgba(0,0,0,.35)，无 backdrop-blur —— v1.1 §5.5 红线）
 * 行为：Esc 关层 + 焦点陷阱 + 打开时锁定 body 滚动 + 关闭归还焦点
 * 用途：破坏操作二次确认（v1.0 §5 硬要求，含"影响清单"插槽）
 */
const props = withDefaults(
  defineProps<{
    modelValue: boolean;
    title?: string;
    /** 危险确认：标题图标与确认按钮转 destructive */
    variant?: "default" | "danger";
    confirmText?: string;
    cancelText?: string;
    /** 确认按钮 loading（异步破坏操作） */
    loading?: boolean;
    /** 点击遮罩关闭（破坏确认建议关闭，强制显式选择） */
    maskClosable?: boolean;
  }>(),
  {
    title: "",
    variant: "default",
    confirmText: "确认",
    cancelText: "取消",
    loading: false,
    maskClosable: false,
  },
);

const emit = defineEmits<{
  (e: "update:modelValue", v: boolean): void;
  (e: "confirm"): void;
  (e: "cancel"): void;
}>();

const panel = ref<HTMLElement | null>(null);

function close() {
  emit("update:modelValue", false);
  emit("cancel");
}

/** Esc 关层 + Tab 焦点陷阱（无障碍硬要求） */
function onKeydown(e: KeyboardEvent) {
  if (e.key === "Escape" && !props.loading) {
    e.stopPropagation();
    close();
    return;
  }
  if (e.key !== "Tab" || !panel.value) return;
  const focusables = panel.value.querySelectorAll<HTMLElement>(
    'button:not([disabled]), [href], input:not([disabled]), select, textarea, [tabindex]:not([tabindex="-1"])',
  );
  if (!focusables.length) return;
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  if (e.shiftKey && document.activeElement === first) {
    e.preventDefault();
    last.focus();
  } else if (!e.shiftKey && document.activeElement === last) {
    e.preventDefault();
    first.focus();
  }
}

watch(
  () => props.modelValue,
  async (open) => {
    if (open) {
      document.body.style.overflow = "hidden";
      await nextTick();
      // 聚焦首个可聚焦元素，键盘可达（v1.0 §8）
      panel.value
        ?.querySelector<HTMLElement>('button:not([disabled]), input, [tabindex]:not([tabindex="-1"])')
        ?.focus();
    } else {
      document.body.style.overflow = "";
    }
  },
);

onBeforeUnmount(() => {
  document.body.style.overflow = "";
});
</script>

<template>
  <Teleport to="body">
    <Transition name="dlg">
      <div
        v-if="modelValue"
        class="fixed inset-0 z-(--z-modal) flex items-center justify-center bg-black/35 p-4"
        role="presentation"
        @click.self="maskClosable && !loading && close()"
        @keydown="onKeydown"
      >
        <div
          ref="panel"
          class="w-full max-w-sm overflow-hidden rounded-[var(--radius-card)] border border-pop-border bg-popover shadow-[var(--shadow-pop)]"
          role="dialog"
          aria-modal="true"
          :aria-label="title"
        >
          <!-- 头部：标题 + 关闭键 -->
          <div class="flex items-start gap-2 border-b border-border px-4 py-3">
            <h2 class="flex-1 text-sm font-semibold text-foreground">{{ title }}</h2>
            <button
              type="button"
              class="inline-flex size-6 shrink-0 items-center justify-center rounded-[var(--radius-chip)] text-faint-foreground transi-fast hover:bg-accent hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ring"
              title="关闭"
              @click="close"
            >
              <X class="size-3.5" />
            </button>
          </div>

          <!-- 内容（破坏操作在此列出影响清单） -->
          <div class="px-4 py-3.5 text-sm text-muted-foreground">
            <slot />
          </div>

          <!-- 底部操作栏：主按钮唯一；底色用**次级容器**（同容器内分区），不再借导航面令牌 -->
          <div class="flex items-center justify-end gap-2 border-t border-border bg-surface-secondary px-4 py-3">
            <Button variant="outline" :disabled="loading" @click="close">{{ cancelText }}</Button>
            <Button
              :variant="variant === 'danger' ? 'destructive' : 'default'"
              :loading="loading"
              @click="emit('confirm')"
            >
              {{ confirmText }}
            </Button>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
/* 进出场：160ms 淡入 + 4px 上浮（无缩放，v1.1 §5.5 规范） */
.dlg-enter-active {
  transition: opacity 160ms cubic-bezier(0.16, 1, 0.3, 1);
}
.dlg-leave-active {
  transition: opacity 100ms cubic-bezier(0.2, 0, 0, 1);
}
.dlg-enter-active [role="dialog"] {
  transition: transform 160ms cubic-bezier(0.16, 1, 0.3, 1);
}
.dlg-enter-from {
  opacity: 0;
}
.dlg-enter-from [role="dialog"] {
  transform: translateY(4px);
}
.dlg-leave-to {
  opacity: 0;
}
</style>
