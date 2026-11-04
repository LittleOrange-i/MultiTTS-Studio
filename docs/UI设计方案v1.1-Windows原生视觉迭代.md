# MultiTTS-Studio UI 视觉迭代方案 · v1.1（Windows 原生生产力工具风）

> 版本：v1.1 · 日期：2026-11-04
> 基线：[UI设计方案-DesignSystem与组件层级.md](./UI设计方案-DesignSystem与组件层级.md)（v1.0，**结构与功能规格全部继续有效**）
> 本文件性质：**v1.0 的视觉覆盖层**——只替换"长什么样"，不改"是什么"与"怎么用"
> 设计基调：**Fluent / Windows 11 原生桌面工具**——冷静、扎实、有重量感
> 风格对标：**Windows 11 资源管理器（分层与密度）+ PowerToys（控件克制）+ Audition / OBS（专业音频工具）+ VS Code（列表与菜单）**
> 主推主题：**浅色**（暗色保底可用）

---

## 0. 变更边界（先划清红线）

### 0.1 绝对不改动

| 维度 | 状态 |
|---|---|
| 三栏骨架、标题栏 56px、侧栏 232↔64px、检查器 300px、状态栏 32px | 尺寸与结构不变 |
| 路由与页面清单（首页 / 向导 / 训练 / 素材库 / 音色库 / 设置） | 不变 |
| 导航菜单项及顺序、面包屑、⌘K 命令项与分组、向导五步文案 | 不变 |
| 组件清单与 `L1→L2→L3` 依赖方向、z-index 八档语义层 | 不变 |
| 全部业务交互流程、状态字段、数据 mock 结构 | 不变 |
| v1.0 §5 的加载 / 空状态 / 破坏操作 / 长任务 / 失败规范 | 全部沿用 |
| v1.0 §8 验收清单 | 全部沿用 |

### 0.2 仅本次改动

1. **显存语义从"硬性需求"降为"建议值"**（§7，唯一的功能性文案变更，见 §7.1）；
2. 其余全部为视觉层：色值、描边、阴影、圆角、间距、字重、字体、动效、原生控件样式。

---

## 1. 问题诊断：虚浮感从哪里来

Tauri 只是壳（WebView + Rust），**"套壳感"并非 Tauri 造成，而是网页 SaaS 视觉语言被直接搬进桌面窗口**。逐条归因：

| # | v1.0 现状（虚浮根因） | 桌面工具应有做法 |
|---|---|---|
| 1 | 单一浅底 + 纯白卡片，无面板灰阶分层，窗口像"浮在桌面上" | **四层灰阶底座**：标题栏 < 侧栏 < 内容区 < 卡片 |
| 2 | 卡片单层极淡阴影；`Badge` 用 `border-transparent` | **1px 实描边 + 双层阴影 + 顶部 1px 内高光**（实体厚度） |
| 3 | `rounded-xl / 2xl` 大圆角；15% 半透明大色块；圆形图标底 | 圆角收到 **10 / 8 / 6 / 4 四档**；图标底改**小方角块**；淡填充改"淡底 + 同色描边" |
| 4 | `hover:-translate-y-0.5` 上浮、`active:scale-[0.98]` 缩放 | **禁止位移与缩放**，只改描边/底色/阴影一级 |
| 5 | 标题栏、吸顶栏、遮罩广泛使用 `bg-*/80 + backdrop-blur` | **面板全部改不透明实底**，用 1px 分隔线建立边界 |
| 6 | 11px 浅灰辅助字铺满全屏，主次难辨 | 主文本高对比、次级加深，**弱灰只留 ≤15% 面积** |
| 7 | Inter 网页字体 + 宽松行高 + 32–40px 容器内距 | **Segoe UI 系统栈**；行高 1.4；容器 24px、卡片 12–14px |
| 8 | 6px 细线滚动条、无描边标签、无原生下拉/右键菜单 | **12px Windows 滚动条、带描边标签、28px 条目菜单** |

