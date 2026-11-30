# -*- coding: utf-8 -*-
"""临时诊断脚本：对训练机导出的试听样 wav 做纯数值分析（只读，不修改源文件）。

用法：python -I analyze_wav_5000.py <wav路径>
只依赖标准库 wave + numpy，判定噪声类型（白噪声/哑音/无声段/直流偏置）。
"""
import sys
import wave
import numpy as np


def main():
    # 从命令行取 wav 绝对路径，避免把不可信目录加入解释器搜索路径
    path = sys.argv[1]
    with wave.open(path, "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        width = w.getsampwidth()
        n = w.getnframes()
        raw = w.readframes(n)
    dur = n / sr
    print(f"采样率={sr} 通道={ch} 位宽={width*8}bit 时长={dur:.2f}s 样本数={n}")

    # 只处理 16bit PCM；其他位宽直接报错退出
    assert width == 2, f"非16bit PCM，位宽={width}"
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768.0
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)  # 多通道时取平均转单声道

    # 全局统计：峰值/RMS/直流偏置/削波比例
    peak = np.max(np.abs(x))
    rms = np.sqrt(np.mean(x**2))
    dc = np.mean(x)
    clip = np.mean(np.abs(x) > 0.99)
    print(f"峰值={peak:.4f} RMS={rms:.4f} ({20*np.log10(rms+1e-12):.1f} dBFS) 直流={dc:.5f} 削波比例={clip*100:.2f}%")

    # 分帧包络：25ms 窗 10ms 步，看是否有语音类的能量起伏
    fl = int(0.025 * sr)
    fs = int(0.010 * sr)
    nfr = (len(x) - fl) // fs
    frames = np.stack([x[i*fs : i*fs+fl] for i in range(nfr)])
    frms = np.sqrt(np.mean(frames**2, axis=1))
    db = 20*np.log10(frms + 1e-12)
    silent = np.mean(db < -60)
    print(f"帧RMS: max={db.max():.1f}dB mean={db.mean():.1f}dB std={db.std():.1f}dB <-60dB占比={silent*100:.1f}%")

    # 过零率：白噪声≈0.5，浊音语音远低于此
    zc = np.mean(np.abs(np.diff(np.sign(x)))) / 2
    print(f"过零率={zc:.3f}（白噪声≈0.5，浊音通常<0.15）")

    # 取中间 1 秒做频谱：质心/平坦度/高频占比/主要峰
    mid = x[len(x)//2 - sr//2 : len(x)//2 + sr//2]
    spec = np.abs(np.fft.rfft(mid * np.hanning(len(mid))))**2
    freqs = np.fft.rfftfreq(len(mid), 1/sr)
    centroid = np.sum(freqs * spec) / (np.sum(spec) + 1e-12)
    flat = np.exp(np.mean(np.log(spec + 1e-12))) / (np.mean(spec) + 1e-12)
    hf = np.sum(spec[freqs > sr/4]) / (np.sum(spec) + 1e-12)
    top = np.argsort(spec)[::-1][:5]
    print(f"谱质心={centroid:.0f}Hz 谱平坦度={flat:.4f}（白噪声≈1.0，语音≈0.01~0.1） >{sr//4}Hz能量占比={hf*100:.1f}%")
    print("能量Top5峰: " + ", ".join(f"{freqs[i]:.0f}Hz" for i in top))

    # 分三段各测一次谱平坦度，判断噪声是否全程均匀
    third = len(x) // 3
    for k, seg in enumerate((x[:third], x[third:2*third], x[2*third:])):
        s = np.abs(np.fft.rfft(seg * np.hanning(len(seg))))**2
        f = np.exp(np.mean(np.log(s + 1e-12))) / (np.mean(s) + 1e-12)
        r = np.sqrt(np.mean(seg**2))
        print(f"段{k+1}: RMS={20*np.log10(r+1e-12):.1f}dB 平坦度={f:.4f}")


if __name__ == "__main__":
    main()
