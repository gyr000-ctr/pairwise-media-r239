
"""分片构造（按种子生成；验收侧另有未公开的病态构造）。

一个分片是一片字节：每 8 字节为本机小端双精度取值，分片长度可以是 0。
"""
import array
import os
import random

MAXSHARD = 262144
PUBLIC = ("uniform", "single", "sparse", "cancel", "scale", "subnormal",
          "many", "bulk", "big", "empty")

if os.sys.byteorder != "little":
    raise RuntimeError("本机不是小端")


def _blob(vals):
    return array.array("d", vals).tobytes()


def shards(case="uniform", seed=7):
    """返回 (分片列表, 取值总数)。"""
    rnd = random.Random(seed)
    if case == "empty":
        return [], 0
    if case == "single":
        return [_blob([3.25])], 1
    if case == "sparse":
        out = [_blob([]), _blob([1.0]), _blob([]), _blob([]), _blob([-2.0, 4.0]),
               _blob([]), _blob([0.5])]
        return out, 4
    if case == "cancel":
        out = [_blob([1e16]), _blob([1.0]), _blob([-1e16]),
               _blob([3.0]), _blob([-3.0]), _blob([1e-16])]
        return out, 6
    if case == "scale":
        out = [_blob([1e150, -1e150, 5e149]), _blob([-5e149]),
               _blob([1e-150, 3e-150]), _blob([1e150])]
        return out, 7
    if case == "subnormal":
        out = [_blob([5e-324, 5e-324]), _blob([-5e-324]),
               _blob([1e-322]), _blob([-3e-323, 5e-324])]
        return out, 6
    if case == "uniform":
        out = [_blob([rnd.gauss(0.0, 1.0) for _ in range(32)]) for _ in range(64)]
        return out, 64 * 32
    if case == "many":
        out = [_blob([rnd.uniform(-1.0, 1.0) for _ in range(4)]) for _ in range(1024)]
        return out, 1024 * 4
    if case == "bulk":
        out = [_blob([rnd.gauss(0.0, 1.0) for _ in range(128)]) for _ in range(32)]
        return out, 32 * 128
    if case == "big":
        out = [_blob([rnd.gauss(0.0, 1.0) for _ in range(2048)]) for _ in range(256)]
        return out, 256 * 2048
    raise ValueError(case)


def overflow_blob():
    """两个就能超出双精度上限的取值。"""
    return _blob([1.7e308])


def nan_blob():
    return _blob([float("nan")])


def inf_blob():
    return _blob([float("inf")])


def regroup(blob, per):
    """把一整片取值按每片 per 个重新切块（per 为 0 表示每片一个取值）。"""
    if per == 0:
        return [blob[i:i + 8] for i in range(0, len(blob), 8)]
    step = per * 8
    return [blob[i:i + step] for i in range(0, len(blob), step)]


def orders(k, seed=7):
    """返回若干种合并顺序（片下标序列的配对方式）。"""
    rnd = random.Random(seed)
    seq = list(range(k))
    out = {"left": list(seq), "right": list(reversed(seq))}
    rnd.shuffle(seq)
    out["shuffle"] = list(seq)
    out["butterfly"] = list(range(0, k, 2)) + list(range(1, k, 2))
    return out
