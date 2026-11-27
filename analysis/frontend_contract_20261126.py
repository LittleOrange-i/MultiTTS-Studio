# -*- coding: utf-8 -*-
"""TextFrontend 与 sherpa-onnx 端侧前端的**逐 token 契约对拍**（2026-11-26）。

## 为什么需要它

`mtts_engine.vits.TextFrontend` 的 plain 模式必须与手机端 MultiTTS 内置
sherpa-onnx 的中文前端逐 token 一致：构建期探针/试听/验收用的 token 序列
就是手机上真正送进 ONNX 的序列，否则「本地像、手机不像」（2026-11-26 审计
定位的 P0 根因：旧版把全角标点整段丢弃、无断句、无跨词最大匹配）。

## 方法：回显模型（echo ONNX）

构造一个 `y[N,1,L] = float(x[N,L])` 的假 VITS ONNX，让 sherpa 的
`OfflineTts.generate()` 把它实际计算出的 token 序列原样"合成"出来——
每个样本点的值就是 token id。由此拿到端侧前端的**黑盒精确输出**，
不依赖任何源码假设。

## 口径说明（重要）

- 手机端 MultiTTS 1.8.3 捆绑 sherpa-onnx **v1.12.10**（.so 版本串实证），
  对 `jieba=1` 的 plain 底模（theresa）走 `JiebaLexicon`（jieba 分词 +
  词表前向最大匹配）—— `TextFrontend._plain_ids` 即按该算法实现；
- 本机 pip 的 sherpa-onnx 若 ≥1.12.26 已改走 `CharacterLexicon`
  （逐字 + PhraseMatcher），与 1.12.10 在**多音字与空格 token** 上存在
  真实分叉（例：「长长的」1.12.10 读 zhǎng、1.13.8 读 cháng；英文间空格
  1.12.10 写 space token、1.13.8 丢弃）。这些分叉是**两个上游版本的
  行为差异**，不是本实现的错误 —— 本脚本把它们单列为 `known_divergence`
  供人工复核，不计入失败；
- 对无分叉的句子（绝大多数），本实现与 oracle 必须逐 token 全等。

## 用法

    python analysis/frontend_contract_20261126.py --model-dir <底模目录>

需已安装 sherpa-onnx、onnx、numpy、jieba。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent / "engine"
sys.path.insert(0, str(ENGINE))

import numpy as np  # noqa: E402
import onnx  # noqa: E402
import sherpa_onnx  # noqa: E402
from onnx import TensorProto, helper  # noqa: E402

from mtts_engine.sources import CORPUS_TEXTS  # noqa: E402
from mtts_engine.vits import TextFrontend, read_tokens  # noqa: E402

# 已知的两版本（1.12.10 JiebaLexicon vs ≥1.12.26 CharacterLexicon）真实分叉：
# 命中这些用例时，差异属于上游行为差异，只报告不计失败。
KNOWN_DIVERGENCE = {
    "长长的队伍", "长长的火车穿过隧道。",
    "银行门口排着长长的队伍，大家都很安静。",
    "咖啡已经凉了，要不要我再帮你热一下。",
    "这种花春天开得最早。", "别着急，慢慢说，我听着呢。",
    "她戴着眼镜，看起来很有学问。", "明天要不要一起去爬山？",
    "车子限速一百二十公里，请不要超速。",
    "Hello world 你好", "  你好  ",
}


def build_echo_onnx(out_path: Path, *, add_blank: int) -> None:
    """生成回显 ONNX：输出 = float(输入 token id)，逐样本可读回 token 序列。"""
    x = helper.make_tensor_value_info("x", TensorProto.INT64, ["N", "L"])
    xl = helper.make_tensor_value_info("x_length", TensorProto.INT64, ["N"])
    ns = helper.make_tensor_value_info("noise_scale", TensorProto.FLOAT, [1])
    ls = helper.make_tensor_value_info("length_scale", TensorProto.FLOAT, [1])
    nw = helper.make_tensor_value_info("noise_scale_w", TensorProto.FLOAT, [1])
    sid = helper.make_tensor_value_info("sid", TensorProto.INT64, [1])
    y = helper.make_tensor_value_info("y", TensorProto.FLOAT, ["N", 1, "L"])
    axes = helper.make_tensor("axes", TensorProto.INT64, [1], [1])
    graph = helper.make_graph(
        [helper.make_node("Cast", ["x"], ["xf"], to=TensorProto.FLOAT),
         helper.make_node("Unsqueeze", ["xf", "axes"], ["y"])],
        "echo", [x, xl, ns, ls, nw, sid], [y], [axes])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)])
    model.ir_version = 8
    for k, v in {"model_type": "vits", "comment": "echo", "language": "Chinese",
                 "jieba": "1", "add_blank": str(add_blank), "n_speakers": "804",
                 "sample_rate": "22050", "punctuation": ", . ! ? - ~ …"}.items():
        p = model.metadata_props.add()
        p.key, p.value = k, v
    onnx.save(model, str(out_path))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-dir", default=r"C:\Users\LY\Desktop\MultiTTS-Studio\models\offline")
    ap.add_argument("--extra", nargs="*", default=[
        "今天天气很好，我们一起去公园散步吧。",
        "你好，世界。再见！", "我坐着坐着就睡着了", "2026年11月26日",
        "Hello world 你好", "  你好  ", "中华人民共和国，万岁！",
        "你好、你好；你好：你好～", "你还以为你今天不来了呢。",
    ])
    a = ap.parse_args()
    base = Path(a.model_dir)
    if not (base / "tokens.txt").is_file():
        print(f"模型目录不存在或缺少 tokens.txt：{base}")
        return 2
    print(f"sherpa-onnx oracle 版本：{sherpa_onnx.__version__}")
    print(f"模型目录：{base}")

    echo = Path(__file__).parent / "_echo_contract.onnx"
    build_echo_onnx(echo, add_blank=1)
    tts = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(vits=sherpa_onnx.OfflineTtsVitsModelConfig(
            model=str(echo), lexicon=str(base / "lexicon.txt"),
            tokens=str(base / "tokens.txt"), dict_dir=str(base / "dict"),
            noise_scale=0.0, noise_scale_w=0.0, length_scale=1.0, data_dir=""),
        provider="cpu", num_threads=1), max_num_sentences=1))

    fe = TextFrontend(base, punctuation=", . ! ? - ~ …", add_blank=True)
    tokens = read_tokens(base / "tokens.txt")
    inv = {v: k for k, v in tokens.items()}
    cases = CORPUS_TEXTS + list(a.extra)
    hard_fail, known_diff, ok = [], [], 0
    for t in cases:
        oracle = [int(round(float(v))) for v in tts.generate(t, sid=0, speed=1.0).samples]
        ours = fe(t)
        if ours == oracle:
            ok += 1
            continue
        (known_diff if (t in KNOWN_DIVERGENCE or t.strip() in KNOWN_DIVERGENCE)
         else hard_fail).append(t)
        if t not in KNOWN_DIVERGENCE and t.strip() not in KNOWN_DIVERGENCE:
            for k, (o, u) in enumerate(zip(oracle, ours)):
                if o != u:
                    print(f"  [HARD] {t!r} @ {k}: oracle "
                          f"{[inv.get(i, i) for i in oracle[max(0, k-4):k+6]]} vs "
                          f"ours {[inv.get(i, i) for i in ours[max(0, k-4):k+6]]}")
                    break
            else:
                print(f"  [HARD] {t!r} len oracle={len(oracle)} ours={len(ours)}")

    # ── 不受版本分叉影响的硬性不变量 ─────────────────────────────
    inv_fail = []
    probe = "你好，世界。再见！"
    ids = fe(probe)
    # 1) 全角标点必须产出 token（旧 bug：整段丢弃）
    if tokens.get("，") not in ids and tokens.get(",") not in ids:
        inv_fail.append("全角逗号未产出 token")
    # 2) 标点断句：AddBlank 逐句 → 断点处出现连续两个 blank(0)
    if not any(ids[i] == 0 and ids[i + 1] == 0 for i in range(len(ids) - 1)):
        inv_fail.append("标点后未断句（无连续双 blank）")
    # 3) 逐字回退（无 jieba 时）也应产出标点 token
    fe_nj = TextFrontend(base, punctuation=", . ! ? - ~ …", add_blank=True, jieba=False)
    ids_nj = fe_nj(probe)
    if tokens.get("，") not in ids_nj and tokens.get(",") not in ids_nj:
        inv_fail.append("逐字退化模式下全角逗号未产出 token")

    print(f"\n逐 token 全等：{ok}/{len(cases)}")
    print(f"已知版本分叉（1.12.10 Jieba vs ≥1.12.26 Character，不计失败）：{len(known_diff)}")
    for t in known_diff:
        print(f"  [known] {t!r}")
    print(f"硬失败：{len(hard_fail)}")
    for t in hard_fail:
        print(f"  [hard ] {t!r}")
    print(f"硬性不变量失败：{inv_fail if inv_fail else '无'}")
    echo.unlink(missing_ok=True)
    return 0 if (not hard_fail and not inv_fail) else 1


if __name__ == "__main__":
    raise SystemExit(main())
