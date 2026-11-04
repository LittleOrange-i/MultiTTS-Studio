# 「声坊 3」· 多引擎聚合 TTS 工作台 · 开发设计文档 v3

> 版本：v3.0 · 日期：2026-11-04
> 技术栈：Tauri 2.x + Rust + Vue 3 + TypeScript + Pinia + Element Plus + Python Sidecar（三模型聚合推理层）
> 依据：《评估结论v3-多引擎聚合与离线语音包可行性.md》
> 定位升级：**在线聚合 TTS 服务器 + 自制音色离线语音包工场 + 音色资产中心** 三合一

---

## 0. 版本演进

| | v2 | v3（本文档） |
|---|---|---|
| 模型支持 | 仅 GPT-SoVITS | **GPT-SoVITS + IndexTTS-2.5 + BreezeTTS-2 聚合** |
| 离线包 | 单通道（TTS Server 部署包） | **双通道**（部署包 + sherpa-onnx 真离线包）+ ncnn 备选 |
| 核心工作流 | 克隆向导（八步） | 克隆向导（升级）+ **多引擎横评对比** + 离线包工场 |
| 合规 | 免责声明 | 分模型许可证管理（BreezeTTS 非商用明示） |

---

## 1. 产品定位

### 1.1 一句话定位

**"三家顶级开源 TTS 引擎聚合在一个工作台里：在线随时试听对比，离线一键做成语音包装进手机。"**

### 1.2 目标用户与场景

| 用户 | 场景 | 使用的路线 |
|---|---|---|
| 听书爱好者 | 用自己的音色离线听书 | GSV 微调 → 离线包通道 B |
| 多语言创作者 | 中英日西阿五语配音 | IndexTTS-2.5 零样本 → 在线导出音频 |
| 内容创作者 | 凭描述设计虚拟音色（无需录音） | BreezeTTS-2 声音设计 |
| 语音包分享者 | 制作并分享 MultiTTS 语音包 | 离线包工场（多格式产物） |
| 极客玩家 | 探索 sherpa-onnx 真离线 | 通道 A 实验 |

### 1.3 产品原则

- **聚合不绑架**：三引擎可独立启用/禁用，按需下载（BreezeTTS 7.7GB 不是必装）；
- **对比即价值**：任何克隆任务默认支持"三引擎同题横评"，让用户用耳朵选模型；
- **离线优先交付**：所有克隆产物的最终归宿是"能装进手机"，在线能力是制作手段而非终点；
- **合规内建**：每个模型的许可证状态在资产卡片上常驻显示。

---

## 2. 整体架构

### 2.1 架构总览

```
┌────────────────────────────────────────────────────────────────────┐
│              前端 UI 层（Vue 3 + Element Plus）                        │
│  引擎中心 · 横评工作台 · 克隆向导 · 离线包工场 · 音色资产库 · 工具箱     │
├────────────────────────────────────────────────────────────────────┤
│              状态层（Pinia）                                          │
│  EngineStore · ProjectStore · CompareStore · OfflineStore · AssetStore │
├────────────────────────────────────────────────────────────────────┤
│        通信层 A：Tauri IPC（invoke / event）                          │
├────────────────────────────────────────────────────────────────────┤
│              Rust 核心层                                              │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌───────────────────┐     │
│  │engine_ctl│ │pkg_gen   │ │sherpa_cvt│ │device_bridge      │     │
│  │sidecar   │ │部署包    │ │ONNX转换  │ │ADB/HTTP 引擎配置    │     │
│  │生命周期   │ │生成器    │ │(调Python)│ │生成/推送           │     │
│  └──────────┘ └──────────┘ └──────────┘ └───────────────────┘     │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐                           │
│  │audio_io  │ │yaml_gen  │ │validator │  （v1/v2 模块沿用）        │
│  │录音/质检  │ │YAML 生成 │ │校验对账   │                           │
│  └──────────┘ └──────────┘ └──────────┘                           │
├────────────────────────────────────────────────────────────────────┤
│        通信层 B：本地 HTTP 网关 http://127.0.0.1:9900                │
├────────────────────────────────────────────────────────────────────┤
│              Python Sidecar 层 · aggregator_svc（聚合推理网关）        │
│  ┌─────────────────────────────────────────────────────────────┐  │
│  │ 统一推理 API（对前端/Rust 屏蔽三家差异）                          │  │
│  │ POST /tts { engine, text, ref_audio, params } → wav          │  │
│  │ GET  /engines        → 可用引擎与许可证状态                     │  │
│  │ POST /compare        → 三引擎同题合成（并行）                    │  │
│  │ ┌────────────┐ ┌────────────┐ ┌────────────┐                 │  │
│  │ │ gsv_adapter│ │index_adapter│ │breeze_adapter│                │  │
│  │ │GPT-SoVITS  │ │IndexTTS-2.5 │ │BreezeTTS-2  │                 │  │
│  │ │api_v2 子进程│ │infer_v2_5   │ │CLI/API 封装 │                 │  │
│  │ └────────────┘ └────────────┘ └────────────┘                 │  │
│  │ 训练管线（仅 GSV）：uvr5 / slice / asr / train / infer          │  │
│  │ 导出管线：export_onnx(vits) / export_deploy(tts_server)       │  │
│  └─────────────────────────────────────────────────────────────┘  │
│  依赖：三家模型运行时（按需下载） · ffmpeg · GSV 整合包（训练时才需要）  │
└────────────────────────────────────────────────────────────────────┘
```

