# 变更说明 · mock 清除 / 真实逻辑补全 / UI v3.0 重构

> 日期：2026-11-05 · 对应需求：「删除项目中所有 mock 数据，并补全依赖它们的真实逻辑」「UI 整体重构（背景/字体/动效/响应式）」
> 验证环境：Windows 11 · Intel UHD 770（核显，无 nvidia-smi）· Node 22 · Rust 1.99

---

## 0. 两个必须先说的发现

### ① 源码树被编译产物污染（已修，危害最大）
`src/src/` 下曾有 **30 个 `.js` 文件**被提交进仓库。它们不是源码，而是 `vue-tsc` 误 emit 的编译产物。

**危害**：Vite 解析无扩展名导入时，`.js` **优先于** `.ts`。也就是说之前运行的部分代码
其实是**过期的编译结果**，而非 `.ts` 源文件——改 `.ts` 可能不生效。

**根因**：`tsconfig.app.json` 继承的 `noEmit` 未生效，`vue-tsc -b` 直接写到了源目录。
**修复**：① 显式声明 `"noEmit": true`；② 删除 30 个产物；③ `.gitignore` 加 `src/**/*.js` 兜底。

### ② 「虚浮感」的真实根因不是字体，是 ClearType 被关掉了
`-webkit-font-smoothing: antialiased` 在 Windows 上会**关闭 ClearType 次像素渲染**，
使文字变细、发虚。这比"选什么字体"影响大得多。已实测确认（`webkitFontSmoothing: antialiased`），
改为 `auto` + `font-optical-sizing: auto`。

---

## 1. 删除的 mock 清单（逐一）

| 位置 | 原 mock 内容 | 替换为 |
|---|---|---|
| `stores/app.ts` | `recentMaterials` 3 条假素材 | Rust 扫描素材目录（真实文件 + ffprobe 元数据） |
| `stores/app.ts` | `myVoices` 2 条假音色 | Rust 读取落盘的 `voices.json`（真实资产，初始为空） |
| `stores/app.ts` | `engineStatus` 全部 `not-installed` 硬编码 | Rust 扫描 `engines/` 目录判定 |
| `stores/app.ts` | `gpuName: "NVIDIA RTX（检测中…）"` · `vramTotal: 12` · `vramUsed: 0` | **真实** GPU 三级降级检测 + 磁盘/内存/CPU |
| `TrainingView.vue` | 4 个假训练阶段 + 假进度/ETA · 假 loss 曲线数据（12 点硬编码） | 无训练时显示真实前置条件清单；loss 图改为"尚无数据" |
| `TrainingView.vue` | `resources` 假资源占用（显存 68%/8.2GB、CPU 42%） | 真实 CPU/内存/磁盘采样（5s 轮询） |
| `MaterialsView.vue` | 4 条硬编码素材行 | 真实目录扫描 + 点击行看真实元数据 |
| `SettingsView.vue` | 引擎体积硬编码（"约 3.2GB"）+ 状态来自 store mock | 真实扫描体积；贴出**检测依据**原文 |
| `WizardView.vue` | 文件体检按索引伪造（`i<2`→"体检通过"、`i===2`→"检测中"） | 统一"待质检"，并说明质检尚未接入 |
| `HomeView.vue` | 渲染 store 的两组 mock 资产 | 真实数据 + 骨架屏 + 真实空状态 |
| `VoiceAssetCard.vue` | `TODO: 接 aggregator_svc /tts 试听`（点了没反应） | **真实音频播放**参考音频；无音频则禁用并说明 |
| `CommandPalette.vue` | 命令项指向 mock 语义 | 新增"重新检测设备与引擎"真实命令 |

---

## 2. 新增的真实逻辑

### Rust 侧（`src-tauri/src/`）

**`hardware.rs`** —— 真实硬件检测
- CPU 名称/核心数/占用（sysinfo，含二次采样避免恒为 0）
- 内存总量/已用、系统盘可用/总容量
- **GPU 三级降级 + 结果合并**：`nvidia-smi` → 注册表 → DXGI
  - 注册表读 `HKLM\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-…}` 的 `DriverDesc` / `qwMemorySize`
  - **核显无专用显存字段**，从 DXGI `SharedSystemMemory` 补，标 `vram_kind: "shared"`
  - 实测本机：`Intel UHD 770 · 16265MB · shared · registry+dxgi`
- `collect_resource_usage()` 轻量轮询（不重跑 GPU 探测）

**`assets.rs`** —— 引擎 / 素材 / 资产
- 引擎安装检测：扫 `%APPDATA%/MultiTTS-Studio/engines/<name>/`，返回**检测依据**文本
  （`running` 字段诚实返回 false —— 聚合网关未实现，不伪造"运行中"）
