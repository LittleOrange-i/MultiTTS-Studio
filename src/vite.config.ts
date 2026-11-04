import vue from "@vitejs/plugin-vue";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite";
import { fileURLToPath } from "node:url";

// UI 设计方案 §7：@tailwindcss/vite 一行接入；tokens.css 为唯一主题源
export default defineConfig({
  plugins: [vue(), tailwindcss()],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  clearScreen: false,
  server: {
    port: 5180,
    strictPort: true,
    // Tauri 开发期：Rust 编译产物变化与日志不触发前端 HMR 重载
    watch: {
      ignored: ["**/src-tauri/**"],
    },
  },
});
