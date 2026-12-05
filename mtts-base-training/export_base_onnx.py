#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把自训底模 checkpoint 导出为 MultiTTS-Studio 可用底模（sherpa 兼容 ONNX）。

与 export_onnx_aishell3.py 的差别（本脚本服务“自训底模”落地）：
  1. config / checkpoint 路径参数化（不写死 jackyqs 下载路径）；
  2. 显式校验 emb_g 行数 == config.n_speakers（行号即 sid 契约）；
  3. 直接在 metadata 写全引擎依赖的键（model_type/add_blank/n_speakers/
     sample_rate/punctuation）—— 引擎 VitsModel 与组包器都按这套键解析；
  4. 只产 fp32（组包器优先未量化模型，int8 徒增产物）；
  5. 产出**完整底模目录**而非裸 ONNX：model.onnx + config.json + G_AISHELL.pth
     + tokens.txt + lexicon.txt（+ 可选 dict/ 与 *.fst），整目录拷到
     数据目录/models/offline/ 后引擎立即可用，无需再手工拼装。

用法（训练完成后，在 mtts-base-training 目录下）：
  python export_base_onnx.py \
      --config configs/aishell3_22050.json \
      --g-ckpt logs/aishell3_22050/G_990000.pth \
      --out dist/aishell3-22050/model.onnx \
      --frontend-dir /path/to/theresa底模目录   # 可选：补手机端 dict/ 与 *.fst

配套文件来源：
  - config.json      ← --config（训练 hps，引擎 finetune 三方校验同源）
  - tokens/lexicon   ← aishell3/（训练配套生成；与 text/symbols.py 词表同源）
  - G_AISHELL.pth    ← --g-ckpt 重命名（_train_weight 按 G_*.pth 通配发现）
  - dict/ 与 *.fst   ← --frontend-dir（theresa 底模目录；模型无关的
    手机端前端资源。缺省不复制——词表继承自 vendor aishell3，本就走
    非 jieba 路径，与老 8k 底模一致；缺 fst 只影响数字/日期转读）
