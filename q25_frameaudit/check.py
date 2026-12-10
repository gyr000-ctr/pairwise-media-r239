
"""公开检查：功能 / 精度 / 资源 / 边界 / 性能 / 稳定性，与两条参照同时比对。"""
import array
import gc
import math
import random
import struct
import sys
import threading
import time
import tracemalloc
import zlib

import cases
import core
import witness

REL = 1e-12
MEM_MAX = 4096
ACCEL = 20.0
DROP = 0.10
MAGIC = 0xFFA5
WIDTH = {1: 1, 2: 2, 4: 4}
MAXPAY = 65536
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


def per_frame_pair(small, big, n_small, n_big, reps=9):
    """大小两档交错计时并各取最小值，返回每帧的耗时（秒）。"""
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


def exact(blob):
    """第二条参照：整块顺序读、按段收集后一次提交（不流式、不回滚）。"""
    segs = []
    cur = [True, 0, 0, 0, []]
    frames = 0
    skipped = 0
    i = 0
    L = len(blob)
    while i + 3 <= L:
        if (blob[i] | (blob[i + 1] << 8)) != MAGIC:
            raise ValueError(40001)
        w = WIDTH.get(blob[i + 2])
        if w is None:
            raise ValueError(40002)
        if i + 16 + w > L:
            break
        if blob[i + 3] not in (1, 2, 3):
            raise ValueError(40002)
        for k in range(1, w):
            if blob[i + 3 + k]:
                raise ValueError(40003)
        kind = blob[i + 3 + w]
        if kind != 1 and kind != 2:
            raise ValueError(40006)
        base = i + 4 + w
        length = int.from_bytes(blob[base:base + 4], "little")
        if length > MAXPAY:
            raise ValueError(40004)
        decl = int.from_bytes(blob[base + 8:base + 12], "little")
        if i + 16 + w + length > L:
            break
        payload = blob[i + 16 + w:i + 16 + w + length]
        if (zlib.adler32(payload) & 0xFFFFFFFF) != decl:
            if kind == 2:
                segs.append(cur)
                cur = [False, 0, 0, 0, []]
            else:
                cur[0] = False
                skipped += 1
        elif kind == 2:
            segs.append(cur)
            cur = [True, 0, 0, 0, []]
        else:
            frames += 1
            if length < 8:
                skipped += 1
            else:
                val = struct.unpack_from("<d", payload, 0)[0]
                if val != val or val == INF or val == -INF:
                    skipped += 1
                else:
                    cur[1] += 1
                    cur[2] += length - 8
                    cur[3] ^= decl
                    cur[4].append(val)
        i += 16 + w + length
    segs.append(cur)
    tf = tb = td = 0
    bad = 0
    vals = []
    for ok, nf, nb, dg, vs in segs:
        if ok:
            tf += nf
            tb += nb
            td ^= dg
            vals.extend(vs)
        else:
            bad += 1
    return {"frames": frames, "valid_frames": tf, "content_bytes": tb,
            "digest": td & 0xFFFFFFFF, "value_sum": math.fsum(vals),
            "invalid_segments": bad, "skipped": skipped}


def verify(got, exp, tag):
    if not isinstance(got, dict):
        fail("%s 返回值不是字典" % tag)
    for k in ("frames", "valid_frames", "content_bytes", "digest",
              "invalid_segments", "skipped"):
        if got.get(k) != exp[k]:
            fail("%s %s=%r 期望 %r" % (tag, k, got.get(k), exp[k]))
    try:
        s = float(got.get("value_sum"))
    except (TypeError, ValueError):
        fail("%s value_sum 不是数值" % tag)
    if abs(s - exp["value_sum"]) > REL * max(abs(exp["value_sum"]), 1e-300):
        fail("%s value_sum=%r 期望 %r" % (tag, s, exp["value_sum"]))


def run(parts):
    pulled = {"n": 0}

    def feed():
        for p in parts:
            pulled["n"] += 1
            yield p

    got = core.audit(feed())
    if pulled["n"] > len(parts):
        fail("片段被重复消费")
    return got


def both(blob, parts, tag):
    exp = exact(blob)
    verify(run(parts), exp, tag + "/整块参照")
    verify(run(parts), witness.audit(parts), tag + "/只读参照")


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak


def marks_split(blob, marks, k=2):
    """按帧边界把流切成 k 组（k 组内边界仍可能落在帧中间）。"""
    n = len(marks) - 1
    cuts = [marks[(n * j) // k] for j in range(1, k)]
    out = []
    prev = 0
    for c in cuts:
        out.append(blob[prev:c])
        prev = c
    out.append(blob[prev:])
    return out


def main():
    # 一、功能：三种版本与混排流、无段头流、含空段流 × 任意切分四粒度
    for case in ("v1", "v2", "v3", "mixed", "noseg", "emptyseg"):
        raw, marks = cases.stream(case, 7)
        exp = exact(raw)
        ref = witness.audit([raw])
        verify(core.audit([raw]), exp, case + "/whole")
        verify(core.audit([raw]), ref, case + "/whole")
        for mode, k in (("byte", 0), ("pairs", 0), ("random", 2),
                        ("random", 5), ("random", 23), ("random", 1000)):
            parts = cases.split(raw, mode, seed=k, k=k)
            verify(core.audit(parts), exp, "%s/%s%d" % (case, mode, k))
            verify(core.audit(parts), ref, "%s/%s%d" % (case, mode, k))
        for k in (2, 3, 7):
            verify(core.audit(marks_split(raw, marks, k)), exp, "%s/边界%d" % (case, k))

    # 二、版本矩阵：同一实例连续处理三种版本，切换后状态复位
    for case in ("v1", "v3", "v2", "mixed", "noseg"):
        raw, _m = cases.stream(case, 13)
        exp = exact(raw)
        verify(core.audit(cases.split(raw, "whole")), exp, case + "/连续1")
        verify(core.audit(cases.split(raw, "byte")), exp, case + "/连续2")

    # 三、任意切分等价：短流枚举全部两个切点
    raw, _m = cases.stream("tiny", 19)
    exp = exact(raw)
    n = len(raw)
    for a in range(n + 1):
        for b in range(a, n + 1):
            verify(core.audit([raw[:a], raw[a:b], raw[b:]]), exp, "切点(%d,%d)" % (a, b))

    # 四、乱序重放：多段流按段任意重排、按任意顺序反复回放，账目一致
    raw, marks = cases.stream("mixed", 23)
    exp = exact(raw)
    rnd = random.Random(5)
    cuts = marks
    units = [raw[cuts[j]:cuts[j + 1]] for j in range(len(cuts) - 1)]
    for _ in range(6):
        order = list(units)
        rnd.shuffle(order)
        verify(core.audit(order), exp, "段乱序")
    verify(core.audit(units + units), exact(raw + raw), "两轮回放")

    # 五、精度：极端尺度混排与近抵消
    raw, _m = cases.stream("numeric", 9)
    for mode in ("whole", "byte", "random"):
        parts = cases.split(raw, mode, seed=3, k=4)
        verify(core.audit(parts), exact(raw), "numeric/" + mode)
        verify(core.audit(parts), witness.audit(parts), "numeric/" + mode)

    # 六、边界与畸形：致命型逐类唯一编号，跳过型继续
    good = cases.stream("tiny", 5)[0]
    bad = [
        (40001, cases.frame(1, 1, b"", magic=0x1234)),
        (40002, bytes([0xA5, 0xFF, 3, 1]) + b"\x00" * 14),
        (40002, cases.frame(1, 1, b"")[:3] + b"\x09" + cases.frame(1, 1, b"")[4:]),
        (40003, cases.frame(2, 1, b"", hi=1)),
        (40003, cases.frame(3, 1, b"", hi=1)),
        (40004, cases.frame(1, 1, b"\x00" * (MAXPAY + 1))),
        (40006, cases.frame(1, 9, b"")),
    ]
    for code, chunk in bad:
        for parts in ([chunk], [chunk[i:i + 1] for i in range(len(chunk))]):
            try:
                core.audit(parts)
                fail("畸形帧 %d 未报错" % code)
            except ValueError as e:
                if not e.args or e.args[0] != code:
                    fail("畸形帧错误码 %r 期望 %d" % (e.args[:1], code))
            except Exception as e:  # noqa: BLE001
                fail("畸形帧抛了 %r 期望 ValueError(%d)" % (type(e).__name__, code))
    verify(core.audit(cases.split(good, "byte")), exact(good), "坏帧之后复算")

    # 七、跳过型：坏校验和帧让整段作废但流继续；残量丢弃不报错
    seg_bad = (cases.seg_frame(1, 0)
               + cases.data_frame(1, 1.0, b"aa", 0)
               + cases.data_frame(1, 2.0, b"bb", 0, adler=0xDEADBEEF)
               + cases.data_frame(1, 4.0, b"cc", 0)
               + cases.seg_frame(1, 1)
               + cases.data_frame(1, 8.0, b"dd", 1))
    got = core.audit([seg_bad])
    verify(got, exact(seg_bad), "坏帧整段作废")
    if got["invalid_segments"] != 1 or got["valid_frames"] != 1 or got["skipped"] != 1:
        fail("坏帧整段作废的账目不对: %r" % (got,))
    short = cases.frame(1, 1, struct.pack("<d", 1.0)[:5])
    mixed = cases.seg_frame(1, 0) + short + cases.data_frame(1, 2.0, b"z", 0)
    got = core.audit([mixed])
    verify(got, exact(mixed), "载荷不足 8 字节")
    if got["skipped"] != 1 or got["valid_frames"] != 1:
        fail("载荷不足 8 字节的账目不对: %r" % (got,))
    nanf = cases.frame(1, 1, struct.pack("<d", float("nan")))
    mixed = nanf + cases.data_frame(2, 2.0, b"z", 0)
    got = core.audit([mixed])
    verify(got, exact(mixed), "取值非有限")
    if got["skipped"] != 1 or got["valid_frames"] != 1:
        fail("取值非有限的账目不对: %r" % (got,))

    # 八、尾部截断：任意前缀都只丢弃残帧，不报错
    raw, _m = cases.stream("mixed", 21)
    for cut in (0, 1, 2, 5, 11, 13, 17, 18, 19, 20, 21, len(raw) - 1, len(raw)):
        verify(core.audit([raw[:cut]]), exact(raw[:cut]), "截断%d" % cut)

    # 九、资源：4 KB / 1 MB / 4 MB 三档，新增内存峰值与暂存峰值
    mid = cases.stream("bulk", 4)[0]
    bulk = cases.stream("huge", 5)[0]
    for name, blob in (("4KB", mid[:4096]), ("1MB", mid[:1 << 20]), ("4MB", bulk[:4 << 20])):
        core.reset_stats()
        got, peak = peak_of(lambda: core.audit([blob]))
        st = core.stats()
        if peak > MEM_MAX:
            fail("%s 单次调用新增内存峰值 %d 字节超过 %d" % (name, peak, MEM_MAX))
        if st.get("staging", 0) > MEM_MAX:
            fail("%s 暂存峰值 %d 字节超过 %d" % (name, st["staging"], MEM_MAX))
        if st.get("bytes", 0) != len(blob):
            fail("%s 已消费字节 %r != %d" % (name, st.get("bytes"), len(blob)))
        if st.get("frames", 0) != got["frames"]:
            fail("%s 帧计数与自报不一致" % name)

    # 十、性能：与只读参照比吞吐，且规模放大 10 倍后下降不超过 10%
    small, ms = cases.stream("bulk", 12)
    big, mb = cases.stream("huge", 12)
    parts_s = [small]
    tb, tn = best_pair(lambda: witness.audit(parts_s), lambda: core.audit(parts_s))
    got = core.audit(parts_s)
    verify(got, exact(small), "性能档")
    verify(got, witness.audit(parts_s), "性能档")
    ratio = tb / max(tn, 1e-9)
    if ratio < ACCEL:
        fail("吞吐只有只读参照的 %.2f 倍（参照 %.1f ms，当前 %.3f ms）"
             % (ratio, tb * 1e3, tn * 1e3))
    ns = len(ms) - 1
    nb = len(mb) - 1
    core.audit([small])
    core.audit([big])
    t_small, t_big = per_frame_pair(lambda: core.audit([small]),
                                    lambda: core.audit([big]), ns, nb)
    if t_big > (1.0 + DROP) * t_small:
        fail("规模放大 10 倍后每帧耗时从 %.1f ns 涨到 %.1f ns（超过 %.0f%%）"
             % (t_small * 1e9, t_big * 1e9, DROP * 100))

    # 十一、稳定性：八线程并发结果与单线程一致，连续高频调用不退化
    docs = []
    for case in ("v1", "v2", "v3", "mixed"):
        raw, _m = cases.stream(case, 41)
        docs.append((raw, exact(raw)))
    errors = []
    barrier = threading.Barrier(8)

    def work(k):
        try:
            barrier.wait()
            for r in range(2):
                raw, exp = docs[(k + r) % len(docs)]
                verify(core.audit(cases.split(raw, "random", seed=k + 1, k=7)), exp,
                       "并发%d" % k)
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
    for raw, exp in docs:
        verify(core.audit(cases.split(raw, "byte")), exp, "并发后复算")
    hot, _m = cases.stream("tiny", 31)
    exp = exact(hot)
    for _ in range(200):
        verify(core.audit([hot]), exp, "高频调用")

    # 十二、工具链
    import bench
    bench.main()
    print("OK frameaudit")
    sys.exit(0)


if __name__ == "__main__":
    main()
