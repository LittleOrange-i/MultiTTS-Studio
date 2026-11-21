"""声纹编码器：把任意音频映射成单位向量，用于「参考音色 ↔ 底模音色」的相似度度量。

## 默认后端是 cepstral（CMN 倒谱），不是 WavLM

实测（8 kHz 窄带 + TTS 合成音跨域）：

- **WavLM-SV 失效**：同一个人 0.9245 / 参考-底模 0.9155 / 底模内部不同人 0.9058 ——
  三者几乎相同，无法区分同人与异人。用它当目标，优化器只会爬到"平均女声"。
- **CMN 倒谱有效**：同一个人 0.9868 / 参考-底模 0.9831 / 底模内部不同人 0.9362 ——
  区分度约 0.05，是 WavLM 的 10 倍以上。

`prefer="wavlm"` 仍可强制使用（用于 >16 kHz 全带宽场景），
但默认 `auto` 会选择 cepstral。两端始终用同一后端，保证可比。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import numpy as np

from .audio_io import bandlimit, resample
from .util import log, warn_stderr

WAVLM_MODEL = "microsoft/wavlm-base-plus-sv"
WORK_SR = 16000
CHUNK_S = 2.5


class SpeakerEncoder:
    def __init__(self, cache_dir: str | Path | None = None, prefer: str = "auto"):
        self.kind = "none"
        self.dim = 0
        self.model = None
        self.feature = None
        self.torch = None
        self.cache_dir = str(cache_dir) if cache_dir else None
        self._init(prefer)

    def _init(self, prefer: str) -> None:
        # cepstral 是默认：在 8k 窄带跨域下，它是唯一能把"同人"和"异人"分开的度量
        if prefer in ("auto", "cepstral"):
            self.kind = "cepstral"
            from .metrics import cepstral_dim
            self.dim = cepstral_dim(20)  # std20 + delta_mean20 = 40（CMN 后均值维恒为 0，已剔除）
            log("info", "声纹编码器：CMN 倒谱（8k 窄带下的默认选择，见 metrics.cepstral_embedding）")
            return
        if prefer in ("auto", "wavlm"):
            try:
                os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
                if self.cache_dir:
                    Path(self.cache_dir).mkdir(parents=True, exist_ok=True)
                    os.environ.setdefault("HF_HOME", self.cache_dir)
                import torch
                from transformers import AutoFeatureExtractor, WavLMForXVector
                t0 = time.time()
                self.feature = AutoFeatureExtractor.from_pretrained(WAVLM_MODEL)
                self.model = WavLMForXVector.from_pretrained(WAVLM_MODEL)
                # 设备自动选择（2026-11-21 设备适配）：cuda → mps → cpu 逐级降级。
                # 此前写死二选一，Apple Silicon 上 WavLM 声纹只能跑 CPU（慢数倍）；
                # MPS 仅用于推理（本模块只做 forward），风险可控，异常由外层
                # 降级路径兜底（WavLM 加载失败 → mel 特征）。
                if torch.cuda.is_available():
                    self.device = "cuda"
                elif getattr(torch.backends, "mps", None) is not None \
                        and torch.backends.mps.is_available():
                    self.device = "mps"
                else:
                    self.device = "cpu"
                self.model.to(self.device)
                self.model.eval()
                self.torch = torch
                self.kind = "wavlm"
                self.dim = int(getattr(self.model.config, "xvector_output_dim", 512))
                log("info", f"声纹编码器已加载：WavLM-SV ({self.dim}维, {self.device}, {time.time()-t0:.1f}s)")
                return
            except Exception as e:  # noqa: BLE001 - 降级路径必须吞掉所有环境异常
                warn_stderr(f"[speaker] WavLM 不可用，退化到 mel 特征：{type(e).__name__}: {e}")
        if prefer == "wavlm":
            raise RuntimeError("指定使用 WavLM 声纹编码器，但加载失败")
        self.kind = "mel"
        self.dim = 80

    # ---------- 内部：两种特征 ----------
    def _wavlm_embed(self, wav16: np.ndarray, _retried: bool = False) -> np.ndarray:
        import torch
        torch = self.torch
        w = np.asarray(wav16, np.float32)
        chunk = int(CHUNK_S * WORK_SR)
        pieces = []
        if w.size <= chunk:
            pieces = [w]
        else:
            hop = chunk // 2
            for s in range(0, max(1, w.size - chunk + 1), hop):
                pieces.append(w[s:s + chunk])
                if len(pieces) >= 12:
                    break
        embs = []
        try:
            with torch.no_grad():
                for piece in pieces:
                    if piece.size < WORK_SR // 2:
                        continue
                    inp = self.feature(piece, sampling_rate=WORK_SR, return_tensors="pt", padding=True)
                    feeds = {k: (v.to(self.device) if hasattr(v, "to") else v) for k, v in inp.items()}
                    out = self.model(**feeds)
                    e = getattr(out, "embeddings", None)
                    if e is None:
                        e = out[1]
                    embs.append(e[0].detach().cpu().numpy().astype(np.float32))
        except Exception as e:  # noqa: BLE001
            # 加载成功 ≠ 每个算子都能跑：MPS/XPU 上个别算子可能不受支持，
            # 不能让整场构建崩掉 —— 一次性降级到 CPU 重试（CUDA/CPU 失败是
            # 真问题，原样抛出）
            if _retried or self.device in ("cuda", "cpu"):
                raise
            warn_stderr(f"[speaker] {self.device} 推理失败，降级到 CPU 重试："
                        f"{type(e).__name__}: {e}")
            self.model.to("cpu")
            self.device = "cpu"
            return self._wavlm_embed(wav16, _retried=True)
        if not embs:
            raise RuntimeError("有效语音太短，无法提取声纹")
        v = np.mean(np.stack(embs, 0), axis=0)
        n = float(np.linalg.norm(v))
        return v / max(n, 1e-8)

    def _mel_embed(self, wav16: np.ndarray) -> np.ndarray:
        import librosa
        mel = librosa.feature.melspectrogram(
            y=np.asarray(wav16, np.float32), sr=WORK_SR, n_fft=512,
            hop_length=256, n_mels=40, fmin=0, fmax=4000, power=2,
        )
        lm = np.log(mel + 1e-6)
        v = np.concatenate([lm.mean(axis=1), lm.std(axis=1)]).astype(np.float32)
        # 标准化到零均值单位方差，避免绝对能量主导
        v = (v - v.mean()) / max(v.std(), 1e-6)
        n = float(np.linalg.norm(v))
        return v / max(n, 1e-8)

    def embed(self, wav: np.ndarray, sr: int, *, model_sr: int = 8000) -> np.ndarray:
        """输入任意采样率波形 → 单位声纹向量。

        model_sr 指定底模带宽：参考音频先降到该带宽再升回 16k，
        保证与 8k 合成语音可比。
        """
        w = np.asarray(wav, np.float32).reshape(-1)
        if w.size == 0:
            raise ValueError("空音频")
        if self.kind == "cepstral":
            from .metrics import cepstral_embedding
            return cepstral_embedding(w, sr, model_sr=model_sr)
        w16 = bandlimit(w, sr, cutoff_sr=model_sr, work_sr=WORK_SR)
        if self.kind == "wavlm":
            return self._wavlm_embed(w16)
        return self._mel_embed(w16)

    def similarity(self, a: np.ndarray, b: np.ndarray) -> float:
        return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-8))

    def describe(self) -> dict:
        name = {"wavlm": WAVLM_MODEL, "cepstral": "cmn-cepstral", "mel": "mel-stats"}.get(self.kind, self.kind)
        return {"kind": self.kind, "dim": int(self.dim), "model": name}
