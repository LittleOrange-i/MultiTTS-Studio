# 离线音色引擎（`engine/mtts_engine`）

把**一段参考音频**（或某一 TTS 引擎的音色）变成 sherpa-onnx 可加载的 VITS 模型目录，
交给 Rust 侧 `packager` 组装成 MultiTTS 1.8.3 可导入的离线语音包。

这一层补上的是项目此前完全缺失的中间环节：
`WizardView` 原来在 Step 4 让用户**手选一个已经存在的模型目录**，
上传的音频与 zip 里的 `model.onnx` 之间没有任何数据通路。

---

## 1. 原理：为什么能"从 17 秒音频做出一个音色"

官方 `vits-aishell3.onnx`（AISHELL3，中文，**174 说话人 / 8 kHz**）里
`model.emb_g.weight` 是一个 **[174, 256] 的裸 ONNX initializer**，
`Gather(sid)` 从中取一行作为全局说话人条件。因此可以：

1. 用 WavLM-SV 声纹编码器，从参考音频提取目标声纹；
2. 让底模为每个 sid 合成同一句校准文本，得到 174 个「说话人向量 ↔ 声纹」样本；
3. 取最相似的 K 个 sid 作基，**每一轮都真实合成音频、真实计算声纹余弦**，
   黑盒优化出一个新的 256 维说话人向量；
4. 把它烘焙成第 **175** 行，改 metadata `n_speakers=175`，产出 `model.onnx`；
5. `config.yaml` 里 `speakerId = "174"`，手机端 sherpa 引擎即可发音。

开发期把该 initializer 提升为 **graph input**（`vits.py::VitsModel`），
单次会话内可反复替换整张说话人表，260 次实测优化只需约 3 分钟。

> **诚实边界**：这是「在底模音色空间里求最贴近的点」，**不是零样本语音克隆**。
> 17 秒音频不足以训练一个声纹模型；相似度上限由 AISHELL3 底模决定。
> 要突破上限需要 `finetune` 路线（见 §5）。

---

## 2. 快速使用

```bash
# 探测环境（Python 依赖 / GPU / ffmpeg / 底模）
python -m mtts_engine probe --data-dir "C:/Users/LY/Desktop/MultiTTS-Studio"

# GPU 推理诊断（CUDA 13 / 驱动 / DLL / torch 主版本 + 下载链接）
python -m mtts_engine gpu-check          # 人读报告
python -m mtts_engine gpu-check --json   # 与 probe 同源的 JSONL

# 列出四种音色来源的可用性（不伪造"都能用"）
python -m mtts_engine sources --spec '{"source":{"kind":"reference"}}'

# 生成模型目录
python -m mtts_engine build --data-dir "<数据目录>" --spec-file build.json

# 用交付态模型合成一句试听
python -m mtts_engine synth --spec '{"model":"<模型目录>/model.onnx","sid":174,"text":"今天天气很好","out":"preview.wav"}'

# 真实人声数据集：净化 → VAD 切片 → Paraformer-zh 转写
# 输出 reference/*.wav（PCM_16/44.1k/mono）+ transcripts.jsonl/.tsv + report.json
python -m mtts_engine prepare-dataset --data-dir "<数据目录>" \
  --spec-file engine/configs/real_voice_dataset.json
```

`build.json` 示例：

```json
{
  "mode": "adapt",
  "voice_code": "shala",
  "data_dir": "C:/Users/LY/Desktop/MultiTTS-Studio",
  "work_dir": "C:/Users/LY/Desktop/MultiTTS-Studio/build/shala",
  "ref_audio": "C:/Users/LY/Music/音频剪切1105205538.mp3",
  "source": { "kind": "reference" },
  "iterations": 200,
  "top_k": 8,
  "include_rule_far": true
}
```

输出 `<work_dir>/models/<voice_code>/`：`model.onnx` + `tokens.txt` + `lexicon.txt`
+ `*.fst` + `rule.far`，以及 `<work_dir>/model_meta-<code>.json`（sid / 采样率 / 评分）。

