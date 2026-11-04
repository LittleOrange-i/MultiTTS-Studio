import { watchEffect } from "vue";
import { useAppStore } from "@/stores/app";

/** 主题应用 composable：暗色默认；.light 类切换（§0 主题决策） */
export function useTheme() {
  const store = useAppStore();

  watchEffect(() => {
    document.documentElement.classList.toggle("light", store.theme === "light");
    document.documentElement.classList.toggle("dark", store.theme === "dark");
  });

  return store;
}
