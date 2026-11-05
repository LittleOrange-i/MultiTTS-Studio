import { createApp } from "vue";
import { createPinia } from "pinia";
import App from "./App.vue";
import router from "./router";

// 字体（v3.0）：variable font，按需引入以控制体积
// - Inter Variable：拉丁字母与数字（x-height 大，清晰）
// - Noto Sans SC Variable：中文（与 Inter 字重匹配，替代系统雅黑）
// - JetBrains Mono Variable：等宽（路径/数值/哈希）
import "@fontsource-variable/inter";
import "@fontsource-variable/noto-sans-sc";
import "@fontsource-variable/jetbrains-mono";

import "./styles/tokens.css";

createApp(App).use(createPinia()).use(router).mount("#app");
