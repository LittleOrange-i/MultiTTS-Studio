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

## 可选加速（Linux/gcc 环境，一行命令）

    cd monotonic_align && python setup.py build_ext --inplace

core.pyx 是纯 C 扩展（prange 多线程），不依赖 CUDA —— NVIDIA/AMD 环境都能编。
"""
import numpy as np
import torch

try:
    # 编译过的 Cython 扩展与本文件同目录（setup.py build_ext --inplace 的产物）
    from .core import maximum_path_c

    # 供 check_env.py 等外部探测当前用的是快慢哪条路径
    _FAST = True

    def maximum_path(neg_cent, mask):
        """Cython 版包装（与上游 core 调用方式一致）。"""
        device, dtype = neg_cent.device, neg_cent.dtype
        neg = neg_cent.detach().cpu().numpy().astype(np.float32)
        m = mask.detach().cpu().numpy()
        path = np.zeros(neg.shape, dtype=np.int32)
        t_t_max = m.sum(1)[:, 0].astype(np.int32)  # 音频帧有效长度
        t_s_max = m.sum(2)[:, 0].astype(np.int32)  # 文本 token 有效长度
        maximum_path_c(path, neg, t_t_max, t_s_max)
        return torch.from_numpy(path).to(device=device, dtype=dtype)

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
        neg = neg_cent.detach().cpu().numpy().astype(np.float32)
        m = mask.detach().cpu().numpy()
        b, t_y_all, t_x_all = neg.shape
        path = np.zeros((b, t_y_all, t_x_all), dtype=np.int32)
        t_ys = m.sum(axis=1)[:, 0].astype(np.int32)  # 音频帧有效长度
        t_xs = m.sum(axis=2)[:, 0].astype(np.int32)  # 文本 token 有效长度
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
        return torch.from_numpy(path).to(device=neg_cent.device, dtype=neg_cent.dtype)
