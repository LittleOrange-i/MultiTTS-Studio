# 转译质量提升：修复训练目标 bug + 数据扩容 + 真声入训

## Context（根因分析结论）

用户用 17s 参考音频：试听（IndexTTS zero-shot）效果接近目标，但转译出的离线包音色不达标、黄色警告（语料过短/音区差距），极速/高质量都一样。经全链路核查，确认问题在转译（finetune）环节，且有**一个决定性 bug**：

**P0 bug（`build.py:168`）**：训练 filelist 写死 `sid=0`，但探针、导出、打包全部用 `new_sid=174`。训练时所有 batch 的说话人条件都来自 emb_g 第 0 行，**新说话人第 174 行在整个训练中拿不到任何梯度**（已核实：`finetune.py:323-327` 直接用 filelist 的 sid，`:431` 传入 forward，`:385` 探针却用 new_sid）。后果：语料音色被学进了"sid=0 方向"，推理时 sid=174 播放的是"最像的底模说话人经过漂移层的声音"——这同时解释了音色不像试听、以及音区差距为何续训也追不上。

**次级问题**（均有实证）：
- 语料固定 30 句 ≈ 100~150s，恒低于 180s 阈值 → "语料过短"警告几乎必现；且 `.workbuddy/memory/2026-11-06` 历史实验实测：**365.9Hz 高音女声目标，5 切片×3 epochs 只到 261Hz，达标需 ≥100 句 + 30-50 epochs**。
- 训练数据 100% 是 IndexTTS 仿音，唯一的真声（17s 参考音频）因为没有转写文本被排除在微调外（`build.py:135` 只收带文本 pair）。
- finetune 最终裁定只看音区，不看相似度（`build.py:266`）。

**架构复查结论（回答"有没有更好的方案"）**：手机端 sherpa-onnx 支持 Kokoro/Matcha/VITS 四分支，但没有任何已登记的端侧零样本克隆模型；大模型无法上机（文档既有结论）；zh-ll 16k 备选底模实测仅 5 说话人/无 G 权重/音区上限 260Hz，进不了 finetune。**换底模没有现成更优解，finetune 路线正确——但此前它一直在优化错误的说话人槽位**。修复训练目标 + 扩数据 + 真声入训，就是约束内最优方案。

## 改动内容

### 1. P0：训练对准 new_sid（`engine/mtts_engine/build.py:168`）
`build_filelist(rows, ..., sid=0)` → `sid=model.n_speakers`，加注释说明 emb_g[new_sid] 必须直接接收梯度。一行修复，续训 loop 自动继承。

### 2. 语料扩容 30→100，按档位缩放
- `sources.py`：`CORPUS_TEXTS` 追加 70 句（前 30 句保持不动：fast 档行为不变）。新增句覆盖：数字串、多音字、四声对、疑问/感叹语调、双元音韵母。
- 新 spec 字段 `corpus_size`（Python 默认 30 向后兼容）；`WizardView.vue` TIERS 增加 corpusSize：fast=30 / standard=60 / quality=100，档位提示按真实耗时改写（quality GPU 约 40~90 分钟）。
- 自动补轮逻辑调整（`build.py:180`）：语料 <180s 时补到 **12** 轮（现补到 24，导致"极速"档实际跑 24 轮、名不符实）；standard/quality 语料达标后不再触发。

### 3. 参考音频经 ASR 入训（真声是唯一真实目标音频）
- 新建 `engine/mtts_engine/asr.py`：sherpa-onnx 离线 Paraformer-zh（int8），模型目录发现（`<data>/models/asr`、`<data>/engines/asr`），sherpa-onnx 未装/模型缺失时返回 None **优雅跳过、绝不阻断构建**。
- `build.py` finetune 分支：`slice_reference(ref_audio)`（复用 `audio_io.py:143`）切片落盘 → ASR 转写 → 文本长度 ≥2 的切片并入 `pair_rows`，同时并入 `clips`（目标声纹嵌入与 F0 中位数也随之受益）。规格 `use_reference` 默认 true。
- ASR 输出兼容性已核实：`TextFrontend`（`vits.py:54-73`）标点→sp、未知字符跳过；切段 ≤9s 在 prepare_dataset 的 1~11s 闸门内。
- 基础设施三处：`download.rs` WEIGHT_REPOS 加 `asr` 条目（HF `csukuangfj/sherpa-onnx-paraformer-zh-2023-09-14`，约 230MB int8）；`assets.rs` weights_dir_name 映射表加 "asr"；`runtime.rs` pytorch-tts-py310 的 `extra_packages` 加 `"sherpa-onnx"`（内容校验标记机制会自动为旧环境补装，机制已核实 `runtime.rs:48-77`）。

### 4. 裁定补充相似度（诚实报告）
- `_export_and_verify`（`build.py:209-230`）内：对确定性合成句提声纹 → cos → z 分数（encoder/calibration/target 均在作用域内，成本≈0）。
- 最终 verdict 分档：音区达标且 z≥2.5 →「微调完成，音区与音色均已达目标」（含"已达目标"，`WizardView.verdictOk` 校验通过，已核实）；音区达标但 z<2.5 →「音区已达目标，但音色相似度仍有差距（z=x.x）」；音区不达标 → 现有文案 + 附 z。meta 暴露 `f0_generated`/`z`。
- 自动续训 loop 保持只看音区（避免 z 永不过关时空烧 2×12 轮）。

### 5. 文档
`engine/README.md`：finetune 节补 sid 修复说明、reference+ASR 混训、语料分档；改掉"reference 不能微调"的过时表述。`docs/开发文档-未实现功能与开发计划.md` §6 ASR 条目标记部分完成。

## 涉及文件
- `engine/mtts_engine/build.py`（核心）、`sources.py`、`asr.py`（新建）
- `src/src-tauri/src/download.rs`、`assets.rs`、`runtime.rs`
- `src/src/api/index.ts`（VoiceBuildSpec 加 corpus_size/use_reference）、`src/src/views/WizardView.vue`（TIERS + Step4 开关）
- `engine/README.md`、`docs/开发文档-未实现功能与开发计划.md`

## 验证
1. `python -m py_compile` 全部改动 py 文件；脚本断言 `len(CORPUS_TEXTS)==100`。
2. `cd src/src-tauri && cargo test --all-targets && cargo clippy -- -D warnings`。
3. `cd src && npm run build`（vue-tsc 类型检查随构建）。
4. ASR 冒烟：模型未下载时确认 build 日志出现"跳过参考音频"且流程不中断。
5. 真机 E2E（需要你操作）：引擎中心下载「语音识别」模型 → 用 17s 素材重跑「高质量」转译。预期：无"语料过短"警告、探针/交付态音区收敛到参考 F0 附近、结果页出现 z 分数、最终包音色显著逼近试听。历史实验口径（≥100 句 + 40 epochs）已纳入 quality 档默认值。