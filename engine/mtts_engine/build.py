"""离线音色模型构建总编排：音色来源 → 声纹 → 说话人求解 → ONNX → 可组包的模型目录。

产出的目录就是 `packager.rs::PackRequest.model_dir` 需要的输入，
从而把向导 Step 4「让用户手选一个已有模型目录」变成真正的**自动生成**。
"""
from __future__ import annotations

import json
import math
import os
import shutil
import time
from pathlib import Path

import numpy as np

from .adapt import build_bank, optimize_speaker, target_embedding, verify_model, CALIB_SENTENCES
from .finetune import DEFAULT_FINETUNE_LR
from .metrics import (calibrate_from_bank, f0_median, ltas_bands,
                      ltas_distance, pitch_report, semitones)
from .audio_io import decode, resample, save_wav
from .sources import CORPUS_TEXTS, build_source
from .speaker import SpeakerEncoder
from .util import cer as _cer
from .util import done, log, norm_zh as _norm_zh, progress, reset_stage_progress, stage
from .util import normalize_cn_numbers
from .vits import TextFrontend, VitsModel, copy_model_resources

# 数字/百分号检测（文本正则化的触发统计，见 run_build）
import re as _re_mod
_RE_ARABIC = _re_mod.compile(r"\d")


def _train_weight(d: Path) -> Path | None:
    """底模目录里的微调训练权重（G_*.pth，取最大者）。

    AISHELL3 底模为 `G_AISHELL.pth`；16kHz 备选底模（zh-ll 等）命名不同，
    按 `G_*.pth` 通配适配 —— 这样换 16k 底座只需把「ONNX + tokens.txt +
    lexicon.txt + config.json + G_*.pth」放进同一目录，代码层无需再改。
    """
    all_pth = list(d.glob("G_*.pth"))
    small = [p.name for p in all_pth if p.stat().st_size <= 1 << 20]
    if small:
        log("warn", f"{d} 下的 {small} 过小（疑似下载中断），已忽略")
    cands = sorted([p for p in all_pth if p.stat().st_size > 1 << 20],
                   key=lambda p: -p.stat().st_size)
    return cands[0] if cands else None


def _find_melo_train(base_dir: Path, data_dir: str | Path | None = None) -> dict | None:
    """melo 微调所需的 checkpoint.pth + config.json（可不在 ONNX 同目录）。

    MeloTTS 的推理 ONNX（sherpa 官方导出）与训练 checkpoint（myshell
    官方 208MB）是两份资产：ONNX 在 `models/offline`，checkpoint 常在
    `models/melo-train`。这里按「同目录 → 同级 melo-train → 数据目录
    models/melo-train → models/offline」顺序发现，避免要求用户手工搬家。
    """
    cands: list[Path] = [base_dir, base_dir.parent / "melo-train"]
    if data_dir:
        d = Path(data_dir)
        cands += [d / "models" / "melo-train", d / "models" / "offline"]
    seen: set[str] = set()
    for d in cands:
        key = str(d.resolve()) if d.is_dir() else str(d)
        if key in seen:
            continue
        seen.add(key)
        ck = d / "checkpoint.pth"
        cfg = d / "config.json"
        if ck.is_file() and cfg.is_file():
            if ck.stat().st_size <= 1 << 20:
                log("warn", f"{ck} 只有 {ck.stat().st_size} 字节（疑似下载中断），已忽略")
                continue
            d_pth = d / "D.pth"
            return {
                "checkpoint": str(ck),
                "config": str(cfg),
                "d_pth": (str(d_pth) if d_pth.is_file()
                          and d_pth.stat().st_size > 1 << 20 else None),
                "dir": str(d),
            }
    return None


def _train_weight_file(d: Path, data_dir: str | Path | None = None) -> Path | None:
    """统一发现训练权重：vendor `G_*.pth` 优先，其次 melo `checkpoint.pth`。"""
    g = _train_weight(d)
    if g is not None:
        return g
    melo = _find_melo_train(d, data_dir)
    return Path(melo["checkpoint"]) if melo else None


def _has_train_weight(d: Path, data_dir: str | Path | None = None) -> bool:
    return _train_weight_file(d, data_dir) is not None


def _base_probe_sid(model) -> int:
    """底模「真实发声行」的 sid：melo 系 metadata 带 speaker_id（emb_g 训练
    表里唯一训练过的行），sid=0 是未训练静音行 —— 本底电平/语速/ASR 校准
    全部要采真身行，否则标尺全零或基线虚高。其余底座恒 0（旧行为）。
    """
    try:
        v = int(model.meta.get("speaker_id", ""))
        return v if v >= 0 else 0
    except (TypeError, ValueError):
        return 0


def _find_base_model(spec: dict, *, require_train_weight: bool = False) -> tuple[Path, Path]:
    candidates = []
    if spec.get("base_model_dir"):
        candidates.append(Path(spec["base_model_dir"]))
    data = spec.get("data_dir")
    if data:
        # 标准位在前（models/ 是唯一权重根，2026-11-22 目录统一）；
        # engines/ 历史落点保留在尾部兼容，命中时会提示迁移。
        candidates += [
            Path(data) / "models" / "offline",
            # 16kHz 备选底模（音质更好、音区更宽，但说话人数少）。
            # 微调还要求该目录带配套训练权重（G_*.pth，见 _train_weight）；
            # 8k 候选目录里有权重时会优先选 8k（候选顺序即优先级）。
            Path(data) / "models" / "zh-ll",
            Path(data) / "engines" / "offline",
            Path(data) / "engines" / "zh-ll",
        ]
    valid: list[tuple[Path, Path]] = []
    for d in candidates:
        if not d.is_dir():
            continue
        onnx_all = list(d.glob("*.onnx"))
        # 过小文件不是模型：Git LFS 指针（133 字节）、下载中断的残留都会让
        # onnx.load 报 "Wire format was corrupt"。在发现阶段就跳过并说清原因，
        # 避免选中坏文件后在更深处炸出难懂的报错。
        small = [p.name for p in onnx_all if p.stat().st_size < 1 << 20]
        if small:
            log("warn", f"{d} 下的 {small} 过小（疑似 Git LFS 指针或下载中断），已忽略")
        onnx = sorted(
            [p for p in onnx_all if p.stat().st_size >= 1 << 20],
            key=lambda p: (-p.stat().st_size, "int8" in p.name.lower()))
        # 优先未量化模型（量化模型的 emb_g 不便做手术）
        fp = [p for p in onnx if "int8" not in p.name.lower()]
        pick = fp[0] if fp else (onnx[0] if onnx else None)
        if pick and (d / "tokens.txt").is_file() and (d / "lexicon.txt").is_file():
            valid.append((d, pick))
    if not valid:
        raise RuntimeError(
            "找不到 VITS 底模（需要底模 ONNX / tokens.txt / lexicon.txt，"
            "如 theresa.onnx 或 vits-aishell3.onnx）。"
            "请先在「引擎中心」下载离线引擎权重，或设置 base_model_dir。"
        )
    if require_train_weight:
        # finetune 路线除 ONNX 外还硬需训练权重：vendor 系是 G_*.pth，
        # melo 系是 checkpoint.pth + config.json（可在同级 melo-train）。
        # 若候选里有的目录带、有的不带（例如历史遗留的 engines/offline 只有
        # ONNX），必须优先选带权重的那个 —— 旧实现恒取「第一个有 ONNX 的
        # 目录」，会挑中缺权重的目录而在后面报错。
        with_pth = [(d, p) for d, p in valid if _has_train_weight(d, data)]
        if with_pth:
            return with_pth[0]
        # 新底座（如 theresa）的 HF 仓库只发推理 ONNX、不带训练权重：
        # 从 ONNX 图重建 G 权重 + config.json（reconstruct.py），产物落在
        # 底模目录（G_*.pth 命名），后续发现逻辑无需感知来源差异。
        for d, p in valid:
            try:
                from .reconstruct import reconstruct_from_onnx
                out = reconstruct_from_onnx(p, d)
                log("info", f"已从推理 ONNX 重建训练权重：{out['g_pth']}")
                with_pth = [(d, _train_weight(d))]
                break
            except Exception as e:  # noqa: BLE001 —— 重建失败回退到报错，不影响 adapt 路线
                log("warn", f"从 {p.name} 重建训练权重失败：{e}")
        if with_pth and with_pth[0][1] is not None:
            return with_pth[0]
        dirs = "、".join(str(d) for d, _ in valid)
        raise RuntimeError(
            "微调需要训练权重，但在候选底模目录里都没有、且无法从 ONNX 自动重建："
            f"{dirs}。微调路线需要：vendor 系 ONNX + config.json + G_*.pth 同目录，"
            "或 melo 系 ONNX + checkpoint.pth + config.json（checkpoint 可在同级 "
            "melo-train/）。theresa 等另一 VITS 变体（解码器/流结构不兼容、推理图"
            "不含 enc_q）只能走声纹适配，且单音色底模的适配只会产出底模原声。"
            "上方日志有逐层结构审计结果。"
        )
    # 目录统一（2026-11-22）：命中 engines/ 历史落点时提示迁移到 models/
    if "engines" in valid[0][0].parts:
        log("warn", f"底模仍在历史落点 {valid[0][0]}：建议移动到 "
                    f"{valid[0][0].parent.parent / 'models'} 下统一维护（构建不受影响）")
    return valid[0]


def _reference_asr_pairs(spec: dict, work_dir: Path, source_kind: str,
                         pairs: list[tuple[str, str]],
                         progress) -> list[tuple[str, str]]:
    """参考音频切片 + ASR 转写 → 补全/追加「音频+文本」对。

    - source.kind == "reference"：切片本身就是语料（文本恒空），原位补转写；
    - 其它来源：语料是三大模型的"仿音"，参考音频是唯一真声 —— 单独 VAD
      切片、落盘、转写后追加。
    收录规则：转写文本 ≥2 个汉字才作为微调对；没拿到文本的切片仍保留在
    音频列表里（目标声纹 / F0 统计用）。ASR 包或模型缺失、加载或逐句失败
    一律降级为日志，绝不阻断构建（真声入训是增强项，不是必选项）。
    """
    if not bool(spec.get("use_reference", True)):
        return pairs
    from . import asr as asr_mod
    from .audio_io import slice_reference
    from .sources import _log_slice_quality, cleaned_reference_wav

    ref_audio = spec.get("ref_audio") or ""
    if source_kind == "reference":
        if not pairs:
            return pairs
        slice_paths = [p for p, _ in pairs]
    elif ref_audio and Path(ref_audio).is_file():
        # 真声入训是**增强项**：参考音频是音乐/噪声/过短时 slice_reference
        # 会抛错，但三大模型语料本身仍可微调，绝不能因此让整个构建失败。
        # 切片前先做**全时间线**净化（P1-B）：切片会 ×3 加权进训练集并作为
        # 目标声纹 / F0 锚点，带噪真声等于把噪声学进音色。
        try:
            ref_for_slices = cleaned_reference_wav(
                ref_audio, work_dir / "corpus" / ".ref_clean.wav")
            clips, report = slice_reference(ref_for_slices, sr=44100)
        except Exception as e:  # noqa: BLE001
            log("warn", f"参考音频切片失败（{e}）；已跳过真声入训，改用纯三大模型语料")
            return pairs
        _log_slice_quality(report, len(clips), clips=clips)
        out_dir = work_dir / "corpus" / "reference"
        # Phase 1：真声切片全程 44.1 kHz（melo 底模 44.1k；22.05k 会让
        # 11 kHz 以上无监督，训练高频只能靠 vocoder 猜 → 沙沙声）。
        slice_paths = [save_wav(out_dir / f"ref-{i:03d}.wav", c, 44100)
                       for i, c in enumerate(clips)]
        pairs = list(pairs) + [(p, "") for p in slice_paths]
    else:
        log("info", "未提供参考音频，跳过真声入训")
        return pairs

    recognizer = asr_mod.try_load(spec.get("data_dir"))
    if recognizer is None:
        log("warn", "ASR 未就绪（引擎中心 →「语音识别」未下载，或 sherpa-onnx 未安装）："
                    "参考音频切片没有转写，仍会并入目标声纹统计，但进不了微调集")
        return pairs

    texts: dict[str, str] = {}
    usable = 0
    for i, p in enumerate(slice_paths):
        progress(i + 1, len(slice_paths), f"参考音频转写 {i + 1}/{len(slice_paths)}")
        try:
            text = asr_mod.clean_text(recognizer.transcribe(decode(p, 16000)))
        except Exception as e:  # 单段失败不拖垮整个构建
            log("warn", f"切片 {Path(p).name} 转写失败（已跳过）：{e}")
            continue
        texts[p] = text
        if len(text) >= 2:
            usable += 1
    log("info", f"参考音频转写：{usable}/{len(slice_paths)} 段拿到 ≥2 汉字的可用文本")
    return [(p, texts.get(p) or (t or "")) for p, t in pairs]


# ── 语料内容一致性回验（2026-11-13 新增，N1/2.2c）────────────────────────
# 三大模型语料的"文本"只是**应然标签**（合成用 num_beams=1 + do_sample=True，
# 存在漏字/串词概率），此前从不校验**实然音频**是否真的说了这句话；一条漏了
# 半句的语料会带着完整句子的音素标签进训练，比"没有文本"伤害更大。
# ASR 就绪时逐条转写回验，字错率（CER）超阈值整条丢弃。

# `_norm_zh` / `_cer` 已上移到 util.py（2026-11-21）：finetune.py 的训练中
# 可懂度探针需要**完全一致**的比对口径，公共化避免两处定义漂移。
# 本模块以别名引用，历史调用点（_corpus_asr_gate / 探针）无需改动。


def _corpus_asr_gate(spec: dict, pairs: list[tuple[str, str]],
                     decoded: dict, progress) -> list[tuple[str, str]]:
    """合成语料的内容一致性回验：转写与源文本 CER 超阈值整条丢弃。

    - 只验"仿音"条目（路径不在 corpus/reference/ 下）：真声切片的文本来自
      ASR 本身，自己验自己没有意义；
    - ASR 未就绪 → 降级为日志，绝不阻断构建（与真声入训的 ASR 策略一致）；
    - CER 阈值：int8 Paraformer 对清晰 TTS 音频的本底错误率（~3-8%）远低于此。
      此前写死 0.5 —— 漏 1~2 个字的条目全放行进微调集，音素/音频错位直接伤
      音色。现收紧到 0.15（约等于 6 字句漏 1 字），可用 MTTS_CORPUS_CER_GATE
      环境变量覆盖（极速档可放回 0.5 减少丢弃）；
    - 单条转写异常按"无法确认一致"保守保留（与"漏字"性质不同，不误杀）。
    """
    try:
        cer_gate = float(os.environ.get("MTTS_CORPUS_CER_GATE", "0.15"))
    except ValueError:
        cer_gate = 0.15
    cer_gate = min(max(cer_gate, 0.05), 0.9)
    sim_pairs = [(w, t) for w, t in pairs
                 if t.strip() and Path(w).parent.name != "reference"]
    if not sim_pairs:
        return pairs
    from . import asr as asr_mod
    recognizer = asr_mod.try_load(spec.get("data_dir"))
    if recognizer is None:
        log("warn", "ASR 未就绪：跳过语料内容一致性回验"
                    "（建议在引擎中心下载「语音识别」模型，否则漏字/串词语料可能混入训练集）")
        return pairs
    stats = {"checked": 0, "kept": 0, "dropped": 0}
    bad: set[str] = set()
    for i, (w, t) in enumerate(sim_pairs):
        progress(i + 1, len(sim_pairs), f"语料内容回验 {i + 1}/{len(sim_pairs)}")
        try:
            hyp = asr_mod.clean_text(recognizer.transcribe(decoded[w]))
        except Exception as e:  # noqa: BLE001
            log("warn", f"语料 {Path(w).name} 回验转写失败（保守保留）：{e}")
            continue
        ref = _norm_zh(t)
        if not ref:
            continue  # 源文本无可比对内容（纯数字/标点），不比对也不丢弃
        hyp_n = _norm_zh(hyp)
        stats["checked"] += 1
        if not hyp_n:
            stats["dropped"] += 1
            bad.add(w)
            log("warn", f"语料 {Path(w).name} 回验转写为空（音频无有效语音），已整条丢弃")
            continue
        e_rate = _cer(hyp_n, ref)
        if e_rate > cer_gate:
            stats["dropped"] += 1
            bad.add(w)
            log("warn", f"语料 {Path(w).name} 内容回验不合格（CER {e_rate:.2f} > {cer_gate:.2f}）："
                        f"源「{ref[:16]}…」→ ASR「{hyp_n[:16]}…」，已整条丢弃")
        else:
            stats["kept"] += 1
    if stats["checked"] or stats["dropped"]:
        log("info", f"语料内容回验：{stats['checked'] + stats['dropped']} 条仿音中 "
                    f"{stats['kept']} 条通过、{stats['dropped']} 条与源文本不符被丢弃")
    # 隔离被丢弃的语料（2026-11-22）：移入 corpus/rejected/ 而不是留在
    # corpus/ 里 —— 此前坏句只从训练集剔除、文件仍混在合格产物中间，
    # 用户逐句试听 corpus 目录时把坏句当成"产物有问题"（lll 实测：
    # 24 字句截断成 1.3s 的坏文件混在 59 个合格句旁）。隔离后目录里
    # 只剩合格产物，坏句保留在 rejected/ 供诊断。
    if bad:
        try:
            rej_dir = Path(next(iter(bad))).parent / "rejected"
            rej_dir.mkdir(parents=True, exist_ok=True)
            moved = 0
            for w in sorted(bad):
                try:
                    os.replace(w, rej_dir / Path(w).name)
                    moved += 1
                except OSError as e:
                    log("warn", f"隔离坏语料失败（保留原位）：{Path(w).name}：{e}")
            if moved:
                log("info", f"已将 {moved} 条坏语料隔离到 {rej_dir.name}/ 目录")
        except Exception as e:  # noqa: BLE001
            log("warn", f"坏语料隔离失败（不影响训练集剔除）：{e}")
    return [(w, t) for w, t in pairs if w not in bad]


# 交付态回归语料：覆盖陈述、疑问、数字/量词、长句，配合不同 length_scale
# 检查“换内容/换语速后是否仍然稳定出声”。真正逐个试听仍需人工，但静音、
# 截断、模型结构损坏这类问题必须在构建阶段拦住。
DELIVERY_TEXTS = [
    CALIB_SENTENCES[0],
    CALIB_SENTENCES[1],
    "请把这份文件打印三份，下午交给我。",
    "你吃晚饭了没有？",
]


def _voiced_seconds(wav: np.ndarray, sr: int) -> float:
    """VAD 有声时长（秒）：语速标定的分母必须剔除停顿。

    2026-12-11 审计：旧实现用「含停顿总时长」算音节率，参考停顿占比
    0.354 vs 底模 0.169 —— 参考的语速被系统性低估，ls 被高估到 1.49。
    停顿结构应交给时长预测器学习，而不是用全局 length_scale 把整句拖慢。
    """
    try:
        from .audio_io import energy_vad
        segs = energy_vad(np.asarray(wav, np.float32), sr)
        d = float(sum(b - a for a, b in segs))
        if d > 0.05:
            return d
    except Exception:  # noqa: BLE001 —— 量不出时退回总时长，不阻断构建
        pass
    return float(np.asarray(wav).size) / max(1, sr)


def _evenly_sample(rows: list[tuple[str, str]], n: int) -> list[tuple[str, str]]:
    """等距抽取 n 条（保持语料文本/音素覆盖的分散度，避免只取前 n 句）。"""
    if n >= len(rows) or n <= 0:
        return list(rows)
    idx = np.linspace(0, len(rows) - 1, n).round().astype(int)
    return [rows[int(i)] for i in sorted(set(int(x) for x in idx))]