| 模式 | 说明 | 耗时 | 是否改 ONNX |
|---|---|---|---|
| `match` | 直接采用底模最相似的 sid | ~1 分钟（首次建声纹库） | 否 |
| `adapt` | 求解专属第 175 个音色 | 3–5 分钟 | 是 |
| `finetune` | **当前 UI 唯一使用的路线**：三大模型合成带转写语料 → VITS 微调 → 完整导出 | 见向导三档位（20 分钟~6 小时） | 是（重训练） |

> ⚠️ **2026-11-07 路线裁定**：`match`/`adapt` 虽能跑通，但实测音色质量不达标
> （8k 底模音区上限 + 度量无区分度），已按用户要求**从 UI 下线**；
> 离线包制作只走 `finetune`（三大模型转译）。详见
> `docs/开发文档-未实现功能与开发计划.md` §2 与记忆文档 2026-11-06 第五轮。

所有进度走 stdout 的 **JSONL**（`{"type":"stage|progress|log|done|error",...}`），
Rust 侧 `voice_builder.rs` 逐行翻译成 Tauri Channel 事件。

---

## 2.5 参考音频自动降噪（2026-11-12 新增，**默认开启**）

**结论：IndexTTS-2.5 不具备自动降噪能力。** 官方 `indextts/infer_v2_5.py` 的
`_load_and_cut_audio()` 只做 `librosa.load` + 15 秒截断；参考音频被直接送进
wav2vec2-BERT（音色条件）、CAMPPlus（全局 style）、`ref_mel` 与情感编码器，
`infer()` 也没有任何 `denoise` / 语音增强参数（网上流传的 `denoise=True` 会
被当作 `generation_kwargs` 透传给 GPT 生成，官方源码无对应实现）。

因此**参考音频里的背景声会被当作音色的一部分克隆进结果**。本机实测：

| 文件 | 噪声底 | SNR | 削波 |
|---|---|---|---|
| `御姐 (1).wav`（含持续背景声的原始参考） | -40.8 dBFS | 32.0 dB | 0% |
| 用它合成的试听样例 | **-26.8 dBFS** | **23.4 dB** | **3.4%** |
| 换成干净参考（素材库切好的 3~10 秒人声）后合成的样例 | **-90.4 dBFS** | 71.8 dB | 0% |

即噪声被模型放大约 14 dB，而不是声码器固有缺陷。

### 替代方案与本项目的默认启用方式

`mtts_engine/denoise.py`（纯 numpy + scipy + soundfile，**零新增依赖**）：

1. **克隆前净化参考音频**（关键）：去直流 → 插值修削波 → 70 Hz 高通 →
   STFT 时变噪声谱（每频点每 0.8s 的 40 分位）→ Wiener 型软增益 → ISTFT；
2. **产物后处理**：同一套算法用更保守参数 + 峰值保护，去掉低频轰鸣、直流与硬削波；
3. **喘息/换气抑制**（2026-11-12 追加）：帧级谱平坦度 + 过零率 + 自相关周期性 +
   谱质心，识别「长时（≥0.13s）、非周期、低过零率（<0.30）」的独立气声事件，
   平滑衰减 **-24 dB**；`zcr` 门限专门放过 /s/ /sh/ /x/（实测擦音 zcr 0.31~0.60、
   时长 < 0.13s）。句首句尾的气声连同静音一起裁掉，避免「先喘一口再说话」；
4. **分段响度对齐**（2026-11-12 追加，仅产物）：IndexTTS 按标点分段合成，
   段间电平实测能差 7.7 dB（听感=「声音忽高忽低」）。按语音段（要求周期性，
   气声不算段）取 75 分位电平，对齐到各段中位数，**限幅 ±6 dB、60 ms 平滑**，
   段内音节起伏与句末自然衰减都保留；
