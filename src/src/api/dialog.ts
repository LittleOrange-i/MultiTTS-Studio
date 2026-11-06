/**
 * 原生对话框接口层 —— Tauri `@tauri-apps/plugin-dialog` 的**唯一调用点**。
 *
 * ## 为什么单独抽一层
 *
 * 项目铁律：「`src/api/` 是唯一允许调用 Tauri IPC 的地方」。
 * 此前 `SettingsView.vue` 与 `WizardView.vue` 各自直接
 * `await import("@tauri-apps/plugin-dialog")`，并各自复制一份 `isTauri()` 守卫
 * 与 try/catch 模板——属重复代码 + 架构越界。
 *
 * 收口后：调用方只需 `const dir = await pickDirectory()`，
 * 浏览器态自动返回 `null`（表示"该环境不支持"），无需再写运行时判断。
 */
import { isTauri } from "./index";

/** 音频文件扩展名（导入参考音频用） */
export const AUDIO_EXTENSIONS = ["wav", "mp3", "m4a", "flac", "ogg", "aac"] as const;

/** 离线语音包扩展名（导入已有语音包用） */
export const PACKAGE_EXTENSIONS = ["zip"] as const;

/** 头像图片扩展名 */
export const IMAGE_EXTENSIONS = ["png", "jpg", "jpeg", "webp"] as const;

/** 媒体文件扩展名（素材导入用：音频 + 视频） */
export const MEDIA_EXTENSIONS = [
  "wav",
  "mp3",
  "m4a",
  "flac",
  "ogg",
  "aac",
  "wma",
  "mp4",
  "mkv",
  "mov",
  "avi",
  "webm",
] as const;

/**
 * 打开原生"选择文件夹"对话框。
 * @returns 选中的绝对路径；用户取消或非桌面环境返回 `null`
 */
export async function pickDirectory(title?: string): Promise<string | null> {
  if (!isTauri()) return null;
  const { open } = await import("@tauri-apps/plugin-dialog");
  const picked = await open({
    directory: true,
    multiple: false,
    ...(title ? { title } : {}),
  });
  // open() 在 directory 模式下返回 string | null（类型上是 string | string[] | null）
  return typeof picked === "string" ? picked : null;
}

/**
 * 打开原生"选择文件"对话框。
 * @param extensions 允许的扩展名（不含点）；省略则不过滤
 * @param label      过滤器展示名（如"音频"）
 * @returns 选中的绝对路径；用户取消或非桌面环境返回 `null`
 */
export async function pickFile(
  extensions?: readonly string[],
  label = "文件",
): Promise<string | null> {
  if (!isTauri()) return null;
  const { open } = await import("@tauri-apps/plugin-dialog");
  const picked = await open({
    multiple: false,
    directory: false,
    ...(extensions?.length ? { filters: [{ name: label, extensions: [...extensions] }] } : {}),
  });
  return typeof picked === "string" ? picked : null;
}

/**
 * 打开原生"选择文件"对话框并**允许一次选多个**。
 * @returns 选中的绝对路径数组；取消或非桌面环境返回 `[]`
 */
export async function pickFiles(
  extensions?: readonly string[],
  label = "文件",
): Promise<string[]> {
  if (!isTauri()) return [];
  const { open } = await import("@tauri-apps/plugin-dialog");
  const picked = await open({
    multiple: true,
    directory: false,
    ...(extensions?.length ? { filters: [{ name: label, extensions: [...extensions] }] } : {}),
  });
  if (typeof picked === "string") return [picked];
  return Array.isArray(picked) ? picked : [];
}

/**
 * 原生窗口拖拽事件的回调载荷。
 *
 * - `enter` / `drop`：带 `paths`（拖入/放下的文件**真实绝对路径**）
 * - `over`：仅坐标变化（用于高亮）
 * - `leave`：拖出窗口或取消（撤销高亮）
 */
export type FileDropEvent =
  | { type: "enter"; paths: string[] }
  | { type: "over" }
  | { type: "leave" }
  | { type: "drop"; paths: string[] };

/**
 * 订阅**原生窗口拖拽**事件，回调收到拖入文件的**真实绝对路径**。
 *
 * ## 为什么必须用原生事件而不是 HTML5 拖拽
 *
 * **在 Windows 上这不是"更优选择"，而是唯一可行路径。**
 * Tauri 的 `dragDropEnabled` 默认为 `true`，此时它会调用 `RevokeDragDrop()`
 * **撤销 WebView2 自己的拖放目标**并注册一个原生 OLE 目标，
 * 而该目标**只认 `CF_HDROP`**（操作系统级文件拖放）。
 * 于是页面内的 `dragover` / `drop` **完全不触发**，鼠标显示 🚫（`DROPEFFECT_NONE`）。
 *
 * 这是平台已知行为（macOS/Linux 的 AppKit/GTK 允许共存，故仅在 Windows 上暴露）。
 * Tauri 官方文档一句话点明："Disabling it is required to use HTML5 drag and drop
 * on the frontend on Windows." —— 但我们**需要真实路径**（复制素材进库），
 * 所以正确做法是**保留原生处理、用原生事件**，而不是关掉它。
 *
 * ## 顺带修掉的缺陷
 *
 * 此前只处理了 `drop`，而 DOM 上仍绑着 `@dragover`/`@dragleave` 驱动高亮 ——
 * 那两条路是死代码（Windows 上不触发），导致**拖拽时高亮永远不亮**。
 * 现由原生 `enter`/`over`/`leave` 驱动，与 `drop` 同源，行为一致。
 *
 * @returns 取消订阅函数；非桌面环境返回 `null`（调用方无需处理）
 */
export async function onFileDrop(
  handler: (e: FileDropEvent) => void,
): Promise<(() => void) | null> {
  if (!isTauri()) return null;
  const { getCurrentWebview } = await import("@tauri-apps/api/webview");
  const unlisten = await getCurrentWebview().onDragDropEvent((event) => {
    const p = event.payload;
    switch (p.type) {
      case "enter":
        handler({ type: "enter", paths: p.paths });
        break;
      case "over":
        handler({ type: "over" });
        break;
      case "leave":
        handler({ type: "leave" });
        break;
      case "drop":
        handler({ type: "drop", paths: p.paths });
        break;
    }
  });
  return unlisten;
}
