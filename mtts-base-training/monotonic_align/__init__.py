# -*- coding: utf-8 -*-
"""monotonic_align：优先用 Cython 编译版（快一个量级），未编译自动回退纯 NumPy 版。

## 本文件为什么存在（相对上游 jaywalnut/vits 的修复）

上游 `__init__.py` 写的是 `from .monotonic_align.core import ...`（双层嵌套
路径），而本目录只有一层 —— 直接 `import monotonic_align` 必然 ImportError，
仓库里从未编译成功过。本文件改为：

1. 先尝试 `from .core import maximum_path_c`（`python setup.py
   build_ext --inplace` 编译后的 .so/.pyd 与本文件同目录）；
2. 失败则注册纯 NumPy 实现 —— 语义与 `core.pyx` **逐行对齐**（该实现即
   主仓库 `engine/mtts_engine/finetune.py::_import_vendor` 里生产验证过的
   版本：hh/温柔等真实微调构建一直在用），正确性关键点见下方 docstring。

两条路径共用同一入口 `maximum_path(neg_cent, mask)`（models.py 的调用方式），
训练无需关心当前用的是哪条 —— 只是速度差异（NumPy 版约慢 20%~40%，
不想编译就先跑起来，之后随时编译加速）。

## 传输层优化（2026-11-28，A10 热路径）

DP 本体是 CPU 串行算法（Cython/NumPy），GPU→CPU 的数据搬运绕不开，但可以
把每步的搬运成本压到最低：

1. **有效长度在 GPU 上先算**：旧版把整张 mask（与 neg_cent 同尺寸，几十 MB）
   拷回 CPU 只为了取两列求和；现在在 GPU 上对 mask 求和成 [b] 小张量再拷回
   （几百字节），整张 mask 的 D2H 直接消失。
2. **pinned 内存 + 单次同步**：pageable 内存 D2H 要先经 CPU staging 拷一次；
   pinned 内存走 DMA 直传，快约 2 倍。neg 与两个长度张量一起发起
   non_blocking 拷贝，单次 synchronize 等齐 —— 同步点从"每搬一块等一次"
   压缩成一次。bucket 采样后 shape 种类有限，缓冲池按 (shape, dtype) 复用。

## 可选加速（Linux/gcc 环境，一行命令）

    cd monotonic_align && python setup.py build_ext --inplace

core.pyx 是纯 C 扩展（prange 多线程），不依赖 CUDA —— NVIDIA/AMD 环境都能编。
"""
import numpy as np
import torch

# ── pinned 缓冲池：复用固定 shape 的锁页内存，免反复 cudaHostAlloc ──
_pinned_pool = {}


def _pinned_buffer(shape, dtype):
    """取一块（shape, dtype) 匹配的 pinned 缓冲，没有就分配并入库。"""
    key = (tuple(shape), dtype)
    buf = _pinned_pool.get(key)
    if buf is None:
        try:
            buf = torch.empty(shape, dtype=dtype, pin_memory=True)
        except (RuntimeError, AssertionError):
            # 无 CUDA 的环境（CPU 冒烟测试）：pin_memory 不可用，退回普通内存
            buf = torch.empty(shape, dtype=dtype)
        _pinned_pool[key] = buf
    return buf


def _prepare(neg_cent, mask):
    """neg_cent 与有效帧数搬到 CPU；GPU 路径走 pinned + 单次同步。

    有效长度在 GPU 上对 mask 求和成 [b] 小张量（语义与旧版
    `m.sum(1)[:, 0]` / `m.sum(2)[:, 0]` 逐值一致），再随 neg 一起拷回。
    返回 (neg_np_fp32, t_t_max_np_int32, t_s_max_np_int32)。

    ⚠️ 两个长度必须共用一块 (2, b) 缓冲的两行，不能各自调
    `_pinned_buffer((b,), int32)`——键相同会返回同一块缓冲的别名，
    后写的 t_s_max 覆盖 t_t_max，DP 拿到的音频帧数变成 token 数，
    对齐塌缩成对角线、dp 被教成「每 token 一帧」（2026-11-30 底模
    训练 11.5 万步全废的根因）。
    """
    t_t_max = mask.sum(1)[:, 0].to(torch.int32)   # 每条样本的音频帧有效长度
    t_s_max = mask.sum(2)[:, 0].to(torch.int32)   # 每条样本的文本 token 有效长度
    if neg_cent.is_cuda:
        neg_pin = _pinned_buffer(neg_cent.shape, torch.float32)
        len_pin = _pinned_buffer((2, t_t_max.shape[0]), torch.int32)
        # neg_cent 可能是 autocast 下的 fp16：copy_ 跨 dtype 自动转换到 fp32
        neg_pin.copy_(neg_cent.detach(), non_blocking=True)
        len_pin[0].copy_(t_t_max, non_blocking=True)
        len_pin[1].copy_(t_s_max, non_blocking=True)
        # 单次同步：三块拷贝都在默认流上排队，等齐后 CPU 才能读
        torch.cuda.synchronize(neg_cent.device)
        return (neg_pin.numpy(), len_pin[0].numpy(), len_pin[1].numpy())
    return (neg_cent.detach().cpu().numpy().astype(np.float32),
            t_t_max.cpu().numpy(), t_s_max.cpu().numpy())


