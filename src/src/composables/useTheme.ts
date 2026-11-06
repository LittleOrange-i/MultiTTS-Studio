/**
 * 主题应用 composable（UI 设计方案 v1.1 §2 / §6.2；v4.1 修正）
 *
 * 浅色为主推、暗色保底；同步原生窗口主题避免标题栏突兀。
 *
 * ## v4.1 修正：只切 `.dark`，不再切 `.light`
 *
 * `tokens.css` 中**只有 `.dark` 选择器**——浅色即 `:root` 的默认值。
 * 此前这里（以及 `App.vue`）额外 toggle 了一个 `.light` 类，
 * 但该类从未在 CSS 中定义，属**无效操作**；更危险的是它会给人
 * "浅色也是一套显式主题"的错觉，一旦有人真去定义 `.light` 样式，
 * 就会出现"两套浅色定义同时生效"的隐性冲突。
 *
 * 现语义收口为：**「移除 `.dark`」= 浅色，「加上 `.dark`」= 暗色**。
 * 唯一入口在这里，`App.vue` 不再重复切换。
 */
import { watchEffect } from "vue";
import { useAppStore } from "@/stores/app";
import { setWindowTheme } from "@/api/window";

/** 暗色主题的根类名（与 tokens.css 的 `.dark` 选择器一一对应） */
const DARK_CLASS = "dark";

export function useTheme() {
  const store = useAppStore();

  watchEffect(() => {
    const isDark = store.theme === "dark";

    // 浏览器态与 Tauri 态共用：仅增删 .dark
    document.documentElement.classList.toggle(DARK_CLASS, isDark);
    // 让原生控件（滚动条、表单控件、文本选区）随主题切换配色
    document.documentElement.style.colorScheme = isDark ? "dark" : "light";

    // Tauri 态：原生窗口边框/标题栏跟随应用主题（经 api 层，浏览器态自动跳过）
    void setWindowTheme(store.theme);
  });

  return store;
}
