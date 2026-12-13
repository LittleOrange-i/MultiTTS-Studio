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

import os
import shutil
from pathlib import Path

import numpy as np
import onnx
import onnxruntime as ort
from onnx import TensorProto, helper, numpy_helper

from . import gpu
from .util import log

EMB_NAME_HINT = "emb_g.weight"


class TonedIds(list):
    """携带 melo 系声调序列的音素 id 列表（list 子类，对外行为与 list 一致）。

    ## 为什么用载体而不是改所有调用点

    build/adapt 流程里有十几处 `frontend(text)` + `model.synth(ids, sid)`
    的旧式调用 —— 逐处升级为 encode 双序列侵入面太大且极易漏改。让
    `__call__` 在 melo 系底模下返回 TonedIds（音素序列自带 .tones），
    `VitsModel.synth` 检测到就自动透传给 7 输入模型：所有既有调用点
    零改动即可工作；theresa/aishell3 系仍返回普通 list，行为不变。
    """

    tones: list[int] | None

    def __init__(self, seq=(), tones: list[int] | None = None):
        super().__init__(seq)
        self.tones = tones
RESOURCE_SUFFIXES = (".txt", ".fst", ".far", ".json", ".bin")

# sherpa-onnx `csrc/lexicon.cc::ConvertTextToTokenIdsChinese` 的标点约定。
# 训练（本模块）与手机端推理（MultiTTS 内置 sherpa-onnx）必须使用同一套
# 符号序列，否则模型会把 `sp` 当成训练时没见过的音素，直接损伤发音与音色。
PUNCT_BREAK = set(".;!?-:。；！？：”")     # 句末标点：插 pad + eos，并重新起句
PUNCT_SOFT = set(",，、“")                 # 句中标点：只插 pad，不断句
PUNCTUATIONS = PUNCT_BREAK | PUNCT_SOFT

# ── sherpa-onnx 端侧中文前端契约（2026-11-26 全量审计实证）──────────────────
#
# 手机端 MultiTTS 1.8.3 捆绑的 sherpa-onnx 为 **v1.12.10**（libsherpa-onnx-jni.so
# 符号/版本串实证），对 `jieba=1` 的 plain 系底模（theresa 等）走的是
# `csrc/jieba-lexicon.cc::JiebaLexicon` —— 而本机 pip 装的 1.13.8 已改走
# `character-lexicon.cc::CharacterLexicon`（PhraseMatcher），**两套算法不同**。
# 旧版 `_plain_ids` 与两套都不一致：全角标点被整段丢弃、无标点断句、
# 无跨词最大匹配 —— 本地探针/试听/验收的 token 序列与手机端不是同一条，
# 这就是「本地像、手机不像」的契约层根因。
#
# 下面三个常量逐条对齐 v1.12.10 `jieba-lexicon.cc`：
#   1. `IsPunct`（断句集合）：命中即“当前句收尾、下一句重新起句”；
#   2. `InitTokens` 的全角/半角别名对：tokens.txt 只含半角标点时，全角标点
#      复用对应半角的 token id（、→，、;→, 同理）；
#   3. 前向最大匹配窗：`max_len = 10`（跨分词结果最多拼 11 个词查词表）。
# 对拍验证：analysis/frontend_contract_20261126.py（109+ 用例逐 token 比对）。
_SHERPA_SENT_PUNCTS = frozenset(
    {",", ".", "!", "?", ":", '"', "'", "，", "。", "！", "？", "“", "”", "‘", "’"})
_TOKEN_PUNCT_ALIASES = (
    (",", "，"), (".", "。"), ("!", "！"), ("?", "？"), (":", "："),
    ('"', "“"), ('"', "”"), ("'", "‘"), ("'", "’"), (";", "；"),
)
# jieba 词典只加载一次（模块级标记）；详见 TextFrontend._ensure_jieba_dict
_JIEBA_DICT_KEY: str | None = None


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
    """读词表。**首个同名词条生效**：与 sherpa InitLexicon 的先到先得一致
    （Python dict 默认后者覆盖 —— 旧实现与端侧在重复词条上会分道，这里对齐）。"""
    out: dict[str, list[str]] = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] not in out:
            out[parts[0]] = parts[1:]
    return out


