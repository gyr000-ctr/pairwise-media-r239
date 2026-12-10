
"""公开检查：不变量 / 精度 / 资源 / 边界 / 性能 / 稳定性，与两条参照同时比对。"""
import array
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
MAXN = 1048576
MAXCHUNKS = 65536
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


def load(blob):
    if len(blob) % 8:
        blob = blob[:len(blob) - len(blob) % 8]
    n = len(blob) // 8
    if n > MAXN:
        raise ValueError(40001)
    return [x for x in memoryview(blob).cast("d")]


def exact(blob):
    """第二条参照：整块逐值精确有理数原始幂和，一次成型。"""
    vals = load(blob)
    n = len(vals)
    if n == 0:
        return {"n": 0, "mean": 0.0, "var": 0.0, "skew": 0.0, "kurt": 0.0,
                "degenerate": 1}
    for x in vals:
        if x != x or x == INF or x == -INF:
            raise ValueError(40003)
    s1 = Fraction(0)
    s2 = Fraction(0)
    s3 = Fraction(0)
    s4 = Fraction(0)
    for x in vals:
        f = Fraction(x)
        s1 += f
        g = f * f
        s2 += g
        s3 += g * f
        s4 += g * g
    mu = s1 / n
    m2 = s2 / n - mu * mu
    mean = float(mu)
    var = float(m2)
    if m2 <= 0 or n < 4:
        return {"n": n, "mean": mean, "var": var, "skew": 0.0, "kurt": 0.0,
                "degenerate": 1}
    m3 = s3 / n - 3 * mu * (s2 / n) + 2 * mu * mu * mu
    m4 = s4 / n - 4 * mu * (s3 / n) + 6 * mu * mu * (s2 / n) - 3 * mu * mu * mu * mu
    skew = float(m3 / m2) / math.sqrt(float(m2))
    kurt = float(m4 / (m2 * m2)) - 3.0
    return {"n": n, "mean": mean, "var": var, "skew": skew, "kurt": kurt,
            "degenerate": 0}


def verify(got, exp, tag):
    if not isinstance(got, dict):
        fail("%s 返回值不是字典" % tag)
    for k in ("n", "degenerate"):
        if got.get(k) != exp[k]:
            fail("%s %s=%r 期望 %r" % (tag, k, got.get(k), exp[k]))
    for k in ("mean", "var", "skew", "kurt"):
        try:
            g = float(got.get(k))
        except (TypeError, ValueError):
            fail("%s %s 不是数值" % (tag, k))
        floor = 1e-300 if k == "var" else 1.0
        if abs(g - exp[k]) > REL * max(abs(exp[k]), floor):
            fail("%s %s=%r 期望 %r" % (tag, k, g, exp[k]))


def both(blob, parts, tag, exp):
    verify(core.moments(parts), exp, tag + "/整块参照")
    verify(core.moments(parts), witness.moments(parts), tag + "/只读参照")


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak


def rescaled(blob, k):
    """同一批取值乘 2 的幂（精确缩放）。"""
    vals = memoryview(blob).cast("d")
    out = [v * math.ldexp(1.0, k) for v in vals]
    return array.array("d", out).tobytes()


