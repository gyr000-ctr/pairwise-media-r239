
"""公开检查：功能 / 精度 / 资源 / 边界 / 性能 / 稳定性，与两条参照同时比对。"""
import gc
import math
import random
import struct
import sys
import threading
import time
import tracemalloc
from fractions import Fraction

import cases
import core
import witness

REL = 1e-12
MEM_MAX = 4096
ACCEL = 20.0
DROP = 0.10
MAXDIM = 64
MAXROWS = 262144
INF = float("inf")


def fail(msg):
    print("FAIL %s" % msg)
    sys.exit(1)


def best_pair(a, b, reps=3):
    """参照实现与当前实现交错计时，各取最小值，抵消机器抖动。"""
    gc.disable()
    try:
        ta = float("inf")
        tb = float("inf")
        for _ in range(reps):
            t0 = time.perf_counter()
            a()
            dt = time.perf_counter() - t0
            if dt < ta:
                ta = dt
            t0 = time.perf_counter()
            b()
            dt = time.perf_counter() - t0
            if dt < tb:
                tb = dt
        return ta, tb
    finally:
        gc.enable()


def per_value_pair(small, big, n_small, n_big, reps=9):
    """大小两档交错计时并各取最小值，返回每个取值的耗时（秒）。"""
    gc.disable()
    try:
        ta = float("inf")
        tb = float("inf")
        for _ in range(reps):
            t0 = time.perf_counter()
            small()
            dt = time.perf_counter() - t0
            if dt < ta:
                ta = dt
            t0 = time.perf_counter()
            b = big
            b()
            dt = time.perf_counter() - t0
            if dt < tb:
                tb = dt
        return ta / n_small, tb / n_big
    finally:
        gc.enable()


def parse(blob):
    """第二条参照：整块顺序读，按列重排后逐维精确蒸馏。"""
    if len(blob) < 16:
        raise ValueError(40001)
    rows = int.from_bytes(blob[0:4], "little")
    dim = int.from_bytes(blob[4:8], "little")
    if rows == 0 or dim == 0:
        raise ValueError(40001)
    if any(blob[8:16]):
        raise ValueError(40002)
    if dim > MAXDIM or rows > MAXROWS:
        raise ValueError(40004)
    cols = [[] for _ in range(dim)]
    at = 16
    used = 0
    while used < rows:
        if at + dim * 8 > len(blob):
            break
        for j in range(dim):
            v = struct.unpack_from("<d", blob, at + j * 8)[0]
            if v != v or v == INF or v == -INF:
                raise ValueError(40003)
            cols[j].append(v)
        at += dim * 8
        used += 1
    if used == rows and at < len(blob):
        raise ValueError(40004)
    return used, dim, cols, at


def exact_stats(blob):
    used, dim, cols, _at = parse(blob)
    means = [0.0] * dim
    stds = [0.0] * dim
    skipped = 0
    ms = []
    vs = []
    for j in range(dim):
        col = cols[j]
        if not col:
            skipped += 1
            continue
        tot = Fraction(0)
        for x in col:
            tot += Fraction(x)
        mu = tot / len(col)
        dev = Fraction(0)
        for x in col:
            d = Fraction(x) - mu
            dev += d * d
        var = dev / len(col)
        m = float(mu)
        sd = math.sqrt(float(var))
        means[j] = m
        if sd <= 1e-120:
            skipped += 1
            continue
        stds[j] = sd
        ms.append(abs(m))
        vs.append(float(var))
    return {"n": used, "dim": dim, "mean_abs_sum": math.fsum(ms),
            "var_sum": math.fsum(vs), "skipped_dims": skipped,
            "dims_mean": means, "dims_std": stds}


def exact_norm(blob, st):
    used, dim, cols, _at = parse(blob)
    skipped = 0
    vals = []
    for j in range(dim):
        sd = st["dims_std"][j]
        if sd == 0.0:
            skipped += 1
            continue
        m = st["dims_mean"][j]
        for x in cols[j]:
            vals.append(abs((x - m) / sd))
    return {"norm_abs_max": max(vals) if vals else 0.0,
            "norm_abs_sum": math.fsum(vals), "skipped_dims": skipped}


def verify_stats(got, exp, tag):
    if not isinstance(got, dict):
        fail("%s 返回值不是字典" % tag)
    for k in ("n", "dim", "skipped_dims"):
        if got.get(k) != exp[k]:
            fail("%s %s=%r 期望 %r" % (tag, k, got.get(k), exp[k]))
    for k in ("mean_abs_sum", "var_sum"):
        try:
            g = float(got.get(k))
        except (TypeError, ValueError):
            fail("%s %s 不是数值" % (tag, k))
        if abs(g - exp[k]) > REL * max(abs(exp[k]), 1e-300):
            fail("%s %s=%r 期望 %r" % (tag, k, g, exp[k]))


