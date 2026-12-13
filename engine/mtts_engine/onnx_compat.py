"""端侧（手机 sherpa-onnx）ONNX 算子兼容性检查。

2026-12-12 真机崩溃实证：MultiTTS 1.8.3 内置 sherpa-onnx v1.12.10 的
ONNX Runtime 构建**没有 ConvInteger kernel**：

    OfflineTts_newFromFile: Could not find an implementation for
    ConvInteger(10) node with name '/sdp/cond/Conv_quant'

而 ``onnxruntime.quantization.quantize_dynamic(op_types_to_quantize=["Conv"])``
在 ORT 1.31 下产出的正是 QOperator 格式（Conv → ConvInteger +
DynamicQuantizeLinear）。桌面 ORT 1.31 有这个 kernel，所以本地 CPU 烟测
全绿，手机一加载就崩 —— **「本地能跑」不等于「端侧能跑」**。

因此交付模型默认走 fp32；要量化必须先过本模块的检查。
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path

# 端侧 sherpa-onnx 1.12.10（MultiTTS 1.8.3）确认缺失的算子。
# 只放**实测确认**的条目；MatMulInteger / DynamicQuantizeLinear / QLinearConv
# 在 sherpa 官方 int8 模型里大量出现，端侧可用，不要误加。
UNSAFE_OPS: dict[str, str] = {
    "ConvInteger": "sherpa-onnx 1.12.10 无 ConvInteger kernel；"
                   "动态量化 Conv 会产出该节点",
}


def unsafe_ops(path: str | Path) -> dict[str, int]:
    """返回模型里端侧不支持的算子及出现次数（空 dict = 可用）。"""
    import onnx

    mod = onnx.load(str(path), load_external_data=False)
    counts = Counter(n.op_type for n in mod.graph.node)
    return {k: counts[k] for k in UNSAFE_OPS if counts.get(k)}


def unsafe_ops_from_bytes(blob: bytes) -> dict[str, int]:
    """同 ``unsafe_ops``，但输入是内存里的 ONNX 字节（组包自检用）。"""
    import onnx

    mod = onnx.ModelProto()
    mod.ParseFromString(blob)
    counts = Counter(n.op_type for n in mod.graph.node)
    return {k: counts[k] for k in UNSAFE_OPS if counts.get(k)}


def describe(bad: dict[str, int]) -> str:
    """把检查结果翻译成一句可读的修法。"""
    detail = "、".join(f"{k}×{v}" for k, v in bad.items())
    reasons = "；".join(UNSAFE_OPS[k] for k in bad if k in UNSAFE_OPS)
    return (f"模型含端侧不支持的算子 {detail}（{reasons}）。"
            "手机端会在加载时抛 OfflineTts_newFromFile 并闪退；"
            "请改用 fp32 交付（spec.quantize=false），或换 QDQ/QLinearConv "
            "静态量化并在真机验证后再启用。")