"""
import argparse
import json
import shutil
from pathlib import Path
from typing import Any, Dict

import onnx
import torch

import utils
from models import SynthesizerTrn
from text.symbols import symbols


class OnnxModel(torch.nn.Module):
    """导出包装：infer 签名与手机端 sherpa 的调用逐输入对齐。"""

    def __init__(self, model: SynthesizerTrn):
        super().__init__()
        self.model = model

    def forward(self, x, x_lengths, noise_scale, length_scale, noise_scale_w, sid):
        return self.model.infer(
            x=x, x_lengths=x_lengths, sid=sid,
            noise_scale=noise_scale, length_scale=length_scale,
            noise_scale_w=noise_scale_w,
        )[0]


def add_meta_data(filename: str, meta_data: Dict[str, Any]) -> None:
    """把键值对写进 ONNX metadata（引擎与组包器的解析依据）。"""
    model = onnx.load(filename)
    for key, value in meta_data.items():
        meta = model.metadata_props.add()
        meta.key = key
        meta.value = str(value)
    onnx.save(model, filename)


def count_tokens(path: Path) -> int:
    """统计 tokens.txt 有效行数（与引擎 read_tokens 同口径：去空行）。"""
    with open(path, "r", encoding="utf-8") as f:
        return sum(1 for line in f if line.strip())


@torch.no_grad()
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True, help="训练用的 config.json")
    ap.add_argument("--g-ckpt", required=True, help="训练产出的 G_*.pth")
    ap.add_argument("--out", required=True, help="输出 model.onnx 路径（配套文件落同目录）")
    ap.add_argument("--assets-dir", default=str(Path(__file__).parent / "aishell3"),
                    help="tokens.txt/lexicon.txt 来源目录（默认训练仓 aishell3/）")
    ap.add_argument("--frontend-dir", default=None,
                    help="可选：带 dict/ 与 *.fst 的目录（如 theresa 底模目录），"
                         "补手机端 jieba 分词与数字/日期正规化资源")
    args = ap.parse_args()

    hps = utils.get_hparams_from_file(args.config)
    net_g = SynthesizerTrn(
        len(symbols),
        hps.data.filter_length // 2 + 1,
        hps.train.segment_size // hps.data.hop_length,
        n_speakers=hps.data.n_speakers,
        **hps.model,
    ).eval()
    ck = torch.load(args.g_ckpt, map_location="cpu", weights_only=False)
    sd = ck.get("model", ck)
    # 行号契约：emb_g 行数必须与 config.n_speakers 一致，
    # 否则引擎 finetune 契约校验（config vs checkpoint）会拒绝该底模。
    rows = int(sd["emb_g.weight"].shape[0])
    if rows != int(hps.data.n_speakers):
        raise RuntimeError(f"emb_g 行数 {rows} ≠ config.n_speakers {hps.data.n_speakers}")
    net_g.load_state_dict(sd)
    print(f"权重加载完成：{rows} 说话人 / {hps.data.sampling_rate}Hz / 词表 {len(symbols)}")

    x = torch.randint(low=0, high=len(symbols), size=(50,), dtype=torch.int64).unsqueeze(0)
    model = OnnxModel(net_g)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    # torch ≥2.9 默认改走 dynamo 导出器，会在 flow 的 rational_quadratic_spline
    # 分支上失败 —— 显式 dynamo=False 走 TorchScript（与主仓引擎
    # finetune.export_full_onnx 同解）；旧版 torch 不认识该参数，先新后旧重试。
    _export_kwargs = dict(
        input_names=["x", "x_length", "noise_scale", "length_scale", "noise_scale_w", "sid"],
        output_names=["y"],
        dynamic_axes={"x": {0: "N", 1: "L"}, "x_length": {0: "N"}, "y": {0: "N", 2: "L"}},
        do_constant_folding=True,
    )
    _args = (x, torch.tensor([x.shape[1]], dtype=torch.int64),
             torch.tensor([0.667], dtype=torch.float32),
             torch.tensor([1.0], dtype=torch.float32),
             torch.tensor([0.8], dtype=torch.float32),
             torch.tensor([0], dtype=torch.int64))
    try:
        torch.onnx.export(model, _args, str(out), opset_version=13,
                          dynamo=False, **_export_kwargs)
    except TypeError:
        # 旧 torch 无 dynamo 形参 → 原生就是 TorchScript 路径，直接导
        torch.onnx.export(model, _args, str(out), opset_version=13, **_export_kwargs)
    meta = {
        "model_type": "vits",
        "comment": "mtts-self-trained-aishell3-22050",
        "language": "Chinese",
        "add_blank": int(hps.data.add_blank),
        "n_speakers": int(hps.data.n_speakers),
        "sample_rate": int(hps.data.sampling_rate),
        "punctuation": ", . : ; ! ? ， 。 ： ； ！ ？ 、",
    }
    add_meta_data(str(out), meta)
    print(f"导出 {out}（fp32，metadata={meta}）")

    # ── 配套文件：产完整底模目录，整目录拷进 数据目录/models/offline/ 即可用 ──
    base = out.parent
    print("\n── 配套文件落盘 ──")

    # config.json：训练 hps 本身。引擎 finetune 的三方校验
    # （config ↔ ONNX metadata ↔ G_*.pth，见 finetune.py）读的就是这套字段。
    cfg_dst = base / "config.json"
    shutil.copyfile(args.config, cfg_dst)
    print(f"  {cfg_dst}  ← {args.config}")

    # G_AISHELL.pth：训练权重整份复制（微调预训练用，约与 ckpt 同大小）。
    # _train_weight 按 G_*.pth 通配发现，命名沿用底模约定。
    g_dst = base / "G_AISHELL.pth"
    shutil.copyfile(args.g_ckpt, g_dst)
    print(f"  {g_dst}  ← {args.g_ckpt}")

    # tokens.txt / lexicon.txt：前端词表与发音词典。默认取训练仓 aishell3/
    # （与 text/symbols.py 同源生成）；行数对不上词表时告警——词表错位
    # 是"合成乱码/跳字"的头号来源，宁可信其有。
    assets = Path(args.assets_dir)
    for name in ("tokens.txt", "lexicon.txt"):
        src = assets / name
        if not src.is_file():
            raise RuntimeError(f"缺少前端资源 {src}（用 --assets-dir 指定目录）")
        shutil.copyfile(src, base / name)
        n = count_tokens(src)
        mark = "OK" if name != "tokens.txt" or n == len(symbols) else \
               f"警告：tokens 行数 {n} ≠ symbols 词表 {len(symbols)}，请核对词表来源！"
        print(f"  {base / name}  ← {src}   {mark}")

    # dict/ 与 *.fst：手机端 sherpa 前端资源（cppjieba 词典 + 文本正规化），
    # 与模型权重无关。仅当显式给出 --frontend-dir（如 theresa 底模目录）时
    # 复制；缺省跳过——aishell3 系词表本就走非 jieba 路径，缺 fst 只损失
    # 数字/日期转读，不影响基础合成。
    if args.frontend_dir:
        fe = Path(args.frontend_dir)
        dict_src = fe / "dict"
        if dict_src.is_dir():
            shutil.copytree(dict_src, base / "dict", dirs_exist_ok=True)
            print(f"  {base / 'dict/'}  ← {dict_src}")
        fst_copied = []
        for f in fe.iterdir():
            if f.suffix in (".fst", ".far"):
                shutil.copyfile(f, base / f.name)
                fst_copied.append(f.name)
        if fst_copied:
            print(f"  {base}/({' '.join(sorted(fst_copied))})  ← {fe}")
        else:
            print(f"  警告：{fe} 下没有 *.fst/*.far 可复制")
    else:
        print("  （未指定 --frontend-dir：跳过 dict/ 与 *.fst；"
              "需要手机端数字/日期转读时再补）")

    # 就位校验：与引擎 _find_base_model 同口径——目录里必须 model.onnx +
    # tokens.txt + lexicon.txt 三件齐才算有效底模，这里提前替用户查一遍。
    missing = [n for n in ("model.onnx", "config.json", "G_AISHELL.pth",
                           "tokens.txt", "lexicon.txt")
               if not (base / n).is_file()]
    if missing:
        raise RuntimeError(f"产出目录缺文件：{missing}")

    # 完成标记：应用下载器（download.rs）收尾会写 .download_complete.json，
    # 引擎中心的「权重就绪」判定第一关就查它（assets.rs::detect_weights）。
    # 手工拷入的目录天然没有 → UI 永远显示「权重未下载」。导出即自动补上，
    # 整目录拷进 models/offline/ 后刷新即可被识别，无需再手工造标记。
    import datetime
    all_files = [p for p in base.rglob("*") if p.is_file()]
    marker = {
        "engine_id": "offline",
        "mirror": "manual",
        "repo": meta.get("comment", "mtts-self-trained-base"),
        "files": len(all_files),
        "bytes": sum(p.stat().st_size for p in all_files),
        "finished_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    (base / ".download_complete.json").write_text(
        json.dumps(marker, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  {base / '.download_complete.json'}  （应用权重就绪标记）")

    print(f"\n✓ 完整底模目录就绪：{base.resolve()}")
    print("  下一步：整目录内容拷到 桌面/MultiTTS-Studio/models/offline/ 下"
          "（替换原底模，勿与 theresa 文件混放），刷新引擎中心即显示已就绪。")


if __name__ == "__main__":
    main()