**结论**：虚浮 = 缺分层 × 缺描边 × 缺阴影 × 大圆角 × 位移动效 × 网页字体，六者叠加。本方案逐条反向收敛。

---

## 2. Design Tokens 覆盖表（`src/styles/tokens.css` 为唯一主题源）

### 2.1 四层灰阶底座（浅色主推）

| Token（新增） | 值 | 用途 |
|---|---|---|
| `--color-window` | `#EBEBEB` | 标题栏、状态栏（最深层） |
| `--color-sidebar` | `#F0F0F0` | 侧边栏、检查器 |
| `--color-background` | `#F5F5F5` | 主内容区底（覆盖 v1.0 亮色 `0.985`） |
| `--color-card` | `#FFFFFF` | 卡片、表格、面板（最亮层） |

> 每级亮度差约 3–5 个点，肉眼可辨但不脏——这是"桌面应用"与"网页"的分水岭。

### 2.2 描边三档

| Token | 值 | 用途 |
|---|---|---|
| `--color-border` | `#DCDCDC` | 卡片 / 面板 / 分隔线默认 |
| `--color-border-strong` | `#C9C9C9` | 输入框、按钮、菜单外框 |
| `--color-border-subtle` | `#EAEAEA` | 表格行分隔 |

### 2.3 文本三级（对比度硬指标）

| Token | 值 | 对比度 | 用途 |
|---|---|---|---|
| `--color-foreground` | `#1B1B1B` | ≥13:1 | 主文本、标题 |
| `--color-muted-foreground` | `#525252` | ≥7:1 | 次级说明、表头、元信息 |
| `--color-faint-foreground` | `#6E6E6E` | ≥5:1 | 弱灰辅助，**面积占比 ≤15%** |

> v1.0 `muted-foreground = oklch(0.536)`（≈`#7A7A7A`）是"糊"的主因，整体加深至 `#525252`。

### 2.4 主色与状态色（降饱和 + 压明度）

| Token | 值 | 说明 |
|---|---|---|
| `--color-primary` | `#0F6B52` | 深翡翠（替代 v1.0 亮翡翠 `0.696 0.17 162.48`） |
| `--color-primary-hover` | `#0B5A45` | |
| `--color-primary-active` | `#084838` | |
| `--color-primary-soft` | `#E7F2EE` | 选中淡底（替代 15% 透明填充） |
| `--color-accent` | `#E6E6E6` | hover 实底（必须有底，不能只变色） |
| `--color-accent-subtle` | `#F5F5F5` | 轻 hover |
| `--color-destructive` | `#B42318` | 危险实色 |
| `--color-success` | `#0F6B52` | 成功文本 |
| `--color-warning` | `#8A5A00` | 警示文本（保证 4.5:1） |

### 2.5 平台色（仅色条 / 图标 / 徽标文字，禁止大面积淡色铺底）

| 平台 | Token | v1.0 | **v1.1** |
|---|---|---|---|
| 离线包 | `--color-plat-offline` | 亮翡翠 | **`#0F6B52`** |
| GPT-SoVITS | `--color-plat-gsv` | 亮紫罗兰 | **`#5A4A9E`** |
| IndexTTS | `--color-plat-index` | 亮天蓝 | **`#16699B`** |
| BreezeTTS | `--color-plat-breeze` | 亮琥珀 | **`#9A6A00`** |

### 2.6 圆角四档（替代 v1.0 的 lg/xl/2xl）

| Token | 值 | 适用 |
|---|---|---|
| `--radius-card` | **10px** | 卡片、表格容器、弹层面板 |
| `--radius-menu` | **8px** | 下拉 / 右键菜单容器 |
| `--radius-control` | **6px** | 按钮、输入框、侧栏项、拖拽区 |
| `--radius-chip` | **4px** | Badge、能力 chips、kbd、菜单项 |

