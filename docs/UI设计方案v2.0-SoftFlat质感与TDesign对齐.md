# MultiTTS-Studio UI 视觉重构方案 · v2.0（Soft Flat 质感 + TDesign 对齐）

> 版本：v2.0 · 日期：2026-11-05
> 基线：v1.0（DesignSystem 与组件层级）+ v1.1（Windows 原生视觉迭代）——**结构与功能规格全部继续有效**
> 本文件性质：**v1.1 的质感覆盖层**——把「冷静扎实的 Fluent 桌面工具」升级为「柔软有质感的 Soft Flat」，并对齐 TDesign 语义令牌
> 设计基调：**Soft Flat**——扁平骨架 + 柔性材质暗示：无渐变网、无玻璃拟态，靠**三层背景材质 + 彩色环境阴影 + 面板内高光**三件事制造"实体感"
> 风格对标：**TDesign（令牌语义与色阶）+ Apple HIG 通透层次 + Linear（信息密度）+ 克制留白**

---

## 0. 变更边界（红线不变）

### 0.1 绝对不改动

| 维度 | 状态 |
|---|---|
| 三栏骨架、标题栏 56px、侧栏 232↔64px、检查器 300px、状态栏 32px | 不变 |
| 路由与页面清单、导航顺序、面包屑、⌘K 分组、向导步骤文案 | 不变 |
| `L1→L2→L3` 依赖方向、z-index 八档语义层 | 不变 |
| 全部业务交互流程、状态字段、mock 结构 | 不变 |
| 圆角四档 10/8/6/4 的**用量分配**（卡片10 / 菜单8 / 控件6 / 徽标4） | 不变（只微调数值对齐 TDesign） |
| v1.1 §4 原子统一态规范、§9 验收清单 | 全部沿用并扩展 |

### 0.2 本次仅改动

1. **背景**：单层纯色 → **三层材质叠加**（底色 + 品牌 wash + 细噪点纹理）；
2. **阴影**：中性灰阴影 → **彩色双层环境阴影**（主色/平台色参与，极低饱和）；
3. **面板**：新增**内高光**体系（顶部 1px 亮线 + 可选内描边），强化"实体面板"；
4. **组件状态**：为全部 L1/L2/L3 组件补齐**四态矩阵**（默认/悬停/激活/禁用），并新增 focus-visible 与 loading 态；
5. **组件补充**：按 v1.0 §3 补齐缺失的 9 个 L1 + 8 个 L3（本次给出规格与实施顺序）；
6. **令牌**：对齐 **TDesign 语义命名**（`--td-*` 对照层），品牌色仍保留翡翠（不切换为腾讯蓝，见 §7）。

---

## 1. Soft Flat 的三根支柱

| 支柱 | 手段 | 反面（禁止） |
|---|---|---|
| **① 三层背景材质** | 底色 + 品牌 wash 径向柔光 + 细噪点（SVG feTurbulence 内联） | 纯白/纯灰平铺、大面积渐变网、玻璃拟态 backdrop-blur |
| **② 彩色双层阴影** | 环境阴影（大半径、低不透明、带色相）+ 关键阴影（小半径、贴边、深色） | 单层 `0 1px 2px #0003`、纯黑重影、外发光 |
| **③ 面板内高光** | `inset 0 1px 0 rgba(255,255,255,.9)` 顶线 + 可选 `inset 0 0 0 1px` 内描边 | 无内高光的"纸片卡"、大面积玻璃反光 |

**Soft Flat 与 Flat 的分界线**：扁平骨架（无渐变按钮、无拟物贴图、圆角收敛），但**允许极轻的材质暗示**——这正是"高质感"与"白板"的差别。

---

## 2. 支柱①：三层背景材质

### 2.1 三层结构（`App.vue` 全局底 + 页面容器）

