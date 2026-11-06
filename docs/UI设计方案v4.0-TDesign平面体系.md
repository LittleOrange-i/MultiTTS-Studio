# MultiTTS-Studio UI 视觉规范 · v4.0（TDesign 平面体系）

> 版本：v4.0（含 v4.1 修订）· 整理日期：2026-11-06
> 性质：**当前唯一生效的视觉规范**。由 `src/src/styles/tokens.css` 的实际实现反向整理而成。
> 上游关系：v1.0（DesignSystem 与组件层级）的**结构与功能规格**继续有效；
> v2.0（Soft Flat 质感）的**质感层已被本版整体废弃** —— 详见 §6「与 v2.0 的关系」。

---

## 0. 为什么必须有这份文档

`tokens.css` 中已有 8 处注释自称「v4.0 · TDesign 对齐」，但 `docs/` 目录此前的版本链只到 **v2.0 · Soft Flat**，
两者在背景、阴影、圆角三个维度上**完全互斥**：

| 维度 | v2.0（文档现存） | v4.0（代码实际） |
|---|---|---|
| 背景 | 三层材质（底色 + 品牌 wash + 细噪点） | **纯平面**，无任何纹理 |
| 卡片阴影 | 彩色双层环境阴影 + 内高光 | **无阴影**，仅 1px 描边 |
| 圆角 | 10 / 8 / 6 / 4 | **2 / 3 / 6 / 6**（TDesign 刻度） |
| 面板内高光 | 必须同时存在（"内高光 + 描边 = 实体面板"） | **取消**（`--shadow-inset-top: none`） |

没有本文档时，任何按 `docs/` 施工的人都会**把彩色阴影和三层背景加回来**，造成已定视觉被反复推翻。
本文档的作用就是关闭这个歧义：**以本文档为准，v2.0 的质感层不再适用。**

---

## 1. 设计原则（TDesign 的核心）

> **视觉层级主要依赖「背景色 + 1px 描边 + 留白」，阴影集中用于浮层，不铺满所有卡片。**

三条推论，实施时必须遵守：

1. **不靠阴影造层次** —— 卡片静止态 `box-shadow: none`。浮起感由描边与底色差承担。
2. **不使用装饰性纹理** —— 无网格、无噪点、无光斑、无渐变网。纹理被视为"廉价感"来源。
3. **克制动效** —— 不做逐项 stagger 入场；只做「透明度 + 位移」的属性动画（合成层友好）。

---

## 2. 表面层级（Surface）

| 令牌 | 浅色值 | 用途 |
|---|---|---|
| `--color-window` | `#f3f3f3` | 标题栏 / 状态栏 |
| `--color-sidebar` | `#ffffff` | **导航容器面**：侧栏 / 检查器 |
| `--color-surface-secondary` | `#f3f3f3` | **次级容器面**：同一容器内的分区（弹窗底栏、检查器内嵌卡片） |
| `--color-background` | `#f3f3f3` | 主内容区页面底 |
| `--color-card` | `#ffffff` | 卡片 / 表格 / 面板 / 弹层 |

**规则**：白色只用于"容器面"（导航容器、内容容器），页面底为灰 `#f3f3f3`。
层级 = 明度差 + 1px 描边 + 留白，**不叠加阴影**。

> ⚠️ **v4.4 修正（此前的规定有误，勿回改）**：本文档早期版本写「页面底与骨架同为 `#f3f3f3`」，
> 导致侧栏与主内容区之间**只剩一条 1px 描边可辨** —— 实测截图里两者糊成一片，
> 正是"层级平、缺结构"的观感来源。
> 现按 TDesign 令牌语义取值：**导航是容器（container 白）、页面是底（page 灰）**，
> 二者形成一层真实的明度差。
>
> 同时把「次级容器」语义单列为 `--color-surface-secondary`，**不再与导航面共用一个令牌** ——
> 两者一旦共址，改导航配色就会误伤弹窗底栏。
> 暗色下同样遵循"容器抬起"：`--color-sidebar: #232323` 比 `--color-background: #1c1c1c` 更亮
> （此前侧栏 `#181818` 比页面底更暗，**方向与浅色相反**，属缺陷）。
>
> 副作用处理：滚动条轨道由 `--color-sidebar` 改为 `transparent` ——
> 侧栏变白后轨道若继续跟随侧栏色，会在白侧栏里拉出一条灰带。