5. **EQ 后收尾**（`post_clean_wav`）：音色对齐是静态滤波，各段频谱不同会被
   重新拉开电平（实测残留 5.5 dB），个别气声也可能 EQ 后才进入可闻区
   （实测残留 0.26 s）。因此 EQ 之后再跑一遍「气声 + 分段对齐」，不重复谱门。

实测净化后参考音频噪声底 **-40.8 → -62.4 dBFS（+21.5 dB）**，活跃语音段
100–4000 Hz 谱形状相关 0.998；对旧样例做后处理可把削波 3.4% → 0%。

喘息/音量修复实测（用用户反馈的两份样例直接跑输出档）：

| 样例 | 问题 | 处理前 | 处理后 |
|---|---|---|---|
| `81cb…wav` | 句首 0.41s + 句间 0.21s 换气 | 气声 −15.6 dBFS、谱平坦度 −3.4 dB | 气声 −24 dB、首尾裁掉 0.70s/0.24s，噪声底 −81.5 → −97.3 dBFS |
| `d2a1…wav` | 分段电平跳变 | 段电平极差 **7.7 dB**（−5.2 / −8.3 / −12.9） | 极差 **0.0 dB**（−3.1 / 0 / +4.6 dB 增益），削波 0% |
| 最终交付样例（真实 GPU 重跑，5 候选择优） | 0.29s 换气 + EQ 后电平回弹 | 段电平极差 10.7 dB、EQ 后又拉开 5.5 dB | 气声 0 段、极差 **0.0 dB**、音色包络差 **2.05 dB**、F0 **−0.28 半音**、噪声底 −71.6 dBFS、削波 0% |

> 极差 0.0 dB 是同一遍处理内的读数；事后拿产物重新检测，残余 0.6~1.3 dB，
> 全部落在 `min_gain_db=1.0` 死区内（复跑增益全为 0.0 dB、波形逐点不变），
> 说明对齐是幂等的，不会越处理越偏。
>
> 电平门限用 `gate-18 dB`：句尾那口轻气声实测只比门限低 8 dB，用 `gate-8` 会漏；
> 擦音（zcr>0.30）与耳语/语气声（平坦度<−8.5 dB）由另两个判据拦住，不会误杀。

接入点（都默认开启，无需手工配置）：

| 链路 | 文件 | 行为 |
|---|---|---|
| 试听预览 | `src/src-tauri/src/runtime.rs::INDEX_ENTRY_SCRIPT` | `--engine-dir` 定位模块；合成前生成 `.ref_clean.wav` 作为 `spk_audio_prompt`；产物落盘后原地后处理；音色 EQ 后再跑 `post_clean_wav`；日志打印 `[mt] denoise / post clean` 的气声段、电平极差与噪声底 |
| 离线包语料 | `engine/mtts_engine/sources.py::INDEX_BATCH_SCRIPT` | 每批只净化一次参考音频，每条语料 `.part.wav` 落盘前做同样后处理 |
| 模块分发 | `runtime.rs` 的 `include_str!("../../../engine/mtts_engine/denoise.py")` | **单一源码**：编译期内嵌，安装/合成时自动写到运行时 `src/pytorch-tts-py310/mtts_denoise.py`，打包态不依赖仓库 `engine/` 目录；入口脚本按同目录候选加载，旧版二进制也能生效 |
| 开关 | `settings.json` → `denoise_enabled`（默认 `true`） | 设置页「音频处理 → 参考音频自动降噪」；环境变量 `MTTS_DENOISE=0/false/off/no` 可临时覆盖（CLI / 排障）。细项单独关：`MTTS_BREATH=0`（喘息抑制）、`MTTS_LEVEL_EVEN=0`（分段响度对齐） |

单独使用：

```bash
python engine/mtts_engine/denoise.py 原始.wav 降噪后.wav --stage reference
python engine/mtts_engine/denoise.py 合成.wav 优化后.wav --stage output
MTTS_DENOISE=0 python -m mtts_engine build ...   # 完全不降噪
```