> 圆形仅保留：头像、状态灯、步骤序号点。**其余元素禁止 `rounded-full`**（含进度条）。

### 2.7 阴影（双层，禁单层极淡）

| Token | 浅色值 | 用途 |
|---|---|---|
| `--shadow-card` | `0 1px 1px rgba(0,0,0,.04), 0 2px 6px rgba(0,0,0,.06)` | 卡片静止 |
| `--shadow-raised` | `0 1px 2px rgba(0,0,0,.05), 0 4px 12px rgba(0,0,0,.10)` | 卡片 hover |
| `--shadow-pop` | `0 2px 4px rgba(0,0,0,.08), 0 8px 24px rgba(0,0,0,.14)` | 弹层 / 菜单 / ⌘K / Tooltip |
| `--shadow-control` | `0 1px 1px rgba(0,0,0,.05), inset 0 1px 0 rgba(255,255,255,.75)` | 按钮、输入框 |
| `--shadow-inset-top` | `inset 0 1px 0 rgba(255,255,255,.9)` | 卡片顶部内高光 |

暗色主题：阴影不可见，改用「1px 亮边 + `inset 0 1px 0 rgba(255,255,255,.05)` + `rgba(0,0,0,.5)` 外阴影」，保底可用，不作主推。

### 2.8 字体与字号（去 Inter）

| Token | 值 |
|---|---|
| `--font-sans` | `"Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", system-ui, sans-serif` |
| `--font-display` | `"Segoe UI Variable Display", "Segoe UI", "Microsoft YaHei UI", sans-serif` |
| `--font-mono` | `"Cascadia Mono", Consolas, monospace` |

> 移除 Inter 优先：Inter 是网页产品字体，在 Windows 窗口内会强化套壳感；系统栈还能获得 ClearType 子像素对齐与 125%/150% 缩放下的正确字重。

| 语义 | 字号 / 行高 | 字重 |
|---|---|---|
| `--text-2xs` | 11 / 14 | 500（仅徽标、时间戳，不做正文） |
| `--text-xs` | 12 / 16 | 400 / 500 |
| `--text-sm` | 13 / 18 | 400 / 500 |
| `--text-base` | 14 / 20 | 400 / 500 |
| `--text-lg` | 16 / 22 | 600 |
| `--text-xl` | 18 / 24 | 600 |
| `--text-display` | **20 / 26** | 600（v1.0 为 24，收小以增密度） |
| `--text-hero` | 26 / 32 | 650 |

### 2.9 间距与动效

- 4pt 网格：页面容器 **24px**、区块间距 **24px**、卡片内距 **12–14px**、卡片网格 **12px**、行内 gap **8px**；
- 行高收紧：全局 `1.4`，标题 `1.25`；禁用 `leading-relaxed`；
- 动效：`--dur-fast 100ms` / `--dur-base 140ms` / `--dur-layer 160ms`，缓动统一 `cubic-bezier(.2,0,0,1)`；
- 禁用：位移浮起、缩放、`bounce/elastic`、除训练 spinner 外的一切循环动画。

---

## 3. 骨架层视觉重做（结构尺寸不变）

```
┌─────────────────────────────────────────────────────────────────┐
│ ① 标题栏 56px  #EBEBEB（实底）                                    │
├────────────┬────────────────────────────────┬───────────────────┤
│ ② 侧栏      │ ③ 主内容区                       │ ④ 检查器           │
│ 232↔64px   │ max-w-4xl 居中                   │ 300px             │
│ #F0F0F0    │ #F5F5F5                          │ #F0F0F0           │
├────────────┴────────────────────────────────┴───────────────────┤
│ ⑤ 状态栏 32px  #EBEBEB + 1px 上描边                                │
└─────────────────────────────────────────────────────────────────┘
```

### 3.1 标题栏 `AppTitleBar.vue`