def _real_repeat_count(synth_rows: list[tuple[str, str]],
                       real_rows: list[tuple[str, str]],
                       ratio: float, *, real_seconds: float = 0.0,
                       synth_seconds: float = 0.0,
                       max_rep: int = 200,
                       short_real_cap: int | None = None) -> int:
    """真声重复次数（P1-2 规格）：按实际时长配比，不设 ×10 硬上限。

    目标：真声总时长 / (真声总时长 + 合成总时长) = ratio。
    有实测时长时用秒数算（「真声实际秒数 / 合成时长」）；缺时长（旧调用/
    单测）退回条数比。`max_rep=200` 只是防病态的安全阀，不是旧的 10。

    2026-12-12 P1 复审补充（防过拟合上限）：真声有效时长 < 30s 时，把重复
    倍率收敛到 `short_real_cap`（默认 15，可用环境变量
    MTTS_REAL_REP_SHORT_CAP 覆盖）—— 同一段 5s 素材重复 200 遍不增加任何
    音素覆盖，只会对这几秒内容过拟合，泛化到新文本时音色跌回底模/合成
    语料。上限触发时实际占比低于目标，调用方会如实告警。
    """
    if not real_rows or not synth_rows:
        return 1
    ratio = min(max(float(ratio), 0.1), 0.9)
    if real_seconds > 0 and synth_seconds > 0:
        need_real = ratio / (1.0 - ratio) * synth_seconds
        rep = math.ceil(need_real / real_seconds)
    else:
        rep = math.ceil(ratio / (1.0 - ratio) * len(synth_rows) / len(real_rows))
    if short_real_cap is None:
        try:
            short_real_cap = int(os.environ.get("MTTS_REAL_REP_SHORT_CAP", "15"))
        except ValueError:
            short_real_cap = 15
    if real_seconds > 0 and real_seconds < 30.0 and short_real_cap > 0:
        rep = min(rep, int(short_real_cap))
    return max(1, min(int(max_rep), int(rep)))


def _balance_real_rows(synth_rows: list[tuple[str, str]],
                       real_rows: list[tuple[str, str]],
                       ratio: float, *, real_seconds: float = 0.0,
                       synth_seconds: float = 0.0,
                       max_rep: int = 200
                       ) -> tuple[list[tuple[str, str]], int, float]:
    """按目标真声占比配比，返回 (合成语料, 真声重复次数, 实际占比)。

    2026-12-12 Phase 1（P1-2 规格）：重复次数按真声实际秒数 / 合成时长动态
    算，不再硬上限 10；只有达到安全阀 200 时才等距抽稀合成语料。调用方
    只打印**实际**占比，不再打印目标值。
    """
    if not real_rows or not synth_rows:
        return list(synth_rows), 1, (1.0 if real_rows else 0.0)
    ratio = min(max(float(ratio), 0.1), 0.9)
    rep = _real_repeat_count(synth_rows, real_rows, ratio,
                             real_seconds=real_seconds,
                             synth_seconds=synth_seconds,
                             max_rep=max_rep)
    real_n = len(real_rows) * rep
    if real_seconds > 0 and synth_seconds > 0:
        # 有实测时长时 rep 已按秒数配比，抽稀合成语料会破坏这个比例 ——
        # 保持全部合成语料（覆盖优先），实际占比按秒数核算。
        synth_keep = list(synth_rows)
        real_total = real_n * (real_seconds / len(real_rows))
        synth_total = len(synth_keep) * (synth_seconds / len(synth_rows))
        actual = real_total / max(1e-9, real_total + synth_total)
    else:
        max_synth = int(real_n * (1.0 - ratio) / ratio)
        synth_keep = (_evenly_sample(synth_rows, max(1, max_synth))
                      if len(synth_rows) > max_synth else list(synth_rows))
        actual = real_n / max(1, real_n + len(synth_keep))
    return synth_keep, rep, actual


def calibrate_synth_params(target_f0: float, gen_f0: float,
                           model_f0s: list[float], *,
                           corpus_seconds: float = 0.0,
                           corpus_syl_rate: float = 0.0,
                           model_syl_rate: float = 0.0) -> dict:
    """按目标音色标定交付态采样参数（写入 ONNX metadata，组包器优先采用）。

    此前包内 param 恒为底模通用缺省 0.667/0.8/1.0（`packager.rs` 写死、
    Python 侧交付探针也各写一套），没有任何按音色标定的逻辑。而 11-11
    报告 §5.3 实测：对高音目标（语料 F0 高于底模中位）更贴合的取值约为
    **0.8/1.0/1.15 并需 ~8% 电平补偿** —— 手机会用一组与"最像目标"无关的
    参数合成，听感薄/快/亮，即「本地试听像、手机上不像」的直接原因之一。

    2026-11-27 第四轮（voice_mwygjc48 审计）：曾新增 **length_scale 语速标定**。
    2026-12-12 Phase 1（P1-6）撤销该标定：全局 ls 会把整句等比例拉长，
    听感机械；语速/停顿交给解冻后的 dp 学。ls 现恒 1.0，`speed_ratio`
    仅作诊断（>1.2 或 <0.8 时提示增加真声/训练轮数）。

    标定规则（数值来自实测听感，机理注释如实标注置信度）：
    - `noise_scale`：VITS 中该值**乘在先验 std 上**，取值越大采样方差越大。
      目标 F0 高于底模中位 100Hz 以上时取 0.8（底模缺省 0.667），实测听感
      更贴合（11-11 报告 §5.3）。⚠️ 机理注释修正（2026-11-21）：旧注释写
      "先验方差应越收敛 → 取 0.8"，方向说反了 —— 0.8 是**放大**方差而非
      收紧；收益更可能来自更大的采样方差覆盖高音区极值，而非"收敛"。
      数值维持实测最优，方向-效果关系待 analysis/ab_synth_params.py 的
      F0 方差扫描确认后再决定是否调整；
    - `noise_scale_w`：与 noise_scale 同向（0.9 > 0.8，同样是放大时长采样
      方差）。旧注释"幅度减半/更收敛"与数值方向同样矛盾，一并修正；
    - `length_scale`：**恒 1.0**。历史「按半音差放大 ls 抬 F0」的补偿分支
      已于 2026-11-26 删除（ls 不改变基频）；「用 ls 贴语速」的 2026-11-27
      分支也于 2026-12-12 Phase 1 撤销（全局拉长 = 机械感）。语速差交给
      dp；超过 20% 时正确做法是增加真声/训练轮数，而不是继续拉 ls。

    `gen_f0` / `corpus_seconds` 形参保留仅为调用方签名兼容，已不参与
    判定；`corpus_syl_rate` / `model_syl_rate` 只产出 `speed_ratio` 诊断。

    返回的三个键会随 `export_full_onnx` 写进 ONNX metadata
    `mtts_noise_scale` / `mtts_noise_scale_w` / `mtts_length_scale`；
    `speed_ratio` 只进 meta 诊断，不写 ONNX。
    """
    ns, nsw, ls = 0.667, 0.8, 1.0
    f0s = [f for f in model_f0s if f > 0]
    if target_f0 > 0:
        med = float(np.median(f0s)) if f0s else 0.0
        if med > 0 and target_f0 > med + 100.0:
            ns, nsw = 0.8, 0.9
    # ── 语速（2026-12-12 Phase 1 P1-6）──
    # 交付 ls 恒 1.0：全局 length_scale 会把整句等比例拉长，听感机械；
    # 语速/停顿应交给解冻后的时长预测器（melo 微调默认解冻 dp）学。
    # 这里只保留诊断：语速差 >20% 时提示增加真声/训练轮数，不再用 ls 补。
    speed_ratio = 0.0
    if corpus_syl_rate > 1.0 and model_syl_rate > 1.0:
        speed_ratio = model_syl_rate / corpus_syl_rate
    ls = 1.0
    if speed_ratio and not (0.8 <= speed_ratio <= 1.2):
        from .util import log as _log
        _log("warn", f"语速差 {abs(speed_ratio - 1.0) * 100:.0f}%"
                     f"（底模/语料 = {speed_ratio:.2f}）：交付 ls 仍为 1.0，"
                     "不用全局 length_scale 补偿；请增加真声/训练轮数，"
                     "让时长预测器（dp）学目标节奏")
    return {
        "noise_scale": round(float(ns), 4),
        "noise_scale_w": round(float(nsw), 4),
        "length_scale": round(float(ls), 4),
        "speed_ratio": round(float(speed_ratio), 3),
    }


def _hf_energy_ratio(wav: np.ndarray, sr: int, lo_hz: float = 3000.0) -> float:
    """高频能量占比：≥lo_hz 频带能量 / 总能量（用于"发闷"检测）。

    全段 FFT 足够探针用（不需要 Welch 平滑）；空/静音返回 0。对比口径：
    参考语料必须先重采样到**模型采样率**再算，否则 16k 语料天然多出
    4k 以上的能量，比较无意义。
    """
    x = np.asarray(wav, np.float32).reshape(-1)
    if x.size < 512:
        return 0.0
    spec = np.abs(np.fft.rfft(x)) ** 2
    freqs = np.fft.rfftfreq(x.size, 1.0 / sr)
    total = float(spec.sum())
    if total <= 0:
        return 0.0
    return float(spec[freqs >= lo_hz].sum() / total)


# 交付态单次校验的重抽次数：随机合成（noise_scale=0.667）单次抽签可能偶发
# 出界（wenrou 实测句4 @1.1x rms 0.0506 vs 上限 0.048，仅超 5%），重抽以区分
# 「抽签方差」与「系统性电平偏移」——后者重抽也不入带，照常拦截。
_DELIVERY_RETRY = 2


def _delivery_probe(model: VitsModel, frontend: TextFrontend, speaker_id: int,
                    speeds: tuple[float, ...] = (0.9, 1.0, 1.1),
                    *, ref_rms: float = 0.0, synth_params: dict | None = None,
                    ref_hf_ratio: float = 0.0, base_rms: float = 0.0) -> dict:
    """交付态多内容 × 多语速回归：返回实测时长/RMS/F0 与失败原因。

    `synth_params`（2026-11-21 P0-1）：必须用**交付标定参数**探测 —— 此前写死
    0.667/0.8/1.0，"判定口径 ≠ 手机口径"，探针通过的参数组合与手机实际用的
    无关。length_scale 以标定值为基准 × speed（保持多语速回归语义）。

    电平标尺（2026-11-22 底座适配，两层口径）：

    - `base_rms` 给定时（调用方传**底模**同文本本底电平），用它当「模型损坏」
      标尺 —— adapt 路线不训练，交付模型保持底座本底电平，不会向语料电平
      靠拢；11-11 那类坏模型（电平仅为正常的 1/5）在本底标尺下同样会被拦。
      这与可懂度回验的「底模本底校准」是同一思路。
    - 否则回退 `ref_rms`（finetune 路线：训练数据被响度归一到语料电平，正常
      收敛必然在带内 —— 2026-11-11 补这条的原因：坏模型 RMS 0.0087 仅为目标
      0.041 的 1/5 却全过，听感「声音极小、发闷」。±3 倍带，正常产物实测
      聚在 0.7~1.3 倍）。

    `ref_rms` 同时作为**诊断**（不阻断）：交付电平与参考录音差出 3 倍带时记
    warning —— 多为「参考音频录得很安静 / 底座本底较响」，属电平差不是损坏，
    端侧播放音量可调。

    2026-11-22 补充：随机合成单次抽签可能偶发出界，失败检查项自动重抽
    最多 `_DELIVERY_RETRY` 次（任一次入带即通过），把抽签方差与系统性偏移分开。

    `ref_hf_ratio` 给定时（目标语料在模型采样率下的高频占比），把"发闷"量化：
    合成高频占比低于目标一半时记为 warning（暂不阻断，待 A/B 数据标定阈值，
    见 docs/离线语音包质量修复实施记录-2026-11-21.md §P2-2）。
    """
    sp = synth_params or {}
    ns = float(sp.get("noise_scale", 0.667))
    nsw = float(sp.get("noise_scale_w", 0.8))
    base_ls = float(sp.get("length_scale", 1.0))
    checks: list[dict] = []
    problems: list[str] = []
    warnings: list[str] = []
    # 标尺选择：底模本底优先（适配 adapt/免训练底座），缺省回退参考电平口径
    yard = base_rms if base_rms > 0 else ref_rms
    yard_label = ("底模本底" if base_rms > 0 else "目标电平")
    lo = yard / 3.0 if yard > 0 else 0.0
    hi = yard * 3.0 if yard > 0 else 0.0
    # 语速回归的抽头是**倍率**（默认 0.9 / 1.0 / 1.1），在循环里乘一次 base_ls。
    # ⚠️ 旧实现先把 speeds 变成 base_ls×倍率，循环里又乘一次 base_ls ——
    # ls 被乘了两次（1.4886² 系列实测 1.99/2.22/2.44），交付回归测的根本
    # 不是交付点。2026-12-11 审计修复：speeds 只保留倍率。
    # P2-5：修复时误留了 `speeds = (0.9, 1.0, 1.1)` 硬编码，形参彻底失效，
    # 调用方传自定义抽头（如只测 1.0）时回归范围与日志都对不上。这里恢复
    # 形参并做基本清洗（丢弃非正/非有限值，去重保序）。
    _speeds: list[float] = []
    for _s in (speeds or ()):
        try:
            _v = float(_s)
        except (TypeError, ValueError):
            continue
        if np.isfinite(_v) and _v > 0 and _v not in _speeds:
            _speeds.append(_v)
    speeds = tuple(_speeds) or (0.9, 1.0, 1.1)
    for ti, text in enumerate(DELIVERY_TEXTS):
        ids = frontend(text)
        for speed in speeds:
            ls = base_ls * float(speed)
            # 采样抽签重试（2026-11-22）：交付参数下合成是**随机的**
            #（noise_scale=0.667），单次抽签可能偶发出界——wenrou 实测：
            # 句4 @1.1x rms 0.0506 vs 上限 0.048（仅超 5%），同句其它语速
            # 全部在带内。失败时重抽最多 2 次，任一次入带即通过；系统性
            # 坏模型（电平恒定偏出 3 倍带，如 11-11 的 0.21×）重抽也不会
            # 通过，照常拦截。
            attempts = _DELIVERY_RETRY + 1
            for attempt in range(attempts):
                wav = model.synth(ids, speaker_id, noise_scale=ns,
                                  noise_scale_w=nsw, length_scale=ls)
                rms = float(np.sqrt(np.mean(np.square(wav)))) if wav.size else 0.0
                dur = float(wav.size) / max(1, model.sample_rate)
                f0 = f0_median(wav, model.sample_rate)
                hf = _hf_energy_ratio(wav, model.sample_rate)
                ok = dur >= 0.25 and rms > 1e-5 and (yard <= 0 or lo <= rms <= hi)
                if ok or attempt == attempts - 1:
                    break
                log("info", f"交付态抽检出界（句{ti + 1} @{speed:.1f}x rms {rms:.3f}），"
                            f"随机合成重抽 {attempt + 1}/{_DELIVERY_RETRY}…")
            check = {
                "text_index": ti,
                "length_scale": round(ls, 4),
                "duration_s": round(dur, 2),
                "rms": round(rms, 6),
                "f0": round(float(f0), 1),
                "hf_ratio": round(hf, 5),
                "ok": bool(ok),
                # 第几次抽签通过（1 = 首抽即过；>1 说明出现过偶发出界）
                "attempts": attempt + 1,
            }
            checks.append(check)
            if not ok:
                reason = (f"时长 {dur:.2f}s / rms {rms:.2e}"
                          + (f"（标尺：{yard_label} {yard:.3f}，合理区间 {lo:.3f}~{hi:.3f}）"
                             if yard > 0 else ""))
                problems.append(f"第 {ti + 1} 句 @{speed:.1f}x 输出异常（{reason}）")
            elif ref_hf_ratio > 0 and hf < ref_hf_ratio * 0.5:
                msg = (f"第 {ti + 1} 句 @{speed:.1f}x 高频占比 {hf:.4f} 不足目标 "
                       f"{ref_hf_ratio:.4f} 的一半（听感发闷）")
                warnings.append(msg)
                log("warn", f"交付态发闷告警：{msg}")
    # 参考电平诊断（不阻断）：交付电平与参考录音差出参考口径 3 倍带时给一条
    # warning —— adapt 路线的底座本底电平 ≠ 用户参考录音电平是常态，端侧可调
    # 播放音量；真要坏模型已被上面的本底标尺拦住。
    if checks and ref_rms > 0 and yard > 0 and yard_label != "目标电平":
        med_rms = float(np.median([c["rms"] for c in checks]))
        if not (ref_rms / 3.0 <= med_rms <= ref_rms * 3.0):
            db = 20 * np.log10(max(med_rms, 1e-9) / max(ref_rms, 1e-9))
            msg = (f"交付电平比参考录音高 {db:+.1f} dB"
                   "（底座本底电平 vs 参考录音电平，非损坏；端侧播放音量可调）")
            warnings.append(msg)
            log("warn", f"交付态电平诊断：{msg}")
    return {"ok": not problems, "checks": checks, "problems": problems,
            "warnings": warnings,
            "ref_rms": round(float(ref_rms), 5),
            "base_rms": round(float(base_rms), 5),
            "ref_hf_ratio": round(float(ref_hf_ratio), 5)}


def _apply_delivery_score(opt: dict, ver: dict, calibration) -> float | None:
    """P2-2：用交付态复验结果回填 finetune 的 score / improvement。

    旧实现把 score / baseline_score / improvement 全记成「底模最相似说话人」
    的 z 值（微调开始前算的），meta 里的 score 与 improvement 永远是 0，
    用户与前端看到的「分数」根本不是交付模型。这里用交付态余弦重算 score，
    baseline_score 保留底模值，improvement 才是真实增益。
    """
    if not (ver.get("loadable") and ver.get("cosine") is not None):
        return None
    _cos_ft = float(ver["cosine"])
    _z_ft = (float(ver["z"]) if ver.get("z") is not None
             else float(calibration.z(_cos_ft)))
    _z_base = float(opt.get("baseline_score", opt.get("score", 0.0)) or 0.0)
    opt["baseline_score"] = round(_z_base, 3)
    opt["score"] = round(_z_ft, 3)
    opt["cosine"] = round(_cos_ft, 4)
    opt["improvement"] = round(_z_ft - _z_base, 3)
    return float(opt["score"])


def _noise_floor_probe(model: VitsModel, frontend: TextFrontend, speaker_id: int,
                       *, texts: list[str] | None = None) -> float:
    """交付模型噪声底（多句中位，ns=0 确定性合成）。

    2026-12-12 Phase 0：验收只测 fp32、交付却是 int8，且全文没有噪声底
    门禁 —— 静态量化实测把干净模型从 −56.6 拖到 −48.3 dBFS，用户听到的
    沙沙声在构建日志里完全不可见。这里用与 analysis 脚本同口径的
    `denoise.noise_metrics`（32ms 帧 RMS 最低 10% 的 dBFS）做交付前实测。
    """
    from .denoise import noise_metrics
    vals: list[float] = []
    for text in (texts or DELIVERY_TEXTS[:2]):
        try:
            wav = model.synth(frontend(text), speaker_id,
                              noise_scale=0.0, noise_scale_w=0.0)
            if wav.size:
                vals.append(float(noise_metrics(wav)["noise_floor_dbfs"]))
        except Exception as e:  # noqa: BLE001 —— 单句失败不阻断，多句中位兜底
            log("warn", f"噪声底探针合成失败（{text[:10]}…）：{e}")
            continue
    return float(np.median(vals)) if vals else -240.0


