"""sherpa-onnx VITS 模型封装：文本前端、动态说话人表、ONNX 图手术与资源装配。

## 为什么可以「注入第 175 个音色」
官方 `vits-aishell3.onnx` 里 `model.emb_g.weight` 是一个 **[174, 256] 的裸 initializer**，
`Gather(sid)` 直接从中取一行作为全局说话人条件 `g`。因此：
1. 开发期：把这个 initializer 提成 **graph input**，就能在单个 ORT 会话里
   任意替换整张说话人表，快速评估上千个候选音色（免反复加载 116MB 模型）；
2. 交付期：把求得的第 175 行烘焙回 initializer、把 metadata `n_speakers` 改成 175，
   生成 `model.onnx`。MultiTTS 的 sherpa 引擎读 `speakerId=174` 即可发音。

模型来源与导出契约见 `engine/vendor/vits_chinese/export_onnx_aishell3.py`。
"""
from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import onnx
import onnxruntime as ort
from onnx import TensorProto, helper, numpy_helper

from .util import log

EMB_NAME_HINT = "emb_g.weight"
RESOURCE_SUFFIXES = (".txt", ".fst", ".far", ".json", ".bin")

# sherpa-onnx `csrc/lexicon.cc::ConvertTextToTokenIdsChinese` 的标点约定。
# 训练（本模块）与手机端推理（MultiTTS 内置 sherpa-onnx）必须使用同一套
# 符号序列，否则模型会把 `sp` 当成训练时没见过的音素，直接损伤发音与音色。
PUNCT_BREAK = set(".;!?-:。；！？：”")     # 句末标点：插 pad + eos，并重新起句
PUNCT_SOFT = set(",，、“")                 # 句中标点：只插 pad，不断句
PUNCTUATIONS = PUNCT_BREAK | PUNCT_SOFT


def read_tokens(path: str | Path) -> dict[str, int]:
    out: dict[str, int] = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        parts = line.strip().split()
        if len(parts) == 1:
            out[" "] = int(parts[0])
        elif len(parts) >= 2:
            out[parts[0]] = int(parts[1])
    return out


def read_lexicon(path: str | Path) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) >= 2:
            out[parts[0]] = parts[1:]
    return out


class TextFrontend:
    """中文 char → sherpa-onnx VITS 音素 id（与手机端加载器同一套规则）。

    ## 为什么不沿用 `test_onnx_aishell3.py::get_text`

    上游示例脚本把空格映射成 `sil`、直接丢弃标点；但离线包装进 MultiTTS 后，
    真正执行推理的是内置 **sherpa-onnx**，它的
    `csrc/lexicon.cc::ConvertTextToTokenIdsChinese` 规则是：

    - 首尾各一个 `sil`，末尾 `eos`；
    - 标点：优先写 `#0`（pad），句末标点额外写 `eos` 并重新起句（写 `sil`）；
    - 空格/未知字符：OOV，直接跳过；
    - 汉字：写 `lexicon` 里该字的音素序列（AISHELL3 每条本身以 `#0` 结尾）；
    - `add_blank=true` 时再在整串 token 间插入 0。

    训练集、探针、交付态复验与手机端必须逐 token 一致，否则 `sp` 会被当成
    训练中从未出现的音素，造成停顿、吞字甚至音色劣化。
    """

    def __init__(
        self,
        model_dir: str | Path,
        *,
        punctuation: str | None = None,
        add_blank: bool = False,
    ):
        d = Path(model_dir)
        self.tokens = read_tokens(d / "tokens.txt")
        self.lexicon = read_lexicon(d / "lexicon.txt")
        self.sil = self.tokens.get("sil", 0)
        self.eos = self.tokens.get("eos", 1)
        self.sp = self.tokens.get("sp", 2)
        self.pad = self.tokens.get("#0")
        # sherpa 的 pad 回退顺序：`#0` → `sil`
        self.punct_token = self.pad if self.pad is not None else self.sil
        # `punctuation` 来自 ONNX metadata；它只决定“要不要插 pad”。
        # 即使缺省，句末标点仍按 sherpa 的硬编码规则断句（与运行时一致）。
        self.punct_pad = (
            {c for c in punctuation if c in PUNCTUATIONS}
            if punctuation
            else set(PUNCTUATIONS)
        )
        self.add_blank = bool(add_blank)

    def oov_chars(self, text: str) -> set[str]:
        """返回底模 lexicon 无法表示的字符（标点/空格除外）。

        用于在构造微调集前剔除“音频里有、音素里没有”的语料：ASR 常输出
        阿拉伯数字/英文，而 AISHELL3 lexicon 只有汉字音素。静默丢弃会让
        音频与音素序列错位，训练出的音色/韵律必然受损。
        """
        text = text.lower()
        return {
            ch for ch in text
            if ch not in PUNCTUATIONS and not ch.isspace() and ch not in self.lexicon
        }

    def __call__(self, text: str) -> list[int]:
        # 与 sherpa 的 ToLowerCase 对齐（中文不受影响，ASCII 词条可命中 lexicon）
        text = text.lower()
        # 按 sherpa 的“句子”粒度组织：句末标点会结束当前句，并以 sil 开新句。
        # add_blank 是**逐句**插入 0 后再拼接，与 OfflineTtsImpl 的调用方式一致。
        sentences: list[list[int]] = []
        cur: list[int] = [self.sil]
        for ch in text:
            if ch in PUNCTUATIONS:
                if ch in self.punct_pad:
                    cur.append(self.punct_token)
                if ch not in PUNCT_SOFT:
                    cur.append(self.eos)
                    sentences.append(cur)
                    cur = [self.sil]
                continue
            if ch.isspace():
                # sherpa-onnx 中文前端对空格按 OOV 跳过，不写 `sp`/`sil`
                continue
            phones = self.lexicon.get(ch)
            if not phones:
                continue
            cur.extend(self.tokens[p] for p in phones if p in self.tokens)
        cur.extend([self.sil, self.eos])
        sentences.append(cur)

        ids: list[int] = []
        for sent in sentences:
            if self.add_blank:
                # 与 sherpa-onnx OfflineTtsImpl::AddBlank 一致：0 为 blank id
                blanked = [0] * (len(sent) * 2 + 1)
                blanked[1::2] = sent
                ids.extend(blanked)
            else:
                ids.extend(sent)
        return ids


