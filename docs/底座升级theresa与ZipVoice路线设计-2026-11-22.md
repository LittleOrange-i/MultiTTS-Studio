# 底座升级 theresa 与 ZipVoice 路线设计（2026-11-22）

> 背景：现用底座 `vits-aishell3.onnx`（k2 官方 aishell3）为 **8 kHz**，交付音轨带宽
> 物理上限 4 kHz（奈奎斯特），是"合成音比 corpus 原声低沉、闷（捂耳朵感）"的根本
> 原因。经确认（用户拍板），采用两级方案：P0 换 theresa 底座（adapt 路线 + 交付），
> P1 自训 22050 底座恢复 finetune；ZipVoice 路线本轮做 PoC 探测 + 设计。

---

## 1. 结论速览

| 事项 | 结论 |
|---|---|
| 新交付底座 | `csukuangfj/vits-zh-hf-theresa`：**22050 Hz / 804 说话人 / 122 MB**，带宽上限 4→11 kHz |
| adapt（声纹适配）路线 | ✅ 端到端冒烟测试通过（真实 theresa.onnx：手术→前端→合成→bake→复载） |
| finetune（微调转译）路线 | ❌ theresa 结构不兼容（见 §2 审计），build 自动**如实降级**为 adapt；恢复需自训 22050 底座（§5） |
| ZipVoice 零训练路线 | ❌ 端侧 MultiTTS 1.8.3 的 `libsherpa-onnx-jni.so` **无 zipvoice**（静态探测 0 命中），路线挂起（§4） |
| 包体积代价 | 29 MB → 122 MB（约 4 倍），换 11 kHz 带宽 |
| license 风险 | theresa 仓库**未标 license**；研究/个人分发低风险，商用前需确认 |

## 2. theresa 兼容性审计（实测，reconstruct.py 产出）

**兼容项（adapt 路线全绿）**：

- 输入签名与现用模型**逐字一致**：`x / x_length / noise_scale / length_scale / noise_scale_w / sid`；
- `model.emb_g.weight [804, 256]` —— 图手术（提成 graph input → 注入第 805 行 → bake 回
  initializer）直接可用；
- metadata 齐全：`sample_rate=22050`、`n_speakers=804`、`add_blank=1`、`jieba=1`、
  `punctuation=", . ! ? - ~ …"`；
- 词表对齐：`enc_p.emb.weight [52, 192]` == `tokens.txt` 条数（52）。

**不兼容项（finetune 被审计拦截，逐项）**：

1. `dec.conv_pre` 卷积核 **7** ≠ vendor models.py 写死的 **5**（config 无此字段）；
2. 解码器上采样通道逐层减半 `[256,128,64,32]` ≠ vendor 的 `[512,512,256,32]`
   （rates [8,8,2,2]）；
3. flow 卷积核 **1** ≠ vendor 写死的 **5**；
4. 推理图**不含 enc_q**（后验编码器）—— VITS 训练必需，权重无从重建。

（metadata `comment=hf-vits-models-doom`：theresa 是另一 VITS 变体，非 vits_chinese 配方。）

## 3. 文本前端：sherpa 两种 token 约定（TextFrontend 双模式）

sherpa 中文加载器对 `sil` / `eos` / `#0` 全部**条件写入**（tokens 里没有就跳过）：

- **legacy**（aishell3 系）：tokens 含 `sil`/`eos`/`#0` —— 句首 sil、句末 eos、
  标点写 pad、按句切分（原行为，不变）；
- **plain**（theresa 系，52 元素表：拼音字母 + IPA + 声调箭头 ↑↓→ + 标点）：
  整段平铺不切句；标点写 tokens 里**自己的 id**（全角 `，` 等无 token 的跳过）；
  `add_blank=1` 时整段插 blank（id 0 = `_`）；**带 `dict/` 目录即走 jieba 分词
  路径**（端侧实测内置 cppjieba：.so 中 jieba 32 处引用）——前端词优先、
  词级 OOV 逐字回退，`jieba` 包缺失时自动退回逐字并告警。

模式按 tokens.txt 内容自动识别，训练/探针/交付与手机端同一套规则。

## 4. ZipVoice PoC（端侧静态探测，2026-11-22）

对 MultiTTS 1.8.3 APK 提取的 `libsherpa-onnx-jni.so`（4.6 MB）做符号/字符串探测：

| 关键词 | 命中 | 含义 |
|---|---|---|
| `zipvoice` / `ZipVoice` / `zipvoice_distill` | **0** | 端侧不支持 ZipVoice |
| `kokoro` / `matcha` / `kitten` / `vocoder` | 25 / 19 / 20 / 9 | 支持 VITS/Matcha/Kokoro/Kitten |
| `jieba`（cppjieba 词典路径） | 32 | theresa 分词路径可用 |
| `pocket` / `supertonic` | 0 | 不支持 |

**判定**：sherpa-onnx 上游已有 ZipVoice（`sherpa-onnx-zipvoice-distill-int8-zh-en-emilia`，
端侧零样本克隆、CPU RTF≈1.0），但端侧捆绑版本早于该支持。**路线挂起**，启用条件
二选一：① MultiTTS 升级其内置 sherpa-onnx；② 自建播放器。届时包型 = 模型 + 用户参考
音频 + prompt 文本（零训练），与蒸馏路线并行。

## 5. P1：自训 22050 底座（恢复 finetune 的正解）

