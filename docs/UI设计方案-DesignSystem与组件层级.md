# MultiTTS-Studio UI 设计方案 · Design System 与组件层级

> 版本：v1.0 · 日期：2026-11-04
> 依据：《三平台适配架构设计》《离线语音包制作指导》
> 设计基调：**Tailwind CSS 4 + shadcn-vue（Radix Vue 无头组件）+ 大厂设计语言**
> 风格对标：**Linear（信息密度与暗色质感）+ Vercel（克制与留白）+ Raycast（命令面板）**

---

## 0. 为什么不是"默认 Tauri"

Tauri 只是壳（WebView + Rust），**没有也不规定 UI**——难看的从来是未设计的原生 HTML。本方案确立：

| 决策 | 选择 | 理由 |
|---|---|---|
| 样式引擎 | **Tailwind CSS 4**（CSS-first 配置，零 tailwind.config） | 原子类 + Design Token 变量驱动；v4 引擎速度与 Vite 深度集成 |
| 组件体系 | **shadcn-vue**（reka-ui/Radix Vue 无头内核） | 组件代码**进仓库可改**（非黑盒依赖）；无障碍/键盘/弹层行为全内置 |
| 图标 | **lucide-vue-next**（shadcn 同源） | 线性风格统一，按需 tree-shake |
| 字体 | Inter（拉丁）+ 系统栈（中文回退 PingFang/微软雅黑） | 现代无衬线，数字表格用 `tabular-nums` |
| 动效 | Tailwind 内置 + `@vueuse/motion`（关键场景） | 克制原则：150-200ms、ease-out、仅反馈不炫技 |
| 主题 | **暗色优先 + 亮色跟随系统**（`next-themes` 等价方案） | 目标用户长时间盯训练进度，暗色是刚需 |

**设计语言三支柱**（贯穿所有页面）：
1. **克制**：8pt 间距网格、灰阶层级不超过 6 档、一个页面一个主色调强调色；
2. **密度**：Linear 式紧凑列表（32-36px 行高）承载音色/素材资产；
3. **反馈**：每个异步操作都有 skeleton → spinner → 成功 toast 的完整生命周期。

---

## 1. Design Tokens（Tailwind 4 CSS 变量层）

`src/styles/tokens.css` —— shadcn 语义色 + 品牌色双轨制：

```css
@import "tailwindcss";

@theme {
  /* ── 语义色（shadcn 惯例，组件只引用语义不引用原色）── */
  --color-background: oklch(0.145 0 0);
  --color-foreground: oklch(0.985 0 0);
  --color-card: oklch(0.185 0 0);
  --color-card-foreground: oklch(0.985 0 0);
  --color-muted: oklch(0.268 0 0);
  --color-muted-foreground: oklch(0.709 0 0);
  --color-border: oklch(1 0 0 / 12%);
  --color-input: oklch(1 0 0 / 15%);
  --color-ring: oklch(0.696 0.17 162.48);        /* 聚焦环 = 主色 */
  --color-primary: oklch(0.696 0.17 162.48);     /* 主色：翡翠绿（声音/声波意象） */
  --color-primary-foreground: oklch(0.985 0 0);
  --color-destructive: oklch(0.577 0.245 27.325);
  --color-accent: oklch(0.274 0 0);              /* 悬停底 */
  --color-accent-foreground: oklch(0.985 0 0);

  /* ── 平台专属色（徽标/卡片顶部条/进度条）── */
  --color-plat-offline: oklch(0.696 0.17 162.48);  /* 离线包线·翡翠 */
  --color-plat-gsv: oklch(0.702 0.183 293.541);    /* GSV·紫罗兰 */
  --color-plat-index: oklch(0.746 0.16 232.661);   /* IndexTTS·天蓝 */
  --color-plat-breeze: oklch(0.795 0.184 86.047);  /* Breeze·琥珀(非商用警示同族) */

  /* ── 状态色 ── */
  --color-success: oklch(0.765 0.177 163.223);
  --color-warning: oklch(0.828 0.189 84.429);
  --color-danger:  oklch(0.577 0.245 27.325);

  /* ── 圆角/阴影语言 ── */
  --radius-lg: 0.5rem;   --radius-xl: 0.75rem;   --radius-2xl: 1rem;
  --shadow-card: 0 1px 2px rgb(0 0 0 / .3), 0 8px 24px rgb(0 0 0 / .25);
  --shadow-pop:  0 4px 12px rgb(0 0 0 / .4), 0 16px 48px rgb(0 0 0 / .35);

  /* ── 字号阶梯（紧凑型桌面应用）── */
  --text-2xs: 0.6875rem; --text-xs: 0.75rem; --text-sm: 0.8125rem;
  --text-base: 0.875rem; --text-lg: 1rem; --text-xl: 1.125rem;
  --text-display: 1.5rem; --text-hero: 2rem;
}
```

