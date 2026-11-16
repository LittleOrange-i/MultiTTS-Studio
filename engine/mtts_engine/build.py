"""离线音色模型构建总编排：音色来源 → 声纹 → 说话人求解 → ONNX → 可组包的模型目录。

产出的目录就是 `packager.rs::PackRequest.model_dir` 需要的输入，
从而把向导 Step 4「让用户手选一个已有模型目录」变成真正的**自动生成**。
"""
from __future__ import annotations

import json
import os
import re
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
from .util import done, log, progress, stage
from .vits import TextFrontend, VitsModel, copy_model_resources


def _find_base_model(spec: dict, *, require_train_weight: bool = False) -> tuple[Path, Path]:
    candidates = []
    if spec.get("base_model_dir"):
        candidates.append(Path(spec["base_model_dir"]))
    data = spec.get("data_dir")
    if data:
        candidates += [
            Path(data) / "engines" / "offline",
            Path(data) / "models" / "offline",
            # 16kHz 备选底模（音质更好、音区更宽，但说话人数少）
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
            "找不到 AISHELL3 底模（需要 vits-aishell3.onnx / tokens.txt / lexicon.txt）。"
            "请先在「引擎中心」下载离线引擎权重，或设置 base_model_dir。"
        )
    if require_train_weight:
        # finetune 路线除 ONNX 外还硬需训练权重 G_AISHELL.pth。若候选里有的目录带、
        # 有的不带（例如历史遗留的 engines/offline 只有 ONNX），必须优先选带权重的那个
        # —— 旧实现恒取「第一个有 ONNX 的目录」，会挑中缺 .pth 的目录而在后面报错。
        with_pth = [(d, p) for d, p in valid if (d / "G_AISHELL.pth").is_file()]
        if with_pth:
            return with_pth[0]
        dirs = "、".join(str(d) for d, _ in valid)
        raise RuntimeError(
            "微调需要训练权重 G_AISHELL.pth（约 477MB），但在候选底模目录里都没找到："
            f"{dirs}。请在「引擎中心 → 离线语音包」重新下载"
            "（HuggingFace 仓库 csukuangfj/vits-zh-aishell3 自带该文件，随整仓下载），"
            "或用「补齐微调训练权重」只单独下拉该文件。"
        )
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

    ref_audio = spec.get("ref_audio") or ""
    if source_kind == "reference":
        if not pairs:
            return pairs
        slice_paths = [p for p, _ in pairs]
    elif ref_audio and Path(ref_audio).is_file():
        # 真声入训是**增强项**：参考音频是音乐/噪声/过短时 slice_reference
        # 会抛错，但三大模型语料本身仍可微调，绝不能因此让整个构建失败。
        try:
            clips, report = slice_reference(ref_audio, sr=16000)
        except Exception as e:  # noqa: BLE001
            log("warn", f"参考音频切片失败（{e}）；已跳过真声入训，改用纯三大模型语料")
            return pairs
        log("info", f"参考音频切出 {len(clips)} 段有效人声；质检：{report['hint']}")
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

_RE_NON_CJK = re.compile(r"[^\u4e00-\u9fff]")
# 数字读法在 ASR 输出里常变成阿拉伯数字（"二零二六年"→"2026年"），读法不唯一；
# 语料表的数字也全是汉字读法。比较前两边统一剔除中文数字字符。
_RE_CN_NUM = re.compile(r"[零〇一二三四五六七八九十百千万亿两]")


def _norm_zh(s: str) -> str:
    """只保留通用汉字并剔除中文数字（内容比对的归一化口径）。"""
    return _RE_CN_NUM.sub("", _RE_NON_CJK.sub("", s or ""))