```
第 1 层 · 底色（Base）
  var(--bg-base)  浅色 #F5F5F5 / 暗色 #1A1A1C
  —— 提供整体明度基准，与卡片形成 3–5 点亮度差

第 2 层 · 品牌 wash（Brand Wash）
  radial-gradient，主色/平台色 4–7% 透明，2–3 个大光斑
  位置固定（右上 + 左下），blur 120px，pointer-events:none
  —— 让背景"有温度"，暗示品牌色而不抢内容

第 3 层 · 细噪点（Noise Grain）
  SVG feTurbulence 内联 data-URI，opacity .03（浅）/.05（暗）
  background-repeat: repeat; background-size: 160px
  —— 消除大面积纯色的"数码塑料感"，是 Soft Flat 质感的决定性一层
```

> 现有 `HomeView.vue` 已有 `.aurora-blob` 光斑（第 2 层雏形）——本次**上提到全局 `App.vue`**（所有页面共享），并从"平台色随机点缀"改为"品牌 wash 固定布局"，页面内不再各自实现。

### 2.2 实现规格（写入 `tokens.css`）

```css
:root {
  /* 三层材质 */
  --bg-base: var(--color-background);
  --wash-primary: color-mix(in oklab, var(--color-primary) 7%, transparent);
  --wash-plat: color-mix(in oklab, var(--color-plat-gsv) 5%, transparent);
  --noise-opacity: 0.03;
}

/* 全局背景层：固定在 #app 下，三栏骨架之上、内容之下 */
.app-canvas {
  position: fixed;
  inset: 0;
  z-index: var(--z-base);
  pointer-events: none;
  background: var(--bg-base);
}
.app-canvas::before {           /* 第 2 层：品牌 wash */
  content: "";
  position: absolute;
  inset: -20%;
  background:
    radial-gradient(38% 42% at 82% 6%, var(--wash-primary), transparent 70%),
    radial-gradient(34% 38% at 6% 92%, var(--wash-plat), transparent 70%);
  filter: blur(40px);
}
.app-canvas::after {            /* 第 3 层：细噪点 */
  content: "";
  position: absolute;
  inset: 0;
  opacity: var(--noise-opacity);
  background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='160' height='160'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.85' numOctaves='3'/%3E%3C/filter%3E%3Crect width='160' height='160' filter='url(%23n)'/%3E%3C/svg%3E");
  background-size: 160px 160px;
}
```

**关键约束**：
- 噪点**不参与**滚动（`position: fixed`）——避免滚动时"沙沙抖动"；
- 三栏骨架组件（标题栏/侧栏/检查器/状态栏）保持**不透明实底**（v1.1 §2 决策不推翻）——wash 与噪点只在**主内容区**透出，侧栏/标题栏压在其上形成层次；
- 若某页面需要"纯色工作台"（如素材表格页），页面容器可加 `.surface-solid` 覆盖（`background: var(--color-background)`）；
- `prefers-reduced-motion` 下 wash 静态（无 drift 动画）。

---

## 3. 支柱②：彩色双层阴影

### 3.1 双层的分工

| 层 | 命名 | 作用 | 色相 |
|---|---|---|---|
| 外层 · 环境 | ambient | 大面积、低不透明、大模糊半径，营造"浮起高度" | **带色相**（主色/平台色 4–8%） |
| 内层 · 关键 | contact | 小半径、贴边，勾勒与底面的接触边 | 中性深色（`rgba(0,0,0,.06–.10)`） |

> 传统桌面工具的阴影是"两层纯黑"（v1.1 已做双层但无色相）。Soft Flat 的升级点是**把外层换成极低饱和的品牌色**——肉眼看仍是灰影，但整屏会呈现"暖调统一"，这是"高质感"的主要来源。

### 3.2 阴影令牌（覆盖 v1.1 §2.7）