### 2.2 关键架构决策

| 决策 | 理由 |
|---|---|
| **统一推理网关（aggregator_svc）** | 三家 API 风格迥异（GSV=FastAPI /tts、IndexTTS=Python 类、BreezeTTS=CLI/自定义 API），网关统一为 `POST /tts` 规范，前端一处调用三家横评 |
| **引擎适配器模式（Adapter）** | 每模型一个 adapter，独立启停/懒加载（显存按需分配：试听只加载当前引擎）；新增第四家模型只需加 adapter |
| **训练仅走 GSV** | 三家中只有 GSV 支持少样本微调；IndexTTS/BreezeTTS 走零样本（参考音频直出），向导中"训练"步骤对这两家自动跳过 |
| **sherpa_cvt 放 Rust 调 Python 脚本** | ONNX 转换是 Python 生态（torch.onnx.export），但包组装/校验是 Rust 强项；Rust 编排 + Python 执行 |
| **显存调度器**（网关内） | 三引擎全载 >12GB 显存会爆；调度器按"当前激活引擎"加载/卸载，切换引擎时懒重启 adapter |
| **产物规格化** | 三种离线产物（部署包/sherpa-onnx 包/ncnn 包）统一由 pkg_gen 出货，附带清单文件（产物类型/引擎/音色元数据/许可证链） |

### 2.3 聚合网关 API 规范

```jsonc
// GET /engines —— 引擎中心数据源
{
  "engines": [
    { "id": "gsv", "name": "GPT-SoVITS", "loaded": true,
      "license": "MIT（可商用）", "vram_mb": 6144,
      "capabilities": ["finetune", "zero_shot", "export_onnx_vits"] },
    { "id": "indextts", "name": "IndexTTS-2.5", "loaded": false,
      "license": "Bilibili Model License", "vram_mb": 8192,
      "capabilities": ["zero_shot", "emotion_vector", "multilingual"] },
    { "id": "breeze", "name": "BreezeTTS-2", "loaded": false,
      "license": "仅限研究与非商业用途 ⚠", "vram_mb": 10240,
      "capabilities": ["zero_shot", "voice_design", "voice_direction", "streaming"] }
  ]
}

// POST /tts —— 统一合成
{
  "engine": "indextts",
  "text": "床前明月光，疑是地上霜。",
  "ref_audio": "asset://voice_001/ref.wav",   // 音色资产引用（网关解析路径）
  "ref_text": "……",                            // GSV/IndexTTS 需要
  "params": { "lang": "ZH", "emo_vector": [0,0,0.8,0,0,0,0,0],
              "duration_factor": 1.0, "speed": 1.0,
              "direction": "用温柔的语气说" }    // 各引擎取所需字段
}
// → audio/wav 流

// POST /compare —— 横评（并行合成三份）
{ "text": "...", "ref_audio": "asset://voice_001/ref.wav" }
// → { "results": { "gsv": "cmp/1_gsv.wav", "indextts": "cmp/1_idx.wav", "breeze": "cmp/1_brz.wav" } }
```

