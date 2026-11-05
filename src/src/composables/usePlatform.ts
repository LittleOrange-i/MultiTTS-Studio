/**
 * 运行平台检测（用于窗口装饰的差异化布局）。
 *
 * 依据（不引入 @tauri-apps/plugin-os，避免额外依赖与权限）：
 * - WebView2（Windows）UA 含 "Windows"
 * - WKWebView（macOS）UA 含 "Macintosh" / "Mac OS X"
 * - WebKitGTK（Linux）UA 含 "Linux" 且不含 "Android"
 *
 * 窗口控件的位置因此不同：
 * - Windows / Linux：右侧（最小化 / 最大化 / 关闭）
 * - macOS：左侧（红 / 黄 / 绿 交通灯）
 */

export type DesktopOS = "windows" | "macos" | "linux" | "unknown";

/** 探测当前操作系统 */
export function detectOS(): DesktopOS {
  if (typeof navigator === "undefined") return "unknown";
  const ua = navigator.userAgent;
  if (/Windows/i.test(ua)) return "windows";
  if (/Macintosh|Mac OS X/i.test(ua)) return "macos";
  if (/Linux/i.test(ua) && !/Android/i.test(ua)) return "linux";
  return "unknown";
}

/** 窗口控件是否位于右侧（Windows/Linux 惯例） */
export function controlsOnRight(os: DesktopOS): boolean {
  return os !== "macos";
}
