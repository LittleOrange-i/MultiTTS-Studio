"""从推理 ONNX 审计 / 重建可微调的 G 权重（2026-11-22 新底座适配）。

## 为什么需要它

新底座（如 theresa）的 HF 仓库只发推理 ONNX，而微调（finetune）需要
PyTorch 权重 + config.json。本模块先做**逐层结构审计** —— 防止
"能加载但音色失真"的静默错配（这正是 finetune.py `_checkpoint_contract`
注释里警告过的失败模式），全部通过且推理图带 `enc_q`（后验编码器，
VITS 训练必需、推理图通常不含）时才重建：

- 审计通过 → 产出 `config.json` + `G_<stem>_reconstructed.pth` +
  `mtts_reconstruct.json` 侧车（记录词表大小；finetune / export 经
  `vocab_size` 参数消费）；
- 审计不通过 → 抛出带逐项差异清单的错误。

## 当前结论（theresa 实测，2026-11-22；2026-11-28 校正机制清单）

theresa.onnx（csukuangfj/vits-zh-hf-theresa，22050Hz/804 人）审计**不通过**，
该底座只能走 adapt 声纹适配路线：

1. 解码器上采样通道逐层减半 [256,128,64,32]（upsample_initial_channel 256）
   ≠ vendor 的 [512,256,128,64]（rates [8,8,2,2]）；
2. flow 卷积核 1 ≠ vendor 写死的 5；
3. 推理图**不含 enc_q**（VITS 训练的后验编码器），权重无从重建。

> 2026-11-28 校正：此前第 1 项写作「dec.conv_pre 卷积核 7 ≠ vendor 的 5」——
> 这是错的，vendor models.py 的 Generator.conv_pre 本来就是 Conv1d(.., 7, 1, padding=3)，
> theresa 在这一项上与 vendor 一致。VENDOR_DEC_PRE_KERNEL 已同步改为 7；
> 在此之前该常数甚至会把 vendor 自己导出的 ONNX 误判为「结构不兼容」。
> theresa 真正的结构死穴是上采样通道布局与无 enc_q。

因此微调路线需训练齐备的底座（ONNX + config.json + G_*.pth 同目录）：
同仓带权重的 aishell3，或自训 22050 底座（首选，见设计文档）。
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import numpy as np

from .util import log
from .vits import read_tokens

# vendor 训练代码里**写死、config 无字段**的结构常数（models.py）：
# 这些不一致无法靠改 config 兼容，必须审计拦截。
# 2026-11-28 校正：vendor models.py 的 Generator.conv_pre 是 Conv1d(.., 7, 1, padding=3)，
# 此前误记为 5 —— 旧常数会把 vendor 训练代码自己导出的 ONNX 也判成不兼容。
VENDOR_DEC_PRE_KERNEL = 7      # SynthesizerTrn.dec.conv_pre = Conv1d(.., 7, 1, padding=3)
VENDOR_FLOW_KERNEL = 5         # ResidualCouplingBlock 流层 kernel_size=5
VENDOR_ATTN_LAYERS = 6         # enc_p.encoder 层数


def _load_initializers(onnx_path: str | Path) -> dict[str, np.ndarray]:
    """读 ONNX 全部 initializer，剥掉 torch 导出的 `model.` 前缀。"""
    import onnx
    from onnx import numpy_helper

    model = onnx.load(str(onnx_path), load_external_data=False)
    out: dict[str, np.ndarray] = {}
    for ini in model.graph.initializer:
        name = ini.name
        if name.startswith("model."):
            name = name[len("model."):]
        out[name] = numpy_helper.to_array(ini)
    return out


def _read_metadata(onnx_path: str | Path) -> dict[str, str]:
    import onnx

    model = onnx.load(str(onnx_path), load_external_data=False)
    return {p.key: p.value for p in model.metadata_props}


def audit_base(onnx_path: str | Path, base_dir: str | Path) -> dict:
    """逐项审计底座 ONNX 能否作为 vendor 训练代码的微调底座。

    返回 facts（可用形状事实）并在不可用时抛 RuntimeError（带完整差异清单）。
    """
    onnx_path = Path(onnx_path)
    meta = _read_metadata(onnx_path)
    inis = _load_initializers(onnx_path)
    problems: list[str] = []
    facts: dict = {"meta": meta}

    # ── metadata 底线 ──
    if "sample_rate" not in meta:
        problems.append("metadata 缺 sample_rate（交付态采样率无从确定）")
    n_spk = int(meta.get("n_speakers", 0) or 0)

    # ── 说话人表 ──
    emb = inis.get("emb_g.weight")
    if emb is None or emb.ndim != 2:
        problems.append("缺少 emb_g.weight（不是多说话人 VITS）")
    else:
        facts["gin_channels"] = int(emb.shape[1])
        if n_spk and int(emb.shape[0]) != n_spk:
            problems.append(f"emb_g 行数 {emb.shape[0]} ≠ metadata n_speakers={n_spk}")

    # ── 文本词表：必须与 tokens.txt 一致 ──
    tokens = read_tokens(Path(base_dir) / "tokens.txt")
    facts["vocab_size"] = len(tokens)
    emb_p = inis.get("enc_p.emb.weight")
    if emb_p is None:
        problems.append("缺少 enc_p.emb.weight（文本编码词表）")
    elif int(emb_p.shape[0]) != len(tokens):
        problems.append(
            f"enc_p 词表 {int(emb_p.shape[0])} ≠ tokens.txt 条数 {len(tokens)}"
            "（训练前端与底模音素空间不一致）")
    else:
        facts["hidden_channels"] = int(emb_p.shape[1])

    # ── vendor 写死的结构常数 ──
    dec_pre = inis.get("dec.conv_pre.weight")
    if dec_pre is not None:
        facts["inter_channels"] = int(dec_pre.shape[1])
        if int(dec_pre.shape[2]) != VENDOR_DEC_PRE_KERNEL:
            problems.append(
                f"dec.conv_pre 卷积核 {int(dec_pre.shape[2])} ≠ vendor 写死的 "
                f"{VENDOR_DEC_PRE_KERNEL}（config 无此字段，无法兼容）")
    else:
        problems.append("缺少 dec.conv_pre.weight（解码器）")

    flow_pre = inis.get("flow.flows.0.pre.weight")
    if flow_pre is not None and int(flow_pre.shape[2]) != VENDOR_FLOW_KERNEL:
        problems.append(
            f"flow 卷积核 {int(flow_pre.shape[2])} ≠ vendor 写死的 "
            f"{VENDOR_FLOW_KERNEL}（config 无此字段，无法兼容）")

    n_attn = sum(1 for k in inis
                 if k.startswith("enc_p.encoder.attn_layers.") and k.endswith("conv_q.weight"))
    facts["enc_p_layers"] = n_attn
    if n_attn and n_attn != VENDOR_ATTN_LAYERS:
        problems.append(
            f"enc_p 层数 {n_attn} ≠ vendor 的 {VENDOR_ATTN_LAYERS}")

    # ── 训练必需但推理图通常不含的模块 ──
    enc_q_keys = [k for k in inis if k.startswith("enc_q.")]
    facts["enc_q"] = bool(enc_q_keys)
    if not enc_q_keys:
        problems.append(
            "推理图不含 enc_q（后验编码器）—— VITS 训练必需，权重无从重建；"
            "该底座只能走 adapt 声纹适配路线")

    if problems:
        raise RuntimeError(
            "底座结构审计不通过（微调不可用，逐项差异如下）：\n- "
            + "\n- ".join(problems)
            + f"\n（{onnx_path.name}，{meta.get('sample_rate', '?')}Hz / "
              f"{n_spk} 说话人）")
    return facts


def reconstruct_from_onnx(onnx_path: str | Path, out_dir: str | Path) -> dict:
    """审计 + 重建：产出 config.json / G_*.pth / mtts_reconstruct.json 侧车。

    审计不通过即抛错（不写任何文件）；通过时 state_dict 直接取自 ONNX
    initializer（fp32），并**完整实例化 vendor SynthesizerTrn 做键位/形状
    复核** —— 任何缺键或形状不符都在这里拦截，不留随机初始化隐患。
    """
    t0 = time.time()
    onnx_path = Path(onnx_path)
    out_dir = Path(out_dir)
    facts = audit_base(onnx_path, out_dir)
    meta = facts["meta"]
    vocab = int(facts["vocab_size"])
    inis = _load_initializers(onnx_path)
    sd = {k: np.ascontiguousarray(v, dtype=np.float32) for k, v in inis.items()
          if not k.startswith("onnx::")}

    # 以 vendor aishell3 config 为模板（train 超参不变），按 metadata 覆盖
    vendor_cfg = (Path(__file__).resolve().parent.parent / "vendor" / "vits_chinese"
                  / "aishell3" / "config.json")
    cfg = json.loads(vendor_cfg.read_text(encoding="utf-8"))
    cfg["data"]["sampling_rate"] = int(meta["sample_rate"])
    cfg["data"]["n_speakers"] = int(meta.get("n_speakers", 0))
    cfg["data"]["add_blank"] = int(meta.get("add_blank", 0)) != 0
    gin = facts.get("gin_channels")
    if gin is not None:
        cfg["model"]["gin_channels"] = gin

    # 键位/形状复核：实例化 vendor 模型并比对 state_dict（严格契约的前置）
    import torch

    import sys as _sys
    vendor_root = vendor_cfg.parent.parent
    if str(vendor_root) not in _sys.path:
        _sys.path.insert(0, str(vendor_root))
    from models import SynthesizerTrn  # noqa: E402 —— vendor 动态导入

    net = SynthesizerTrn(
        vocab,
        int(cfg["data"]["filter_length"]) // 2 + 1,
        int(cfg["train"]["segment_size"]) // int(cfg["data"]["hop_length"]),
        n_speakers=int(cfg["data"]["n_speakers"]),
        **cfg["model"],
    )
    model_keys = set(net.state_dict().keys())
    sd_keys = set(sd.keys())
    missing = sorted(model_keys - sd_keys)
    unexpected = sorted(sd_keys - model_keys)
    if missing:
        raise RuntimeError(
            f"重建不完整：vendor 模型缺 {len(missing)} 个参数（示例 {missing[:5]}）——"
            "推理图不含训练所需全部模块（如 enc_q），不能作为微调底座")
    if unexpected:
        log("warn", f"重建忽略 {len(unexpected)} 个多余参数（示例 {unexpected[:5]}）")
    shape_bad = [k for k in model_keys & sd_keys
                 if tuple(net.state_dict()[k].shape) != tuple(sd[k].shape)]
    if shape_bad:
        raise RuntimeError(
            f"重建形状不符 {len(shape_bad)} 项（示例 {shape_bad[:5]}）——"
            "底座结构与 vendor 训练代码不兼容")

    out_dir.mkdir(parents=True, exist_ok=True)
    stem = onnx_path.stem
    g_pth = out_dir / f"G_{stem}_reconstructed.pth"
    torch.save({"model": {k: torch.from_numpy(v) for k, v in sd.items()}}, str(g_pth))
    cfg_path = out_dir / "config.json"
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    sidecar = out_dir / "mtts_reconstruct.json"
    sidecar.write_text(json.dumps({
        "vocab_size": vocab,
        "source_onnx": onnx_path.name,
        "source_sha256": hashlib.sha256(onnx_path.read_bytes()).hexdigest(),
        "gin_channels": gin,
        "enc_q": facts["enc_q"],
        "reconstructed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    log("info", f"已重建微调底座：{g_pth.name} + config.json（词表 {vocab}，"
                f"{cfg['data']['sampling_rate']}Hz，耗时 {time.time() - t0:.1f}s）")
    return {"g_pth": str(g_pth), "config": str(cfg_path), "sidecar": str(sidecar),
            "vocab_size": vocab}


if __name__ == "__main__":  # 独立探针：python -m mtts_engine.reconstruct <dir>
    import sys

    d = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    onnx_files = sorted(d.glob("*.onnx"), key=lambda p: -p.stat().st_size)
    if not onnx_files:
        raise SystemExit(f"{d} 里没有 ONNX")
    try:
        facts = audit_base(onnx_files[0], d)
        print("审计通过：", {k: v for k, v in facts.items() if k != "meta"})
    except RuntimeError as e:
        print("审计不通过：\n", e)