> 注意：谱门能显著抑制稳态背景声，但**无法替代干净的录音**。参考音频若带
> 很强的背景音乐/混响/多人声，仍应优先换用 3~10 秒纯净人声。

---

## 2.6 音色对齐（2026-11-12 新增，**默认开启**）

### 为什么「降噪干净了还是不像」

零样本克隆只把参考音频编码成条件向量，生成段的**频谱包络仍会向模型先验回归**，
再叠加 GPT 段 `do_sample=True` 的采样随机性。同一参考、同一文本实测：

| 指标 | 原始参考 | 生成样例 | 偏差 |
|---|---|---|---|
| 中位 F0 | 289 Hz | 247 Hz（另一次 283 Hz） | **-2.4 半音 / 随机漂移** |
| 300–800 Hz（厚度） | 14.2 dB | 9.3 dB | **-4.9 dB** |
| 800–1600 Hz（饱满度） | 5.9 dB | 3.4 dB | -2.4 dB |
| 3–10 kHz（明亮度） | -2.2 / -5.2 dB | -1.2 / -4.1 dB | 偏亮 |
| 频谱质心 | 2855 Hz | 3344 Hz | +489 Hz |

对照实验：净化后的参考音频与原始参考的包络相关 **0.9969**、RMS 差 0.45 dB
—— 说明降噪没有削掉音色，**音色偏移来自模型生成本身**。

### 实现（`mtts_engine/timbre.py`，零新增依赖）

1. **候选择优**：连续合成 3 个候选（`MTTS_TIMBRE_CANDIDATES` 可调），
   按 `1/3 倍频程包络 RMS 差 + 0.8×|F0 半音差|` 打分取最优，压掉音区随机漂移。
   **不显式设随机种子** —— 实测固定种子会让 3/3 候选整体偏离参考音色
   （包络差 >5 dB），而模型权重初始化后的自然 RNG 状态产出明显更贴近的基线；
   连续多次 `infer` 顺序消耗 RNG 就足以产生不同候选。
   `IndexTTS2` 会缓存音色条件，额外候选只多跑 GPT/CFM 段（单卡约 +7s/候选）。
2. **零相位静态 EQ**：**每个候选先做对齐再评分**（保证评分对象是最终波形），
   以净化参考的有声帧长期平均谱为目标，做 `strength=1.0`、
   **限幅 ±4 dB**、1/3 倍频程平滑、80 Hz 以下与 9 kHz 以上收敛到 0 dB 的频响校正。
   整段 FFT 乘实增益实现：零相位、无分块拼接伪影、
   **不改基频/时长/相位**，也不会放大高频嘶声。
3. 参考目标用净化后的副本（背景声已去掉、音色包络保持），避免把 BGM 谱形状
   误当成音色目标。

### 实测（同一参考、同一试听文本，真实 GPU 端到端）

| 指标（对原始参考） | 优化前新样例 | 优化后 | 改善 |
|---|---|---|---|
| 1/3 倍频程包络 RMS 差 | 3.57 dB | **1.84 dB** | -48% |
| 包络相关 | 0.911 | **0.980** | ↑ |
| F0 偏差 | -2.71 半音 | **-1.36 半音** | 减半 |
| 频谱质心偏差 | +371 Hz | **+1 Hz** | 消除偏亮 |
| 300–800 Hz（厚度）偏差 | -1.39 dB | **+0.38 dB** | 补齐 |
| 800–1600 Hz（饱满度） | -0.81 dB | **-0.04 dB** | 对齐 |
| 3–8 kHz（明亮度） | +2.34 dB | **-0.83 dB** | 收敛 |
| 噪声底 / 削波 | -86 dBFS / 0% | **-77.7 dBFS / 0%** | 无新增失真 |

> 噪声底略升是低频补齐 3 dB 所致，仍远优于「有背景声」的 -40 dBFS；
> 静态限幅 EQ 是线性零相位滤波，不产生梳状/音乐噪声，波形相关 0.98 量级。

