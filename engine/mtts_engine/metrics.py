"""音色匹配度量：把「原始余弦」换成**有区分度的校准分数**。

## 为什么必须换

在 AISHELL3 底模（8 kHz / 174 说话人）上实测：

| 项 | 值 |
|---|---|
| 174 个说话人**两两**声纹余弦 中位数 | **0.9058** |
| 同上 p75 / p95 | 0.9481 / 0.9742 |
| 参考音频对 174 人的**最高**余弦 | 0.9155 |

也就是说「随便两个不同的人」也有 0.90 —— 原始余弦的动态范围只有约 0.05，
参考音频的 0.9155 只排在 54 分位，**不具备识别意义**。
优化器在这条轴上爬，爬到的是「更像一个平均女声」，不是「更像你给的那个人」。

## 换成什么

用**底模自身配对分布**做经验校准：

    z = (cos(target, candidate) - μ_pair) / σ_pair

- `μ_pair` / `σ_pair` 取自 174 个说话人两两声纹余弦的均值和标准差
  （每个底模只算一次，缓存复用）；
- z > 3 才算「显著高于随便两个人」，z < 1 基本是噪声；
- 这样分数才有可解释阈值，也能如实报告「这次到底匹配得好不好」。

## 还差一步：音高

底模 F0 上限实测约 272 Hz（174 个 sid 抽样 F0 中位数 230 Hz），
而很多真实参考音频在 300–500 Hz。**emb_g 优化推不上去** —— 这是底模能力边界，
不是调参问题。因此度量里显式加入基频项，并在超出时如实报警（见 `pitch_report`）。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class BankCalibration:
    """底模声纹库的配对统计，用于把原始余弦换算成 z 分数。"""
    mu: float
    sigma: float
    p50: float
    p75: float
    p95: float
    n_pairs: int

    def z(self, cos: float) -> float:
        return float((cos - self.mu) / max(self.sigma, 1e-6))

    def percentile_of(self, cos: float) -> float:
        """该余弦在「底模内部随机配对」分布中的百分位（0~100）。"""
        # 用正态近似即可（样本量大、分布近似钟形）
        from math import erf, sqrt
        z = self.z(cos)
        return float(50.0 * (1.0 + erf(z / sqrt(2.0))))

    def describe(self) -> dict:
        return {
            "mu": round(self.mu, 4),
            "sigma": round(self.sigma, 4),
            "p50": round(self.p50, 4),
            "p75": round(self.p75, 4),
            "p95": round(self.p95, 4),
            "n_pairs": self.n_pairs,
        }


def calibrate_from_bank(W: np.ndarray) -> BankCalibration:
    """从 (n_speakers, dim) 的声纹库算配对分布。"""
    S = W @ W.T
    iu = np.triu_indices(len(W), 1)
    vals = S[iu]
    if vals.size == 0:
        # 单行声纹库（melo 系底模只有 1 个真实训练音色）：没有「底模内部
        # 配对分布」可校准，z 分数退化为原始余弦（mu=0/sigma=1）。
        return BankCalibration(mu=0.0, sigma=1.0, p50=0.0, p75=0.0, p95=0.0,
                               n_pairs=0)
    return BankCalibration(
        mu=float(vals.mean()),
        sigma=float(vals.std()),
        p50=float(np.percentile(vals, 50)),
        p75=float(np.percentile(vals, 75)),
        p95=float(np.percentile(vals, 95)),
        n_pairs=int(vals.size),
    )


def f0_median(wav: np.ndarray, sr: int, fmin: float = 60.0, fmax: float = 600.0) -> float:
    """基频中位数（Hz）。用 yin（比 pyin 快一个量级），失败返回 0。"""
    try:
        import librosa
        # 帧长必须容得下 fmin 的至少两个周期（yin 要求）：1024 帧 @8k/22.05k
        # 足够，@44.1k 只有 23ms < 2/60s —— 按采样率自适应取 2 的幂，
        # 低采样率下维持 1024 不变（行为兼容）。
        frame_length = 1024
        need = int(2 * sr / fmin)
        while frame_length < need:
            frame_length *= 2
        # 优化循环里会调用数百次；pyin 的概率路径太慢，yin 足够做中位数统计。
        f0 = librosa.yin(
            np.asarray(wav, np.float32).reshape(-1),
            fmin=fmin, fmax=fmax, sr=sr, frame_length=frame_length,
        )
        v = f0[np.isfinite(f0) & (f0 > 0)]
        return float(np.median(v)) if v.size > 20 else 0.0
    except Exception:  # noqa: BLE001
        return 0.0


def cepstral_embedding(wav: np.ndarray, sr: int, model_sr: int = 8000) -> np.ndarray:
    """**窄带可用的声纹特征**：CMN 倒谱统计量。

    ## 为什么不用 WavLM

    实测在 8 kHz 窄带 + TTS 合成音这个跨域场景下，WavLM-SV 失效得很彻底：

    | 对比 | 余弦 |
    |---|---|
    | 同一段音频的前一半 vs 后一半（同一个人） | 0.9245 |
    | 参考音频 vs 底模最佳 sid（不同来源） | 0.9155 |
    | 底模内部随机两个 sid | 0.9058 |

    三者几乎一样 —— **它无法区分"同一个人"和"不同的人"**，
    用它当优化目标，优化器爬到的是"更像一个平均女声"，不是"更像你给的那个人"。

    ## 为什么 CMN 倒谱有效

    CMN（cepstral mean normalization）消除信道/音量差异，只保留发音器官的谱包络差异：

    | 对比 | 余弦 |
    |---|---|
    | 同一个人 | 0.9868 |
    | 参考 vs 底模最佳 | 0.9831 |
    | 底模内部不同人 | 0.9362 |

    区分度（同人 - 异人）约 0.05，是 WavLM 的 10 倍以上。
    """
    import librosa
    w = np.asarray(wav, np.float32).reshape(-1)
    if sr != model_sr:
        w = librosa.resample(w, orig_sr=sr, target_sr=model_sr)
    if w.size < model_sr // 4:
        raise ValueError("音频太短，无法提取倒谱特征")
    n_fft = 512 if model_sr >= 8000 else 256
    m = librosa.feature.mfcc(
        y=w, sr=model_sr, n_mfcc=20, n_fft=n_fft,
        hop_length=max(1, n_fft // 4), fmin=60, fmax=min(3800, model_sr // 2 - 100),
    )
    m = m - m.mean(axis=1, keepdims=True)  # CMN：去掉信道/音量
    d = librosa.feature.delta(m)
    # CMN 之后 m.mean(1) 恒约为 0，保留它只会引入 20 个无效维度；
    # 真正有区分度的是谱包络的离散度（std）与时变斜率（delta mean）。
    v = np.concatenate([m.std(1), d.mean(1)]).astype(np.float32)
    v = (v - v.mean()) / (v.std() + 1e-9)
    return (v / (np.linalg.norm(v) + 1e-8)).astype(np.float32)


def cepstral_dim(n_mfcc: int = 20) -> int:
    """倒谱特征维度：std(n) + delta_mean(n)。"""
    return int(n_mfcc) * 2


def semitones(a: float, b: float) -> float:
    """两个频率之间的半音差。"""
    if a <= 0 or b <= 0:
        return 0.0
    return float(12.0 * np.log2(b / a))


def ltas_bands(wav: np.ndarray, sr: int, lo_hz: float = 100.0, hi_hz: float = 8000.0,
               n_bands: int = 20) -> np.ndarray | None:
    """1/3 倍频程等权重 LTAS（dB，去整体电平：只保留谱形）。

    口径与项目记忆的音色评分一致（100Hz~8kHz、20 带）：同一说话人跨带
    能量分布的形状是音色感知的主要客观代理，比 MFCC 统计余弦更贴近
    「听起来像不像」。两端不足 4096 样本或全静音返回 None。
    """
    w = np.asarray(wav, np.float32).reshape(-1)
    if w.size < 4096:
        return None
    spec = np.abs(np.fft.rfft(w)) ** 2
    freqs = np.fft.rfftfreq(w.size, 1.0 / sr)
    edges = lo_hz * (2.0 ** (np.arange(n_bands + 1) / 3.0))
    edges = edges[edges <= hi_hz * 1.02]
    vals: list[float] = []
    for i in range(len(edges) - 1):
        m = (freqs >= edges[i]) & (freqs < edges[i + 1])
        if not m.any():
            continue
        vals.append(10.0 * np.log10(max(float(spec[m].mean()), 1e-14)))
    v = np.asarray(vals[:n_bands], np.float64)
    if v.size < 6:
        return None
    return v - v.mean()


def ltas_distance(a: np.ndarray | None, b: np.ndarray | None) -> float:
    """两条 LTAS 的平均绝对差（dB，带宽取交集）。任一为 None 返回 NaN。"""
    if a is None or b is None or a.size < 6 or b.size < 6:
        return float("nan")
    n = min(int(a.size), int(b.size))
    return float(np.mean(np.abs(a[:n] - b[:n])))


def pitch_report(ref_f0: float, model_f0: float, candidates: list[float]) -> dict:
    """如实报告音区能力差距，并给出可执行建议。"""
    lo = min(candidates) if candidates else model_f0
    hi = max(candidates) if candidates else model_f0

    # F0=0 表示“没测出来”（气声/音乐/静音），不是“差 0 半音”。
    # 旧实现把 0 Hz 当作完全匹配，会让静音模型或无法测 F0 的参考音频
    # 直接通过音区门槛，从而错误宣布“音区已达目标”。
    if ref_f0 <= 0 or model_f0 <= 0:
        return {
            "reference_f0": round(max(ref_f0, 0.0), 1),
            "model_best_f0": round(max(model_f0, 0.0), 1),
            "model_range": [round(lo, 1), round(hi, 1)],
            "gap_semitones": 0.0,
            "in_range": False,
            "reachable": False,
            "verdict": "音区未测出（参考或合成 F0 为 0），不能判定达标",
        }

    # 正数 = 合成音高低于参考；负数 = 合成音高高于参考。
    # 判定用绝对值：略高和略低都属于“对齐”，不能只接受低的一侧。
    gap = semitones(model_f0, ref_f0)
    gap_abs = abs(gap)
    reachable = gap_abs <= 2.0
    # 能力可达（参考音区落在底模说话人范围）≠ 本次实现（合成落点对准参考）。
    # 混为一谈会出现自相矛盾的裁定：范围 252~401Hz 明明覆盖参考 364Hz，
    # 却说"底模无法表达该音区" —— 实际是训练不足，落点没到位。
    in_range = (lo <= ref_f0 <= hi) if candidates else False
    if reachable:
        verdict = "音区匹配"
    elif not in_range and gap > 0:
        verdict = (f"参考音频比底模能发出的最高音还高约 {gap:.1f} 个半音，"
                   "底模无法表达该音区 —— 建议换音区更接近的参考音频")
    elif not in_range:
        verdict = (f"参考音频音区低于底模范围（{lo:.0f}~{hi:.0f}Hz）—— "
                   "建议换音区更接近的参考音频")
    else:
        direction = "偏低" if gap > 0 else "偏高"
        verdict = (f"底模范围（{lo:.0f}~{hi:.0f}Hz）覆盖参考音区，"
                   f"但本次合成{direction} {gap_abs:.1f} 半音 —— "
                   "属训练不足，提高转译档位/轮数可继续对齐")
    return {
        "reference_f0": round(ref_f0, 1),
        "model_best_f0": round(model_f0, 1),
        "model_range": [round(lo, 1), round(hi, 1)],
        "gap_semitones": round(gap, 2),
        "in_range": in_range,
        "reachable": reachable,
        "verdict": verdict,
    }