> `tauri.conf.json` 的 `backgroundColor` 必须与 `--color-background` 一致（当前均为 `#f3f3f3`），
> 否则原生窗口首帧会闪出另一个灰度。

---

## 3. 描边与文本

| 令牌 | 浅色值 | 对应 TDesign |
|---|---|---|
| `--color-border` | `#e7e7e7` | border-level-1（卡片/容器分隔） |
| `--color-border-strong` | `#dcdcdc` | border-level-2（控件描边） |
| `--color-border-subtle` | `#f0f0f0` | 表格行分隔 |
| `--color-border-hover` | `= --color-primary` | hover 时描边转品牌色 |

| 令牌 | 浅色值 | 用途 |
|---|---|---|
| `--color-foreground` | `#1b1b1b` | 主文本（对比度 ≥13:1） |
| `--color-muted-foreground` | `#525252` | 次文本（≥7:1） |
| `--color-faint-foreground` | `#6e6e6e` | 占位/辅助（≥5:1） |

**交互反馈靠描边变色**，不靠位移：`hover:border-primary`。
全库禁止 `hover:translate-*` / `hover:-translate-*` / `active:scale-*`。

---

## 4. 圆角（TDesign 刻度）

```
--radius-chip:    2px   ← 徽标 / chips
--radius-control: 3px   ← 按钮 / 输入框 / 菜单项 / 分段控件
--radius-menu:    6px   ← 下拉 / 弹层容器
--radius-card:    6px   ← 卡片 / 表格容器 / 弹窗
```

> v1.x～v2.0 使用的 10 / 8 / 6 / 4 已废弃。大圆角是"网页感/虚浮感"的来源之一。

---

## 5. 阴影（仅浮层）

| 令牌 | 值 | 用途 |
|---|---|---|
| `--shadow-card` | `none` | 卡片**无阴影** |
| `--shadow-control` | `none` | 控件**无阴影** |
| `--shadow-inset-top` | `none` | 面板内高光**取消** |
| `--shadow-raised` | `0 2px 8px rgb(0 0 0 / .08)` | 可选：hover 时的抬升 |
| `--shadow-pop` | `0 4px 16px rgb(0 0 0 / .1), 0 8px 24px rgb(0 0 0 / .08)` | 浮层（Dialog / Popover / 抽屉） |

**使用 `--shadow-pop` 的处所**：`Dialog.vue`、`CommandPalette.vue`、`AppMobileNav.vue`。
浮层还需配套 1px 描边（`--pop-border`）以避免与白色背景糊在一起。

---

## 6. 与 v2.0 的关系（**重要：不可回改**）

v2.0 的"三根支柱"在 v4.0 中**全部作废**，对应处置如下：

| v2.0 要求 | v4.0 处置 | 代码位置 |
|---|---|---|
| ① 三层背景材质（wash + 噪点） | **作废**：令牌置为 `transparent` / `0`，`.app-canvas` 只设底色 | `tokens.css` §背景 |
| ② 彩色双层环境阴影 | **作废**：`--shadow-card: none`；`.shadow-plat-*` 类已删除 | `tokens.css` §阴影 |
| ③ 面板内高光 | **作废**：`--shadow-inset-top/primary: none` | `tokens.css` §阴影 |
| 组件四态矩阵 | **保留**（v2.0 §5 的默认/悬停/激活/禁用仍有效，只是视觉表达改用描边与底色） | 各 L1 组件 |
| 新增 9 个 L1 / 8 个 L3 组件清单 | **保留**（尚未全部落地，见下表） | — |
| `--td-*` 别名层 | **保留**（仅作文档对照，组件不得引用） | `tokens.css` |