---

## 3. 核心数据模型

```ts
// ============ 引擎资产 ============
interface EngineInfo {
  id: 'gsv' | 'indextts' | 'breeze'
  name: string; installed: boolean; loaded: boolean
  license: LicenseInfo        // 名称 / 可否商用 / 展示文案
  vramMb: number; diskMb: number
  capabilities: string[]      // finetune/zero_shot/voice_design/emotion_vector/multilingual/streaming
}

// ============ 音色资产（工作台核心资产，跨引擎）============
interface VoiceAsset {
  id: string; name: string; avatar: string | null
  createdAt: string; source: 'recorded' | 'designed' | 'imported'
  // 素材层（三引擎共用）
  refAudio: string           // 3-10s 干净参考音频
  refText: string            // 其文本（GSV/IndexTTS 必需）
  // 训练层（仅 GSV 路线存在）
  gsvArtifacts?: { gptCkpt: string; sovitsPth: string }
  // 派生层（引擎各自生成的缓存/产物）
  derivations: Derivation[]
  // 合规
  consentDoc?: string        // 声音授权确认书路径（克隆他人声音时必填）
}

interface Derivation {
  engine: EngineId
  kind: 'checkpoint' | 'onnx_export' | 'deploy_pack' | 'ncnn_pack'
  path: string; createdAt: string; notes?: string
}

// ============ 横评任务 ============
interface CompareTask {
  id: string; text: string
  engines: EngineId[]        // 参与对比的引擎
  voiceRef: string           // VoiceAsset id
  results: { engine: EngineId; wavPath: string; rtf: number }[]
  userVerdict?: EngineId     // 用户最终选择的引擎
}

// ============ 离线包工程 ============
interface OfflinePackProject {
  id: string; name: string
  voiceAssetId: string
  target: 'deploy_pack' | 'sherpa_pack' | 'ncnn_pack'
  meta: { speakerName: string; gender: 0|1; desc: string; avatar: string|null
          defaultSpeed: number; defaultVolume: number }
  // deploy_pack: 引擎代号/URL模板/端口
  // sherpa_pack: onnx文件/tokens/lexicon 引用
  // + v1 的 VoicePackProject（offline_dat 轻量路线独立保留）
}
```

---

## 4. 功能模块划分

```
声坊 3 SoundForge
├─ M0 首页 · 三卡引擎中心（安装/启停/许可证状态）+ 硬件体检 + 最近资产
│
├─ M1 音色工场（★核心，升级 v2 八步向导）
│   ├─ S1 素材准备      录音棚 / 拖入音频 / 体检（v2 同款）
│   ├─ S2 引擎路线选择  ★新增：三引擎能力卡对比，按需求推荐路线
│   │    ├ 路线GSV    "我要最像的音色"（微调训练）
│   │    ├ 路线Index  "我要多语言/情感控制"（零样本）
│   │    └ 路线Breeze "我只想用文字描述造声音"（声音设计）
│   ├─ S3 数据清洗      UVR5/切片/ASR/校对（v2 同款，Index/Breeze 跳过）
│   ├─ S4 训练监控      仅 GSV（v2 同款 loss 曲线/定时试听）
│   ├─ S5 横评验收      ★升级：三引擎同题 A/B/C 盲听 + 相似度排序
│   ├─ S6 资产入库      音色资产卡（参考音频+权重+授权文档）
│   └─ S7 离线包生成    → 转入 M2
│
├─ M2 离线包工场（★核心新增）
│   ├─ 目标选择         三产物卡片（部署包/真离线包/独立APP包）+ 通道说明
│   ├─ 打包配置         音色元数据表单（名称/头像/默认参数，v1 Speaker 字段复用）
│   ├─ 转换执行         ONNX 导出进度 / 部署目录组装（流式复制）
│   ├─ 校验报告         validator 扩展：产物完整性 + 许可证链检查
│   └─ 交付             zip 产物 + 部署指南.html +（可选）ADB 推送
│
├─ M3 音色资产库        VoiceAsset 管理：试听/派生物/二次打包/授权文档
│
├─ M4 横评工作台        独立入口：任意资产×任意引擎×任意文本的快速对比
│
├─ M5 轻量打包（v1 保留） 现有 zip 拆包/管理/重打包（offline_dat 路线）
│
└─ M6 设置             引擎下载管理/路径/镜像/免责与合规中心
```

