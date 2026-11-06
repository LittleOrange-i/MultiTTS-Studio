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
 * 订阅**原生窗口拖拽**事件，回调收到拖入文件的**真实绝对路径**。
 *
 * ## 为什么必须用原生事件而不是 HTML5 拖拽
 *
 * HTML5 的 `DragEvent.dataTransfer.files` 给的 `File` 对象
 * **拿不到本地绝对路径**（浏览器安全限制）—— 只有 `name` 与 `size`。
 * 而"上传素材"的本质是把它**复制进素材库**（`assets::import_material` 需要路径），
 * 所以必须走 Tauri 的原生 `onDragDropEvent`，它的 payload 直接带 `paths`。
 *
 * 实测踩到：此前用 HTML5 拖拽，`File.path` 恒为 `undefined`，
 * 于是素材只留在组件内存里、切步即丢（用户报告的"上传的音频没了"）。
 *
 * @returns 取消订阅函数；非桌面环境返回 `null`（调用方无需处理）
 */
export async function onFileDrop(
  handler: (paths: string[]) => void,
): Promise<(() => void) | null> {
  if (!isTauri()) return null;
  const { getCurrentWebview } = await import("@tauri-apps/api/webview");
  const unlisten = await getCurrentWebview().onDragDropEvent((event) => {
    if (event.payload.type === "drop") {
      handler(event.payload.paths);
    }
  });
  return unlisten;
}