**规则**：组件代码只允许出现 `bg-background`、`text-muted-foreground`、`border-border` 等语义类；换主题/换品牌色只动此文件。

---

## 2. 应用骨架：三栏布局（App Shell）

对标 Linear 桌面端的经典三栏，Tauri 窗口无边框定制：

```
┌─────────────────────────────────────────────────────────────────┐
│ ① 标题栏 56px：Traffic-light 灯 + 面包屑 · 平台徽标 · ⌘K · ⚙    │ ← 自绘（拖拽区 data-tauri-drag-region）
├────────────┬────────────────────────────────┬───────────────────┤
│ ② 侧边栏    │                                │ ④ 右侧检查器        │
│ 232px      │ ③ 主内容区（路由出口）           │ 300px（可折叠）     │
│ 可折叠→64px │  max-w-4xl 居中                 │ 上下文面板          │
│            │                                │                   │
│ 工作台      │  Home / 向导 / 资产库 / 设置      │ · 素材详情          │
│ 🏠 首页     │                                │ · 音色参数          │
│ 📦 离线包   │                                │ · 训练监控          │
│ 🎯 GSV     │                                │ · 合规信息          │
│ ⚡ Index    │                                │                   │
│ 🎨 Breeze  │                                │                   │
│ ──────     │                                │                   │
│ 🗂 素材库   │                                │                   │
│ 🎭 音色库   │                                │                   │
│ ⚙ 设置     │                                │                   │
│ ──────     │                                │                   │
│ 📶 平台状态 │ ← GPU/显存/磁盘迷你仪表          │                   │
├────────────┴────────────────────────────────┴───────────────────┤
│ ⑤ 状态栏 32px：项目名 · 平台徽标 · 训练中(spinner+ETA) · 许可证提示 │
└─────────────────────────────────────────────────────────────────┘
```

**层级编号即 z-index 分层规范**（见 §3）。

### 关键骨架组件

- `AppTitleBar.vue` —— 无边框窗标题栏（WSYSTEM 拖拽 + 最小化/最大化/关闭自绘按钮）
- `AppSidebar.vue` —— 导航（折叠态只显示图标 + tooltip）
- `AppInspector.vue` —— 右栏（`v-if` 按路由元信息挂载，向导页隐藏）
- `AppStatusBar.vue` —— 常驻训练状态与许可证链提示（Breeze 项目显示琥珀色 `仅研究用途`）

---

## 3. 组件层级体系（Z-Index 与组合关系）

```
z-0    页面底（背景、网格纹理）
z-10   内容层（卡片、表格、表单）
z-20   吸顶元素（表头 sticky、向导步骤条）
z-30   侧边栏/检查器（固定列）
z-40   下拉/Popover/Select 菜单（Radix Portal）
z-50   模态 Dialog / Drawer（含遮罩 backdrop-blur）
z-60   Toast 通知（sonner-vue，右下角堆叠）
z-70   Command Palette ⌘K（全局命令面板）
z-80   Tooltip（最高层，永不遮挡交互）
```

**硬规则**：一律使用 `z-{层级}` 语义常量（`tokens.css` 里 `--z-content:10` 映射 Tailwind 任意值 `z-(--z-content)`），**禁止裸写 `z-[999]`**。

### 组件分层架构（src/components 目录即层级）

