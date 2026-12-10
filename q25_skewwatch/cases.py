
"""样本流构造（按种子生成；验收侧另有未公开的病态构造）。

一条样本流是一片字节：每 8 字节为本机小端双精度取值，取值个数不限。
"""
import array
import os
import random

MAXN = 1048576
PUBLIC = ("uniform", "skewed", "heavy", "bimodal", "offset", "huge",
          "scaled", "near", "single", "triple", "bulk", "big", "empty")

if os.sys.byteorder != "little":
    raise RuntimeError("本机不是小端")


def _blob(vals):
    return array.array("d", vals).tobytes()


def stream(case="uniform", seed=7, n=None):
    """返回 (字节串, 取值个数)。"""
    rnd = random.Random(seed)
    if case == "empty":
        return b"", 0
    if case == "single":
        return _blob([2.5]), 1
    if case == "triple":
        return _blob([1.0, 4.0, -2.5]), 3
    if case == "uniform":
        size = n or 512
        return _blob([rnd.uniform(-3.0, 3.0) for _ in range(size)]), size
    if case == "skewed":
        size = n or 512
        return _blob([rnd.expovariate(0.5) for _ in range(size)]), size
    if case == "heavy":
        size = n or 512
        out = []
        for _ in range(size):
            if rnd.random() < 0.07:
                out.append(rnd.gauss(0.0, 60.0))
            else:
                out.append(rnd.gauss(0.0, 1.0))
        return _blob(out), size
    if case == "bimodal":
        size = n or 512
        out = [(-4.0 if rnd.random() < 0.5 else 4.0) + rnd.gauss(0.0, 0.25)
               for _ in range(size)]
        return _blob(out), size
    if case == "offset":
        size = n or 512
        return _blob([1e12 + rnd.gauss(0.0, 1.0) for _ in range(size)]), size
    if case == "huge":
        size = n or 512
        return _blob([rnd.gauss(0.0, 1.0) * 1e150 for _ in range(size)]), size
    if case == "scaled":
        size = n or 512
        return _blob([rnd.gauss(0.0, 1.0) * 2.0 ** 150 for _ in range(size)]), size
    if case == "near":
        size = n or 512
        out = [1.0 + (i % 5) * 2.220446049250313e-16 for i in range(size)]
        return _blob(out), size
    if case == "bulk":
        size = n or 4096
        return _blob([rnd.uniform(-2.0, 2.0) for _ in range(size)]), size
    if case == "big":
        size = n or 524288
        return _blob([rnd.uniform(-2.0, 2.0) for _ in range(size)]), size
    raise ValueError(case)


def blob(n, seed=5):
    """同分布的一整片取值（大档位用）。"""
    rnd = random.Random(seed)
    return _blob([rnd.uniform(-2.0, 2.0) for _ in range(n)])


def gen_values(n, seed=5):
    """同分布的一次性流（大档位用，避免一次铺满内存）。"""
    rnd = random.Random(seed)
    i = 0
    while i < n:
        yield _blob([rnd.uniform(-2.0, 2.0)])
        i += 1


def split(data, mode="whole", seed=7, k=2):
    """把字节串切成片段列表（whole / byte / value / pairs / random）。"""
    n = len(data)
    if mode == "whole":
        return [data]
    if mode == "byte":
        return [data[i:i + 1] for i in range(n)] or [b""]
    if mode == "pairs":
        return [data[i:i + 2] for i in range(0, n, 2)] or [b""]
    if mode == "value":
        return [data[i:i + 8] for i in range(0, n, 8)] or [b""]
    if mode == "random":
        rnd = random.Random(seed)
        cuts = sorted(rnd.sample(range(1, n), min(k, max(n - 1, 0)))) if n > 1 else []
        out = []
        prev = 0
        for c in cuts:
            out.append(data[prev:c])
            prev = c
        out.append(data[prev:])
        return out
    raise ValueError(mode)