def _cer(hyp: str, ref: str) -> float:
    """字符错误率 = 编辑距离 / 参考长度（ref 为参考文本）。"""
    if not ref:
        return 0.0
    if not hyp:
        return 1.0
    prev = list(range(len(ref) + 1))
    for i, ca in enumerate(hyp, 1):
        cur = [i]
        for j, cb in enumerate(ref, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] / len(ref)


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
                           corpus_seconds: float = 0.0) -> dict:
    """按目标音色标定交付态采样参数（写入 ONNX metadata，组包器优先采用）。

    此前包内 param 恒为底模通用缺省 0.667/0.8/1.0（`packager.rs` 写死、
    Python 侧交付探针也各写一套），没有任何按音色标定的逻辑。而 11-11
    报告 §5.3 实测：对高音目标（语料 F0 高于底模中位）更贴合的取值约为
    **0.8/1.0/1.15 并需 ~8% 电平补偿** —— 手机会用一组与"最像目标"无关的
    参数合成，听感薄/快/亮，即「本地试听像、手机上不像」的直接原因之一。

    标定规则（全部由实测指标驱动，无硬编码音色档位）：
    - `noise_scale`：合成 F0 相对目标越高频越细，先验方差应越收敛 → 目标
      F0 高于底模中位 100Hz 以上时收紧（0.8），否则用底模缺省 0.667；
    - `noise_scale_w`：与 noise_scale 同向但幅度减半（时长先验对音色影响
      小于频谱先验）；
    - `length_scale`：合成 F0 低于目标时语速偏慢（音区与时长正相关），按
      半音差线性补偿，钳制 1.0~1.2（实测 1.15 最优，超 1.2 韵律会拖沓）；
    - 语料 <60s 时补偿减半：短语料训练出的音区本身方差大，过度补偿会把
      随机噪声放大成系统性偏移。

    返回的三个键会随 `export_full_onnx` 写进 ONNX metadata
    `mtts_noise_scale` / `mtts_noise_scale_w` / `mtts_length_scale`。
    """
    ns, nsw, ls = 0.667, 0.8, 1.0
    f0s = [f for f in model_f0s if f > 0]
    if target_f0 > 0:
        med = float(np.median(f0s)) if f0s else 0.0
        if med > 0 and target_f0 > med + 100.0:
            ns, nsw = 0.8, 0.9
        if gen_f0 > 0:
            gap = abs(semitones(gen_f0, target_f0))
            # 只在合成偏低（听感拖沓/音区未到）时补偿语速；偏高时不加速
            # —— 加速会同时压短元音时长，进一步推高 F0 造成过补偿。
            direction = semitones(gen_f0, target_f0)  # 正=合成低于目标
            if direction > 0 and gap > 0.5:
                factor = 0.5 if corpus_seconds < 60.0 else 1.0
                ls = min(1.2, max(1.0, 1.0 + min(gap, 4.0) * 0.05 * factor))
    return {
        "noise_scale": round(float(ns), 4),
        "noise_scale_w": round(float(nsw), 4),
        "length_scale": round(float(ls), 4),
    }


def _delivery_probe(model: VitsModel, frontend: TextFrontend, speaker_id: int,
                    speeds: tuple[float, ...] = (0.9, 1.0, 1.1),
                    *, ref_rms: float = 0.0) -> dict:
    """交付态多内容 × 多语速回归：返回实测时长/RMS/F0 与失败原因。

    `ref_rms` 给定时（调用方传目标语料的实测电平），额外校验「输出电平是否与目标
    同档」。这一条是 2026-11-11 补的：此前的门槛只有 `rms > 1e-5`（≈只要不是
    全静音就算过），而真实的坏模型输出 RMS 0.0087（仅为目标 0.041 的 1/5）却
    全部通过 —— 听感就是「声音极小、发闷、听不清」。电平由 log-mel L1 直接约束，
    正常收敛必然落在目标附近，故 4 倍带宽足够严、也不易误杀。
    """
    checks: list[dict] = []
    problems: list[str] = []
    lo = ref_rms / 4.0 if ref_rms > 0 else 0.0
    hi = ref_rms * 4.0 if ref_rms > 0 else 0.0
    for ti, text in enumerate(DELIVERY_TEXTS):
        ids = frontend(text)
        for speed in speeds:
            wav = model.synth(ids, speaker_id, noise_scale=0.667,
                              noise_scale_w=0.8, length_scale=float(speed))
            rms = float(np.sqrt(np.mean(np.square(wav)))) if wav.size else 0.0
            dur = float(wav.size) / max(1, model.sample_rate)
            f0 = f0_median(wav, model.sample_rate)
            ok = dur >= 0.25 and rms > 1e-5 and (ref_rms <= 0 or lo <= rms <= hi)
            checks.append({
                "text_index": ti,
                "length_scale": float(speed),
                "duration_s": round(dur, 2),
                "rms": round(rms, 6),
                "f0": round(float(f0), 1),
                "ok": bool(ok),
            })
            if not ok:
                reason = (f"时长 {dur:.2f}s / rms {rms:.2e}"
                          + (f"（目标电平 {ref_rms:.3f}，合理区间 {lo:.3f}~{hi:.3f}）"
                             if ref_rms > 0 else ""))
                problems.append(f"第 {ti + 1} 句 @{speed:.1f}x 输出异常（{reason}）")
    return {"ok": not problems, "checks": checks, "problems": problems,
            "ref_rms": round(float(ref_rms), 5)}