def read_lexicon_with_tones(path: str | Path):
    """读词表并解析 melo 系词条的行尾声调列。

    两种词表格式（同一词典内不会混用，按首条词条全局判定）：

    - theresa/aishell3 系：`词条 音素 音素 …`（调值并入音素名，如 IPA 箭头）
      → tones 返回 None，前端与旧路径完全一致；
    - melo 系（sherpa 官方 vits-melo-tts-zh_en）：`词条 音素… 声调…`，行尾
      与音素一一对应的纯数字声调列 → tones[word] = list[int]。

    melo 的 tokens 表没有纯数字音素名（112 项实证），因此「行尾连续纯数字
    token」可无歧义地划为声调列；结构异常的词条按端侧 InitLexicon 拒收
    口径整体跳过。
    """
    out: dict[str, list[str]] = {}
    tones: dict[str, list[int]] = {}
    has_tones: bool | None = None  # None=未判定，True=melo 格式
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) < 2 or parts[0] in out:
            continue
        if has_tones is None:
            has_tones = parts[-1].isdigit()
        if not has_tones:
            out[parts[0]] = parts[1:]
            continue
        i = len(parts)
        while i > 1 and parts[i - 1].isdigit():
            i -= 1
        ph = parts[1:i]
        tn = [int(t) for t in parts[i:]]
        if not ph or len(ph) != len(tn):
            continue  # 音素/声调数量不匹配：拒收整条（与端侧一致）
        out[parts[0]] = ph
        tones[parts[0]] = tn
    return out, (tones if has_tones else None)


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

    ## 两套 token 约定（2026-11-22 新底座 theresa）

    sherpa 的中文加载器对 `sil` / `eos` / `#0` 全部是**条件写入**：tokens.txt
    里没有就跳过（不插句首 sil、不写标点 pad、不断句）。由此自然分出两种约定：

    - `legacy`（aishell3 系）：tokens 含 `sil`/`eos`/`#0` —— 句首 sil、句末
      eos、标点写 pad、按句切分；
    - `plain`（theresa/fanchen 系，jieba=1）：tokens 是「拼音字母 + IPA + 声调箭头 +
      标点」的 52 元素表，无 sil/eos/#0 —— 走 **JiebaLexicon**：jieba 分词 →
      连续标点折叠 → 词表前向最大匹配 → 标点写自己的 token id 并断句 →
      逐句 AddBlank（详见 `_plain_ids` 的算法依据注释）。

    模式按 tokens.txt 内容自动识别，训练/探针/交付与手机端同一套规则。
    """

    def __init__(
        self,
        model_dir: str | Path,
        *,
        punctuation: str | None = None,
        add_blank: bool = False,
        jieba: bool | None = None,
        model_meta: dict | None = None,
    ):
        d = Path(model_dir)
        self.tokens = read_tokens(d / "tokens.txt")
        # token 别名表（对应 sherpa InitTokens）：全角/半角标点互映 + 、→，、
        # ;→,。只用于查 id，**不并入 self.tokens** —— len(tokens) 仍是真实词表
        # 大小，供词表契约（reconstruct / finetune 的 vocab 口径）使用。
        self._tok_alias = dict(self.tokens)
        for a, b in _TOKEN_PUNCT_ALIASES:
            if a in self._tok_alias and b not in self._tok_alias:
                self._tok_alias[b] = self._tok_alias[a]
            elif a not in self._tok_alias and b in self._tok_alias:
                self._tok_alias[a] = self._tok_alias[b]
        if "、" not in self._tok_alias and "，" in self._tok_alias:
            self._tok_alias["、"] = self._tok_alias["，"]
        if ";" not in self._tok_alias and "," in self._tok_alias:
            self._tok_alias[";"] = self._tok_alias[","]
        # 词表按端侧口径过筛：任一音素不在（别名后的）token 表的词条整条丢弃
        # （对应 sherpa InitLexicon 里 ConvertTokensToIds 返回空则跳过该行）。
        # 端侧在加载时丢弃，这里在查表前丢弃，保证两边词条集合一致。
        # melo 系词表（sherpa 官方 vits-melo-tts-zh_en 等）带行尾声调列，
        # 前端需同时产出 tones 序列喂给 7 输入模型；theresa 系 tones=None。
        lex_words, lex_tones = read_lexicon_with_tones(d / "lexicon.txt")
        self.lexicon = {w: ph for w, ph in lex_words.items()
                        if all(p in self._tok_alias for p in ph)}
        self.lexicon_tones = ({w: tn for w, tn in lex_tones.items()
                               if w in self.lexicon}
                              if lex_tones is not None else None)
        # jieba 分词开关（P2-7）：解析顺序 = 显式参数 → ONNX metadata →
        # 目录 dict/ 探测。metadata 是手机端 sherpa 的权威开关：`jieba=1`
        # 时端侧走 JiebaLexicon，Python 前端必须同路径分词。旧实现只看
        # `dict/` 是否存在，目录缺失时**静默**退化为逐字 —— 多音字与词边界
        # 和手机分叉，且日志里没有任何提示。
        # 调用方有 VitsModel 时应传 model_meta（build/synth/quantize 均已传），
        # 这里不再自行加载 ONNX：前端构造频繁，170MB 解析会拖慢训练且占内存。
        meta = dict(model_meta or {})
        _meta_jieba: bool | None = None
        _raw_jieba = meta.get("jieba")
        if _raw_jieba is not None:
            _s = str(_raw_jieba).strip().lower()
            if _s in ("1", "true", "yes", "on"):
                _meta_jieba = True
            elif _s in ("0", "false", "no", "off"):
                _meta_jieba = False
        has_dict = (d / "dict").is_dir()
        if jieba is None:
            if _meta_jieba is not None:
                jieba = _meta_jieba
                self.jieba_source = "metadata"
            else:
                jieba = has_dict
                self.jieba_source = "dict-dir"
        else:
            self.jieba_source = "explicit"
        self.jieba_dict_missing = bool(jieba and not has_dict)
        self._jieba_dict_dir = d / "dict" if jieba else None
        self.use_jieba = bool(jieba)
        self._jieba = None
        if self.jieba_dict_missing:
            log("warn", "底模 metadata 标 jieba=1，但目录缺 dict/（jieba.dict.utf8）："
                        "手机端 JiebaLexicon 无法加载该词典；前端只能用 jieba 默认词典"
                        "（未装 jieba 包则退化为逐字），多音字/词边界与手机端不一致。"
                        "请补齐底模 dict/ 后再构建")
        elif (_meta_jieba is None and not has_dict
              and "sil" not in self.tokens):
            # 没有 metadata 可查、目录又没有 dict/，且是 plain（词表分词）模型：
            # 无法确认手机端是否走 JiebaLexicon，不能静默按逐字处理。
            log("warn", "底模既无 jieba metadata 也无 dict/：无法确认手机端分词路径，"
                        "前端按逐字处理；多音字/词边界可能与手机分叉。"
                        "请使用带 metadata 的完整底模目录")
        if self.use_jieba:
            try:
                import jieba as _jieba_mod

                self._jieba = _jieba_mod
            except ImportError:
                log("warn", "底模目录带 dict/（手机端走 jieba 分词路径）但未安装 jieba 包："
                            "前端退化为逐字模式，多音字与手机端可能不一致。"
                            "建议安装：pip install jieba")
                self.use_jieba = False
        # 约定自动识别：有 `sil` 走 legacy（aishell3 系），否则 plain（theresa 系）
        self.mode = "legacy" if "sil" in self.tokens else "plain"
        self.sil = self.tokens.get("sil", 0)
        self.eos = self.tokens.get("eos", 1)
        self.sp = self.tokens.get("sp", 2)
        self.pad = self.tokens.get("#0")
        # sherpa 的 pad 回退顺序：`#0` → `sil`
        self.punct_token = self.pad if self.pad is not None else self.sil
        # `punctuation` 来自 ONNX metadata；legacy 模式它只决定“要不要插 pad”。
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

    def _ensure_jieba_dict(self) -> None:
        """把 jieba 切到**底模自带词典**（模块级只做一次）。

        端侧 cppjieba 读的是模型 dict/ 下的 jieba.dict.utf8 / user.dict.utf8
        （v1.12.10 jieba.cc 实证）；Python jieba 默认词典与它不同，分词结果
        会在多音字上分道（实测「长长的」两边词边界不同）。必须显式加载同
        一份词典，分词口径才与手机端对齐。
        """
        global _JIEBA_DICT_KEY
        dd = self._jieba_dict_dir
        jb = self._jieba
        if dd is None or jb is None or _JIEBA_DICT_KEY == str(dd):
            return
        main_dict = dd / "jieba.dict.utf8"
        if not main_dict.is_file():
            log("warn", f"底模 dict/ 缺 jieba.dict.utf8：沿用 jieba 默认词典，"
                        f"多音字分词与手机端（cppjieba + 模型词典）可能不一致")
            _JIEBA_DICT_KEY = str(dd)
            return
        try:
            # set_dictionary 必须在词典初始化前生效；若本进程已用其它词典
            # 初始化过（重建声纹库/二次构建），置 initialized=False 强制重建
            if getattr(jb, "initialized", False):
                jb.initialized = False
            jb.set_dictionary(str(main_dict))
            jb.initialize()
            user = dd / "user.dict.utf8"
            if user.is_file():
                jb.load_userdict(str(user))
            _JIEBA_DICT_KEY = str(dd)
        except Exception as e:  # noqa: BLE001 —— 词典加载失败退回默认词典，不阻断
            log("warn", f"加载底模 jieba 词典失败（沿用默认词典）：{e}")
            _JIEBA_DICT_KEY = str(dd)

    def _segment(self, text: str) -> list[str]:
        """分词：优先 jieba（模型自带词典）；包缺失/失败退化为逐字。"""
        if self.use_jieba and self._jieba is not None:
            try:
                self._ensure_jieba_dict()
                return list(self._jieba.cut(text, HMM=True))
            except Exception as e:  # noqa: BLE001 —— 分词失败退化，不阻断
                log("warn", f"jieba 分词失败（本条退化为逐字）：{e}")
        return list(text)

    def _word_ids(self, w: str) -> tuple[list[int], list[int]]:
        """词 → (token id, 声调 id)，对应 JiebaLexicon::ConvertWordToIds 的
        三级回退：

        1. 整词命中 lexicon → 按词条音素序列取 id（melo 系带词条声调列）；
        2. 整词本身是 token（含全角标点别名，如 `，`→`,`）→ 单 token；
           端侧 melo-tts-lexicon.cc 对标点单 token 固定 `tone = 0`
           （`return {{token2id_.at(w)}, {0}}`），这里必须同值对拍；
        3. 拆字逐个查 lexicon（只查词表，不查 token 表 —— 与 C++ 一致）。

        theresa 系（无声调列）tones 恒为空列表，调用方据此保持旧行为。
        """
        if w in self.lexicon:
            tones = (self.lexicon_tones[w] if self.lexicon_tones is not None
                     else [])
            return [self._tok_alias[p] for p in self.lexicon[w]], tones
        if w in self._tok_alias:
            return [self._tok_alias[w]], ([0] if self.lexicon_tones is not None
                                          else [])
        ids: list[int] = []
        tones: list[int] = []
        for ch in w:
            if ch in self.lexicon:
                ids.extend(self._tok_alias[p] for p in self.lexicon[ch])
                if self.lexicon_tones is not None:
                    tones.extend(self.lexicon_tones[ch])
        return ids, tones

    def _plain_ids(self, text: str) -> tuple[list[int], list[int] | None]:
        """plain 约定（theresa 系，jieba=1）：**逐条复刻手机端 sherpa-onnx
        v1.12.10 `JiebaLexicon::ConvertTextToTokenIds` 的全部规则**。
        melo 系（词表带声调列）按 `melo-tts-lexicon.cc` 的预处理对齐：
        小写化 + 标点归一化（`：、；`→`,`，`。？！`→`.?!`），归一化后断句
        标点只剩半角四件套，与端侧 C++ 逐条一致。

        依据（2026-11-26 审计，analysis/frontend_contract_20261126.py 对拍）：
        1. jieba Cut(hmm=true) 分词（Python jieba + **底模 dict/ 词典**，与
           端侧 cppjieba 同一份词典）；
        2. 连续标点/空格折叠（remove-spaces-after-punctuations）：紧跟标点/
           空格的标点、空格丢弃，只留第一个；
        3. **前向最大匹配**：从当前位置跨分词结果拼接（最多 11 个词）查
           lexicon，命中即整体作词；未命中退化为单个分词结果；
        4. 词 → id（`_word_ids` 三级回退）；OOV（数字/英文/无 token 的标点
           如 `；：～`）**静默跳过** —— 端侧行为亦如此；
        5. 标点断句：`_SHERPA_SENT_PUNCTS`（含全角 `，。！？“”‘’`）命中即
           当前句收尾；收音后逐句 AddBlank（blank id 恒为 0，同端侧）；
        6. **不做小写化**（JiebaLexicon 不 lowercase；legacy 的 Lexicon 才做）。

        与本机 sherpa-onnx 1.13.8（CharacterLexicon/PhraseMatcher）的差异：
        分词起点不同（jieba 词 vs 逐字），多音字与空格 token 可能分道；
        1.13.8 不再是交付对齐目标，对拍脚本里已把差异单列为预期项。
        """
        if self.lexicon_tones is not None:
            # melo 端侧前端同款预处理（melo-tts-lexicon.cc 入口正则）：
            # 小写化 + 标点归一化，归一化后断句标点只剩半角 `, . ! ?`
            text = text.lower()
            for _a, _b in (("：", ","), ("、", ","), ("；", ","),
                           ("。", "."), ("？", "?"), ("！", "!")):
                text = text.replace(_a, _b)
        # 1) 分词
        words = self._segment(text)
        # 2) 连续标点/空格折叠
        collapsed: list[str] = []
        for w in words:
            if (collapsed and (w in _SHERPA_SENT_PUNCTS or w == " ")
                    and (collapsed[-1] == " " or collapsed[-1] in _SHERPA_SENT_PUNCTS)):
                continue
            collapsed.append(w)
        # 3) 前向最大匹配（跨词窗口 ≤ 11）
        phrases: list[str] = []
        i, n = 0, len(collapsed)
        while i < n:
            end = min(i + 10, n - 1)
            w = ""
            while end > i:
                cand = "".join(collapsed[i:end + 1])
                if cand in self.lexicon:
                    w = cand
                    i = end + 1
                    break
                end -= 1
            if not w:
                w = collapsed[i]
                i += 1
            phrases.append(w)
        # 4) 词 → (id, 声调)，标点断句。melo 系词表带声调列，音素 id 与
        # 声调 id 一一对应同步扩展；theresa 系声调恒 None（旧行为不变）。
        sentences: list[list[int]] = []
        sentence_tones: list[list[int]] = []
        cur: list[int] = []
        cur_tones: list[int] = []
        for w in phrases:
            ids, w_tones = self._word_ids(w)
            if not ids:
                continue  # OOV：端侧同样静默跳过
            cur.extend(ids)
            cur_tones.extend(w_tones)
            if w in _SHERPA_SENT_PUNCTS:
                sentences.append(cur)
                sentence_tones.append(cur_tones)
                cur = []
                cur_tones = []
        if cur:
            sentences.append(cur)
            sentence_tones.append(cur_tones)
        # 5) 逐句 AddBlank（blank id = 0，与 sherpa AddBlank 的缺省一致）；
        #    melo 系 blank 的声调同样填 0（与音素序列一一对应地插入）
        out: list[int] = []
        out_tones: list[int] = []
        for s, t in zip(sentences, sentence_tones):
            if self.add_blank:
                buf = [0] * (len(s) * 2 + 1)
                buf[1::2] = s
                out.extend(buf)
                tbuf = [0] * (len(t) * 2 + 1)
                tbuf[1::2] = t
                out_tones.extend(tbuf)
            else:
                out.extend(s)
                out_tones.extend(t)
        if self.lexicon_tones is None:
            out_tones = []
        return out, (out_tones or None)

    def encode(self, text: str) -> tuple[list[int], list[int] | None]:
        """文本 → (音素 id, 声调 id | None)。

        melo 系底模（模型输入带 tones）的调用方必须把两个序列一起喂给
        `VitsModel.synth`；theresa/aishell3 系 tones=None，行为与旧
        `__call__` 完全一致（该函数保留单序列签名，探针/构建链路既有
        调用不需要改）。
        """
        # plain 模式不做小写化（JiebaLexicon 原样送 jieba；ASCII 词条大写
        # 本就无 token，行为与端侧一致）；legacy 的老 Lexicon 才 ToLowerCase
        if self.mode == "plain":
            return self._plain_ids(text)
        return self._legacy_ids(text), None

    def __call__(self, text: str) -> list[int]:
        # melo 系返回 TonedIds（.tones 随序列携带，synth 自动透传，旧式
        # `frontend(text)+synth(ids)` 调用无需升级）；theresa 系返回普通 list
        ids, tones = self.encode(text)
        if tones is not None:
            return TonedIds(ids, tones)
        return ids

    def _legacy_ids(self, text: str) -> list[int]:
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


def _pick_providers(prefer: str = "auto") -> tuple[list, str]:
    """ONNX Runtime 执行提供器：有 GPU 就优先 GPU，缺包/缺驱动时回退 CPU。

    2026-12-12：CUDA 目标版本升到 **13**（onnxruntime-gpu 1.27+ 的 PyPI 默认
    构建就是 CUDA 13.0 + cuDNN 9.x）。版本、下载链接、DLL 预加载与诊断统一
    收敛到 `mtts_engine/gpu.py`，这里只保留旧调用点需要的薄封装。
    """
    return gpu.pick_providers(prefer)


class VitsModel:
    """持有原始 ONNX + 一个「说话人表可替换」的推理会话。"""

    def __init__(self, onnx_path: str | Path, threads: int = 4,
                 provider: str = "auto"):
        self.path = Path(onnx_path)
        if not self.path.is_file():
            raise FileNotFoundError(f"VITS ONNX 不存在：{self.path}")
        # 133 字节的 Git LFS 指针 / 下载中断的文件也是「存在」，但 onnx.load
        # 只会报一句难懂的 "Wire format was corrupt"。VITS 图最小也有几十 MB，
        # 低于 1 MiB 一律按坏文件处理，直接说清原因。
        _size = self.path.stat().st_size
        if _size < 1 << 20:
            raise RuntimeError(
                f"VITS ONNX 只有 {_size} 字节（疑似 Git LFS 指针或下载中断）："
                f"{self.path}。请重新下载完整权重。")
        # CUDA 13 运行时 DLL 预加载（只做一次）：把 torch/lib 或 pip 的
        # nvidia-*-cu13 目录加进搜索路径，否则 CUDA EP 会因缺 cudart/cudnn 回退。
        _pre = gpu.preload_dlls()
        for _note in _pre.get("notes") or []:
            log("info", f"ORT GPU 预加载：{_note}")
        self.providers, self.provider = _pick_providers(provider)
        so = ort.SessionOptions()
        so.inter_op_num_threads = 1
        so.intra_op_num_threads = max(1, int(threads))
        so.log_severity_level = 3
        self.ort_opts = so
        # 只用一个临时会话读 metadata；读完立即释放，避免常驻两个 ORT 会话
        # （每个会话都会持有完整模型权重，内存接近翻倍）。metadata 与设备无关，
        # 固定用 CPU：否则 GPU 上会先把整份权重加载一遍再丢弃，白占显存。
        probe_session = ort.InferenceSession(str(self.path), sess_options=so,
                                             providers=["CPUExecutionProvider"])
        self.meta = dict(probe_session.get_modelmeta().custom_metadata_map)
        del probe_session
        if "sample_rate" not in self.meta:
            log("warn", f"{self.path.name} 的 ONNX metadata 缺 sample_rate，回退 8000Hz —— "
                        "换新底座（如 theresa 22050Hz）后该缺省会导致变速/变调，请先核验元数据")
        self.sample_rate = int(self.meta.get("sample_rate", 8000))
        self.n_speakers = int(self.meta.get("n_speakers", 0))
        self.add_blank = int(self.meta.get("add_blank", 0)) != 0
        self.model_type = self.meta.get("model_type", "vits")

        model = onnx.load(str(self.path))
        idx = -1
        # ONNX 实际词表（enc_p.emb 行数）：与 tokens.txt 行数交叉校验用 ——
        # 混合目录（两个底模残留并存）时“最大 ONNX”可能与目录里的
        # tokens.txt/lexicon.txt 来自不同模型，token id 序列会整体错位。
        self.vocab_size_onnx: int | None = None
        for ini in model.graph.initializer:
            name = ini.name[len("model."):] if ini.name.startswith("model.") else ini.name
            if name == "enc_p.emb.weight" and len(ini.dims) == 2:
                self.vocab_size_onnx = int(ini.dims[0])
                break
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
            # 不一致不再硬失败：melo 系（sherpa 官方 vits-melo-tts-zh_en）图里
            # 的 emb_g 是 256 行训练表，metadata 只声明 1 个说话人 —— 端侧
            # sherpa 同样以 metadata 判定 sid 范围（[0, n_speakers)）、多出的
            # 表行原样保留即可（synth 按 sid Gather 一行，不影响推理）。
            # 硬失败只留给「表行数少于声明」这种会导致 sid 越界的方向。
            if self.table.shape[0] < self.n_speakers:
                raise RuntimeError(
                    f"说话人表行数 {self.table.shape[0]} 少于 metadata "
                    f"n_speakers={self.n_speakers}：sid 会越界，拒绝加载")
            log("warn", f"说话人表 {self.table.shape[0]} 行多于 metadata 声明的 "
                        f"n_speakers={self.n_speakers}：以 metadata 为准"
                        f"（melo 系训练表预留属正常）")

        # 提成 graph input，构造动态会话
        del model.graph.initializer[idx]
        model.graph.input.append(helper.make_tensor_value_info(self.emb_name, TensorProto.FLOAT,
                                                              [None, self.gin]))
        self.dyn_blob = model.SerializeToString()
        self.session = ort.InferenceSession(self.dyn_blob, sess_options=so,
                                            providers=self.providers)
        # 以**会话实际启用的 EP** 为准：onnxruntime-gpu 即使列出
        # CUDAExecutionProvider，CUDA/cuDNN 版本不匹配时也会静默回退 CPU
        # （实测 1.31 需 CUDA 13，CUDA 12.6 下回退）。旧实现只记录“想用”
        # 的 EP，日志会误报 GPU。
        _actual = self.session.get_providers()
        if _actual:
            if self.provider != "cpu" and _actual[0] == "CPUExecutionProvider":
                # CUDA 13 的确定性诊断：缺包/缺 DLL/驱动过旧/torch 主版本冲突
                # 都会走到这里，直接给出对应修法与下载链接，别让用户猜。
                log("warn", f"ORT 请求 {self.provider} 但会话回退 CPU："
                            + gpu.fallback_hint())
            self.provider = _actual[0]
        # 输入签名自适应（2026-11-26 注释修正）：两类导出都存在 ——
        # jackyqs/vendor 系导出是 x/x_length + 三个独立 scale（theresa 实测
        # 就是这一类）；sherpa 官方另有一类打包 scales 的导出。按会话实际
        # 输入名喂参，两类底座共用同一推理路径。
        self.in_names = {inp.name for inp in self.session.get_inputs()}
        if "tones" in self.in_names and "add_blank" not in self.meta:
            # melo 系导出（sherpa 官方 vits-melo-tts-zh_en）metadata 漏写
            # add_blank，而 MeloTTS 训练时 add_blank=true（token 间插 0）：
            # 不插 blank 的序列落在训练分布外，合成发音整体崩坏。按
            # 「带 tones 输入 = melo 系」推断为 true，与端侧一致。
            self.add_blank = True
            log("warn", f"{self.path.name} metadata 缺 add_blank 但带 tones 输入"
                        "（melo 系）：按 MeloTTS 训练口径 add_blank=true 处理")
        log("info", f"VITS 已加载：{self.model_type} / {self.n_speakers} 说话人 / "
                    f"{self.sample_rate}Hz / gin={self.gin} / ORT={self.provider}")

    def _split_sentences(self, ids: list[int]) -> list[list[int]]:
        """按句边界切分 AddBlank 后的 token 序列。

        sherpa 的 AddBlank 句内绝不会产生相邻双 blank（0,x,0,x,…,0），
        因此 (0,0) 必然是标点断句产生的句边界（前端逐句 AddBlank 后拼接）。"""
        chunks: list[list[int]] = [[ids[0]]]
        for a, b in zip(ids, ids[1:]):
            if a == 0 and b == 0:
                chunks.append([b])
            else:
                chunks[-1].append(b)
        return chunks

    def _run_once(self, ids: list[int], sid: int, table: np.ndarray | None, *,
                  noise_scale: float, noise_scale_w: float,
                  length_scale: float,
                  tones: list[int] | None = None) -> np.ndarray:
        x = np.asarray([ids], dtype=np.int64)
        # 输入名按会话实际签名匹配：三类历史导出并存 —— vendor 系 x/x_length、
        # sherpa 旧导出 tokens/tokens_lengths、melo 官方系 x/x_lengths（复数）
        tok = next((n for n in ("x", "tokens") if n in self.in_names), None)
        tok_len = next((n for n in ("x_length", "x_lengths", "tokens_lengths")
                        if n in self.in_names), None)
        if tok is None or tok_len is None:
            raise RuntimeError(f"无法识别的模型输入签名：{sorted(self.in_names)}")
        feeds = {tok: x, tok_len: np.array([x.shape[1]], dtype=np.int64)}
        if "tones" in self.in_names:
            # melo 系 7 输入模型（sherpa 官方 vits-melo-tts-zh_en）：声调序列
            # 与音素一一对应，由 TextFrontend.encode 从词表声调列产出
            if tones is None or len(tones) != x.shape[1]:
                raise RuntimeError(
                    "该底模的 ONNX 需要 tones 声调序列（melo 系），但前端未产出或"
                    "长度与音素不一致 —— 请用 TextFrontend.encode 取双序列后经 "
                    "synth(ids, sid, tones=…) 传入")
            feeds["tones"] = np.asarray([tones], dtype=np.int64)
        if "scales" in self.in_names:
            # sherpa 打包签名：[noise_scale, noise_scale_w, length_scale]
            feeds["scales"] = np.array([noise_scale, noise_scale_w, length_scale],
                                       dtype=np.float32)
        else:
            feeds["noise_scale"] = np.array([noise_scale], dtype=np.float32)
            feeds["length_scale"] = np.array([length_scale], dtype=np.float32)
            feeds["noise_scale_w"] = np.array([noise_scale_w], dtype=np.float32)
        if "sid" in self.in_names:
            feeds["sid"] = np.array([int(sid)], dtype=np.int64)
        if self.emb_name in self.in_names:
            feeds[self.emb_name] = (self.table if table is None
                                    else np.ascontiguousarray(table, dtype=np.float32))
        y = self.session.run(None, feeds)[0]
        return np.asarray(y, dtype=np.float32).reshape(-1)

    def _join_pieces(self, pieces: list[np.ndarray]) -> np.ndarray:
        """逐句波形拼接（P1 复审补句间交叉淡化）。

        旧实现直接 `np.concatenate`：句边界处前一句尾样本与后一句首样本
        硬接，采样值不连续就是「咔」一声切音感。这里对相邻句做 **10ms 线性
        交叉淡化**（不改变时长与基频；句间自然停顿原样保留）。端侧 sherpa
        没有这一步 —— 手机包不受影响，本函数只作用于本地探针/试听/交付
        验证。`MTTS_JOIN_XFADE_MS=0` 可关闭（回到逐样本硬接）。
        """
        try:
            ms = int(float(os.environ.get("MTTS_JOIN_XFADE_MS", "10")))
        except ValueError:
            ms = 10
        n = max(0, min(ms, 50)) * max(1, int(self.sample_rate)) // 1000
        out = list(pieces)
        if n <= 0 or len(out) < 2:
            return np.concatenate(out) if out else np.zeros(0, np.float32)
        buf = np.asarray(out[0], np.float32).copy()
        for nxt in out[1:]:
            nxt = np.asarray(nxt, np.float32)
            k = min(n, buf.size, nxt.size)
            if k <= 0:
                buf = np.concatenate([buf, nxt])
                continue
            fade = np.linspace(0.0, 1.0, k, dtype=np.float32)
            buf[-k:] = buf[-k:] * (1.0 - fade) + nxt[:k] * fade
            buf = np.concatenate([buf, nxt[k:]])
        return buf.astype(np.float32, copy=False)

    def synth(
        self,
        ids: list[int],
        sid: int,
        table: np.ndarray | None = None,
        *,
        noise_scale: float = 0.667,
        noise_scale_w: float = 0.8,
        length_scale: float = 1.0,
        tones: list[int] | None = None,
    ) -> np.ndarray:
        """合成。与手机端 sherpa 的推理方式逐层对齐（2026-11-26）：

        手机端 OfflineTtsConfig 缺省 `max_num_sentences=1` —— 标点断句后的
        **每一句独立过模型**再拼接音频。VITS 的 flow/时长预测对整个序列
        全局建模，整段一次推理与逐句推理的时长/韵律不同（实测同一句差
        13%）。因此这里把前端产出的逐句 AddBlank 序列按 (0,0) 句边界切
        开、逐句推理后拼接 —— 探针/试听/交付验证与手机端同口径。
        `tones`：melo 系 7 输入模型的声调序列（TextFrontend.encode 产出），
        与 ids 等长、随句边界同步切分；theresa 系传 None 即可。
        已知残差：端侧 Generate 末尾还有 `ScaleSilence(silence_scale=0.2)`
        的静音缩放后处理，本实现不做（对电平/时长/F0 探针影响很小；
        需要时可在 Rust 组包/试听层补齐）。
        """
        # TonedIds 检测必须在类型归一化之前：[int(v) for v in ids] 会把
        # 载体转成普通 list，放到后面检测就永远为 False（踩过）
        if tones is None and isinstance(ids, TonedIds) and ids.tones is not None:
            # 前端序列自带声调（TonedIds 载体）：build/adapt 流程的旧式
            # `frontend(text)+synth(ids, sid)` 调用自动获得 tones 透传
            tones = list(ids.tones)
        ids = [int(v) for v in ids]
        if not ids:
            return np.zeros(0, dtype=np.float32)
        if tones is not None:
            tones = [int(v) for v in tones]
            if len(tones) != len(ids):
                raise RuntimeError(
                    f"tones 长度 {len(tones)} ≠ 音素长度 {len(ids)}："
                    "前端音素/声调序列必须一一对应")
        chunks = self._split_sentences(ids) if self.add_blank else [ids]
        # 声调序列按同一组句边界平行切分（AddBlank 后音素/声调等长，边界一致）
        chunk_tones: list[list[int] | None] = []
        if tones is not None:
            offset = 0
            for c in chunks:
                chunk_tones.append(tones[offset:offset + len(c)])
                offset += len(c)
        else:
            chunk_tones = [None] * len(chunks)
        if len(chunks) == 1:
            return self._run_once(ids, sid, table, noise_scale=noise_scale,
                                  noise_scale_w=noise_scale_w,
                                  length_scale=length_scale, tones=tones)
        outs = [self._run_once(c, sid, table, noise_scale=noise_scale,
                               noise_scale_w=noise_scale_w,
                               length_scale=length_scale, tones=ct)
                for c, ct in zip(chunks, chunk_tones)]
        return self._join_pieces(outs)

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