### 默认启用方式

| 位置 | 行为 |
|---|---|
| `settings.json` → `timbre_match_enabled`（默认 `true`） | 设置页「音频处理 → 音色对齐」开关；向导第 2 步显示状态徽标 |
| 环境变量 | `MTTS_TIMBRE_MATCH=0/false/off/no` 关闭；`MTTS_TIMBRE_CANDIDATES=1..5` 调候选数（默认 3） |
| 试听 `INDEX_ENTRY_SCRIPT` | `--timbre-match` + `--candidates`；每候选先 EQ 再打分，日志输出 `[mt] timbre candidates / pick / EQ` |
| 语料 `INDEX_BATCH_SCRIPT` | 每条语料落盘前以净化参考为目标做同样的 EQ（不做候选择优，避免批量耗时翻倍） |
| 模块分发 | `runtime.rs::include_str!` 编译期内嵌，自动写 `mtts_timbre.py` 到运行时目录 |

单独使用：

```bash
python engine/mtts_engine/timbre.py 生成.wav 参考.wav --score-only   # 只看相似度
python engine/mtts_engine/timbre.py 生成.wav 参考.wav                 # 原地音色对齐
```

> 该优化是「把生成结果的谱形状拉回参考」，不能改变发音内容或基频本身；
> 音区由候选择优解决，避免用变调/共振峰搬移引入失真。

---

## 3. 五大"三大模型制作离线包"的来源

五大来源统一契约 `CorpusSource.generate(texts, ref_audio, out_dir)` → 一批该音色的 wav，
之后走**同一条**声纹 → 说话人求解 → ONNX 链路：

| kind | 实现 | 前提 | 缺失时 |
|---|---|---|---|
| `reference` | 参考音频 VAD 切片；接 ASR（`asr.py`）补转写后**可微调**（2026-11-08 起） | 无（微调需引擎中心下载「语音识别」模型） | 切片仍可用于声纹统计，微调报确切缺失 |
| `gsv` | GPT-SoVITS 官方 api_v2 `/tts`（127.0.0.1:9880） | 本地启动 GSV 服务 | `check()` 返回原因，UI 置灰 |
| `index` | IndexTTS-2.5 本地批量推理（Python 直调） | venv 依赖 + 官方 .pth 权重 | `check()` 给出确切安装步骤 |
| `dots` | dots.tts 本地批量推理（`DotsTtsRuntime.from_pretrained` + `generate()`，SOAR 采样档 steps=10 / guidance=1.2）；权重自包含（model/vocoder/speaker_encoder 三个 safetensors），无辅助模型预检 | venv 依赖 + 官方 soar 权重（魔搭/HF 双镜像） | `check()` 给出确切安装步骤 |
| `breeze` | BreezeTTS-2 官方 `/v1/audio/speech/batch`（multipart，PCM 返回）；支持 Voice Clone（参考音频+文字稿）与 **Voice Design（仅文字描述，零录音）** | 本地 `python -m breeze_infer.api <dir> --port 7860` | 同上 |

`python -m mtts_engine sources` 会真实探测，不显示"点了没反应"的假按钮。

---

## 4. 目录

```
engine/
  requirements.txt
  mtts_engine/
    util.py        JSONL 进度协议 / ffmpeg 定位
    audio_io.py    解码、重采样、8k 带宽对齐、能量 VAD、客观质检
    denoise.py     参考音频/合成音频自动降噪（默认开启，零新增依赖）
    timbre.py      音色对齐：候选择优 + 零相位限幅包络 EQ（默认开启）
    speaker.py     WavLM-SV 声纹（GPU 优先）+ mel 统计降级
    vits.py        ONNX 动态说话人表、文本前端、图手术、资源装配
    adapt.py       声纹库、黑盒优化、交付态独立复验
    sources.py     五大音色来源适配器 + 音素平衡语料
    build.py       总编排
    __main__.py    CLI
  vendor/vits_chinese/   上游 VITS 训练/导出源码（csukuangfj，用于 finetune 路线）
```

