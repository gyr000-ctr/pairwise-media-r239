
"""帧流构造（按种子生成；验收侧另有未公开的畸形构造）。

帧布局（小端）：
  [0:2]   魔数 u16 = 0xFFA5
  [2]     版本字段宽度 w，取值 1 / 2 / 4
  [3:3+w] 版本号（低字节 1..3，其余字节必须为 0）
  [3+w]   帧类型：0x01 数据帧 / 0x02 分段帧
  [4+w:8+w]   载荷长度 u32
  [8+w:12+w]  分段号 u32
  [12+w:16+w] 载荷 adler32 u32
头部共 16+w 字节，随后是载荷。数据帧载荷前 8 字节是一个 f64 取值，余下为内容字节。

返回 (字节串, 帧边界偏移列表)。
"""
import random
import struct
import zlib

MAGIC = 0xFFA5
WIDTH = {1: 1, 2: 2, 3: 4}


def frame(ver, kind, payload=b"", seg=0, adler=None, magic=MAGIC, hi=0):
    """拼一个帧。hi 非零时写进版本字段的高位字节（用于畸形构造）。"""
    w = WIDTH[ver]
    a = (zlib.adler32(payload) & 0xFFFFFFFF) if adler is None else (adler & 0xFFFFFFFF)
    head = (struct.pack("<H", magic) + bytes([w, ver]) + bytes([hi]) * (w - 1)
            + bytes([kind]) + struct.pack("<III", len(payload), seg, a))
    return head + bytes(payload)


def data_frame(ver, value, content=b"", seg=0, **kw):
    return frame(ver, 1, struct.pack("<d", value) + content, seg, **kw)


def seg_frame(ver, seg=0, **kw):
    return frame(ver, 2, b"", seg, **kw)


def _join(parts):
    out = b"".join(parts)
    marks = []
    at = 0
    for p in parts:
        marks.append(at)
        at += len(p)
    marks.append(at)
    return out, marks


def stream(case="mixed", seed=7):
    """返回 (字节串, 帧边界偏移列表)。"""
    rnd = random.Random(seed)
    parts = []
    if case == "empty":
        return b"", [0]
    if case == "v1":
        parts.append(seg_frame(1, 0))
        for i in range(24):
            parts.append(data_frame(1, rnd.uniform(-2.0, 2.0),
                                    bytes([65 + i % 26]) * (1 + i % 17), 0))
    elif case == "v2":
        parts.append(seg_frame(2, 1))
        for i in range(18):
            parts.append(data_frame(2, rnd.gauss(0.0, 1.0),
                                    bytes([97 + i % 26]) * (1 + i % 29), 1))
    elif case == "v3":
        parts.append(seg_frame(3, 2))
        for i in range(18):
            parts.append(data_frame(3, rnd.uniform(-5.0, 5.0),
                                    bytes([48 + i % 10]) * (1 + i % 31), 2))
    elif case == "mixed":
        for s in range(4):
            parts.append(seg_frame((1, 2, 3, 2)[s], s))
            for i in range(6):
                ver = (1, 2, 3, 2)[(s + i) % 4]
                parts.append(data_frame(ver, rnd.gauss(0.0, 1.0),
                                        bytes([33 + (i * 7 + j) % 90
                                               for j in range(1 + i % 40)]), s))
    elif case == "noseg":
        for i in range(12):
            parts.append(data_frame((1, 3, 2)[i % 3], rnd.uniform(-1.0, 1.0),
                                    bytes([7 + i]) * (i % 5), 0))
    elif case == "emptyseg":
        for s in range(5):
            parts.append(seg_frame((1, 2, 3)[s % 3], s))
            if s % 2:
                continue
            parts.append(data_frame(1, float(s), b"", s))
    elif case == "long":
        for i in range(6):
            parts.append(seg_frame((1, 2, 3)[i % 3], i))
            parts.append(data_frame((1, 2, 3)[i % 3], rnd.uniform(-3.0, 3.0),
                                    bytes([(i * 31 + j) & 0xFF for j in range(1024)]), i))
    elif case == "numeric":
        vals = (1e16, 1.0, -1e16, 5e-324, -5e-324, 1e150, -1e150, 3.5)
        parts.append(seg_frame(1, 0))
        for i, v in enumerate(vals):
            parts.append(data_frame((1, 2, 3)[i % 3], v, bytes([(i + 1) * 3]) * (1 + i), 0))
    elif case == "tiny":
        for i in range(3):
            parts.append(seg_frame((1, 2, 3)[i], i))
            parts.append(data_frame((1, 2, 3)[i], 1.5 - i, bytes([7 + i]), i))
    elif case == "bulk":
        for s in range(8):
            parts.append(seg_frame(1, s))
            for i in range(16):
                parts.append(data_frame(1, 0.25, bytes([i & 0xFF]) * 512, s))
    elif case == "huge":
        for s in range(64):
            parts.append(seg_frame(1, s))
            for i in range(16):
                parts.append(data_frame(1, 0.25, bytes([i & 0xFF]) * 512, s))
    else:
        raise ValueError(case)
    return _join(parts)


def split(data, mode="whole", seed=7, k=2):
    """把字节串切成片段列表（whole / byte / pairs / random / marks）。"""
    n = len(data)
    if mode == "whole":
        return [data]
    if mode == "byte":
        return [data[i:i + 1] for i in range(n)] or [b""]
    if mode == "pairs":
        return [data[i:i + 2] for i in range(0, n, 2)] or [b""]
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
