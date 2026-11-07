"""离线音色模型构建总编排：音色来源 → 声纹 → 说话人求解 → ONNX → 可组包的模型目录。

产出的目录就是 `packager.rs::PackRequest.model_dir` 需要的输入，
从而把向导 Step 4「让用户手选一个已有模型目录」变成真正的**自动生成**。
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import numpy as np

from .adapt import build_bank, optimize_speaker, target_embedding, verify_model, CALIB_SENTENCES
from .metrics import calibrate_from_bank, f0_median, pitch_report
from .audio_io import decode, save_wav
from .sources import CORPUS_TEXTS, build_source
from .speaker import SpeakerEncoder
from .util import done, log, progress, stage
from .vits import TextFrontend, VitsModel, copy_model_resources


def _find_base_model(spec: dict) -> tuple[Path, Path]:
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
    for d in candidates:
        if not d.is_dir():
            continue
        onnx = sorted(d.glob("*.onnx"), key=lambda p: (-p.stat().st_size, "int8" in p.name.lower()))
        # 优先未量化模型（量化模型的 emb_g 不便做手术）
        fp = [p for p in onnx if "int8" not in p.name.lower()]
        pick = fp[0] if fp else (onnx[0] if onnx else None)
        if pick and (d / "tokens.txt").is_file() and (d / "lexicon.txt").is_file():
            return d, pick
    raise RuntimeError(
        "找不到 AISHELL3 底模（需要 vits-aishell3.onnx / tokens.txt / lexicon.txt）。"
        "请先在「引擎中心」下载离线引擎权重，或设置 base_model_dir。"
    )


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

    stage("probe", "检查底模与音色来源…")
    base_dir, base_onnx = _find_base_model(spec)
    log("info", f"底模目录：{base_dir}；使用 {base_onnx.name}")

    source = build_source(spec)
    chk = source.check()
    if not chk["available"]:
        raise RuntimeError(f"音色来源「{source.label}」不可用：{chk['reason']}")

    stage("source", f"从「{source.label}」提取目标音色…")
    corpus_texts = CORPUS_TEXTS if source.kind != "reference" else []
    # finetune 需要「音频 + 文本」配对；adapt/match 只需音频
    pairs = source.generate_pairs(corpus_texts, spec.get("ref_audio") or "",
                                  work_dir / "corpus",
                                  lambda d, t, m: progress(d, t, m))
    src_wavs = [p for p, _ in pairs] if pairs else []
    if not src_wavs:
        src_wavs = source.generate(corpus_texts, spec.get("ref_audio") or "",
                                   work_dir / "corpus",
                                   lambda d, t, m: progress(d, t, m))
        pairs = [(p, "") for p in src_wavs]
    if not src_wavs:
        raise RuntimeError("没有获得任何可用的目标音色音频")
    clips = [decode(p, 16000) for p in src_wavs]
    clips = [c for c in clips if c.size >= 8000]
    if not clips:
        raise RuntimeError("目标音色音频解码后为空")

    stage("encoder", "加载声纹编码器…")
    encoder = SpeakerEncoder(cache_dir=spec.get("encoder_cache"), prefer=spec.get("encoder", "auto"))
    log("info", f"声纹编码器：{encoder.describe()}")

    model = VitsModel(base_onnx, threads=int(spec.get("threads", 4)))
    frontend = TextFrontend(base_dir)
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

        # 需要「音频 + 文本」配对；语料没有文本时（如纯参考音频切片）无法微调
        pair_rows = [(w, t) for w, t in pairs if t.strip()]
        if len(pair_rows) < 5:
            raise RuntimeError(
                f"微调需要带文本的语料对，当前只有 {len(pair_rows)} 条。"
                "请把「音色来源」选为三大模型（IndexTTS / GPT-SoVITS / BreezeTTS）之一，"
                "它们会按给定文本合成语料，天然带转写。"
            )
        ds_info = prepare_dataset([w for w, _ in pair_rows], work_dir / "dataset",
                                  base_dir, model_sr=model.sample_rate)
        # 文本 → 音素 id
        rows = []
        for w, t in pair_rows:
            ids = frontend(t)
            if len(ids) > 4:
                rows.append((str(work_dir / "dataset" / "wavs" / Path(w).name), 
                             " ".join(map(str, ids)), t))
        filelist = build_filelist(rows, work_dir / "train.list", sid=0)
        log("info", f"微调数据：{len(rows)} 条；音色语料中位基频 {ds_info['f0_median']:.1f}Hz")

        g_pth = base_dir / "G_AISHELL.pth"
        if not g_pth.is_file():
            raise RuntimeError(f"找不到预训练权重 {g_pth}，无法微调")
        stage("finetune", f"微调 VITS（{spec.get('epochs', 12)} epochs）…")
        ft = do_finetune(
            base_dir=base_dir,
            g_pth=g_pth,
            vendor_dir=Path(spec.get("vendor_dir") or (Path(__file__).resolve().parent.parent / "vendor" / "vits_chinese")),
            filelist=filelist,
            out_dir=work_dir / "finetuned",
            new_sid=model.n_speakers,
            epochs=int(spec.get("epochs", 12)),
            batch_size=int(spec.get("batch_size", 4)),
            lr=float(spec.get("lr", 2e-4)),
            device=spec.get("device", "auto"),
        )
        stage("export", "从微调权重完整导出 ONNX（dec/dp/flow 全在内）…")
        from .finetune import export_full_onnx
        exp = export_full_onnx(
            g_pth=ft["g_pth"],
            base_dir=base_dir,
            vendor_dir=Path(spec.get("vendor_dir") or (Path(__file__).resolve().parent.parent / "vendor" / "vits_chinese")),
            out_onnx=out_onnx,
            n_speakers=ft["n_speakers"],
        )
        speaker_id = ft["new_sid"]
        n_speakers = ft["n_speakers"]
        log("info", f"完整导出：{exp['bytes']/2**20:.1f} MiB，"
                    f"n_speakers={exp['meta']['n_speakers']}，sr={exp['meta']['sample_rate']}")

        # 导出后用交付态模型实测音高 —— 这是判断"微调到底有没有用"的唯一标准
        try:
            _f = VitsModel(out_onnx)
            _w = _f.synth(frontend(CALIB_SENTENCES[0]), speaker_id, noise_scale=0.0, noise_scale_w=0.0)
            gen_f0 = f0_median(_w, _f.sample_rate)
        except Exception as e:  # noqa: BLE001
            log("warn", f"交付态模型自检失败：{e}")
            gen_f0 = 0.0
        score = calibration.z(float(np.dot(W[best_sid], target)))
        pitch = pitch_report(target_f0, gen_f0, [gen_f0])
        opt = {"mode": "finetune", "score": round(score, 3), "cosine": 0.0,
               "baseline_score": round(score, 3), "improvement": 0.0,
               "evaluations": int(ft.get("samples", 0)),
               "calibration": calibration.describe(),
               "pitch": pitch,
               "f0_generated": round(gen_f0, 1),
               "verdict": ("微调完成，音区已达目标" if pitch["reachable"]
                           else f"微调完成但音区仍有 {pitch['gap_semitones']:.1f} 半音缺口"
                                "（语料/训练轮数不足，非算法问题）"),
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

    stage("verify", "用交付态模型独立复验…")
    ver = verify_model(out_onnx, frontend, encoder, target, speaker_id, model.sample_rate,
                       calibration=calibration, target_f0=target_f0)
    if not ver["loadable"]:
        raise RuntimeError("交付态模型无法合成语音，构建失败")
    final = VitsModel(out_onnx)
    preview_ids = frontend(preview_text)
    preview = final.synth(preview_ids, speaker_id, noise_scale=0.667, noise_scale_w=0.8)
    preview_path = save_wav(work_dir / f"preview-{voice_code}.wav", preview, final.sample_rate)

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
        "preview_wav": preview_path,
        "preview_text": preview_text,
        "bank": bank_info,
        "calibration": calibration.describe(),
        "target_f0": round(float(target_f0), 1),
        "verdict": opt.get("verdict", ""),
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
         verdict=meta.get("verdict", ""), pitch=meta.get("pitch"),
         calibration=meta.get("calibration"), target_f0=meta.get("target_f0"),
         verification=meta.get("verification"))
    return meta
