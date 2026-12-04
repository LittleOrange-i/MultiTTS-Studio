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

2026-12-04 增补（faulthandler 已定位到判别器反向）：
训练崩在 `train_ms.py:447 scaler.scale(loss_disc_all).backward()`，即
MultiPeriodDiscriminator 的反向（MIOpen 卷积反向）。本脚本第 6 节（最后）用
与训练相同的输入组合（y_seg fp32 / y_hat fp16）跑完整判别器 forward+backward，
并给每层卷积挂 backward 钩子：最后一行 [trace] 之后崩掉的就是那层。
D 的输入永远固定 [128,1,8192]，所以这一段还能顺便给 D 建 MIOpen FindDb：
    MIOPEN_FIND_MODE=NORMAL MIOPEN_USER_DB_PATH=/mnt/workspace/.miopen \
    MTTS_PROBE_ONLY_D=1 python probe_amd_perf.py
建好后训练用 FAST + 同一 DB，D 的 fp16 反向直接命中验证过的解，既不崩
又保持全 fp16 速度。若 NORMAL 下 fp16 仍崩，则用 MTTS_D_FP32=1（只 D fp32）。
其余节补测模型真实用到、但基础探针没覆盖的形状：深度可分离（groups=channels，
dilation=9）、分组 Conv1d（判别器 S）、Conv2d（判别器 P）、decoder 真实 T=32
的 ConvTranspose1d、batched matmul（neg_cent/attention/mel）。
这些形状在 MIOpen / hipBLASLt 里走不同 solver，任何一项崩掉即锁定问题库：
- 崩在本文件某个 [run ] 之后 → 该行就是罪魁（配合 MIOPEN_LOG_LEVEL=3 看解）
- 全过 → 用 train_ms.py 的 MTTS_TRACE_STEP=1 在真实数据上定位
"""
import os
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


def _probe_d_backward(dev):
    """真实判别器全层 forward+backward（fp32 先、fp16 后），每层卷积挂钩子。

    2026-12-04：训练 faulthandler 定位到 train_ms.py:447（D 反向）。D 的输入
    永远是固定 [128,1,8192]，卷积问题与数据无关，所以这一段也用来在 NORMAL
    模式下给 D 的 fp16 反向建 MIOpen FindDb（建到持久盘，之后 FAST 直接命中）：
        MIOPEN_FIND_MODE=NORMAL MIOPEN_USER_DB_PATH=/mnt/workspace/.miopen \
        MTTS_PROBE_ONLY_D=1 python probe_amd_perf.py
    建好后训练用 FAST + 同一 DB，即可全 fp16 而不崩、且速度接近全量找解。
    """
    try:
        from models import MultiPeriodDiscriminator
    except Exception as _e:  # noqa: BLE001
        print(f"[skip] 无法导入 models（{_e}），跳过判别器反向复现", flush=True)
        return
    # D 的卷积问题由 batch × segment 决定；train_ms.py 自动预热时会传当前
    # config 的值（MTTS_PROBE_BATCH / MTTS_PROBE_SEGMENT），保证 FindDb 命中。
    _probe_batch = int(os.environ.get("MTTS_PROBE_BATCH", "128"))
    _probe_seg = int(os.environ.get("MTTS_PROBE_SEGMENT", "8192"))
    _net_d = MultiPeriodDiscriminator(use_spectral_norm=False).to(dev)
    # 可选：载入真实 D 权重（随机权重不复现时用）：
    #   MTTS_PROBE_D_CKPT=/mnt/workspace/runs/aishell3_22050/D_195000.pth
    _ckpt = os.environ.get("MTTS_PROBE_D_CKPT", "")
    if _ckpt:
        _net_d.load_state_dict(torch.load(_ckpt, map_location="cpu")["model"])
        print(f"[load] 已载入真实 D 权重：{_ckpt}", flush=True)

    def _mk_bwd_hook(tag):
        def _hook(module, grad_in, grad_out):
            torch.cuda.synchronize()
            print(f"[trace] bwd done {tag}", flush=True)
        return _hook

    for _i, _d in enumerate(_net_d.discriminators):
        for _n, _m in _d.named_modules():
            if isinstance(_m, (torch.nn.Conv1d, torch.nn.Conv2d)):
                _m.register_full_backward_hook(
                    _mk_bwd_hook(f"D{_i}.{_n} {type(_m).__name__} "
                                 f"g={_m.groups} k={_m.kernel_size} "
                                 f"s={_m.stride}"))

    x_real = torch.randn(_probe_batch, 1, _probe_seg, device=dev)      # y_seg：fp32
    x_fake = torch.randn(_probe_batch, 1, _probe_seg, device=dev,      # y_hat：fp16
                         dtype=torch.float16)

    for tag, use_fp16 in (("fp32", False), ("fp16", True)):
        print(f"[run ] Discriminator 全层 forward+backward（{tag}）", flush=True)
        for _i, _d in enumerate(_net_d.discriminators):
            xr = x_real
            xg = x_fake if use_fp16 else x_fake.float()
            with torch.autocast("cuda", dtype=torch.float16, enabled=use_fp16):
                yr, _ = _d(xr)
                yg, _ = _d(xg)
            loss = yr.float().square().mean() + yg.float().square().mean()
            loss.backward()
            torch.cuda.synchronize()
            print(f"[ok  ] Discriminator[{_i}] {tag} backward 通过", flush=True)
            del yr, yg, loss
    del _net_d


def main():
    print(f"torch {torch.__version__} | hip {torch.version.hip} | "
          f"{torch.cuda.get_device_name(0)} | "
          f"MIOPEN_FIND_MODE={os.environ.get('MIOPEN_FIND_MODE', '(默认)')}",
          flush=True)
    dev = "cuda"

    # MTTS_PROBE_ONLY_D=1：只跑判别器反向（建 D 的 MIOpen FindDb 时用，跳过
    # 前面 G 的通用算子，省下全量找解时间）
    if os.environ.get("MTTS_PROBE_ONLY_D", "0") == "1":
        _probe_d_backward(dev)
        return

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

    # ── 4) 模型真实用到但上面没覆盖的卷积形状（2026-12-04 段错误专项）──
    # 4a. 深度可分离 Conv1d：DDSConv（duration predictor），dilation=9
    dw = torch.nn.Conv1d(192, 192, 3, groups=192, dilation=9, padding=9).to(dev).half()
    x_dw = torch.randn(128, 192, 190, device=dev, dtype=torch.float16,
                       requires_grad=True)
    run("depthwise conv1d fp16 forward (g=192 d=9)", lambda: dw(x_dw))
    o_dw = dw(x_dw)
    run("depthwise conv1d fp16 backward",
        lambda: o_dw.backward(torch.ones_like(o_dw), retain_graph=True))

    # 4b. 分组 Conv1d：DiscriminatorS 第 2 层（groups=4, k41 s4）
    grp = torch.nn.Conv1d(16, 64, 41, stride=4, groups=4, padding=20).to(dev).half()
    x_grp = torch.randn(128, 16, 8192, device=dev, dtype=torch.float16,
                        requires_grad=True)
    run("grouped conv1d fp16 forward (g=4 k41 s4)", lambda: grp(x_grp))
    o_grp = grp(x_grp)
    run("grouped conv1d fp16 backward",
        lambda: o_grp.backward(torch.ones_like(o_grp), retain_graph=True))

    # 4c. 判别器 P 的 Conv2d：period=2 → [b,1,4096,2]，kernel (5,1) stride (3,1)
    c2d = torch.nn.Conv2d(1, 32, (5, 1), (3, 1), padding=(2, 0)).to(dev).half()
    x2d = torch.randn(128, 1, 4096, 2, device=dev, dtype=torch.float16,
                      requires_grad=True)
    run("discriminator conv2d fp16 forward", lambda: c2d(x2d))
    o2d = c2d(x2d)
    run("discriminator conv2d fp16 backward",
        lambda: o2d.backward(torch.ones_like(o2d), retain_graph=True))

    # 4d. decoder 其余三层 ConvTranspose1d（第 1 层上面已测）
    for name, (ci, co, k, s, p, t_in) in {
        "up1 256->128 k16 s8": (256, 128, 16, 8, 4, 256),
        "up2 128->64 k4 s2": (128, 64, 4, 2, 1, 2048),
        "up3 64->32 k4 s2": (64, 32, 4, 2, 1, 4096),
    }.items():
        ct = torch.nn.ConvTranspose1d(ci, co, k, s, p).to(dev).half()
        xi = torch.randn(128, ci, t_in, device=dev, dtype=torch.float16,
                         requires_grad=True)
        run(f"convT fp16 forward ({name})", lambda m=ct, x=xi: m(x))
        oi = ct(xi)
        run(f"convT fp16 backward ({name})",
            lambda o=oi: o.backward(torch.ones_like(o), retain_graph=True))

    # 4e. decoder 首层：真实训练里 z_slice 只有 32 帧（上面 4) 用的是 256 帧，
    # 是**不同**的卷积问题，MIOpen 会选不同的解——必须单独测。
    pre = torch.nn.Conv1d(192, 512, 7, padding=3).to(dev).half()
    x_pre = torch.randn(128, 192, 32, device=dev, dtype=torch.float16,
                        requires_grad=True)
    run("decoder conv_pre fp16 forward (T=32)", lambda: pre(x_pre))
    o_pre = pre(x_pre)
    run("decoder conv_pre fp16 backward",
        lambda: o_pre.backward(torch.ones_like(o_pre), retain_graph=True))

    ct0 = torch.nn.ConvTranspose1d(512, 256, 16, 8, 4).to(dev).half()
    x0 = torch.randn(128, 512, 32, device=dev, dtype=torch.float16,
                     requires_grad=True)
    run("decoder up0 convT fp16 forward (T=32)", lambda: ct0(x0))
    o0 = ct0(x0)
    run("decoder up0 convT fp16 backward",
        lambda: o0.backward(torch.ones_like(o0), retain_graph=True))

    # 4f. posterior encoder 首层 1x1 Conv1d：[b,513,T] → [b,192,T]
    p1 = torch.nn.Conv1d(513, 192, 1).to(dev).half()
    x_p1 = torch.randn(128, 513, 800, device=dev, dtype=torch.float16,
                       requires_grad=True)
    run("posterior conv1x1 fp16 forward (513->192)", lambda: p1(x_p1))
    o_p1 = p1(x_p1)
    run("posterior conv1x1 fp16 backward",
        lambda: o_p1.backward(torch.ones_like(o_p1), retain_graph=True))

    # ── 5) batched matmul：neg_cent / attention / mel ──
    # 5a. neg_cent2/3：[b,t_y,d] x [b,d,t_x]
    bm1 = torch.randn(128, 800, 192, device=dev, dtype=torch.float16,
                      requires_grad=True)
    bm2 = torch.randn(128, 192, 100, device=dev, dtype=torch.float16)
    run("bmm fp16 forward [128,800,192]x[128,192,100]",
        lambda: torch.matmul(bm1, bm2))
    bo1 = torch.matmul(bm1, bm2)
    run("bmm fp16 backward", lambda: bo1.backward(torch.ones_like(bo1),
                                                  retain_graph=True))

    # 5b. attention：[b,n_h,t,k] x [b,n_h,k,t]（n_heads=2, head=96）
    aq = torch.randn(128, 2, 190, 96, device=dev, dtype=torch.float16,
                     requires_grad=True)
    ak = torch.randn(128, 2, 96, 190, device=dev, dtype=torch.float16)
    run("attention matmul fp16 forward", lambda: torch.matmul(aq, ak))
    ao = torch.matmul(aq, ak)
    run("attention matmul fp16 backward",
        lambda: ao.backward(torch.ones_like(ao), retain_graph=True))

    # 5c. mel 滤波器组广播乘：[80,513] x [b,513,t]
    mm1 = torch.randn(80, 513, device=dev, dtype=torch.float16)
    mm2 = torch.randn(128, 513, 800, device=dev, dtype=torch.float16,
                      requires_grad=True)
    run("mel matmul fp16 forward", lambda: torch.matmul(mm1, mm2))
    mmo = torch.matmul(mm1, mm2)
    run("mel matmul fp16 backward",
        lambda: mmo.backward(torch.ones_like(mmo), retain_graph=True))

    # ── 6) 已定位崩溃点复现：MultiPeriodDiscriminator backward（放最后）──
    # D 输入固定 [128,1,8192]，所以这一段也可以用来给 D 的 fp16 反向建
    # MIOpen FindDb（见函数 docstring）：建好后训练 FAST 直接命中，全 fp16 不崩。
    _probe_d_backward(dev)

    print("[all ] 探针全部通过。若第 6 节 fp16 崩而 fp32 过：训练用 "
          "fp16_run=true + export MTTS_D_FP32=1", flush=True)


if __name__ == "__main__":
    main()