def main():
    # 一、功能：多种形态 × 任意切分四粒度（整块 / 逐字节 / 逐取值 / 随机千组）
    shapes = ("uniform", "skewed", "heavy", "bimodal")
    for case in shapes:
        raw, _n = cases.stream(case, 7)
        exp = exact(raw)
        for mode, k in (("whole", 0), ("byte", 0), ("value", 0),
                        ("random", 2), ("random", 5), ("random", 23), ("random", 1000)):
            parts = cases.split(raw, mode, seed=k, k=k)
            both(raw, parts, "%s/%s%d" % (case, mode, k), exp)

    # 二、顺序无关：同一批取值任意打乱、重复边界后不变量一致
    raw, _n = cases.stream("heavy", 13)
    exp = exact(raw)
    rnd = random.Random(3)
    units = [raw[i:i + 8] for i in range(0, len(raw), 8)]
    for _ in range(5):
        shuffled = list(units)
        rnd.shuffle(shuffled)
        verify(core.moments(shuffled), exp, "乱序重放")
    verify(core.moments(units + units), exact(raw + raw), "两轮回放")

    # 三、缩放不变量：乘 2 的幂后偏度与峰度不变，方差按 4 的幂缩放
    for case in ("uniform", "skewed", "heavy"):
        raw, _n = cases.stream(case, 17)
        base = core.moments([raw])
        for k in (-150, -40, 40, 150):
            scaled = rescaled(raw, k)
            got = core.moments([scaled])
            if got["degenerate"] or base["degenerate"]:
                fail("缩放后落入降级")
            for key in ("skew", "kurt"):
                if abs(got[key] - base[key]) > REL * max(abs(base[key]), 1.0):
                    fail("%s 缩放 2^%d 后 %s 从 %r 变成 %r"
                         % (case, k, key, base[key], got[key]))
            want = base["var"] * math.ldexp(1.0, 2 * k)
            if abs(got["var"] - want) > REL * max(abs(want), 1e-300):
                fail("%s 缩放 2^%d 后方差 %r 期望 %r" % (case, k, got["var"], want))
            verify(got, exact(scaled), "%s/缩放2^%d" % (case, k))

    # 四、精度：1e12 偏移、1e150 缩放、逐位微差
    for case in ("offset", "huge", "scaled", "near"):
        raw, _n = cases.stream(case, 9)
        both(raw, [raw], case, exact(raw))
        both(raw, cases.split(raw, "value"), case + "/逐取值", exact(raw))

    # 五、边界与畸形：致命型逐类唯一编号，跳过型继续
    good, _n = cases.stream("uniform", 5)
    bad = [
        (40002, [b"\x00"] * (MAXCHUNKS + 1)),
        (40003, cases.stream("uniform", 21)[0]
         + array.array("d", [float("nan")]).tobytes()),
        (40003, array.array("d", [float("inf")]).tobytes()),
        (40003, array.array("d", [float("-inf")]).tobytes()),
    ]
    for code, stream in bad:
        chunks = [stream] if isinstance(stream, (bytes, bytearray)) else list(stream)
        pieces = [chunk[i:i + 1] for chunk in chunks for i in range(len(chunk))]
        for parts in (chunks, pieces):
            try:
                core.moments(parts)
                fail("畸形流 %d 未报错" % code)
            except ValueError as e:
                if not e.args or e.args[0] != code:
                    fail("畸形流错误码 %r 期望 %d" % (e.args[:1], code))
            except Exception as e:  # noqa: BLE001
                fail("畸形流抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))
    verify(core.moments(cases.split(good, "byte")), exact(good), "坏流之后复算")

    # 六、跳过型：全同值 / 取值不足 4 / 尾部残量
    same = array.array("d", [7.25] * 64).tobytes()
    got = core.moments([same])
    if got["n"] != 64 or got["degenerate"] != 1 or got["skew"] != 0.0:
        fail("全同值未降级: %r" % (got,))
    if abs(got["var"]) > 0.0:
        fail("全同值方差 %r 不是 0" % (got["var"],))
    few = array.array("d", [1.0, 2.0, 3.0]).tobytes()
    got = core.moments([few])
    if got["n"] != 3 or got["degenerate"] != 1 or got["kurt"] != 0.0:
        fail("三值未降级: %r" % (got,))
    tail = cases.stream("uniform", 23)[0]
    exp = exact(tail)
    for cut in (len(tail) - 1, len(tail) - 3, len(tail) - 7):
        got = core.moments([tail[:cut]])
        verify(got, exact(tail[:cut]), "残量%d" % cut)
    verify(core.moments([b""]), exact(b""), "空输入")

    # 七、资源：4 KB / 1 MB / 4 MB 三档，新增内存峰值与工作区复用
    core.reset_stats()
    for name, n in (("4KB", 512), ("1MB", 131072), ("4MB", 524288)):
        raw = cases.blob(n, 5)
        got, peak = peak_of(lambda: core.moments([raw]))
        if peak > MEM_MAX:
            fail("%s 单次调用新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))
        if got["n"] != n:
            fail("%s 取值个数 %r 期望 %d" % (name, got["n"], n))
    st = core.stats()
    if st.get("alloc", 0) != 0:
        fail("矩工作区被新增分配了 %d 次（跨调用不复用）" % st["alloc"])

    # 八、性能：与只读参照比吞吐，且规模放大 10 倍后下降不超过 10%
    bulk, nbulk = cases.stream("bulk", 12)
    tb, tn = best_pair(lambda: witness.moments([bulk]),
                       lambda: core.moments([bulk]))
    verify(core.moments([bulk]), exact(bulk), "性能档")
    ratio = tb / max(tn, 1e-9)
    if ratio < ACCEL:
        fail("吞吐只有只读参照的 %.2f 倍（参照 %.2f ms，当前 %.3f ms）"
             % (ratio, tb * 1e3, tn * 1e3))
    small, ns = cases.stream("bulk", 21, 4096)
    big, nb = cases.stream("bulk", 22, 40960)
    core.moments([small])
    core.moments([big])
    t_small, t_big = per_value_pair(lambda: core.moments([small]),
                                    lambda: core.moments([big]), ns, nb)
    if t_big > (1.0 + DROP) * t_small:
        fail("规模放大 10 倍后每取值耗时从 %.1f ns 涨到 %.1f ns（超过 %.0f%%）"
             % (t_small * 1e9, t_big * 1e9, DROP * 100))

    # 九、稳定性：八线程并发结果与单线程一致，连续高频调用不退化
    docs = []
    for case in ("uniform", "skewed", "heavy", "bimodal"):
        raw, _n = cases.stream(case, 41)
        docs.append((raw, exact(raw)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                raw, exp = docs[(k + r) % len(docs)]
                verify(core.moments(cases.split(raw, "value")), exp, "并发%d" % k)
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
    hot, _n = cases.stream("uniform", 31)
    exp = exact(hot)
    for _ in range(200):
        verify(core.moments([hot]), exp, "高频调用")
    peaks = []
    for _ in range(20):
        _r, pk = peak_of(lambda: core.moments([hot]))
        peaks.append(pk)
    if peaks[-1] > peaks[0] + 1024:
        fail("连续调用后峰值从 %d 涨到 %d 字节" % (peaks[0], peaks[-1]))

    # 十、工具链
    import bench
    bench.main()
    print("OK skewwatch")
    sys.exit(0)


if __name__ == "__main__":
    main()