def _intelligibility_probe(model: VitsModel, frontend: TextFrontend,
                           speaker_id: int, data_dir: str | None,
                           max_sentences: int = 2) -> dict:
    """交付态可懂度回验（2026-11-13 新增，N13）：把交付模型合成的句子用 ASR
    转写回来与源文本比对 —— 拦「音区对上了但发音糊掉/说不出字」的坏模型。

    - CER ≥ 0.8 计入 problems（合成音频几乎无法辨识内容，阻断构建）；
      0.5~0.8 仅告警（8 kHz 电话音质下 ASR 的本底误差区间，不阻断避免误杀）；
    - ASR 未就绪 → 跳过（增强项，绝不因缺少 ASR 而阻断构建）；
    - 采样参数与交付态一致（noise_scale=0.667 / noise_scale_w=0.8 / 1.0x）。
    """
    from . import asr as asr_mod
    rec = asr_mod.try_load(data_dir)
    if rec is None:
        return {"ok": True, "skipped": "ASR 未就绪，跳过可懂度回验", "checks": []}
    checks: list[dict] = []
    problems: list[str] = []
    for text in DELIVERY_TEXTS[:max(1, max_sentences)]:
        ids = frontend(text)
        wav = model.synth(ids, speaker_id, noise_scale=0.667,
                          noise_scale_w=0.8, length_scale=1.0)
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
        if cer >= 0.8:
            problems.append(f"「{text[:12]}…」CER {cer:.2f}（合成音频几乎无法辨识内容）")
        elif cer >= 0.5:
            log("warn", f"可懂度告警：「{text[:12]}…」CER {cer:.2f}"
                        "（落在 8k 音质下 ASR 本底误差区间，未阻断）")
    return {"ok": not problems, "checks": checks, "problems": problems}


