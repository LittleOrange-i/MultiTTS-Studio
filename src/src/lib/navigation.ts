import type { Component } from "vue";
import {
  AudioLines,
  FileText,
  FolderOpen,
  Globe,
  Home,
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
      // 「离线语音包」独立向导已按需求下线（2026-11-07）：单段音频直接出包的
      // 路线质量不达标，离线包制作改为三大模型克隆 → 转译（在各模型向导的
      // 「导出离线包」步骤完成）。底模权重仍在「设置 → 引擎中心」维护。
      { label: "GSV", fullName: "GPT-SoVITS", icon: Target, to: "/wizard/gsv", platform: "gsv" },
      {
        label: "Index",
        fullName: "IndexTTS-2.5",
        icon: Zap,
        to: "/wizard/index",
        platform: "index",
      },
      {
        label: "Dots",
        fullName: "dots.tts",
        icon: Zap,
        to: "/wizard/dots",
        platform: "dots",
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
      // 「构建日志」记录离线语音包制作全过程（参数/阶段/逐轮指标/stderr/退出状态），
      // 落盘在 `<data_dir>/logs/build/*.jsonl`，是排障的主要证据来源。
      { label: "构建日志", fullName: "构建日志", icon: FileText, to: "/logs" },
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
  dots: "bg-plat-dots",
  breeze: "bg-plat-breeze",
  asr: "bg-plat-asr",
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
 * ## 判据演进（两处坑都踩过）
 *
 * 1. **初版用 `running`** —— Rust 侧该字段**恒为 `false`**（无进程探测实现，
 *    且引擎是按需启动的子进程、本就不存在常驻"运行中"态）→ 四个点**永远不亮**。
 * 2. **改用 `installed`** —— 但 `installed` 当时的语义是"`engines/<id>` 目录存在"，
 *    而全仓**没有任何代码会创建该目录**（权重全落在 `models/`）→ 权重下完后仍是 `false`，
 *    点还是不亮。这是真实的判定缺陷（v4.6 已在 Rust 侧修正 `installed` 语义）。
 *
 * 现在判据是**两个真实且已实现**的字段：
 * - `installed` —— 有可用资产（代码目录存在 或 权重已下载）
 * - `inference_weights_ready` —— **推理用**权重是否到位（与"有权重"不同，见 `assets.rs`）
 *
 * ## 视觉：就绪=实心彩点，未就绪=空心描边圈
 *
 * 未就绪画**空心圈**而非浅灰实心点：白侧栏上浅灰点几乎不可见，
 * 读起来像"渲染缺了个口"；空心圈保证位置始终有指示物，
 * "有点亮 = 能开跑"无需图例即可成立。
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
    text: "就绪",
    ready: true,
  };
}

/** 导航项 Tooltip 文案：平台项附带真实状态，避免"只看到一个不亮的点" */
export function navTooltip(item: NavItem, status: EngineStatus | undefined): string {
  return item.platform ? `${item.fullName} · ${engineDot(status).text}` : item.fullName;
}
