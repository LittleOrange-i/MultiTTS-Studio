import math
import os
import random
import torch
from torch import nn
import torch.nn.functional as F
import torch.utils.data
import numpy as np
import librosa
import librosa.util as librosa_util
from librosa.util import normalize, pad_center, tiny
from scipy.signal import get_window
from scipy.io.wavfile import read
try:
    from librosa.filters import mel as _librosa_mel
except ImportError:  # librosa >= 1.0
    _librosa_mel = None

import numpy as _np


def librosa_mel_fn(sr, n_fft, n_mels, fmin, fmax):
    """跨 librosa 版本的 mel 滤波器组。

    librosa < 0.10 可以 `mel(sr, n_fft, n_mels, fmin, fmax)` 位置传参；
    librosa >= 1.0 全部改为关键字参数（位置传参会报
    "mel() takes 0 positional arguments but 5 were given"）。
    """
    if _librosa_mel is None:
        raise RuntimeError("librosa 不可用")
    try:
        return _librosa_mel(sr=sr, n_fft=n_fft, n_mels=n_mels, fmin=fmin, fmax=fmax)
    except TypeError:
        return _librosa_mel(sr, n_fft, n_mels, fmin, fmax)

MAX_WAV_VALUE = 32768.0


def dynamic_range_compression_torch(x, C=1, clip_val=1e-5):
    """
    PARAMS
    ------
    C: compression factor
    """
    return torch.log(torch.clamp(x, min=clip_val) * C)


def dynamic_range_decompression_torch(x, C=1):
    """
    PARAMS
    ------
    C: compression factor used to compress
    """
    return torch.exp(x) / C


def spectral_normalize_torch(magnitudes):
    output = dynamic_range_compression_torch(magnitudes)
    return output


def spectral_de_normalize_torch(magnitudes):
    output = dynamic_range_decompression_torch(magnitudes)
    return output


mel_basis = {}
hann_window = {}


def spectrogram_torch(y, n_fft, sampling_rate, hop_size, win_size, center=False):
    # 越界检查只留给 CPU 预处理路径：GPU tensor 上 min/max 是强制同步，
    # 训练热路径上纯属开销（数值范围由归一化与 GradScaler 保证）
    if not y.is_cuda:
        if torch.min(y) < -1.:
            print('min value is ', torch.min(y))
        if torch.max(y) > 1.:
            print('max value is ', torch.max(y))

    global hann_window
    dtype_device = str(y.dtype) + '_' + str(y.device)
    wnsize_dtype_device = str(win_size) + '_' + dtype_device
    if wnsize_dtype_device not in hann_window:
        hann_window[wnsize_dtype_device] = torch.hann_window(win_size).to(dtype=y.dtype, device=y.device)

    y = torch.nn.functional.pad(y.unsqueeze(1), (int((n_fft-hop_size)/2), int((n_fft-hop_size)/2)), mode='reflect')
    y = y.squeeze(1)

    # MultiTTS Studio 兼容补丁：PyTorch ≥2.0 的 torch.stft 对实数输入
    # 必须显式 return_complex=True（上游代码写于 torch 1.6 时代）。
    try:
        # STFT 强制 fp32：autocast 域内 y 常是 fp16，half 复数 FFT 是实验性
        # 路径（ComplexHalf 警告）且 cuFFT 对 half 无完整 fast path——升
        # fp32 既快又稳，输出谱与 fp32 数据侧谱同精度
        spec_c = torch.stft(y.float(), n_fft, hop_length=hop_size, win_length=win_size,
                            window=hann_window[wnsize_dtype_device].float(),
                            center=center, pad_mode='reflect', normalized=False,
                            onesided=True, return_complex=True)
        spec = torch.sqrt(spec_c.real.pow(2) + spec_c.imag.pow(2) + 1e-6)
    except TypeError:
        # 旧 torch 回退分支：同样强制 fp32（理由同上）
        spec = torch.stft(y.float(), n_fft, hop_length=hop_size, win_length=win_size,
                          window=hann_window[wnsize_dtype_device].float(),
                          center=center, pad_mode='reflect', normalized=False, onesided=True)
        spec = torch.sqrt(spec.pow(2).sum(-1) + 1e-6)
    return spec


def spec_to_mel_torch(spec, n_fft, num_mels, sampling_rate, fmin, fmax):
    global mel_basis
    dtype_device = str(spec.dtype) + '_' + str(spec.device)
    fmax_dtype_device = str(fmax) + '_' + dtype_device
    if fmax_dtype_device not in mel_basis:
        mel = librosa_mel_fn(sampling_rate, n_fft, num_mels, fmin, fmax)
        mel_basis[fmax_dtype_device] = torch.from_numpy(mel).to(dtype=spec.dtype, device=spec.device)
    spec = torch.matmul(mel_basis[fmax_dtype_device], spec)
    spec = spectral_normalize_torch(spec)
    return spec


def mel_spectrogram_torch(y, n_fft, num_mels, sampling_rate, hop_size, win_size, fmin, fmax, center=False):
    # 同 spectrogram_torch：GPU 路径跳过 min/max 同步检查
    if not y.is_cuda:
        if torch.min(y) < -1.:
            print('min value is ', torch.min(y))
        if torch.max(y) > 1.:
            print('max value is ', torch.max(y))

    global mel_basis, hann_window
    dtype_device = str(y.dtype) + '_' + str(y.device)
    fmax_dtype_device = str(fmax) + '_' + dtype_device
    wnsize_dtype_device = str(win_size) + '_' + dtype_device
    if fmax_dtype_device not in mel_basis:
        mel = librosa_mel_fn(sampling_rate, n_fft, num_mels, fmin, fmax)
        mel_basis[fmax_dtype_device] = torch.from_numpy(mel).to(dtype=y.dtype, device=y.device)
    if wnsize_dtype_device not in hann_window:
        hann_window[wnsize_dtype_device] = torch.hann_window(win_size).to(dtype=y.dtype, device=y.device)

    y = torch.nn.functional.pad(y.unsqueeze(1), (int((n_fft-hop_size)/2), int((n_fft-hop_size)/2)), mode='reflect')
    y = y.squeeze(1)

    # MultiTTS Studio 兼容补丁：PyTorch ≥2.0 的 torch.stft 对实数输入
    # 必须显式 return_complex=True（上游代码写于 torch 1.6 时代）。
    # 与 spectrogram_torch 的补丁同构：先试新 API，旧 torch 回退。
    try:
        # STFT 强制 fp32：autocast 域内 y 常是 fp16，half 复数 FFT 是实验性
        # 路径（ComplexHalf 警告）且 cuFFT 对 half 无完整 fast path——升
        # fp32 既快又稳，输出谱与 fp32 数据侧谱同精度
        spec_c = torch.stft(y.float(), n_fft, hop_length=hop_size, win_length=win_size,
                            window=hann_window[wnsize_dtype_device].float(),
                            center=center, pad_mode='reflect', normalized=False,
                            onesided=True, return_complex=True)
        spec = torch.sqrt(spec_c.real.pow(2) + spec_c.imag.pow(2) + 1e-6)
    except TypeError:
        # 旧 torch 回退分支：同样强制 fp32（理由同上）
        spec = torch.stft(y.float(), n_fft, hop_length=hop_size, win_length=win_size,
                          window=hann_window[wnsize_dtype_device].float(),
                          center=center, pad_mode='reflect', normalized=False,
                          onesided=True)
        spec = torch.sqrt(spec.pow(2).sum(-1) + 1e-6)

    spec = torch.matmul(mel_basis[fmax_dtype_device], spec)
    spec = spectral_normalize_torch(spec)

    return spec