def run_build(spec: dict) -> dict:
    t_start = time.time()
    mode = spec.get("mode", "adapt")
    if mode not in ("match", "adapt", "finetune"):
        raise ValueError(f"未知构建模式：{mode}（支持 match / adapt / finetune）")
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
    base_dir, base_onnx = _find_base_model(spec, require_train_weight=(mode == "finetune"))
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

    stage("encoder", "加载声纹编码器…")
    encoder = SpeakerEncoder(cache_dir=spec.get("encoder_cache"), prefer=spec.get("encoder", "auto"))
    log("info", f"声纹编码器：{encoder.describe()}")

    model = VitsModel(base_onnx, threads=int(spec.get("threads", 4)))
    # 文本前端必须与底模 ONNX 的 metadata 一致（punctuation/add_blank），
    # 并且要和手机端 sherpa-onnx 的加载规则一致。
    frontend = TextFrontend(base_dir,
                            punctuation=model.meta.get("punctuation"),
                            add_blank=model.add_blank)
    target, n_clips = target_embedding(encoder, clips, 16000, model.sample_rate)
    log("info", f"目标声纹来自 {n_clips} 段音频，共 {sum(c.size/16000 for c in clips):.1f}s")

    # 参考音频的基频（多片段取中位数）：音高对不上时，声纹再"像"听起来也是别人
    f0s = []
    for c in clips:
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
    # 用底模自身配对分布校准声纹分数：随意两人也有 ~0.90，原始余弦没有区分度
    calibration = calibrate_from_bank(W)
    sims = W @ target
    best_sid = int(np.argmax(sims))
    log("info", f"底模内部配对余弦：中位数 {calibration.p50:.4f} / p75 {calibration.p75:.4f}"
                f"（说明原始余弦区分度有限，后续按 z 分数评估）")
    log("info", f"底模最相似说话人 sid={best_sid}，余弦={float(sims[best_sid]):.4f}，"
                f"z={calibration.z(float(sims[best_sid])):.2f}")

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

        g_pth = base_dir / "G_AISHELL.pth"
        if not g_pth.is_file():
            raise RuntimeError(f"找不到预训练权重 {g_pth}，无法微调")
        # ── 训练预算自适应（B 修复，2026-11-16）──
        # 此前 epochs 默认写死 12，而项目自己的实测记录（sources.py 语料注释、
        # 11-11 报告）表明：高音女声（target_f0 高于底模范围）需要 ≥100 句语料
        # + 30~50 epochs 才能音区达标；12 轮只够"初步成形"。
        # 现按两个实测指标自适应：
        # 1. 音区难度 = target_f0 超出底模 F0 分布的程度（半音）；
        # 2. 语料量 = 实际入训秒数。
        # 显式传 epochs 的调用方仍以其为准（不静默改写 UI 承诺），只告警。
        corpus_seconds = sum(c.size / 16000 for c in clips)
        _explicit_epochs = spec.get("epochs") is not None
        epochs = int(spec.get("epochs") or 0) or 12  # 未指定时的原始基线
        if not _explicit_epochs or epochs < 12:
            # 音区难度：底模 F0 分布中位数来自 bank 抽样（24 档采样足够稳）
            bank_f0s = []
            for sid in range(0, model.n_speakers, max(1, model.n_speakers // 24)):
                f = f0_median(model.synth(frontend(CALIB_SENTENCES[0]), sid,
                                          noise_scale=0.0, noise_scale_w=0.0),
                              model.sample_rate)
                if f > 0:
                    bank_f0s.append(f)
            _med = float(np.median(bank_f0s)) if bank_f0s else 0.0
            _diff = abs(semitones(target_f0, _med)) if (target_f0 > 0 and _med > 0) else 0.0
            # 语料量：项目实测 100 句 ≈ 400s 需要 30~50 轮；每 120s 一档
            _by_corpus = 12 + min(28, int(corpus_seconds // 120) * 6)
            # 音区难度：每超 1 个半音 +4 轮（5.2 半音 → +20）
            _by_pitch = 12 + int(_diff * 4)
            _auto = min(max(_by_corpus, _by_pitch), 50)
            if _auto > epochs:
                log("info", f"训练预算自适应：{epochs} → {_auto} 轮"
                            f"（语料 {corpus_seconds:.0f}s → {_by_corpus} 档；"
                            f"音区难度 {_diff:.1f} 半音 → {_by_pitch} 档；上限 50）")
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
            # 采样步长可能跳过新说话人位 —— 底模范围语义应含它
            if gen_f0 > 0 and gen_f0 not in model_f0s:
                model_f0s.append(gen_f0)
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
        score = float(sims[best_sid])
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
        )
        log("info", f"交付态采样参数标定：noise_scale={synth_params['noise_scale']} "
                    f"noise_scale_w={synth_params['noise_scale_w']} "
                    f"length_scale={synth_params['length_scale']}（写入 ONNX metadata，"
                    "组包时同步进 config.yaml param）")
        opt["synth_params"] = synth_params
    else:
        stage("optimize", "求解专属说话人向量（每一轮都真实合成并比对声纹）…")
        opt = optimize_speaker(
            model, frontend, encoder, W, target,
            top_k=int(spec.get("top_k", 8)),
            iterations=int(spec.get("iterations", 140)),
            seed=int(spec.get("seed", 20261106)),
            target_f0=target_f0,
            calibration=calibration,
        )
        stage("bake", "把新音色烘焙进 ONNX…")
        model.bake(opt["row"], out_onnx,
                   extra_meta={"comment": f"mtts-adapt-{voice_code}"})
        speaker_id = model.table.shape[0]
        n_speakers = speaker_id + 1
        score = opt["score"]
        log("info", f"适配完成：z {opt['baseline_score']:.2f} → {opt['score']:.2f}"
                    f"（余弦 {opt['baseline_cosine']:.4f} → {opt['cosine']:.4f}，"
                    f"{opt['evaluations']} 次实测合成）")
        log("info" if opt["verdict"] == "匹配良好" else "warn",
            f"裁定：{opt['verdict']}；音区 {opt['pitch']['verdict']}"
            f"（参考 {opt['pitch']['reference_f0']}Hz / 生成 {opt['pitch']['model_best_f0']}Hz）")
        # adapt 模式同样标定（生成 F0 取优化器实测值，底模范围取 bank 抽样）
        synth_params = calibrate_synth_params(
            target_f0, float(opt.get("f0_generated") or 0.0),
            [float(f) for f in (opt.get("pitch") or {}).get("model_range") or [] if f > 0],
            corpus_seconds=sum(c.size / 16000 for c in clips),
        )
        log("info", f"交付态采样参数标定：noise_scale={synth_params['noise_scale']} "
                    f"noise_scale_w={synth_params['noise_scale_w']} "
                    f"length_scale={synth_params['length_scale']}（写入 ONNX metadata，"
                    "组包时同步进 config.yaml param）")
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
    ver = verify_model(out_onnx, frontend, encoder, target, speaker_id, model.sample_rate,
                       calibration=calibration, target_f0=target_f0)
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
    # 目标语料的实测电平作为交付态电平基准（clips 在作用域内，是目标音色的真声/仿音）
    ref_rms = float(np.sqrt(np.mean(np.square(np.concatenate(clips))))) if clips else 0.0
    delivery = _delivery_probe(final, frontend, int(speaker_id), ref_rms=ref_rms)
    if not delivery["ok"]:
        raise RuntimeError(
            "交付态多内容/多语速验证未通过（模型可能已损坏）："
            + "；".join(delivery["problems"][:4])
        )
    log("info", f"交付态回归：{sum(1 for c in delivery['checks'] if c['ok'])}/"
                f"{len(delivery['checks'])} 项通过（{len(DELIVERY_TEXTS)} 句 × 3 种语速）")
    # ── 可懂度回验（N13）：拦"音区对上了但发音糊掉"的坏模型 ──
    intel = _intelligibility_probe(final, frontend, int(speaker_id), spec.get("data_dir"))
    if not intel.get("ok", True):
        raise RuntimeError("交付态可懂度回验未通过："
                           + "；".join(intel.get("problems", [])[:2]))
    if intel.get("checks"):
        log("info", f"可懂度回验：{len(intel['checks'])} 句合成音频经 ASR 还原比对通过")
    preview_ids = frontend(preview_text)
    preview = final.synth(preview_ids, speaker_id, noise_scale=0.667, noise_scale_w=0.8)
    preview_path = save_wav(work_dir / f"preview-{voice_code}.wav", preview, final.sample_rate)

    # ── finetune 裁定终审：音区 + 相似度双门槛 ─────────────────
    # 音区（F0）只说明"音高对上了"，不说明"音色像不像"。交付态复验给出了
    # 合成声纹对目标声纹的校准 z 分数（随机配对 mu≈0，adapt 路线以 z≥3 为
    # "实质改善"）；这里取 2.5 为达标线。裁定不达标就如实降级 —— 注意措辞：
    # 前端 verdictOk 以「均已达目标」为成功词，非成功裁定里不能出现该子串。
    verdict = opt.get("verdict", "")
    similarity_z: float | None = None
    if mode == "finetune" and ver.get("loadable") and ver.get("z") is not None:
        similarity_z = float(ver["z"])
        pitch_opt = opt.get("pitch") or {}
        if pitch_opt.get("reachable") and similarity_z >= 2.5:
            verdict = "微调完成，音区与音色均已达目标"
        elif pitch_opt.get("reachable"):
            verdict = (f"微调完成，音区达标但音色相似度不足（z={similarity_z:.2f}，"
                       f"达标线 2.5）—— 增加语料（提高转译档位）或换更接近的参考音频")
        else:
            verdict = f"{verdict}；音色相似度 z={similarity_z:.2f}"
        log("info" if "均已达目标" in verdict else "warn",
            f"交付态相似度：z={similarity_z:.2f}"
            f"（cos={float(ver.get('cosine') or 0):.4f}，达标线 2.5）")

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