---

## 5. 真克隆（`finetune`）路线现状

> **2026-11-22 底座升级**：交付底座已从 `vits-aishell3.onnx`（8 kHz，4 kHz 带宽
> "捂耳朵"上限）换为 **theresa.onnx**（22050 Hz / 804 说话人 / 122 MB，
> `csukuangfj/vits-zh-hf-theresa`）。theresa 是另一 VITS 变体（dec 核 7 / flow 核 1 /
> 无 enc_q），**finetune 在其上不可用** —— 构建时自动如实降级为 adapt 声纹适配路线
> （审计差异见 `mtts_engine/reconstruct.py`）；微调路线恢复需自训 22050 底座
> （ONNX + config.json + G_*.pth 同仓发布），方案见
> `docs/底座升级theresa与ZipVoice路线设计-2026-11-22.md`。ZipVoice 端侧零样本克隆
> 路线经 PoC 探测被端侧 1.8.3 卡死（.so 无 zipvoice），挂起。

要**突破底模音色空间**、做到接近原声，必须：

```
参考音频 → 三大模型 zero-shot 生成 10–30 分钟语料
        → VAD 切片 + ASR 标注 + 8 kHz 重采样
        → 以 G_AISHELL.pth 为预训练，n_speakers=175 微调 VITS
        → export_onnx_aishell3.py 导出 → 组包
```

`vendor/vits_chinese/` 已包含 `models.py` / `train.py` / `export_onnx_aishell3.py`
及 `aishell3/config.json`（`n_speakers:174`、`sampling_rate:8000`、`gin_channels:256`），
本地 `G_AISHELL.pth`（477 MB）也已下载。但：

- `monotonic_align` 是 Cython 扩展，Windows / Python 3.12 需要重编译或改写为纯 PyTorch；
- 上游 `requirements.txt` 锁定 torch 1.6 / numpy 1.18，与现代环境不兼容；
- 训练本身需要 1–3 小时 GPU 与几十分钟语料，无法在交互会话里验证。

因此曾经**不把 `finetune` 暴露成按钮**。2026-11-07 起 `finetune` 已接入三平台向导
「导出离线包」步骤（三档 epochs），成为离线包的唯一制作路线；
剩余缺口（`G_AISHELL.pth` 获取与一次真跑验收）见
`docs/开发文档-未实现功能与开发计划.md` §2。

### 2026-11-08 转译质量修复（"不像试听"的根因）

- **训练目标 bug（P0）**：`build.py` 的 filelist 写死 `sid=0`，而探针/导出/交付包
  全用 `new_sid`（174）—— 新说话人嵌入行整场训练拿不到梯度，语料音色被学进
  "sid=0 方向"，等于一直在验收一个没训练过的槽位。这就是"试听很接近、转译后
  音色不像、音区怎么自动续训都差一截"的根因。已改为 `sid=model.n_speakers`。
- **语料分档扩容**：`CORPUS_TEXTS` 30 → 100 句（数字读法/多音字对/疑问感叹语调），
  档位取 `corpus_size`（极速 30 / 标准 60 / 高质量 100）。历史实验实测高音女声
  （365.9Hz）音区达标需 ≥100 句 + 30~50 epochs；此前 30 句恒 <180s，"语料过短"
  警告几乎必现。
- **真声入训（ASR）**：语料是三大模型的"仿音"，用户参考音频是唯一真声。
  新增 `mtts_engine/asr.py`（sherpa-onnx 离线 Paraformer-zh int8，引擎中心
  「语音识别」条目下载，`sherpa-onnx` 随 TTS 环境 extra_packages 安装）给切片
  补转写，≥2 汉字的切片混进微调集；所有切片并入目标声纹/F0 统计。ASR 未就绪
  只降级为日志，绝不阻断构建。