class VitsModel:
    """持有原始 ONNX + 一个「说话人表可替换」的推理会话。"""

    def __init__(self, onnx_path: str | Path, threads: int = 4):
        self.path = Path(onnx_path)
        if not self.path.is_file():
            raise FileNotFoundError(f"VITS ONNX 不存在：{self.path}")
        so = ort.SessionOptions()
        so.inter_op_num_threads = 1
        so.intra_op_num_threads = max(1, int(threads))
        so.log_severity_level = 3
        self.ort_opts = so
        # 只用一个临时会话读 metadata；读完立即释放，避免常驻两个 ORT 会话
        # （每个会话都会持有完整模型权重，内存接近翻倍）。
        probe_session = ort.InferenceSession(str(self.path), sess_options=so,
                                             providers=["CPUExecutionProvider"])
        self.meta = dict(probe_session.get_modelmeta().custom_metadata_map)
        del probe_session
        self.sample_rate = int(self.meta.get("sample_rate", 8000))
        self.n_speakers = int(self.meta.get("n_speakers", 0))
        self.add_blank = int(self.meta.get("add_blank", 0)) != 0
        self.model_type = self.meta.get("model_type", "vits")

        model = onnx.load(str(self.path))
        idx = -1
        for i, ini in enumerate(model.graph.initializer):
            if ini.name.endswith(EMB_NAME_HINT) and len(ini.dims) == 2:
                idx = i
                break
        if idx < 0:
            raise RuntimeError(f"ONNX 里找不到说话人嵌入表 {EMB_NAME_HINT}（该模型可能不是多说话人 VITS）")
        emb = model.graph.initializer[idx]
        self.emb_name = emb.name
        self.gin = int(emb.dims[1])
        # initializer 可能把数值放在 raw_data，也可能放在 float_data（甚至 fp16）。
        # 旧实现只读 raw_data：遇到 float_data 模型会 reshape 失败，遇到 fp16
        # 会按 fp32 误读，两种都会让说话人表整体错位 —— 手机端音色必然失真。
        try:
            table = numpy_helper.to_array(emb)
            self.table = np.asarray(table, dtype=np.float32).reshape(
                int(emb.dims[0]), self.gin).copy()
        except Exception:
            self.table = np.frombuffer(emb.raw_data, dtype=np.float32).reshape(
                int(emb.dims[0]), self.gin).copy()
        if self.table.shape[0] != self.n_speakers:
            raise RuntimeError(f"说话人表行数 {self.table.shape[0]} 与 metadata n_speakers={self.n_speakers} 不符")

        # 提成 graph input，构造动态会话
        del model.graph.initializer[idx]
        model.graph.input.append(helper.make_tensor_value_info(self.emb_name, TensorProto.FLOAT,
                                                              [None, self.gin]))
        self.dyn_blob = model.SerializeToString()
        self.session = ort.InferenceSession(self.dyn_blob, sess_options=so,
                                            providers=["CPUExecutionProvider"])
        log("info", f"VITS 已加载：{self.model_type} / {self.n_speakers} 说话人 / {self.sample_rate}Hz / gin={self.gin}")

    def synth(
        self,
        ids: list[int],
        sid: int,
        table: np.ndarray | None = None,
        *,
        noise_scale: float = 0.667,
        noise_scale_w: float = 0.8,
        length_scale: float = 1.0,
    ) -> np.ndarray:
        x = np.asarray([ids], dtype=np.int64)
        feeds = {
            "x": x,
            "x_length": np.array([x.shape[1]], dtype=np.int64),
            "noise_scale": np.array([noise_scale], dtype=np.float32),
            "length_scale": np.array([length_scale], dtype=np.float32),
            "noise_scale_w": np.array([noise_scale_w], dtype=np.float32),
            "sid": np.array([int(sid)], dtype=np.int64),
            self.emb_name: (self.table if table is None else np.ascontiguousarray(table, dtype=np.float32)),
        }
        y = self.session.run(None, feeds)[0]
        return np.asarray(y, dtype=np.float32).reshape(-1)

    def synth_with_row(self, ids, row: np.ndarray, **kw) -> np.ndarray:
        table = np.vstack([self.table, np.asarray(row, np.float32).reshape(1, self.gin)])
        return self.synth(ids, self.table.shape[0], table, **kw)

    def bake(self, row: np.ndarray, out_path: str | Path, *, extra_meta: dict | None = None) -> str:
        """把新的说话人行烘焙进 initializer，产出可直接交付的 model.onnx。"""
        model = onnx.load(str(self.path))
        target = None
        for ini in model.graph.initializer:
            if ini.name == self.emb_name:
                target = ini
                break
        if target is None:
            raise RuntimeError("烘焙失败：原模型缺少说话人表")
        new_table = np.vstack([self.table, np.asarray(row, np.float32).reshape(1, self.gin)])
        target.dims[0] = new_table.shape[0]
        # 显式声明 float32：若底模 initializer 原是 fp16，只改 raw_data 会让
        # ORT 按 fp16 解释 fp32 字节，整张说话人表错位（音色完全偏离）。
        target.data_type = TensorProto.FLOAT
        target.raw_data = np.ascontiguousarray(new_table, dtype=np.float32).tobytes()
        target.ClearField("float_data")
        target.ClearField("double_data")
        target.ClearField("int64_data")
        found = False
        for prop in model.metadata_props:
            if prop.key == "n_speakers":
                prop.value = str(new_table.shape[0])
                found = True
        if not found:
            model.metadata_props.add(key="n_speakers", value=str(new_table.shape[0]))
        # 记录新音色所在行，供 Rust 组包器自动填写 speakerId。
        merged_meta = {"mtts_speaker_id": str(new_table.shape[0] - 1)}
        if extra_meta:
            merged_meta.update(extra_meta)
        for k, v in merged_meta.items():
            for prop in model.metadata_props:
                if prop.key == k:
                    prop.value = str(v)
                    break
            else:
                model.metadata_props.add(key=k, value=str(v))
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        onnx.save(model, str(out))
        return str(out)