```css
:root {
  /* 卡片静止：环境层用主色 6% */
  --shadow-card:
    0 1px 2px color-mix(in oklab, var(--color-primary) 6%, transparent),
    0 6px 20px color-mix(in oklab, var(--color-primary) 8%, transparent),
    inset 0 1px 0 rgb(255 255 255 / 0.9);

  /* 卡片 hover：抬高一级，环境层加深到 10%、半径增大 */
  --shadow-raised:
    0 2px 4px color-mix(in oklab, var(--color-primary) 7%, transparent),
    0 12px 32px color-mix(in oklab, var(--color-primary) 12%, transparent),
    inset 0 1px 0 rgb(255 255 255 / 0.95);

  /* 弹层：最深的双层 */
  --shadow-pop:
    0 4px 8px color-mix(in oklab, var(--color-primary) 8%, transparent),
    0 16px 48px color-mix(in oklab, var(--color-primary) 16%, transparent);

  /* 控件：内高光 + 贴边影（"可按"的实体感） */
  --shadow-control:
    0 1px 1px rgb(0 0 0 / 0.05),
    inset 0 1px 0 rgb(255 255 255 / 0.75);

  /* 面板内高光（独立可用） */
  --shadow-inner-top: inset 0 1px 0 rgb(255 255 255 / 0.9);
}

/* 平台色阴影：用于带平台上下文的卡片（PlatformCard / VoiceAssetCard） */
.shadow-plat-offline { --ambient: var(--color-plat-offline); }
.shadow-plat-gsv     { --ambient: var(--color-plat-gsv); }
.shadow-plat-index   { --ambient: var(--color-plat-index); }
.shadow-plat-breeze  { --ambient: var(--color-plat-breeze); }
```

**暗色主题**：环境层改白色 4–6%（`rgba(255,255,255,.05)`）——深色下彩色阴影不可见，改用"亮边 halo"表达高度（v1.1 决策沿用）。

**性能红线**：彩色阴影用 `color-mix` 编译期展开为静态色值，**不得**在 hover 时切换 `filter/blur`（重绘代价高）；hover 只改 `box-shadow`（合成层友好）。

---

## 4. 支柱③：面板内高光

| 元素 | 内高光规格 |
|---|---|
| 卡片 / 面板 | `inset 0 1px 0 rgba(255,255,255,.9)`（已含在 `--shadow-card`） |
| 主按钮 | `inset 0 1px 0 rgba(255,255,255,.18)`（深色底上的"顶面受光"）+ 1px 深描边 |
| 次按钮 / 输入框 | `inset 0 1px 0 rgba(255,255,255,.75)` |
| 吸顶 header / 侧栏顶 | `inset 0 -1px 0` 分隔线替代阴影（保持扁平骨架） |
| 表格容器 | 卡片规格 + 表头底 `#F7F7F7`（比卡片浅一档，形成"表头凹陷"） |

**内高光 vs 描边**：内高光负责"顶面受光"，1px 描边负责"外轮廓"。两者叠加 = 实体面板；只有描边 = 纸片；只有内高光 = 塑料。**必须同时存在**。

---

## 5. 组件四态矩阵（本次核心交付）

统一以 v1.1 §4「原子统一态规范」为基线，四态 + 两补充态：

| 态 | 触发 | 底色 | 描边 | 阴影 | 文字 | 动效 |
|---|---|---|---|---|---|---|
| **默认** | — | `--color-card` / 主色实底 | 1px `--color-border-strong` | `--shadow-control` | `--color-foreground` | — |
| **悬停** | `:hover` | `--color-accent-subtle`（实底，非变色） | 1px `--color-border-hover` | `--shadow-raised`（卡片）/ 控件保持 | `--color-foreground` | 100ms |
| **激活** | `:active` | `--color-accent` | 描边不变 | `translateY(1px)` + 去外阴影 | `--color-foreground` | 60ms |
| **禁用** | `:disabled` / `[aria-disabled]` | `--color-muted` | 1px `--color-border-subtle` | 无 | `--color-faint-foreground` | `cursor:not-allowed` |
| ＋**焦点** | `:focus-visible` | 不变 | 2px `--color-ring` 实线（`offset:0`） | 内 1px 白环 | — | 无过渡 |
| ＋**加载** | `loading` | 不变 | 不变 | 不变 | 文字降为 `--color-muted-foreground` | 按钮内 spinner，禁用交互 |

