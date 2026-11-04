# MultiTTS-Studio

> 零基础用户的音色克隆与 MultiTTS 离线语音包可视化工作台（Tauri + Vue3）

**目标**：用户上传素材 → 选择平台 → 点几下鼠标 → 手机上用自己的音色离线听书。

## 核心能力（四平台）

| 平台 | 定位 | 独有能力 |
|---|---|---|
| 📦 离线包线（VITS） | 默认主入口 | 唯一支持 MultiTTS 真离线 zip 包 |
| 🎯 GPT-SoVITS | 深度定制 | 中文音色相似度上限最高（微调） |
| ⚡ IndexTTS-2.5 | 多语言零样本 | 中英日西阿 + 8 维情感向量 |
| 🎨 BreezeTTS-2 | 声音设计师 | 纯文字描述造音色（非商用） |

## 文档导航（docs/）

| 文档 | 内容 |
|---|---|
| [最终裁定](docs/最终裁定-在线与离线双方案可行性.md) | 五轮验证后的可行性定稿（含自定义音色证据链） |
| [三平台适配架构](docs/三平台适配架构设计-素材上传版.md) | 素材上传、四适配器、切换状态机（40 测试 case） |
| [离线语音包制作指导](docs/离线语音包制作指导-全流程可视化方案.md) | 五步无感向导 + 后台技术管线规格 |
| [UI 设计方案](docs/UI设计方案-DesignSystem与组件层级.md) | TailwindCSS 4 + shadcn-vue 设计系统：Design Tokens / 三栏骨架 / 组件三层级 / z-index 规范 |
| [逆向实证报告](docs/逆向实证报告-MultiTTS反编译与离线通道验证.md) | 官方 APK 反编译：sherpa-onnx 引擎/VITS 分支/param JSON 代码级实证 |
| [评估结论 v1-v3](docs/) | 需求演进过程的完整验证链（v1 包结构 → v2 克隆 → v3 聚合） |
| [设计文档 v1-v3](docs/) | 工作台架构演进（v3 为在线聚合版，训练引擎按 v5 修订为 VITS 优先） |
| [fixtures/](fixtures/) | 4 个真实语音包的 config.yaml/engines.yaml 金标准样本（yaml_gen 测试夹具，108KB） |

## 关键技术结论（摘要）

1. **MultiTTS 内置 sherpa-onnx 引擎**（反编译实证），VITS 系模型可作为离线语音包导入，完全离线合成；
2. **自定义音色链路闭环**：上传素材 → VITS-fast-fine-tuning 微调（30 分钟）→ ONNX 导出 → 组包 → 手机导入即用；
3. **voc.dat 等闭源格式不可自产**（逆向确认），离线包制作走 sherpa-onnx 通道；
4. GSV/IndexTTS/BreezeTTS 三家走在线聚合（HTTP 引擎机制代码级实证）。

## 状态

📋 设计阶段完成（可行性已五轮验证锁定）——下一步 P0 实证（详见制作指导 §5）。

## License

文档与后续代码：MIT（注意：集成的第三方模型各有自己的许可证，以各上游项目为准）
