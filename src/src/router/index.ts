import { createRouter, createWebHistory } from "vue-router";

/**
 * 右栏检查器（Inspector）挂载模式。
 *
 * - `own`    —— **由页面自己渲染** `<AppInspector>` 并填充内容。
 * - `hidden` —— 该页不显示右栏（如向导页：横向流程需要整屏宽度）。
 *
 * ## 为什么改成"页面自持"而不是"骨架层代渲染"
 *
 * 此前存在**三套重叠且互不相干的元信息**，职责不清：
 * - `App.vue` 判断 `route.meta.inspector === true` 决定是否渲染一个**空槽位**检查器，
 *   但 6 条路由**从未声明该字段** → 该分支永不成立，骨架层检查器形同虚设；
 * - `meta.ownInspector` 在两条路由上被声明，却**没有任何代码读取**；
 * - `meta.hideInspector` 只在 `AppInspector.vue` 内部被读取，用于反向抑制。
 *
 * 现统一为**单一枚举**：骨架层不再参与检查器渲染，需要右栏的页面自行挂载
 * （素材库 / 训练监控即如此）。好处是"谁显示右栏"一目了然，也杜绝了
 * "空槽位白占 300px" 的视觉缺陷。
 */
export type InspectorMode = "own" | "hidden";

declare module "vue-router" {
  interface RouteMeta {
    /** 右栏模式；未声明视同 `hidden`（显式声明便于区分"刻意不要"与"漏写"） */
    inspector?: InspectorMode;
  }
}

/** 路由（§4 核心页面映射） */
const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: "/",
      name: "home",
      component: () => import("@/views/HomeView.vue"),
      // 平台选择页：整屏铺开平台卡，无需上下文面板
      meta: { inspector: "hidden" },
    },
    {
      path: "/wizard/:platform",
      name: "wizard",
      component: () => import("@/views/WizardView.vue"),
      // 向导：吸顶步骤条 + 吸底操作栏已占满纵向，横向亦需整屏宽度
      meta: { inspector: "hidden" },
      props: true,
    },
    {
      path: "/training",
      name: "training",
      component: () => import("@/views/TrainingView.vue"),
      // 页面自带右栏内容（loss 曲线 / 实时资源占用）
      meta: { inspector: "own" },
    },
    {
      path: "/materials",
      name: "materials",
      component: () => import("@/views/MaterialsView.vue"),
      // 页面自带右栏内容（选中素材的真实元数据）
      meta: { inspector: "own" },
    },
    {
      path: "/voices",
      name: "voices",
      component: () => import("@/views/VoicesView.vue"),
      // 卡墙为自适应栅格；音色参数面板待 M3 资产库深化时补充
      meta: { inspector: "hidden" },
    },
    {
      path: "/proxy",
      name: "proxy",
      component: () => import("@/views/ProxyView.vue"),
      // 代理配置独立成页（代理总开关 / 来源 / 连通性测试）
      meta: { inspector: "hidden" },
    },
    {
      path: "/settings",
      name: "settings",
      component: () => import("@/views/SettingsView.vue"),
      // 单列设置流，无需上下文面板
      meta: { inspector: "hidden" },
    },
    {
      /**
       * 拖放诊断探针（**开发工具**，不在导航中暴露，仅手动输入地址访问）。
       *
       * 存在的理由：Windows 上"拖拽显示 🚫"有多个互不相干的原因
       * （Tauri 劫持 HTML5 拖放 / UIPI 权限拦截 / 订阅未生效），
       * 只看现象无法定位。此页同时记录 DOM 层与原生层事件并自动给结论。
       *
       * 定位完成后可整体删除，不影响任何产品功能。
       */
      path: "/drag-probe",
      name: "drag-probe",
      component: () => import("@/views/DragProbeView.vue"),
      meta: { inspector: "hidden" },
    },
  ],
});

export default router;
