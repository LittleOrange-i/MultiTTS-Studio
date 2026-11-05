<script setup lang="ts">
import { Toaster } from "vue-sonner";
import "vue-sonner/style.css";

/**
 * L1 原子层 · Toaster（v2.0 §6.1 P0 新增）
 * 挂载点：App.vue 根级（此前 vue-sonner 已安装但未挂载 —— 依赖空转）
 * 主题化：白底 + 1px 描边 + 彩色双层阴影，闭环 v1.0 §5「失败 → Toast(error)」规范
 * 位置：右下角堆叠；时长 4s；四变体色系与 Badge 一致（success/warning/error/info）
 * 用法：import { toast } from "vue-sonner"; toast.success("已保存")
 */
</script>

<template>
  <Toaster
    position="bottom-right"
    :duration="4000"
    :visible-toasts="3"
    close-button
    class="toaster-soft"
  />
</template>

<style>
/* vue-sonner 主题化：对齐本项目令牌（Soft Flat 卡片三件套） */
.toaster-soft [data-sonner-toast] {
  border-radius: var(--radius-card) !important;
  border: 1px solid var(--color-border) !important;
  background: var(--color-card) !important;
  color: var(--color-foreground) !important;
  box-shadow: var(--shadow-raised) !important;
  font-family: var(--font-sans);
  font-size: var(--text-sm);
}
/* 四变体：左侧 3px 语义色条（与 Badge 同色系） */
.toaster-soft [data-sonner-toast][data-type="success"] {
  border-left: 3px solid var(--color-success) !important;
}
.toaster-soft [data-sonner-toast][data-type="warning"] {
  border-left: 3px solid var(--color-warning) !important;
}
.toaster-soft [data-sonner-toast][data-type="error"] {
  border-left: 3px solid var(--color-destructive) !important;
}
.toaster-soft [data-sonner-toast][data-type="info"] {
  border-left: 3px solid var(--color-primary) !important;
}
</style>
