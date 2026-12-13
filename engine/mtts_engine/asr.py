"""本地 ASR（sherpa-onnx 离线 Paraformer-zh）：给参考音频切片补转写文本。

用途：微调需要「音频 + 文本」对，而用户参考音频是整条转译流水线里唯一的
**真实目标音频** —— 此前因为没转写进不了微调集。本模块用引擎中心下载的
`sherpa-onnx-paraformer-zh-2023-09-14`（int8，约 230MB）在本地转写切片。

依赖两样东西，缺任何一样都返回 None 由调用方降级（绝不阻断构建）：
1. `sherpa-onnx` Python 包（随 PyTorch TTS 环境的 extra_packages 安装，见 runtime.rs）；
2. 模型目录 `models/asr`（或历史落点 `engines/asr`），含 model.int8.onnx + tokens.txt。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

# 与 Rust 侧 assets.rs::weights_candidates 的落点约定保持一致
MODEL_DIR_CANDIDATES = ("models/asr", "engines/asr")

# 纯 ASCII 也放行（如纯数字串），其余交给 TextFrontend：标点→sp、
# 未知字符静默跳过 —— 这里只做最小清洗，不做激进过滤
_PUNCT_STRIP = "，。！？、：；,.!?:; \t\r\n\"'“”‘’…—-"


def find_asr_model(data_dir: str | Path | None) -> Path | None:
    """在数据目录里找 Paraformer 模型目录（tokens.txt + 任一 model.onnx）。"""
    if not data_dir:
        return None
    for rel in MODEL_DIR_CANDIDATES:
        d = Path(data_dir) / rel
        if not (d / "tokens.txt").is_file():
            continue
        # 过小文件不是模型（Git LFS 指针 / 下载中断）；ASR 图约 230MB，
        # 1 MiB 下限不会误杀，但能避免选中坏文件后报难懂的加载错误。
        for name in ("model.int8.onnx", "model.onnx"):
            p = d / name
            if p.is_file() and p.stat().st_size > 1 << 20:
                return d
    return None


def clean_text(text: str) -> str:
    """ASR 输出最小清洗：去首尾空白与常见标点，压掉句中多余空白。"""
    t = (text or "").strip(_PUNCT_STRIP)
    return " ".join(t.split())


class ParaformerAsr:
    """sherpa-onnx 离线 Paraformer 中文转写（int8 优先，CPU 即可）。"""

    def __init__(self, model_dir: str | Path, *, num_threads: int = 2):
        import sherpa_onnx  # 延迟导入：包未安装时让 try_load 捕获 ImportError

        d = Path(model_dir)
        model = d / "model.int8.onnx"
        if not model.is_file():
            model = d / "model.onnx"
        if not model.is_file() or not (d / "tokens.txt").is_file():
            raise FileNotFoundError(f"ASR 模型不完整：{d}（需要 model(.int8).onnx + tokens.txt）")
        self.model_dir = d
        self.recognizer = sherpa_onnx.OfflineRecognizer.from_paraformer(
            paraformer=str(model),
            tokens=str(d / "tokens.txt"),
            num_threads=max(1, int(num_threads)),
            sample_rate=16000,
            feature_dim=80,
            decoding_method="greedy_search",
        )

    def transcribe(self, wav16k: np.ndarray) -> str:
        """转写一段 16kHz float32 单声道音频，返回原始文本（可能为空）。"""
        w = np.asarray(wav16k, dtype=np.float32).reshape(-1)
        if w.size < 1600:  # <0.1s 不值得转
            return ""
        stream = self.recognizer.create_stream()
        stream.accept_waveform(16000, w)
        self.recognizer.decode_stream(stream)
        return (stream.result.text or "").strip()


def try_load(data_dir: str | Path | None, *, num_threads: int = 2) -> ParaformerAsr | None:
    """尽力加载 ASR；包/模型缺失或加载失败一律返回 None（调用方降级）。

    同一进程内按模型目录缓存实例：构建流程里参考音频转写（build.py::
    _reference_asr_pairs）与语料回验（_corpus_asr_gate）会先后各调一次，
    230MB 的 int8 模型只应加载一次。构建为单线程流程，无需加锁。
    """
    global _LOADED
    d = find_asr_model(data_dir)
    if d is None:
        return None
    key = str(d)
    if _LOADED and _LOADED[0] == key:
        return _LOADED[1]
    try:
        m = ParaformerAsr(d, num_threads=num_threads)
    except Exception as e:  # ImportError / FileNotFoundError / 模型损坏
        from .util import log
        log("warn", f"ASR 模型加载失败（{e}），参考音频转写已跳过")
        return None
    _LOADED = (key, m)
    return m


# (model_dir, instance)：同目录复用，见 try_load
_LOADED: tuple[str, ParaformerAsr] | None = None
