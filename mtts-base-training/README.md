# MultiTTS-Studio 自训底模 · 魔搭训练包

训练 22050Hz / 218 说话人中文 VITS 底模，训完拿回本地组装引擎底模。
原理见主仓库 `docs/自训底模训练方案-2026-11-27.md`。

## 包内结构

```
mtts-base-training/
├── README.md                    ← 本文档
├── requirements-notebook.txt    ← 依赖（不含 torch）
├── check_env.py                 ← 环境自检
├── prep_aishell3.py             ← 语料预处理
├── train_ms.py                  ← 训练入口
├── export_base_onnx.py          ← 导出 ONNX
├── configs/aishell3_22050.json  ← 训练配置
├── aishell3/ text/ monotonic_align/ misc/ ← 前端资源 / 音素表 / 对齐算子 / 词典
└── models.py 等 vendor 训练代码
```

## 1. 上传

zip 上传到 Notebook 的 `/mnt/workspace/` → 解压：

```bash
cd /mnt/workspace && unzip -q mtts-base-training.zip && cd mtts-base-training
```

## 2. 环境

```bash
pip install -r requirements-notebook.txt
cd monotonic_align && python setup.py build_ext --inplace && cd ..
python check_env.py
```

⚠️ 禁止 `pip install torch` —— 镜像自带 torch 是随加速器预装的，重装会破坏环境。

## 3. 下载数据

```bash
cd /mnt/workspace
pip install modelscope
modelscope download --dataset speech_tts/AISHELL-3 --local_dir ./AISHELL-3
```

约 19.1GB（`aishell3.zip`）。不需要手动解压——prep 会自动处理。

## 4. 预处理

```bash
cd /mnt/workspace/mtts-base-training
python prep_aishell3.py --aishell3 /mnt/workspace/AISHELL-3 --sr 22050 --val-spk 18
```

自动解压、检测格式、提取文本、重采样。约 30~60 分钟（CPU）。

**prep 完成后立刻清盘（100G 实例必做，这是训练期爆盘的头号原因）：**

```bash
rm -rf /mnt/workspace/AISHELL-3     # zip 19G + 解压出的 44.1k 原始音频 ~25G，合计 ~44G
df -h /mnt/workspace                # 确认可用 ≥60G 再开训
```

⚠️ 只删 zip 不够——解压出来的 44.1kHz 原始音频也在同一目录里，必须整目录删。
此前的「释放 19GB」说法只算了 zip，漏了 25G 原始音频，训练第一个 epoch 写
谱图缓存时直接把 100G 盘写满。

## 5. 训练

```bash
python train_ms.py -c configs/aishell3_22050.json -m aishell3_22050 \
  -o /mnt/workspace/runs/aishell3_22050
```

- **`-o` 指定产物目录**：checkpoint（`G_*.pth`/`D_*.pth`）、试听样（`sample_*.wav`）、
  `train.log`、tensorboard、`config.json` **全部落在这一个目录**。换设备实例迁移
  就整目录打包带走，不再依赖代码包里的 `logs/`（不传 `-o` 时仍是旧行为 `logs/<m>`）
- **开机自检**：每次启动先在 GPU 上用合成数据校验 monotonic_align（路径总帧 ≠
  音频帧数直接拒绝开训，约 2 秒）——2026-11-30 缓冲别名事故（对齐塌缩、指标全程
  "正常"、11.5 万步全废）之后加的闸门
- **时长哨兵**：每 5000 步的试听样若时长 < 真实句子的 60%，打警告；连续 4 次
  （即 2 万步）自动中止训练。训练早期 dp 未学会时长、比值偏低属正常，先警告后中止
- 断点续训：中断后重跑同一条命令，自动从最新 checkpoint 恢复
- 每 5000 步在 `<产物目录>/sample_*.wav` 落试听样
- 每 10000 步存 checkpoint（只保留最近 3 份）
- 谱图缓存默认开启（**fp16，~25GB**）：第 1 epoch 慢（边算边写缓存），第 2 epoch 起快 3~5 倍。
  NAS 数据盘上 GPU 吃不饱（利用率震荡）时，加 `export MTTS_SPEC_CACHE_DIR=<本地盘目录>`
  （需 ≥26GB 本地空间）把缓存搬到实例本地盘——读取走本地，NAS 每句只读一次并自动搬迁，
  提速实测显著；换谱参数/采样率时须清空该目录