### 5.1 逐组件四态落地清单

| 组件 | 需补齐的态 | 具体要求 |
|---|---|---|
| **Button**（5 变体） | 已有四态 ✅ | 补 `loading` prop（spinner + 自动 disabled）；主按钮补内高光 `.18` |
| **Badge** | 补 hover/disabled | hover 仅描边加深一档（不做位移）；disabled 用 `muted` 底 |
| **Card** | 补 hover/可点击态 | 可点击卡片才加 hover（描边 `--color-border-card-hover` + `--shadow-raised`）；静态卡片无 hover |
| **Input** | 已有四态 ✅ | 补 `readonly`（底色 `--color-accent-subtle`，无描边变化）、`error`（描边 `--color-destructive` + 下方 11px 红字） |
| **Progress** | 补 disabled | 禁用时填充降为 `--color-border-strong`，去流光 |
| **Tooltip** | 补 interactive | 目标 hover/focus 均触发（`group-hover` + `group-focus-visible`） |
| **Skeleton** | — | 保持呼吸脉冲（`skeleton-breathe`） |
| **新增 · Dialog** | 待建 | 遮罩 `rgba(0,0,0,.35)`（无 blur）；面板 10px 圆角 + `--shadow-pop` + 内高光；Esc 关层 + 焦点陷阱 |
| **新增 · Table** | 待建 | 容器卡片化；表头 `#F7F7F7`；行 hover `#F7F7F7`；选中行 `--color-primary-soft` + 左侧 3px 主色条 |
| **新增 · Toast** | 待建 | sonner 主题化：白底 + 1px 描边 + `--shadow-raised`；四变体（success/warning/error/info）用 Badge 同色系淡底 |

---

## 6. 组件补充清单与实施顺序

### 6.1 L1 原子层（补 9 个）

| 优先级 | 组件 | 依赖 | 说明 |
|---|---|---|---|
| P0 | `dialog` | reka-ui | 破坏操作二次确认（v1.0 §5 硬要求） |
| P0 | `toast`（Toaster 挂载） | vue-sonner（已装） | 异步反馈生命周期终点 |
| P0 | `table` | — | 素材库/资产库密集列表 |
| P1 | `dropdown-menu` | reka-ui | 批量操作、右键菜单（v1.1 §6.2/§6.3） |
| P1 | `select` | reka-ui | 表单 |
| P1 | `tabs` | reka-ui | 设置页/检查器分段 |
| P2 | `switch` `slider` `separator` | reka-ui | 表单与布局件 |

> **决策点**：v1.1 §6.2/§6.3 要求 Windows 原生观感（28px 条目、8px 容器圆角、双层阴影）——reka-ui 的无头内核 + 本项目令牌即可达成，**不必引入 TDesign Vue 组件库**（理由见 §7.3）。

### 6.2 L3 业务层（补 8 个）

| 优先级 | 组件 | 服务于 |
|---|---|---|
| P0 | `LicenseBadge` | 合规硬要求：Breeze 非商用徽标统一出口（当前散落为 Badge 变体） |
| P0 | `MaterialTable`（虚拟滚动） | 素材库（万级行 16ms 帧预算） |
| P1 | `WaveformPlayer`（Canvas + DPR） | 试听/切片选段 |
| P1 | `QualityReport`（红黄绿灯 + 人话） | 素材体检 |
| P1 | `SwitchPlatformDialog`（封存/翻录/放弃） | 三平台适配 §切换状态机 |
| P2 | `SpeakerForm`（名称/头像/性别/默认参数） | 离线包打包配置（v1 字段复用） |
| P2 | `TrainingMonitor` | 训练页抽取（当前逻辑内联在 view） |
| P2 | `DeployGuide`（手机导入三步） | 交付环节 |

