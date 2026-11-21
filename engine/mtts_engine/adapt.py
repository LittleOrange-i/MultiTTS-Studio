"""声纹适配：在底模的 174 个说话人张成的空间里，求出最贴近参考音频的第 175 个音色。

这是一个**真实的优化问题**，不是"挑一个最像的 sid 交差"：
1. 用底模为每个 sid 合成同一句校准文本，提取声纹 → 得到 (emb_g 行, 声纹) 成对样本；
2. 用参考音频的声纹做目标，先取余弦最高的 K 个 sid 作为基；
3. 在这 K 个基的凸组合上做黑盒优化，每一轮都**真的合成一遍音频、真的算一次声纹余弦**，
   目标函数就是最终用户听到的东西；
4. 允许在最优组合附近做小扰动跳出凸包，取实测最优解；
5. 把该说话人向量烘焙成第 175 行。

诚实边界：这仍是"在底模音色空间里找最贴近的点"，不是零样本语音克隆。
相似度上限由 AISHELL3 底模决定；要突破上限必须走 `finetune` 微调路线。
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import numpy as np

from .metrics import (
    BankCalibration,
    calibrate_from_bank,
    f0_median,
    pitch_report,
    semitones,
)
from .speaker import SpeakerEncoder
from .util import log, progress, sha256_file
from .vits import TextFrontend, VitsModel

CALIB_SENTENCES = [
    "百川东到海 何时复西归 少壮不努力 老大徒伤悲",
    "今天天气很好 我们一起去公园散步 顺便买点水果",
    "科学技术是第一生产力 学习让我们不断进步",
]


def _unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / max(n, 1e-8)


def _cos(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-8))


def target_embedding(encoder: SpeakerEncoder, clips: list[np.ndarray], sr: int,
                     model_sr: int) -> tuple[np.ndarray, int]:
    """多片段时长加权平均，得到稳健的目标声纹。"""
    embs, weights = [], []
    for c in clips:
        if c.size < sr * 0.5:
            continue
        embs.append(encoder.embed(c, sr, model_sr=model_sr))
        weights.append(c.size / sr)
    if not embs:
        raise RuntimeError("参考音频里没有足够的有效人声片段")
    v = np.average(np.stack(embs, 0), axis=0, weights=np.asarray(weights, np.float32))
    return _unit(np.asarray(v, np.float32)), len(embs)


def build_bank(model: VitsModel, frontend: TextFrontend, encoder: SpeakerEncoder,
               cache_dir: str | Path, calib_index: int = 0,
               force: bool = False) -> tuple[np.ndarray, list[int], dict]:
    """为每个底模说话人合成校准句并提取声纹。结果按底模+编码器+句子缓存。"""
    ids = frontend(CALIB_SENTENCES[calib_index])
    key = hashlib.sha256(
        f"{sha256_file(model.path)}|{encoder.kind}|{encoder.dim}|{calib_index}|"
        f"{','.join(map(str, ids))}".encode()
    ).hexdigest()[:20]
    cdir = Path(cache_dir)
    cdir.mkdir(parents=True, exist_ok=True)
    cache = cdir / f"bank-{key}.npz"

    if cache.is_file() and not force:
        d = np.load(cache)
        log("info", f"复用已缓存的 {d['W'].shape[0]} 个底模声纹（{cache.name}）")
        return d["W"], ids, {"cached": True, "cache": str(cache)}

    n = model.n_speakers
    W = np.zeros((n, encoder.dim), np.float32)
    t0 = time.time()
    # n 是**底模内置**的说话人槽位数（AISHELL3 底模为 174；微调新增的第 175 个
    # 说话人在导出时才烘焙进去，不在本库里）。这个数字只由底模决定，与本次
    # 音色、语料无关，也不是写死的常量 —— 换底模（如 16kHz 备选）会自动变化。
    # 用途仅限本地构建期的声纹校准/检索（z 分数分布 + 最相似 sid 热启动），
    # 不进离线包，因此它的大小不会影响包内容或包体积。
    log("info", f"底模内置说话人数：{n}（声纹库将逐个采样这 {n} 个音色）")
    for sid in range(n):
        wav = model.synth(ids, sid, noise_scale=0.0, noise_scale_w=0.0)
        W[sid] = encoder.embed(wav, model.sample_rate, model_sr=model.sample_rate)
        if sid % 10 == 0 or sid == n - 1:
            progress(sid + 1, n, f"正在建立底模声纹库 {sid + 1}/{n}（底模内置说话人）")
    np.savez_compressed(cache, W=W, ids=np.asarray(ids, np.int64))
    log("info", f"声纹库建立完成：{n} 个说话人，耗时 {time.time()-t0:.1f}s")
    return W, ids, {"cached": False, "cache": str(cache), "seconds": round(time.time() - t0, 1)}


def optimize_speaker(
    model: VitsModel,
    frontend: TextFrontend,
    encoder: SpeakerEncoder,
    W: np.ndarray,
    target: np.ndarray,
    *,
    calib_index: int = 0,
    top_k: int = 8,
    iterations: int = 140,
    seed: int = 20261106,
    target_f0: float = 0.0,
    calibration: BankCalibration | None = None,
) -> dict:
    """黑盒优化：每次候选都真合成、真比对声纹。

    ## 与旧版的三处关键差别

    1. **目标从原始余弦改为校准 z 分数**（见 `metrics.py`）：
       底模内部随意两人也有 0.9058 余弦，原始余弦的动态范围只有约 0.05，
       优化器在没有梯度的地方乱爬。改用 z 分数后，"比平均配对更相似多少"
       才是真正被优化的量。
    2. **把基频纳入目标**：底模 F0 上限实测约 272 Hz，参考音频常在其外；
       音高对不上时无论声纹多"像"听起来都是别人。有 `target_f0` 时按半音差惩罚。
    3. **如实报告达标情况**：返回 `calibration` / `pitch` / `verdict`，
       不再用一个没有意义的 0.9274 冒充"很像"。
    """
    rng = np.random.default_rng(seed)
    ids = frontend(CALIB_SENTENCES[calib_index])
    E = model.table.astype(np.float32)
    cal = calibration or calibrate_from_bank(W)

    # 底模自身 F0 范围（抽样，用于判定参考音频是否在能力内）
    probe_sids = list(range(0, model.n_speakers, max(1, model.n_speakers // 12)))
    model_f0s = []
    for sid in probe_sids:
        w = model.synth(ids, sid, noise_scale=0.0, noise_scale_w=0.0)
        f = f0_median(w, model.sample_rate)
        if f > 0:
            model_f0s.append(f)
    model_best_f0 = max(model_f0s) if model_f0s else 0.0

    sims = W @ target
    order = np.argsort(-sims)
    baseline_sid = int(order[0])
    baseline_cos = float(sims[baseline_sid])
    top = np.asarray(order[: min(top_k, len(order))], dtype=int)
    Ek = E[top]

    # 线性代理解（在声纹空间里逼近目标），作为优化的起点之一
    try:
        from scipy.optimize import minimize
        Wk = W[top]

        def proxy_loss(a):
            return float(np.sum((Wk.T @ a - target) ** 2))

        r = minimize(proxy_loss, np.full(len(top), 1 / len(top)),
                     bounds=[(0.0, 1.0)] * len(top),
                     constraints=[{"type": "eq", "fun": lambda a: np.sum(a) - 1}],
                     method="SLSQP", options={"maxiter": 200, "ftol": 1e-9})
        proxy_a = np.clip(r.x, 0, None)
        proxy_a = proxy_a / max(proxy_a.sum(), 1e-8)
    except Exception:  # noqa: BLE001
        proxy_a = np.full(len(top), 1 / len(top), np.float32)

    eval_cache: dict[bytes, tuple[float, float, float]] = {}
    pitch_weight = 0.35 if target_f0 > 0 else 0.0

    def evaluate(alpha: np.ndarray, jitter: np.ndarray | None = None,
                 row_direct: np.ndarray | None = None):
        """返回 (综合分, 余弦, F0)。综合分 = z 分数 - 音高惩罚。

        `row_direct` 给定时直接用它当说话人向量（用于评估底模原始 sid 行）。
        """
        if row_direct is not None:
            row = np.asarray(row_direct, np.float32).reshape(-1)
            if jitter is not None:
                row = (row + jitter).astype(np.float32)
        else:
            alpha = np.clip(np.asarray(alpha, np.float64), 0, None)
            alpha = alpha / max(alpha.sum(), 1e-8)
            row = (alpha @ Ek).astype(np.float32)
            if jitter is not None:
                row = (row + jitter).astype(np.float32)
        ck = np.ascontiguousarray(row, np.float32).tobytes()
        if ck in eval_cache:
            return eval_cache[ck]
        wav = model.synth_with_row(ids, row, noise_scale=0.0, noise_scale_w=0.0)
        if wav.size < model.sample_rate * 0.2:
            return (-99.0, -1.0, 0.0)
        emb = encoder.embed(wav, model.sample_rate, model_sr=model.sample_rate)
        cos = _cos(emb, target)
        z = cal.z(cos)
        f0 = 0.0
        if pitch_weight > 0:
            f0 = f0_median(wav, model.sample_rate)
            if f0 > 0:
                # 半音差惩罚：差 2 个半音以内几乎不罚，超出线性加重
                st = abs(semitones(f0, target_f0))
                z -= pitch_weight * max(0.0, st - 2.0)
        eval_cache[ck] = (z, cos, f0)
        return eval_cache[ck]

    # 候选池：单 sid、均匀组合、代理解、Dirichlet 随机组合
    candidates: list[np.ndarray] = [np.eye(len(top))[i] for i in range(len(top))]
    candidates.append(np.full(len(top), 1 / len(top)))
    candidates.append(proxy_a)
    candidates.extend(rng.dirichlet(np.full(len(top), 0.7), size=max(24, iterations // 4)))

    baseline_z, baseline_cos0, baseline_f0 = evaluate(None, row_direct=E[baseline_sid])
    best_z, best_row = baseline_z, E[baseline_sid].copy()
    best_cos, best_f0 = baseline_cos0, baseline_f0
    best_alpha, best_desc = None, f"sid={baseline_sid}"
    total = len(candidates) + iterations
    for i, a in enumerate(candidates):
        z, cos, f0 = evaluate(a)
        a_norm = np.clip(np.asarray(a, np.float64), 0, None)
        a_norm = a_norm / max(a_norm.sum(), 1e-8)
        if z > best_z:
            best_z, best_cos, best_f0, best_alpha = z, cos, f0, a_norm
            best_row = (a_norm @ Ek).astype(np.float32)
            best_desc = f"pool#{i}"
        if (i + 1) % 20 == 0:
            progress(i + 1, total, f"声纹适配：候选池 {i + 1}/{len(candidates)}（z={best_z:.2f}）")

    # 局部精修
    cur_alpha = best_alpha if best_alpha is not None else np.full(len(top), 1 / len(top))
    row_std = float(E.std())
    for it in range(iterations):
        decay = 1.0 - it / max(1, iterations)
        a = np.clip(cur_alpha + rng.normal(0, 0.35 * decay + 0.02, size=len(top)), 0, None)
        jitter = None
        if it % 4 == 0 and it > iterations // 4:
            jitter = rng.normal(0, row_std * 0.06 * decay, size=model.gin).astype(np.float32)
        z, cos, f0 = evaluate(a, jitter)
        if z > best_z:
            an = np.clip(np.asarray(a, np.float64), 0, None)
            an = an / max(an.sum(), 1e-8)
            row = (an @ Ek).astype(np.float32)
            if jitter is not None:
                row = (row + jitter).astype(np.float32)
            best_z, best_cos, best_f0, best_row, cur_alpha = z, cos, f0, row, an
            best_desc = f"iter#{it}"
        if (it + 1) % 20 == 0:
            progress(len(candidates) + it + 1, total,
                     f"声纹适配：局部精修 {it + 1}/{iterations}（z={best_z:.2f}）")

    pitch = pitch_report(target_f0, best_f0 or model_best_f0, model_f0s)
    pct = cal.percentile_of(best_cos)
    # 诚实裁定：z<3 视为没有实质改善
    if best_z >= 3.0 and pitch["reachable"]:
        verdict = "匹配良好"
    elif best_z >= 3.0:
        verdict = "音色接近但音区超出底模能力"
    elif pitch["reachable"]:
        verdict = "音区可用，但底模里没有足够接近的音色"
    else:
        verdict = "底模无法表达该音色（音区 + 相似度都不达标）"

    return {
        "row": best_row.astype(np.float32),
        "score": round(float(best_z), 3),
        "cosine": round(float(best_cos), 4),
        "baseline_sid": baseline_sid,
        "baseline_score": round(float(baseline_z), 3),
        "baseline_cosine": round(float(baseline_cos), 4),
        "improvement": round(float(best_z - baseline_z), 3),
        "percentile_vs_random_pair": round(float(pct), 1),
        "calibration": cal.describe(),
        "pitch": pitch,
        "f0_generated": round(float(best_f0), 1),
        "verdict": verdict,
        "top_sids": [int(x) for x in order[:10]],
        "top_cosines": [round(float(sims[x]), 4) for x in order[:10]],
        "evaluations": len(eval_cache),
        "best_from": best_desc,
    }


def verify_model(model_path: str | Path, frontend: TextFrontend, encoder: SpeakerEncoder,
                 target: np.ndarray, sid: int, sample_rate: int,
                 *, calibration: BankCalibration | None = None,
                 target_f0: float = 0.0) -> dict:
    """用**交付态** model.onnx（已烘焙）独立复验，杜绝"优化时用动态表、交付时对不上"。

    2026-11-21 复核轮（P2-2）：相似度终审不再建立在单句上 —— 单句长期平均谱
    受文本内容影响明显，finetune 探针的同源原则（单句 F0 方差 1.49~3.75 半音，
    见 finetune.py）对声纹同样成立。改为全部校准句逐句合成、各算余弦后取
    **中位数**再换算 z；f0/rms 同口径取中位数。个别句子未产出有效音频
    （静音/截断）不参与统计，全部失败时如实返回 loadable=False 交由调用方拦截。

    除余弦外还报告：校准 z 分数、百分位、生成音频的 F0 与音区差距 ——
    避免再用一个没有区分度的余弦冒充"匹配成功"。
    """
    s = VitsModel(model_path)
    # ── 多句取中位（2026-11-21 复核轮，P2-2）────────────────────────────
    # 全部校准句逐句合成，余弦/F0/RMS 各取中位数，压掉单句方差。
    coss: list[float] = []
    f0s: list[float] = []
    rmss: list[float] = []
    lens: list[int] = []
    for text in CALIB_SENTENCES:
        wav = s.synth(frontend(text), sid, noise_scale=0.0, noise_scale_w=0.0)
        if wav.size < sample_rate * 0.2:
            continue  # 该句没合成出有效音频（静音/截断），不参与统计
        emb = encoder.embed(wav, s.sample_rate, model_sr=s.sample_rate)
        coss.append(_cos(emb, target))
        f = f0_median(wav, s.sample_rate)
        if f > 0:
            f0s.append(f)
        rmss.append(float(np.sqrt((wav * wav).mean())))
        lens.append(int(wav.size))
    if not coss:
        # 全部校准句都没产出有效音频：rms=0 + loadable=False，
        # build.run_build 会以「交付态模型无法合成有效语音」拦截
        return {
            "n_speakers": s.n_speakers,
            "sample_rate": s.sample_rate,
            "cosine": 0.0,
            "waveform_len": 0,
            "rms": 0.0,
            "f0": 0.0,
            "loadable": False,
        }
    cos = float(np.median(coss))
    f0 = float(np.median(f0s)) if f0s else 0.0
    out = {
        "n_speakers": s.n_speakers,
        "sample_rate": s.sample_rate,
        "cosine": round(cos, 4),
        "waveform_len": int(lens[0]),
        "rms": round(float(np.median(rmss)), 5),
        "f0": round(float(f0), 1),
        "loadable": True,
        # 逐句余弦与参与统计的句数：交付 z 的方差证据，排障时可直接看
        "sentences": len(coss),
        "cosine_all": [round(c, 4) for c in coss],
    }
    if calibration is not None:
        out["z"] = round(calibration.z(cos), 3)
        out["percentile_vs_random_pair"] = round(calibration.percentile_of(cos), 1)
    if target_f0 > 0 and f0 > 0:
        out["pitch_gap_semitones"] = round(semitones(f0, target_f0), 2)
    return out