def verify_norm(got, exp, tag):
    if not isinstance(got, dict):
        fail("%s 返回值不是字典" % tag)
    if got.get("skipped_dims") != exp["skipped_dims"]:
        fail("%s skipped_dims=%r 期望 %r" % (tag, got.get("skipped_dims"),
                                             exp["skipped_dims"]))
    for k in ("norm_abs_max", "norm_abs_sum"):
        try:
            g = float(got.get(k))
        except (TypeError, ValueError):
            fail("%s %s 不是数值" % (tag, k))
        if abs(g - exp[k]) > REL * max(abs(exp[k]), 1e-300):
            fail("%s %s=%r 期望 %r" % (tag, k, g, exp[k]))


def both(blob, parts, tag):
    exp = exact_stats(blob)
    verify_stats(core.batch_stats(parts), exp, tag + "/逐列重算")
    ref = witness.batch_stats(parts)
    verify_stats(core.batch_stats(parts), ref, tag + "/只读参照")
    st = core.batch_stats(parts)
    verify_norm(core.apply(parts, st), exact_norm(blob, exp), tag + "/归一化重算")
    verify_norm(core.apply(parts, st), witness.apply(parts, exp), tag + "/归一化参照")


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak


def main():
    # 一、功能：多种批形态 × 任意切分四粒度（整批 / 逐取值 / 逐行 / 随机千组）
    for case in ("uniform", "wide", "single", "const", "mixed"):
        raw, marks = cases.batch(case, 7)
        dim = int.from_bytes(raw[4:8], "little")
        exp = exact_stats(raw)
        for mode, k in (("whole", 0), ("value", 0), ("row", 0),
                        ("random", 2), ("random", 5), ("random", 23), ("random", 1000)):
            parts = cases.split(raw, mode, seed=k, k=k, dim=dim)
            verify_stats(core.batch_stats(parts), exp, "%s/%s%d" % (case, mode, k))
            verify_stats(core.batch_stats(parts), witness.batch_stats(parts),
                         "%s/%s%d" % (case, mode, k))
            st = core.batch_stats(parts)
            verify_norm(core.apply(parts, st), exact_norm(raw, exp),
                        "%s/%s%d 归一化" % (case, mode, k))
        if dim <= 8:
            for k in (2, 3):
                parts = cases.split(raw, "byte", seed=k, k=k, dim=dim)
                verify_stats(core.batch_stats(parts), exp, "%s/逐字节%d" % (case, k))
        for k in (2, 3, 5):
            parts = [raw[:marks[0] + 0]]
            cuts = [marks[(len(marks) - 1) * j // k] for j in range(1, k)]
            prev = 0
            for c in cuts:
                parts.append(raw[prev:c])
                prev = c
            parts.append(raw[prev:])
            verify_stats(core.batch_stats(parts), exp, "%s/行边界%d" % (case, k))

    # 二、批形态矩阵：同一实例连续处理不同批，切换后状态复位
    docs = []
    for case in ("uniform", "scale", "wide", "const", "single"):
        raw, _m = cases.batch(case, 13)
        docs.append((case, raw, exact_stats(raw)))
    for case, raw, exp in docs:
        verify_stats(core.batch_stats(cases.split(raw, "whole")), exp, case + "/连续1")
    for case, raw, exp in docs:
        verify_stats(core.batch_stats(cases.split(raw, "value")), exp, case + "/连续2")
    for case, raw, exp in docs:
        verify_stats(core.batch_stats(cases.split(raw, "whole")), exp, case + "/连续3")

    # 三、精度：1e15 偏移、1e150 尺度、近抵消、次正规与常量维
    for case in ("offset", "scale", "cancel", "subnormal", "const"):
        raw, _m = cases.batch(case, 9)
        both(raw, [raw], case)
        dim = int.from_bytes(raw[4:8], "little")
        for mode in ("value", "row"):
            both(raw, cases.split(raw, mode, dim=dim), "%s/%s" % (case, mode))

    # 四、边界与畸形：致命型逐类唯一编号，跳过型继续
    good, _m = cases.batch("uniform", 5)
    head = cases.header
    bad = [
        (40001, head(0, 4) + b"\x00" * 16),
        (40001, head(4, 0) + b"\x00" * 16),
        (40002, head(2, 2, 1) + struct.pack("<4d", 1.0, 2.0, 3.0, 4.0)),
        (40003, head(1, 2) + struct.pack("<2d", 1.0, float("nan"))),
        (40003, head(1, 2) + struct.pack("<2d", float("inf"), 1.0)),
        (40003, head(1, 2) + struct.pack("<2d", float("-inf"), 1.0)),
        (40004, head(2, 65) + b"\x00" * 16),
    ]
    for code, blob in bad:
        for parts in ([blob], [blob[i:i + 1] for i in range(len(blob))]):
            try:
                core.batch_stats(parts)
                fail("畸形批 %d 未报错" % code)
            except ValueError as e:
                if not e.args or e.args[0] != code:
                    fail("畸形批错误码 %r 期望 %d" % (e.args[:1], code))
            except Exception as e:  # noqa: BLE001
                fail("畸形批抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))
    verify_stats(core.batch_stats(cases.split(good, "value", dim=8)),
                 exact_stats(good), "坏批之后复算")

    # 五、跳过型：残行丢弃不报错、常量维计入 skipped_dims
    raw, marks = cases.batch("wide", 17)
    cut = marks[len(marks) // 2] + 7 * 8 + 3
    exp = exact_stats(raw[:cut])
    verify_stats(core.batch_stats([raw[:cut]]), exp, "残行丢弃")
    verify_stats(core.batch_stats([raw[:cut], b""]), exp, "残行丢弃带空片")
    const = cases.batch("const", 19)[0]
    st = core.batch_stats([const])
    if st["skipped_dims"] != 2:
        fail("常量维数 %r 期望 2" % (st["skipped_dims"],))
    nm = core.apply([const], st)
    if nm["skipped_dims"] != 2:
        fail("归一化常量维数 %r 期望 2" % (nm["skipped_dims"],))

    # 六、资源：4 KB / 1 MB / 4 MB 三档，新增内存峰值
    big, _m = cases.batch("big", 5)
    for name, blob in (("4KB", big[:4096]), ("1MB", big[:1 << 20]), ("4MB", big[:4 << 20])):
        st, peak = peak_of(lambda: core.batch_stats([blob]))
        if peak > MEM_MAX:
            fail("%s 单次调用新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))
        if st["n"] <= 0:
            fail("%s 没有整行" % name)
        nm, peak = peak_of(lambda: core.apply([blob], st))
        if peak > MEM_MAX:
            fail("%s 归一化新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))

    # 七、性能：与只读参照比吞吐，且规模放大 10 倍后下降不超过 10%
    bulk, _m = cases.batch("bulk", 12)
    tb, tn = best_pair(lambda: witness.batch_stats([bulk]),
                       lambda: core.batch_stats([bulk]))
    verify_stats(core.batch_stats([bulk]), exact_stats(bulk), "性能档")
    ratio = tb / max(tn, 1e-9)
    if ratio < ACCEL:
        fail("吞吐只有只读参照的 %.2f 倍（参照 %.1f ms，当前 %.3f ms）"
             % (ratio, tb * 1e3, tn * 1e3))
    small = cases.batch("bulk", 21)[0]
    bigp = cases.batch("big", 22)[0]
    core.batch_stats([small])
    core.batch_stats([bigp])
    t_small, t_big = per_value_pair(lambda: core.batch_stats([small]),
                                    lambda: core.batch_stats([bigp]),
                                    64 * 64, 1024 * 64)
    if t_big > (1.0 + DROP) * t_small:
        fail("规模放大 10 倍后每个取值耗时从 %.1f ns 涨到 %.1f ns（超过 %.0f%%）"
             % (t_small * 1e9, t_big * 1e9, DROP * 100))

    # 八、稳定性：八线程并发结果与单线程一致，连续高频调用不退化
    jobs = []
    for case in ("uniform", "wide", "offset", "const"):
        raw, _m = cases.batch(case, 41)
        jobs.append((raw, exact_stats(raw)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                raw, exp = jobs[(k + r) % len(jobs)]
                dim = int.from_bytes(raw[4:8], "little")
                parts = cases.split(raw, "value", dim=dim)
                verify_stats(core.batch_stats(parts), exp, "并发%d" % k)
                st = core.batch_stats(parts)
                verify_norm(core.apply(parts, st), exact_norm(raw, exp),
                            "并发%d 归一化" % k)
        except SystemExit:
            errors.append("线程 %d 断言失败" % k)
        except Exception as e:  # noqa: BLE001
            errors.append("线程 %d 抛 %r" % (k, e))

    threads = [threading.Thread(target=work, args=(k,)) for k in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if errors:
        fail("并发不一致: " + errors[0])
    hot, _m = cases.batch("uniform", 31)
    exp = exact_stats(hot)
    for _ in range(100):
        verify_stats(core.batch_stats([hot]), exp, "高频调用")

    # 九、工具链
    import bench
    bench.main()
    print("OK batchnorm")
    sys.exit(0)


if __name__ == "__main__":
    main()