### 4.1 M0 引擎中心（首次体验的关键）

- 三张引擎大卡：名称 / 许可证徽标（MIT 绿 / Bilibili 蓝 / ⚠非商用 橙）/ 显存需求 / 磁盘占用 / 能力标签 / [安装][启动]按钮；
- 按需下载：GSV 整合包（训练用户）、IndexTTS（~数 GB）、BreezeTTS（7.7GB，卡片上明示体积）；
- 硬件体检联动：8GB 显存机器会自动标注"无法同时运行 GSV+Breeze，已启用显存调度"。

### 4.2 M1-S2 引擎路线选择（新增页面）

三张路线卡（大白话）：

| 卡片 | 文案 | 跳转 |
|---|---|---|
| 🎯 "追求最像" | 用你的录音深度训练，相似度上限最高；需要 5-10 分钟录音 + 约 1 小时训练 | GSV 完整向导（S3→S4） |
| 🌍 "追求多语言/情绪" | 一段参考音频即刻出声，中英日西阿五语，8 种情感可调 | 零样本直通 S5 横评 |
| ✨ "没有录音？描述就行" | 输入"温柔的青年女声"等描述直接生成虚拟音色 | Breeze 声音设计界面 |

### 4.3 M1-S5 横评验收（升级核心）

```
┌──────────────────────────────────────────────┐
│ 验收句 2/5：[▶ 原声]  [▶ A] [▶ B] [▶ C]      │
│ 哪个最像原声？给它们排序：                     │
│  A(引擎1) ▸ B(引擎2) ▸ C(引擎3)              │
│  拖动卡片排序，或点击快速标记"最像"             │
│ 结果决定推荐路线：B(引擎2) 相似度最高          │
│ → [用 B 引擎制作离线包]                       │
└──────────────────────────────────────────────┘
```

- 5 句验收句 + 用户自定义句，逐句排序投票；
- 自动统计总分，给出推荐引擎 + 该引擎对应离线通道；
- GSV 参赛项可以是"零样本 GSV"或"微调后 GSV"（训练完成后自动加入横评重赛）。

### 4.4 M2 离线包工场（本版核心新增）

**目标选择页**（三张产物卡）：

| 产物 | 通道 | 说明（给用户的话） | 离线度 | 前置 |
|---|---|---|---|---|
| 📱 部署包 | B：TTS Server | "手机上装个小服务，MultiTTS 连它，断网可用" | 准离线 | GSV 权重三件套 |
| 📦 真离线包 | A：sherpa-onnx | "导入 MultiTTS 即用，完全离线（实验功能）" | 真离线 | VITS 底模导出 ONNX |
| 🎒 独立APP包 | C：ncnn | "不依赖 MultiTTS 的独立发音 APP（备选）" | 真离线 | VITS 模型转换 |

**打包配置页**：复用 v1 Speaker 表单（名称/头像/性别/分组/默认语速音量——这些字段对三种产物通用：部署包写入 TTS Server config、sherpa 包写入 config.yaml、ncnn 包写入音色清单）。

**转换执行**：
- sherpa 路线：Rust 编排 → Python `export_onnx.py`（VITS→ONNX）→ int8 量化（可选）→ 组装 `model.onnx + tokens.txt + lexicon.txt + config.yaml` → validator 校验；
- 部署包路线：v2 S7 流程复用（目录组装 + 引擎 URL 模板 + 指南）。

