# -*- coding: utf-8 -*-
"""monotonic_align Cython 扩展编译脚本（2026-11-28 修复版）。

## 上游 bug 与本修复

上游写法 `cythonize("core.pyx")` 在本包的**单层目录**结构下会被新版 Cython
自动命名为 `monotonic_align.core`（因为本目录带 __init__.py，被识别成包名），
于是 `build_ext --inplace` 的落盘路径被推导成不存在的嵌套子目录：

    error: could not create 'monotonic_align/core.cpython-311-x86_64-linux-gnu.so':
    No such file or directory

（2026-11-27 魔搭真实部署实测报错，上游用双层嵌套目录掩盖了这一行为。）

修复方式：**显式声明扩展名为 `core`** —— 产物（core.cpython-*.so）直接落在
本目录、与 __init__.py 同级，`from .core import maximum_path_c` 命中；
同时改用 setuptools（Python 3.12 起删除了 distutils）并显式 language_level=2
（与上游默认一致，消除 FutureWarning）。

用法（不变）：
    cd monotonic_align && python setup.py build_ext --inplace

编译失败不影响训练：monotonic_align/__init__.py 会自动回退纯 NumPy 实现
（语义与 Cython 版逐行对齐），只是慢 20%~40%。
"""
from setuptools import Extension, setup

from Cython.Build import cythonize
import numpy

setup(
    name="monotonic_align",
    ext_modules=cythonize(
        # 显式扩展名 "core"：inplace 产物 = 本目录/core.cpython-*.so，
        # 不要改回字符串形式（"core.pyx"）——会被自动加包名前缀导致落盘路径错位。
        # -fopenmp：core.pyx 的 prange 必须带它才并行——2026-11-30 发现没开，
        # maximum_path_c 单线程跑在主进程（top 里 python 钉死单核 100%）。
        # OpenMP 是纯 CPU 编译特性，NVIDIA/AMD 主机的 gcc 都支持。
        [Extension("core", ["core.pyx"], include_dirs=[numpy.get_include()],
                   extra_compile_args=["-fopenmp"],
                   extra_link_args=["-fopenmp"])],
        language_level=2,
    ),
)
