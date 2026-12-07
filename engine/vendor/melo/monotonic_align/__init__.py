"""纯 NumPy 最大路径 DP（训练期对齐用）。

官方实现依赖 Cython 编译的 core.maximum_path_jit；为免去用户装 MSVC 编译器，
这里提供与 finetune.py 桩同源的纯 NumPy 实现（VITS 标准 maximum_path，
逐行为对齐：对角带约束 DP + 每音频帧恰写一个 1）。推理路径不经过本模块。
"""
from __future__ import annotations

import numpy as np


def maximum_path(neg_cent, mask):
    import torch
    neg = neg_cent.detach().cpu().numpy().astype(np.float32)
    m = mask.detach().cpu().numpy()
    b, t_y_all, t_x_all = neg.shape
    path = np.zeros((b, t_y_all, t_x_all), dtype=np.int32)
    t_ys = m.sum(axis=1)[:, 0].astype(np.int32)
    t_xs = m.sum(axis=2)[:, 0].astype(np.int32)
    max_neg = np.float32(-1e9)
    for i in range(b):
        t_y, t_x = int(t_ys[i]), int(t_xs[i])
        if t_y <= 0 or t_x <= 0:
            continue
        value = neg[i, :t_y, :t_x].copy()
        for y in range(t_y):
            lo = max(0, t_x + y - t_y)
            hi = min(t_x, y + 1)
            if lo >= hi:
                continue
            xs = np.arange(lo, hi)
            v_cur = np.where(xs == y, max_neg, value[y - 1, xs])
            v_prev = np.where(
                xs == 0,
                np.float32(0.0) if y == 0 else max_neg,
                value[y - 1, np.maximum(xs - 1, 0)],
            )
            value[y, xs] += np.maximum(v_prev, v_cur)
        index = t_x - 1
        for y in range(t_y - 1, -1, -1):
            path[i, y, index] = 1
            if index != 0 and (index == y or value[y - 1, index] < value[y - 1, index - 1]):
                index -= 1
        assert int(path[i, :t_y].sum()) == t_y
    return torch.from_numpy(path).to(device=neg_cent.device, dtype=neg_cent.dtype)