| 项 | v1.0 | v1.1 |
|---|---|---|
| 背景 | `bg-background/80 backdrop-blur` | **`#EBEBEB` 不透明**，删除模糊 |
| 窗口按钮 | 裸图标 12–14px，无热区 | **28×20 方按钮**，圆角 4px，图标 12px `#525252` |
| 按钮 hover | 无 | `rgba(0,0,0,.06)` 底；关闭键 hover `#C42B1C` + 白图标 |
| 项目名 | `font-medium` 默认色 | 12px / **600** / `#1B1B1B` |
| 面包屑分隔 | `muted-foreground/40` | 11px `#8A8A8A` |
| ⌘K 入口 | 白卡 + 细描边 | h-28px，白底 + 1px `#C9C9C9` + `--shadow-control`，圆角 6px |
| kbd | `rounded` 细描边 | 4px 圆角 + `#F5F5F5` 底 + 1px 描边 |

拖拽区三段（header / 面包屑 / 弹性空白）保持不变，交互控件子元素不带 `data-tauri-drag-region`。

### 3.2 侧边栏 `AppSidebar.vue`

- 底 `#F0F0F0` + 右侧 1px `#DCDCDC`；折叠开关做 28×28 方按钮；
- 导航项 h-32px、圆角 6px、图标 16px：
  - **未选中**：透明底 / 文字 `#525252` / 图标 `#6E6E6E`
  - **hover**：`#E6E6E6` 实底 + 文字 `#1B1B1B`
  - **选中**：**白底 + 1px `#DCDCDC` + 左侧 3px 主色指示条 + 600 字重**（用"白块浮在灰底"替代半透明 accent）
- 底部迷你仪表：11px `#525252` + `tnum`；未安装状态灯用实色 `#C9C9C9`（替代 25% 透明度）

### 3.3 检查器 `AppInspector.vue`

- 底 `#F0F0F0`（去 `/60`），左侧 1px 描边，内距 12px，小节间距 16px；
- 小节标题：11px / 600 / `#525252` / `letter-spacing .04em` + 下方 1px 分隔线；
- 小节卡片：白底 + 10px 圆角 + 1px 描边 + `--shadow-card`，**不叠第三层卡片**。

### 3.4 状态栏 `AppStatusBar.vue`

- 底 `#EBEBEB` + 上 1px 描边；文本 11px `#525252`；
- 段间加 1px 竖分隔（`#CFCFCF`，高 12px）。

---

## 4. 原子组件统一态规范（L1 全量适用）

| 态 | 规范 |
|---|---|
| 静止 | 1px `#C9C9C9` 描边 + 白底 + `--shadow-control` |
| hover | 描边 `#B5B5B5` + 底 `#F5F5F5`（**不位移**），100ms |
| active | 底 `#EDEDED` + `translateY(1px)` + 去外阴影（"按下去"），60ms |
| focus-visible | 2px 主色实线（`outline-offset: 0`）+ 内 1px 白环，**不做发光扩散** |
| disabled | 底 `#F0F0F0` / 文字 `#9A9A9A` / 描边 `#E0E0E0` / `cursor: not-allowed`，**不用整块半透明** |
| 选中 | `#FFFFFF` 或 `#E7F2EE` 底 + 主色描边 + 600 字重 |

### 4.1 各原子规格

- **Button**：高 32 / sm 28 / lg 36；`px 12 / 10 / 16`；圆角 6px；主按钮 `#0F6B52` 实色 + 1px 深描边 + 顶部内高光；`active:scale-[0.98]` → `translateY(1px)`；ghost 必补 hover 灰底；
- **Badge**：**全部 1px 同色描边**（替代 `border-transparent`），高 20px，圆角 4px，11px / 500，`px 6px`；底色由 15% 降至 9%：
  - success `#E7F2EE` / 描边 `#B9D9CD` / 文字 `#0F6B52`
  - warning `#FBF0DC` / `#E3C58A` / `#8A5A00`
  - destructive `#FBEAE8` / `#E9B7B1` / `#B42318`
  - secondary `#F0F0F0` / `#DCDCDC` / `#525252`
