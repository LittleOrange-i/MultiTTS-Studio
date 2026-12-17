# GPT-SoVITS 源码对照与音色克隆路线修正（2026-12-17）

> 背景：用户实测此前用「少量真声直接微调 MeloTTS」产出的离线包（含 A028 批量包、14.67s 真实音色包）
> **听感完全不达标，与目标音色无关**。本文对照 GPT-SoVITS 官方源码定位根因，并修正本项目的构建路线与门禁。

---

## 1. 结论前置（诚实纠正）

1. **直接拿少量真声微调 MeloTTS 单音色底模 ≠ 音色克隆。** 之前的 `autoloop` 默认路线是错的：
   MeloTTS 推理时只有文本 + 一个 `sid` 说话人嵌入行，没有参考音频条件；6~24 轮微调只能让
   音高/谱形大致靠拢，学不到说话人身份细节。
2. **之前的声纹门禁会误判。** CAM++ 余弦 0.6469（A028 speaker_02）被我们判成 PASS，但人耳
   一听就不是本人；声纹余弦、F0、LTAS、CER 只是代理指标，**不能替代人耳听感**。
3. **此前产出的以下包全部作废并已删除（2026-12-17 清理），不要再使用：**
   - `dist/a028-packages/speaker_00|01|02/final/package.zip`（已删除）
   - `dist/real-voice-run/真实音色.zip`、`dist/real-voice-run/model/`（已删除）
   它们都是 real-only 路线草稿；相关旧文档、旧验证产物、临时脚本与构建缓存也已一并清理。
4. **正确路线（本项目既有设计，本次重新接回 autoloop）**：
   ```
   参考音频 + 参考文本（5~10s）
     → 零样本克隆模型（GPT-SoVITS api_v2 / IndexTTS 等）生成 100 句同音色大语料（10~30 分钟）
     → 真声切片 + 克隆语料 两阶段蒸馏微调 MeloTTS
     → 导出 sherpa-onnx VITS → 组包 → 同引擎验证 + 人耳盲听验收
   ```
   这是 `engine/README.md` 与 `docs/已知问题与限制-2026-12-13.md` 早就写明的路线；本次 `autoloop`
   为了快速出结果绕过了它，属于回归。

---

## 2. GPT-SoVITS 源码怎么做的（实测拉取 main 分支源码核对）

参考：`https://github.com/RVC-Boss/GPT-SoVITS`（README + 以下文件）

### 2.1 推理：参考音频条件化，不是只靠 speaker id

`GPT_SoVITS/TTS_infer_pack/TTS.py`：

- `set_ref_audio(ref_audio_path)` 同时做三件事：
  - `_set_prompt_semantic`：用 cnHuBERT 提取参考音频 SSL 特征，再经 `vits_model.extract_latent`
    得到 **prompt_semantic（25Hz 语义 token）**；
  - `_set_ref_spec`：提取参考音频的 **refer_spec（频谱/梅尔条件）**；
  - `_set_ref_audio_path`。
- `_set_ref_spec` / `_get_ref_spec` 把参考音频频谱作为 `refer_spec` 传给 SoVITS 解码器；
  `refer_spec`、`prompt_semantic`、`prompt_text` 共同决定音色与韵律。
- v2Pro 还额外用说话人验证模型算 `sv_emb`（`self.sv_model.compute_embedding3(audio_tensor)`）
  注入合成（`TTS.py` 1402-1514 行附近）。
- 所以 GPT-SoVITS **零样本 5 秒参考音频 + 对应文字稿**就能克隆；少样本微调（1 分钟数据）
  只是进一步提升相似度，不是从零学说话人。

### 2.2 预处理：UVR5 分离 → 切片 → ASR → BERT/G2P → HuBERT → VQ 语义

- `tools/uvr5/webui.py`：UVR5 人声/伴奏分离（MDX/VR/Roformer 权重）；
- `tools/slice_audio.py`：`slicer2.Slicer` 按静音切 3~10 秒片段；
- `tools/asr/fasterwhisper_asr.py`：Faster-Whisper / FunASR 中文 ASR 打标；
- `GPT_SoVITS/prepare_datasets/1-get-text.py`：G2P 得到 phones/word2ph，并用
  `chinese-roberta-wwm-ext-large` 提取 **BERT 特征**（保存 `3-bert/*.pt`）；
- `2-get-hubert-wav32k.py`：cnHuBERT 提取 **768 维 SSL 特征**（`4-cnhubert/*.pt`）；
- `3-get-semantic.py`：用 SoVITS VQ 模型 `extract_latent(ssl_content)` 得到 **25Hz 语义 token**
  （`6-name2semantic-*.tsv`）。

