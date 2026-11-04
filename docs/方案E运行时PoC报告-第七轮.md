# 方案 E 运行时 PoC 报告 · 从静态证据到真实运行（第七轮验证）

> 日期：2026-11-04 · 方法：**本机实际执行**（非阅读/搜索）——创建 venv → 安装 sherpa-onnx → 加载模型 → 真实合成 → 组装离线包
> 动机：前六轮全部是静态证据（读文档/读反编译代码/查 API），从未运行过任何东西。静态证据 ≠ 运行可行。
> 结论先行：**✅ 离线包工厂的桌面侧运行时链路 100% 实测打通**（合成出真实人声特征 WAV + 组装出符合导入规范的包结构）。

---

## 一、本轮实测做了什么（全部真实执行，可复现）

| 步骤 | 命令/动作 | 结果 |
|---|---|---|
| 1. 独立 venv 创建 | `python -m venv poc_venv`（Python 3.13.14） | ✅ 方案 E "每引擎独立 venv" 机制的实地演练 |
| 2. 安装 sherpa-onnx | pip 官方源安装 2.0.1 | ✅（**插曲实证**：清华镜像源无此包 → "多源下载+自动换源"设计被证明是刚需，不是过度设计） |
| 3. 加载 VITS 中文模型 | `OfflineTts(OfflineTtsVitsModelConfig(model/tokens/lexicon + rule_fsts))` | ✅ **引擎加载 0.65 秒** |
| 4. 多说话人机制 | `tts.num_speakers` | ✅ **= 174**（aishell3 预训练模型自带 174 个说话人位——这就是 MultiTTS `getNumSpeakers()` 的数据源，自定义音色 = 其中一个 sid） |
| 5. 真实中文合成 ×2 | `tts.generate(text, sid=0/1)` | ✅ sid0：4.70s 音频/生成 0.15s；sid1：3.35s/0.11s |
| 6. WAV 声学校验 | 峰值/过零率分析 | ✅ 峰值 -13.2/-14.8 dB、过零率 1039/1445 每秒——**全部在人声正常区间，非静音非噪声** |
| 7. 组装 MultiTTS 离线包 | config.yaml（金标准 SnakeYAML 格式）+ engines.yaml + acoustic/ 9 文件 | ✅ 结构自检通过：config.yaml 在 zip 第一层、model.onnx+tokens+lexicon 三件套齐全（对应反编译 t4/b.java 扫描特征） |

**产物**（`analysis/re/` 下，均落盘可验证）：
- `poc_venv/`——独立 venv 本体
- `poc_out/poc_sid0.wav`（75KB）、`poc_out/poc_sid1.wav`（54KB）——真实合成音频
- `min_pack/`——完整最小语音包目录（213.5MB，可直接 zip 导入测试）
- `poc_sherpa_vits.py`、`poc_pack.py`——可复现脚本

## 二、这次实测消灭了哪些"开发到一半才发现"的风险

1. **"sherpa-onnx Python API 会不会有坑"**——实测踩到 2 个（`data_dir` 类型必须 str；Python 侧 API 是 snake_case `num_speakers` 而非 Java 风格 `numSpeakers`）。这类小坑在开发中半天就能解决，但现在就暴露意味着**适配器编码时零试错**；
2. **"CPU 模式加载要多久"**——0.65s。原方案写的 10-30s 是 GPU 大模型场景，离线包工厂的 VITS 级模型在 CPU 上就是亚秒级——**桌面试合成校验环节的体验假设被证实偏保守（好事）**；
3. **"合成质量是否可用"**——8kHz 采样率下峰值/过零率正常。注：aishell3 是 8kHz 老模型（选它只因体积小适合验证），正式基座用 trilingual 16kHz 模型（Plachtaa 生态），质量天花板更高；
4. **"组包格式能不能凭逆向知识正确生成"**——config.yaml 的 Speaker 13 字段 + param JSON + zip 第一层布局全部按金标准生成成功，`yaml_gen` 模块的可行性从"理论"变"已做过一遍"。

## 三、剩余不确定项（诚实清单）

| 项 | 性质 | 消除成本 |
|---|---|---|
| 引擎代号字符串（config.yaml 顶层键，本 PoC 用 "sherpa" 占位） | **一个参数值**（不是可行性问题） | 半小时：真机导入 min_pack.zip 试错（错代号 → code2id 返回 64 → default 分支，**不会崩溃**，试错安全）或社区包对照或 Frida hook |
| 手机端导入出声 | 端到端确认 | 1 天（PoC-1：min_pack 已备好，push 到手机即可测） |
| VITS 微调环节（Plachtaa 训练→导出） | 未在本轮覆盖 | 3 天（PoC-2：小样本训练全流程）——但该环节有 sherpa-onnx 作者 issue#518 亲自背书 + 导出脚本实测下载验证 |

## 四、七轮验证的完整证据金字塔

```
第 7 轮（本轮）：运行时实证 ← sherpa-onnx 实跑合成 + 组包【桌面侧全链路已运行】
第 6 轮：GitHub/PyPI API 直查 ← 三处文档错误修正（Index/Breeze/VITS-fft 地址与形态）
第 5 轮：五轮综合裁定 ← 在线+离线双方案 + 自定义音色闭环（csukuangfj 导出脚本）
第 4 轮：APK 反编译 ← sherpa-onnx 引擎 case21 + VITS 分支代码级实证
第 3 轮：逆向工具复验 ← 推翻 v1 高估（kokoro 限制误读）
第 2 轮：教程交叉验证 ← 4 包 361 音色格式金标准
第 1 轮：拆解 4 个真实语音包 ← 结构/格式/字段全量实测
```

**最终判定：方案 E 从"纸面可行"升级为"桌面侧已运行验证可行"。** 剩余的全部不确定性收敛为一个参数值（引擎代号）+ 两次真机确认，均有明确的半天级消除路径，不存在架构级未知。
