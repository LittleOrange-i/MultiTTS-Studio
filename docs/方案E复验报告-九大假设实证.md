# 方案 E 复验报告 · 九大假设逐项实证（第六轮验证）

> 日期：2026-11-04 · 方法：GitHub 官方仓库/PyPI API 逐项直查（非搜索拼接）
> 对象：《三引擎集成方案-运行时管理器架构.md》v1.0 的全部关键假设
> 结论先行：**✅ 方案 E 总体成立（9 项假设 7 项通过、2 项需修正细节），但挖出 3 处文档级错误与 1 个新增工程约束（CUDA 大版本打架），必须在开工前修正。**

---

## 一、九大假设验证矩阵

| # | 方案 E 的假设 | 验证方法 | 结果 | 判定 |
|---|---|---|---|---|
| 1 | GSV 有官方 `api_v2.py`（FastAPI :9880） | GitHub API 直查 RVC-Boss/GPT-SoVITS 根目录 | ✅ `api_v2.py`（29387B）+ `api.py`（47003B）+ `test_api_v2_streaming.py` 并存 | **通过** |
| 2 | IndexTTS 是"pip 包，进程内直连" | PyPI 查询 `indextts` 及全部名称变体 | ❌ **PyPI 无此包**（全 404）；官方安装方式是 `uv sync` 源码安装；官方形态是 CLI 入口点 + Gradio webui | **❌ 修正** |
| 3 | IndexTTS 推理类可直接 import | 官方 `webui.py` 源码直读 | ✅ `from indextts.infer_v2_5 import IndexTTS2`（L105）确认存在，**但必须在它自己的 venv 中** | 通过（带约束） |
| 4 | BreezeTTS 仓库 `BreezeBlue/BreezeTTS-2` | GitHub API 直查 | ❌ **地址错误**：真实仓库 `breezeblue-ai/breeze-tts`；且官方 README 明确 **"Linux and Python 3.10 or newer"** | **❌ 修正** |
| 5 | Breeze 有 OpenAI 兼容流式 API | 官方 README + `breeze_infer/api.py` 存在性 | ✅ `python -m breeze_infer.api …:7860` + `POST /v1/audio/speech` 流式 PCM | 通过 |
| 6 | 三家依赖无交叉冲突（独立 venv 可行） | 三家 requirements/pyproject 逐行对比 | ✅ 交叉更严重但**独立 venv 依然可行**：GSV `numpy<2.0` vs Index `numpy==2.2.6`；torch 三版本（GSV 2.x 兼容/Index 2.8/Breeze 2.9.1）；**新增：CUDA 大版本也分家（见 §三）** | 通过（约束升级） |
| 7 | VITS-fast-fine-tuning 活跃可依赖 | GitHub 搜索 + 仓库直查 | ⚠️ 之前引用的 `W18610439903/VITS-fast-fine-tuning` 与 docker 版均已 **404**；真正官方是 **`Plachtaa/VITS-fast-fine-tuning`（★4998，今日仍活跃）** | **❌ 修正（地址）** |
| 8 | 微调模型 → ONNX 导出有官方脚本 | issue #518 直读 + 脚本下载验证 | ✅ **黄金证据**：sherpa-onnx 作者 csukuangfj 亲自在 Plachtaa 仓库 issue #518 提供转换指南；导出脚本 `export-onnx-zh-hf-fanchen-models.py` 实测存在且**首行就 `sys.path.insert(0, "VITS-fast-fine-tuning")` + `from models import SynthesizerTrn`**——专为微调模型编写；`n_speakers` 元数据写入 ONNX | **通过（最强证据）** |
| 9 | 桌面试合成可用 sherpa-onnx PyPI | PyPI 直查 | ✅ `sherpa-onnx` 2.0.1 存在，`requires_python >=3.7`，跨平台 wheel | 通过 |

---

## 二、挖出的三处文档级错误（必须修正）

### 错误 ①：「IndexTTS pip 包进程内直连」——错误