### 2.3 训练：GAN + mel + KL + feature matching，两套模型分工

- `GPT_SoVITS/configs/s2.json`（SoVITS）：32kHz、128 mel、batch 32、100 epochs、
  `c_mel=45`、`c_kl=1`、`freeze_quantizer=true`；`s2_train.py` 同时优化生成器/判别器：
  `loss_gen + loss_fm + loss_mel + kl_ssl + loss_kl`，`text_low_lr_rate=0.4`。
- `GPT_SoVITS/configs/s1longer-v2.yaml`（GPT）：20 epochs、512 维、24 层、16 头、
  warmup 1e-5→1e-4、输入 phones + BERT + semantic tokens，prompt semantic 做条件。
- README 明确：**Zero-shot 5s / Few-shot 1 min**；WebUI 内置 UVR5 分离、切片、中文 ASR、标注。

### 2.4 与我们的差异对照

| 能力 | GPT-SoVITS | 之前的 autoloop（错误路线） |
|---|---|---|
| 推理音色来源 | 参考音频 `refer_spec` + `prompt_semantic` + `prompt_text`（每次推理条件化） | 只有 `sid` 一行 256 维 speaker embedding |
| 训练语料 | 100 句克隆语料（10~30 分钟）+ 真声；覆盖音素/韵律 | 6 条真声切片（14~27 秒），无覆盖 |
| 训练目标 | GAN + mel + KL + feature matching + 语义/谱条件 | 只有 mel/STFT + 弱 log-mel 音色代理 |
| 预处理 | UVR5 + slicer + ASR + BERT/G2P/HuBERT/VQ | 已有 UVR5 hook/切片/ASR/筛选，但没用于克隆语料 |
| 验收 | 试听 + 相似度 | 只用 CAM++/F0/LTAS，0.65 误判 PASS |

**根因**：不是“参数没调好”，而是路线错误——用单音色底模的小样本微调去冒充零样本克隆。
项目仓库里其实已有两阶段克隆语料蒸馏实现（`build.py` 的 `two_stage`、`sources.py` 的
`HttpTtsSource`/`IndexTtsSource`），本次已把它重新接回 autoloop。

---

## 3. 本次代码修正

### 3.1 autoloop 接入「克隆语料 → 两阶段蒸馏」路线

文件：`engine/mtts_engine/autoloop.py`

- 新增 `clone_corpus` 配置段：
  - `source.kind` 支持 `gsv`（GPT-SoVITS 官方 `api_v2 /tts`）、`index`（IndexTTS 本地）、
    `dots`、`breeze`（复用 `sources.py::build_source`）；
  - 自动用参考音频（`ref_audio`，缺省取目标数据集第一条参考切片）与参考文本
    （`source.ref_text`，缺省用该切片已有 ASR 转写）调用克隆模型；
  - 按 `CORPUS_TEXTS` 生成 `corpus_size` 句（默认 100 句），落盘 `clone_corpus/`，
    用本地 Paraformer ASR 做内容回验（CER > `asr_gate_cer` 丢弃），缓存 `pairs.json` 复用。
- 两阶段蒸馏：
  - 阶段 1：克隆语料 + 真声锚点，`melo_finetune(epochs=stage1_epochs, lr=training.lr, freeze_dp=False)`
    学习克隆分布与覆盖；
  - 阶段 2：真声 ×2 + 克隆语料等距抽稀（防遗忘），`resume_g_pth=阶段1权重`、
    `freeze_dp=True`、`freeze_emb=True`（可配）、`lr×0.5`、`epochs=stage2_epochs`；
  - 之后沿用原有导出、契约修复、组包、sherpa-onnx 同引擎验证与诊断循环。
- **real-only 代码已删除**：`autoloop` 现在必须配置 `clone_corpus`；未配置时会直接报错并提示
  启动 GPT-SoVITS api_v2 / IndexTTS（实测该错误路径 4.4s 快速失败，不产出伪达标包）。
  不再保留 `allow_real_only` 开关，避免再次误用。

### 3.2 修复评估口径（不再让 0.65 误判 PASS）

- 参考始终使用**完整目标语料**计算；`training.max_clips` 只限制训练抽样。
- `_prepare_reference` 计算 **参考切片自一致余弦 `self_cos`**（例如 14.67s 素材为 0.74）。
- 声纹门禁改为：
  `floor_cos = max(0.64, speaker_cos_self_ratio × ref_self_cos)`，默认比例 **0.90**。
  即克隆模型要逼近“参考切片自身一致性”上限，而不是只过 0.64 底线。
