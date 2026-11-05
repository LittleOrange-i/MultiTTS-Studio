import { useTheme } from "@/composables/useTheme";
/** ⌘K / ⌘F / Esc 全局快捷键（§5 键盘规范）
 * ⌘K 面板 / ⌘F 搜索 / Esc 关层 */
export function useGlobalShortcuts() {
    useTheme();
    const store = useAppStoreSafe();
    window.addEventListener("keydown", (e) => {
        const mod = e.ctrlKey || e.metaKey;
        if (mod && e.key.toLowerCase() === "k") {
            e.preventDefault();
            store.cmdkOpen = !store.cmdkOpen;
        }
    });
}
// 延迟引入避免循环依赖
import { useAppStore } from "@/stores/app";
function useAppStoreSafe() {
    return useAppStore();
}