- **裁定双门槛**：finetune 最终裁定在音区之外加入交付态相似度 z（达标线 2.5），
  成功词改为「微调完成，音区与音色均已达目标」（前端 `verdictOk` 同步）。

### 2026-11-11 第三轮：音色失真根因修复

- **sid 编码**：ONNX metadata `mtts_speaker_id` 改为写入**实际训练行**
  （不再写死 `n_speakers-1`），并在交付态断言与训练 sid 一致；
- **权重契约**：训练/导出前交叉校验 `config.json`、底模 ONNX metadata 与
  `G_AISHELL.pth` 的采样率、谱维度、`gin_channels`、词表、说话人数；权重
  缺失参数直接报错，不再静默保留随机初始化层；
- **文本前端**：按 MultiTTS 内置 sherpa-onnx 的中文规则生成 token
  （标点 `#0`、句末 `eos`+`sil`、空格 OOV、`add_blank` 逐句插 0），
  与手机端逐 token 一致；
- **说话人表**：`emb_g` 读取兼容 `raw_data`/`float_data`/fp16，烘焙时显式
  写回 float32；
- **交付验证**：4 种内容 × 3 档语速检查非静音/时长，并同步导出目录的
  `config.json`（n_speakers/sampling_rate/add_blank）；
- **语料 OOV**：ASR 文本含数字/英文等 lexicon 外字符时整条跳过，
  避免「音频里有、音素里没有」的错位标签污染微调集；
- **组包防错**：Rust 组包层校验调用方传入的 `speakerId` 必须等于 ONNX
  记录的 `mtts_speaker_id`，不一致直接拒绝，避免“能导入但播错音色”。

### 2026-11-11 第四轮：微调训练目标缺陷（"音色完全不符"的真正根因）

上一轮修的是「契约一致性」，但**训练目标本身是错的**，所以产出的仍是坏音色（同一条参考的
交付态相似度 z = **-2.42**，比底模随机配对还差）。本轮逐项定位并修复：

- **KL 损失未归一化（决定性根因）**：`torch.sum(kl_elem * y_mask)` 是 B×192×T 全量求和，
  实测 loss_kl≈1.7e5 占总损失 **99.98%**，KL 梯度是 mel 的 **3369 倍** —— 优化方向几乎全给
  了 `enc_q`/`emb_g`，真正决定音色的解码器只分到 0.03% 梯度，再叠加 `clip_grad_norm_(1.0)`
  等于完全学不动。已按上游 `losses.kl_loss` 的口径补上 `/ sum(z_mask)`；
- **时长损失权重 1e-4**：`l_length` 已除过 `sum(x_mask)`，上游按 1.0 相加；1e-4 让时长预测器
  拿不到梯度、语速韵律完全沿用底模。改为 `DUR_LOSS_WEIGHT = 1.0`；
- **梯度裁剪固定 1.0**：上游对生成器不裁剪；改为 `GRAD_CLIP_NORM = 100.0`（只削热身尖峰）；
- **补上判别器（MPD）+ 对抗 + 特征匹配损失**：此前代码库里 `MultiPeriodDiscriminator` 与
  `losses.py` 的三个损失从未被调用，导致波形电平忽大忽小（实测帧能量变异系数 1.69 → 0.99，
  底模 0.89）。新增 `finetune(use_gan=True)`，`build.py` 透传 `spec["use_gan"]`；
- **交付态电平门槛**：原来只查 `rms > 1e-5`，实测 1/9 电平的坏模型 12/12 项全过；
  `_delivery_probe` 新增 `ref_rms`（目标语料实测电平）×4 倍带宽校验。

实测对照（同一目标音频、同一测试句、同一采样参数）：

| 模型 | 对语料余弦 | 对参考余弦 | F0 中位 | 输出 RMS |
|---|---|---|---|---|
| 修复前产物 | 0.9349 | 0.9548 | 288.5 Hz | 0.0075 |
| **修复后** | **0.9788** | **0.9828** | **347.2 Hz** | **0.0446** |
| 官方底模（参照） | 0.9701 | 0.9757 | 256.0 Hz | 0.0404 |
| 目标 | — | — | 362.3 Hz | 0.0678 |