**已删除的死代码**（v4.1 清理，勿恢复）：
`.aurora-blob` · `.blob-drift` · `.blob-drift-slow` · `.float-soft` ·
`.text-gradient` · `.progress-shimmer` · `.progress-indeterminate` ·
`.surface-solid` · `.shadow-plat-*`

---

## 7. 品牌与语义色

| 令牌 | 浅色 | 说明 |
|---|---|---|
| `--color-primary` | `#0d5f49` | 翡翠（声音/声波意象），**不切换为 TDesign 腾讯蓝** |
| `--color-success` | `#0d5f49` | 与主色同源（避免双绿打架） |
| `--color-warning` | `#8a5a00` | 琥珀（Breeze 非商用警示同族） |
| `--color-destructive` | `#b42318` | 危险操作 |

**平台色**（仅用于色条 / 图标 / 徽标文字，降饱和低明度）：

```
--color-plat-offline: #0d5f49   离线包（翡翠）
--color-plat-gsv:     #514390   GPT-SoVITS（紫罗兰）
--color-plat-index:   #14608f   IndexTTS（天蓝）
--color-plat-breeze:  #8a5f00   Breeze（琥珀，非商用）
```

**硬约定**：显存均为「**建议值**」，非准入门槛 —— 任何平台在任何显存下都可点击进入，
低显存仅弱提示"可运行，较慢"，**绝不置灰/禁用/拦截**。

---

## 8. 字体与排版

```
--font-sans:    Inter Variable + Noto Sans SC Variable + Segoe UI 回退
--font-mono:    JetBrains Mono Variable
```

- **必须 `-webkit-font-smoothing: auto`** —— Windows 上 `antialiased` 会关闭 ClearType 次像素渲染，
  导致文字变细发虚（这正是"虚浮感"的主因，详见《变更说明》§0.2）。
- 排版语义类：`.type-display` / `.type-title` / `.type-label` / `.type-meta` / `.type-num` / `.type-path`。
- 数值一律加 `.tnum`（`tabular-nums`），避免等宽数字跳动。

---

## 9. 动效

| 令牌 | 值 |
|---|---|
| `--dur-fast` | 100ms |
| `--dur-base` | 140ms |
| `--dur-layer` | 160ms |
| `--dur-slow` | 280ms（容器尺寸变化，如展开/收起） |
| `--ease-fluent` | `cubic-bezier(.2, 0, 0, 1)` |
| `--ease-enter` | `cubic-bezier(.16, 1, .3, 1)` |

- 弹层入场：`.anim-pop`（4px 上移 + 淡入）；纯淡入：`.anim-fade`。
- **不做逐项 stagger 入场**（TDesign 明确不建议为列表/卡片编排逐项动画）。
  `.enter-stagger` / `.enter-fade` 已降级为单次淡入；模板中残留的 `--stagger-i` 与
  `animation-delay` 无效果，新增代码不应再传。
- `transition` **只允许** `background-color / border-color / color / box-shadow / opacity`，
  禁止过渡 `width/height/top/left`。
- 全局尊重 `prefers-reduced-motion`。

### 进度：真实字节优先，不确定态兜底（v4.5 修正）

**首选：真实下载字节**。依赖安装的进度**可以从 uv 输出还原**（v4.5 已实现）：

| 环节 | 做法 |
|---|---|
| 数据来源 | uv 的 `Downloading X (3.2GiB)` 给出**每包目标体积**，` Downloaded X` 给出**完成时点** |
| 计算 | Rust `runtime.rs` 的 `DownloadTally` 累加：总量 = 已播报项体积之和，完成量 = 已收到 `Downloaded` 的项之和 |
| 单调化 | uv **并行下载**，`Downloading` 会在数毫秒内连发 → 百分比会回退。故只发布**单调不减的峰值** |
| 事件字段 | `RuntimeEvent::Progress { downloaded, total, percent, source }`，`source` 区分 `uv`（组件）/ `deps`（依赖） |
| UI | 进度条显示 `40 MiB / 75 MiB` + `54%`；**应直接用 `percent`**，勿用 `downloaded/total` 重算（会在 total 突变时回退） |

