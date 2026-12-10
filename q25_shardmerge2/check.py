
"""公开检查：功能 / 精度 / 资源 / 边界 / 性能 / 稳定性，与两条参照同时比对。"""
import gc
import math
import random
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
MAXVALS = 1048576
MAXSHARD = 262144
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
            big()
            dt = time.perf_counter() - t0
            if dt < tb:
                tb = dt
        return ta / n_small, tb / n_big
    finally:
        gc.enable()


def flatten(parts):
    blob = b"".join(parts)
    return [x for x in memoryview(blob).cast("d")]


def exact_total(parts):
    """第二条参照：整批取值一次精确有理数求和后正确舍入。"""
    vals = flatten(parts)
    if not vals:
        return {"n": 0, "total": 0.0}
    tot = Fraction(0)
    for x in vals:
        if x != x or x == INF or x == -INF:
            raise ValueError(40002)
        tot += Fraction(x)
    f = float(tot)
    if f == INF or f == -INF:
        raise ValueError(40004)
    return {"n": len(vals), "total": f}


def build(parts, order=None):
    """按 order 的下标序列逐片左折合并。"""
    hs = [core.partial(p) for p in parts]
    if not hs:
        return core.partial(b"")
    if order is None:
        order = range(len(hs))
    acc = hs[order[0]]
    for k in list(order)[1:]:
        acc = core.merge(acc, hs[k])
    return acc


def tree(parts, rnd):
    """随机配对树。"""
    hs = [core.partial(p) for p in parts]
    if not hs:
        return core.partial(b"")
    while len(hs) > 1:
        rnd.shuffle(hs)
        nxt = []
        for i in range(0, len(hs) - 1, 2):
            nxt.append(core.merge(hs[i], hs[i + 1]))
        if len(hs) % 2:
            nxt.append(hs[-1])
        hs = nxt
    return hs[0]


def verify(got, exp, tag):
    if not isinstance(got, dict):
        fail("%s 返回值不是字典" % tag)
    if got.get("n") != exp["n"]:
        fail("%s n=%r 期望 %r" % (tag, got.get("n"), exp["n"]))
    try:
        t = float(got["total"])
    except (KeyError, TypeError, ValueError):
        fail("%s total 不是数值" % tag)
    if t != exp["total"] and abs(t - exp["total"]) > REL * max(abs(exp["total"]), 1e-300):
        fail("%s total=%r 期望 %r" % (tag, t, exp["total"]))


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak


def main():
    # 一、功能：多种分片形态 × 任意合并顺序（左折 / 右折 / 乱序 / 蝴蝶 / 随机配对树）
    for case in ("uniform", "single", "sparse", "cancel", "scale", "subnormal"):
        parts, nvals = cases.shards(case, 7)
        exp = exact_total(parts)
        if exp["n"] != nvals:
            fail("%s 语料取值数 %d 与期望 %d 不符" % (case, exp["n"], nvals))
        verify(core.finalize(build(parts)), exp, case + "/左折")
        rnd = random.Random(11)
        for name, order in cases.orders(len(parts), seed=3).items():
            verify(core.finalize(build(parts, order)), exp, "%s/%s" % (case, name))
        for _ in range(6):
            verify(core.finalize(tree(parts, rnd)), exp, case + "/配对树")
        ref = witness.finalize(witness.merge_all(parts))
        if ref["n"] != exp["n"] or ref["total"] != exp["total"]:
            fail("%s 只读参照与整块重算不一致" % case)

    # 二、任意分片粒度：同一批取值按每片 1 / 8 / 1024 个与整片重切，合计逐位相同
    whole, nvals = cases.shards("bulk", 13)
    blob = b"".join(whole)
    base = None
    for per in (0, 8, 1024, 10 ** 9):
        parts = cases.regroup(blob, per)
        got = core.finalize(build(parts))
        if base is None:
            base = got
            verify(got, exact_total(parts), "粒度%d" % per)
        elif got["total"] != base["total"]:
            fail("每片 %d 个取值时合计 %r 与 %r 不同位" % (per, got["total"],
                                                          base["total"]))
        if got["n"] != base["n"]:
            fail("每片 %d 个取值时取值数变了" % per)

    # 三、精度：1e16 近抵消、1e±150 混排、次正规、极大量级
    for case in ("cancel", "scale", "subnormal"):
        parts, _n = cases.shards(case, 9)
        exp = exact_total(parts)
        got = core.finalize(build(parts))
        verify(got, exp, case + "/精确")
        if got["total"] != exp["total"]:
            fail("%s 合计 %r 与精确舍入 %r 不同位" % (case, got["total"], exp["total"]))
    wide = [b"".join(cases.shards("scale", 21)[0])]
    if core.finalize(build(wide))["total"] != exact_total(wide)["total"]:
        fail("整批 1e±150 混排未按精确和舍入")

    # 四、边界与畸形：致命型逐类唯一编号，跳过型继续
    good, _n = cases.shards("uniform", 5)
    bad = [
        (40001, [b"\x00" * 7]),
        (40001, [b"\x00" * 9]),
        (40002, [cases.nan_blob()]),
        (40002, [cases.inf_blob()]),
        (40003, [b"\x00" * (8 * (MAXSHARD + 1))]),
    ]
    for code, parts in bad:
        try:
            core.partial(parts[0])
            fail("畸形分片 %d 未报错" % code)
        except ValueError as e:
            if not e.args or e.args[0] != code:
                fail("畸形分片错误码 %r 期望 %d" % (e.args[:1], code))
        except Exception as e:  # noqa: BLE001
            fail("畸形分片抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))
    verify(core.finalize(build(good)), exact_total(good), "坏分片之后复算")

    # 五、跳过型：空分片不贡献取值；合计超出双精度上限返回唯一编号
    blank = core.partial(b"")
    got = core.finalize(core.merge(blank, blank))
    if got["n"] != 0 or got["total"] != 0.0:
        fail("空分片句柄 %r 不对" % (got,))
    with_blank = [b"", good[0], b"", b""] + list(good[1:])
    verify(core.finalize(build(with_blank)), exact_total(good), "空分片混入")
    try:
        core.finalize(core.merge(core.partial(cases.overflow_blob()),
                                 core.partial(cases.overflow_blob())))
        fail("超上限合计未报错")
    except ValueError as e:
        if not e.args or e.args[0] != 40004:
            fail("超上限错误码 %r 期望 40004" % (e.args[:1],))

    # 六、资源：4 KB / 1 MB / 4 MB 三档，新增内存峰值与合并工作区
    core.reset_stats()
    bigblob = b"".join(cases.shards("big", 5)[0])
    for name, size in (("4KB", 4096), ("1MB", 1 << 20), ("4MB", 4 << 20)):
        blob = bigblob[:size]
        half = (len(blob) // 16) * 8
        left_blob = blob[:half]
        right_blob = blob[half:]
        left = core.partial(left_blob)
        right = core.partial(right_blob)
        _r, peak = peak_of(lambda: core.partial(left_blob))
        if peak > MEM_MAX:
            fail("%s 单次分片新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))
        _r, peak = peak_of(lambda: core.merge(left, right))
        if peak > MEM_MAX:
            fail("%s 单次合并新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))
        _r, peak = peak_of(lambda: core.finalize(core.merge(left, right)))
        if peak > MEM_MAX:
            fail("%s 收尾新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))
    st = core.stats()
    if st.get("alloc", 0) != 0:
        fail("合并工作区被新增分配了 %d 次" % st["alloc"])

    # 七、性能：与只读参照比吞吐，且规模放大 10 倍后下降不超过 10%
    bulk, nbulk = cases.shards("bulk", 12)
    tb, tn = best_pair(lambda: witness.finalize(witness.merge_all(bulk)),
                       lambda: core.finalize(build(bulk)))
    verify(core.finalize(build(bulk)), exact_total(bulk), "性能档")
    ratio = tb / max(tn, 1e-9)
    if ratio < ACCEL:
        fail("吞吐只有只读参照的 %.2f 倍（参照 %.2f ms，当前 %.3f ms）"
             % (ratio, tb * 1e3, tn * 1e3))
    small = cases.shards("bulk", 21)[0]
    big = cases.shards("bulk", 22)[0]
    t_small, t_big = per_value_pair(lambda: core.finalize(build(small)),
                                    lambda: core.finalize(build(big * 10)),
                                    sum(len(p) // 8 for p in small),
                                    sum(len(p) // 8 for p in big * 10))
    if t_big > (1.0 + DROP) * t_small:
        fail("规模放大 10 倍后每取值耗时从 %.1f ns 涨到 %.1f ns（超过 %.0f%%）"
             % (t_small * 1e9, t_big * 1e9, DROP * 100))

    # 八、稳定性：八线程并发结果与单线程逐位一致
    docs = []
    for case in ("uniform", "sparse", "cancel", "scale"):
        parts, _n = cases.shards(case, 41)
        docs.append((parts, exact_total(parts)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                parts, exp = docs[(k + r) % len(docs)]
                rnd = random.Random(k * 7 + r)
                verify(core.finalize(tree(parts, rnd)), exp, "并发%d" % k)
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
    for parts, exp in docs:
        verify(core.finalize(build(parts)), exp, "并发后复算")
    hot, _n = cases.shards("uniform", 31)
    exp = exact_total(hot)
    for _ in range(100):
        verify(core.finalize(build(hot, list(reversed(range(len(hot)))))), exp,
               "高频调用")

    # 九、工具链
    import bench
    bench.main()
    print("OK shardmerge2")
    sys.exit(0)


if __name__ == "__main__":
    main()