- 报告显式记录 `route`（`two_stage_clone` / `real_only`）、克隆来源、参考自一致余弦，
  并在 `real_only` 报告头部打印警告。
- 仍保留客观指标，但**最终验收必须加人耳盲听**；客观指标通过不代表“肉耳听不出来”。

### 3.3 配置更新

- `engine/configs/auto_loop_target_voice.json`：强制克隆语料路线，
  `clone_corpus.enabled=true`（默认 GSV `http://127.0.0.1:9880/tts`），
  `stage1_epochs=120`、`stage2_epochs=32`、`allow_material_limited_pass=false`。
- `engine/configs/auto_loop_multi_speakers.json`：每个说话人同样走克隆语料两阶段蒸馏
  （`ref_audio` 自动取该说话人第一段切片，`ref_text` 自动取对应转写）。

---

## 4. 正确用法

### 4.1 启动 GPT-SoVITS 克隆服务（示例）

按官方仓库部署并准备预训练权重后：

```bash
python api_v2.py -a 127.0.0.1 -p 9880 -c GPT_SoVITS/configs/tts_infer.yaml
```

（本机无 GPU、无 GPT-SoVITS/IndexTTS 权重；本机 CPU 方案见 §4.4 ZipVoice。
IndexTTS 则把 `clone_corpus.source.kind` 改为 `index` 并配置本地权重目录。）

### 4.2 准备目标素材（多说话人场景）

```bash
python -m mtts_engine prepare-dataset --spec-file engine/configs/real_voice_dataset_a028_multi.json
```

### 4.3 运行修正后的闭环

```bash
# 单音色（参考数据集第一条切片作为 ref_audio/ref_text 自动传入）
python -m mtts_engine autoloop --spec-file engine/configs/auto_loop_target_voice.json

# 多说话人批量
python -m mtts_engine autoloop-multi --spec-file engine/configs/auto_loop_multi_speakers.json
```

如果参考切片不是你想要的目标说话人，请在配置里显式指定：

```json
"clone_corpus": {
  "enabled": true,
  "source": { "kind": "gsv", "endpoint": "http://127.0.0.1:9880/tts", "ref_text": "参考音频逐字文字稿" },
  "ref_audio": "path/to/target_ref_5to10s.wav",
  "corpus_size": 100
}
```

### 4.4 本机 CPU 可行方案：sherpa-onnx ZipVoice 零样本克隆 + 两阶段蒸馏（已实跑）

本机无 GPU，选用 sherpa-onnx 官方 **ZipVoice**（`sherpa-onnx-zipvoice-distill-int8-zh-en-emilia`，
109MB + `vocos_24khz.onnx` 52MB + `lexicon-en-us.txt`）作为克隆语料源：
它是参考音频 + 参考文字稿条件化的零样本克隆模型，CPU 可跑（实测 8 线程 RTF≈1.3）。

模型下载后放在 `C:/Users/30264/Desktop/MultiTTS-Studio/models/zipvoice/`：
- `sherpa-onnx-zipvoice-distill-int8-zh-en-emilia/{tokens.txt,encoder.int8.onnx,decoder.int8.onnx,lexicon.txt}`
- `vocos_24khz.onnx`
- `lexicon-en-us.txt`

配置：`engine/configs/auto_loop_zipvoice_cpu.json`（目标 A028 `speaker_02`，参考 5s 切片
`ref-A028-457.wav`，20 句克隆语料，阶段 1=8 epochs、阶段 2=3 epochs，CPU 总耗时 **629s ≈ 10.5 分钟**）。

```bash
export PYTHONPATH=engine
export MTTS_DATA_DIR=C:/Users/30264/Desktop/MultiTTS-Studio
python -m mtts_engine autoloop --spec-file engine/configs/auto_loop_zipvoice_cpu.json
```

**实测结果（A028 speaker_02，目标参考 265.72s / F0 252.82Hz / 参考自一致 cos=0.6642）**

| 对象 | 声纹 cos | F0 差 | LTAS | CER 中位/均值/最大 | 底噪 | 结论 |
|---|---|---|---|---|---|---|
| 底模基线 | 0.1352 | — | — | — | — | — |
| **ZipVoice 克隆语料（20 句/72s）** | **0.8524** | +0.13 半音 | 2.38 dB | 0.0 / 0.006 / 0.062 | — | 克隆源质量高 |
| **两阶段蒸馏离线包（20 句+8 真声锚点，8/3 epochs）** | **0.6562** | +0.38 半音 | **3.06 dB** | 0.0 / 0.0697 / 0.1818 | −81.65 dBFS | 7 项门禁过 6 项，仅 LTAS 3.06 比 3.0 超 0.06 |