---

## 7. TDesign 规范对齐策略

### 7.1 对齐维度与取舍

| 维度 | TDesign 基准 | 本项目策略 |
|---|---|---|
| **语义令牌命名** | `--td-brand-color` / `--td-bg-color-container` / `--td-text-color-primary` / `--td-border-level-1-color` | ✅ **新增对照层**：保留现有语义类（组件已全量引用，改动零成本），在 `tokens.css` 追加 `--td-*` 别名指向本令牌 |
| **控件高度** | 默认 32px | ✅ 已对齐（Button 32 / Input 32 / 行 36） |
| **圆角** | 控件 3px / 卡片 6px | 🔶 部分对齐：本项目 6px 控件 / 10px 卡片，**保留**（桌面工具密度下 10px 观感更现代；如需严格对齐改 8px，一行令牌即可） |
| **主色** | 腾讯蓝 `#0052d9` | ❌ **不切换**：本项目品牌语义是"声音/声波翡翠"（v1.0 决策），切蓝将丢失品类辨识度。采用"**TDesign 结构 + 自有品牌色**" |
| **文字透明度体系** | 90/60/40/26% | ✅ **对齐**：现有 `#1B1B1B / #525252 / #6E6E6E` 已满足对比度（≥13:1 / ≥7:1 / ≥5:1），改为透明度表达（`rgba(0,0,0,.9/.6/.4)`）以贴合 TDesign 语义 |
| **层级手段** | 优先描边与留白，阴影集中浮层 | ✅ 对齐（v1.1 已是此路线）；本次仅把"卡片阴影"从纯黑升级为彩色环境影，仍属克制范围 |
| **字号** | 正文 14/22、标题 600、最小 12px | 🔶 对齐：正文 14 ✅；本项目行高 1.4（TDesign 1.57），桌面密度下**保留** |

### 7.2 令牌对照层（追加到 `tokens.css`，不改现有）

```css
:root {
  /* ── TDesign 语义别名（供规范对照与团队协作，不替代现有类）── */
  --td-brand-color: var(--color-primary);
  --td-brand-color-hover: var(--color-primary-hover);
  --td-brand-color-active: var(--color-primary-active);
  --td-brand-color-light: var(--color-primary-soft);
  --td-bg-color-page: var(--color-background);
  --td-bg-color-container: var(--color-card);
  --td-bg-color-secondarycontainer: var(--color-sidebar);
  --td-text-color-primary: var(--color-foreground);
  --td-text-color-secondary: var(--color-muted-foreground);
  --td-text-color-placeholder: var(--color-faint-foreground);
  --td-border-level-1-color: var(--color-border-subtle);
  --td-border-level-2-color: var(--color-border);
  --td-error-color: var(--color-destructive);
  --td-success-color: var(--color-success);
  --td-warning-color: var(--color-warning);
  --td-radius-default: var(--radius-control);
  --td-radius-medium: var(--radius-card);
  --td-shadow-1: var(--shadow-card);
  --td-shadow-2: var(--shadow-raised);
  --td-shadow-3: var(--shadow-pop);
}
```

### 7.3 为何不直接引入 TDesign Vue 组件库

1. 现有 L1 组件（7 个）已是 CVA + Tailwind 4 的**token 驱动**实现，语义类全量引用——引入组件库会造成两套样式体系并存；
2. v1.1 §6 要求 Windows 原生观感（28px 菜单条目、12px 滚动条、无漂浮焦点环），与 TDesign 默认（Web 中后台、3px 圆角、更大内距）存在系统性偏差；
3. 无头内核 reka-ui 已安装，行为层（焦点/键盘/弹层）可直接复用，仅需写样式；
4. **结论：对齐 TDesign 的"语义与规范"，不复用其"实现"**——这也正是 TDesign 官方推荐的定制方式（替换 CSS 变量）。