```
src/components/
├── ui/                    ← L1 原子层（shadcn-vue 生成，全局通用）
│   ├── button/  dialog/  dropdown-menu/  select/  input/  label/
│   ├── table/   tabs/    tooltip/        toast/   badge/  progress/
│   ├── skeleton/ card/   separator/      switch/  slider/
│   ├── form/    (国际化表单校验 vee-validate + zod)
│   └── command-dialog/   （⌘K 面板壳）
│
├── layout/                ← L2 骨架层（§2 的 App* 组件）
│
├── business/              ← L3 业务组件（跨页面复用，仅含业务语义）
│   ├── PlatformCard.vue        四平台入口卡（顶部彩条 + 能力标签 + 状态灯）
│   ├── VoiceAssetCard.vue      音色资产卡（头像/名称/平台徽标/试听按钮）
│   ├── MaterialTable.vue       素材表格（虚拟滚动 + 体检状态列）
│   ├── TrainingMonitor.vue     训练进度（loss 迷你图 + 阶段步骤条）
│   ├── WaveformPlayer.vue      波形播放器（Canvas + 区域选择）
│   ├── QualityReport.vue       素材体检报告（红黄绿灯 + 人话建议）
│   ├── SpeakerForm.vue         音色命名/头像表单
│   ├── SwitchPlatformDialog.vue 平台切换三选一弹窗（封存/翻录/放弃）
│   ├── LicenseBadge.vue        licenseChain 合规徽章
│   └── DeployGuide.vue         手机导入三步图示
│
└── icons/                 ← lucide 图标重导出 + 自绘 SVG（声波 logo 等）
```

**依赖方向铁律**：`L3 → L2/L1`、`L2 → L1`，**L1 永不 import 业务**；违反者 CI lint 拦截（`eslint-plugin-boundaries`）。

---

## 4. 核心页面设计规格

### 4.1 首页（平台选择）

```
┌──────────────────────────────────────────────────┐
│  欢迎回来。今天想做什么？                            │
│                                                  │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌─────┐ │
│  │▂▂▂▂▂▂▂▂▂ │ │▂▂▂▂▂▂▂▂▂ │ │▂▂▂▂▂▂▂▂▂ │ │     │ │
│  │ 翡翠顶条  │ │ 紫色顶条  │ │ 蓝色顶条  │ │琥珀 │ │
│  │ 📦 离线包 │ │ 🎯 GSV   │ │ ⚡ Index  │ │🎨   │ │
│  │          │ │          │ │          │ │     │ │
│  │ 做一个手机│ │ 追求最像  │ │ 五语种即 │ │文字 │ │
│  │ 离线语音包│ │ 的中文音色│ │ 听即用    │ │造声 │ │
│  │ 断网可用  │ │ 需训练等待│ │ 零等待    │ │⚠非商│ │
│  │ [推荐]   │ │          │ │          │ │     │ │
│  └──────────┘ └──────────┘ └──────────┘ └─────┘ │
│                                                  │
│  🗂 最近素材 (3)   🎭 我的音色 (2)                 │
│  …最近项目横滚动条…                                │
└──────────────────────────────────────────────────┘
```

- 平台卡 = `PlatformCard`：顶部 4px 平台色条 + 图标 + 一句人话 + 能力 chips + GPU 状态灯（不满足显灰 + "需要 8GB 显存" tooltip，**不渲染禁用按钮**）；
- `离线包` 卡带 `推荐` 徽标（主色）。

### 4.2 向导页（四平台共用壳，适配器驱动）

```
┌──────────────────────────────────────────────────┐
│ ← 返回   📦 离线语音包 · 素材上传                   │
│ ●━━━━━●━━━━━○━━━━━○━━━━━○   Step 2/5 试听验收     │ ← z-20 吸顶步骤条
├──────────────────────────────────────────────────┤
│                                                  │
│   （向导步骤内容，由 adapter.wizardSteps 元数据渲染） │
│                                                  │
├──────────────────────────────────────────────────┤
│ [← 上一步]                    [继续 →]  (主按钮)   │ ← 吸底操作栏
└──────────────────────────────────────────────────┘
```

- 步骤条/操作栏全局固定，**步骤内容区滚动**（避免长表单把按钮顶出屏）；
- 主按钮唯一（`bg-primary`），次按钮 `variant="outline"`，危险操作 `variant="destructive"`；
- 每步切换 150ms 淡入位移（`translate-y-1 → 0`）。

### 4.3 训练监控页（右栏联动）