### 磁盘预算（100G 数据盘）

| 项目 | 占用 | 备注 |
|---|---|---|
| 下载 zip + 解压（预处理期峰值） | ~57G | prep 完成立删 |
| 重采样 wav（训练期保留） | ~13G | filelist 指向它们，不能删 |
| 谱图缓存（fp16，默认） | ~25G | 训练首 epoch 写入 |
| checkpoint ×3（G+D 各一份） | ~2.5G | 自动只留最近 3 份 |
| tensorboard + 代码 + 杂项 | ~2G | |
| **训练期合计（预处理产物已删净）** | **~43G** | 富余充足 |

### 停止判据（不要为凑步数烧额度）

- config `epochs: 300`（batch 64 ≈ **41 万步**）就是设计好的训练量上限——**不需要 1M 步**；
- 最低可用线 ≈ **15 万步**：可先导出 ONNX 走一遍导出/组装/真包回归全链路验证；
- 推荐停点 **25~40 万步**：`loss_mel < 0.55` 且 5 万步内不再下降，且试听样连续 3 份
  稳定清晰、无电音，即停；
- 底模只负责「结构契约 + 高质量起点 + 218 人说话人库」；目标音色像不像由
  每包 60~100 句微调决定——多训几十万步换不来可感知收益。

### 算力预算

吞吐看 tqdm 的 `it/s`：总时数 ≈ 总步数 ÷ it/s。A10 24G（batch 64，fp16+TF32）
实测约 2.5~3.5 it/s → 41 万步 ≈ **33~46 GPU 小时**，外加首 epoch 写缓存 2~4 小时。
额度不足时分段跑（断点续训自动恢复），**每 10 万步把 `G_*.pth` 下载/git 备份一次**
（免费实例释放即清空）。

### A10 加速清单（2026-11-28 全量过一遍）

基础项早已就位：cudnn.benchmark、TF32（matmul/cudnn）、fp16 混精（AMP）、
pin_memory + non_blocking H2D、`num_workers=8` + `persistent_workers` + `prefetch_factor=4`。
本轮补齐的是热路径上的隐性开销：

| 优化点 | 旧实现代价 | 现状 |
|---|---|---|
| `commons.clip_grad_value_` 逐参数 `.item()` | 每步 ~800 次 CPU-GPU 强制同步 | foreach 批量范数，零逐参数同步 |
| `monotonic_align.maximum_path` 整张 mask D2H | 每步几十 MB pageable 拷贝 | 有效长度 GPU 上先算（几百字节），neg 走 pinned DMA + 单次同步；path 缓冲复用**写入前清零**（不清零会让 padded 区残留污染 attn→时长监督 w→dp，见 2026-11-28 崩溃实录）。⚠️ 2026-11-30 补充：两个有效长度张量 `t_t_max`/`t_s_max` 形状都是 `[b]`，**不能各自进缓冲池**（同键返回别名，后写覆盖前写，DP 拿到的音频帧数变成 token 数→对齐塌缩成对角线→dp 学成每 token 一帧、样本 <1s，11.5 万步底模训练全废的根因）；已改为共用一块 `(2, b)` 缓冲的两行 |
| `losses.discriminator_loss` 逐判别器 `.item()` | 每步 12 次同步 | 保持 tensor（列表从不被读取） |
| `WN` 传 CPU `IntTensor` 进 jit 函数 | 每步 ~80 次隐式同步 | 直接传 Python int |
| `commons.slice_segments` 逐样本循环 | 每步 ~192 次小拷贝调度 | 一次 gather 批量完成 |
| `mel_spectrogram_torch` / `rational_quadratic_spline` 的 min/max 检查 | 每步 2~几十次同步 | 删除/仅 CPU 路径保留（spline 的检查对 NaN 本来就无效；越界防护由 `searchsorted` 的 bin_idx clamp 承担） |
| AdamW | 默认 foreach | 默认 foreach 批量实现；fused 单 kernel step 在 torch ≥2.10 有「GradScaler + 续训 state → `Expected grad_scale and found_inf to be None`」断言坑（2026-11-28 torch2.13 实测），`train.fused_optimizer=true` 或 `MTTS_FUSED=1` 才开，收益仅 ~2~5% |
| torch.compile（PyTorch 2.x） | eager | **只编译纯卷积大模块**（HiFi-GAN decoder + 判别器 ≈ 训练算力大头，零全局状态零数据依赖，dynamo 稳定）：首次编译 1~2 分钟（一次性），该部分 +15%~30%。encoder/flow/dp（样条 data-dependent 分支、numpy DP、全局缓冲池、jit-scripted WN）与 `monotonic_align`（compiler.disable 双保险）一律 eager——dynamo 对这类函数的 codegen 反复出坑（UnboundLocalError 坏 wrapper）。`train.use_compile=false` 或 `export MTTS_COMPILE=0` 关闭；checkpoint 读写自动剥 `_orig_mod` 前缀，compile 与非 compile 存的档互认 |
| STFT 精度 | autocast 域内 half 复数 FFT（ComplexHalf，实验性） | `mel_spectrogram_torch` 的 STFT 强制 fp32（cuFFT fp32 fast path，更快更稳） |
| 谱图缓存读取 | 默认整块顺序读 | mmap 仅 `MTTS_SPEC_MMAP=1` opt-in：NAS/云盘上 mmap 把顺序读变成随机 4KB page fault（每 batch ~7000 次网络往返），实测慢 40~70%，默认关 |

