"""离线音色模型构建总编排：音色来源 → 声纹 → 说话人求解 → ONNX → 可组包的模型目录。

产出的目录就是 `packager.rs::PackRequest.model_dir` 需要的输入，
从而把向导 Step 4「让用户手选一个已有模型目录」变成真正的**自动生成**。
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

import numpy as np

from .adapt import build_bank, optimize_speaker, target_embedding, verify_model, CALIB_SENTENCES
from .finetune import DEFAULT_FINETUNE_LR
from .metrics import calibrate_from_bank, f0_median, pitch_report, semitones
from .audio_io import decode, resample, save_wav
from .sources import CORPUS_TEXTS, build_source
from .speaker import SpeakerEncoder
from .util import cer as _cer
from .util import done, log, norm_zh as _norm_zh, progress, reset_stage_progress, stage
from .vits import TextFrontend, VitsModel, copy_model_resources


def _train_weight(d: Path) -> Path | None:
    """底模目录里的微调训练权重（G_*.pth，取最大者）。

    AISHELL3 底模为 `G_AISHELL.pth`；16kHz 备选底模（zh-ll 等）命名不同，
    按 `G_*.pth` 通配适配 —— 这样换 16k 底座只需把「ONNX + tokens.txt +
    lexicon.txt + config.json + G_*.pth」放进同一目录，代码层无需再改。
    """
    cands = sorted(d.glob("G_*.pth"), key=lambda p: -p.stat().st_size)
    return cands[0] if cands else None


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
        onnx = sorted(d.glob("*.onnx"), key=lambda p: (-p.stat().st_size, "int8" in p.name.lower()))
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
        # finetune 路线除 ONNX 外还硬需训练权重 G_*.pth。若候选里有的目录带、
        # 有的不带（例如历史遗留的 engines/offline 只有 ONNX），必须优先选带权重的那个
        # —— 旧实现恒取「第一个有 ONNX 的目录」，会挑中缺 .pth 的目录而在后面报错。
        with_pth = [(d, p) for d, p in valid if _train_weight(d)]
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
        if with_pth:
            return with_pth[0]
        dirs = "、".join(str(d) for d, _ in valid)
        raise RuntimeError(
            "微调需要训练权重 G_*.pth，但在候选底模目录里都没有、且无法从 ONNX 自动重建："
            f"{dirs}。常见原因：底座是另一 VITS 变体（如 theresa：解码器/流结构与"
            "训练代码不兼容、推理图不含 enc_q），只能走声纹适配路线；微调路线需"
            "训练齐备的底座（ONNX + config.json + G_*.pth，如同仓带权重的 aishell3"
            "或自训 22050 底座）。上方日志有逐层结构审计结果。"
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
            clips, report = slice_reference(ref_for_slices, sr=16000)
        except Exception as e:  # noqa: BLE001
            log("warn", f"参考音频切片失败（{e}）；已跳过真声入训，改用纯三大模型语料")
            return pairs
        _log_slice_quality(report, len(clips))
        out_dir = work_dir / "corpus" / "reference"
        slice_paths = [save_wav(out_dir / f"ref-{i:03d}.wav", c, 16000)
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

    2026-11-27 第四轮（voice_mwygjc48 审计）：新增 **length_scale 语速标定**。
    实测交付 preview 语速 6.09 音节/s vs 同句 IndexTTS 目标 3.94 音节/s
    （快 1.54 倍）——「语速过快」的根因是底模时长预测器速率与目标语料
    速率无关，此前 ls 恒 1.0 从不看目标语速。修正：语料侧与底模侧的
    音节率都测得时，ls = 语料率 / 底模率，并限制在 1.0~1.6（实测
    ls 1.6 时音质余弦仍保持、音节率降到 4.88；不设上限会拖沓到失真）。
    语义上这是「用时长预测器唯一能控制的量去贴目标语速」，不碰 F0。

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
    - `length_scale`：不再恒 1.0。旧版“合成 F0 偏低时按半音差线性放大
      length_scale（最高 1.2）”的**音区补偿**分支已于 2026-11-26 删除
      （VITS 中 length_scale 只缩放时长预测器输出，不改变基频；四句扫描
      实测均值≈0 属抽样噪声）；但 2026-11-27 第四轮实测确认
      「语速」维度必须保留：温柔/慢速目标与底模快节奏的差 1.5 倍，
      只能用 ls 贴回 —— 与已删除的音区补偿是两回事（那是以 ls 抬 F0，
      无效；这是以 ls 贴语速，实测有效且不抬 F0）。

    `gen_f0` / `corpus_seconds` 形参保留仅为调用方签名兼容，已不参与
    判定（历史上分别服务于已删除的 ls 补偿与其减半因子）；新增的
    `corpus_syl_rate` / `model_syl_rate` 只服务语速标定。

    返回的三个键会随 `export_full_onnx` 写进 ONNX metadata
    `mtts_noise_scale` / `mtts_noise_scale_w` / `mtts_length_scale`。
    """
    ns, nsw, ls = 0.667, 0.8, 1.0
    f0s = [f for f in model_f0s if f > 0]
    if target_f0 > 0:
        med = float(np.median(f0s)) if f0s else 0.0
        if med > 0 and target_f0 > med + 100.0:
            ns, nsw = 0.8, 0.9
    # ── 语速标定（2026-11-27 第四轮）──
    # 交付语速 ≈ 底模语速 / ls：要把交付语速贴回目标，需要
    # ls = 底模率 / 语料率（旧公式方向写反，实测温柔 6.79/3.14 = 2.16 →
    # 夹上限 1.6；旧方向算出 0.46 → 被 [1.0,1.6] 下限归一，标定静默失效）。
    # 夹在 [1.0, 1.6]：底模本来就慢于目标（需加速）时不加速 —— 提速交给
    # 端侧语速参数，交付包只保底不快；1.6 上限防拖沓失真（A/B 实测
    # ls 1.6 音节率降判 4.88、余弦不变；2.16 倍的全幅贴回会明显拖沓，
    # 「接近目标节奏」优先于「精确等于」）。
    if corpus_syl_rate > 1.0 and model_syl_rate > 1.0:
        ratio = model_syl_rate / corpus_syl_rate
        if ratio > 1.05:  # 5% 以内视为同速，不动
            ls = float(min(1.6, max(1.0, ratio)))
    return {
        "noise_scale": round(float(ns), 4),
        "noise_scale_w": round(float(nsw), 4),
        "length_scale": round(float(ls), 4),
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
    # 语速回归的语速抽头不再写死 (0.9, 1.0, 1.1)：2026-11-27 第四轮实测，
    # 温柔目标语速标定后交付 ls=1.5 左右，旧抽头会把多语速回归拉到
    # 1.35~1.65 全部偏离标定点，「回归时测的语速」与「用户听到的语速」脱节。
    # 改为绕标定点对称展开（×0.9 / ×1.0 / ×1.1），始终覆盖真实交付点。
    speeds = tuple(round(base_ls * s, 4) for s in (0.9, 1.0, 1.1)) if base_ls != 1.0 else speeds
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
        wav = model.synth(ids, speaker_id, noise_scale=ns,
                          noise_scale_w=nsw, length_scale=ls)
        # ASR 工作在 16 kHz：交付模型是 8 kHz，先升采样再送（频带对应关系不变）
        try:
            wav16 = resample(np.asarray(wav, np.float32), model.sample_rate, 16000)
            hyp = asr_mod.clean_text(rec.transcribe(wav16))
        except Exception as e:  # noqa: BLE001
            log("warn", f"可懂度回验转写失败（跳过该句）：{e}")
            continue
        ref = _norm_zh(text)
        if not ref:
            continue
        cer = _cer(_norm_zh(hyp), ref)
        checks.append({"text": ref[:12], "cer": round(cer, 3), "asr": hyp[:24]})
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
            # 新底座（theresa 系）的推理 ONNX 不含训练权重、结构也与 vendor
            # 训练代码不兼容（见 reconstruct 审计日志）：如实降级为声纹适配
            # 路线，而不是让用户卡在报错上。微调路线待自训 22050 底座恢复。
            log("warn", f"微调路线在该底座上不可用，自动降级为声纹适配（adapt）：{e}")
            log("warn", "微调需要训练齐备的底座（ONNX + config.json + G_*.pth 同目录）；"
                        "当前底座仅支持声纹适配。要恢复微调，请替换为自训 22050 底座。")
            mode = "adapt"
            spec = {**spec, "mode": "adapt"}
            base_dir, base_onnx = _find_base_model(spec, require_train_weight=False)
    else:
        base_dir, base_onnx = _find_base_model(spec, require_train_weight=False)
    log("info", f"底模目录：{base_dir}；使用 {base_onnx.name}")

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
        _sec_n += decoded[w].size / 16000.0
    if _syl_n >= 20 and _sec_n >= 4.0:
        corpus_syl_rate = _syl_n / _sec_n
        log("info", f"目标语料语速：{corpus_syl_rate:.2f} 音节/s（{_syl_n} 音节 / "
                    f"{_sec_n:.1f}s，语速标定用）")

    stage("encoder", "加载声纹编码器…")
    encoder = SpeakerEncoder(cache_dir=spec.get("encoder_cache"), prefer=spec.get("encoder", "auto"))
    log("info", f"声纹编码器：{encoder.describe()}")

    model = VitsModel(base_onnx, threads=int(spec.get("threads", 4)))
    # 文本前端必须与底模 ONNX 的 metadata 一致（punctuation/add_blank），
    # 并且要和手机端 sherpa-onnx 的加载规则一致。
    frontend = TextFrontend(base_dir,
                            punctuation=model.meta.get("punctuation"),
                            add_blank=model.add_blank)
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
    # 实测声纹余弦对感知相似有盲区，LTAS 差与 F0 差才是听感主导项
    from .metrics import ltas_bands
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

    if mode == "finetune":
        # ── 真正学会目标音色：微调 VITS（而非在底模里挑一个最像的）──
        stage("dataset", "准备微调语料（切段 + 音素化）…")
        from .finetune import build_filelist, finetune as do_finetune, prepare_dataset
        # 音区探针文本：3 句校准句 + 第 1 条语料句（4 句中位数压方差）
        probe_probe_texts = list(CALIB_SENTENCES) + [
            (corpus_texts[0] if corpus_texts else CALIB_SENTENCES[0])]

        # 需要「音频 + 文本」配对；语料没有文本时（如纯参考音频切片）无法微调
        pair_rows = [(w, t) for w, t in pairs if t.strip()]
        if len(pair_rows) < 5:
            hint = ("「参考音频」来源需要先在引擎中心下载「语音识别（ASR）」模型，"
                    "为切片自动补转写后才能微调" if source.kind == "reference"
                    else "请查看上方语料合成日志定位失败句")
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
        # ── 真声加权（N3）──
        # 用户参考音频是流水线里唯一的真声锚点，但占比极小（十几秒切片 vs
        # 30~100 条仿音），等权混训时音色方向会被仿音淹没。混合来源时对真声
        # 条目重复采样 3 次（filelist 重复行，等效加权）；纯 reference 来源
        # 整集都是真声，重复只是等比放大轮数，无意义，不做。
        _is_mixed = (source.kind != "reference" and any(
            Path(w).parent.name == "reference" for w, _ in pair_rows))
        ref_repeat = 3 if _is_mixed else 1
        if ref_repeat > 1:
            _n_ref = sum(1 for w, _ in pair_rows if Path(w).parent.name == "reference")
            log("info", f"真声加权：{_n_ref} 条真声切片在训练集中重复采样 {ref_repeat} 次"
                        "（唯一真声锚点，占比过小会被仿音淹没）")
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
                        "音色可能只初步成形，音区不达标时训练会自动延长")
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
            vf = VitsModel(out_onnx)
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
        score = calibration.z(float(np.dot(W[best_sid], target)))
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
               "top_sids": [int(x) for x in np.argsort(-sims)[:10]],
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
                    _ds.append(_w.size / model.sample_rate)
            if _ds:
                _ms_n += _n
                _ms_sec += float(np.median(_ds))
        if _ms_n > 0 and _ms_sec > 0:
            model_syl_rate = _ms_n / _ms_sec
            log("info", f"底模侧语速：{model_syl_rate:.2f} 音节/s（sid0 校准句中位）")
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
    _sp = (opt or {}).get("synth_params") or {}
    if _sp:
        import onnx as _onnx
        _mo = _onnx.load(str(out_onnx))
        _existing = {p.key: p for p in _mo.metadata_props}
        for k, v in (("mtts_noise_scale", _sp["noise_scale"]),
                     ("mtts_noise_scale_w", _sp["noise_scale_w"]),
                     ("mtts_length_scale", _sp["length_scale"])):
            if k in _existing:
                _existing[k].value = str(v)
            else:
                _e = _mo.metadata_props.add()
                _e.key = k
                _e.value = str(v)
        _onnx.save(_mo, str(out_onnx))

    stage("verify", "用交付态模型独立复验…")
    # 第四轮（2026-11-27）：复验改用交付参数抽签（与 preview/手机同口径）。
    # 旧版 ns=0 确定性采样验收，实测与交付音频 F0 差 3.4 半音 ——
    # 验收报告与用户耳朵看到的是两个不同的分布。
    ver = verify_model(out_onnx, frontend, encoder, target, speaker_id, model.sample_rate,
                       calibration=calibration, target_f0=target_f0,
                       synth_params=(dict(_sp) if _sp else None))
    if not ver["loadable"] or float(ver.get("rms") or 0.0) <= 1e-6:
        raise RuntimeError("交付态模型无法合成有效语音（静音/空波形），构建失败")
    final = VitsModel(out_onnx)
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
    intel = _intelligibility_probe(final, frontend, int(speaker_id), spec.get("data_dir"),
                                   synth_params=delivery_params, baseline_model=model)
    if not intel.get("ok", True):
        raise RuntimeError("交付态可懂度回验未通过："
                           + "；".join(intel.get("problems", [])[:2])
                           + "。建议：重试本构建（候选抽签有随机性）；若复现，"
                             "请换更清晰的参考音频或降低期望（当前底模检索式"
                             "适配的发音上限）")
    if intel.get("checks"):
        log("info", f"可懂度回验：{len(intel['checks'])} 句合成音频经 ASR 还原比对通过"
                    + (f"（底模本底 CER {intel['baseline_cer']}，阻断线 {intel['block_cer']}）"
                       if "baseline_cer" in intel else ""))
    preview_ids = frontend(preview_text)
    preview = final.synth(preview_ids, speaker_id,
                          noise_scale=float(delivery_params["noise_scale"]),
                          noise_scale_w=float(delivery_params["noise_scale_w"]),
                          length_scale=float(delivery_params["length_scale"]))
    preview_path = save_wav(work_dir / f"preview-{voice_code}.wav", preview, final.sample_rate)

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
    verdict = opt.get("verdict", "")
    similarity_z: float | None = None
    corpus_ref_cos: float | None = None
    best_base_cos = float(sims[best_bank_row])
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
            #（语料逐句余弦方差 ±0.005，留 0.005 余量）
            floor_cos = max(best_base_cos, corpus_ref_cos - 0.005)
            similarity_ok = similarity_cos >= floor_cos
            if pitch_opt.get("reachable") and similarity_ok:
                verdict = "微调完成，音区与音色均已达目标"
            elif pitch_opt.get("reachable"):
                verdict = (f"微调完成，音区达标但音色相似度不足（模型余弦 {similarity_cos:.4f} "
                           f"< 基准 {floor_cos:.4f}，其中语料渲染 {corpus_ref_cos:.4f} / "
                           f"底模最相似 {best_base_cos:.4f}）—— 增加语料（提高转译档位）"
                           "或换更接近的参考音频")
            else:
                verdict = (f"{verdict}；音色相似度（模型 {similarity_cos:.4f} / "
                           f"语料基准 {corpus_ref_cos:.4f}）")
            log("info" if "均已达目标" in verdict else "warn",
                f"交付态相似度：模型 cos={similarity_cos:.4f}；语料基准 "
                f"{corpus_ref_cos:.4f}；底模最相似 {best_base_cos:.4f}"
                + (f"（旧 z 口径 {similarity_z:.2f} 仅作诊断：其参照分布为"
                   "同句合成配对，对跨内容比较系统性偏低）" if similarity_z is not None else ""))
        else:
            # 语料基准不可得的罕见退化路径（verify 未产出声纹/校准缺失）：
            # similarity_z 可能为 None，格式化前必须兜底（否则 f-string 崩溃）
            similarity_cos = float(similarity_z) if similarity_z is not None else 0.0
            _ztxt = f"{similarity_z:.2f}" if similarity_z is not None else "不可得"
            if pitch_opt.get("reachable") and similarity_z is not None and similarity_z >= 2.5:
                verdict = "微调完成，音区与音色均已达目标"
            elif pitch_opt.get("reachable"):
                verdict = (f"微调完成，音区达标但音色相似度不足（z={_ztxt}，"
                           f"达标线 2.5）—— 增加语料（提高转译档位）或换更接近的参考音频")
            else:
                verdict = f"{verdict}；音色相似度 z={_ztxt}"
            log("info" if "均已达目标" in verdict else "warn",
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
         similarity_z=similarity_z, verification=meta.get("verification"))
    return meta
