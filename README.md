# MultiTTS-Studio

> 零基础用户的音色克隆与 MultiTTS 离线语音包可视化工作台（Tauri 2 + Vue 3）

**目标**：选一个克隆引擎 → 用参考音频（或文字描述）克隆音色 → 一键转译成手机能用的离线语音包；同时提供可选音色的在线 TTS。

## 核心能力

| 平台 | 定位 | 独有能力 |
|---|---|---|
| 🎯 GPT-SoVITS | 深度定制 | 中文相似度上限最高（1 分钟素材少样本微调）；官方 api_v2 服务 |
| ⚡ IndexTTS-2.5 | 多语言零样本 | 中英日西阿 + 4 种情感控制 + duration_factor 语速 |
| 🎨 BreezeTTS-2 | 声音设计师 | **纯文字描述造音色（Voice Design）** + Voice Direction + 声音事件（非商用权重） |
| 📦 离线包底模（VITS） | 资产 | AISHELL3 底模 —— 三大模型克隆音色经微调转译为手机离线包的载体 |

**离线包唯一制作路线**（2026-11-07 起生效）：三大模型克隆音色 → 合成带转写语料 →
VITS 微调转译 → `packager` 组包。单段音频直接出包的旧路线已下线（实测音色不达标）。

## 当前状态（2026-11-07 更新）

| 层 | 状态 |
|---|---|
| 前端 | ✅ 零 mock：硬件 / 引擎 / 素材 / 音色全部经 `src/api` 真实 IPC；三平台统一四步向导 |
| Rust 核心层 | ✅ 44 个 IPC 命令：分片并发下载（断点续传 + SHA-256）、uv→Python 隔离运行时、Index 真实合成、离线模型构建编排、组包/校验/导入 |
| 包格式层 | ✅ 引擎代号 `sherpa` 静态实证；`speakerId`/`sampleRate` 从 ONNX metadata 自动解析；真机导入通过 |
| Python 引擎 | ✅ `engine/mtts_engine`：VAD 切片 / 声纹 / VITS 微调与完整 ONNX 导出 / 三大模型语料适配器（Index 直调、GSV api_v2、Breeze 官方 API） |
| 在线 TTS | 🔶 IndexTTS 可用；GSV / Breeze 适配器就绪、待端到端实测；聚合网关未实现 |
| 测试 | ✅ Rust 65 单元 + 17 契约全绿、clippy 0 警告；前端 `vue-tsc` 通过；CI 待建 |

**下一步**：见 [docs/开发文档-未实现功能与开发计划.md](docs/开发文档-未实现功能与开发计划.md)
（在线 TTS 服务接线与聚合网关 / 微调转译真跑验收 / GSV 训练链路 / 传手机桥接）。

## 文档导航（docs/）

| 文档 | 内容 |
|---|---|
| **[离线语音包审计与修复记录 2026-11-26](docs/离线语音包审计与修复记录-2026-11-26.md)** | ⭐ 全量审计定案：TextFrontend 与手机端 sherpa 前端逐 token 契约失配（根因）+ 逐句推理 + length_scale A/B 删除 + 真实产物端到端验证 |
| **[开发文档 · 未实现功能与开发计划](docs/开发文档-未实现功能与开发计划.md)** | ⭐ 唯一前瞻计划：缺口、方案、验收标准、已知坑位与环境问题 |
| **[转译链路修复记录与真跑验证指南](docs/转译链路修复记录与真跑验证指南-2026-11-16.md)** | ⭐ 2026-11-16 参数修复（采样参数标定/训练预算自适应/语料质量）+ 真跑核对清单与按症状定位表 |
| [三大模型完整功能与接入方案](docs/三大模型完整功能与接入方案-2026-11-07联网核实.md) | 三大模型官方能力核实（联网查证）+ 服务启动命令 + 接入架构 |
| [离线语音包技术链路分析报告](docs/离线语音包技术链路分析报告-2026-11-11.md) | ⭐ 转译链路审计：音色失真根因、已证伪假设、修复与验证数据 |
| [代码审计报告](docs/代码审计报告-2026-11-16.md) | 2026-11-16 全面审计：含"174 写死"排查结论（历史 bug 已修）与写死参数清单 |
| [深度逆向报告](docs/深度逆向报告-MultiTTS离线语音包构造与加载机制.md) | MultiTTS 包格式与加载机制的代码级依据（config/engines schema、36 引擎代号表、扫描规则） |
| [UI 设计方案 v4.0](docs/UI设计方案v4.0-TDesign平面体系.md) | 当前唯一生效的视觉规范（TDesign 平面体系） |
| [docs/archive/](docs/archive/) | 历史归档（结论已过时，勿引用） |
| [fixtures/](fixtures/) | 真实语音包的 config.yaml/engines.yaml 金标准样本（测试夹具） |

> 历史过程文档（可行性复验 / 变更说明 / 完成度评估 / 根因分析等）已于 2026-11-07 清理，
> 历史结论沉淀在 `.workbuddy/memory/2026-11-06.md`。

## 关键技术结论（摘要）

1. **MultiTTS 内置 sherpa-onnx 引擎**（反编译实证），VITS 系模型可作为离线语音包导入，完全离线合成；
2. **离线包组包契约**：`config.yaml`（顶层键 `sherpa`）+ `engines.yaml` + 显式目录条目 +
   `sherpa/<音色代号>/model.onnx`，打包顺序有 Error 级校验规则保护（详见深度逆向报告）；
3. **三大模型都有零样本克隆**；只有 BreezeTTS-2 支持"文字描述生成音色"；只有 GPT-SoVITS 有
   官方少样本微调。三大模型音色不能直接进包（sherpa 只认 VITS 系 ONNX）→ 必须经
   "合成语料 → VITS 微调"转译；
4. `voc.dat` 等闭源格式不可自产（逆向确认），离线包制作走 sherpa-onnx 通道。

## 开发

```bash
cd src && npm install
npm run dev          # 前端开发服务器（:5180）
npm run build        # 类型检查 + 构建
npm run tauri dev    # Tauri 桌面端

# 验证脚本（需先启动 dev server；脚本在 src/scripts/）
node scripts/screenshot-pages.mjs .screenshots/audit --all-sizes   # 逐页截图（3 断点 × 各页）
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

文档与后续代码：MIT（注意：集成的第三方模型各有自己的许可证，以各上游项目为准 ——
IndexTTS 为 bilibili Model Use License；BreezeTTS-2 权重非商用）