- **Card**：圆角 10px + 1px `#DCDCDC` + 白底 + `--shadow-card` + 顶部内高光；
- **Input**：h-32px 白底 1px `#C9C9C9` 圆角 6px + `inset 0 1px 2px rgba(0,0,0,.04)`；placeholder `#8A8A8A`；
- **Progress**：轨道 6px `#E6E6E6` + 内阴影，**3px 圆角**；填充加 `inset 0 1px 0 rgba(255,255,255,.35)`；
- **Tooltip**：白底 + 1px `#C9C9C9` + 6px 圆角 + `--shadow-pop` + 11px `#1B1B1B` + `padding 4px 8px`；**无位移动画**，仅 100ms 透明度；
- **Skeleton**：`#EDEDED` 底 + 4px 圆角 + 透明度脉冲（不做扫光）。

---

## 5. 页面级视觉规格（模块与信息层级不变）

### 5.1 首页 `HomeView.vue` + `PlatformCard.vue`

- 容器：`max-w-4xl` 保留，内距 32→**24px**，区块间距 40→**24px**；
- H1：`--text-display` 20/26 / 600 / `#1B1B1B`；副标题 12px `#525252`；
- 平台卡网格 `gap 12px`；
- **PlatformCard 重做**：
  - 10px 圆角 + 1px `#DCDCDC` + 白底 + `--shadow-card` + 顶部内高光；
  - 顶部 4px 平台色条保留（用 §2.5 降饱和色）；
  - 内距 **14px**，内部 gap 10px；
  - 图标：**36px 方形 / 6px 圆角 / 白底 + 1px 描边**，内嵌平台色 18px 线性图标（替代 40px 灰底方块）；
  - 标题 15px / 600，`推荐` 徽标行内联；
  - tagline 12/16 `#525252`；能力 chips 按 Badge 规格；
  - hover：描边 `#C4C4C4` + 阴影升至 `--shadow-raised`，**删除 `-translate-y-0.5`**；
  - 选中：主色 1px 描边 + 顶条 100% 不透明；
  - **显存行按 §7.1 重写**；
- 最近素材卡：宽 224px 保留，内距 12px，10px 圆角 + 1px 描边，hover 只改描边；
- 我的音色：`auto-fill minmax(220px)` 保留，`gap 12px`。

### 5.2 向导页 `WizardView.vue`

- 吸顶 header：**白底不透明** + 1px 下描边（删 `bg-background/80 backdrop-blur`），内距 `12px 24px`；
- 步骤条三态：
  - 未来：「白底 + 1px `#CFCFCF` + `#6E6E6E` 数字」（不用灰块）
  - 当前：「主色实心 + 2px `rgba(15,107,82,.16)` 外环」
  - 完成：「主色实心 + 对勾」
  - 连接线 1px，已完成段主色、未完成段 `#DCDCDC`
  - 当前步骤名 12px / 600 / `#1B1B1B`，其余 12px `#6E6E6E`
- 拖拽区：1.5px 虚线 `#CFCFCF` + 10px 圆角 + 白底 + 顶部内高光；hover 描边 `#B8B8B8`；拖拽中主色描边 + 6% 主色底；中心图标 **44px 方形 / 8px 圆角 / 1px 描边**；
- 已选文件行：h-40px 白底 1px 描边 10px 圆角；
- 吸底 footer：**白底不透明** + 1px 上描边，`padding 10px 24px`；
- 步骤切换：仅 140ms 透明度（**删 `translateY(±4px)`**）。

### 5.3 训练监控页 `TrainingView.vue`

- 阶段卡：10px 圆角 / 内距 12px / 卡间距 12px / 双层阴影；标题 13px / 600；ETA 11px `#525252` `tnum`；
- 进度条按 §4.1；运行中 spinner 用主色；
- 「安全停止并保存」保持 destructive 实色 `#B42318`，不做全宽软红；
- 右栏：loss 卡白底 1px 描边，折线主色 1.5px，基线 `#EDEDED`；试听行 h-32 白底描边，hover `#F5F5F5`。