> ⚠️ **两个实测踩坑（勿凭直觉）**：
> 1. **uv 的进度输出走 stderr，不是 stdout** —— `uv pip install ... 1>/dev/null` 时
>    `Downloading` / `Downloaded` 全部仍在 stderr。只监听 stdout 会**一个样本都收不到**。
> 2. **不要试图扫 uv 缓存目录** —— 项目虽把 `UV_CACHE_DIR` 指向自有目录、
>    `du` 也显示目录在增长，但 `fs::metadata().len()` 读到的是 **0**
>    （uv 稀疏写入/延迟分配）。该口径不可靠。

**兜底：不确定进度**。后端未提供字节时（如尚未进入下载阶段），
用**呼吸式满宽填充**（`.indeterminate-bar`，透明度脉冲 1.5s）。

**为什么不用"滑动色块"**：滑动条有相当长时间处于容器外（约 40% 行程不可见），
多条同时启动还会相位同步 —— 实测中 5 个进行中的条**全部恰好不可见**，
读起来就是"卡住了"，与"正在进行"的意图相反。呼吸式始终占据整条轨道，
任何时刻截图都能读到"这条在动"，且与 Skeleton 的呼吸动效同源，语言一致。

**单项进度条的约定**：进度条**不表达单项百分比**（uv 不报单项进度，编造属"作假"），
只表达"进行中 / 已完成"：
- 进行中 → `h-1` + 满饱和品牌色（"在动，要注意"）
- 已完成 → `h-0.5` + **中性灰**（读作"已归档"）

> ⚠️ 已完成项**不可用满格绿色**：它上方就是总进度条（可能只有 24%），
> 一排满格绿条与"24%"并列会被读成"这些项各自 100% 完成"，与总进度自相矛盾。
> 实现上走 Progress 的 `disabled` 属性（语义即"填充转中性灰"），
> 而非覆写 class —— 填充色类与 `barColor` 同权重，靠 class 覆盖不可靠。

**摘要信息分层（不重复）**：标题说"在做什么"、徽标给"项数"（3/6 项）、
条下方给"字节 + 百分比"。同一信息不在同一屏出现两次。

---

## 10. 组件规格要点

| 组件 | 关键规格 |
|---|---|
| **Button** | 高 32 / 24 / 40px；水平内边距 16px（sm 为 8px）；圆角 3px；**纯色实底，无描边无内高光无阴影**。变体：`primary` / `default` / `outline` / `dashed` / `text` / `destructive` |
| **Input** | 高 32px、圆角 3px、`px-2`；hover 描边转品牌色；focus 品牌色 + 2px 外环；`readonly` 走 `--color-muted` 底 |
| **Card** | 白底 + 1px 描边 + 6px 圆角，**默认无阴影**；`interactive` 时才挂 hover/active |
| **Table** | 容器卡片化；表头中性浅底；行高 48px（`compact` 36px）；选中行 `--color-primary-soft` 整行底 |
| **Badge/Tag** | 高 22px、圆角 3px、浅色底 + 同色文字、**无描边**（`outline` 变体才有） |
| **Progress** | 轨道 6px、圆角 3px、品牌色/平台色填充；**无流光、无渐变** |
| **Skeleton** | 中性底 + 透明度脉冲呼吸，不做扫光 |
| **Tooltip** | 深色浮层（`bg-foreground`）+ 2px 圆角；`block` prop 用于撑满父容器（侧栏导航必需，见下） |
| **Dialog** | 遮罩 `rgba(0,0,0,.35)`（**无 backdrop-blur**）；Esc 关层 + 焦点陷阱 |
| **侧栏** | 宽 232 ↔ 64px；菜单项高 36px、圆角 3px；激活项 = `primary-soft` 底 + `primary` 文字（**底色为容器白**，见 §2） |
| **标题栏** | 高 **40px**（Windows caption 标准）；窗口控件在右上角（Windows/Linux）/ 交通灯在左上（macOS） |

### 语义标识徽标（v4.2 新增约定）