---

## 8. 逐文件改造清单（22 文件 + 新增 17 组件）

| # | 文件 | 改造点 |
|---|---|---|
| 1 | `src/styles/tokens.css` | ① 三层材质令牌（`--bg-base` / `--wash-*` / `--noise-opacity`）；② 彩色双层阴影 5 个；③ TDesign 别名层；④ 文字透明度体系；⑤ `.app-canvas` 三层背景类 |
| 2 | `src/App.vue` | 挂载 `.app-canvas`（三栏骨架之下）；页面过渡动效沿用 |
| 3 | `components/ui/Button.vue` | 主按钮补内高光 `.18`；新增 `loading` prop |
| 4 | `components/ui/Badge.vue` | 补 hover/disabled |
| 5 | `components/ui/Card.vue` | 新增 `interactive` prop（可点击才 hover） |
| 6 | `components/ui/Input.vue` | 补 `readonly` / `error` |
| 7 | `components/ui/Progress.vue` | 补 disabled（去流光） |
| 8 | `components/ui/Tooltip.vue` | 补 `group-focus-visible` 触发 |
| 9 | `components/ui/Skeleton.vue` | 沿用 |
| 10 | `components/layout/AppTitleBar.vue` | 底改 `--color-window`；不参与 wash（保持实底） |
| 11 | `components/layout/AppSidebar.vue` | 底实灰不变；选中项补彩色环境阴影（主色 4%）替代纯黑 |
| 12 | `components/layout/AppInspector.vue` | 底实灰；小节卡片用新阴影令牌 |
| 13 | `components/layout/AppStatusBar.vue` | 沿用（仅阴影令牌替换） |
| 14 | `components/business/PlatformCard.vue` | 平台色环境阴影（`shadow-plat-*`）；内高光；hover 提阴影不位移（现有 `-translate-y-0.5` **删除**，违反 v1.1） |
| 15 | `components/business/VoiceAssetCard.vue` | 平台色环境阴影；声波柱改 `bg-plat-*`（当前硬编码 `plat-offline`，**修 bug**） |
| 16 | `components/business/CommandPalette.vue` | 面板用 `--shadow-pop` 彩色版；条目四态补全 |
| 17 | `views/HomeView.vue` | 删除页面内 `.aurora-blob`（上提全局）；卡片补新阴影 |
| 18 | `views/MaterialsView.vue` | 表头 `#F7F7F7`；`filtered()` 改 computed；行四态 |
| 19 | `views/VoicesView.vue` | 新建卡 hover 四态补全 |
| 20 | `views/WizardView.vue` | 拖拽区四态（默认/hover/拖拽中/禁用）；步骤条沿用 |
| 21 | `views/TrainingView.vue` | 阶段卡新阴影；进度条 disabled |
| 22 | `views/SettingsView.vue` | 引擎行四态；显存文案沿用"建议" |
| ＋ | **新增 L1（9）** | dialog / table / dropdown-menu / select / tabs / switch / slider / separator / toast |
| ＋ | **新增 L3（8）** | LicenseBadge / MaterialTable / WaveformPlayer / QualityReport / SwitchPlatformDialog / SpeakerForm / TrainingMonitor / DeployGuide |

---

## 9. 实施步骤（六阶段，依赖有序）