### 5.4 素材库 `MaterialsView.vue` / 音色库 `VoicesView.vue`

- 表格容器：10px 圆角 + 白底 + 1px `#DCDCDC` + 双层阴影；
- 表头：h-32px / 底 `#F5F5F5` / 11px / 600 / `#525252` / 下 1px `#DCDCDC`；
- 行：h-**36px 保留**（v1.0 规定）、分隔 1px `#EAEAEA`、hover 实底 `#F7F7F7`（删 `accent/50`）；
- 删除图标默认 `#9A9A9A`，**行 hover 才显示**（桌面表格惯例）；
- 工具栏：搜索 h-32，筛选 chips 同 Badge；
- 空状态：图标容器 44px **方形 / 8px 圆角**，文案 13px `#525252`，主按钮 32px；
- 音色卡墙 `minmax(220px)` 保留，`gap 12px`；新建卡虚线 1.5px `#CFCFCF` + 10px 圆角，hover 虚线转主色 + 8% 主色底；
- `VoiceAssetCard`：去 `-translate-y-0.5`；头像改**白底 + 1px 平台色描边 + 平台色文字**；试听按钮 28×28 / 6px 圆角（非圆形）；声波柱用平台色 60%。

### 5.5 ⌘K 命令面板 `CommandPalette.vue`

- 遮罩 `rgba(0,0,0,.35)`，**删 `backdrop-blur`**；
- 面板：8px 圆角 + 1px `#CFCFCF` + 白底 + `--shadow-pop`；出现仅 140ms 淡入 + 2px 下移（不缩放）；
- 搜索区 h-36px / 16px 图标 / 1px 下描边；`kbd` 4px 圆角描边；
- 命令项 h-30px / 4px 圆角 / hover `#EDEDED` 实底 / 右侧快捷键 11px `#8A8A8A`；
- 分组标题 10px / 600 / `#8A8A8A` / `letter-spacing .05em`；列表最大高 320px。

### 5.6 设置页 `SettingsView.vue`

- 引擎行：10px 圆角 + 1px 描边 + 白底，行高 48px；
- 显存文案按 §7.1 改"建议"；
- 主题分段控件：1px 描边容器（6px 圆角）+ 白底选中块 + `--shadow-control`（替代半透明 accent 选中）。

---

## 6. Windows 原生控件规范（新增，解决"细线网页控件"）

### 6.1 滚动条

- 宽度 **12px**（v1.0 为 6px）；轨道 `#F0F0F0` + 左侧 1px `#E4E4E4`；
- 滑块 `#C8C8C8` + 1px `#B8B8B8` 描边 + 6px 圆角 + 最小长 32px + 两端 2px 内缩；
- hover `#B0B0B0`、active `#9A9A9A`；
- 禁止 `scrollbar-width: thin` 与 overlay 式隐藏滚动条。

### 6.2 下拉菜单 / 选择器（`dropdown-menu`、`select`）

- 容器：白底 / 8px 圆角 / 1px `#CFCFCF` / `--shadow-pop` / 内距 4px；
- 菜单项：高 **28px** / 4px 圆角 / 左图标 16px `#6E6E6E`；
- hover `#EDEDED`；选中 `#E2EFEA` + 主色文字；危险项 `#B42318`；
- 右侧快捷键 11px `#8A8A8A` 右对齐；分组间 1px `#E8E8E8` + 8px 间距；
- 出现 120ms 淡入 + 2px 位移。

### 6.3 右键上下文菜单（同 §6.2 规格，另加）

- `contextmenu` 定位，边界自动翻转（越界向上/向左）；
- 打开 0 位移 + 90ms 淡入；关闭 60ms 淡出；
- 首项距容器边 4px；图标列固定 20px 保证文字对齐；
- 禁用项 `#9A9A9A` 无 hover 底；多选态用左侧 20px 勾位列，不用背景色区分。

