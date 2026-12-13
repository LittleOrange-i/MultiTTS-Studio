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
    ltas_bands,
    ltas_distance,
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
    """为每个底模说话人合成校准句并提取声纹 + F0。结果按底模+编码器+句子缓存。

    2026-11-27 声学审计补的第二维度 **F0**：实测「试听样例像、交付包不像」
    的主要声学差距就在基频（克隆 237Hz vs 交付 209Hz，参考 235Hz）。
    此前库只存声纹余弦，候选池检索完全看不到 F0 —— 池外永远挑不进
    音区匹配的说话人。库建立时顺手对同一份合成波测 yin（每句几十毫秒，
    总成本可忽略），说话人表从此带 (声纹, F0) 双索引。
    """
    ids = frontend(CALIB_SENTENCES[calib_index])
    # 键加 v2 后缀：新增 f0s 字段（旧缓存没有）；前端契约修复后校准句的
    # token 序列也变了，旧缓存本来就不会命中 —— 双保险。
    key = hashlib.sha256(
        (f"{sha256_file(model.path)}|{encoder.kind}|{encoder.dim}|{calib_index}|"
         f"{','.join(map(str, ids))}|v2-f0").encode()
    ).hexdigest()[:20]
    cdir = Path(cache_dir)
    cdir.mkdir(parents=True, exist_ok=True)
    cache = cdir / f"bank-{key}.npz"

    if cache.is_file() and not force:
        d = np.load(cache)
        f0s = d["f0s"] if "f0s" in d else np.zeros(d["W"].shape[0], np.float32)
        # melo 系缓存带 sids（bank 行号 → 底模真实 sid）；旧缓存按恒等映射回退
        bank_sids = ([int(x) for x in d["sids"]] if "sids" in d
                     else list(range(d["W"].shape[0])))
        log("info", f"复用已缓存的 {d['W'].shape[0]} 个底模声纹（{cache.name}）")
        return d["W"], ids, {"cached": True, "cache": str(cache),
                              "f0s": [round(float(f), 1) for f in f0s],
                              "sids": bank_sids}

    n = model.n_speakers
    # melo 系（metadata 带 speaker_id）：n_speakers=1 但真实训练音色在
    # speaker_id 指向的行（emb_g 是 256 行训练表、只训了 ZH 一行）——全表
    # 按 0..n-1 采样会合成未训练行（静音/噪声），声纹库被垃圾行污染后
    # 凸组合随之报废。有 speaker_id 时只采真实行。
    try:
        real_sid = int(model.meta.get("speaker_id", ""))
    except (TypeError, ValueError):
        real_sid = None
    sids = ([real_sid] if (real_sid is not None and 0 <= real_sid < max(n, real_sid + 1))
            else list(range(n)))
    W = np.zeros((len(sids), encoder.dim), np.float32)
    f0s = np.zeros(len(sids), np.float32)
    t0 = time.time()
    # n 是**底模内置**的说话人槽位数（AISHELL3 底模为 174；微调新增的第 175 个
    # 说话人在导出时才烘焙进去，不在本库里）。这个数字只由底模决定，与本次
    # 音色、语料无关，也不是写死的常量 —— 换底模（如 16kHz 备选）会自动变化。
    # 用途仅限本地构建期的声纹校准/检索（z 分数分布 + 最相似 sid 热启动），
    # 不进离线包，因此它的大小不会影响包内容或包体积。
    log("info", f"底模内置说话人数：{n}（声纹库采样 {sids if len(sids) <= 8 else '全表'}）")
    for i, sid in enumerate(sids):
        wav = model.synth(ids, sid, noise_scale=0.0, noise_scale_w=0.0)
        W[i] = encoder.embed(wav, model.sample_rate, model_sr=model.sample_rate)
        f0s[i] = f0_median(wav, model.sample_rate)
        if i % 10 == 0 or i == len(sids) - 1:
            progress(i + 1, len(sids), f"正在建立底模声纹库 {i + 1}/{len(sids)}（底模内置说话人）")
    np.savez_compressed(cache, W=W, ids=np.asarray(ids, np.int64), f0s=f0s,
                        sids=np.asarray(sids, np.int64))
    log("info", f"声纹库建立完成：{len(sids)} 个说话人，耗时 {time.time()-t0:.1f}s")
    return W, ids, {"cached": False, "cache": str(cache), "seconds": round(time.time() - t0, 1),
                    "f0s": [round(float(f), 1) for f in f0s],
                    "sids": sids}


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
    bank_f0s: np.ndarray | None = None,
    target_ltas: np.ndarray | None = None,
    delivery_params: dict | None = None,
    asr_data_dir: str | Path | None = None,
    bank_sids: list[int] | None = None,
) -> dict:
    """黑盒优化：每次候选都真合成、真比对声纹。

    ## 与旧版的关键差别

    1. **目标从原始余弦改为校准 z 分数**（见 `metrics.py`）：
       底模内部随意两人也有 0.9058 余弦，原始余弦的动态范围只有约 0.05，
       优化器在没有梯度的地方乱爬。改用 z 分数后，"比平均配对更相似多少"
       才是真正被优化的量。
    2. **把基频纳入目标**：音高对不上时无论声纹多"像"听起来都是别人。
    3. **如实报告达标情况**：返回 `calibration` / `pitch` / `verdict`。

    ## 2026-11-27 声学审计后的三处修正（「试听样例像、交付包不像」根因）

    实测（hh/theresa）：克隆语料 F0=237Hz（参考 235，Δ0.15 半音）听感像；
    交付行 F0=209Hz（Δ2.0 半音）听感不像；而声纹余弦反而说交付行更像
    （0.9886 vs 0.9735）—— 余弦对感知相似是盲的，同一个人换句的余弦
    波动（0.987~0.996）与目标间距同量级，单句搜索在噪声里排序。修正：

    1. **候选池并入 F0 匹配集**（`bank_f0s`）：旧池只按余弦取 top-k，
       音区匹配的说话人（实测 sid 616：F0=233Hz/Δ0.18st，但余弦排名靠外）
       永进不了池；
    2. **F0 惩罚提前、加重**：旧版 0.35 权重 + 2 半音死区（实测优化器就
       停在死区边上）；现在 1.0 权重 + 0.5 半音死区（0.5st≈人耳 JND）；
    3. **交付口径重排**：搜索期用 ns=0 单句快评，决赛候选在**交付参数**
       （手机真正用的 noise_scale）× 3 句 × 3 抽签下按
       `z − F0惩罚 − LTAS惩罚` 择优 —— 搜索优化的与用户听到的是同一口径，
       同时消除单句文本过拟合。`target_ltas` 给定才启用 LTAS 项。
    """
    rng = np.random.default_rng(seed)
    ids = frontend(CALIB_SENTENCES[calib_index])
    E = model.table.astype(np.float32)
    cal = calibration or calibrate_from_bank(W)
    # bank 行号 → 底模真实 sid 的映射：melo 系 bank 只采真实训练行（行 0 =
    # speaker_id 指向的行），下游「按 bank 行号取 E 行 / 按 sid 合成」必须经
    # 它翻译；theresa 系 bank 覆盖全表，恒等映射行为不变。
    bank_sids = list(bank_sids) if bank_sids else list(range(W.shape[0]))
    # 单音色底模（melo zh_en 等）没有可搜索的音色空间：凸组合仍是那一行，
    # 优化结果只能是底模本人。旧实现会「成功」产出底模原声包，用户以为
    # 做成了克隆（2026-12-11 审计：best_from=rerank:cos:sid1、improvement=0）。
    # 这里如实拒绝，把选择权交给调用方（微调路线 / 换多说话人底模）。
    if len(W) < 2:
        raise RuntimeError(
            f"底模声纹库只有 {len(W)} 个训练音色，声纹适配（adapt）没有可搜索的"
            "音色空间，产物只会是底模本人。请改用微调（finetune）路线，或换用"
            "多说话人底模（theresa / fanchen-C 等）。")

    # 底模自身 F0 范围：优先用声纹库自带的逐 sid F0（build_bank v2，全量）；
    # 旧缓存没有时退回抽样（12 sid）。
    if bank_f0s is not None and len(bank_f0s) >= W.shape[0]:
        model_f0s = [float(f) for f in bank_f0s[: W.shape[0]] if f > 0]
    else:
        probe_sids = bank_sids[: max(1, min(12, len(bank_sids)))]
        model_f0s = []
        for sid in probe_sids:
            w = model.synth(ids, int(sid), noise_scale=0.0, noise_scale_w=0.0)
            f = f0_median(w, model.sample_rate)
            if f > 0:
                model_f0s.append(f)
    model_best_f0 = max(model_f0s) if model_f0s else 0.0

    sims = W @ target
    order = np.argsort(-sims)
    baseline_sid = int(order[0])
    baseline_cos = float(sims[baseline_sid])
    # ── 候选池：余弦 top-k ∪ F0 匹配 top-k（2026-11-27）────────────
    # 余弦池之外并入「音区与参考最近的说话人」：实测音区匹配者（sid 616）
    # 余弦排名靠外，旧池根本容不下它；没有 F0 索引时退回纯余弦池。
    pool = [int(x) for x in order[: min(top_k, len(order))]]
    f0_matched: list[int] = []
    if target_f0 > 0 and bank_f0s is not None and len(bank_f0s) >= W.shape[0]:
        gaps = np.array([abs(semitones(float(f), target_f0)) if f > 0 else 99.0
                         for f in bank_f0s[: W.shape[0]]])
        f0_order = np.argsort(gaps)
        for sid in f0_order[: min(top_k, len(f0_order))]:
            f0_matched.append(int(sid))
            if int(sid) not in pool:
                pool.append(int(sid))
    top = np.asarray(pool, dtype=int)
    # ⚠️ top 是**bank 行号**，不是模型 sid：melo 系 bank 只采 speaker_id 指向
    # 的真实行（bank_sids=[1]），直接 E[top] 会取到未训练行 0。所有「按行号
    # 取 E 行」的地方都必须经 bank_sids 翻译（2026-12-11 审计修复）。
    Ek = E[[int(bank_sids[int(i)]) for i in top]]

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
    # F0 惩罚（2026-11-27 声学修正）：1.0 权重 + 0.5 半音死区（≈JND）。
    # 旧版 0.35 权重 + 2 半音死区 —— 实测优化器就停在死区边上（交付行差
    # 2.02 半音），而 2 半音的基频差已足以听成「另一个人」。
    pitch_weight = 1.0 if target_f0 > 0 else 0.0
    F0_DEADBAND_ST = 0.5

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
                # 半音差惩罚：0.5 半音死区（JND）内不罚，之后线性加重
                st = abs(semitones(f0, target_f0))
                z -= pitch_weight * max(0.0, st - F0_DEADBAND_ST)
        eval_cache[ck] = (z, cos, f0)
        return eval_cache[ck]

    # 候选池：单 sid、均匀组合、代理解、Dirichlet 随机组合
    candidates: list[np.ndarray] = [np.eye(len(top))[i] for i in range(len(top))]
    candidates.append(np.full(len(top), 1 / len(top)))
    candidates.append(proxy_a)
    candidates.extend(rng.dirichlet(np.full(len(top), 0.7), size=max(24, iterations // 4)))

    baseline_z, baseline_cos0, baseline_f0 = evaluate(
        None, row_direct=E[bank_sids[baseline_sid]])
    # best_row 初值同样必须用**真实 sid 行**：旧实现 E[baseline_sid] 在 melo
    # 上等于未训练行 0，若后续没有候选超过 baseline，烘焙进去的就是垃圾行。
    best_z, best_row = baseline_z, E[bank_sids[baseline_sid]].copy()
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

    # ── 交付口径重排（2026-11-27 声学审计；同日第三轮加固）────────────
    # 搜索期用 ns=0 单句快评（成本可控）；但用户听到的是交付参数（
    # noise_scale>0 随机采样）下的多句合成。声纹余弦对感知相似有盲区
    # （实测克隆 cos 0.974 听感像、交付行 cos 0.989 听感不像），重排把
    # F0 半音差与 1/3 倍频程 LTAS 谱形差显式计入。
    #
    # 第三轮加固（真实构建 voice_mwyds1bx 暴露）：
    # 1. **F0 罚 1.0 → 2.0**：旧权重下余弦盲区指标（z 噪声 ±1）的微小优势
    #    就能压过 1.58 半音的 F0 罚（实测 uniform 组合行胜出 → 发音糊化 →
    #    CER 0.47 终审拦截，整场 21 分钟白跑）。基频差 >1.5 半音是「换了
    #    个人」的听感判据，余弦在 z 噪声内不可能合法补偿它；2.0 权重使
    #    ΔF0>1.5st 的候选必须多拿 2+ z 余弦优势才能翻盘 —— 事实硬约束。
    # 2. **可懂度硬门**：决赛候选在交付参数下合成 2 句送 ASR，CER ≥ 0.40
    #    直接出局（离流形凸组合行的典型症状就是发音糊化；实测正常
    #    adapt 行 CER 0.0~0.26）。ASR 不就绪时跳过（终审回验仍会兑底）。
    # 3. **F0 匹配集竞引兑底**：旧缓存无 f0s 时，对余弦池 top 现测 F0
    #    （≤8 次合成）补建匹配集 —— F0 对齐不再依赖缓存版本。
    # 4. F0 匹配决赛名额 3 → 6：单句 ns=0 的 F0 索引与交付口径 3 句中位
    #    有 ±1 半音漂移（实测 sid616：索引 0.18st → 交付 1.36st），
    #    扩容保证漂移后仍有音区对齐者留在局内。
    rerank_report: list[dict] = []
    if delivery_params is not None:
        ns = float(delivery_params.get("noise_scale", 0.667))
        nsw = float(delivery_params.get("noise_scale_w", 0.8))
        lsd = float(delivery_params.get("length_scale", 1.0))
        rerank_ids = [frontend(t) for t in CALIB_SENTENCES]
        # 可懂度硬门：ASR 懒加载（就绪才启用；不就绪时终审回验兑底）
        _intel_rec = None
        _intel_texts = ["今天天气很好 我们一起去公园散步 顺便买点水果",
                        "你吃晚饭了没有？"]
        if asr_data_dir:
            try:
                from . import asr as _asr_mod
                _intel_rec = _asr_mod.try_load(asr_data_dir)
                if _intel_rec is None:
                    log("info", "ASR 未就绪：重排不带可懂度硬门（交付态回验仍会兑底）")
            except Exception as e:  # noqa: BLE001
                log("warn", f"重排 ASR 加载失败（硬门跳过）：{e}")
        _intel_ref_ids = [frontend(t) for t in _intel_texts]
        _intel_refs = []
        from .util import cer as _cer_fn, norm_zh as _norm_fn
        from .audio_io import resample as _rs
        for t in _intel_texts:
            r = _norm_fn(t)
            if r:
                _intel_refs.append(r)

        def _row_cer(row: np.ndarray) -> float | None:
            """交付参数下 2 句 CER 中位（可懂度硬门）；ASR 不可用返回 None。"""
            if _intel_rec is None or not _intel_ref_ids or not _intel_refs:
                return None
            from . import asr as _asr_mod
            cers: list[float] = []
            for rids, ref in zip(_intel_ref_ids, _intel_refs):
                try:
                    w = model.synth_with_row(rids, row, noise_scale=ns,
                                             noise_scale_w=nsw, length_scale=lsd)
                except Exception:  # noqa: BLE001
                    continue
                if w.size < model.sample_rate * 0.2:
                    continue
                w16 = _rs(np.asarray(w, np.float32), model.sample_rate, 16000)
                try:
                    hyp = _asr_mod.clean_text(_intel_rec.transcribe(w16))
                except Exception:  # noqa: BLE001
                    continue
                if not ref:
                    continue
                cers.append(_cer_fn(_norm_fn(hyp), ref))
            return float(np.median(cers)) if cers else None

        # F0 匹配集竞引兑底（第四轮修正）：旧缓存的 f0s 是 ns=0 口径；实测同一
        # 说话人 ns=0 与交付参数（ns=0.667）的 F0 可差 2~3.5 半音（温柔音色
        # sid601：索引 234.8Hz → 交付实测 273~284Hz）。旧的“现测兑底”用
        # ns=0 现测，和索引同错 —— 交件口径必须在交付参数下测，否则兑底等于
        # 没兑。默认改为交付参数 2 抽签中位（与重排评分同口径）。
        _f0_matched = list(f0_matched)
        if not _f0_matched and target_f0 > 0:
            _probe_f0: list[tuple[float, int]] = []
            for sid in order[: min(top_k, len(order))]:
                _pf: list[float] = []
                for _ in range(2):
                    w = model.synth(ids, int(bank_sids[sid]), noise_scale=ns,
                                    noise_scale_w=nsw, length_scale=lsd)
                    f = f0_median(w, model.sample_rate)
                    if f > 0:
                        _pf.append(f)
                if _pf:
                    _probe_f0.append((abs(semitones(float(np.median(_pf)), target_f0)), int(sid)))
            _probe_f0.sort()
            _f0_matched = [sid for _, sid in _probe_f0[: min(top_k, len(_probe_f0))]]
            if _f0_matched:
                log("info", "声纹库无 F0 索引（旧缓存）：已在交付参数下现测补建 F0 匹配集")

        def _deliver_score(row: np.ndarray) -> tuple[float, dict]:
            """交付口径评分：余弦 z − 2·F0罚 − LTAS罚 − CER罚。

            2026-11-27 第四轮修正（voice_mwygjc48 实测暴露）：旧版把 3 句 × 3
            抽签的 F0 半音差**合并取中位数** —— 中位数会把「试听句高 3.4 半音、
            诗句达标」的候选平均成 1.09st 看着合格。改为**逐句中位后取最差句**
            （per-text median → max）：任何一个常用句明显跑调都不该被其他句
            摊平，这是听感硬约束，与第三轮“F0 罚 2.0”同一哲学的细化。
            """
            zs, lts, fzs = [], [], []
            gap_by_text: list[float] = []
            for rids in rerank_ids:
                text_f0s: list[float] = []
                for _ in range(3):
                    try:
                        w = model.synth_with_row(rids, row, noise_scale=ns,
                                                 noise_scale_w=nsw, length_scale=lsd)
                    except Exception:  # noqa: BLE001 —— 个别抽签失败不计入中位数
                        continue
                    if w.size < model.sample_rate * 0.2:
                        continue
                    emb = encoder.embed(w, model.sample_rate, model_sr=model.sample_rate)
                    zs.append(cal.z(_cos(emb, target)))
                    f = f0_median(w, model.sample_rate)
                    if f > 0:
                        fzs.append(f)
                        text_f0s.append(f)
                    if target_ltas is not None:
                        ld = ltas_distance(ltas_bands(w, model.sample_rate), target_ltas)
                        if np.isfinite(ld):
                            lts.append(ld)
                if text_f0s and target_f0 > 0:
                    gap_by_text.append(abs(semitones(float(np.median(text_f0s)), target_f0)))
            if not zs:
                return -99.0, {}
            z = float(np.median(zs))
            # F0 差取「最差句」而非全体中位（见 docstring：中位数会摊平单句分叉）
            st = float(max(gap_by_text)) if gap_by_text else 0.0
            lt = float(np.median(lts)) if lts else float("nan")
            f0_hz = float(np.median(fzs)) if fzs else 0.0
            cer_v = _row_cer(row)
            # 可懂度硬门：发音糊化的离流形行直接出局（CER≥0.40）
            if cer_v is not None and cer_v >= 0.40:
                return -998.0, {"z": round(z, 3), "gap_st": round(st, 2),
                                "ltas_db": (round(lt, 2) if np.isfinite(lt) else None),
                                "f0_hz": round(f0_hz, 1), "cer": round(cer_v, 3),
                                "rejected": "CER≥0.40（发音糊化，出局）"}
            # F0 罚 2.0（听感硬约束）+ LTAS 谱形项 + 可懂度轻罚
            score = z - 2.0 * max(0.0, st - F0_DEADBAND_ST) \
                - (0.25 * max(0.0, lt - 4.0) if np.isfinite(lt) else 0.0) \
                - (0.5 * cer_v if (cer_v is not None and cer_v > 0.2) else 0.0)
            return score, {"z": round(z, 3), "gap_st": round(st, 2),
                           "ltas_db": (round(lt, 2) if np.isfinite(lt) else None),
                           "f0_hz": round(f0_hz, 1),
                           "cer": (round(cer_v, 3) if cer_v is not None else None)}

        finals: list[tuple[str, np.ndarray]] = []
        seen_keys: set[bytes] = set()

        def _add_final(tag: str, row: np.ndarray) -> None:
            r = np.asarray(row, np.float32).reshape(-1)
            k = np.ascontiguousarray(r).tobytes()
            if k in seen_keys:
                return
            seen_keys.add(k)
            finals.append((tag, r))

        _add_final(f"search:{best_desc}", best_row)
        _add_final(f"cos-top:sid{baseline_sid}", E[baseline_sid])
        # 决赛代表按**来源**分别取（2026-11-27 修正）：池顺序是余弦集在前、
        # F0 匹配集追加在后，旧写法 top[:6] 会把 F0 匹配者永远挡在决赛外
        # （实测 sid 616 就这样被漏掉）。两类各取前 3。
        cos_pool = [int(x) for x in order[: min(top_k, len(order))]]
        for sid in cos_pool[:3]:
            _add_final(f"cos:sid{int(bank_sids[sid])}", E[bank_sids[sid]])
        # F0 匹配决赛名额 6（第三轮）：单句索引 → 交付口径有 ±1 半音漂移，
        # 3 个名额不够覆盖漂移后仍对齐者
        for sid in _f0_matched[:6]:
            _add_final(f"f0:sid{int(bank_sids[sid])}", E[bank_sids[sid]])
        _add_final("pool:uniform", (np.eye(len(top)).mean(axis=0) @ Ek).astype(np.float32))
        if proxy_a is not None and len(proxy_a) == len(top):
            _add_final("pool:proxy", (proxy_a @ Ek).astype(np.float32))
        # ── 混合行竞引（2026-11-27 第四轮新增）──
        # 实测温柔音色（voice_mwygjc48）：余弦 top（sid564/381）在交付参数下
        # F0 都落在 214~232Hz（偏低），F0 匹配集余弦都在 0.982~0.984（随机水平）
        # —— 两类候选互补但互不重叠。而 timbre近×音区对的**混合行**实测能
        # 同时保住两端（0.7*564+0.3*601：F0 247Hz、cos 0.9818；旧口径这条
        # 永远进不了决赛，只能靠搜索运气碰到）。把「余弦代表 × F0 代表」的
        # 二元混合行作为常规竞引加入：搜索靠爬山爬不到这种结构化组合。
        for cos_sid in cos_pool[:2]:
            for f0_sid in _f0_matched[:3]:
                if int(f0_sid) == int(cos_sid):
                    continue
                _add_final(f"mix:{cos_sid}+{f0_sid}",
                           (0.7 * E[int(cos_sid)] + 0.3 * E[int(f0_sid)]).astype(np.float32))
        best_score = -1e9
        for tag, row in finals:
            sc, diag = _deliver_score(row)
            rerank_report.append({"candidate": tag, "score": round(sc, 3), **diag})
            if sc > best_score:
                best_score = sc
                rerank_best = (tag, row, diag)
        if rerank_report:
            rerank_report.sort(key=lambda r: -r["score"])
            tag, row, diag = rerank_best
            if not np.array_equal(row, best_row):
                log("info", f"交付口径重排：{tag} 胜出（score={best_score:.3f}，"
                            f"z={diag.get('z')}，ΔF0={diag.get('gap_st')}st，"
                            f"LTAS={diag.get('ltas_db')}dB）—— 搜索最优行"
                            f"（z 口径 {best_z:.2f}）被替换")
                best_row = row.astype(np.float32)
            # 重排后重测一次 ns=0 口径的 z/cos/F0，供结果字段一致
            z0, cos0, f00 = evaluate(None, row_direct=best_row)
            best_z, best_cos, best_f0 = z0, cos0, f00
            best_desc = f"rerank:{tag}"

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
        "top_sids": [int(bank_sids[int(x)]) for x in order[:10]],
        "top_cosines": [round(float(sims[x]), 4) for x in order[:10]],
        "evaluations": len(eval_cache),
        "best_from": best_desc,
        # 交付口径重排诊断（候选/得分/F0 差/LTAS 差）：谁胜出、为什么，可审计
        "rerank": rerank_report[:8],
    }


def verify_model(model_path: str | Path, frontend: TextFrontend, encoder: SpeakerEncoder,
                 target: np.ndarray, sid: int, sample_rate: int,
                 *, calibration: BankCalibration | None = None,
                 target_f0: float = 0.0,
                 synth_params: dict | None = None,
                 provider: str = "auto") -> dict:
    """用**交付态** model.onnx（已烘焙）独立复验，杜绝"优化时用动态表、交付时对不上"。

    2026-11-21 复核轮（P2-2）：相似度终审不再建立在单句上 —— 单句长期平均谱
    受文本内容影响明显，finetune 探针的同源原则（单句 F0 方差 1.49~3.75 半音，
    见 finetune.py）对声纹同样成立。改为全部校准句逐句合成、各算余弦后取
    **中位数**再换算 z；f0/rms 同口径取中位数。个别句子未产出有效音频
    （静音/截断）不参与统计，全部失败时如实返回 loadable=False 交由调用方拦截。

    除余弦外还报告：校准 z 分数、百分位、生成音频的 F0 与音区差距 ——
    避免再用一个没有区分度的余弦冒充"匹配成功"。

    2026-11-27 第四轮（voice_mwygjc48 审计，验收分叉根因）：旧实现固定
    noise_scale=0（确定性采样）测 F0 —— 而 preview/手机端用交付参数
    （ns=0.667）合成。实测温柔音色：sid601 索引 ns=0 F0=234.8Hz（“音区
    匹配 -0.07st”），同一说话人 ns=0.667 在试听句上实测 273~284Hz
    （+3.4 半音）——「验收说音区匹配、试听高三个半音」的直接原因。
    修正：synth_params 给定时用交付参数抽签 3 次取中位（与 preview/
    手机同一口径）；未给定时保持 ns=0（向后兼容旧调用）。
    """
    sp = synth_params or {}
    _ns = float(sp.get("noise_scale", 0.0))
    _nsw = float(sp.get("noise_scale_w", 0.0))
    _ls = float(sp.get("length_scale", 1.0))
    _draws = 3 if sp else 1
    s = VitsModel(model_path, provider=provider)
    # ── 多句取中位（2026-11-21 复核轮，P2-2）────────────────────────────
    # 全部校准句逐句合成，余弦/F0/RMS 各取中位数，压掉单句方差；
    # 交付参数下再叠 3 抽签中位，压掉随机抽签方差（与重排/preview 同口径）。
    coss: list[float] = []
    f0s: list[float] = []
    rmss: list[float] = []
    lens: list[int] = []
    f0_by_text: list[float] = []  # 逐句 F0 中位（交付口径分叉的直证，入 meta）
    for text in CALIB_SENTENCES:
        text_f0s: list[float] = []
        for _ in range(_draws):
            wav = s.synth(frontend(text), sid, noise_scale=_ns,
                          noise_scale_w=_nsw, length_scale=_ls)
            if wav.size < sample_rate * 0.2:
                continue  # 该句没合成出有效音频（静音/截断），不参与统计
            emb = encoder.embed(wav, s.sample_rate, model_sr=s.sample_rate)
            coss.append(_cos(emb, target))
            f = f0_median(wav, s.sample_rate)
            if f > 0:
                f0s.append(f)
                text_f0s.append(f)
            rmss.append(float(np.sqrt((wav * wav).mean())))
            lens.append(int(wav.size))
        if text_f0s:
            f0_by_text.append(round(float(np.median(text_f0s)), 1))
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
    # 逐句交付口径 F0（2026-11-27 第四轮）：中位数会掩盖单句分叉
    #（实测：试听句 273~284Hz vs 诗句 234Hz，中位报 238 → “接近达标”）。
    # 落盘逐句值，裁定/排障时直接看最差句，不再被中位数理没。
    if f0_by_text and target_f0 > 0:
        out["f0_by_text"] = f0_by_text
        worst = max(abs(semitones(f, target_f0)) for f in f0_by_text)
        out["worst_text_gap_st"] = round(worst, 2)
    return out