**事实**：
- PyPI 无 `indextts` 包（含全部变体 404）；
- 官方安装 = `uv sync --all-extras`（源码 .venv），官方入口 = CLI（`indextts2 = indextts.cli_v2:main`）+ Gradio webui；
- 推理类 `IndexTTS2` 可 import，但活在引擎自己的 venv 里。

**对方案的影响**：网关跑在 shared venv **无法** `import indextts`。修正为与 GSV/Breeze 一致的**子进程托管模式**：
- 自写 30 行 FastAPI wrapper（放进 python-index venv，进程内直连 IndexTTS2 类）→ 网关 HTTP 代理；
- 这反而让三引擎适配器**形态统一**（全是子进程+HTTP），架构更简单、显存调度器（unload/load 子进程）实现更顺。

### 错误 ②：「Breeze 仓库 BreezeBlue/BreezeTTS-2 + venv 直跑」——半错误

**事实**：
- 真实仓库：`breezeblue-ai/breeze-tts`（Apache-2.0 源码 + 非商用权重双许可，与既有结论一致）；
- 官方 README Requirements 原文：**"Linux and Python 3.10 or newer"**——官方仅声明 Linux；
- 代码层无 Linux 硬依赖（runtime.py 纯 torch/transformers），但依赖链 `qwen-tts → sox`，Windows 需额外装 SoX 二进制。

**对方案的影响**：Windows venv 直跑**未经官方验证**，风险实际存在。修正策略（分层降险）：
1. **首选 WSL2 托管**：Windows 上以 WSL2 子进程方式跑 Breeze（官方支持路径，Linux CUDA 直通）；运行时管理器统一管 WSL 进程生命周期；
2. 备选原生 Windows venv + SoX 手动补装（标记"实验性"，issue #29 已有人跑通 CPU 路径佐证可行性）；
3. 引擎中心 UI 明示"Breeze 引擎在 Windows 上为 WSL 模式（官方仅支持 Linux）"。

### 错误 ③：「VITS-fft 仓库地址 + 导出脚本来源」——地址错误

**事实**：
- 正确地址：`Plachtaa/VITS-fast-fine-tuning`（★4998、今日仍提交、有 Discord 活跃社区）；
- ONNX 导出脚本**不在 VITS-fft 仓库里**，在 sherpa-onnx 作者的 `csukuangfj/models` 仓库（`.github/scripts/export-onnx-zh-hf-fanchen-models.py`）；
- 脚本 `n_speakers` 元数据 → MultiTTS `getNumSpeakers()` 自动出音色列表——**自定义音色闭环的最硬证据**。

**对方案的影响**：离线包工厂的"导出"环节引擎包清单要从 `csukuangfj/models` 取脚本并随 python-vits venv 分发。

---

## 三、新增工程约束（本轮验证新发现）

### CUDA 大版本分家（比 torch 版本分家更深一层）

| 引擎 | torch | CUDA 来源 |
|---|---|---|
| GSV | 2.x（requirements 未锁 major） | cu118/cu121 系 |
| IndexTTS | `torch==2.8.*` | **cu128**（pyproject `[tool.uv.sources]` 显式声明 pytorch-cuda index） |
| Breeze | `torch==2.9.1` | cu128 系（官方 Docker 基于 CUDA 镜像） |
| VITS-fft | `torch==2.1.2` | cu116/cu117（LOCAL.md 明示 CUDA 11.6/11.7） |

**含义**：
1. "每引擎独立 venv"从设计偏好升级为**绝对必要**（连 CUDA runtime 都不同）；
2. 嵌入式 Python 分发要按引擎绑 CUDA runtime DLL（Windows 侧 nvcuda 相关 DLL 随 venv 走或依赖驱动）；GPU 驱动需 ≥ 各家最高 CUDA 版本（驱动向下兼容 runtime）；
3. VITS-fft 的 torch 2.1.2 + cu117 与现代驱动兼容（驱动向后兼容旧 runtime），但**不能与 Index/Breeze 混装任何共享层**——再次印证网关必须纯 HTTP 边界。

