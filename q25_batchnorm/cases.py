
"""批数据构造（按种子生成；验收侧另有未公开的病态构造）。

一批数据是一片字节：16 字节头（行数 u32、维数 u32、保留 u64 必须为 0），
随后是 行数×维数 个小端 f64，按行优先排列。批可以被任意切块，行的边界与
取值的边界都可能落在块中间。

返回 (字节串, 标记偏移列表)：标记是每行的起始偏移（含头之后的第 0 行）。
"""
import random
import struct

MAXDIM = 64
MAXROWS = 262144
PUBLIC = ("uniform", "wide", "single", "offset", "scale", "subnormal",
          "cancel", "const", "mixed", "bulk", "big", "empty")


def header(rows, dim, reserved=0):
    return struct.pack("<IIQ", rows, dim, reserved)


def batch(case="uniform", seed=7):
    """返回 (字节串, 行起始偏移列表)。"""
    rnd = random.Random(seed)
    if case == "empty":
        return header(0, 4), [0]
    if case == "single":
        rows, dim = 1, 1
        vals = [[rnd.gauss(0.0, 1.0)]]
    elif case == "uniform":
        rows, dim = 64, 8
        vals = [[rnd.gauss(0.0, 1.0) for _ in range(dim)] for _ in range(rows)]
    elif case == "wide":
        rows, dim = 16, 64
        vals = [[rnd.gauss(0.0, 1.0) for _ in range(dim)] for _ in range(rows)]
    elif case == "offset":
        rows, dim = 256, 4
        vals = [[1e15 + rnd.gauss(0.0, 0.5) for _ in range(dim)] for _ in range(rows)]
    elif case == "scale":
        rows, dim = 128, 4
        vals = [[rnd.gauss(0.0, 1.0) * 1e150 for _ in range(dim)] for _ in range(rows)]
    elif case == "subnormal":
        rows, dim = 32, 2
        vals = [[5e-324 * (1 + (i * 7 + j) % 9) for j in range(dim)] for i in range(rows)]
    elif case == "cancel":
        rows, dim = 64, 3
        vals = []
        for i in range(rows):
            row = []
            for j in range(dim):
                row.append(1e9 + (i * 2 - 63) + j * 0.25)
            vals.append(row)
    elif case == "const":
        rows, dim = 32, 6
        vals = []
        for _i in range(rows):
            row = [rnd.gauss(0.0, 1.0) for _ in range(dim)]
            row[1] = 7.5
            row[4] = 0.0
            vals.append(row)
    elif case == "mixed":
        rows, dim = 48, 5
        vals = []
        for i in range(rows):
            row = []
            for j in range(dim):
                e = (0, 3, -3, 150, -150, 0)[(i + j) % 6]
                row.append(rnd.gauss(0.0, 1.0) * 10.0 ** e)
            vals.append(row)
    elif case == "bulk":
        rows, dim = 64, 64
        vals = [[rnd.gauss(0.0, 1.0) for _ in range(dim)] for _ in range(rows)]
    elif case == "big":
        rows, dim = 1024, 64
        vals = [[rnd.gauss(0.0, 1.0) for _ in range(dim)] for _ in range(rows)]
    else:
        raise ValueError(case)
    out = [header(rows, dim)]
    marks = [0]
    at = 16
    for row in vals:
        marks.append(at)
        out.append(struct.pack("<%dd" % dim, *row))
        at += dim * 8
    if at >= 16:
        marks = [0] + marks[1:]
    return b"".join(out), marks


def split(data, mode="whole", seed=7, k=2, dim=8):
    """把字节串切成片段列表（whole / byte / value / row / random）。"""
    n = len(data)
    if mode == "whole":
        return [data]
    if mode == "byte":
        return [data[i:i + 1] for i in range(n)] or [b""]
    if mode == "value":
        return [data[i:i + 8] for i in range(0, n, 8)] or [b""]
    if mode == "row":
        step = 8 * dim
        head = data[:16]
        rest = data[16:]
        return [head] + [rest[i:i + step] for i in range(0, len(rest), step)]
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