### 6.4 焦点与键盘

- 焦点环：2px 主色实线 + 内 1px 白环（Windows 焦点框式），**禁止 `outline-offset: 2px` 漂浮环**；
- 菜单内方向键逐项移动，`Esc` 关闭并归还焦点。

---

## 7. 唯一功能文案变更：显存"需求 → 建议"

### 7.1 语义与文案对照

| 位置 | v1.0 现状 | **v1.1 改为** |
|---|---|---|
| `stores/app.ts` `PlatformMeta.requiresVram` | 语义"必须满足" | 语义"**建议值**"，建议改名 `recommendVram`（引用点仅 3 处：store 自身、`PlatformCard`、`SettingsView`） |
| `PlatformCard` 状态行 | 「需 6GB 显存」/「需 6GB 显存（不足）」+ **整卡 `opacity-50 saturate-50`** | 「**建议 6GB 显存**」；低于建议值时追加「· 可运行，较慢」；**不置灰、不禁用、不拦截** |
| `PlatformCard` Tooltip | 「显存满足（需 X / 你有 Y）」/「需要 XGB，当前 YGB」 | 「建议 XGB 以获得流畅体验 · 当前 YGB」 |
| `SettingsView` 引擎行 | 「需 XGB 显存」 | 「**建议 XGB 显存**」 |
| v1.0 §4.1 旧规则 | "不满足显灰 + tooltip" | **废止**本条，改为"建议值提示，不限制选择" |

### 7.2 视觉表达（降级为最低信息层级）

- 前置图标由 `success/warning` 状态点改为中性 **`Info` 图标 12px**；
- 常规态：11px `#6E6E6E`；
- 低于建议值时：仅该行文字转 `#8A5A00` 并追加「· 可运行，较慢」，**卡片主体、箭头、点击行为完全不变**；
- 原则：显存是**性能建议**，不是准入门槛。任何平台在任何显存下都可点击进入。

---

## 8. 逐文件修改清单（v1.0 → v1.1）

