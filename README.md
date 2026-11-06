# MultiTTS-Studio

> 零基础用户的音色克隆与 MultiTTS 离线语音包可视化工作台（Tauri 2 + Vue 3）

**目标**：用户上传素材 → 选择平台 → 点几下鼠标 → 手机上用自己的音色离线听书。

## 核心能力（四平台）

| 平台 | 定位 | 独有能力 |
|---|---|---|
| 📦 离线包线（VITS） | 默认主入口 | 唯一支持 MultiTTS 真离线 zip 包 |
| 🎯 GPT-SoVITS | 深度定制 | 中文音色相似度上限最高（微调） |
| ⚡ IndexTTS-2.5 | 多语言零样本 | 中英日西阿 + 8 维情感向量 |
| 🎨 BreezeTTS-2 | 声音设计师 | 纯文字描述造音色（非商用） |

## 当前状态（2026-11-06 审查后更新）

| 层 | 状态 |
|---|---|
| 设计与验证 | ✅ 完成（`docs/` 18 篇，含逆向实证与七轮方案复验） |
| 前端骨架 | ✅ 完成（三栏 Shell / 响应式三档 / 主题 / ⌘K / Toast / Dialog / Table） |
| 前端数据层 | ✅ **零 mock** —— 硬件 / 引擎 / 素材 / 音色全部经 `src/api` 调 Rust 真实探测 |
| Rust 核心层 | 🔶 **27 个 IPC 命令 / 约 4800 行**：硬件三级降级、分片并发下载（断点续传 + SHA-256）、uv→Python 隔离运行时、Index 真实 TTS 合成 |
| 页面 | 🔶 6 页已接真实数据；向导 Step 1 与 Index 试听可用，Step 3–5 待实现 |
| Python 聚合网关 | ⬜ 未实现（Index 引擎环境与合成已由 Rust 侧独立打通） |
| 测试 | 🔶 Rust 30 个测试（含前后端契约测试）；前端交互验证脚本；**CI 待建** |

**整体完成度重估 ≈48%**（此前的 25% 基于"Rust 层空脚手架"的旧认知，已过时）。

**下一步优先级**：
1. **P0 · sherpa-onnx 真机 PoC**（最高风险）：VITS 底模 → export-onnx → MultiTTS 真机导入；
2. **P1 · yaml_gen + validator（Rust）** + 40 case 状态机测试（`fixtures/` 金标准已就绪）；
3. **P1 · 向导 Step 3–5** 与 **M2 离线包工场**页面。

> 完整审查结论见 `analysis/review-2026-11-06/项目审查报告.md`（本地工作区，不入库）。

## 文档导航（docs/）

| 文档 | 内容 |
|---|---|
| [最终裁定](docs/最终裁定-在线与离线双方案可行性.md) | 五轮验证后的可行性定稿（含自定义音色证据链） |
| [三平台适配架构](docs/三平台适配架构设计-素材上传版.md) | 素材上传、四适配器、切换状态机（40 测试 case） |
| [三引擎集成方案](docs/三引擎集成方案-运行时管理器架构.md) | 引擎 Vendor 化 + 运行时管理器 + 统一网关 + 离线包工厂 |
| [离线语音包制作指导](docs/离线语音包制作指导-全流程可视化方案.md) | 五步无感向导 + 后台技术管线规格 |
| **[UI 设计方案 v4.0](docs/UI设计方案v4.0-TDesign平面体系.md)** | ⭐ **当前唯一生效的视觉规范**（TDesign 平面体系：纯平面背景 / 零卡片阴影 / 圆角 2-3-6-6） |
| [UI 设计基线 v1.1 说明](docs/UI设计方案v1.1-Windows原生视觉迭代.md) | v1.1 原文缺失的修补说明 + 规格去向映射 |
| [UI 设计方案 v1.0](docs/UI设计方案-DesignSystem与组件层级.md) | 结构与功能规格（Design Tokens / 三栏骨架 / 组件三层级 / z-index 八档）——**仍有效** |
| [UI 设计方案 v2.0](docs/UI设计方案v2.0-SoftFlat质感与TDesign对齐.md) | ⚠️ 质感层已被 v4.0 取代（背景材质 / 彩色阴影 / 内高光不再适用）；组件清单仍有效 |
| [完成度评估](docs/完成度评估-各模块开发状态与缺口清单.md) | ⚠️ 写于 2026-11-05，Rust 侧结论已过时（以本 README 的状态表为准） |
| [逆向实证报告](docs/逆向实证报告-MultiTTS反编译与离线通道验证.md) | 官方 APK 反编译：sherpa-onnx 引擎/VITS 分支/param JSON 代码级实证 |
| [变更说明](docs/变更说明-mock清除与真实逻辑补全.md) | mock 清除与 UI v3.0 重构记录 |
| [变更说明 v4.2](docs/变更说明-代理体系与迁移状态修复.md) | 代理体系重构（总开关 + 独立页面 + 连通性测试）、迁移状态修复、引擎 CPU 可用性标识 |
| [评估结论 v3](docs/评估结论v3-多引擎聚合与离线语音包可行性.md) | 当前有效的可行性评估 |
| [设计文档 v3](docs/设计文档v3-声坊3-多引擎聚合TTS工作台.md) | 当前主设计文档（工作台架构） |
| [docs/archive/](docs/archive/) | 历史归档（v1/v2 设计文档与评估结论，结论已过时，勿引用） |
| [fixtures/](fixtures/) | 4 个真实语音包的 config.yaml/engines.yaml 金标准样本（约 98KB，yaml_gen 测试夹具） |

## 关键技术结论（摘要）

1. **MultiTTS 内置 sherpa-onnx 引擎**（反编译实证），VITS 系模型可作为离线语音包导入，完全离线合成；
2. **自定义音色链路闭环**：上传素材 → VITS-fast-fine-tuning 微调（30 分钟）→ ONNX 导出 → 组包 → 手机导入即用；
3. **voc.dat 等闭源格式不可自产**（逆向确认），离线包制作走 sherpa-onnx 通道；
4. GSV/IndexTTS/BreezeTTS 三家走在线聚合（HTTP 引擎机制代码级实证）。

## 开发

```bash
cd src && npm install
npm run dev          # 前端开发服务器（:5180）
npm run build        # 类型检查 + 构建
npm run tauri dev    # Tauri 桌面端

# 验证脚本（需先启动 dev server）
node scripts/screenshot-pages.mjs .screenshots/audit --all-sizes   # 逐页截图（3 断点 × 6 页）
node scripts/verify-interactions.mjs                               # 快捷键与交互行为验证
```

Rust 侧：

```bash
cd src/src-tauri
cargo test                                   # 单元 + 契约测试
cargo clippy --all-targets -- -D warnings    # 静态检查（0 警告为基线）
cargo run --example detect_probe             # 真实硬件/引擎探测自证
cargo run --example asset_flow               # 素材与音色落盘端到端
```

## License

文档与后续代码：MIT（注意：集成的第三方模型各有自己的许可证，以各上游项目为准）
