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
完成后可删除 `/mnt/workspace/AISHELL-3` 释放 19GB。

## 5. 训练

```bash
python train_ms.py -c configs/aishell3_22050.json -m aishell3_22050
```

- 断点续训：中断后重跑同一条命令，自动从最新 checkpoint 恢复
- 每 5000 步在 `logs/aishell3_22050/sample_*.wav` 落试听样
- 每 10000 步存 checkpoint（只保留最近 3 份）
- 谱图缓存默认开启：第 1 epoch 慢（写缓存 ~54GB），第 2 epoch 起快 3~5 倍

### 停止判据

- 总步数 ≥ 500K（batch_size=64 时约 300 epoch）且 `loss_mel < 0.55` 且不再下降
- 试听样连续 3 份稳定清晰、无电音

### 关键配置（configs/aishell3_22050.json）

| 参数 | 值 | 说明 |
|---|---|---|
| batch_size | 64 | A10 22G 稳；OOM 降 48 或 32 |
| num_workers | 8 | 匹配 8 核 CPU |
| log_interval | 1000 | 日志/画图频率（改小会更卡） |
| eval_interval | 10000 | 存档频率 |
| fp16_run | true | 混合精度 |

### NVIDIA / AMD 差异

命令完全相同。仅：
- AMD 192G 显存可试 batch_size 更大
- AMD 遇 ROCm 算子报错 → config `fp16_run: false` 续训

## 6. 导出

```bash
python export_base_onnx.py \
  --config configs/aishell3_22050.json \
  --g-ckpt logs/aishell3_22050/G_<最大步数>.pth \
  --out ./dist/aishell3-22050/model.onnx
```

## 7. 下载产物（8 个文件）

| # | 文件 | 说明 |
|---|---|---|
| 1 | `dist/aishell3-22050/model.onnx` | fp32 主模型 |
| 2 | `dist/aishell3-22050/model.int8.onnx` | int8 版 |
| 3 | `logs/aishell3_22050/G_*.pth` | **改名 `G_AISHELL.pth`** |
| 4 | `configs/aishell3_22050.json` | **改名 `config.json`** |
| 5 | `aishell3/tokens.txt` | 前端词表 |
| 6 | `aishell3/lexicon.txt` | 前端词典 |
| 7 | `filelists/spk_map.json` | 说话人表 |
| 8 | `logs/aishell3_22050/sample_*.wav` | 试听样 |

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
| `CUDA out of memory` | batch_size 降 48 或 32 |
| `SR doesn't match` | 重跑 `prep_aishell3.py --sr 22050` |
| DataLoader worker 报错 | config 加 `"num_workers": 4` |
| AMD 算子报错 | `fp16_run: false` 续训 |
| 磁盘写满 | 删原始下载目录；`.spec.pt` 缓存约 54GB |
| `emb_g 行数 ≠ n_speakers` | 用 `logs/<m>/config.json` 导出 |