用 vendor vits_chinese 配方重训，全部契约（符号表/lexicon/前端/手术/导出）不变：

1. `config.json` 改 `sampling_rate: 22050`、`mel_fmax: 11025`（filter/hop/win
   1024/256/1024、80 mel 维持原版 VITS 标准）；
2. AISHELL-3 原始 44.1 kHz 降采样到 22050 训练 174 人（上游三大模型语料 24k/32k
   → 22050 几乎无损；→ 8000 则丢 4–12 kHz，是旧底座的巨损）；
3. 训练后用 `export_onnx_aishell3.py` 导出（6 输入签名 + metadata），与
   `G_*.pth`/`config.json` 同仓发布（HF 新仓库），download.rs 指回新仓库 ——
   **finetune / adapt / 交付三条路全部自动恢复**（发现逻辑已按 `G_*.pth` 通配）；
4. 成本：4060 8GB 约 2–4 周（8k 版 T4 两周 × 帧率 2.75）；可先出 200–300k 步可用版。

## 6. 本轮代码变更清单

| 文件 | 变更 |
|---|---|
| `src/src-tauri/src/download.rs` | 底座仓库 → theresa；「补齐微调训练权重」给出说明性报错（含路线指引） |
| `engine/mtts_engine/vits.py` | TextFrontend 双模式（plain/jieba 词优先 + OOV 逐字回退）；VitsModel 输入签名自适应（x/tokens、独立/打包 scales）；metadata 缺 sample_rate 告警 |
| `engine/mtts_engine/build.py` | 底模发现文案通用化；语料锚定基准 `model_sr` 跟随底模采样率（原写死 8000）；finetune 不可用时**如实降级** adapt（构建日志说明） |
| `engine/mtts_engine/finetune.py` | `finetune()` / `export_full_onnx()` 词表参数化 `vocab_size`（缺省 vendor 行为不变） |
| `engine/mtts_engine/reconstruct.py` | **新增**：底座结构审计器 + 条件重建器（theresa 被精确拦截，产出逐项差异） |
| `engine/requirements.txt` | + `jieba>=0.42`（plain 底模分词前端） |

**验证记录**：4 个 Python 文件 `py_compile` 通过；`cargo check` 通过；端到端冒烟测试
通过（804 人加载 → 手术 → plain+jieba 前端 241 token（blank 占比 50%，与 add_blank=1
一致）→ 合成 4.06s 有效波形 RMS 0.12 → bake 交付态 805 人 → 复载合成 1.32s RMS 0.13）。

## 7. P0 验收清单（需要用户操作）

1. 引擎中心重新下载「离线语音包」权重（theresa 仓库，约 122 MB + 前端资源）；
2. 用现有 `engine/ab_synth_params.py` + `engine/diagnose_voice_match.py` 对同一 corpus
   做 AB 对比：**带宽/明亮度、声纹余弦、CER 三项应全面优于旧 8k 底座**；
3. 打一个完整包，真机试听对比旧包 —— 预期"捂耳朵"听感消除；
4. **端侧分词对齐探针**（本轮唯一未闭环项）：多音字句（如"的/了/地"上下文）真机试听，
   若发音异常，把 TextFrontend `_plain_ids` 的词级 OOV 逐字回退改为整词跳过再对比。

## 8. 风险与未决项

- **license**：theresa 仓库未标 license，商用分发前需确认（研究/个人分发风险低）；
- **端侧 jieba OOV 行为**：cppjieba 为端侧定制编译（上游 lexicon.cc 无 jieba 路径），
  词级 OOV 是跳过还是逐字回退无法从 .so 静态还原 —— 见 §7.4 探针；
- **混合目录**：历史 aishell3 下载残留与 theresa 同目录时，发现逻辑取最大 ONNX +
  最新 tokens/lexicon（同名覆盖后一致）；构建期交付态回归会拦截错配组合；
- **包体积**：122 MB/包（旧 29 MB），对分发渠道的影响需产品侧确认。

## 9. 追加修复：交付态电平标尺错配（2026-11-22 晚，首次真实构建暴露）

**现象**：首次 theresa 构建在交付态回验被拦 —— 输出 RMS 0.13 vs 参考电平 0.016
（±3 倍带 0.005~0.048）全超，报"模型可能已损坏"。

**根因**：不是损坏。电平门槛的标尺是参考/语料录音的实测 RMS（设计给 **finetune**
路线：训练数据被响度归一到语料电平，正常收敛必然在带内）；**adapt 不训练**，交付
模型保持底座本底电平（theresa 实测 0.12，常规语音响度），参考录音又录得很安静
（0.016 ≈ −36 dBFS），结构性出带。

**修复**（build.py `_delivery_probe`，与可懂度回验的"底模本底校准"同思路）：

- 电平标尺分层：**adapt/match 路线用底模同文本本底 RMS**（调用点实时测，4 句中位）
  当"模型损坏"标尺；**finetune 保留参考口径**（训练归一化语义不变）；
- `ref_rms` 降级为**不阻断的电平诊断** warning（如"交付电平比参考录音高 +18 dB，
  底座本底 vs 参考录音，端侧播放音量可调"）；
- 顺带修正门条件用错变量的 bug（band 判定由 `ref_rms<=0` 改为 `yard<=0`）。

**验证**（真实 theresa 模型）：旧标尺精确复现 12 条失败 → 新标尺 12/12 通过；
标尺收紧模拟坏模型电平时拦截正常（保护能力不丢）。
