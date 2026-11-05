/**
 * 本地音频/媒体播放辅助。
 *
 * Tauri 的 WebView 出于安全限制不能直接用 `file://` 读取本地文件，
 * 需经 `convertFileSrc` 转换为 `asset://`（Windows 上为 `http://asset.localhost/...`），
 * 该协议已在 tauri.conf.json 的 CSP 中放行（`asset:` + `http://asset.localhost`）。
 */
import { isTauri } from "./index";

/** 将本地绝对路径转换为 WebView 可加载的 URL */
export function convertFileSrc(path: string): string {
  if (!path) return "";
  // 已是 http/asset/blob URL，直接返回
  if (/^(https?|asset|blob|data):/i.test(path)) return path;

  if (!isTauri()) {
    // 浏览器开发态无法读取本地绝对路径，返回原值（调用方据此提示不可播放）
    return path;
  }

  // Tauri 2：asset 协议 URL 形如 http://asset.localhost/<encoded>
  // 不做同步 import 以免浏览器态报错，这里手工构造与官方 convertFileSrc 等价的结果
  const normalized = path.replace(/\\/g, "/");
  const encoded = normalized
    .split("/")
    .map((seg) => encodeURIComponent(seg))
    .join("/");
  return `http://asset.localhost/${encoded}`;
}

/** 该路径在当前环境下是否可能播放 */
export function isPlayable(path: string | null): boolean {
  if (!path) return false;
  if (/^(https?|blob|data):/i.test(path)) return true;
  if (path.startsWith("asset:")) return true;
  // 本地绝对路径仅在 Tauri 下可播
  return isTauri();
}