### 显存调度器的工作假设修正

原方案"热引擎 unload/load（10~30s）"对 Breeze（7.7GiB eager）成立；但 Index/Breeze 官方 API 均为**单并发**（Breeze 忙时返回 409），调度器还需做**请求排队**而非仅进程切换。实现时队列放在网关层（对 UI 透明）。

---

## 四、修正后的方案 E 技术路线（v1.1）

```
┌─────────────────────────────────────────────────────────┐
│ Tauri 主进程（Rust engine-manager）                       │
│   下载/校验/venv/生命周期 + WSL 进程适配（Breeze 专用）     │
├─────────────────────────────────────────────────────────┤
│ aggregator_svc 网关（python-shared venv，:9900）          │
│   /tts /train /export /engines —— 全部 HTTP 代理模式      │
│   ├─ gsv_adapter     → 子进程 api_v2.py(:9880)  [同原方案] │
│   ├─ index_adapter   → 子进程自写 wrapper(:9881)【修正】   │
│   │     wrapper 内 import indextts.infer_v2_5.IndexTTS2   │
│   └─ breeze_adapter  → WSL2 子进程 breeze_infer.api(:7860) │
│                         【修正：WSL 优先，原生实验性】       │
├─────────────────────────────────────────────────────────┤
│ 引擎运行区（用户数据目录）                                 │
│   runtimes/python-gsv / python-index / python-breeze      │
│   + python-vits（VITS-fft cu117 独立栈）【新增第 4 venv】  │
│   + python-shared（网关，无 torch）                       │
└─────────────────────────────────────────────────────────┘
```

**离线包工厂（v1.1 无变化 + 地址修正）**：
Plachtaa/VITS-fast-fine-tuning（训练）→ `csukuangfj/models` 的导出脚本（ONNX + n_speakers 元数据）→ Rust packager 组包 → sherpa-onnx 桌面试合成 → 真·离线 zip。

---

## 五、最终裁定

| 问题 | 答案 |
|---|---|
| 方案 E（Vendor + 运行时管理器）可行吗？ | **✅ 可行**——三种集成形态（官方 API 服务/自写 wrapper/WSL 托管）全部有官方级证据支撑 |
| 会在中途翻车吗？ | **修正后不会**。本轮修正的 3 处错误若不修：Index 适配 3 天白写（import 必失败）、Breeze 地址 404、VITS 导出脚本找不到——都是第一周就会撞上的墙 |
| 最大残余风险？ | Breeze Windows 原生路径（已降险为 WSL 优先）；VITS-fft 的 torch 2.1.2 在新 CUDA 驱动上的表现（驱动向后兼容，理论无碍，P0 冒烟覆盖） |

**PoC 清单不变**（P0 一天锁死：引擎代号 + 官方 aishell3 模型真机导入 + VITS-fft 小样本全流程），但 P0 新增一条：**Windows 上用 WSL2 跑通 Breeze 最小合成**（半小时）。

---

## 六、证据文件索引（本轮新增，全部在 analysis/re/）

| 证据 | 文件 |
|---|---|
| GSV 官方 API 存在性 | `gsv_root.json` / `gsv_requirements.txt` |
| IndexTTS PyPI 404 + 官方 pyproject | `indextts_pypi.json` / `indextts_pyproject.toml` / `indextts_readme.md` |
| IndexTTS 推理类直连证据 | `indextts_webui.py`（L105） |
| Breeze 真实仓库 + Linux 声明 | `breeze_root.json` / `breeze_readme.md`（L42）/ `breeze_requirements.txt` |
| Breeze qwen-tts→sox 依赖链 | `qwentts_pypi.json` |
| VITS-fft 正确官方仓库 | `vitsfft_readme.md` / `vitsfft_local.md` / `vitsfft_req.txt` |
| **sherpa-onnx 作者提供的微调模型导出脚本** | `fanchen_export.py`（150 行完整下载）+ `issue518.json` |
| sherpa-onnx PyPI 桌面试合成 | `sherpa_pypi.json` |