def _noise_floor_ok(noise_dbfs: float, *, quantized: bool) -> bool:
    """噪声底门限：dBFS **越负越干净**，要求不高于 −50（fp32）/−45（int8）。

    单独成函数是为了防符号写反：`-63.7` 是干净、`-41.2` 是偏噪；
    旧实现写成 `noise >= -50` 会把干净判坏、把偏噪判好。
    """
    if not math.isfinite(float(noise_dbfs)) or float(noise_dbfs) <= -200.0:
        # -240 是 `_noise_floor_probe` 的「没测出来」哨兵；不能当干净放行。
        return False
    return float(noise_dbfs) <= (-45.0 if quantized else -50.0)


def _patch_synth_meta(path: Path, sp: dict) -> None:
    """把标定参数写进 ONNX metadata（fp32 与 int8 交付模型共用）。

    2026-12-12 Phase 0：旧实现只在 fp32 上写，随后 int8 覆盖 fp32 ——
    int8 产物没有 `mtts_noise_scale/mtts_noise_scale_w/mtts_length_scale`，
    UI 组包器读不到就回退 0.667/0.8/1.0，手机语速/音色与本地 preview 不一致。
    """
    import onnx as _onnx
    mo = _onnx.load(str(path))
    existing = {p.key: p for p in mo.metadata_props}
    for k, v in (("mtts_noise_scale", sp["noise_scale"]),
                 ("mtts_noise_scale_w", sp["noise_scale_w"]),
                 ("mtts_length_scale", sp["length_scale"])):
        if k in existing:
            existing[k].value = str(v)
        else:
            e = mo.metadata_props.add()
            e.key = k
            e.value = str(v)
    _onnx.save(mo, str(path))


def _patch_quality_meta(path: Path, *, quality_ok: bool, noise_dbfs: float,
                        quantized: bool) -> None:
    """把质量门禁结论写进交付 ONNX metadata（P1 复审）。

    此前 `quality_ok` 只活在 `model_meta-*.json` 里；UI 手动指定模型目录时
    meta 文件不在目录链上，packager.rs 读不到就**静默放行** —— 质量门禁可
    被换目录绕过。固化为 `mtts_quality_ok` / `mtts_noise_floor_dbfs` /
    `mtts_delivered_quantized` 后，组包器可直接从 ONNX 兜底读取。

    经临时文件 + os.replace 落盘：目录里的模型可能仍被 ORT 会话持有
    （Windows 直接原地保存有句柄冲突风险）。
    """
    import onnx as _onnx
    mo = _onnx.load(str(path))
    existing = {p.key: p for p in mo.metadata_props}
    for k, v in (("mtts_quality_ok", "true" if quality_ok else "false"),
                 ("mtts_noise_floor_dbfs", f"{float(noise_dbfs):.2f}"),
                 ("mtts_delivered_quantized", "true" if quantized else "false")):
        if k in existing:
            existing[k].value = v
        else:
            e = mo.metadata_props.add()
            e.key = k
            e.value = v
    tmp = path.with_name(path.name + ".qmeta.tmp")
    _onnx.save(mo, str(tmp))
    os.replace(tmp, path)


def _intelligibility_probe(model: VitsModel, frontend: TextFrontend,
                           speaker_id: int, data_dir: str | None,
                           max_sentences: int = 2, *,
                           synth_params: dict | None = None,
                           baseline_model: VitsModel | None = None) -> dict:
    """交付态可懂度回验（2026-11-13 新增，N13）：把交付模型合成的句子用 ASR
    转写回来与源文本比对 —— 拦「音区对上了但发音糊掉/说不出字」的坏模型。

    - 阈值**按底模本底校准**（2026-11-21 P2-2）：先用底模（`baseline_model`，
      同带宽同文本）合成同批句子测 ASR 基线 CER，阻断线 = min(0.8, max(0.35,
      基线 + 0.25))、告警线 = min(阻断线, max(0.3, 基线 + 0.15))。旧实现写死
      0.5/0.8：0.5~0.8 的宽告警带正好可能放进"发音糊但没到完全不可辨"的坏
      模型；本底校准后，正常底模基线（实测约 0.05~0.15）会把阻断线收紧到
      ~0.4 而不误杀。底模本底测不出时回退旧的 0.5/0.8；
    - `synth_params`：用交付标定参数合成（与手机口径一致，P0-1）；
    - ASR 未就绪 → 跳过（增强项，绝不因缺少 ASR 而阻断构建）。
    """
    from . import asr as asr_mod
    rec = asr_mod.try_load(data_dir)
    if rec is None:
        return {"ok": True, "skipped": "ASR 未就绪，跳过可懂度回验", "checks": []}
    sp = synth_params or {}
    ns = float(sp.get("noise_scale", 0.667))
    nsw = float(sp.get("noise_scale_w", 0.8))
    ls = float(sp.get("length_scale", 1.0))
    texts = DELIVERY_TEXTS[:max(1, max_sentences)]
    checks: list[dict] = []
    problems: list[str] = []

    # ── 底模本底校准：同文本、同采样参数，用底模（sid=0）测 ASR 基线 CER ──
    baseline_cer: float | None = None
    if baseline_model is not None:
        base_cers: list[float] = []
        for text in texts:
            ref = _norm_zh(text)
            if not ref:
                continue
            try:
                bw = baseline_model.synth(frontend(text), _base_probe_sid(baseline_model),
                                          noise_scale=ns,
                                          noise_scale_w=nsw, length_scale=ls)
                bw16 = resample(np.asarray(bw, np.float32),
                                baseline_model.sample_rate, 16000)
                bhyp = asr_mod.clean_text(rec.transcribe(bw16))
            except Exception as e:  # noqa: BLE001
                log("warn", f"底模本底 CER 测量失败（回退固定阈值 0.5/0.8）：{e}")
                break
            base_cers.append(_cer(_norm_zh(bhyp), ref))
        if base_cers:
            baseline_cer = float(np.median(base_cers))
    # 阻断线下限 0.35（2026-11-21 复核轮修正）：首版下限误取 0.5，健康底模
    # 基线（0.05~0.25）经 max(0.5, 基线+0.25) 恒等于 0.5 —— “按本底收紧阻断
    # 线”从未生效、与旧固定值完全相同。0.35 让基线 0.05~0.15 的阻断线落到
    # 0.35~0.40（真正收紧），0.35 兜底仍防基线测量噪声误杀。
    block = 0.8 if baseline_cer is None else min(0.8, max(0.35, baseline_cer + 0.25))
    warn_at = 0.5 if baseline_cer is None else min(block, max(0.3, baseline_cer + 0.15))

    for text in texts:
        ids = frontend(text)
        ref = _norm_zh(text)
        if not ref:
            continue
        # 抽签重抽（2026-12-12 realvoice）：ns>0 的合成是随机采样，单次抽签
        # 的 CER 有边缘方差（训练内探针同句实测 0.32~0.84 波动）——首抽越线
        # 时重抽 1 次，取两次较小值；系统性坏模型重抽也过不了线。
        cer: float | None = None
        hyp_last = ""
        for attempt in range(2):
            wav = model.synth(ids, speaker_id, noise_scale=ns,
                              noise_scale_w=nsw, length_scale=ls)
            # ASR 工作在 16 kHz：交付模型是 8 kHz，先升采样再送（频带对应关系不变）
            try:
                wav16 = resample(np.asarray(wav, np.float32), model.sample_rate, 16000)
                hyp_last = asr_mod.clean_text(rec.transcribe(wav16))
            except Exception as e:  # noqa: BLE001
                log("warn", f"可懂度回验转写失败（跳过该句）：{e}")
                cer = None
                break
            c = _cer(_norm_zh(hyp_last), ref)
            cer = c if cer is None else min(cer, c)
            if cer < block:
                break
            if attempt == 0:
                log("info", f"可懂度回验第 1 抽 CER {cer:.2f} 越线（抽签方差），重抽 1 次…")
        if cer is None:
            continue
        checks.append({"text": ref[:12], "cer": round(cer, 3), "asr": hyp_last[:24]})
        if cer >= block:
            problems.append(f"「{text[:12]}…」CER {cer:.2f}（合成音频几乎无法辨识内容）")
        elif cer >= warn_at:
            log("warn", f"可懂度告警：「{text[:12]}…」CER {cer:.2f}"
                        f"（底模本底 {baseline_cer if baseline_cer is not None else '≈'}"
                        f"，告警线 {warn_at:.2f}，未阻断）")
    out = {"ok": not problems, "checks": checks, "problems": problems}
    if baseline_cer is not None:
        out["baseline_cer"] = round(baseline_cer, 3)
        out["block_cer"] = round(block, 2)
        out["warn_cer"] = round(warn_at, 2)
    return out


