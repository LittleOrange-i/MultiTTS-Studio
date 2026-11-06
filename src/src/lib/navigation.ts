import type { Component } from "vue";
import {
  AudioLines,
  FolderOpen,
  Globe,
  Home,
  Package,
  Palette,
  Settings,
  Target,
  Zap,
} from "lucide-vue-next";
import type { EngineStatus } from "@/api";
import type { Platform } from "@/stores/app";

/**
 * L1 · 导航结构（桌面侧栏与移动抽屉**共用**的唯一数据源）
 *
 * ## 为什么要抽成独立模块
 *
 * 此前 `AppSidebar.vue` 与 `AppMobileNav.vue` 各自维护一份 `nav` 数组、
 * 一份平台色映射、一份 `engineDotClass` —— 三处重复。后果是：
 * 新增「代理」项要改两个文件；且两处命名**已经发生分歧**
 * （桌面写 `GSV`、移动写 `GPT-SoVITS`，同一入口两个名字）。
 *
 * 收敛为单一定义后，`label` / `fullName` 两个字段各取所需：
 * 桌面侧栏宽度紧张用紧凑 `label`，移动端宽度充裕且触屏无 Tooltip 故用 `fullName`。
 * 命名口径从此只有一处可改。
 */

export interface NavItem {
  /** 紧凑标签（宽度敏感的侧栏用，如 `GSV`） */
  label: string;
  /** 完整名称（Tooltip 与移动端用，如 `GPT-SoVITS`） */
  fullName: string;
  icon: Component;
  to: string;
  /**
   * 该项对应的引擎。存在时导航项右侧显示真实安装状态点。
   *
   * 此前该字段只写在侧栏的 `nav` 里却**无任何消费方**（死数据），
   * 状态点另在侧栏底部用四个常驻圆点表达 —— 那份是恒灰的（见 `engineDot`）。
   */
  platform?: Platform;
}

export interface NavGroup {
  /**
   * 分组标题。
   *
   * **首组的标题不渲染**（`title` 仅作语义标注）：首页本就是首位独立项，
   * 再叠一个「工作台」小标题会与骨架自身形成两层标签。渲染规则统一为
   * "跳过 `gi === 0`" —— 桌面侧栏与移动抽屉两端一致（此前两端行为不同）。
   */
  title: string;
  items: NavItem[];
}

/** 分组顺序即信息架构：工作台 → 创作平台 → 资产 → 系统 */
export const NAV_GROUPS: NavGroup[] = [
  {
    title: "工作台",
    items: [{ label: "首页", fullName: "首页", icon: Home, to: "/" }],
  },
  {
    title: "创作平台",
    items: [
      {
        label: "离线包",
        fullName: "离线语音包",
        icon: Package,
        to: "/wizard/offline",
        platform: "offline",
      },
      { label: "GSV", fullName: "GPT-SoVITS", icon: Target, to: "/wizard/gsv", platform: "gsv" },
      {
        label: "Index",
        fullName: "IndexTTS-2.5",
        icon: Zap,
        to: "/wizard/index",
        platform: "index",
      },
      {
        label: "Breeze",
        fullName: "BreezeTTS-2",
        icon: Palette,
        to: "/wizard/breeze",
        platform: "breeze",
      },
    ],
  },
  {
    title: "资产",
    items: [
      { label: "素材库", fullName: "素材库", icon: FolderOpen, to: "/materials" },
      { label: "音色库", fullName: "音色库", icon: AudioLines, to: "/voices" },
    ],
  },
  {
    title: "系统",
    items: [
      { label: "代理", fullName: "网络代理", icon: Globe, to: "/proxy" },
      { label: "设置", fullName: "设置", icon: Settings, to: "/settings" },
    ],
  },
];

/** 平台色（与 `tokens.css` 的 `--color-plat-*` 一一对应） */
const PLATFORM_DOT: Record<Platform, string> = {
  offline: "bg-plat-offline",
  gsv: "bg-plat-gsv",
  index: "bg-plat-index",
  breeze: "bg-plat-breeze",
};

export interface EngineDot {
  /** 圆点的类名 */
  cls: string;
  /** 人话状态（Tooltip 用） */
  text: string;
  /** 是否**真正可用**（已安装且推理权重就绪） */
  ready: boolean;
}

/**
 * 引擎状态点。
 *
 * ## 为什么不采用 `running` 字段
 *
 * Rust 侧 `assets.rs` 的 `running` **恒为 `false`** —— 全仓没有任何进程探测实现，
 * 且引擎在本项目里都是**按需启动的子进程**（非常驻服务），本就不存在"正在运行"这个状态。
 * 若照搬 `e.running ? 平台色 : 灰` 的写法，结果是四个点**永远不亮**：
 * 既是无效信息，也等于 UI 承诺了一个后端做不到的状态。
 *
 * 故改为如实反映两个**真实且已实现**的字段：
 * - `installed` —— 引擎目录是否存在
 * - `inference_weights_ready` —— **推理用**权重是否到位（与"有权重"不同，见 `assets.rs`）
 *
 * ## 视觉：就绪=实心彩点，未就绪=空心描边圈
 *
 * 初版让未就绪也画**浅灰实心点**，实测在白侧栏上几乎不可见 ——
 * 读起来像"渲染缺了个口"而不是"未安装"。改为空心描边后：
 * 位置上始终有指示物（不会让人以为漏渲染），但**只有真正能用的才亮起实心彩点**，
 * 于是"有点亮 = 能开跑"这条规则无需图例即可成立。
 * 具体状态文案由 Tooltip 补充（不会因为视觉简化而丢信息）。
 */
export function engineDot(status: EngineStatus | undefined): EngineDot {
  if (!status || !status.installed) {
    return { cls: "border border-border-strong", text: "未安装", ready: false };
  }
  if (!status.inference_weights_ready) {
    return { cls: "border border-faint-foreground/60", text: "已安装 · 权重未就绪", ready: false };
  }
  return {
    cls: PLATFORM_DOT[status.id as Platform] ?? "bg-plat-offline",
    text: "已就绪",
    ready: true,
  };
}

/** 导航项 Tooltip 文案：平台项附带真实状态，避免"只看到一个不亮的点" */
export function navTooltip(item: NavItem, status: EngineStatus | undefined): string {
  return item.platform ? `${item.fullName} · ${engineDot(status).text}` : item.fullName;
}