- 离线包已产出：`dist/zipvoice-cpu-test/final/package.zip`（157MB）；模型目录
  `dist/zipvoice-cpu-test/iter_01/model/`；报告 `dist/zipvoice-cpu-test/report.md`。
- 报告 `route=two_stage_clone`，声纹门禁 `cos=0.6562 ≥ 0.64`（底模 0.1352，提升 +0.5210）。
- 唯一未过项 LTAS=3.06 dB（门槛 3.0）；autoloop 诊断动作为 `training.speaker_loss_weight=0.75`
  （本次 `max_iterations=1` 未继续重训）。
- 试听对比样例（供人耳判断，不做自动结论）：`dist/zipvoice-cpu-test/listen/`
  - `target_reference_5s.wav`：目标真人参考
  - `zipvoice_clone_今天天气很好.wav`：ZipVoice 零样本克隆（同句）
  - `final_distilled_今天天气很好.wav`：两阶段蒸馏离线包合成（同句）
  - `zipvoice_corpus_zv0000.wav`：克隆语料样例

**可行性结论**：CPU 路线已打通（克隆语料生成 → 两阶段蒸馏 → 导出 → 组包 → 同引擎验证，
总耗时约 10.5 分钟）。ZipVoice 克隆源本身相似度 0.8524/音高 0.13 半音/LTAS 2.38/CER 0.006，
证明「克隆语料 + 两阶段蒸馏」方向有效；本次蒸馏仅用 20 句 + 8/3 epochs，最终模型 0.6562
仍有提升空间——生产配置（100 句 + 120/32 epochs）需要更长时间（建议 GPU），且最终是否
“肉耳听不出来”必须由人耳盲听 `listen/` 样例确认。

---

## 5. 已做的验证与未验证项（诚实边界）

**已验证**

- 代码编译通过；
- 未配置克隆语料时会快速报错阻止构建（4.4s），real-only 代码已删除；
- 用缓存克隆语料（模拟 14 条）跑通两阶段蒸馏完整路径：阶段1 19 条 → 阶段2 15 条
  （真声×2 + 克隆抽稀 5）→ 导出 → 组包 → 同引擎验证 → 报告 `route=two_stage_clone`
  （toy 2 epochs 指标不达标属预期）；
- 参考自一致余弦计算与声纹门禁抬高生效（14.67s 素材 self_cos=0.74 → 门槛 0.666）；
- **本机 CPU 真实克隆链路已实跑**：ZipVoice 零样本克隆生成 20 句语料（cos 0.8524 /
  F0 0.13 / LTAS 2.38 / CER 0.006）→ 两阶段蒸馏 → 组包 → 同引擎验证，总耗时 629s；
  最终包 cos 0.6562、F0 0.38、CER 0.0697、底噪 −81.65dBFS，仅 LTAS 3.06 略超 3.0。

**未验证（本机环境不具备）**

- 本机没有 GPT-SoVITS 服务/IndexTTS 权重与 GPU，未在本机实跑 GSV/IndexTTS；
- CPU 演示只用了 20 句克隆语料 + 8/3 epochs，未跑生产级 100 句 + 120/32 epochs；
- 未做真人盲听验收；最终“肉耳是否听不出来”需人耳对比 `dist/zipvoice-cpu-test/listen/`
  中的目标真人 vs 克隆 vs 蒸馏样例，而不是只看 CAM++。

---

## 6. 对旧产物的处置（已执行）

- `dist/a028-packages/`、`dist/real-voice-run/`、`dist/validation-target/` 已删除；
  旧 real-only 模型/离线包/验证报告不再存在。
- 旧文档 `docs/格式兼容性验证报告-2026-12-16.md`、
  `docs/离线语音包全自动闭环工作流-2026-12-16.md`、
  `docs/多说话人音频分拣与批量离线包-2026-12-17.md` 已删除。
- `build/` 下旧测试目录、`imports/真实音色`、临时脚本/日志/venv/测试模型已清理；
  用户上传的 `C:/Users/30264/Music/A028.mp3` 保留。
- 旧 A028 预处理分拣结果（`dist/a028-curated/`）与 curated 数据集仍然有效：
  3 位达标说话人的切分、文本、清洗结果可直接作为新路线的真声锚点数据。
- 官方底模 `dist/melo-44k-zh_en/`、`dist/MeloTTS-44k-ZH.zip` 与 `dist/validation/`
  保留（属于官方底模导出保真验证，不是 real-only 克隆产物）。