def run_build(spec: dict) -> dict:
    t_start = time.time()
    # 数据目录透传给 SpeakerEncoder/ASR 的发现逻辑：Rust 编排层启动引擎时
    # 会显式注入 MTTS_DATA_DIR（voice_builder.rs），但 CLI `--data-dir`
    # 走的是本函数——此前未同步到环境，导致 models/offline/speaker/ 下的
    # CAM++ 被静默跳过、退化 cepstral（声纹选模/音色损失精度下降）。
    if spec.get("data_dir"):
        os.environ.setdefault("MTTS_DATA_DIR", str(spec["data_dir"]))
    mode = spec.get("mode", "adapt")
    if mode not in ("match", "adapt", "finetune"):
        raise ValueError(f"未知构建模式：{mode}（支持 match / adapt / finetune）")
    # 分阶段加权总进度：按构建模式装载阶段计划（util.stage/progress 据此
    # 把"阶段内百分比"折算成全程单调的总百分比，见 util.py）
    reset_stage_progress(mode)
    voice_code = spec.get("voice_code") or "voice"
    work_dir = Path(spec.get("work_dir") or ".").resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    cache_dir = Path(spec.get("cache_dir") or (work_dir / "cache"))
    model_out = Path(spec.get("model_out") or (work_dir / "models" / voice_code)).resolve()
    model_out.mkdir(parents=True, exist_ok=True)
    # 清理上一次构建残留的 ONNX：否则组包器会在一个目录里看到多个 .onnx，
    # 设备侧扫描到哪个模型不确定（可能加载旧音色）。
    for stale in model_out.glob("*.onnx"):
        try:
            stale.unlink()
        except OSError:
            pass

    stage("probe", "检查底模与音色来源…")
    if mode == "finetune":
        try:
            base_dir, base_onnx = _find_base_model(spec, require_train_weight=True)
        except RuntimeError as e:
            # 2026-12-11 审计：旧实现无条件降级为 adapt，用户以为在微调，
            # 实际产出的是底模原声（melo 单音色底模上 adapt 的数学解就是
            # 那一行）。降级必须**显式确认**：默认直接失败，把原因和可执行
            # 选项说清楚；CLI `--allow-degrade` / UI 二次确认才继续。
            if not bool(spec.get("allow_degrade", False)):
                raise RuntimeError(
                    "微调路线在该底座上不可用，且未允许自动降级：\n"
                    f"{e}\n"
                    "—— 声纹适配（adapt）在单音色底模上只会产出底模原声，"
                    "不是目标音色。要继续请显式传 allow_degrade=true"
                    "（CLI: --allow-degrade），或改用训练齐备的底模"
                    "（melo checkpoint / 自训 22050 底座）。"
                ) from e
            log("warn", f"微调路线在该底座上不可用，按显式授权降级为声纹适配（adapt）：{e}")
            log("warn", "声纹适配不会学习目标音色；当前底座只有底模本人可用。")
            mode = "adapt"
            spec = {**spec, "mode": "adapt"}
            base_dir, base_onnx = _find_base_model(spec, require_train_weight=False)
    else:
        base_dir, base_onnx = _find_base_model(spec, require_train_weight=False)
    log("info", f"底模目录：{base_dir}；使用 {base_onnx.name}")

    # ── 素材策略（2026-12-11 P1；2026-12-12 Phase 1 默认改 real_first）──
    # auto/tts_first：平台 TTS 生成语料 + 真声切片混训（旧行为）；
    # real_only：只用真声切片（ASR 转写），不生成 TTS 语料；
    # real_first：先测真声有效时长，≥ real_min_seconds 时等同 real_only，
    #             不足时退回 TTS 补齐（并如实告警）。
    # Phase 1：默认 **real_first** —— 真声是唯一身份来源，TTS 只补覆盖。
    source_mode = str(spec.get("source_mode") or "real_first").lower()
    ref_audio = spec.get("ref_audio") or ""
    if source_mode in ("real_only", "real_first"):
        if not ref_audio or not Path(ref_audio).is_file():
            if source_mode == "real_first":
                # Breeze Voice Design 等无参考音频的来源：real_first 无从谈起，
                # 自动回退 TTS 为主（不阻断），并如实说明。
                log("warn", "真声优先需要参考音频；当前未提供，自动回退为 TTS 为主（auto）")
                source_mode = "auto"
            else:
                raise RuntimeError(
                    f"source_mode={source_mode} 需要先提供参考/真声音频（ref_audio）")
    if source_mode in ("real_only", "real_first"):
        _use_real = source_mode == "real_only"
        if _use_real:
            # 纯真声准入（P1 复审，uuu 案例）：用户显式选择要尊重，但必须
            # 如实告知代价 —— VAD 有效人声 < 3 分钟时切片语料只有几十段，
            # 训练集分布窄，对训练集外文本（校准句/日常句）泛化差，交付态
            # 可懂度回验很可能不过（实测 123s → 回验单句 CER 0.89）。
            try:
                from .audio_io import decode as _dec, energy_vad as _vad
                _x = _dec(ref_audio, 16000)
                _voiced = float(sum(b - a for a, b in _vad(_x, 16000)))
                _need = float(spec.get("real_min_seconds") or 180.0)
                if _voiced < _need:
                    log("warn", f"纯真声模式：有效人声仅 {_voiced:.0f}s（< {_need:.0f}s），"
                                "切片语料会明显偏少，对训练集外文本的发音泛化差，"
                                "可懂度门禁很可能不通过 —— 建议改用「真声优先」"
                                "（real_first）让平台 TTS 补齐语料覆盖")
            except Exception as e:  # noqa: BLE001 —— 量不出就只提示，不阻断
                log("warn", f"纯真声时长检测失败（跳过准入警告）：{e}")
        if source_mode == "real_first":
            _src_kind = str((spec.get("source") or {}).get("kind") or "").lower()
            if _src_kind == "reference":
                # 来源本身就是纯参考音频：没有 TTS 可补齐，直接用真声切片，
                # 否则会打印「改用 TTS 补齐」却最终因 <5 条失败（误导）。
                _use_real = True
                log("info", "真声优先：来源为纯参考音频，直接按 real_only 使用"
                            "（没有 TTS 可补齐）")
            else:
                try:
                    from .audio_io import decode as _dec, energy_vad as _vad
                    _x = _dec(ref_audio, 16000)
                    _voiced = float(sum(b - a for a, b in _vad(_x, 16000)))
                    _need = float(spec.get("real_min_seconds") or 180.0)
                    _use_real = _voiced >= _need
                    if _use_real:
                        log("info", f"真声优先：检测到 {_voiced:.0f}s 有效人声 ≥ {_need:.0f}s，"
                                    "跳过 TTS 语料生成")
                    else:
                        log("warn", f"真声优先：仅 {_voiced:.0f}s 有效人声 < {_need:.0f}s，"
                                    "改用 TTS 补齐（真声切片仍会混入）")
                except Exception as e:  # noqa: BLE001
                    log("warn", f"真声时长检测失败（按 TTS 为主）：{e}")
        if _use_real:
            spec = {**spec,
                    "source": {**(spec.get("source") or {}), "kind": "reference"}}
            log("info", "素材策略 real_only：只使用真声切片 + ASR 转写，不生成 TTS 语料")

    source = build_source(spec)
    chk = source.check()
    if not chk["available"]:
        raise RuntimeError(f"音色来源「{source.label}」不可用：{chk['reason']}")

    stage("source", f"从「{source.label}」提取目标音色…")
    corpus_texts: list[str] = []
    if source.kind != "reference":
        # 语料按转译档位取前 N 句（corpus_size 由前端档位下发：30/60/100）。
        # 历史实验（.workbuddy 2026-11-06）：高音女声 365.9Hz 达标需要 ≥100 句
        # + 30~50 epochs，30 句只够"初步成形"—— 这就是"语料过短"警告几乎必现
        # 的根源。默认 30 保持向后兼容（CLI 旧调用不带 corpus_size）。
        corpus_size = max(1, min(int(spec.get("corpus_size") or 30), len(CORPUS_TEXTS)))
        corpus_texts = CORPUS_TEXTS[:corpus_size]
        if corpus_size < len(CORPUS_TEXTS):
            log("info", f"语料取前 {corpus_size}/{len(CORPUS_TEXTS)} 句（由转译档位决定）")
    # finetune 需要「音频 + 文本」配对；adapt/match 只需音频
    pairs = source.generate_pairs(corpus_texts, spec.get("ref_audio") or "",
                                  work_dir / "corpus",
                                  lambda d, t, m, **kw: progress(d, t, m, **kw))
    src_wavs = [p for p, _ in pairs] if pairs else []
    if not src_wavs:
        src_wavs = source.generate(corpus_texts, spec.get("ref_audio") or "",
                                   work_dir / "corpus",
                                   lambda d, t, m, **kw: progress(d, t, m, **kw))
        pairs = [(p, "") for p in src_wavs]
    if not src_wavs:
        raise RuntimeError("没有获得任何可用的目标音色音频")
    # ── 参考音频真声入训（ASR 转写）────────────────────────────
    # 三大模型语料是"仿音"（克隆模型的再合成），用户参考音频是整条流水线里
    # 唯一的真实目标音频。切片 + ASR 补转写后：有文本的切片作为「音频+文本」
    # 对混进微调集；所有切片并入目标声纹 / F0 统计，锚点更真。
    pairs = _reference_asr_pairs(spec, work_dir, source.kind, pairs,
                                 lambda d, t, m, **kw: progress(d, t, m, **kw))
    # ── 文本正则化（P1 复审）：阿拉伯数字/百分号 → 中文读法 ──────────
    # ASR 常把音频里念的「三件 / 二零二六年 / 百分之五十」转写成「3件 /
    # 2026年 / 50%」，而底模 lexicon 只有汉字词条 —— 一条含数字的语料会在
    # OOV 门被整条丢弃（音频说的是汉字，文本却音素化不了）。统一转写后，
    # 音素序列与音频内容重新对齐。只动训练语料文本，交付前端契约不变。
    _n_num = sum(1 for _, t in pairs if _RE_ARABIC.search(t or ""))
    if _n_num:
        pairs = [(w, normalize_cn_numbers(t)) for w, t in pairs]
        log("info", f"文本正则化：{_n_num} 条语料含阿拉伯数字/百分号，"
                    "已转为中文读法（降低 OOV 整条丢弃）")
    src_wavs = [p for p, _ in pairs]
    # 逐文件解码：单条语料损坏（服务端错误页、截断文件）只丢弃该条，
    # 不再让整个构建失败。坏文件会在日志里列出，便于定位来源。
    # ── 语料质量门（2026-11-13 新增，N1）──
    # 解码成功的语料还要过三查（电平/削波/静音占比，audio_io.quick_quality_check）：
    # 修不好的脏（近静音、大面积削波、大段静音）带着整句文本进微调集，
    # 比少几条语料伤害更大。不合格条目同步从 pairs 剔除（否则后面音素化还会用）。
    # 解码结果缓存到 decoded：ASR 内容回验复用，避免二次解码整批语料。
    from .audio_io import quick_quality_check
    clips = []
    decoded: dict[str, np.ndarray] = {}
    for p in src_wavs:
        try:
            c = decode(p, 16000)
        except Exception as e:  # noqa: BLE001
            log("warn", f"语料解码失败，已跳过 {Path(p).name}：{e}")
            continue
        ok, reason = quick_quality_check(c, 16000)
        if not ok:
            log("warn", f"语料 {Path(p).name} 质检不合格（{reason}），已整条丢弃")
            continue
        decoded[p] = c
        clips.append(c)
    pairs = [(w, t) for w, t in pairs if w in decoded]
    src_wavs = [p for p, _ in pairs]
    if not clips:
        raise RuntimeError("目标音色音频解码后为空（所有来源文件都无法解码、质检不合格或过短）")

    # ── 谱形/音区门（2026-12-11 P1）──────────────────────────────
    # 合成语料的倒谱门在 0.97~0.998 饱和（实测 20 句全过 0.975，但
    # 300–3400Hz 谱相关只有 0.69–0.93）。这里用**真声切片**做锚，
    # 对每条仿音语料再拦一层 LTAS/F0：合成只是补覆盖，不能把克隆的
    # 偏亮偏薄带进训练集。
    _gate_real = [decoded[p] for p in decoded if Path(p).parent.name == "reference"]
    if _gate_real:
        try:
            _ref_ltas = ltas_bands(np.concatenate(_gate_real), 16000)
            _ref_f0 = f0_median(np.concatenate(_gate_real), 16000)
            # LTAS 阈值（2026-12-12 realvoice 实测修正）：首版默认 3.0 dB 定在
            # 克隆语料的**天然分布带内**——IndexTTS 克隆对真声锚的跨域谱差
            # 实测集中 3.0~4.2 dB（本轮 79 条全在这个带、F0 全部 <1.8st），
            # 3.0 等于大规模误杀（合成语料 79→20，训练数据暴跌 75%）。改 5.0
            # （分布 P95 之外，只拦明显偏亮偏薄的坏克隆）；spec
            # corpus_ltas_max_db 与 F0 门（3.0st，本轮最大 1.76st）维持。
            _ltas_max = float(spec.get("corpus_ltas_max_db") or 5.0)
            _f0_max = float(spec.get("corpus_f0_max_st") or 3.0)
            # 声纹门（P1 复审）：IndexTTS/dots 的语料脚本自带逐句倒谱门，
            # GSV/Breeze（HTTP 适配器）没有任何音色级拦截 —— 这里统一补上
            # 同款 CMN 倒谱门（8k 带宽口径，与脚本门同一标定）。对已经过
            # 脚本门的来源再跑一遍是无害冗余，故只对缺门的来源启用。
            _spk_gate = 0.0
            if source.kind not in ("index", "dots", "reference"):
                try:
                    _spk_gate = float(os.environ.get("MTTS_CORPUS_TIMBRE_GATE", "0.975"))
                except ValueError:
                    _spk_gate = 0.975
            _gate_ref_emb = None
            if _spk_gate > 0:
                try:
                    from .metrics import cepstral_embedding
                    _gate_ref_emb = cepstral_embedding(
                        np.concatenate(_gate_real), 16000, model_sr=8000)
                except Exception as e:  # noqa: BLE001
                    log("warn", f"声纹门锚点计算失败（本批跳过声纹门）：{e}")
                    _spk_gate = 0.0
            _kept: list[tuple[str, str]] = []
            _dropped = 0
            for _w, _t in pairs:
                if Path(_w).parent.name == "reference" or not _t.strip():
                    _kept.append((_w, _t))
                    continue
                _c = decoded.get(_w)
                if _c is None:
                    continue
                try:
                    _ld = ltas_distance(ltas_bands(_c, 16000), _ref_ltas)
                    _f0 = f0_median(_c, 16000)
                except Exception:  # noqa: BLE001 —— 测不出不误杀
                    _kept.append((_w, _t))
                    continue
                _fg = abs(semitones(_f0, _ref_f0)) if (_f0 > 0 and _ref_f0 > 0) else 0.0
                _gc = 0.0
                if _gate_ref_emb is not None:
                    try:
                        _emb = cepstral_embedding(_c, 16000, model_sr=8000)
                        _gc = float(np.dot(_emb, _gate_ref_emb)
                                    / (np.linalg.norm(_emb) * np.linalg.norm(_gate_ref_emb)
                                       + 1e-9))
                    except Exception:  # noqa: BLE001 —— 测不出不误杀
                        _gc = 1.0
                if _ld > _ltas_max or _fg > _f0_max or (0 < _gc < _spk_gate):
                    _dropped += 1
                    log("warn", f"语料 {Path(_w).name} 谱形/音区门不合格"
                                f"（LTAS {_ld:.2f}dB / F0 {_fg:.2f}st"
                                + (f" / 音色cos {_gc:.3f}" if _gate_ref_emb is not None else "")
                                + "），已丢弃")
                else:
                    _kept.append((_w, _t))
            pairs = _kept
            src_wavs = [p for p, _ in pairs]
            log("info", f"谱形/音区门：丢弃 {_dropped} 条（LTAS>{_ltas_max:.1f}dB "
                        f"或 F0>{_f0_max:.1f}st"
                        + (f" 或 音色cos<{_spk_gate:.3f}" if _spk_gate > 0 else "")
                        + f"；锚 = {len(_gate_real)} 段真声）")
        except Exception as e:  # noqa: BLE001
            log("warn", f"谱形/音区门计算失败（跳过该门）：{e}")

    # ── ASR 内容一致性回验（N1/2.2c）：拦"漏字/串词"的仿音语料 ──
    pairs = _corpus_asr_gate(spec, pairs, decoded,
                             lambda d, t, m, **kw: progress(d, t, m, **kw))
    src_wavs = [p for p, _ in pairs]

    # ── 语速统计（2026-11-27 第四轮）：语速标定的目标侧输入 ──────────
    # 「语速过快」实测根因：底模时长预测器节奏与目标语料无关（温柔同句
    # 6.09 vs 3.94 音节/s），而旧流水线里没有任何一处看语速。取**带文本**
    # 的语料对统计目标音节率（汉字数/秒，静音包含在内 —— 与底模侧同口径
    # 对比即可，不需要 VAD 剔静音）。
    def _zh_syl_count(t: str) -> int:
        # 只数汉字（去掉标点/空格/数字字母）；多音字按一字一音节，误差双方抵消
        return sum(1 for ch in t if "\u4e00" <= ch <= "\u9fff")

    corpus_syl_rate = 0.0
    _syl_n, _sec_n = 0, 0.0
    for w, t in pairs:
        if not t.strip() or w not in decoded:
            continue
        n = _zh_syl_count(t)
        if n <= 0:
            continue
        _syl_n += n
        # 有声时长口径（2026-12-11）：停顿不算语速；旧实现用总时长会把
        # 「停顿多」误判成「语速慢」，进而把交付 ls 拉大。
        _sec_n += _voiced_seconds(decoded[w], 16000)
    if _syl_n >= 20 and _sec_n >= 4.0:
        corpus_syl_rate = _syl_n / _sec_n
        log("info", f"目标语料语速：{corpus_syl_rate:.2f} 音节/s（{_syl_n} 音节 / "
                    f"{_sec_n:.1f}s 有声时长，语速标定用）")

    stage("encoder", "加载声纹编码器…")
    encoder = SpeakerEncoder(cache_dir=spec.get("encoder_cache"), prefer=spec.get("encoder", "auto"))
    log("info", f"声纹编码器：{encoder.describe()}")

    model = VitsModel(base_onnx, threads=int(spec.get("threads", 4)),
                      provider=spec.get("provider", "auto"))
    # 文本前端必须与底模 ONNX 的 metadata 一致（punctuation/add_blank），
    # 并且要和手机端 sherpa-onnx 的加载规则一致。
    frontend = TextFrontend(base_dir,
                            punctuation=model.meta.get("punctuation"),
                            add_blank=model.add_blank,
                            model_meta=model.meta)
    # 词表一致性交叉检查（2026-11-26）：混合目录（两个底模残留并存）时，
    # “取最大 ONNX”与目录里的 tokens.txt/lexicon.txt 可能来自不同模型 ——
    # token id 序列会整体错位，音素全错甚至全场白跑。enc_p.emb 行数是
    # ONNX 自己的词表大小，与 tokens.txt 条数不一致时显式告警
    # （不硬失败：个别底模可能带额外特殊 token，功能问题由交付态回验兜底）。
    if model.vocab_size_onnx and model.vocab_size_onnx != len(frontend.tokens):
        log("warn", f"底模词表疑似错配：ONNX enc_p 词表 {model.vocab_size_onnx} ≠ "
                    f"tokens.txt 条数 {len(frontend.tokens)}（{base_dir}）。"
                    "若目录里混有两个底模的残留，请在引擎中心重新下载同一套"
                    "（ONNX + tokens + lexicon + dict）后再构建")
    # ── 真声锚点（P1-C，2026-11-21）：真声切片是流水线里唯一无偏的目标样本 ──
    # 仿音语料相对真声有系统性偏差（README §2.6 自测：F0 −2.4 半音、300–800Hz
    # 厚度差 −4.9 dB）。此前目标声纹 / target_f0 / 电平基准全部取自「仿音为主
    # 的混合语料」，验收存在循环论证：把仿音平均学得再像也能拿高分，但与目标
    # 本人仍有偏差。混合来源且真声素材足够（≥3s）时，改用**纯真声**做声纹 /
    # F0 / 电平锚点；仿音语料只进训练集，不参与验收度量。
    real_clips = [decoded[p] for p in decoded if Path(p).parent.name == "reference"]
    real_seconds = sum(c.size / 16000 for c in real_clips)
    use_real_anchor = (bool(real_clips) and real_seconds >= 3.0
                       and len(real_clips) < len(clips))
    anchor_clips = real_clips if use_real_anchor else clips
    if use_real_anchor:
        log("info", f"目标声纹/F0/电平锚点：真声切片（{len(real_clips)} 段 / "
                    f"{real_seconds:.1f}s）—— 仿音语料仅用于训练，不参与验收")
    elif real_clips and len(real_clips) < len(clips):
        log("info", f"真声切片仅 {real_seconds:.1f}s（<3s），"
                    "声纹/F0/电平锚点退回混合语料口径")
    target, n_clips = target_embedding(encoder, anchor_clips, 16000, model.sample_rate)
    log("info", f"目标声纹来自 {n_clips} 段锚点音频，共 {sum(c.size/16000 for c in anchor_clips):.1f}s")

    # 锚点音频的基频（多片段取中位数）：音高对不上时，声纹再"像"听起来也是别人
    f0s = []
    for c in anchor_clips:
        f = f0_median(c, 16000)
        if f > 0:
            f0s.append(f)
    target_f0 = float(np.median(f0s)) if f0s else 0.0
    if target_f0 > 0:
        log("info", f"参考音频基频中位数：{target_f0:.1f} Hz（{len(f0s)} 段有效）")
    else:
        log("warn", "参考音频未能测出稳定基频（可能是气声/音乐），音高约束已跳过")

    stage("bank", "建立底模声纹库…")
    W, calib_ids, bank_info = build_bank(model, frontend, encoder, cache_dir,
                                         calib_index=0, force=bool(spec.get("force_bank")))
    # bank 行号 → 底模真实 sid（melo 系 bank 只采 speaker_id 指向的真实行，
    # 行号与 sid 不再恒等；theresa 系全表采样时恒等，行为不变）
    bank_sids: list[int] = [int(x) for x in (bank_info.get("sids")
                                             or range(len(W)))]
    # 用底模自身配对分布校准声纹分数：随意两人也有 ~0.90，原始余弦没有区分度
    calibration = calibrate_from_bank(W)
    sims = W @ target
    best_bank_row = int(np.argmax(sims))
    best_sid = bank_sids[best_bank_row]
    log("info", f"底模内部配对余弦：中位数 {calibration.p50:.4f} / p75 {calibration.p75:.4f}"
                f"（说明原始余弦区分度有限，后续按 z 分数评估）")
    log("info", f"底模最相似说话人 sid={best_sid}，余弦={float(np.max(sims)):.4f}，"
                f"z={calibration.z(float(np.max(sims))):.2f}")
    # 声纹库逐 sid F0（build_bank v2）：三处用途 —— 候选池并入 F0 匹配集、
    # 训练预算的音区难度、交付采样参数标定的底模中位。旧缓存没有该字段时为空，
    # 各调用点自动退回旧抽样逻辑。
    bank_f0s = np.asarray(bank_info.get("f0s") or [], np.float32)
    if bank_f0s.size >= len(W):
        _bf = [f for f in bank_f0s[: len(W)] if f > 0]
        log("info", f"声纹库 F0 索引：{len(_bf)}/{len(W)} 人有效，"
                    f"中位 {float(np.median(_bf)):.0f}Hz，范围 "
                    f"{float(np.min(_bf)):.0f}~{float(np.max(_bf)):.0f}Hz"
                    + (f"；参考 {target_f0:.0f}Hz 最近者 Δ"
                       f"{min(abs(semitones(f, target_f0)) for f in _bf):.2f} 半音"
                       if target_f0 > 0 else ""))
    # 锚点 LTAS（1/3 倍频程谱形，去整体电平）：交付口径重排的谱形参照 ——
    # 实测声纹余弦对感知相似有盲区，LTAS 差与 F0 差才是听感主导项。
    # 注意：这里不能再 `from .metrics import ltas_bands` —— 函数内的局部
    # import 会把同名变量标记为局部，导致上面的「谱形/音区门」在赋值前
    # 引用它而抛 UnboundLocalError（2026-12-12 端到端实测踩到，门被静默跳过）。
    target_ltas = None
    if anchor_clips:
        try:
            target_ltas = ltas_bands(np.concatenate(anchor_clips), 16000)
        except Exception as e:  # noqa: BLE001 —— 谱形参照不可得时重排自动降级为 z+F0
            log("warn", f"锚点 LTAS 计算失败（重排不带谱形项）：{e}")

    resources = copy_model_resources(base_dir, model_out,
                                     include_far=bool(spec.get("include_rule_far", True)))
    out_onnx = model_out / "model.onnx"
    preview_text = CALIB_SENTENCES[1]
    # melo 路线：验收用 fp32（GPU 上快），交付在验收后替换为 int8
    # （2026-12-11：旧实现先量化再验收，44.1k int8 在 CPU 上 8~15 分钟）。
    pending_int8: Path | None = None

    # melo 系底模（带 tones 输入）走自持微调管线：vendor finetune.py 只认
    # vits_chinese 结构，melo 的 tone/language/BERT 投影层与它不兼容。
    _melo_route = ("tones" in model.in_names) or ("melo" in str(model.model_type).lower())
    # 语速标定变量：melo 与 adapt 分支各自赋值；match 分支不测语速。
    # 旧实现只在后两个分支赋值，`--mode match` 在 1499 行引用未定义变量直接
    # UnboundLocalError（2026-12-12 Phase 0 修复）。
    model_syl_rate = 0.0
    if mode == "finetune" and _melo_route:
        # ── MeloTTS 微调：真正把目标音色学进 emb_g 新行 + flow/dec ──
        from .melo_finetune import (
            melo_export_onnx,
            melo_finetune as do_melo_finetune,
            quantize_melo_onnx_static,
        )

        train = _find_melo_train(base_dir, spec.get("data_dir"))
        if not train:
            raise RuntimeError(
                "melo 微调需要 checkpoint.pth + config.json（可与 ONNX 同目录，"
                "或放在同级 melo-train/）。当前未找到；请下载 "
                "myshell-ai/MeloTTS-Chinese 的 checkpoint.pth / config.json，"
                "放到 models/melo-train/ 或 models/offline/。")
        pair_rows = [(w, t) for w, t in pairs if t.strip()]
        if len(pair_rows) < 5:
            if source.kind == "reference":
                hint = (f"真声素材不足：只得到 {len(pair_rows)} 段带文本切片。"
                        "建议提供 5~10 分钟本人朗读；若切片无文本，请先在引擎中心"
                        "下载「语音识别（ASR）」为切片补转写")
            else:
                hint = "请查看上方语料合成日志定位失败句"
            raise RuntimeError(f"微调需要带文本的语料对，当前只有 {len(pair_rows)} 条。{hint}")

        # ── 真声加权（2026-12-11 P1）──
        # melo 分支此前把真声切片与合成语料等权平铺：5s 真声 vs 100 句克隆，
        # 真声占比 <5%，微调学到的仍是克隆。这里按目标占比重复真声行，
        # 让真声在 batch 中占 real_ratio（P1 规格默认 0.7；重复次数按时长
        # 动态算，不再有 ×10 硬上限，日志只打印实际占比）。
        # 2026-12-12 Phase 0：OOV 必须在**重复之前**过滤。旧实现先 ×10 再在
        # melo_finetune 里逐条查 OOV —— 一条含「嗯」的真声切片会连带丢掉
        # 10 个槽位（e2e-e200 实测），真声占比从 50% 掉到 38%。
        _oov_drop = [t for _, t in pair_rows if frontend.oov_chars(t)]
        if _oov_drop:
            log("warn", f"微调语料含底模词表外字符，已先整条剔除 "
                        f"{len(_oov_drop)} 条（例：{_oov_drop[0][:18]}…），"
                        "再按剩余条数计算真声重复次数")
            pair_rows = [(w, t) for w, t in pair_rows if not frontend.oov_chars(t)]
        if len(pair_rows) < 5:
            raise RuntimeError(
                f"剔除词表外字符后仅剩 {len(pair_rows)} 条可用语料（≥5 才可训练）。"
                "请提供更干净的参考音频，或换含该字词的底模词表。")
        _real_rows = [(w, t) for w, t in pair_rows
                      if Path(w).parent.name == "reference"]
        _synth_rows = [(w, t) for w, t in pair_rows
                       if Path(w).parent.name != "reference"]
        # 两阶段微调（P2 实验，spec.two_stage=true 启用）：真声与克隆语料
        # 是两个分布——混合训练时模型在两者间折中（uuu/e2edemo 实测模型
        # 余弦 0.64 vs 语料渲染 0.81）。改为：阶段 1 学克隆分布（合成语料
        # 为主、真声原样作锚点），阶段 2 从阶段 1 权重 resume、以真声为
        # 主收尾（低 lr、少量轮数，混 1× 合成语料防遗忘）。对照实验已证
        # 管线本身能把同域语料学到天花板 96%，两阶段针对的是混合分布折中。
        _two_stage = (bool(spec.get("two_stage"))
                      and bool(_real_rows) and bool(_synth_rows))
        if _two_stage:
            _real_sec2 = sum(decoded[w].size / 16000 for w, _ in _real_rows
                             if w in decoded)
            _s2_real = _real_rows * 2
            _s2_synth = _evenly_sample(_synth_rows, len(_real_rows))
            log("info", f"两阶段微调：阶段 1 = 合成 {len(_synth_rows)} 条 + "
                        f"真声 {len(_real_rows)} 条（锚点）；阶段 2 = 真声 "
                        f"{len(_real_rows)}×2（{_real_sec2:.0f}s）+ 合成抽稀 "
                        f"{len(_s2_synth)} 条防遗忘，低 lr 收尾")
        elif _real_rows and _synth_rows:
            # P1-2 规格：默认 0.7；重复次数按真声实际秒数 / 合成时长动态算，
            # 不再硬上限 10。日志只打印实际占比（旧版打印目标值，误导）。
            _ratio = min(max(float(spec.get("real_ratio") or 0.7), 0.1), 0.9)
            _real_sec = sum(decoded[w].size / 16000 for w, _ in _real_rows
                            if w in decoded)
            _synth_sec = sum(decoded[w].size / 16000 for w, _ in _synth_rows
                             if w in decoded)
            _synth_keep, _rep, _actual = _balance_real_rows(
                _synth_rows, _real_rows, _ratio,
                real_seconds=_real_sec, synth_seconds=_synth_sec)
            pair_rows = _synth_keep + _real_rows * _rep
            _trim = (f"，等距抽稀 {len(_synth_keep)} 条"
                     if len(_synth_keep) < len(_synth_rows) else "")
            log("info", f"真声加权：{len(_real_rows)} 条 ×{_rep}，实际占比 "
                        f"{_actual:.0%}（真声 {_real_sec:.1f}s / 合成 "
                        f"{_synth_sec:.1f}s，合成 {len(_synth_keep)} 条{_trim}）")
            if _real_sec < 30.0:
                log("warn", f"真声过短（{_real_sec:.1f}s < 30s）：重复倍率已收敛到 "
                            f"≤{max(1, _rep)}（短素材重复不增加内容多样性，"
                            "过量重复只会过拟合）；目标占比可能未达到，"
                            "音色会偏向合成语料 —— 建议补足 5~10 分钟本人朗读")
            elif _rep > 10:
                log("warn", f"真声重复 {_rep} 次才达到配比：重复不增加内容多样性；"
                            "建议补足 5~10 分钟本人朗读")
            if _actual < 0.5:
                log("warn", f"实际真声占比 {_actual:.0%} < 50%：真声时长不足，"
                            "重复已达安全阀；音色大概率仍偏向合成语料")
        elif _real_rows:
            log("info", f"纯真声语料：{len(_real_rows)} 条（无合成语料）")

        # 训练预算按**实际入训的唯一音频**算（P1-2 抽稀合成语料后，
        # 不能再拿原始 100 句的时长估轮数，否则 30 句数据会被训 160 轮）。
        _uniq_paths = {w for w, _ in pair_rows}
        corpus_seconds = sum(decoded[w].size / 16000
                             for w in _uniq_paths if w in decoded)
        # melo 的步数预算：44.1k + 大模型，40 轮只是起点；语料每 2 分钟 +40 轮，
        # 音区每超 1 半音 +8 轮，上限 300（4060 上约 1~2 小时）。
        _med = 0.0
        if bank_f0s.size >= len(W):
            _bf = [float(f) for f in bank_f0s[: len(W)] if f > 0]
            _med = float(np.median(_bf)) if _bf else 0.0
        _diff = abs(semitones(target_f0, _med)) if (target_f0 > 0 and _med > 0) else 0.0
        _explicit = int(spec.get("epochs") or 0)
        _auto = min(300, 40 + min(160, int(corpus_seconds // 120) * 40)
                    + int(_diff * 8))
        # UI 档位的 epochs 对 melo 只作**下限**：12 轮对 44.1k 大模型远远不够，
        # 与 vendor 的 _auto 逻辑同语义（显式值低时上调并说明）。
        epochs = max(_explicit, _auto) if _explicit > 0 else _auto
        if _explicit > 0 and _explicit < _auto:
            log("info", f"melo 训练预算：显式 {_explicit} 轮低于实测所需，"
                        f"上调到 {_auto} 轮（语料 {corpus_seconds:.0f}s / "
                        f"音区难度 {_diff:.1f} 半音）")
        if corpus_seconds < 180.0:
            log("warn", f"语料仅 {corpus_seconds:.0f}s（<3 分钟），melo 微调 {epochs} 轮；"
                        "3 分钟以下只能做到「有点像」，不要按高相似度预期。"
                        "「很像」的最低配置是 5~10 分钟真声 + 100 句语料")
        # P1-11：训练内探针必须用交付估计参数，而不是写死 0.667/0.8/1.0。
        # 用训练前的底模 F0 分布做一次标定估计（ls 已恒 1.0）；训练后的
        # 最终标定仍以导出模型的实测 F0 为准，二者只可能在 ns/nsw 上差一档。
        _pre_f0s = ([float(f) for f in bank_f0s[: len(W)] if f > 0]
                    if bank_f0s.size >= len(W) else [])
        if not _pre_f0s and target_f0 > 0:
            _pre_f0s = [float(target_f0)]
        probe_params = calibrate_synth_params(target_f0, 0.0, _pre_f0s)
        log("info", f"训练探针采样参数（训练前估计）："
                    f"ns={probe_params['noise_scale']} "
                    f"nsw={probe_params['noise_scale_w']} ls=1.0")
        stage("finetune", f"微调 MeloTTS（{epochs} epochs，44.1kHz）…")
        _probe_texts = list(CALIB_SENTENCES) + [
            (corpus_texts[0] if corpus_texts else CALIB_SENTENCES[0])]
        # 交付口径：sdp_ratio / bake_length_scale 统一由 spec（或 env）决定，
        # 训练探针与最终导出共用同一组值。旧实现两处都不传 —— 文档定版配方
        # 的 sdp_ratio=0 / bake_length_scale=1.35 实际从未进入主流程，手机端
        # 又忽略 param.lengthScale，语速只能靠默认值。
        _melo_sdp_ratio = spec.get("melo_sdp_ratio", spec.get("sdp_ratio"))
        if _melo_sdp_ratio is not None:
            _melo_sdp_ratio = float(_melo_sdp_ratio)
        _melo_bake_ls = spec.get("melo_bake_length_scale",
                                 spec.get("bake_length_scale"))
        if _melo_bake_ls is None:
            _env_bake = os.environ.get("MTTS_MELO_BAKE_LENGTH_SCALE")
            if _env_bake not in (None, ""):
                try:
                    _melo_bake_ls = float(_env_bake)
                except ValueError:
                    log("warn", f"MTTS_MELO_BAKE_LENGTH_SCALE 非数字"
                                f"（{_env_bake}），已忽略")
        if _melo_bake_ls is not None:
            _melo_bake_ls = float(_melo_bake_ls)
        _ft_common = dict(
            base_model_dir=base_dir,
            checkpoint=train["checkpoint"],
            config_path=train["config"],
            out_dir=work_dir / "finetuned",
            # ⚠️ 新行号必须用**表行数**（melo 表 256 行），不是 metadata
            # n_speakers=1；否则会覆盖 ZH 行 1，而不是新增第 257 行。
            new_sid=int(model.table.shape[0]),
            batch_size=int(spec.get("batch_size", 2)),
            lr=float(spec.get("lr", 1e-4)),
            target_f0=target_f0,
            asr_data_dir=spec.get("data_dir"),
            probe_texts=_probe_texts,
            freeze_dp=bool(spec.get("freeze_dp", False)),
            # 单阶段可按 spec 显式冻结 emb_g；两阶段阶段 2 默认冻结（见下）。
            freeze_emb=bool(spec.get("freeze_emb", False)),
            speaker_loss_weight=spec.get("speaker_loss_weight"),
            early_stop_min_spk=spec.get("early_stop_min_spk"),
            sdp_ratio=_melo_sdp_ratio,
            bake_length_scale=_melo_bake_ls,
            # melo 默认**关 GAN**（2026-12-12 对照实测）：同语料同轮数，
            # use_gan=True 的产物噪声底 −51.6 dBFS、8–11k 20.9%、LTAS 3.31；
            # 关掉后 −56.8 dBFS、15.9%、2.72（参考 11.74%）。小语料下 MPD
            # 判别器会逼解码器"造"高频，听感即沙沙声；需要锐度时显式开。
            use_gan=bool(spec.get("use_gan", False)),
            d_pth=train.get("d_pth"),
            device=spec.get("device", "auto"),
            target_ltas=target_ltas,
            probe_params=probe_params,
        )
        if _two_stage:
            # 断点续跑（P2）：阶段 1 完成后把产物另存 stage1 固定名；spec
            # two_stage_resume 指向它时跳过阶段 1（阶段 2 崩溃后的重跑
            # 不必重付阶段 1 的几十分钟）。
            _s1_saved = work_dir / "finetuned" / "G_melo_ft_stage1.pth"
            _resume_s1 = spec.get("two_stage_resume")
            if _resume_s1 and Path(str(_resume_s1)).is_file():
                ft1 = {"g_pth": str(_resume_s1), "best_epoch": -1,
                       "probe_gap": None, "probe_cer": None,
                       "probe_spk_cos": None, "losses": [],
                       "samples": 0, "epochs": 0}
                log("info", f"两阶段断点续跑：跳过阶段 1（复用 {_resume_s1}）")
            else:
                # 阶段 1：克隆分布（合成语料 + 真声锚点原样一遍）
                _s1_rows = _synth_rows + _real_rows
                ft1 = do_melo_finetune(
                    corpus_wavs=[w for w, _ in _s1_rows],
                    corpus_texts=[t for _, t in _s1_rows],
                    epochs=epochs, **_ft_common)
                try:
                    shutil.copy2(ft1["g_pth"], _s1_saved)
                except OSError:
                    pass
            # 阶段 2：真声为主收尾（resume、低 lr、少轮、防遗忘混样）。
            # lr / freeze_dp / freeze_emb 覆盖经字典合并传入（_ft_common 已含同名键）。
            # freeze_dp=True（2026-12-12 realvoice 听感修正）：真声切片文本来自
            # ASR 转写、**没有标点**，阶段 2 解冻 dp 时时长预测器被带向
            # 「无停顿、连读快」的朗诵节奏（用户实测语速偏快、基本无停顿）。
            # 冻结 dp/sdp 后节奏锚定在阶段 1 的带标点合成语料上。
            # freeze_emb=True（定版配方）：emb_g 是音色主承载且学习率 ×3，
            # 真声收尾阶段继续更新容易把阶段 1 学到的音色拉漂（文档“音色
            # 漂移”根因）；默认冻结 emb_g，只让 flow/dec 收敛细节。需要旧
            # 行为可传 spec.freeze_emb_stage2=false。
            _s2_rows = _s2_real + _s2_synth
            _s2_epochs = max(12, epochs // 4)
            _s2_freeze_emb = bool(spec.get("freeze_emb_stage2", True))
            _s2_kw = {**_ft_common, "lr": float(spec.get("lr", 1e-4)) * 0.5,
                      "freeze_dp": True, "freeze_emb": _s2_freeze_emb}
            stage("finetune", f"两阶段 · 阶段 2：真声收尾（{_s2_epochs} epochs，"
                              f"lr×0.5，"
                              f"{'冻结 emb_g' if _s2_freeze_emb else '继续训练 emb_g'}）…")
            ft2 = do_melo_finetune(
                corpus_wavs=[w for w, _ in _s2_rows],
                corpus_texts=[t for _, t in _s2_rows],
                resume_g_pth=ft1["g_pth"],
                epochs=_s2_epochs,
                **_s2_kw)
            ft = {**ft2, "losses": ft1["losses"] + ft2["losses"],
                  "samples": int(ft1.get("samples", 0)) + int(ft2.get("samples", 0)),
                  "epochs": int(ft1.get("epochs", 0)) + int(ft2.get("epochs", 0)),
                  "two_stage": True,
                  "stage1_best_epoch": ft1.get("best_epoch"),
                  "stage1_probe_gap": ft1.get("probe_gap"),
                  "stage1_probe_cer": ft1.get("probe_cer")}
            log("info", f"两阶段微调完成：阶段1 best ep{ft1.get('best_epoch')} "
                        f"gap {ft1.get('probe_gap')} CER {ft1.get('probe_cer')}；"
                        f"阶段2 best ep{ft2.get('best_epoch')} "
                        f"gap {ft2.get('probe_gap')} CER {ft2.get('probe_cer')} "
                        f"cos {ft2.get('probe_spk_cos')}")
        else:
            ft = do_melo_finetune(
                corpus_wavs=[w for w, _ in pair_rows],
                corpus_texts=[t for _, t in pair_rows],
                epochs=epochs, **_ft_common)
        speaker_id = int(ft["new_sid"])
        n_speakers = int(ft["n_speakers"])
        stage("export", "从 melo 微调权重导出 ONNX（sherpa 同 schema）…")
        if _melo_bake_ls is None:
            log("info", "melo 导出未设置 bake_length_scale：端侧忽略 "
                        "param.lengthScale，语速将由图内默认值决定；需要锁速请"
                        "在 spec 传 bake_length_scale 或设 MTTS_MELO_BAKE_LENGTH_SCALE")
        exp = melo_export_onnx(
            g_pth=ft["g_pth"], config_path=train["config"],
            out_path=out_onnx, speaker_id=speaker_id,
            sample_rate=model.sample_rate,
            sdp_ratio=_melo_sdp_ratio,
            bake_length_scale=_melo_bake_ls,
        )
        log("info", f"melo 导出：{exp['bytes']/2**20:.1f} MiB，"
                    f"n_speakers={exp['n_speakers']}，sid={speaker_id}，"
                    f"sr={model.sample_rate}，sdp_ratio={exp.get('sdp_ratio')}，"
                    f"bake_length_scale={exp.get('bake_length_scale')}")

        # 交付态 F0 / 底模 F0 分布：在**量化前**的 fp32 上测，避免量化误差
        # 影响音区标定；交付模型随后替换为 int8（手机已验证可加载）。
        vf = VitsModel(out_onnx, provider=spec.get("provider", "auto"))
        gen_f0 = f0_median(vf.synth(frontend(CALIB_SENTENCES[0]), speaker_id,
                                    noise_scale=0.0, noise_scale_w=0.0),
                           vf.sample_rate)
        model_f0s: list[float] = []
        # 2026-12-12 Phase 0：melo 表有 256 行，但只有 speaker_id 指向的 ZH 行
        # 训练过；其余 255 行是未训练行，合成出来是噪声/怪音。旧实现按 12 档
        # 全表采样，实测 model_range=[86.2, 604.1]Hz —— 对任何参考都「覆盖」，
        # in_range 与 calibrate_synth_params 的中位数全被污染。
        # 2026-12-12 P1 复审修正：上一版只采「底模真实行 + 本次新音色行」，
        # 但 model_f0s 的语义是**底模/旧说话人**的 F0 能力范围（见 vendor 分支
        # _export_and_verify 的同源注释）—— 把本次微调行混进来，中位数会被新
        # 音色拉偏，`calibrate_synth_params` 的 `target_f0 > med + 100Hz` 高音档
        # 判定变成循环论证（模型练到哪、范围就到哪）。这里只采底模真实行，
        # gen_f0（本次音色）已单独交给 pitch_report 第二参数。
        _probe_sids = [int(_base_probe_sid(model))]
        for probe_sid in _probe_sids:
            wv = vf.synth(frontend(CALIB_SENTENCES[0]), probe_sid,
                          noise_scale=0.0, noise_scale_w=0.0)
            fv = f0_median(wv, vf.sample_rate)
            if fv > 0:
                model_f0s.append(fv)
        log("info", f"交付态音区采样：sid={_probe_sids}"
                    "（仅底模真实行；新音色 F0 走 gen_f0 口径，不并入底模范围）")
        pitch = pitch_report(target_f0, gen_f0, model_f0s or [gen_f0])

        # 底模侧语速（有声时长口径），与 corpus_syl_rate 同口径
        model_syl_rate = 0.0
        _ms_n, _ms_sec = 0, 0.0
        for _t in CALIB_SENTENCES:
            _n = _zh_syl_count(_t)
            if _n <= 0:
                continue
            _ds = []
            for _ in range(2):
                _w = model.synth(frontend(_t), _base_probe_sid(model),
                                 noise_scale=0.0, noise_scale_w=0.0)
                if _w.size:
                    _ds.append(_voiced_seconds(_w, model.sample_rate))
            if _ds:
                _ms_n += _n
                _ms_sec += float(np.median(_ds))
        if _ms_n > 0 and _ms_sec > 0:
            model_syl_rate = _ms_n / _ms_sec
            log("info", f"底模侧语速：{model_syl_rate:.2f} 音节/s（校准句、有声时长口径）")

        synth_params = calibrate_synth_params(
            target_f0, gen_f0, model_f0s or [gen_f0],
            corpus_seconds=corpus_seconds,
            corpus_syl_rate=corpus_syl_rate,
            model_syl_rate=model_syl_rate,
        )
        log("info", f"交付态采样参数标定：noise_scale={synth_params['noise_scale']} "
                    f"noise_scale_w={synth_params['noise_scale_w']} "
                    f"length_scale={synth_params['length_scale']}（写入 ONNX metadata）")

        # 量化：Conv-only **静态**量化（QOperator → QLinearConv），先落
        # model.int8.onnx；验收仍用 fp32，验收/可懂度通过后再替换成交付 int8。
        # 2026-12-12 真机实证：quantize_dynamic 产出 ConvInteger，手机
        # sherpa-onnx 1.12.10 无该 kernel（导入即 OfflineTts_newFromFile 闪退）；
        # 静态量化产出 QLinearConv，与 12-07 真机验证通过的包同形态。
        # 2026-12-12 Phase 0：默认改为 **fp32**。实测静态量化把干净模型的
        # 噪声底从 −56.6 拖到 −48.3 dBFS（+8.3 dB），而旧默认是 int8、且
        # int8 替换后只做「>0.2s 有波形」烟测 —— 用户听到的沙沙声门禁看不见。
        # 要体积优先必须显式 quantize=true，并会经过下面的 int8 质量门。
        if bool(spec.get("quantize", False)):
            try:
                _calib = list(CALIB_SENTENCES) + list(corpus_texts[:6])
                _q = quantize_melo_onnx_static(
                    out_onnx, model_out / "model.int8.onnx",
                    model_dir=model_out, speaker_id=int(speaker_id),
                    sentences=_calib, config_path=train["config"])
                pending_int8 = model_out / "model.int8.onnx"
                log("info", f"melo 模型静态量化（QLinearConv int8）："
                            f"{_q['src_bytes']/2**20:.1f} → {_q['bytes']/2**20:.1f} MiB"
                            f"（校准 {_q['calib']} 句；验收用 fp32，交付替换 int8）")
            except Exception as e:  # noqa: BLE001 —— 量化失败保留 fp32，不阻断
                log("warn", f"melo 量化不可用（保留 fp32 交付）：{e}")

        score = calibration.z(float(np.dot(W[best_bank_row], target)))
        opt = {"mode": "finetune", "score": round(float(score), 3), "cosine": 0.0,
               "baseline_score": round(float(score), 3), "improvement": 0.0,
               "evaluations": int(ft.get("samples", 0)),
               "calibration": calibration.describe(),
               "pitch": pitch,
               "f0_generated": round(gen_f0, 1),
               "synth_params": synth_params,
               "verdict": ("微调完成，音区已达目标" if pitch["reachable"]
                           else f"微调完成，但音区未达标：{pitch.get('verdict')}"),
               "finetune": {k: v for k, v in ft.items() if k != "losses"},
               "losses": ft.get("losses", [])}
        _l0 = ft["losses"][0] if ft.get("losses") else float("nan")
        _l1 = ft["losses"][-1] if ft.get("losses") else float("nan")
        log("info", f"melo 微调完成：{ft['samples']} 条 / {ft['epochs']} epochs / "
                    f"loss {_l0:.3f} → {_l1:.3f} / best ep{ft.get('best_epoch')}")
    elif mode == "finetune":
        # ── 真正学会目标音色：微调 VITS（而非在底模里挑一个最像的）──
        stage("dataset", "准备微调语料（切段 + 音素化）…")
        from .finetune import build_filelist, finetune as do_finetune, prepare_dataset
        # 音区探针文本：3 句校准句 + 第 1 条语料句（4 句中位数压方差）
        probe_probe_texts = list(CALIB_SENTENCES) + [
            (corpus_texts[0] if corpus_texts else CALIB_SENTENCES[0])]

        # 需要「音频 + 文本」配对；语料没有文本时（如纯参考音频切片）无法微调
        pair_rows = [(w, t) for w, t in pairs if t.strip()]
        if len(pair_rows) < 5:
            if source.kind == "reference":
                hint = (f"真声素材不足：只得到 {len(pair_rows)} 段带文本切片。"
                        "建议提供 5~10 分钟本人朗读；若切片无文本，请先在引擎中心"
                        "下载「语音识别（ASR）」为切片补转写")
            else:
                hint = "请查看上方语料合成日志定位失败句"
            raise RuntimeError(f"微调需要带文本的语料对，当前只有 {len(pair_rows)} 条。{hint}")
        # 这里的每个 pair_rows 条目本身已经是“一句话/一个参考切片 + 完整文本”；
        # 再做 VAD 切段会把子段音频配上整句音素，造成训练标签错位。
        # 因此 TTS/ASR 语料按整条保存，不再二次 VAD 切段。
        ds_info = prepare_dataset([w for w, _ in pair_rows], work_dir / "dataset",
                                  base_dir, model_sr=model.sample_rate, vad=False,
                                  frontend=frontend)
        # 文本 → 音素 id。
        # ⚠️ prepare_dataset 会把音频**重命名**（dataset/wavs/clip0000_00.wav），
        # 必须用它返回的 mapping 对齐音频路径 —— 此前直接拼「原始文件名」，
        # filelist 引用了一批从未存在的 dataset/wavs/index-*.wav，
        # 微调一读就报 LibsndfileError（2026-11-07 用户实测 index-0006.wav）。
        # vad=False：每个条目已经是“整句音频 + 整句文本”，不能再切段。
        # ── 真声加权（N3；2026-12-12 P1-2 规格：按时长配比，不设 ×10）──
        # 用户参考音频是流水线里唯一的真声锚点，但占比极小（十几秒切片 vs
        # 30~100 条仿音），等权混训时音色方向会被仿音淹没。默认目标占比 0.7；
        # 重复次数按真声实际秒数 / 合成时长动态算，日志只打印实际占比。
        _ref_rows = [(w, t) for w, t in pair_rows
                     if Path(w).parent.name == "reference"]
        _syn_rows = [(w, t) for w, t in pair_rows
                     if Path(w).parent.name != "reference"]
        _n_ref, _n_syn = len(_ref_rows), len(_syn_rows)
        if _n_ref and _n_syn:
            _ratio = min(max(float(spec.get("real_ratio") or 0.7), 0.1), 0.9)
            _real_sec = sum(decoded[w].size / 16000 for w, _ in _ref_rows
                            if w in decoded)
            _synth_sec = sum(decoded[w].size / 16000 for w, _ in _syn_rows
                             if w in decoded)
            ref_repeat = _real_repeat_count(
                _syn_rows, _ref_rows, _ratio,
                real_seconds=_real_sec, synth_seconds=_synth_sec)
            if _real_sec > 0 and _synth_sec > 0:
                _actual = (ref_repeat * _real_sec
                           / max(1e-9, ref_repeat * _real_sec + _synth_sec))
            else:
                _actual = (_n_ref * ref_repeat
                           / max(1, _n_ref * ref_repeat + _n_syn))
            log("info", f"真声加权：{_n_ref} 条 ×{ref_repeat}，实际占比 "
                        f"{_actual:.0%}（真声 {_real_sec:.1f}s / 合成 "
                        f"{_synth_sec:.1f}s）")
            if _real_sec < 30.0:
                log("warn", f"真声过短（{_real_sec:.1f}s < 30s）：重复倍率已收敛到 "
                            f"≤{ref_repeat}（短素材重复不增加内容多样性，"
                            "过量重复只会过拟合）；建议补足 5~10 分钟本人朗读")
            elif ref_repeat > 10:
                log("warn", f"真声重复 {ref_repeat} 次才达到配比：建议补足 "
                            "5~10 分钟本人朗读")
        else:
            ref_repeat = 1
        rows = []
        skipped_corpus = 0
        for w, t in pair_rows:
            segs = ds_info["mapping"].get(str(w)) or []
            if not segs:
                skipped_corpus += 1
                log("warn", f"语料 {Path(w).name} 没有可用切段（解码失败或过短），已跳过")
                continue
            # ASR 常把数字/英文原样输出，而底模 lexicon 只有汉字音素。
            # 静默丢弃这些字符会让「音频内容」与「音素序列」错位，
            # 比少几条语料更伤音色/韵律，因此整条跳过。
            oov = frontend.oov_chars(t)
            if oov:
                skipped_corpus += 1
                log("warn", f"语料「{t[:18]}…」含底模词表外字符 "
                            f"{''.join(sorted(oov))[:12]}，已跳过（避免音素/音频错配）")
                continue
            ids = frontend(t)
            if len(ids) > 4:
                _rep = ref_repeat if Path(w).parent.name == "reference" else 1
                for seg_path in segs:
                    for _ in range(_rep):
                        rows.append((seg_path, " ".join(map(str, ids)), t))
        if len(rows) < 5:
            raise RuntimeError(
                f"微调数据不足：只有 {len(rows)} 条有效「音频+文本」对"
                f"（{skipped_corpus} 条语料被跳过、切段丢弃 {ds_info['dropped']} 段）。"
                "请查看上方语料合成日志定位失败句。"
            )
        # ⚠️ 训练条件必须对准 new_sid（= model.n_speakers，本次微调新增的说话人
        # 槽位）。此前写死 sid=0：所有 batch 的说话人条件都落在 emb_g 第 0 行，
        # 新说话人那行整场训练拿不到一个梯度 —— 语料音色被学进"sid=0 方向"，
        # 而探针 / 导出 / 交付包全部用 new_sid，等于一直在验收一个没训练过的
        # 槽位。这是"转译音色不像试听、音区怎么自动续训都差一截"的根因
        # （2026-11-08 修复；filelist 的 sid 会被 finetune 的 Dataset 原样读用）。
        filelist = build_filelist(rows, work_dir / "train.list", sid=model.n_speakers)
        log("info", f"微调数据：{len(rows)} 条（{len(pair_rows) - skipped_corpus} 条语料切出 "
                    f"{ds_info['kept']} 段 / 丢弃 {ds_info['dropped']} 段）；"
                    f"音色语料中位基频 {ds_info['f0_median']:.1f}Hz")

        g_pth = _train_weight(base_dir)
        if g_pth is None:
            raise RuntimeError(
                f"底模目录 {base_dir} 里没有训练权重（G_*.pth，AISHELL3 为 "
                "G_AISHELL.pth），无法微调"
            )
        # ── 训练预算自适应（B 修复，2026-11-16；2026-11-21 放开档位限制）──
        # 此前 epochs 默认写死 12，而项目自己的实测记录（sources.py 语料注释、
        # 11-11 报告）表明：高音女声（target_f0 高于底模范围）需要 ≥100 句语料
        # + 30~50 epochs 才能音区达标；12 轮只够"初步成形"。
        # 按两个实测指标自适应：
        # 1. 音区难度 = target_f0 超出底模 F0 分布的程度（半音）；
        # 2. 语料量 = 实际入训秒数。
        # 2026-11-21（P1-A）：旧条件 `not _explicit_epochs or epochs < 12` 会让
        # 显式传 12 的调用方（CLI 默认值、UI 标准档）**永远吃不到**音区难度
        # 加成，只有极速档（3 轮）会被上调 —— 档位语义反转（fast 实际训练量
        # 反超 standard）。现在**始终计算** `_auto`，只在 `_auto > epochs` 时
        # 上调（不下调）：显式轮数被尊重为下限，不足时上调并告警说明。
        # `epochs=0/None` 视为「未指定」（交给自适应），CLI 默认已改为 0。
        corpus_seconds = sum(c.size / 16000 for c in clips)
        _explicit_epochs = spec.get("epochs") is not None and int(spec.get("epochs") or 0) > 0
        epochs = int(spec.get("epochs") or 0) or 12  # 未指定时的原始基线
        # 音区难度：底模 F0 分布中位数优先用声纹库自带的逐 sid F0（全量，
        # build_bank v2）；旧缓存无该字段时退回 24 档抽样（旧行为）
        if bank_f0s.size >= model.n_speakers:
            _bank_f0_list = [f for f in bank_f0s[: model.n_speakers] if f > 0]
        else:
            _bank_f0_list = []
            for sid in range(0, model.n_speakers, max(1, model.n_speakers // 24)):
                f = f0_median(model.synth(frontend(CALIB_SENTENCES[0]), sid,
                                          noise_scale=0.0, noise_scale_w=0.0),
                              model.sample_rate)
                if f > 0:
                    _bank_f0_list.append(f)
        _med = float(np.median(_bank_f0_list)) if _bank_f0_list else 0.0
        _diff = abs(semitones(target_f0, _med)) if (target_f0 > 0 and _med > 0) else 0.0
        # 语料量：项目实测 100 句 ≈ 400s 需要 30~50 轮；每 120s 一档。
        # 系数 2026-11-22 从 6 上调到 12（261s → 36 轮）：wr 实测 24 轮
        # （旧公式）的谱形误差仍有 4.6 dB（500-800Hz +6dB，听感"换了个人"），
        # 36 轮才落到文档经验的 30~50 轮带内；训练时长约 10s/轮，可承受。
        _by_corpus = 12 + min(48, int(corpus_seconds // 120) * 12)
        # 音区难度：每超 1 个半音 +4 轮（5.2 半音 → +20）
        _by_pitch = 12 + int(_diff * 4)
        _auto = min(max(_by_corpus, _by_pitch), 50)
        if _auto > epochs:
            log("warn" if _explicit_epochs else "info",
                f"训练预算自适应：{epochs} → {_auto} 轮"
                f"（语料 {corpus_seconds:.0f}s → {_by_corpus} 档；"
                f"音区难度 {_diff:.1f} 半音 → {_by_pitch} 档；上限 50）"
                + ("；调用方显式轮数低于实测所需，已上调（可在构建参数中直接指定更高轮数）"
                   if _explicit_epochs else ""))
            epochs = _auto
        if corpus_seconds < 180.0:
            log("warn", f"语料仅 {corpus_seconds:.0f}s（<3 分钟），当前 {epochs} 轮；"
                        "3 分钟以下只能做到「有点像」；5~10 分钟真声 + 100 句才是"
                        "「很像」的最低配置，音区不达标时训练会自动延长")
        elif epochs < 30 and target_f0 > 0:
            log("warn", f"当前 {epochs} 轮对音区对齐偏低（实测 30~50 轮才稳）；"
                        "音区不达标时训练会自动延长，但建议用更高转译档位")
        stage("finetune", f"微调 VITS（{epochs} epochs）…")
        ft = do_finetune(
            base_dir=base_dir,
            g_pth=g_pth,
            vendor_dir=Path(spec.get("vendor_dir") or (Path(__file__).resolve().parent.parent / "vendor" / "vits_chinese")),
            filelist=filelist,
            out_dir=work_dir / "finetuned",
            new_sid=model.n_speakers,
            epochs=epochs,
            batch_size=int(spec.get("batch_size", 4)),
            # 默认 1e-4（DEFAULT_FINETUNE_LR）：2e-4 是从零训练的量级，对少样本
            # 微调偏大；显式传 lr 仍以调用方为准。
            lr=float(spec.get("lr", DEFAULT_FINETUNE_LR)),
            device=spec.get("device", "auto"),
            # 判别器（对抗 + 特征匹配）：缺它时解码器电平/细节不稳定（实测帧能量
            # 变异系数 1.69 → 开启后 0.99，底模 0.89），默认开启。
            use_gan=bool(spec.get("use_gan", True)),
            # 热启动 + 音区探针：新说话人嵌入以声纹最接近的底模说话人为起点，
            # 训练中真实合成量 F0 对齐参考（达标提前收敛，不足自动延长）。
            # 探针两句取中位 gap：单句探针方差大（同配置重跑 1.49~3.75 半音）。
            init_from_sid=best_sid,
            target_f0=target_f0,
            # 探针 4 句取中位数：单句探针方差 1.49~3.75 半音（项目自证），
            # 2 句仍不够稳；CALIB_SENTENCES 全部 3 句 + 1 条语料句。
            probe_ids=[frontend(t) for t in probe_probe_texts],
            # 契约校验：底模 ONNX 的采样率/说话人数/add_blank 必须与
            # config.json + G_AISHELL.pth 完全一致，否则拒绝训练。
            expected_n_speakers=model.n_speakers,
            expected_sample_rate=model.sample_rate,
            expected_add_blank=model.add_blank,
            # 训练中可懂度探针（见 finetune.py）：连续无改善的"发音糊化"模型
            # 在场内就提前终止，不再等到交付态回验（历史上两次坏模型各浪费
            # 数十分钟训练）。文本与交付态回验同源（DELIVERY_TEXTS）。
            intel_probe_ids=[frontend(t) for t in DELIVERY_TEXTS[:2]],
            intel_refs=[_norm_zh(t) for t in DELIVERY_TEXTS[:2]],
            asr_data_dir=spec.get("data_dir"),
        )
        # ── 交付态闭环：导出 → 复验音区 → 不达标自动续训（≤2 次）──
        # 训练内探针（torch 域）与交付态（ONNX）存在系统性偏差：前者曾报
        # 1.03 半音达标，交付态复验仍差 4.4 —— 成败只能以**交付态**为准，
        # 所以闭环的判定与续训都挂在导出后的真实模型上。
        from .finetune import export_full_onnx
        vendor_dir = Path(spec.get("vendor_dir") or (Path(__file__).resolve().parent.parent / "vendor" / "vits_chinese"))

        def _export_and_verify(g_pth: str, sid: int, total: int):
            # speaker_id 必须同时传给导出器：它决定 ONNX metadata
            # `mtts_speaker_id`，组包器据此写 config.yaml 的 speakerId。
            exp = export_full_onnx(
                g_pth=g_pth, base_dir=base_dir, vendor_dir=vendor_dir,
                out_onnx=out_onnx, n_speakers=total, speaker_id=sid,
            )
            log("info", f"完整导出：{exp['bytes']/2**20:.1f} MiB，"
                        f"n_speakers={exp['meta']['n_speakers']}，"
                        f"sid={exp['meta']['mtts_speaker_id']}，"
                        f"sr={exp['meta']['sample_rate']}")
            vf = VitsModel(out_onnx, provider=spec.get("provider", "auto"))
            w = vf.synth(frontend(CALIB_SENTENCES[0]), sid, noise_scale=0.0, noise_scale_w=0.0)
            gen_f0 = f0_median(w, vf.sample_rate)
            model_f0s = []
            _step = max(1, vf.n_speakers // 12)
            for probe_sid in range(0, vf.n_speakers, _step):
                wv = vf.synth(frontend(CALIB_SENTENCES[0]), probe_sid,
                              noise_scale=0.0, noise_scale_w=0.0)
                fv = f0_median(wv, vf.sample_rate)
                if fv > 0:
                    model_f0s.append(fv)
            # ⚠️ 不把 gen_f0（新说话人自身）并入 model_f0s（2026-11-21 复核轮
            # 修正，撤销首版“底模范围语义应含它”的注释）：该集合语义是底模/
            # 旧说话人的 F0 能力范围，供 pitch_report 的 in_range 判定与
            # calibrate_synth_params 的中位数（ns=0.8 的 +100Hz 门）使用。
            # 混入本次合成结果会让 in_range 变成循环论证（模型产出什么范围就
            # 含什么）、中位数被新说话人拉偏。gen_f0 已单独作为 pitch_report
            # 的第二参数传入；各裁定分支实测不受影响（不可达时 target 必在
            # 范围外，两种口径同判）。
            return exp, gen_f0, model_f0s

        speaker_id = ft["new_sid"]
        n_speakers = ft["n_speakers"]
        stage("export", "从微调权重完整导出 ONNX（dec/dp/flow 全在内）…")
        exp, gen_f0, model_f0s = _export_and_verify(ft["g_pth"], speaker_id, n_speakers)
        score = calibration.z(float(np.dot(W[best_bank_row], target)))
        pitch = pitch_report(target_f0, gen_f0, model_f0s or [gen_f0])
        # 交付态不达标：从上轮权重续训再复验（最多 2 次额外尝试，每次
        # max(20, epochs) 轮 —— 首轮已按音色自适应，续训取首轮与 20 的较大值，
        # 不再写死 12：高音目标的续训 12 轮往往只前进不到半个半音）
        _extra = 0
        while (not pitch["reachable"] and target_f0 > 0 and _extra < 2):
            _extra += 1
            _more = max(20, epochs)
            _gap_abs = abs(float(pitch["gap_semitones"]))
            log("warn", f"交付态复验音区差 {_gap_abs:.1f} 半音"
                        f"（参考音区在底模范围内，属训练不足）："
                        f"自动续训第 {_extra} 次（+{_more} 轮）…")
            progress(min(99, int(_gap_abs * 10)), 100,
                     f"音区未对齐，自动续训（第 {_extra} 次，+{_more} 轮）…")
            ft2 = do_finetune(
                base_dir=base_dir, g_pth=g_pth, vendor_dir=vendor_dir,
                filelist=filelist, out_dir=work_dir / "finetuned",
                new_sid=model.n_speakers, epochs=_more,
                batch_size=int(spec.get("batch_size", 4)),
                lr=float(spec.get("lr", DEFAULT_FINETUNE_LR)), device=spec.get("device", "auto"),
                use_gan=bool(spec.get("use_gan", True)),
                init_from_sid=best_sid, target_f0=target_f0,
                resume_g_pth=ft["g_pth"],
                # 与首轮/交付态复验同源：同一批校准文本、同样的确定性采样
                # 探针 4 句取中位数：单句探针方差 1.49~3.75 半音（项目自证），
            # 2 句仍不够稳；CALIB_SENTENCES 全部 3 句 + 1 条语料句。
            probe_ids=[frontend(t) for t in probe_probe_texts],
                # 续训权重是上一轮产物：emb_g 已是扩展后的行数，不再拿底模
                # metadata 的 n_speakers 做相等校验（否则每次续训都误报）。
                expected_n_speakers=None,
                expected_sample_rate=model.sample_rate,
                expected_add_blank=model.add_blank,
                # 续训同样携带可懂度探针：延训段是"学废模型"高发区，
                # 无改善即提前终止（与首轮同一组探针文本，口径一致）
                intel_probe_ids=[frontend(t) for t in DELIVERY_TEXTS[:2]],
                intel_refs=[_norm_zh(t) for t in DELIVERY_TEXTS[:2]],
                asr_data_dir=spec.get("data_dir"),
            )
            ft = {**ft2, "losses": ft.get("losses", []) + ft2.get("losses", [])}
            exp, gen_f0, model_f0s = _export_and_verify(
                ft["g_pth"], int(ft["new_sid"]), int(ft["n_speakers"]))
            pitch = pitch_report(target_f0, gen_f0, model_f0s or [gen_f0])
        # ── 交付态采样参数标定（C 修复，2026-11-16）──
        # 按本音色的实测指标（目标 F0 / 交付态合成 F0 / 底模 F0 分布 / 语料时长）
        # 标定 noise_scale / noise_scale_w / length_scale；metadata 统一在
        # 各模式分支之后写入（见下方 `_patch_synth_meta`）。
        synth_params = calibrate_synth_params(
            target_f0, gen_f0, model_f0s or [gen_f0],
            corpus_seconds=sum(c.size / 16000 for c in clips),
        )
        log("info", f"交付态采样参数标定：noise_scale={synth_params['noise_scale']} "
                    f"noise_scale_w={synth_params['noise_scale_w']} "
                    f"length_scale={synth_params['length_scale']}（写入 ONNX metadata，"
                    "组包时同步进 config.yaml param）")
        opt = {"mode": "finetune", "score": round(score, 3), "cosine": 0.0,
               "baseline_score": round(score, 3), "improvement": 0.0,
               "evaluations": int(ft.get("samples", 0)),
               "calibration": calibration.describe(),
               "pitch": pitch,
               "f0_generated": round(gen_f0, 1),
               "synth_params": synth_params,
               "verdict": ("微调完成，音区已达目标" if pitch["reachable"]
                           else f"微调完成（含 {_extra} 次自动续训），但音区未达标："
                                f"{pitch.get('verdict') or '未测出参考/合成音区'}"),
               "finetune": {k: v for k, v in ft.items() if k != "losses"},
               "losses": ft.get("losses", [])}
        log("info", f"微调完成：{ft['samples']} 条样本 / {ft['epochs']} epochs / "
                    f"loss {ft['losses'][0]:.3f} → {ft['losses'][-1]:.3f}")
    elif mode == "match":
        stage("bake", f"采用底模音色 sid={best_sid}（检索模式，不改模型）…")
        shutil.copy2(base_onnx, out_onnx)
        speaker_id = best_sid
        n_speakers = model.n_speakers
        score = float(sims[best_bank_row])
        # 底模 F0 范围：优先用声纹库逐 sid F0（全量），旧缓存退回 12 档抽样
        if bank_f0s.size >= model.n_speakers:
            mf0s = [float(f) for f in bank_f0s[: model.n_speakers] if f > 0]
        else:
            mf0s = []
            for sid in range(0, model.n_speakers, max(1, model.n_speakers // 12)):
                w = model.synth(frontend(CALIB_SENTENCES[0]), sid, noise_scale=0.0, noise_scale_w=0.0)
                fv = f0_median(w, model.sample_rate)
                if fv > 0:
                    mf0s.append(fv)
        mf0 = f0_median(model.synth(frontend(CALIB_SENTENCES[0]), best_sid,
                                    noise_scale=0.0, noise_scale_w=0.0), model.sample_rate)
        opt = {"mode": "match",
               "score": round(calibration.z(score), 3),
               "cosine": round(score, 4),
               "baseline_score": round(calibration.z(score), 3),
               "percentile_vs_random_pair": round(calibration.percentile_of(score), 1),
               "calibration": calibration.describe(),
               "pitch": pitch_report(target_f0, mf0, mf0s),
               "f0_generated": round(mf0, 1),
               "improvement": 0.0, "evaluations": 0,
               "verdict": "检索模式：" + ("音区匹配" if pitch_report(target_f0, mf0, mf0s)["reachable"]
                                        else "音区超出底模能力"),
               "top_sids": [int(bank_sids[x]) for x in np.argsort(-sims)[:10]],
               "top_cosines": [round(float(sims[x]), 4) for x in np.argsort(-sims)[:10]]}
        # match 模式同样标定：底模音色也有自己的 F0 落点（检索选出的 sid），
        # 手机端参数同样不该吃底模通用缺省。
        synth_params = calibrate_synth_params(
            target_f0, mf0, mf0s,
            corpus_seconds=sum(c.size / 16000 for c in clips),
            corpus_syl_rate=corpus_syl_rate,
            model_syl_rate=model_syl_rate,
        )
        log("info", f"交付态采样参数标定：noise_scale={synth_params['noise_scale']} "
                    f"noise_scale_w={synth_params['noise_scale_w']} "
                    f"length_scale={synth_params['length_scale']}（写入 ONNX metadata，"
                    "组包时同步进 config.yaml param）")
        opt["synth_params"] = synth_params
    else:
        # ── 交付采样参数标定前移（2026-11-27）：ls 恒 1.0 后标定不再依赖优化
        # 结果的 gen_f0（旧版把 ns=0.8 高音档放在优化后算，但重排需要交付参数
        # —— 前移后 optimize 的交付口径重排能用上真正的交付参数）；底模 F0
        # 分布用声纹库全量索引（旧抽样退回）。
        if bank_f0s.size >= model.n_speakers:
            _adapt_f0s = [float(f) for f in bank_f0s[: model.n_speakers] if f > 0]
        else:
            _adapt_f0s = []
            for sid in range(0, model.n_speakers, max(1, model.n_speakers // 12)):
                _adapt_f0s.append(f0_median(
                    model.synth(frontend(CALIB_SENTENCES[0]), sid,
                                noise_scale=0.0, noise_scale_w=0.0),
                    model.sample_rate))
            _adapt_f0s = [f for f in _adapt_f0s if f > 0]
        # ── 底模侧语速（2026-11-27 第四轮）：与目标侧同口径（同句、同音节计数、
        # 同“含静音”时长），ns=0 确定性合成 2 抽签中位 —— 语速不像 F0 会随 ns
        # 漂移，实测各档位时长差 <3%（A/B 数据），ns=0 即可。样本句用校准句
        #（与候选/验收同文本族），不用语料句 —— 语料句与常用句的文本结构不同
        # 会引入系统性偏差。
        model_syl_rate = 0.0
        _ms_n, _ms_sec = 0, 0.0
        for _t in CALIB_SENTENCES:
            _n = _zh_syl_count(_t)
            if _n <= 0:
                continue
            _ds = []
            for _ in range(2):
                _w = model.synth(frontend(_t), _base_probe_sid(model),
                                 noise_scale=0.0, noise_scale_w=0.0)
                if _w.size:
                    _ds.append(_voiced_seconds(_w, model.sample_rate))
            if _ds:
                _ms_n += _n
                _ms_sec += float(np.median(_ds))
        if _ms_n > 0 and _ms_sec > 0:
            model_syl_rate = _ms_n / _ms_sec
            log("info", f"底模侧语速：{model_syl_rate:.2f} 音节/s（校准句、有声时长口径）")
        synth_params = calibrate_synth_params(
            target_f0, 0.0, _adapt_f0s,
            corpus_seconds=sum(c.size / 16000 for c in clips),
            corpus_syl_rate=corpus_syl_rate,
            model_syl_rate=model_syl_rate,
        )
        log("info", f"交付态采样参数标定：noise_scale={synth_params['noise_scale']} "
                    f"noise_scale_w={synth_params['noise_scale_w']} "
                    f"length_scale={synth_params['length_scale']}（写入 ONNX metadata，"
                    "组包时同步进 config.yaml param；交付口径重排用同一组参数）")
        stage("optimize", "求解专属说话人向量（每一轮都真实合成并比对声纹）…")
        opt = optimize_speaker(
            model, frontend, encoder, W, target,
            top_k=int(spec.get("top_k", 8)),
            iterations=int(spec.get("iterations", 140)),
            seed=int(spec.get("seed", 20261106)),
            target_f0=target_f0,
            calibration=calibration,
            bank_f0s=bank_f0s if bank_f0s.size >= len(W) else None,
            target_ltas=target_ltas,
            delivery_params=synth_params,
            asr_data_dir=spec.get("data_dir"),
            bank_sids=bank_sids,
        )
        stage("bake", "把新音色烘焙进 ONNX…")
        model.bake(opt["row"], out_onnx,
                   extra_meta={"comment": f"mtts-adapt-{voice_code}"})
        speaker_id = model.table.shape[0]
        n_speakers = speaker_id + 1
        score = opt["score"]
        log("info", f"适配完成：z {opt['baseline_score']:.2f} → {opt['score']:.2f}"
                    f"（余弦 {opt['baseline_cosine']:.4f} → {opt['cosine']:.4f}，"
                    f"{opt['evaluations']} 次实测合成；胜出候选 {opt.get('best_from')}）")
        if opt.get("rerank"):
            _rr = opt["rerank"][0]
            log("info", f"交付口径重排冠军：{_rr.get('candidate')}"
                        f"（score={_rr.get('score')}，z={_rr.get('z')}，"
                        f"ΔF0={_rr.get('gap_st')}st，LTAS={_rr.get('ltas_db')}dB）")
        log("info" if opt["verdict"] == "匹配良好" else "warn",
            f"裁定：{opt['verdict']}；音区 {opt['pitch']['verdict']}"
            f"（参考 {opt['pitch']['reference_f0']}Hz / 生成 {opt['pitch']['model_best_f0']}Hz）")
        # 标定已在 optimize 前完成（见上方前移注释）
        opt["synth_params"] = synth_params

    # ── 把标定参数统一写进交付态 ONNX metadata（三种模式共用）──
    # 权重不变、只改 metadata：比整体重导 ONNX 快得多。键名与
    # finetune.build_export_metadata 的产出一致，组包器按同一组键解析。
    # 2026-12-12 Phase 0：int8 产物也必须写。旧实现只写 fp32，随后 int8
    # 覆盖 fp32 —— 手机读不到 mtts_* 就回退 0.667/0.8/1.0，与本地 preview
    # 的标定值（如 ls=1.2）不一致。
    _sp = (opt or {}).get("synth_params") or {}
    if _sp:
        _patch_synth_meta(out_onnx, _sp)
        if pending_int8 is not None and pending_int8.is_file():
            _patch_synth_meta(pending_int8, _sp)
            log("info", "标定参数已写入 fp32 与 int8 两份交付模型 metadata")

    stage("verify", "用交付态模型独立复验…")
    # 第四轮（2026-11-27）：复验改用交付参数抽签（与 preview/手机同口径）。
    # 旧版 ns=0 确定性采样验收，实测与交付音频 F0 差 3.4 半音 ——
    # 验收报告与用户耳朵看到的是两个不同的分布。
    ver = verify_model(out_onnx, frontend, encoder, target, speaker_id, model.sample_rate,
                       calibration=calibration, target_f0=target_f0,
                       synth_params=(dict(_sp) if _sp else None),
                       provider=spec.get("provider", "auto"))
    if not ver["loadable"] or float(ver.get("rms") or 0.0) <= 1e-6:
        raise RuntimeError("交付态模型无法合成有效语音（静音/空波形），构建失败")
    final = VitsModel(out_onnx, provider=spec.get("provider", "auto"))
    # 交付态必须与训练时的音色参数一致：说话人表行数、导出时记录的 sid。
    # 这两项任何一项错，手机就会播放别的底模音色 —— 本地试听却完全正常。
    if mode == "finetune":
        if int(final.n_speakers) != int(n_speakers):
            raise RuntimeError(
                f"交付态 n_speakers={final.n_speakers} 与训练结果 {n_speakers} 不一致"
            )
        meta_sid = final.meta.get("mtts_speaker_id")
        if str(meta_sid) != str(int(speaker_id)):
            raise RuntimeError(
                f"交付态 mtts_speaker_id={meta_sid} 与训练 sid={speaker_id} 不一致；"
                "组包后手机端会播放错误的说话人"
            )
    # 交付态电平/高频基准：取**锚点**语料的实测值（真声锚点优先，P1-C）。
    # 高频基准必须先重采样到模型采样率再算 —— 16k 语料天然多出 4kHz 以上
    # 能量，直接比会误报"发闷"。
    ref_rms = (float(np.sqrt(np.mean(np.square(np.concatenate(anchor_clips)))))
               if anchor_clips else 0.0)
    _ref_hfs = []
    for c in anchor_clips:
        try:
            _ref_hfs.append(_hf_energy_ratio(
                resample(c, 16000, final.sample_rate), final.sample_rate))
        except Exception:  # noqa: BLE001
            continue
    ref_hf = float(np.median(_ref_hfs)) if _ref_hfs else 0.0
    # 交付态采样参数唯一来源：标定结果（P0-1）。探针 / 可懂度回验 / 试听与
    # 手机端 config.yaml 全部读同一组值 —— 判定口径 = 试听口径 = 手机口径。
    delivery_params = dict(_sp) if _sp else {"noise_scale": 0.667,
                                             "noise_scale_w": 0.8,
                                             "length_scale": 1.0}
    # ── 谱形桥接（Phase 1.5，2026-12-11）────────────────────────────
    # 40 维 CMN 倒谱在 0.97~0.99 饱和，实测「谱形更近的微调模型余弦反而
    # 更低」（8 句/2 轮：LTAS 3.77→2.89 dB、band corr 0.714→0.862，但
    # cos 0.9835→0.9767）。只用余弦会把真正更像的模型判死。
    # 这里用同一校准句在**交付参数**下测「模型 / 底模」的 1/3 倍频程 LTAS
    # 距目标，模型比底模近 ≥0.6 dB 且 F0 差 ≤1.5 半音时记 spectral_ok。
    # 2026-12-12 Phase 0：**仅作诊断**，不再参与放行（旧实现一票通过，
    # 实测 cos 0.9455 < 底模 0.9560 仍导出）。放行改由 quality_ok 四联门禁。
    spectral_ok = False
    ltas_db = None
    base_ltas_db = None
    # 只对 finetune 生效：adapt/match 的“谱形更近”不代表学会了目标音色
    # （单音色底模上它仍是底模本人），不能拿谱形桥接给 adapt 放行。
    if target_ltas is not None and mode == "finetune":
        try:
            from .metrics import ltas_distance as _ltas_distance
            _probe_ids = frontend(CALIB_SENTENCES[0])
            _dp = delivery_params

            def _ltas_med(mdl, sid: int) -> float | None:
                """2 抽签中位：交付参数是随机采样，单次 LTAS 有 ±0.5 dB 抖动，
                单抽会把「谱形改善 0.6 dB」判成噪声（2026-12-11 实测）。"""
                vals: list[float] = []
                for _ in range(2):
                    try:
                        _w = mdl.synth(_probe_ids, sid,
                                       noise_scale=float(_dp["noise_scale"]),
                                       noise_scale_w=float(_dp["noise_scale_w"]),
                                       length_scale=float(_dp["length_scale"]))
                        _d = _ltas_distance(ltas_bands(_w, mdl.sample_rate), target_ltas)
                        if np.isfinite(_d):
                            vals.append(float(_d))
                    except Exception:  # noqa: BLE001 —— 单抽失败不计入
                        continue
                return float(np.median(vals)) if vals else None

            ltas_db = _ltas_med(final, int(speaker_id))
            base_ltas_db = _ltas_med(model, _base_probe_sid(model))
            _f0_gap = (abs(semitones(float(ver.get("f0") or 0.0), target_f0))
                       if target_f0 > 0 and float(ver.get("f0") or 0.0) > 0 else 999.0)
            if (ltas_db is not None and base_ltas_db is not None
                    and np.isfinite(ltas_db) and np.isfinite(base_ltas_db)):
                log("info", f"谱形对比（校准句×2、交付参数）：模型 LTAS {ltas_db:.2f} dB "
                            f"/ 底模 {base_ltas_db:.2f} dB（越小越像）")
                # 阈值 0.6 dB：2 抽中位后残留抖动约 ±0.2 dB，留 3σ 余量
                spectral_ok = bool(ltas_db <= base_ltas_db - 0.6 and _f0_gap <= 1.5)
                if spectral_ok:
                    log("info", "谱形桥接：模型比底模更接近参考且音区达标"
                                "（Phase 0 起仅作诊断，不再单独放行——"
                                "必须同时满足相似度与绝对 LTAS 门槛）")
        except Exception as e:  # noqa: BLE001 —— 桥接测量失败不影响余弦判定
            log("warn", f"谱形桥接测量失败（不影响余弦判定）：{e}")
    # 电平标尺本底（2026-11-22 底座适配）：**免训练路线（adapt/match）**的交付
    # 模型保持底座本底电平，不会向语料/参考电平靠拢 —— 用底模同文本本底 RMS
    # 当「模型损坏」标尺（与可懂度回验的底模本底校准同思路）。finetune 路线
    # 的训练数据被响度归一到语料电平，仍用参考口径（base_rms 不传）。
    base_rms = 0.0
    if mode != "finetune":
        _base_rms_vals: list[float] = []
        for _t in DELIVERY_TEXTS:
            try:
                _w = model.synth(frontend(_t), _base_probe_sid(model),
                                 noise_scale=float(delivery_params["noise_scale"]),
                                 noise_scale_w=float(delivery_params["noise_scale_w"]),
                                 length_scale=float(delivery_params["length_scale"]))
                if _w.size:
                    _base_rms_vals.append(float(np.sqrt(np.mean(np.square(_w)))))
            except Exception as e:  # noqa: BLE001 —— 本底测量失败退回参考口径，不阻断
                log("warn", f"底模本底电平测量失败（{e}），电平标尺回退参考口径")
                break
        base_rms = float(np.median(_base_rms_vals)) if _base_rms_vals else 0.0
        if base_rms > 0:
            log("info", f"底模本底电平（{len(_base_rms_vals)} 句中位）：{base_rms:.3f}"
                        f"（参考/语料电平 {ref_rms:.3f}）")
    delivery = _delivery_probe(final, frontend, int(speaker_id), ref_rms=ref_rms,
                               synth_params=delivery_params, ref_hf_ratio=ref_hf,
                               base_rms=base_rms)
    if not delivery["ok"]:
        raise RuntimeError(
            "交付态多内容/多语速验证未通过（模型可能已损坏）："
            + "；".join(delivery["problems"][:4])
        )
    log("info", f"交付态回归：{sum(1 for c in delivery['checks'] if c['ok'])}/"
                f"{len(delivery['checks'])} 项通过"
                f"（{len(DELIVERY_TEXTS)} 句 × 3 种语速，交付参数 "
                f"ns={delivery_params['noise_scale']} / nsw={delivery_params['noise_scale_w']} / "
                f"ls={delivery_params['length_scale']}）")
    # ── 可懂度回验（N13）：拦"音区对上了但发音糊掉"的坏模型 ──
    # P1 复审降级（uuu 实测 15 分钟训练被一句 CER 0.89 整场报废）：
    # 回验失败不再直接 raise —— 产物与 preview 保留，失败进入统一质量
    # 门禁（quality_ok=false → UI 拒打包），verdict/错误诊断里说明原因。
    # 用户可以先听 work_dir 下的 preview 判断「是否真的不可用」，再决定
    # 重试/换素材；训练成果不再被单句判定直接丢弃。
    intel = _intelligibility_probe(final, frontend, int(speaker_id), spec.get("data_dir"),
                                   synth_params=delivery_params, baseline_model=model)
    intel_ok = bool(intel.get("ok", True))
    if not intel_ok:
        _intel_why = "；".join(intel.get("problems", [])[:2]) or "转写比对失败"
        log("warn", f"交付态可懂度回验未通过：{_intel_why} —— 已进入质量门禁"
                    "（产物保留，组包将被拦截）；建议先听 preview：能听清可重试"
                    "本构建（抽签有随机性），听不清请改善素材（纯真声模式建议"
                    "改「真声优先」补齐语料）")
    if intel.get("checks"):
        log("info", f"可懂度回验：{len(intel['checks'])} 句合成音频经 ASR 还原比对通过"
                    + (f"（底模本底 CER {intel['baseline_cer']}，阻断线 {intel['block_cer']}）"
                       if "baseline_cer" in intel else ""))
    # ── 交付态噪声底（fp32）：Phase 0 质量门与 int8 回退的基准 ──
    # 旧实现全文没有噪声底测量，int8 的 8 dB 恶化在日志里完全不可见。
    noise_fp32 = _noise_floor_probe(final, frontend, int(speaker_id))
    log("info", f"交付态噪声底（fp32，ns=0，2 句中位）：{noise_fp32:.1f} dBFS")
    noise_delivered = noise_fp32
    delivered_quantized = False
    # ── 试听 preview 提前到门禁之前（P1 复审）────────────────────
    # 可懂度回验失败时产物保留（quality_ok=false 拦组包），preview 是用户
    # 判断「要不要重试 / 换素材」的第一依据 —— 必须在一切可能失败的判定
    # 前就落盘，15 分钟的训练不再被单句判定直接清零。
    preview_ids = frontend(preview_text)
    preview = final.synth(preview_ids, speaker_id,
                          noise_scale=float(delivery_params["noise_scale"]),
                          noise_scale_w=float(delivery_params["noise_scale_w"]),
                          length_scale=float(delivery_params["length_scale"]))
    preview_path = save_wav(work_dir / f"preview-{voice_code}.wav", preview, final.sample_rate)
    # ── 交付 int8 替换（仅 melo）─────────────────────────────────
    # 验收/可懂度都在 fp32 上完成（GPU 快）；这里才把交付模型换成 int8。
    # 2026-12-12 Phase 0：int8 必须先过质量门（metadata 齐全 + 可发声 +
    # 噪声底 ≤ −45 dBFS；比 fp32 差 >3 dB 仅告警），不达标自动回退 fp32，
    # 不再「替换后只做 >0.2s 烟测」。
    if pending_int8 is not None and pending_int8.is_file():
        _probe = work_dir / f".int8-probe-{voice_code}.onnx"
        try:
            # Windows 上 ORT 会话会持有模型文件句柄，直接 os.replace 可能
            # 报 PermissionError；先复制一份到 work_dir 做质量门，原文件
            # 保持可替换。探测副本不落在 model_out，不会被组包器扫到。
            shutil.copy2(pending_int8, _probe)
            qmodel = VitsModel(_probe, provider="cpu")
            if mode == "finetune" and int(qmodel.n_speakers) != int(n_speakers):
                raise RuntimeError(
                    f"int8 交付模型 n_speakers={qmodel.n_speakers} 与训练结果 "
                    f"{n_speakers} 不一致")
            _missing = [k for k in ("mtts_speaker_id", "mtts_noise_scale",
                                    "mtts_noise_scale_w", "mtts_length_scale")
                        if not qmodel.meta.get(k)]
            if _missing:
                raise RuntimeError(f"int8 交付模型缺 metadata {_missing}")
            _smoke = qmodel.synth(frontend(CALIB_SENTENCES[0]), int(speaker_id),
                                  noise_scale=float(delivery_params["noise_scale"]),
                                  noise_scale_w=float(delivery_params["noise_scale_w"]),
                                  length_scale=float(delivery_params["length_scale"]))
            if _smoke.size < qmodel.sample_rate * 0.2:
                raise RuntimeError("int8 交付模型烟测无有效波形")
            noise_q = _noise_floor_probe(qmodel, frontend, int(speaker_id))
            # dBFS 越负越干净：绝对门限是「不高于 −45 dBFS」（即 ≤ −45）。
            if not _noise_floor_ok(noise_q, quantized=True):
                raise RuntimeError(
                    f"int8 噪声底 {noise_q:.1f} dBFS 高于上限 −45"
                    f"（fp32 {noise_fp32:.1f}）——量化后底噪过高")
            if noise_q > float(noise_fp32) + 3.0:
                log("warn", f"int8 噪声底比 fp32 差 {noise_q - noise_fp32:.1f} dB"
                            "（量化代价；仍满足 ≤−45 的绝对上限）")
            os.replace(pending_int8, out_onnx)
            final = qmodel
            noise_delivered = noise_q
            delivered_quantized = True
            log("info", f"int8 交付模型通过质量门：噪声底 {noise_q:.1f} dBFS"
                        f"（fp32 {noise_fp32:.1f}），{_smoke.size/final.sample_rate:.2f}s，"
                        f"ORT={final.provider}")
        except Exception as e:  # noqa: BLE001
            # 不再让整次构建失败：保留 fp32 更安全，并如实告警。
            log("warn", f"int8 交付不可用（{e}）；已回退 fp32 交付")
            try:
                pending_int8.unlink(missing_ok=True)
            except OSError:
                pass
            final = VitsModel(out_onnx, provider="cpu")
            noise_delivered = noise_fp32
            delivered_quantized = False
        finally:
            # 探测副本可能被 ORT 句柄占用（Windows 删除会失败）；它在
            # work_dir 而不是 model_out，失败也不影响组包。
            try:
                _probe.unlink(missing_ok=True)
            except OSError:
                pass

    # ── 交付口径 F0 终审拦截（2026-11-27 第四轮）────────────────
    # verify 已改为交付参数抽签口径，但只报告不拦截 —— 这里补上硬门：
    # 交付口径下任意常用句 F0 偏差 >2.5 半音（「换个人」量级）时阻断构建，
    # 不再把「验收达标、试听跑调」的包发出去。同时输出诊断行，把逐句差距
    # 直接写进构建日志，用户不用翻 meta 也能看到分叉。
    if target_f0 > 0 and ver.get("loadable") and ver.get("f0_by_text"):
        _worst = float(ver.get("worst_text_gap_st") or 0.0)
        if _worst > 2.5:
            raise RuntimeError(
                f"交付口径音区拦截：常用句 F0 偏差达 {_worst:.1f} 半音"
                f"（逐句 {[f'{f:.0f}Hz' for f in ver['f0_by_text']]} vs 参考 "
                f"{target_f0:.0f}Hz）—— 声纹库索引（ns=0）与交付参数（ns>0）"
                "F0 漂移超阈，请重试构建（候选抽签有随机性）；若复现，"
                "说明该目标音色在当前底模上音区不可达，建议降低期望或换底模")
        elif _worst > 1.5:
            log("warn", f"交付口径音区告警：最差句偏差 {_worst:.1f} 半音"
                        f"（逐句 {[f'{f:.0f}Hz' for f in ver['f0_by_text']]} vs 参考 "
                        f"{target_f0:.0f}Hz，未阻断）")

    # ── finetune 裁定终审：音区 + 相似度双门槛 ─────────────────
    # 音区（F0）只说明"音高对上了"，不说明"音色像不像"。交付态复验给出了
    # 合成声纹对目标声纹的校准 z 分数（随机配对 mu≈0，adapt 路线以 z≥3 为
    # "实质改善"）；这里取 2.5 为达标线。裁定不达标就如实降级 —— 注意措辞：
    # 前端 verdictOk 以「均已达目标」为成功词，非成功裁定里不能出现该子串。
    # ── P2-2：finetune 的 score 必须是**微调模型**的分数 ──────────
    if mode == "finetune":
        _new_score = _apply_delivery_score(opt, ver, calibration)
        if _new_score is not None:
            score = _new_score
            log("info", f"交付态评分：微调模型 z={opt['score']:.3f} / "
                        f"余弦 {opt['cosine']:.4f}（底模最相似 z={opt['baseline_score']:.3f}，"
                        f"增益 {opt['improvement']:+.3f}）")

    verdict = opt.get("verdict", "")
    similarity_z: float | None = None
    corpus_ref_cos: float | None = None
    best_base_cos = float(sims[best_bank_row])
    # 2026-12-12 Phase 0：质量门禁改为「音区 + 相似度 + 绝对谱形 + 噪声底」
    # 四联，不再允许 spectral_ok 一票放行（旧实现 cos 0.9455 < 底模 0.9560
    # 仍以「谱形优于底模」导出）。
    similarity_ok = False
    ltas_ok = False
    similarity_cos = 0.0
    floor_cos = 0.0
    # 素材带宽分档（2026-12-12 realvoice）：绝对谱形门槛 2.0 dB 是按全带宽
    # 素材定的。内容带宽 ≤11kHz 的素材（配乐朗诵/电话/低码率录音）合成
    # 高频物理性缺失，2.4 dB 这类谱形差主要来自空白带而不是「不像」——
    # 按实测素材带宽放宽到 3.0 dB，并如实标注口径；全带宽素材维持 2.0。
    _low_band_src = False
    try:
        from .audio_io import decode as _dec44
        _ref_files = [p for p, _ in pairs if Path(p).parent.name == "reference"][:12]
        if _ref_files:
            _gx = np.concatenate([_dec44(p, 44100) for p in _ref_files])
        else:
            _gx = np.concatenate([c for c in real_clips]) if real_clips else np.zeros(0)
        if _gx.size >= 44100:
            _gp = np.abs(np.fft.rfft(_gx * np.hanning(_gx.size))) ** 2
            _gf = np.fft.rfftfreq(_gx.size, 1.0 / 44100)
            _gt = float(_gp.sum()) + 1e-18
            _low_band_src = (float(_gp[(_gf >= 11000) & (_gf < 16000)].sum()) / _gt
                             < 0.001)
            if _low_band_src:
                log("info", "素材带宽分档：参考内容 ≤11 kHz（11–16 kHz 能量 <0.1%）"
                            "——绝对谱形门槛放宽到 3.0 dB（合成高频物理性缺失）")
    except Exception as e:  # noqa: BLE001 —— 分档失败维持 2.0 保守口径
        log("warn", f"素材带宽分档失败（谱形门槛维持 2.0）：{e}")
    _ltas_gate = 3.0 if _low_band_src else 2.0
    if mode == "finetune" and ver.get("loadable"):
        # 语料锚定基准（2026-11-22 修正）：语料就是目标音色的已知渲染
        # （IndexTTS 克隆产物），其「语料→目标」余弦是模型可达的天花板；
        # 「底模最相似说话人」是地板。z 口径（同句合成音两两配对的分布）
        # 保留为诊断值：该参照下 μ≈0.988/σ≈0.011，z≥2.5 需要余弦 ≈1.016
        # > 1.0 —— 数学上不可达，wr/pp 因此全部误报"相似度不足"。
        try:
            _coss = []
            for _w, _t in pairs[:12]:
                if not _t.strip() or not Path(_w).is_file():
                    continue
                _x = decode(_w)
                # 带宽基准跟随底模采样率（旧值写死 8000：换 22050 底座后，11kHz
                # 以内的真实音色细节会被误判成"底模外能量"，裁定口径失真）
                _emb = encoder.embed(_x, 16000, model_sr=final.sample_rate)
                _coss.append(float(np.dot(_emb, target)
                                   / (np.linalg.norm(_emb) * np.linalg.norm(target) + 1e-9)))
            if _coss:
                corpus_ref_cos = float(np.median(_coss))
        except Exception as e:  # noqa: BLE001
            log("warn", f"语料锚定基准计算失败（裁定退回 z 口径诊断）：{e}")

        similarity_cos = float(ver.get("cosine") or 0.0)
        similarity_z = float(ver.get("z")) if ver.get("z") is not None else None
        pitch_opt = opt.get("pitch") or {}
        if corpus_ref_cos is not None:
            # 达标线：至少打赢底模最相似说话人，且进入语料渲染的测量噪声带内
            #（语料逐句余弦方差 ±0.005，留 0.01 余量）。
            # 2026-12-12 Phase 0：去掉 `or spectral_ok` —— 谱形只能证明
            # 「频谱包络更近」，不能证明「是本人」。
            floor_cos = max(best_base_cos, corpus_ref_cos - 0.01)
            similarity_ok = similarity_cos >= floor_cos
            ltas_ok = (ltas_db is not None and float(ltas_db) <= _ltas_gate)
            if pitch_opt.get("reachable") and similarity_ok and ltas_ok:
                verdict = "微调完成，音区与音色均已达目标"
            elif pitch_opt.get("reachable") and similarity_ok:
                _ltxt = (f"{float(ltas_db):.2f}" if ltas_db is not None else "未测出")
                verdict = (f"微调完成，音区与音色达标，但谱形距参考 "
                           f"{_ltxt} dB（>{_ltas_gate} 或未测出）—— 建议增加/更换语料，"
                           "或做全带宽 EQ 后再验收")
            elif pitch_opt.get("reachable"):
                verdict = (f"微调完成，音区达标但音色相似度不足（模型余弦 {similarity_cos:.4f} "
                           f"< 基准 {floor_cos:.4f}，其中语料渲染 {corpus_ref_cos:.4f} / "
                           f"底模最相似 {best_base_cos:.4f}；谱形 LTAS {ltas_db} vs "
                           f"底模 {base_ltas_db} dB）—— 增加语料（提高转译档位）"
                           "或换更接近的参考音频")
            else:
                verdict = (f"{verdict}；音色相似度（模型 {similarity_cos:.4f} / "
                           f"语料基准 {corpus_ref_cos:.4f}）")
            log("info" if similarity_ok else "warn",
                f"交付态相似度：模型 cos={similarity_cos:.4f}；语料基准 "
                f"{corpus_ref_cos:.4f}；底模最相似 {best_base_cos:.4f}；"
                f"谱形 LTAS {ltas_db} dB（绝对门槛 {_ltas_gate}）"
                + (f"（旧 z 口径 {similarity_z:.2f} 仅作诊断：其参照分布为"
                   "同句合成配对，对跨内容比较系统性偏低）" if similarity_z is not None else ""))
        else:
            # 语料基准不可得的罕见退化路径（verify 未产出声纹/校准缺失）：
            # similarity_z 可能为 None，格式化前必须兜底（否则 f-string 崩溃）
            similarity_cos = float(ver.get("cosine") or 0.0)
            _ztxt = f"{similarity_z:.2f}" if similarity_z is not None else "不可得"
            similarity_ok = (similarity_z is not None and similarity_z >= 2.5)
            ltas_ok = (ltas_db is not None and float(ltas_db) <= _ltas_gate)
            if pitch_opt.get("reachable") and similarity_ok and ltas_ok:
                verdict = "微调完成，音区与音色均已达目标"
            elif pitch_opt.get("reachable"):
                verdict = (f"微调完成，音区达标但音色/谱形未达标（z={_ztxt}，"
                           f"LTAS {ltas_db} dB；达标线 z≥2.5 且 LTAS≤2.0）—— "
                           "增加语料（提高转译档位）或换更接近的参考音频")
            else:
                verdict = f"{verdict}；音色相似度 z={_ztxt}"
            log("info" if similarity_ok else "warn",
                f"交付态相似度：z={_ztxt}"
                f"（cos={float(ver.get('cosine') or 0):.4f}，达标线 2.5）")

    # adapt/match 路线同样落 similarity_z（2026-11-26）：此前只有 finetune
    # 写 —— make_package.verdict_ok 在 similarity_z=None 时会把音色完全不
    # 达标的 adapt 构建当成功（实测 hh/theresa：z=0.69 仍打「✅ 已生成」），
    # 用户拿到包试听才发现音色不对。z 口径与 finetune 同源（verify_model
    # 多句中位、底模配对分布校准），达标线 2.5 也一致。
    if mode != "finetune" and similarity_z is None \
            and ver.get("loadable") and ver.get("z") is not None:
        similarity_z = float(ver["z"])

    # ── 统一质量门禁（Phase 0）──────────────────────────────────
    # finetune：音区 + 相似度 + 绝对谱形 + 噪声底；
    # adapt/match：音区 + z（无绝对谱形项，避免误伤检索路线）+ 噪声底。
    pitch_ok = bool((opt.get("pitch") or {}).get("reachable"))
    if mode != "finetune":
        similarity_ok = (similarity_z is None) or (float(similarity_z) >= 2.5)
        ltas_ok = True
    # dBFS 越负越干净：要求噪声底**不高于**门限（≤ −50 fp32 / ≤ −45 int8）。
    noise_ok = _noise_floor_ok(noise_delivered, quantized=delivered_quantized)
    # 可懂度（P1 复审）：回验失败降级为门禁不通过而非整场报废（产物与
    # preview 保留，组包被拦，用户先听 preview 决定重试或换素材）。
    quality_ok = bool(pitch_ok and similarity_ok and ltas_ok and noise_ok
                      and intel_ok)
    _reasons: list[str] = []
    if not pitch_ok:
        _reasons.append("音区未达标")
    if not intel_ok:
        _intel_p = intel.get("problems") or []
        _reasons.append("可懂度回验未通过（"
                        + (_intel_p[0] if _intel_p else "转写比对失败")
                        + "）—— 建议先听 preview 判断")
    if not similarity_ok:
        if mode == "finetune" and corpus_ref_cos is not None:
            _reasons.append(f"音色相似度不足（模型 {similarity_cos:.4f} < 基准 {floor_cos:.4f}）")
        else:
            _reasons.append(f"音色相似度不足（z={similarity_z}）")
    if not ltas_ok:
        _ltxt = (f"{float(ltas_db):.2f}" if ltas_db is not None else "未测出")
        _reasons.append(f"谱形未达标（LTAS {_ltxt} dB，门槛 ≤{_ltas_gate}）")
    if not noise_ok:
        _reasons.append(f"噪声底未达标（{noise_delivered:.1f} dBFS，"
                        f"要求 ≤ {'-45' if delivered_quantized else '-50'} dBFS）")
    if not quality_ok:
        if "均已达目标" in verdict:
            verdict = "微调完成，但质量门禁未通过：" + "；".join(_reasons)
        elif "匹配良好" in verdict:
            verdict = "声纹适配完成，但质量门禁未通过：" + "；".join(_reasons)
        log("warn", f"质量门禁未通过：{'；'.join(_reasons)}"
                    f"（交付 {'int8' if delivered_quantized else 'fp32'}，"
                    f"噪声底 {noise_delivered:.1f} dBFS）")
    else:
        log("info", f"质量门禁通过：音区/相似度/谱形/噪声底/可懂度五联达标"
                    f"（交付 {'int8' if delivered_quantized else 'fp32'}，"
                    f"噪声底 {noise_delivered:.1f} dBFS）")
    # 门禁结论固化进交付模型（P1 复审）：手动指定模型目录、meta JSON 不在
    # 目录链上时，组包器从 ONNX metadata 兜底读取，门禁不再可绕过。
    try:
        _patch_quality_meta(out_onnx, quality_ok=bool(quality_ok),
                            noise_dbfs=noise_delivered,
                            quantized=bool(delivered_quantized))
    except Exception as e:  # noqa: BLE001 —— 写失败只降级（meta JSON 仍在）
        log("warn", f"质量门禁写入 ONNX metadata 失败（组包兜底将依赖 meta JSON）：{e}")

    meta = {
        "voice_code": voice_code,
        "mode": mode,
        "source_kind": source.kind,
        "source_label": source.label,
        "model_dir": str(model_out),
        "model_onnx": str(out_onnx),
        "speaker_id": int(speaker_id),
        "n_speakers": int(n_speakers),
        "sample_rate": int(final.sample_rate),
        "model_type": final.model_type,
        "engine_code": "sherpa",
        "resources": resources,
        "encoder": encoder.describe(),
        "source_clips": len(clips),
        "source_seconds": round(sum(c.size / 16000 for c in clips), 2),
        "optimization": opt,
        "verification": ver,
        "delivery_checks": delivery,
        "intelligibility": intel,
        "preview_wav": preview_path,
        "preview_text": preview_text,
        "bank": bank_info,
        "calibration": calibration.describe(),
        "target_f0": round(float(target_f0), 1),
        "similarity_z": similarity_z,
        "similarity_cos": (float(ver.get("cosine") or 0.0) if ver.get("loadable") else None),
        "corpus_ref_cos": corpus_ref_cos,
        "best_base_cos": best_base_cos,
        # 谱形桥接（Phase 1.5）：余弦盲区下的听感代理；**仅作诊断**，
        # Phase 0 起不再参与放行（见 quality_ok）。
        "spectral_ok": bool(spectral_ok),
        "ltas_db": (round(float(ltas_db), 3) if ltas_db is not None else None),
        "base_ltas_db": (round(float(base_ltas_db), 3)
                         if base_ltas_db is not None else None),
        # Phase 0 统一质量门禁：音区 + 相似度 + 绝对谱形 + 噪声底。
        # UI/Rust 组包器据此拒绝导出；CLI make_package.verdict_ok 同源。
        "quality_ok": bool(quality_ok),
        "noise_floor_dbfs": round(float(noise_delivered), 2),
        "noise_floor_fp32_db": round(float(noise_fp32), 2),
        "delivered_quantized": bool(delivered_quantized),
        "synth_params": (opt or {}).get("synth_params"),
        "verdict": verdict,
        "pitch": opt.get("pitch"),
        "seconds": round(time.time() - t_start, 1),
    }
    # opt 里可能带 numpy 数组（求解出的说话人向量），落成可序列化形式
    if "row" in opt:
        opt = dict(opt)
        opt["row"] = [round(float(x), 6) for x in np.asarray(opt["row"]).reshape(-1)]
        meta["optimization"] = opt
    meta_path = work_dir / f"model_meta-{voice_code}.json"
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2,
                                    default=lambda o: o.tolist() if isinstance(o, np.ndarray) else float(o)),
                         encoding="utf-8")
    done(model_dir=str(model_out), meta_path=str(meta_path), speaker_id=speaker_id,
         sample_rate=final.sample_rate, n_speakers=n_speakers,
         score=score, preview_wav=preview_path, seconds=meta["seconds"],
         verdict=verdict, pitch=meta.get("pitch"),
         calibration=meta.get("calibration"), target_f0=meta.get("target_f0"),
         similarity_z=similarity_z, verification=meta.get("verification"),
         quality_ok=bool(quality_ok),
         noise_floor_dbfs=round(float(noise_delivered), 2),
         delivered_quantized=bool(delivered_quantized))
    return meta