- 素材扫描：真实文件系统 + **ffprobe** 读时长/采样率/声道
- 音色资产：`voices.json` 原子写落盘（读/增/删）

**`lib.rs`** —— 8 个 IPC 命令：`get_hardware_info` · `get_resource_usage` · `get_engine_status` ·
`scan_materials` · `get_voices` · `add_voice` · `remove_voice` · `get_app_data_dir`

### 前端侧

- **`src/api/index.ts`**：唯一允许调 IPC 的层；浏览器态返回**语义化空值**（非 mock）；含格式化纯函数
- **`src/api/audio.ts`**：`convertFileSrc` 处理 Tauri `asset://` 协议
- **store**：`bootstrap()` 总加载 + `refreshUsage()` 轮询；新增 `hardwareReady`/`gpuLabel`/`vramTotalGb`/`vramIsShared` 派生量

---

## 3. UI 重构内容

### 字体（解决虚浮感）
- **Inter Variable**（拉丁/数字）+ **Noto Sans SC Variable**（中文）+ **JetBrains Mono Variable**（等宽）
- 本地打包（`@fontsource-variable`），**运行时仅加载 11 个子集 / 149KB**（`unicode-range` 自动分包，整包 4.8MB 不会全下）
- `-webkit-font-smoothing: auto`（**关键修复**）+ `font-optical-sizing: auto`
- 新增排版语义类：`.type-display` / `.type-title` / `.type-label` / `.type-meta` / `.type-num` / `.type-path`

### 背景（替换不达预期的纯光斑）
旧：2 个圆形模糊光斑 → 观感"糊且空"
新：**三层** = 底色 + 斜向品牌光带（`radial-gradient` × 2 + `linear-gradient`）+ **极细网格 & 噪点**
网格（48px 间距，主色 5%）提供"工程底纹"，是精致度的主要来源。

### 动效
统一语义类：`.anim-pop`（弹层入场）· `.press`（按下缩放，仅精确指针）·
`.anim-flash`（数值更新高亮）· `.anim-breathe`（骨架呼吸）· `.anim-spin`（加载）
全部**只用 transform + opacity**（合成层友好、不重排），并尊重 `prefers-reduced-motion`。

### 响应式（三档）
| 档位 | 布局 |
|---|---|
| 移动 `<768` | 隐藏侧栏 → **抽屉导航**（汉堡唤起，AppMobileNav）；标题栏隐藏窗口按钮；平台卡单列；表格隐藏次要列 |
| 平板 `768–1024` | 侧栏保留（可折叠）；2 列栅格；**隐藏检查器**（避免挤占） |
| 桌面 `≥1024` | 完整三栏（侧栏 232↔64 + 内容 + 检查器 300） |

---

## 4. 验证证据（可复现）

| 项 | 命令 | 结果 |
|---|---|---|
| 前端类型 | `npx vue-tsc -b` | 0 错误 |
| 前端构建 | `npx vite build` | 通过 |
| Rust 检查 | `cargo check` / `cargo clippy` | **0 警告** |
| **契约测试** | `cargo test` | **7 passed**（校验 Rust↔TS 字段名逐一对齐） |
| **端到端** | `cargo run --example asset_flow` | ffprobe 真实读出 `1.0s / 16000Hz / mono`；音色落盘→读取→删除闭环 |
| 硬件自证 | `cargo run --example detect_probe` | GPU 三级降级、引擎检测依据、素材扫描全部真实输出 |
| 响应式 | `node scripts/screenshot-pages.mjs <dir> --all-sizes` | 18 张截图（3 断点 × 6 页）**零横向溢出** |

---

## 5. 残留说明（诚实清单）

**已无 mock 数据。** 以下为**尚未实现的功能**（非 mock，UI 如实展示为空/未检测到）：

1. **聚合网关 `aggregator_svc` 零实现** —— 因此 `/tts` 合成、`/compare` 横评不可用；
   音色卡的试听播放的是**已有参考音频**，不是 AI 合成（设计音色无参考音频故禁用）。
2. **训练链路未实现** —— 训练页无进度/loss 属真实状态；前置条件（引擎/素材）是真实检测。
3. **离线包组包（M2）/ 横评台（M4）/ 轻量打包（M5）三个页面无路由**。
4. **音频质检**（降噪/切片/声纹聚类）依赖 Python 侧，向导 Step1 只读文件真实名与大小。
5. **`running`（引擎运行中）恒为 false** —— 无进程探测实现，不伪造。
6. **浏览器预览态**下所有检测显示"未检测到" —— 属正常（IPC 不可用），桌面端启动即真实。

> 需要说明：`docs/完成度评估-各模块开发状态与缺口清单.md` 写于本次改动**之前**，
> 其中"Rust 核心层 ~3%"已推进（hardware + assets 两组能力落地），其余结论仍有效。