### checkpoint 与续训的步数语义（FAQ）

- **存档点 = `eval_interval` 的倍数**：不到倍数就不落盘，属正常。
- **文件名 `G_<step>.pth` 里的 step 是全局步数**；checkpoint 内部的
  `iteration` 字段存的是 **epoch**（续训用它恢复 epoch 与近似步数：
  `global_step ≈ (epoch-1) × 每 epoch 步数`）。
- 因此**中途反复改 config 重启时，只要没跨过新的存档点，加载的一直是
  同一份旧档**（如"从 epoch 2 / step≈1123 续训"）——不是没保存，是没到
  保存点。跑过新的 `eval_interval` 倍数后会覆盖/新增同名或下一档文件。
- 存档粒度损失：续训最多回退一个 epoch（~1123 步）重跑，这是 vendor
  设计（checkpoint 不记录精确 step）。
| 启动日志 | numba/filelock DEBUG 刷数百行 | 日志静音上移到 import 链之前 |

以上全部不改变训练语义（数值仅求和顺序/fusion 级差异）。`check_env.py` 会
前置探测 fused AdamW 与 torch.compile 的可用性。

### 关键配置（configs/aishell3_22050.json）

| 参数 | 值 | 说明 |
|---|---|---|
| batch_size | 64 | A10 22G 稳；OOM 降 48 或 32 |
| num_workers | 8 | 匹配 8 核 CPU |
| log_interval | 1000 | 日志/画图频率（改小会更卡） |
| eval_interval | 10000 | 存档频率 |
| fp16_run | true | 混合精度 |

### NVIDIA / AMD 差异

命令完全相同，`train_ms.py` 启动时自动识别后端并补齐缓存（无需手 export）：

| 项 | 自动行为 |
|---|---|
| 后端 | `torch.version.hip` 自动判定 ROCm / CUDA，启动打印 `backend=` |
| MIOpen 选解 | ROCm 自动 `MIOPEN_FIND_MODE=FAST`；首次运行自动为判别器反向跑一次 NORMAL 全量找解并写入 FindDb（之后 FAST 直接命中，全 fp16 不崩；构建失败自动退回 D fp32） |
| MIOpen 缓存 | FindDb（`MIOPEN_USER_DB_PATH`）与编译 kernel（`MIOPEN_CACHE_DIR`）自动落到 `/mnt/workspace/.miopen*`，实例 8 小时释放后不丢，第二次开训不再冷编译 |
| 谱图缓存 | 数据在 `/mnt/workspace`（NAS）时自动启用本地盘缓存（`/root/spec_cache`），每个谱图 NAS 只读一次 |
| 显存 | AMD 192G 可把 `batch_size` 提到 128（step 时间约翻倍，samples/s 更高） |
| 兜底 | 个别 ROCm 算子异常 → config `fp16_run: false` 续训；D 反向仍有问题可 `MTTS_D_FP32=1` |