**校验报告 v2**（validator 扩展）：
- v1 的 V1-V9 全保留（config.yaml 相关）；
- 新增：V10 产物清单完整性（onnx/tokens/lexicon 三件齐）；
- 新增：V11 许可证链检查（BreezeTTS 资产禁止进入任何交付产物；IndexTTS 产物附许可证文本）；
- 新增：V12 部署包端口冲突预检。

### 4.5 M4 横评工作台（独立快速对比）

- 左侧选音色资产（或临时上传参考音频），中间输入文本/选择情感参数，右侧三引擎开关；
- 一键并行合成 → 三播放器并排（波形图 + RTF 耗时显示）；
- "就选它" → 一键转入离线包工场（带引擎上下文）。

---

## 5. 界面布局设计

### 5.1 整体框架

```
┌────────────────────────────────────────────────────────────────┐
│ 声坊3 · [当前项目] · 引擎状态灯[GSV🟢 Index⚪ Breeze⚪·显存6.2/8G] │
├───────────┬────────────────────────────────────┬───────────────┤
│ 侧边导航    │           主内容区                  │  右侧抽屉       │
│ 🏠 引擎中心 │                                    │ （上下文面板）   │
│ 🎭 音色工场 │   [引擎卡片/向导/横评/打包/资产库]     │  引擎参数/       │
│ 📦 离线包   │                                    │  许可证/帮助     │
│ 🗂 资产库   │                                    │                │
│ ⚖ 横评台   │                                    │                │
│ 🧰 轻量包  │                                    │                │
│ ⚙ 设置     │                                    │                │
├───────────┴────────────────────────────────────┴───────────────┤
│ 底栏：引擎显存占用条 · 磁盘 · 训练状态 · 合规提示（激活引擎许可证摘要）│
└────────────────────────────────────────────────────────────────┘
```

顶栏**引擎状态灯 + 显存条**是 v3 的标志性元素：聚合产品的资源状态必须一眼可见；底栏常驻当前激活引擎的许可证摘要（BreezeTTS 激活时显示橙色"仅研究非商用"）。

### 5.2 横评台主界面

```
┌──────────────────────────────────────────────────────────────┐
│ 音色: [我的声音 v2 (微调)] ▾   文本: [床前明月光……] [情感:开心八角]│
├──────────────┬──────────────┬──────────────┬─────────────────┤
│  GPT-SoVITS  │  IndexTTS-2.5│  BreezeTTS-2 │                  │
│  [▶ 试听]     │  [▶ 试听]     │  [▶ 试听]     │  [全部重新合成]   │
│  ~~~~波形~~~  │  ~~~~波形~~~  │  ~~~~波形~~~  │                  │
│  耗时 2.1s    │  耗时 1.3s    │  耗时 0.4s    │  拖动卡片给       │
│  MIT ✓商用    │  Bilibili    │  ⚠非商用      │  相似度排序 →     │
│              │              │              │  [转离线包工场]   │
└──────────────┴──────────────┴──────────────┴─────────────────┘
```

---

## 6. 各阶段实现方案（里程碑）

### Phase 0 · 骨架与网关（1.5 周）

- Tauri + Vue3 工程骨架（沿用 v2）；
- **aggregator_svc 最小实现**：/engines + /tts（先接 GSV adapter，跑通统一合成）；
- 引擎中心 UI（安装/启停/许可证卡）+ 显存调度器（nvidia-smi 轮询 + adapter 懒加载）；
- 下载管理器（三引擎运行时分发，断点续传）。

### Phase 1 · 三引擎聚合（2 周）

- IndexTTS adapter（infer_v2_5 封装：lang/emo_vector/duration_factor 参数映射）；
- BreezeTTS adapter（CLI/API 封装：voice_design 描述文本 / voice_direction 指令）；
- /compare 并行横评 + M4 横评台 UI（波形 + RTF + 排序交互）；
- 声音设计工作流（Breeze 描述 → 生成 → 直接入库 VoiceAsset）；
- **验收**：一段参考音频在三引擎出声并完成一次用户排序横评。

### Phase 2 · 克隆向导融合（2 周）