def copy_model_resources(base_dir: str | Path, out_dir: str | Path, *, include_far: bool = True) -> list[str]:
    """复制 G2P / 文本正则资源（不含 .onnx / .pth），与底模逐字一致。"""
    src, dst = Path(base_dir), Path(out_dir)
    dst.mkdir(parents=True, exist_ok=True)
    copied = []
    for p in sorted(src.iterdir()):
        if not p.is_file():
            if p.is_dir() and p.name == "dict":
                shutil.copytree(p, dst / "dict", dirs_exist_ok=True)
                copied.append("dict/")
            continue
        low = p.name.lower()
        # 下载器残留 / 隐藏文件 / 说明文档不进包：
        # 真实语音包里没有这些，且隐藏文件会让 MultiTTS 解压时提前失败一次。
        # README* 尤其危险：sherpa 加载器会读模型目录里的 README 来判定
        # Kokoro/Kitten/Matcha 分支，混入一份无关说明可能让 VITS 走错分支。
        if low.startswith(".") or low.startswith("readme"):
            continue
        if low.endswith((".onnx", ".pth", ".pt", ".md", ".gitattributes")):
            continue
        if low.endswith(".far") and not include_far:
            continue
        if low.endswith(RESOURCE_SUFFIXES) or low.endswith(".far"):
            shutil.copy2(p, dst / p.name)
            copied.append(p.name)
    return copied
