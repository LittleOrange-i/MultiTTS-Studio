"""声纹编码器：把任意音频映射成单位向量，用于「参考音色 ↔ 底模音色」的相似度度量。

## 后端优先级（P1 复审起：campplus > cepstral > mel）

- **campplus（16 kHz 全带宽，默认）**：CAM++ 说话人验证模型（sherpa-onnx
  ONNX 版，约 28 MB）。全带宽声纹对「音色贴合度」的区分度远高于 40 维
  窄带倒谱：项目自测同人余弦 ≥0.64、异人 ≤0.18（CMN 倒谱同人 0.9868 /
  异人 0.9362，分布挤在 0.97~0.998）。模型文件按固定路径发现
  （`MTTS_SPEAKER_ONNX` 环境变量 → `<data>/models/offline/speaker/` →
  `<data>/models/speaker/`），缺文件 / 缺 sherpa-onnx 包时自动降级 cepstral。
- **cepstral（CMN 倒谱）**：无依赖降级。8 kHz 窄带跨域下的历史默认 ——
  WavLM-SV 在该域失效（同人 0.9245 ≈ 异人 0.9058），倒谱区分度约 0.05
  （同人 0.9868 / 异人 0.9362），但 20 维 MFCC 统计量的绝对区分度天花板低。
- **mel**：末级兜底。`prefer="wavlm"` 仍可显式指定。

两端（参考/语料/底模）始终用同一后端，保证可比。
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
CAMPPLUS_FILE = "campplus.onnx"


def _campplus_model_path(cache_dir: str | Path | None) -> Path | None:
    """campplus ONNX 的发现顺序（>1 MiB 才算真模型，防 Git LFS 指针）。

    固定名（campplus.onnx，供手工摆放）优先；标准下载位
    （models/offline/speaker/，应用下载器落的远端原名
    3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx）按通配兜底。
    """
    cands: list[Path] = []
    env = os.environ.get("MTTS_SPEAKER_ONNX")
    if env:
        cands.append(Path(env))
    dirs: list[Path] = []
    data = os.environ.get("MTTS_DATA_DIR")
    if data:
        dirs += [Path(data) / "models" / "offline" / "speaker",
                 Path(data) / "models" / "speaker"]
    if cache_dir:
        dirs.append(Path(cache_dir))
    for d in dirs:
        cands.append(d / CAMPPLUS_FILE)
        try:
            cands.extend(sorted(d.glob("*campplus*.onnx")))
        except OSError:
            continue
    seen: set[str] = set()
    for c in cands:
        key = str(c)
        if key in seen:
            continue
        seen.add(key)
        try:
            if c.is_file() and c.stat().st_size > (1 << 20):
                return c
        except OSError:
            continue
    return None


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
        # campplus 是 auto 的首选：16k 全带宽声纹对音色贴合度的区分度
        # 远高于 40 维窄带倒谱（见模块 docstring 的实测数据）。失败自动
        # 降级 cepstral，绝不阻断构建。
        if prefer in ("auto", "campplus"):
            try:
                path = _campplus_model_path(self.cache_dir)
                if path is None:
                    raise FileNotFoundError(
                        "未找到 campplus 声纹模型（期望 models/offline/speaker/"
                        f"{CAMPPLUS_FILE}，或用 MTTS_SPEAKER_ONNX 指定）")
                import sherpa_onnx
                t0 = time.time()
                # 1.13.x：走 Config 对象构造（filename kwarg 是旧版 API，
                # 实测 1.13.8 会 TypeError "Invoked with: kwargs: filename="）
                try:
                    cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(str(path))
                    self.model = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
                except (TypeError, AttributeError):
                    self.model = sherpa_onnx.SpeakerEmbeddingExtractor(
                        filename=str(path))
                self.kind = "campplus"
                self.dim = int(self.model.dim)
                log("info", f"声纹编码器：CAM++ 全带宽（{self.dim}维, "
                            f"{path.name}, {time.time() - t0:.1f}s）")
                return
            except Exception as e:  # noqa: BLE001 - 降级路径必须吞掉所有环境异常
                if prefer == "campplus":
                    raise RuntimeError(f"指定 campplus 声纹编码器但加载失败：{e}") from e
                warn_stderr(f"[speaker] campplus 不可用，退化到 cepstral：{e}")
        # cepstral 是无依赖降级：在 8k 窄带跨域下，它是唯一能把"同人"和
        # "异人"分开的无模型度量（campplus 缺席时）
        if prefer in ("auto", "cepstral"):
            self.kind = "cepstral"
            from .metrics import cepstral_dim
            self.dim = cepstral_dim(20)  # std20 + delta_mean20 = 40（CMN 后均值维恒为 0，已剔除）
            log("info", "声纹编码器：CMN 倒谱（无依赖降级；"
                        "下载 campplus 声纹模型后自动切全带宽）")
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

    # ---------- 内部：三种特征 ----------
    def _campplus_embed(self, wav: np.ndarray, sr: int) -> np.ndarray:
        """16 kHz 全带宽 CAM++ 声纹（P1 复审起作为默认度量）。

        与 cepstral/wavlm 不同：**不做 model_sr 带宽限制** —— 声纹模型本身
        在 16 kHz 全带宽上训练，强行压到 8k 只会扔掉音色信息。长音频按
        CHUNK_S 分块平均（与 wavlm 同策略），短音频单流直算。
        """
        w16 = np.asarray(resample(wav, sr, WORK_SR), np.float32).reshape(-1)
        chunk = int(CHUNK_S * WORK_SR)
        pieces: list[np.ndarray] = []
        if w16.size <= chunk:
            pieces = [w16]
        else:
            hop = chunk // 2
            for s in range(0, max(1, w16.size - chunk + 1), hop):
                pieces.append(w16[s:s + chunk])
                if len(pieces) >= 12:
                    break
        embs: list[np.ndarray] = []
        for piece in pieces:
            if piece.size < WORK_SR // 2:
                continue
            stream = self.model.create_stream()
            stream.accept_waveform(WORK_SR, piece)
            stream.input_finished()
            # 1.13.x：input_finished 后直接 compute（旧版的 stream.is_ready()
            # 轮询在 1.13.8 上不存在该属性；compute 自身会等特征就绪）
            embs.append(np.asarray(self.model.compute(stream), np.float32))
        if not embs:
            raise RuntimeError("有效语音太短，无法提取声纹")
        v = np.mean(np.stack(embs, 0), axis=0)
        n = float(np.linalg.norm(v))
        return (v / max(n, 1e-8)).astype(np.float32)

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
        保证与 8k 合成语音可比。campplus 全带宽后端**忽略**该参数
        （16 kHz 模型自带带宽契约，压到 8k 反而丢音色信息）—— 旧调用点
        写死的 model_sr=8000 因此无需逐一修改。
        """
        w = np.asarray(wav, np.float32).reshape(-1)
        if w.size == 0:
            raise ValueError("空音频")
        if self.kind == "campplus":
            return self._campplus_embed(w, sr)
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
        name = {"wavlm": WAVLM_MODEL, "cepstral": "cmn-cepstral", "mel": "mel-stats",
                "campplus": "campplus-16k"}.get(self.kind, self.kind)
        return {"kind": self.kind, "dim": int(self.dim), "model": name}
