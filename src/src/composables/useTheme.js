/**
 * 主题应用 composable（UI 设计方案 v1.1 §2 / §6.2）
 * 浅色为主推、暗色保底；同步原生窗口主题避免标题栏突兀
 */
import { watchEffect } from "vue";
import { useAppStore } from "@/stores/app";
export function useTheme() {
    const store = useAppStore();
    watchEffect(() => {
        // 浏览器态与 Tauri 态共用：document 主题类切换
        document.documentElement.classList.toggle("light", store.theme === "light");
        document.documentElement.classList.toggle("dark", store.theme === "dark");
        // Tauri 态：原生窗口边框/标题栏跟随应用主题（动态引入，浏览器态跳过）
        if (!("__TAURI_INTERNALS__" in window))
            return;
        import("@tauri-apps/api/window").then(({ getCurrentWindow }) => {
            getCurrentWindow().setTheme(store.theme).catch(() => {
                /* 权限缺失或非桌面环境时静默降级，不阻断 UI */
            });
        });
    });
    return store;
}
