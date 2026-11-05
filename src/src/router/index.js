import { createRouter, createWebHistory } from "vue-router";
/** 路由（§4 核心页面映射；向导页 hideInspector） */
const router = createRouter({
    history: createWebHistory(),
    routes: [
        {
            path: "/",
            name: "home",
            component: () => import("@/views/HomeView.vue"),
        },
        {
            path: "/wizard/:platform",
            name: "wizard",
            component: () => import("@/views/WizardView.vue"),
            meta: { hideInspector: true },
            props: true,
        },
        {
            path: "/training",
            name: "training",
            component: () => import("@/views/TrainingView.vue"),
            // 该页自带右栏 Inspector 内容（ownInspector），骨架层默认不挂载（§2 按路由元信息挂载）
            meta: { ownInspector: true },
        },
        {
            path: "/materials",
            name: "materials",
            component: () => import("@/views/MaterialsView.vue"),
            // 该页自带右栏 Inspector 内容（ownInspector），骨架层默认不挂载（§2 按路由元信息挂载）
            meta: { ownInspector: true },
        },
        {
            path: "/voices",
            name: "voices",
            component: () => import("@/views/VoicesView.vue"),
        },
        {
            path: "/settings",
            name: "settings",
            component: () => import("@/views/SettingsView.vue"),
        },
    ],
});
export default router;