| 阶段 | 内容 | 产出 | 可并行 |
|---|---|---|---|
| **S1 · 令牌层**（0.5 天） | tokens.css 三层材质 + 彩色阴影 + TDesign 别名；`App.vue` 挂 `.app-canvas` | 全站底色与阴影一次性换新 | 前端基础，必须先做 |
| **S2 · 骨架层微调**（0.5 天） | 4 个骨架组件阴影令牌替换 + 侧栏选中彩色影 | 三栏骨架质感升级 | 依赖 S1 |
| **S3 · 现有组件四态**（1 天） | 6 个 L1 + 3 个 L3 补四态与 loading/error/readonly | 组件态矩阵完整 | 依赖 S1 |
| **S4 · 新组件（P0）**（1.5 天） | dialog / toast / table | 解锁破坏操作确认、异步反馈、密集列表 | 独立 |
| **S5 · 新组件（P1/P2）**（2 天） | dropdown-menu / select / tabs / switch / slider / separator；LicenseBadge / MaterialTable / WaveformPlayer / QualityReport | 补齐 v1.0 §3 清单 | 依赖 S3 |
| **S6 · 页面收口与验证**（1 天） | 6 个 view 改造 + 截图比对 + DoD 走查（§10） | 视觉验收通过 | 依赖 S3–S5 |

**关键依赖**：S1 是所有视觉变更的单一开关——**令牌先行**，否则后续组件改两次。S4 的 `table` 是 `MaterialTable`（虚拟滚动）的前置。

**验收方式**：`node scripts/screenshot-pages.mjs`（需先修 `/wizard/kuaishou` → `/wizard/offline` 路由）逐页截图，与 v1.1 基线做视觉比对。

---

## 10. 验收清单（v2.0 DoD，叠加于 v1.1 §9 之上）

**v1.1 全部条目继续有效**（圆角四档、无双位移、无 backdrop-blur、12px 滚动条、显存"建议"、Segoe UI 优先），新增：

- [ ] 背景三层齐备：底色 + 品牌 wash（2 光斑）+ 噪点（opacity ≤.05），且噪点不参与滚动
- [ ] 全站无"单层纯黑阴影"；卡片阴影环境层**含色相**（`color-mix` 主色 6–16%）
- [ ] 每张卡片/面板同时具备：1px 描边 + 双层彩色阴影 + 顶部内高光（三件套缺一不可）
- [ ] 全部 L1 组件具备默认/悬停/激活/禁用四态；可交互组件另有 focus-visible
- [ ] 按钮具备 `loading` 态；输入具备 `error`/`readonly` 态
- [ ] 无 `hover:-translate`、`active:scale`（v1.1 已禁，本次复核）
- [ ] `--td-*` 别名层存在且指向本令牌（TDesign 对照可用）
- [ ] 主色仍为翡翠（未切换腾讯蓝），选定理由记录在案
- [ ] 暗色下阴影改用亮边 halo，彩色阴影不生效
- [ ] hover 不触发 `filter/blur` 重绘（仅 `box-shadow`）

---

## 11. 风险与对策

| 风险 | 等级 | 对策 |
|---|---|---|
| 噪点纹在大屏造成可见噪斑 | 中 | opacity 上限 .05；baseFrequency .85；提供 `.noise-off` 开关（设置页可关） |
| 彩色阴影在低色域屏显脏 | 低 | 环境层饱和度 ≤8%；先浅色验证，暗色用 halo |
| 两层背景与三栏实底产生割裂 | 中 | wash 只在主内容区透出；骨架组件实底不变（已有层次基础） |
| 新增 17 组件拖慢功能开发 | 中 | 严格按 S4→S5 优先级；`table`/`dialog`/`toast` 为最高优先（功能页依赖） |
| 与 TDesign 的"结构对齐"被误解为"必须用其组件" | 低 | §7.3 明确记录决策；令牌别名层保证可随时对照 |
| 令牌先行未落地就改组件 | 高 | **S1 为硬前置**，S2–S6 一律等待 |

---

*本方案与《完成度评估-各模块开发状态与缺口清单.md》同日产出。UI 重构与后端 P0（sherpa PoC / aggregator_svc）**并行不冲突**：前者改前端表现层，后者建后端能力层，交汇点在 L3 业务组件的接口对接。*