除许可证徽标外，界面需明确标注**引擎的固有技术属性**，且**与安装状态无关** ——
未安装时也要如实告知，否则用户要等下载完才发现跑不动：

| 标识 | 含义 | 样式 |
|---|---|---|
| `支持 CPU` | 该引擎可用纯 CPU 推理（速度较慢） | `success-soft` 底 + `success` 文字 + CPU 图标 |
| `需 GPU` | 该引擎官方未提供 CPU 路径，必须独显 | `muted` 底 + `faint` 文字 + CPU 图标 |

出现位置：首页 `PlatformCard` 能力 chips、设置页引擎中心每行、引擎运行环境区块标题。
数据源：前端 `PLATFORMS[].cpuCapable/cpuNote`（与 Rust `EngineSpec::cpu_capable` 一一对应）。

**硬约定**：该标识只是**信息告知**，不构成准入限制 —— 不因"需 GPU"而禁用任何入口。

### 侧栏规格（v4.4 确立）

**分组信息架构**。九项菜单按四组排列，定义收敛在 `src/lib/navigation.ts` 的 `NAV_GROUPS`
（**桌面侧栏与移动抽屉共用同一份**，不得各存一份 —— 此前两端各写一遍，命名已分歧：

| 组 | 项 |
|---|---|
| 工作台 | 首页 |
| 创作平台 | 离线包 / GSV / Index / Breeze |
| 资产 | 素材库 / 音色库 |
| 系统 | 代理 / 设置 |

- **首组标题不渲染**（`title` 仅作语义标注）：首页本就是首位独立项，再叠一个「工作台」
  小标题会与骨架自身形成两层标签。渲染规则统一为跳过 `gi === 0`，**两端表现必须一致**。
- 折叠态：分组标题降级为一条 `w-6` 的 1px 分隔线。
- 导航项用 `label`（紧凑，如 `GSV`）/ 移动端用 `fullName`（全称，如 `GPT-SoVITS`），
  两字段同源，避免命名口径分裂。

**对齐基准：折叠按钮必须与导航图标同中轴**。
折叠态下按钮与图标共用同一垂直中线（实测均为 `31.5px`，落在 64px 侧栏的 `32px` 中心）。
早期实现头部固定 `px-2 + 左对齐`、而导航项是 `justify-center`，两套基准不一致，
导致按钮 **centerX=22 偏左 9.5px**，收起的侧栏顶部按钮孤零零挂在左侧。
> 实现要点：折叠态头部 `justify-center`，展开态 `justify-between`（按钮贴右缘）。

**选中判定用前缀匹配**，不可用 `route.path === item.to`：
`/wizard/index` 这类子路径也应点亮父项，否则向导页的任意子步骤会导致**导航整体无高亮项**。
首页 `/` 单独判等，否则它会匹配所有路径。

**引擎状态点语义：就绪=实心彩点，未就绪=空心描边圈**，位置在导航项右侧（贴右缘）。
- ⚠️ **判据不得使用 `engine.running`** —— Rust 侧该字段**恒为 `false`**（无进程探测实现，
  且引擎是按需启动的子进程、本就不存在常驻"运行中"态）。照搬会得到"四个点永远不亮"，
  既是无效信息，也等于 UI 承诺了一个后端做不到的状态。
- 采用的真实字段：`installed`（目录是否存在）+ `inference_weights_ready`（**推理用**权重是否到位）。
- 未就绪画**空心圈**而非浅灰实心点：白侧栏上浅灰点几乎不可见，读起来像"渲染缺了个口"；
  空心圈保证位置始终有指示物，"有点亮 = 能开跑"无需图例即可成立。
- 具体状态文案由导航项 Tooltip 承担（`navTooltip`），**状态点本身不再挂 `title`** ——
  否则原生提示与样式化气泡同时弹出，两套提示打架。
- **折叠态不再在图标右上角叠加状态点**（v4.6 移除，用户要求）：
  折叠态图标仅 16px，再压一颗带描边环的小点，视觉上像"图标渲染坏了"而非状态提示。
  就绪情况在折叠态改由**底部四颗状态点**承担（那里有空间、且每个点都有 Tooltip 说明），信息未丢失。