以上每一项都尊重用户显式 `export` 的值（不会覆盖手工配置）。

## 6. 导出

```bash
python export_base_onnx.py \
  --config <产物目录>/config.json \
  --g-ckpt <产物目录>/G_<最大步数>.pth \
  --out ./dist/aishell3-22050/model.onnx
```

## 7. 下载产物（8 个文件）

| # | 文件 | 说明 |
|---|---|---|
| 1 | `dist/aishell3-22050/model.onnx` | fp32 主模型 |
| 2 | `dist/aishell3-22050/model.int8.onnx` | int8 版 |
| 3 | `<产物目录>/G_*.pth` | **改名 `G_AISHELL.pth`** |
| 4 | `<产物目录>/config.json` | **改名 `config.json`** |
| 5 | `aishell3/tokens.txt` | 前端词表 |
| 6 | `aishell3/lexicon.txt` | 前端词典 |
| 7 | `filelists/spk_map.json` | 说话人表 |
| 8 | `<产物目录>/sample_*.wav` | 试听样 |

## 8. 回本地组装

详见主仓库 `docs/自训底模训练方案-2026-11-27.md` §4。要点：

1. 数据目录建 `models/aishell3-22050/`，放入上面 1~6 号文件
2. 从 theresa 目录复制 4 个 `.fst` 文件（不复制 `dict/`）
3. `python -m mtts_engine probe --data-dir <数据目录>` 确认 `train_weight: true`
4. 跑一个真实语音包回归

## 9. 常见报错

| 报错 | 处理 |
|---|---|
| `No module named torch` | 重启实例重置镜像，重装依赖（不含 torch） |
| **开机自检失败（路径总帧 ≠ 音频帧数）** | monotonic_align 版本不齐：`md5sum monotonic_align/__init__.py` 应为 `cdd75f3c7b054804a531b2fbf0932788`（2026-11-30 修复版），core.pyx 与 .so 用 `cd monotonic_align && python setup.py build_ext --inplace` 重编 |
| **时长哨兵中止（试听样时长 < 真实 60%×4 次）** | 同上，对齐/时长监督链路异常——先核对 monotonic_align 版本，再重训；**不要**无视告警续训 |
| `CUDA out of memory` | batch_size 降 48 或 32 |
| `SR doesn't match` | 重跑 `prep_aishell3.py --sr 22050` |
| DataLoader worker 报错 | config 加 `"num_workers": 4` |
| AMD 算子报错 | `fp16_run: false` 续训 |
| **AMD 上原生崩溃 `Segmentation fault`（无 Python 栈）** | 先 `export MTTS_TRACE_STEP=1 MIOPEN_LOG_LEVEL=3` 复现，最后一行 `[trace]` 即崩溃阶段（faulthandler 会打印 Python 栈）；再逐项对照：`TORCH_BLAS_PREFER_HIPBLASLT=0`（批矩阵乘）、`MIOPEN_FIND_MODE=NORMAL` + `MIOPEN_USER_DB_PATH=/mnt/workspace/.miopen`（卷积解选择，首 batch 会慢一次）、`fp16_run: false`（ROCm 半精度算子）。若已定位到**判别器反向**：`fp16_run: true` + `export MTTS_D_FP32=1`（只 D 走 fp32，保住 G 的 fp16 速度，比全 fp32 快约一倍）。核心转储定位：`ulimit -c unlimited` 重跑后 `gdb -batch -ex "thread apply all bt" $(which python) core` |
| 磁盘写满 | `rm -rf /mnt/workspace/AISHELL-3`（zip+解压共 ~44G，只删 zip 不够）；缓存已默认 fp16（~25G）；`df -h /mnt/workspace` 排查大头 |
| `emb_g 行数 ≠ n_speakers` | 用 `logs/<m>/config.json` 导出 |