即修复前**比不做转译的底模还差**，修复后已优于底模并贴近目标；组包自检 9/9 通过。

完整问题定位、审计范围、已证伪假设、验证数据与残留问题见
[`docs/离线语音包技术链路分析报告-2026-11-11.md`](../docs/离线语音包技术链路分析报告-2026-11-11.md) §3/§4/§5。

---

## 6. 已验证结论（2026-11-06，本机）

- 底模：`vits-aishell3.onnx`，174 sid / 8 kHz / opset 13 / 116 MB；`G_AISHELL.pth` 477 MB。
- 参考音频：`音频剪切1105205538.mp3`，17.36 s / 48 kHz 立体声 / 128 kbps。
- ~~`adapt` 实测 0.9139 → 0.9274~~ **作废**：该度量在 8k 底模上无区分度（随机配对余弦
  同样 ~0.90），提升落在噪声带内，结论以 2026-11-06 第五轮诊断为准（底模无法表达该音色）。
- 交付态 `model.onnx`：175 sid / 8 kHz，onnxruntime 加载并合成成功。
- 组包：Rust `packager::pack_offline_package` 用 `speaker_id` / `sample_rate=0`（自动读
  ONNX metadata）产出 zip，并通过 `validate_package_zip`；真机导入成功（2026-11-06 第四轮修复后）。
- 真机**音色质量**未达标（音区/相似度），这就是 finetune 转译路线成为唯一路线的原因。

---

## 7. 构建日志（排障证据链，2026-11-11 新增）

离线包制作跨 Rust 编排层、Python 引擎与三方服务，此前只有 stdout 的进度事件被
转成界面进度，**子进程 stderr 被直接丢弃**（`Stdio::null()`）—— Python traceback、
第三方库告警、进程被系统杀掉的线索全部不可见，排障只能靠猜。

现在每次构建都会落盘一份完整日志：

```
<data_dir>/logs/build/YYYYMMDD-HHMMSS-<音色编码>-<task前8位>.jsonl
```

每行一条 JSON 记录（`build_log::BuildLogRecord`），包含：

| 字段 | 含义 |
|---|---|
| `ts` / `elapsed_ms` | 绝对时间（UTC）与相对构建开始的耗时 |
| `level` | info / warn / error / debug |
| `kind` | lifecycle / spec / stage / progress / log / stderr / stdout / result / done / error |
| `message` | 人话文案 |
| `detail` | 结构化附加信息（参数、度量、路径、traceback…） |

覆盖的关键证据：

1. **参数快照**：完整 spec（模式、档位、语料量、参考音频、数据目录）与解释器/引擎路径；
2. **阶段边界**：每一步的开始与结束，用于判断"卡在哪一环"；
3. **逐轮训练指标**：`finetune` 每个 epoch 的 mel / kl / dur / gan / fm 分项与
   裁剪前梯度范数（`metrics` 字段）—— 上一轮定位"KL 占 99.98%、解码器学不动"
   正是靠这组数；
4. **子进程 stderr**：逐行记录并按内容推断级别，异常行同时实时推到界面；
5. **非 JSON stdout**：第三方库直接 print 的内容也原样留证；
6. **结论**：退出码、总耗时、产出摘要。

前端入口：侧边栏「系统 → 构建日志」（`/logs`）。页面同时支持
**实时会话**（本应用会话内的事件，向导页发起构建时即开始累积）与
**历史文件**（应用重启后仍可回放），支持级别筛选、关键词搜索与结构化数据展开。

实现位置：`src/src-tauri/src/build_log.rs`（写入/列表/读取，含单元测试）、
`voice_builder.rs`（编排层接入与 stderr 捕获）、`src/src/stores/buildLog.ts`（实时缓冲）。