### 踩坑记录（勿再犯）

1. **Tooltip 包裹导航项必须传 `block`** —— 否则其默认 `inline-flex` 会让内部 `<a>`
   坍缩为内容宽度，选中底色只包住文字而不铺满整行（已修，勿回退）。
2. **禁止在业务文件里手写按钮样式** —— 必须用 `<Button>`，否则 TDesign 改造时会漏改、
   出现"双层边框"。唯一例外：**`<label>` 内用于唤起文件对话框的样式化 `<span>`**
   （`<button>` 嵌在 `<label>` 中会事件冲突），此类需加注释说明。
3. **Tooltip 的键盘焦点判定必须用 `:has(:focus-visible)`，不可用 `group-focus-within`** ——
   鼠标点击按钮**同样会让它获得焦点**，于是点一次气泡就**永久驻留**收不回去
   （用户报告："单击后悬浮会一直停留"）。改用 `:focus-visible` 后，鼠标点击不触发、
   键盘 Tab 仍触发（不牺牲无障碍）。
   注意也不能写 `group-focus-visible:` —— 该变体的 `&` 指向包装 `<span>`，
   而它自身永不可聚焦，条件永不成立。
4. **引擎就绪判据只能用 `installed` + `inference_weights_ready`** ——
   两处历史坑：① 用 `running`（恒 `false`，无进程探测）→ 四个点永不亮；
   ② 用旧的 `installed` 语义（仅看 `engines/<id>` 目录，而**全仓无任何代码创建它**）
   → 权重下完仍报 `false`，用户看到"已下载却显示未安装"。
   现 `installed` = 「代码目录存在 **或** 权重已下载」（v4.6 修正）。
   需要区分代码包时读 `code_installed`。

---

## 11. 验收清单（v4.0 DoD）

- [ ] 全站无「单层纯黑阴影」；卡片静止态无阴影，仅浮层有 `--shadow-pop`
- [ ] 背景为纯平面：无网格、无噪点、无光斑（`.app-canvas` 只设底色）
- [ ] 圆角仅出现 2 / 3 / 6 三个值
- [ ] 无 `hover:translate-*` / `active:scale-*` / `backdrop-blur`
- [ ] z-index 只出现八档语义常量，无裸写 `z-[999]`
- [ ] 组件只引用语义色类（`bg-card` / `text-muted-foreground` / `border-border`），
      换主题只需改 `tokens.css`
- [ ] `-webkit-font-smoothing: auto` 存在（勿改回 `antialiased`）
- [ ] 【v4.4】侧栏底色为**容器白**，与页面底形成明度差（不再同为 `#f3f3f3`）
- [ ] 【v4.4】折叠态「折叠按钮」与导航图标同中轴（实测 `31.5px`）
- [ ] 【v4.4】桌面侧栏与移动抽屉的导航定义同源（`lib/navigation.ts`），分组规则一致
- [ ] 【v4.4】导航选中用前缀匹配，子路径（如 `/wizard/index`）能点亮父项
- [ ] 【v4.4】引擎状态点判据为 `installed + inference_weights_ready`，**未使用 `running`**
- [ ] 【v4.6】`installed` 语义为"有可用资产"（代码目录 **或** 权重），仅有权重也算已安装
- [ ] 【v4.6】Tooltip 鼠标点击后**不**常驻（用 `:has(:focus-visible)`，非 `group-focus-within`）
- [ ] 【v4.6】折叠态导航图标右上角**无**状态点圆点
- [ ] 显存措辞为"建议值"，无任何平台被禁用/拦截
- [ ] Breeze 相关页面/产物均带非商用徽标（统一走 `business/LicenseBadge.vue`）
- [ ] `tauri.conf.json` 的 `backgroundColor` 与 `--color-background` 一致

---

*本文档由 `tokens.css` 实现反向整理。若代码与本文档冲突，**以代码为准并同步更新本文档**。*