def _path_to_device(path_np, device, dtype):
    """DP 结果（写入 pinned 缓冲的 int32 path）→ 目标设备。

    默认同步拷贝（pinned 源走 DMA）：保证返回前传输完成，下一批覆写
    同一块缓冲才是安全的（缓冲池复用的正确性依赖这一点）。
    """
    return torch.from_numpy(path_np).to(device=device, dtype=dtype)


try:
    # 编译过的 Cython 扩展与本文件同目录（setup.py build_ext --inplace 的产物）
    from .core import maximum_path_c

    # 供 check_env.py 等外部探测当前用的是快慢哪条路径
    _FAST = True

    def maximum_path(neg_cent, mask):
        """Cython 版包装（pinned 直传 + GPU 预计算有效长度）。

        path 缓冲复用前必须清零：maximum_path_c 只写有效区 [t_y, t_x]，
        padded 区若残留上一批的 1（或 torch.empty 的未初始化垃圾）会
        污染 attn → 时长监督 w → dp 的 g → ConvFlow 输入跑飞（2026-11-28
        A10 实测：续训第 1 步就 device assert 的根因）。
        """
        neg, t_t_max, t_s_max = _prepare(neg_cent, mask)
        path_buf = _pinned_buffer(neg.shape, torch.int32)
        path_buf.zero_()
        maximum_path_c(path_buf.numpy(), neg, t_t_max, t_s_max)
        return _path_to_device(path_buf.numpy(), neg_cent.device, neg_cent.dtype)

except ImportError:
    # —— 纯 NumPy 回退（与 engine/mtts_engine/finetune.py 的生产版逐字一致）——
    # 供 check_env.py 等外部探测：False = 未编译，慢 20%~40% 但语义一致
    _FAST = False

    def maximum_path(neg_cent, mask):
        """纯 NumPy 版最大路径（training-time alignment）。

        必须与 `vendor/vits_chinese/monotonic_align/core.pyx` **逐行为**对齐：
        - DP 只在 `[max(0, t_x + y - t_y), min(t_x, y + 1))` 对角带内累加；
        - 回溯按音频帧逐行写 1，文本索引只单调前进。

        ⚠️ 旧实现是「无约束整网格 DP + 自由回溯」，路径可以斜着走，
        点数远少于音频帧数。而 `SynthesizerTrn.forward` 用
        `w = attn.sum(2)` 作为 duration predictor 的时长监督 —— 路径漏帧
        会让监督总帧数从真实音频帧数缩到接近「文本 token 数」，dp 因此
        学会「每个 token 只占一帧」。交付态合成时长被压掉近一半，音素挤在
        一起，ASR 完全听不出内容（2026-11-16 实测 CER 0.8~1.0，底模正常）。
        第一维是音频帧（t_y），第二维是文本 token（t_x）。
        """
        neg, t_ys, t_xs = _prepare(neg_cent, mask)
        b, t_y_all, t_x_all = neg.shape
        # 缓冲复用前清零（同 Cython 分支：padded 区残留会污染下游 attn/w）
        path_buf = _pinned_buffer(neg.shape, torch.int32)
        path_buf.zero_()
        path = path_buf.numpy()
        max_neg = np.float32(-1e9)
        for i in range(b):
            t_y, t_x = int(t_ys[i]), int(t_xs[i])
            if t_y <= 0 or t_x <= 0:
                continue
            value = neg[i, :t_y, :t_x].copy()
            # 带约束 DP（内层对同一 y 的 x 区间做向量化，语义同 core.pyx）
            for y in range(t_y):
                lo = max(0, t_x + y - t_y)
                hi = min(t_x, y + 1)
                if lo >= hi:
                    continue
                xs = np.arange(lo, hi)
                # 前驱 1：(y-1, x)，文本前进而音频不动；上游约定 x==y 时禁用
                v_cur = np.where(xs == y, max_neg, value[y - 1, xs])
                # 前驱 2：(y-1, x-1)，文本与音频同时前进；x==0 时无前驱
                v_prev = np.where(
                    xs == 0,
                    np.float32(0.0) if y == 0 else max_neg,
                    value[y - 1, np.maximum(xs - 1, 0)],
                )
                value[y, xs] += np.maximum(v_prev, v_cur)
            # 回溯：每个音频帧恰好一个 1（attn 必须覆盖整个时序），
            # 文本索引只减不增 —— 这是 dp 时长监督正确的关键不变量
            index = t_x - 1
            for y in range(t_y - 1, -1, -1):
                path[i, y, index] = 1
                if index != 0 and (index == y or value[y - 1, index] < value[y - 1, index - 1]):
                    index -= 1
            assert int(path[i, :t_y].sum()) == t_y
        return _path_to_device(path, neg_cent.device, neg_cent.dtype)


# ── torch.compile 豁免：maximum_path 强制 eager ──
# 本函数含全局 pinned 缓冲池、.numpy()、cuda synchronize 与 CPU 串行 DP——
# dynamo 对它的编译决策不稳定（有时 break 有时 inline），而 inductor 给
# 这类「全局复用 tensor + in-place + CPU kernel」图生成的 wrapper 本身有
# bug（UnboundLocalError，2026-11-28 torch2.13 实测炸掉训练）。DP 是 CPU
# 串行算法编译无收益，禁编零损失。
if hasattr(torch, "compiler") and hasattr(torch.compiler, "disable"):
    maximum_path = torch.compiler.disable(maximum_path)