| # | 文件 | 修改点 |
|---|---|---|
| 1 | `src/styles/tokens.css` | ① 四层灰阶底座（新增 window / sidebar）；② 描边三档；③ 文本三级 0.20/0.42/0.52；④ 主色与平台色降饱和压明度；⑤ 圆角 10/8/6/4；⑥ 双层阴影 + 顶部内高光；⑦ 字体改 Segoe UI 系统栈、去 Inter；⑧ 字号阶梯收小、行高 1.4；⑨ 滚动条 12px 原生样式；⑩ 动效 100–160ms + Fluent 缓动 |
| 2 | `src/components/ui/Button.vue` | 高度 32/28/36；圆角 6px；实色主按钮 + 1px 深描边 + 内高光；`active:scale` → `translateY(1px)`；ghost 补 hover 底 |
| 3 | `src/components/ui/Badge.vue` | `border-transparent` → **全部 1px 同色描边**；圆角 4px；统一 20px 高；底色 15%→9% |
| 4 | `src/components/ui/Card.vue` | `rounded-xl` → 10px；补顶部内高光；阴影换双层 |
| 5 | `src/components/ui/Input.vue` | h-9 → 32px；透明底 → 白底 + 1px 描边；补内阴影；focus 改 2px 实线环 |
| 6 | `src/components/ui/Progress.vue` | `rounded-full` → 3px；轨道加内阴影；填充加顶部高光 |
| 7 | `src/components/ui/Tooltip.vue` | 白底 + 1px 描边 + 6px 圆角 + 双层阴影 + 11px 深色字；去位移 |
| 8 | `src/components/ui/Skeleton.vue` | 圆角 6→4px；底 `#EDEDED` |
| 9 | `src/components/layout/AppTitleBar.vue` | 去 `/80` 与 `backdrop-blur`，底 `#EBEBEB`；Traffic 灯改 28×20 方按钮组 + hover 底 + 关闭红底；⌘K 入口白底描边 |
| 10 | `src/components/layout/AppSidebar.vue` | 底 `#F0F0F0`；导航项圆角 6px；选中态改白底 + 1px 描边 + 3px 左指示条 + 600；hover 实底；未安装灯改实色 `#C9C9C9` |
| 11 | `src/components/layout/AppInspector.vue` | 去 `/60` 半透明，底 `#F0F0F0`；内距 12px；小节标题 + 分隔线规格 |
| 12 | `src/components/layout/AppStatusBar.vue` | 底 `#EBEBEB` + 上描边；段间 1px 竖分隔；11px `#525252` |
| 13 | `src/components/business/PlatformCard.vue` | 图标底改 36px 方白描边；内距 14px；hover 去位移；选中主色描边；**显存文案与置灰逻辑按 §7 重写**；箭头 hover 不位移 |
| 14 | `src/components/business/VoiceAssetCard.vue` | 去 `-translate-y-0.5`；头像改白底 + 平台色描边；试听按钮 28×28 / 6px 圆角；声波柱平台色 60% |
| 15 | `src/components/business/CommandPalette.vue` | 去 `backdrop-blur`，遮罩 `.35`；面板 8px 圆角；项高 30px / 4px 圆角；分组标题 10px/600 |
| 16 | `src/views/HomeView.vue` | 内距 32→24、区块间距 40→24；H1 用 20px `--text-display`；卡片网格 gap 12；素材卡圆角/描边统一 |
| 17 | `src/views/MaterialsView.vue` | 表头底色 + 11px/600；行 hover 实底 `#F7F7F7`；行分隔加深；删除键 hover 才显示；空状态图标改方形 |
| 18 | `src/views/VoicesView.vue` | 新建卡虚线 1.5px、10px 圆角、hover 主色 |
| 19 | `src/views/WizardView.vue` | header/footer 改不透明白底；步骤条三态重做；拖拽区虚线 + 方形图标；切换动效去位移 |
| 20 | `src/views/TrainingView.vue` | 阶段卡 10px / 内距 12 / 间距 12；进度条按 §4.1；右栏卡片描边化 |
| 21 | `src/views/SettingsView.vue` | 引擎行 1px 描边 + 10px 圆角；显存改"建议"；主题分段控件改描边容器 + 白底选中块 |
| 22 | 后续新增 `dropdown-menu` / `context-menu` | 严格按 §6.2 / §6.3 实现，禁止默认网页细线样式 |

---

## 9. 验收清单（v1.1 DoD，叠加于 v1.0 §8 之上）

**v1.0 全部条目继续有效**（语义色唯一、z-index 八档、依赖方向、键盘可达、虚拟滚帧预算、平台色出处、Breeze 非商用徽标），新增：

- [ ] 圆角仅出现 10 / 8 / 6 / 4 四档；非圆形元素无 `rounded-full`
- [ ] 浅色下每张卡片同时具备：1px 描边 + 双层阴影 + 与容器有亮度差
- [ ] 全仓无 `hover:-translate`、`active:scale`、`bounce/elastic`
- [ ] 全仓无 `backdrop-blur` 与 `bg-*/80` 大面板（弹层遮罩允许纯色半透明）
- [ ] 滚动条 12px，滑块带 1px 描边
- [ ] 下拉 / 右键菜单：28px 条目、8px 容器圆角、双层阴影
- [ ] 正文对比度 ≥7:1、主文本 ≥13:1、弱灰文字面积 ≤15%
- [ ] **全部显存文案为"建议"；无任何平台因显存低而置灰、禁用或拦截**
- [ ] 字体首选 `Segoe UI`，无 Inter 优先
- [ ] 容器内距 24px、卡片内距 12–14px、区块间距 24px