- v2 八步向导移植 + S2 路线选择页（三路线分流）；
- S5 横评验收（替换 v2 的 A/B 双听为 A/B/C 排序制）；
- GSV 训练链路（v2 Phase 2 的 /train/* 全套：loss 曲线/定时试听/安全停止）；
- VoiceAsset 资产模型 + 授权文档（consentDoc）签署流；
- **验收**：GSV 微调完成的资产自动进入横评，与零样本两引擎同台对比。

### Phase 3 · 离线包工场（2.5 周）★ 本版重心

- 部署包路线（v2 S7 移植：TTS Server 目录 + URL 模板 + 指南 + ADB）；
- **sherpa-onnx 路线 PoC→产品化**：
  1. PoC：VITS 底模 → export-onnx 脚本 → MultiTTS v1.8.3 真机导入验证（**最高风险项，最先做**）；
  2. 若 PoC 通过：Rust sherpa_cvt 编排（导出/量化/组装/校验）+ UI；
  3. 若 PoC 失败：降级为"实验通道关闭，主推部署包"，文档记录原因；
- ncnn 备选路线（vits-ncnn-convert-tool 封装）；
- validator 扩展 V10-V12 + 交付物 zip 生成；
- **验收**：至少一种产物在真机 MultiTTS 中完成离线朗读（部署包必须达成；sherpa 包尽力）。

### Phase 4 · 打磨分发（1 周）

- 合规中心（三模型许可证全文 + 分发产物许可证链检查强制化）；
- 错误兜底（显存不足调度建议/下载中断/转换失败的降级路径）；
- 安装包 + 自动更新 + 帮助中心。

### Phase 5 · 远期（v3.x）

- 新架构模型 ONNX 导出自研（GSV/IndexTTS→sherpa-onnx 兼容层，若社区出现导出方案则快速跟进）；
- 第四引擎扩展位（CosyVoice/FishSpeech 等按 adapter 模式接入）；
- 模型微调市场（社区分享 VoiceAsset 模板）。

---

## 7. 关键风险与预案

| 风险 | 等级 | 预案 |
|---|---|---|
| **sherpa-onnx 通道 PoC 失败**（VITS 底模导出包 MultiTTS 不识别） | 高 | Phase 3 最先验证；失败则主推部署包路线（已实证），sherpa 转实验标签 |
| 三引擎显存挤兑（8GB 卡跑不动 Breeze） | 高 | 显存调度器按需加载；横评支持"逐引擎串行合成"降级模式 |
| BreezeTTS 非商用许可证被违规使用 | 中 | 许可证徽标常驻 + 产物链强制检查 + 首次激活弹窗确认 |
| IndexTTS/BreezeTTS 无微调（用户预期管理） | 中 | S2 路线卡明示差异："最像选 GSV，多语言选 Index" |
| 三家模型版本快速迭代（API 漂移） | 中 | adapter 版本锁定 + 启动时版本探测提示更新 |
| 安卓端 TTS Server 工程化（常驻/发热/内存） | 中 | 部署指南含省电建议；提供"按需启动"脚本 |

---

## 8. 附录 · 交付物规格汇总

| 产物 | 内容清单 | 离线度 | 状态 |
|---|---|---|---|
| 部署包 | tts_server/{models,config.json} + multitts/{engine_import.txt,config.yaml} + 部署指南.html | 准离线 | ✅ 主力（实证） |
| sherpa-onnx 包 | model.onnx + tokens.txt + lexicon.txt + config.yaml + 许可证文件 | 真离线 | 🔬 PoC 中 |
| ncnn 独立包 | config.json + {enc,flow,dec}.ncnn.bin + 模型清单 | 真离线 | 备选 |
| 轻量包（v1） | 标准 MultiTTS zip（config.yaml + engines.yaml + voc.dat） | 真离线 | ✅ 保留（提取已有模型用） |

*本文档基于 v1/v2 逆向与架构成果 + 本轮三模型与离线通道调研。核心理念：在线聚合是制作手段，离线语音包是最终交付物，工作台把两者缝合成零基础用户可走的路。*
