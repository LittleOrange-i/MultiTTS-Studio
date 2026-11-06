/**
 * 全局快捷键（UI 设计方案 v1.0 §5 键盘规范）
 *
 * | 快捷键 | 行为 | 规范出处 |
 * |---|---|---|
 * | `⌘/Ctrl + K`     | 开合命令面板 | v1.0 §5 |
 * | `⌘/Ctrl + F`     | 跳转素材库并聚焦搜索框 | v1.0 §5「⌘F 搜索」 |
 * | `⌘/Ctrl + ⇧ + L` | 切换浅色/暗色主题 | 命令面板内该命令的 hint |
 * | `Esc`            | 关合浮层（命令面板 / 移动抽屉） | v1.0 §5「Esc 关层」 |
 *
 * ## 修复记录（v4.1）
 *
 * 此前**只实现了 ⌘K**，但 UI 上已经向用户承诺了另外几个键：
 * - 命令面板的「切换主题」条目 hint 写着 `⌘⇧L`；
 * - 素材库搜索框 placeholder 写着「（⌘F）」。
 *
 * 承诺了不存在的快捷键属于"UI 说谎"，与项目「诚实原则」冲突。
 * 现补齐实现；同时补上 `removeEventListener`（此前只挂不摘）。
 *
 * ## ⌘F 的实现方式
 *
 * 搜索框属于 `MaterialsView` 的局部状态，全局层不应直接持有其 DOM 引用。
 * 这里采用**单向请求信号**：按键时递增 `store.searchFocusRequest`，
 * 素材库页面 `watch` 该值自行聚焦，双方无需互相依赖。
 */
import { useAppStore } from "@/stores/app";
import { useRouter } from "vue-router";
import { useTheme } from "@/composables/useTheme";

/** 判断是否为"修饰键 + 字母"（Mac 用 ⌘，Windows/Linux 用 Ctrl） */
function isMod(e: KeyboardEvent): boolean {
  return e.ctrlKey || e.metaKey;
}

/** 按键是否为指定字母（大小写不敏感） */
function isKey(e: KeyboardEvent, key: string): boolean {
  return e.key.toLowerCase() === key;
}

/**
 * 注册全局快捷键。
 * @returns 注销函数 —— 建议在 `onBeforeUnmount` 中调用
 */
export function useGlobalShortcuts(): () => void {
  // 建立主题响应（本 composable 是应用级初始化入口，顺带挂载主题监听）
  useTheme();

  const store = useAppStore();
  const router = useRouter();

  function onKeydown(e: KeyboardEvent) {
    // ── ⌘K：开合命令面板 ──
    if (isMod(e) && !e.shiftKey && isKey(e, "k")) {
      e.preventDefault();
      store.cmdkOpen = !store.cmdkOpen;
      return;
    }

    // ── ⌘F：搜索素材（不在素材库则先跳转）──
    if (isMod(e) && !e.shiftKey && isKey(e, "f")) {
      // 命令面板打开时不抢占（面板内输入框需正常使用）
      if (store.cmdkOpen) return;
      e.preventDefault();
      // 先置位标志再跳转：素材库组件挂载时会检查该标志（详见 store.pendingSearchFocus 注释）
      store.requestSearchFocus();
      if (router.currentRoute.value.name !== "materials") {
        void router.push("/materials");
      }
      return;
    }

    // ── ⌘⇧L：切换主题 ──
    if (isMod(e) && e.shiftKey && isKey(e, "l")) {
      e.preventDefault();
      store.theme = store.theme === "dark" ? "light" : "dark";
      return;
    }

    // ── Esc：关合浮层 ──
    if (e.key === "Escape") {
      // 命令面板与 Dialog 各自处理自身的 Esc；这里兜底移动端抽屉
      if (store.mobileNavOpen) {
        store.mobileNavOpen = false;
      }
    }
  }

  window.addEventListener("keydown", onKeydown);

  return () => window.removeEventListener("keydown", onKeydown);
}
