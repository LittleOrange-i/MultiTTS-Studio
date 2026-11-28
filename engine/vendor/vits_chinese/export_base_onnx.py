#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把自训底模 checkpoint 导出为 MultiTTS-Studio 可用底模（sherpa 兼容 ONNX）。

与 export_onnx_aishell3.py 的差别（本脚本服务“自训底模”落地）：
  1. config / checkpoint 路径参数化（不写死 jackyqs 下载路径）；
  2. 显式校验 emb_g 行数 == config.n_speakers（行号即 sid 契约）；
  3. 直接在 metadata 写全引擎依赖的键（model_type/add_blank/n_speakers/
     sample_rate/punctuation）—— 引擎 VitsModel 与组包器都按这套键解析；
  4. 产出 int8 量化版（组包可选更小的包体）；
  5. 打印「底模目录组装清单」—— 落到 models/ 后引擎立即可用。

用法（在 vendor/vits_chinese 目录下，训练完成后）：
  python export_base_onnx.py \
      --config configs/aishell3_22050.json \
      --g-ckpt logs/aishell3_22050/G_990000.pth \
      --out ../dist/aishell3-22050/model.onnx
"""
import argparse
from pathlib import Path
from typing import Any, Dict

import onnx
import torch
from onnxruntime.quantization import QuantType, quantize_dynamic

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


@torch.no_grad()
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True, help="训练用的 config.json")
    ap.add_argument("--g-ckpt", required=True, help="训练产出的 G_*.pth")
    ap.add_argument("--out", required=True, help="输出 model.onnx 路径")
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

    out_int8 = out.with_name(out.name.replace(".onnx", ".int8.onnx"))
    quantize_dynamic(model_input=str(out), model_output=str(out_int8),
                     weight_type=QuantType.QUInt8)
    print(f"导出 {out_int8}（int8）")

    print("\n── 底模目录组装清单（放到 数据目录/models/<底模名>/ 下）──")
    base = out.parent
    for f in ("model.onnx", "config.json", "G_AISHELL.pth", "tokens.txt",
              "lexicon.txt", "dict/", "phone.fst", "number.fst", "date.fst",
              "new_heteronym.fst"):
        print(f"  {base / f}")
    print("其中：G_AISHELL.pth = 本次 G_*.pth 重命名；tokens.txt/lexicon.txt 复制"
          " vendor aishell3/ 下同名文件；dict/ 与 *.fst 复制现 theresa 底模目录"
          "（前端资源与模型无关）。")


if __name__ == "__main__":
    main()
