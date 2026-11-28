#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键环境自检：开训之前把「会中途炸」的问题全部前置暴露。

用法（在包根目录）：
  python check_env.py                # 只查环境（torch/GPU/依赖/导入链）
  python check_env.py --data ./AISHELL-3     # 连语料一起查
  python check_env.py --data ./AISHELL-3 --prep   # prep 之后：查 filelist/spk_map

全部 ✅ 才建议开训；任何 ❌ 按提示处理后重跑本脚本。
"""
import argparse
import importlib
import os
import shutil
import sys

OK, BAD, WARN = "✅", "❌", "⚠️"
problems: list[str] = []


def mark(ok: bool, label: str, hint: str = ""):
    print(f"{OK if ok else BAD} {label}" + ("" if ok else f" —— {hint}"))
    if not ok:
        problems.append(label)


def warn(label: str, hint: str = ""):
    print(f"{WARN} {label}" + (f" —— {hint}" if hint else ""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=None, help="AISHELL-3 下载目录（查语料时传）")
    ap.add_argument("--prep", action="store_true", help="已跑过 prep：检查 filelist 产物")
    args = ap.parse_args()

    print("== Python / PyTorch ==")
    mark(sys.version_info >= (3, 9), f"Python {sys.version.split()[0]}（需 ≥3.9）")
    try:
        import torch
        mark(True, f"torch {torch.__version__}")
        mark(torch.cuda.is_available(),
             f"GPU 可用：{torch.cuda.get_device_name(0) if torch.cuda.is_available() else '无'}",
             "AMD 环境选 AMD GPU 实例、NVIDIA 环境选 GPU 实例；CPU 实例不能训练")
        if torch.cuda.is_available():
            name = torch.cuda.get_device_name(0).lower()
            if "amd" in name or "instinct" in name or "gfx" in name:
                warn("AMD/ROCm 环境识别", "如遇 ROCm 算子报错：config 里 fp16_run 改 false 后续训")
            free, total = torch.cuda.mem_get_info()
            warn(f"显存 {free / 2**30:.0f}G 可用 / {total / 2**30:.0f}G",
                 "≥16G 稳；<12G 把 config 的 batch_size 降到 8")
            # A10 加速特性可用性（训练脚本会自动探测并回退，这里前置提示）
            _major = int(torch.__version__.split(".")[1] if torch.__version__.split(".")[0] == "2" else 99)
            if _major >= 10:
                warn("torch ≥2.10：fused AdamW 默认关闭",
                     "新 Adam 分发与 GradScaler+续训 state 组合有断言坑（2026-11-28 "
                     "torch2.13 实测），训练走 foreach 批量实现；试验 fused：MTTS_FUSED=1")
            else:
                try:
                    _p = torch.nn.Parameter(torch.zeros(4, device="cuda"))
                    torch.optim.AdamW([_p], lr=1e-3, fused=True)
                    mark(True, "fused AdamW 可用（config train.fused_optimizer 可开）")
                except Exception:
                    warn("fused AdamW 不可用", "训练自动回退默认优化器")
            if hasattr(torch, "compile"):
                mark(True, "torch.compile 可用（config train.use_compile 默认开）")
            else:
                warn("torch.compile 不可用（torch < 2.0）",
                     "训练自动回退 eager，吞吐低 15%~30%，建议换 torch≥2.0 镜像")
    except ImportError:
        mark(False, "torch 未安装", "镜像自带 torch；若被 pip 覆盖坏了 → 重启实例重置镜像")

    print("== 依赖（pip 可安全安装，不含 torch）==")
    for m in ("numpy", "scipy", "librosa", "soundfile", "matplotlib",
              "tqdm", "pypinyin", "tensorboard"):
        try:
            importlib.import_module(m)
            mark(True, m)
        except Exception as e:  # noqa: BLE001
            mark(False, f"{m}：{type(e).__name__}",
                 "pip install -r requirements-notebook.txt")

    print("== 训练代码导入链 ==")
    try:
        import monotonic_align  # noqa: F401
        fast = bool(getattr(monotonic_align, "_FAST", False))
        if fast:
            mark(True, "monotonic_align：Cython 编译版（快）")
        else:
            warn("monotonic_align：NumPy 回退版（慢 20%~40% 但语义一致）",
                 "想加速：cd monotonic_align && python setup.py build_ext --inplace")
    except Exception as e:  # noqa: BLE001
        mark(False, f"monotonic_align 导入失败：{e}")
    for m in ("commons", "modules", "attentions", "models", "losses",
              "mel_processing", "data_utils", "utils", "polyphones_zh"):
        try:
            importlib.import_module(m)
            mark(True, m)
        except Exception as e:  # noqa: BLE001
            mark(False, f"{m}：{type(e).__name__}: {e}")

    print("== 导出阶段依赖（训练完成前装好即可）==")
    for m in ("onnx", "onnxruntime"):
        try:
            importlib.import_module(m)
            mark(True, m)
        except Exception as e:  # noqa: BLE001
            warn(f"{m} 未装（{type(e).__name__}）",
                 "导出前：pip install onnx onnxruntime")

    print("== 磁盘 ==")
    for p in (os.getcwd(),):
        du = shutil.disk_usage(p)
        free_gb = du.free / 2**30
        mark(free_gb > 50, f"磁盘可用 {free_gb:.0f}G（建议 ≥50G）",
             "磁盘紧张：prep 完成后 rm -rf 下载目录（zip+解压 ~44G，只删 zip 不够）；"
             "谱图缓存已默认 fp16（~25G）")

    if args.data:
        print("== 语料 ==")
        from pathlib import Path as _P
        root = _P(os.path.abspath(args.data))
        # 与 prep_aishell3.py 同口径：先查已解压数据，再查压缩包
        has_data = False
        # 阿里格式：SSB* 目录
        for c in (root, *(p for p in root.glob("*") if p.is_dir())):
            ssb = [d for d in c.iterdir() if d.is_dir() and d.name.startswith("SSB")]
            if len(ssb) >= 10:
                mark(True, f"已解压数据 @ {c}（{len(ssb)} 个说话人目录）")
                has_data = True
                break
        # openslr 格式：content.txt
        if not has_data:
            for c in (root, root / "train", *(p for p in root.glob("*") if p.is_dir())):
                if (c / "content.txt").is_file():
                    mark(True, f"content.txt @ {c}")
                    has_data = True
                    break
        if not has_data:
            # 找压缩包
            has_arc = any(list(root.glob(p)) or list(root.glob("*/" + p))
                          for p in ("*.tar.gz", "*.tgz", "*.tar", "*.zip"))
            if has_arc:
                warn("有压缩包未解压（prep_aishell3.py 会自动解压）")
            else:
                mark(False, f"{args.data} 下没有数据（无 SSB*/ 无 content.txt/ 无压缩包）",
                     "确认 modelscope download 已完成（ls -lh 看 zip 是否约 19.1GB）")

    if args.prep:
        print("== prep 产物 ==")
        import json
        try:
            sp = json.load(open("filelists/spk_map.json", encoding="utf-8"))
            mark(sp["n_speakers"] > 100, f"spk_map：{sp['n_speakers']} 人 / "
                 f"train {sp['train_utts']} 句 / val {sp['val_utts']} 句")
            cfg = json.load(open("configs/aishell3_22050.json", encoding="utf-8"))
            mark(cfg["data"]["n_speakers"] == sp["n_speakers"],
                 f"config n_speakers={cfg['data']['n_speakers']} 与 spk_map "
                 f"{sp['n_speakers']} 一致（emb_g 行数契约）",
                 "改 configs/aishell3_22050.json 的 data.n_speakers 与 spk_map 对齐")
            mark(cfg["data"]["sampling_rate"] == sp["sr"],
                 f"config sampling_rate={cfg['data']['sampling_rate']} 与语料一致")
            warn(f"丢弃统计：解码 {sp.get('skipped_decode', 0)} / "
                 f"文本 {sp.get('skipped_text', 0)} / 时长 {sp.get('skipped_dur', 0)}")
        except FileNotFoundError as e:
            mark(False, f"prep 产物缺失：{e}", "先跑 prep_aishell3.py（见 README 第 5 步）")

    print("\n== 结论 ==")
    if problems:
        print(f"{BAD} {len(problems)} 项未过：{problems}")
        print("   按上面每行的提示处理后重跑 check_env.py。")
        sys.exit(1)
    print(f"{OK} 全部通过，可以开训：python train_ms.py -c configs/aishell3_22050.json -m aishell3_22050")


if __name__ == "__main__":
    main()
