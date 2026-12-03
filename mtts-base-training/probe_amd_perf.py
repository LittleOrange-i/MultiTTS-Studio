# -*- coding: utf-8 -*-
"""AMD/ROCm 训练卡点探针：逐项测首次前向/反向耗时。

用途：训练卡在 "Epoch x: 0%" 且不报错时，定位是哪个 GPU 算子首次调用极慢
（rocFFT 的 plan/RTC 编译、MIOpen 的 conv backward 等）。脚本按真实训练的
shape 构造数据，每项先打印 [run] 再计时——若某项彻底卡死，最后一行 [run]
就是卡点。

用法（在包根目录，与 train_ms.py 同级）：

    python probe_amd_perf.py

判读：
- stft * backward 卡住/数分钟 → rocFFT（mel 反向）
- convT/conv * backward 卡住  → MIOpen（卷积反向，fp16 常见）
- 全部秒级完成               → 卡点不在这些算子，回训练看 py-spy --native
"""
import time

import torch


def run(name, fn, n=5):
    """先打印名字再执行，并逐次计时。

    第 1 次含 MIOpen 的算法 find/plan 开销，第 2 次起是稳态耗时——
    两者相差大 → 卡点只是首次搜索；两者都慢 → solver 本身就没选快路径。
    卡死时最后一行 [run] 即卡点。
    """
    print(f"[run ] {name} ...", flush=True)
    for i in range(n):
        t0 = time.time()
        fn()
        torch.cuda.synchronize()
        print(f"    #{i + 1}: {time.time() - t0:.3f}s", flush=True)


def main():
    print(f"torch {torch.__version__} | hip {torch.version.hip} | "
          f"{torch.cuda.get_device_name(0)}", flush=True)
    dev = "cuda"

    # ── 1) mel 链路：torch.stft 前向/反向（真实训练 batch=128，1.5s 音频）──
    n_fft, hop, win, b = 1024, 256, 1024, 128
    w32 = torch.hann_window(win, device=dev)
    y32 = torch.randn(b, 65536, device=dev, requires_grad=True)

    def stft32_fwd():
        return torch.stft(y32, n_fft, hop, win, window=w32,
                          center=False, return_complex=True)

    run("stft fp32 forward", stft32_fwd)
    s32 = stft32_fwd()
    run("stft fp32 backward",
        lambda: s32.backward(torch.ones_like(s32), retain_graph=True))

    w16 = w32.half()
    y16 = y32.detach().half().requires_grad_(True)

    def stft16_fwd():
        return torch.stft(y16, n_fft, hop, win, window=w16,
                          center=False, return_complex=True)

    run("stft fp16 forward", stft16_fwd)
    s16 = stft16_fwd()
    run("stft fp16 backward",
        lambda: s16.backward(torch.ones_like(s16), retain_graph=True))

    # ── 2) decoder 第一层 ConvTranspose1d（512→256, k16 s8），同真实 shape ──
    ct32 = torch.nn.ConvTranspose1d(512, 256, 16, 8, 4, 1).to(dev)
    x32 = torch.randn(128, 512, 256, device=dev, requires_grad=True)
    run("convT fp32 forward", lambda: ct32(x32))
    o32 = ct32(x32)
    run("convT fp32 backward",
        lambda: o32.backward(torch.ones_like(o32), retain_graph=True))

    ct16 = ct32.half()
    x16 = x32.detach().half().requires_grad_(True)
    run("convT fp16 forward", lambda: ct16(x16))
    o16 = ct16(x16)
    run("convT fp16 backward",
        lambda: o16.backward(torch.ones_like(o16), retain_graph=True))

    # ── 3) 判别器主算子 Conv1d（输入 8192 采样段）──
    c32 = torch.nn.Conv1d(1, 32, 3, 1, 1).to(dev)
    z32 = torch.randn(128, 1, 8192, device=dev, requires_grad=True)
    run("conv1d fp32 forward", lambda: c32(z32))
    q32 = c32(z32)
    run("conv1d fp32 backward",
        lambda: q32.backward(torch.ones_like(q32), retain_graph=True))

    print("[all ] 探针全部通过，卡点不在上述算子；回到训练进程看 "
          "py-spy dump --native --pid <PID>", flush=True)


if __name__ == "__main__":
    main()
