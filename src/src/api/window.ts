/**
 * 窗口控制接口层 —— Tauri `@tauri-apps/api/window` 的**唯一调用点**。
 *
 * ## 为什么单独抽一层
 *
 * 项目铁律：「`src/api/` 是唯一允许调用 Tauri IPC 的地方，组件/store 不得直接
 * `import @tauri-apps/api`」。此前 `AppTitleBar.vue`（窗口控制）与 `useTheme.ts`
 * （主题同步）各自直接 import，`SettingsView` / `WizardView` 直接 import
 * `plugin-dialog`——共 4 处越界，导致：
 * 1. 浏览器开发态需要各自写 `isTauri()` 守卫，重复且易漏；
 * 2. 窗口行为散落各处，无法统一降级与统一测试；
 * 3. 换 Tauri API 版本时要满仓库改 import。
 *
 * 收口到本文件后，越界点从 4 处降为 0，且**浏览器态自动降级为无操作**，
 * 调用方无需再关心运行时环境。
 */

/** 是否运行在 Tauri 运行时（与 `api/index.ts` 的判定保持一致） */
function isTauri(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

/** 懒加载窗口模块；浏览器态返回 null 以避免打包体积与报错 */
async function getWindowApi() {
  if (!isTauri()) return null;
  try {
    const mod = await import("@tauri-apps/api/window");
    return mod.getCurrentWindow();
  } catch {
    // 权限缺失或非桌面环境：返回 null，由调用方静默降级
    return null;
  }
}

/** 窗口当前是否最大化（浏览器态恒 false） */
export async function isWindowMaximized(): Promise<boolean> {
  const win = await getWindowApi();
  if (!win) return false;
  try {
    return await win.isMaximized();
  } catch {
    return false;
  }
}

/** 最小化窗口（浏览器态无操作） */
export async function minimizeWindow(): Promise<void> {
  const win = await getWindowApi();
  if (!win) return;
  try {
    await win.minimize();
  } catch {
    /* 权限缺失时不阻断界面交互 */
  }
}

/**
 * 切换最大化 / 还原，返回**切换后**的最大化状态。
 * 浏览器态返回 false。
 */
export async function toggleMaximizeWindow(): Promise<boolean> {
  const win = await getWindowApi();
  if (!win) return false;
  try {
    await win.toggleMaximize();
    return await win.isMaximized();
  } catch {
    return false;
  }
}

/** 关闭窗口（浏览器态无操作） */
export async function closeWindow(): Promise<void> {
  const win = await getWindowApi();
  if (!win) return;
  try {
    await win.close();
  } catch {
    /* 权限缺失时不阻断界面交互 */
  }
}

/**
 * 订阅窗口尺寸/状态变化（拖拽边缘最大化、系统快捷键等都会触发）。
 * 返回**取消订阅函数**；浏览器态返回空函数，调用方无需判空。
 */
export async function onWindowResized(handler: () => void): Promise<() => void> {
  const win = await getWindowApi();
  if (!win) return () => {};
  try {
    const unlisten = await win.onResized(handler);
    return unlisten;
  } catch {
    return () => {};
  }
}

/** 同步原生窗口主题（浏览器态无操作） */
export async function setWindowTheme(theme: "dark" | "light"): Promise<void> {
  const win = await getWindowApi();
  if (!win) return;
  try {
    await win.setTheme(theme);
  } catch {
    /* 权限缺失或非桌面环境时静默降级 */
  }
}