```
主内容：阶段卡片列（清洗→训练→导出→打包，各自 Progress + ETA）
右栏 Inspector：
  ┌ 📈 loss 迷你折线（ECharts 暗色主题）
  ┌ ⏱ 训练试听时间轴（e5 ▶ | e10 ▶ | e15 ▶ 最新）
  ┌ [安全停止并保存]
```

### 4.4 素材库 / 音色库（数据密集页）

- `Table` 虚拟滚动（`@tanstack/vue-virtual`）：行高 36px、斑马纹禁用（用 hover accent）、状态列用 `Badge` 变体（`success/warning/destructive`）；
- 工具栏：搜索 `⌘F`、筛选 chips、批量操作 dropdown；
- 音色卡墙：`grid grid-cols-[repeat(auto-fill,minmax(220px,1fr))]`。

### 4.5 ⌘K 命令面板（Raycast 式）

- `CommandDialog` 全局挂载：跳转页面 / 切换平台 / 新建项目 / 快速试听任意音色；
- 训练进行中时面板顶部钉一条「查看训练进度 →」。

---

## 5. 交互与动效规范

| 场景 | 规范 |
|---|---|
| 加载 | 列表 skeleton（脉冲）、按钮内 spinner、**禁止全屏白屏 loading** |
| 空状态 | 插图 + 一句话 + 主行动按钮（"还没有素材 → 上传素材"） |
| 破坏操作 | Dialog 二次确认，红色 destructive 按钮 + 影响清单（列出将删除的资产数） |
| 长任务 | 进度条 + ETA + 完成系统通知（tauri-plugin-notification）+ 状态栏常驻 |
| 失败 | Toast(error) + 卡片内"重试/查看人话原因"展开区 |
| 键盘 | ⌘K 面板 / ⌘F 搜索 / Esc 关层 / Tab 焦点环 `ring`（无障碍不可关） |
| 动效时长 | 微交互 150ms / 页面切换 200ms / 弹层进出 180ms，全部 `ease-out` |
| 平台切换 | 徽标色过渡 + 全局 capability 提示条淡入 |

---

## 6. 与 Tauri 的集成要点

1. **无边框窗**：`decorations: false` + `AppTitleBar` 自绘；Windows 上注意 `data-tauri-drag-region` 覆盖交互控件时的事件穿透（子元素移除该属性）；
2. **暗色标题栏**：`window.setTheme('dark')` 跟随应用主题，避免亮色系统下标题栏突兀；
3. **系统字体回退**：中文 `PingFang SC / Microsoft YaHei` 写入 token 层；
4. **滚动条**：全局自定义 `::-webkit-scrollbar`（6px、半透明、hover 加深），暗色下禁用默认亮条；
5. **性能**：波形 Canvas 用 `devicePixelRatio` 适配；虚拟列表保证万级素材不卡；
6. **i18n**：文案层 vue-i18n，当前全部中文优先，组件不硬编码字符串。

---

## 7. 落地依赖清单（package.json 摘要）

```
devDependencies: tailwindcss@^4  @tailwindcss/vite@^4  clsx  tailwind-merge  class-variance-authority
dependencies:
  vue@^3.5  vue-router  pinia  vue-i18n
  reka-ui（Radix Vue 新名）  shadcn-vue（CLI 生成组件进仓库）
  lucide-vue-next  @vueuse/core  @vueuse/motion
  sonner-vue（toast）  @tanstack/vue-virtual
  echarts + vue-echarts（训练曲线，按需引入折线模块）
  vee-validate + zod（表单）
```

`vite.config.ts`：`@tailwindcss/vite` 插件一行接入；`src/styles/tokens.css` 作为唯一主题源。

---

## 8. 验收清单（UI 侧 DoD）

- [ ] 亮/暗双主题切换，全组件仅语义色（无裸色值残留，lint 扫描）
- [ ] z-index 只出现 §3 的 8 档语义常量
- [ ] L1/L2/L3 依赖方向通过 boundaries lint
- [ ] 键盘可完成：新建项目→上传→走完五步向导（Tab/Enter/Space 全程）
- [ ] 万级素材行虚拟滚动 ≤ 16ms 帧预算
- [ ] 四平台卡/徽标/进度条颜色严格取自 `--color-plat-*`
- [ ] Breeze 相关页面/产物均带非商用琥珀徽标（合规走查）
