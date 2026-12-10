#!/usr/bin/env python3
"""q25_shardmerge2 补充验证：远超 check.py 的随机/边界/资源/并发/性能矩阵。

与 check.py / cases.py / witness.py 完全独立的只读比对与压测，不修改任何受保护文件。
运行（在任务目录内或任意目录均可）：
    cd q25_shardmerge2 && python extra_verify.py
"""
import gc
import math
import os
import random
import struct
import sys
import threading
import time
import tracemalloc
from fractions import Fraction

TASK = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TASK)
sys.path.insert(0, os.path.join(TASK, ".."))

import cases  # noqa: E402
import core  # noqa: E402
import witness  # noqa: E402

CHECKS = 0
FAILURES = []


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILURES.append(msg)
        print("  !! FAIL:", msg)


def bits(x):
    return struct.pack("<d", x)


def ref_exact(blob_parts):
    """第二条参照的独立重写：整批精确有理数和 -> 正确舍入 float。"""
    vals = []
    for p in blob_parts:
        vals.extend(struct.unpack("<%dd" % (len(p) // 8), p))
    if not vals:
        return 0, 0.0, None
    tot = Fraction(0)
    for x in vals:
        if x != x or x in (math.inf, -math.inf):
            return len(vals), None, ValueError(40002)
        tot += Fraction(x)
    try:
        f = float(tot)
    except OverflowError:
        return len(vals), None, ValueError(40004)
    if math.isinf(f):
        return len(vals), None, ValueError(40004)
    return len(vals), f, None


def as_blob(vals):
    import array
    return array.array("d", vals).tobytes()


def build_order(parts, order):
    hs = [core.partial(p) for p in parts]
    if not hs:
        return core.partial(b"")
    acc = hs[order[0]]
    for k in list(order)[1:]:
        acc = core.merge(acc, hs[k])
    return acc


def random_tree(parts, rnd, rounds=1):
    hs = [core.partial(p) for p in parts]
    if not hs:
        return core.partial(b"")
    for _ in range(rounds):
        while len(hs) > 1:
            rnd.shuffle(hs)
            nxt = []
            for i in range(0, len(hs) - 1, 2):
                nxt.append(core.merge(hs[i], hs[i + 1]))
            if len(hs) % 2:
                nxt.append(hs[-1])
            hs = nxt
    return hs[0]


def all_orders(k, rnd):
    seq = list(range(k))
    yield "left", list(seq)
    yield "right", list(reversed(seq))
    for t in range(3):
        rnd.shuffle(seq)
        yield "shuffle%d" % t, list(seq)
    yield "butterfly", list(range(0, k, 2)) + list(range(1, k, 2))


# ---------------------------------------------------------------------------
print("[1] 公开语料 x 多种子 x 全顺序 x 随机树：逐位等于精确舍入且跨形态一致")
for case in ("uniform", "single", "sparse", "cancel", "scale", "subnormal",
             "many", "bulk"):
    for seed in range(0, 14):
        parts, n_exp = cases.shards(case, seed)
        n_ref, total_ref, err = ref_exact(parts)
        check(err is None and n_ref == n_exp, "%s seed%d 参照构造" % (case, seed))
        if err is not None:
            continue
        rnd = random.Random(1000 + seed)
        bases = []
        # 左折（默认顺序）
        got = core.finalize(build_order(parts, list(range(len(parts)))))
        check(got["n"] == n_ref, "%s s%d left n" % (case, seed))
        check(bits(got["total"]) == bits(total_ref),
              "%s s%d left total %r != ref %r" % (case, seed, got["total"], total_ref))
        bases.append(bits(got["total"]))
        for name, order in all_orders(len(parts), rnd):
            g = core.finalize(build_order(parts, order))
            check(g["n"] == n_ref, "%s s%d %s n" % (case, seed, name))
            check(bits(g["total"]) == bits(total_ref),
                  "%s s%d %s total %r != ref %r" % (case, seed, name, g["total"], total_ref))
            check(bits(g["total"]) == bases[0],
                  "%s s%d %s 跨顺序不同位" % (case, seed, name))
        for t in range(8):
            h = random_tree(parts, random.Random(7000 + seed * 31 + t))
            g = core.finalize(h)
            check(g["n"] == n_ref, "%s s%d tree%d n" % (case, seed, t))
            check(bits(g["total"]) == bits(total_ref),
                  "%s s%d tree%d %r != ref %r" % (case, seed, t, g["total"], total_ref))
            check(bits(g["total"]) == bases[0], "%s s%d tree%d 跨树不同位" % (case, seed, t))

# ---------------------------------------------------------------------------
print("[2] 粒度矩阵：同一 blob 按 1/8/1024/整片/随机切分重切，结果逐位一致")
for seed in range(5):
    whole, nvals = cases.shards("bulk", 100 + seed)
    blob = b"".join(whole)
    n_ref, total_ref, _ = ref_exact([blob])
    canonical = None
    for per in (1, 8, 1024, 10 ** 9):
        parts = cases.regroup(blob, per) if per != 1 else [blob[i:i + 8] for i in range(0, len(blob), 8)]
        g = core.finalize(build_order(parts, list(range(len(parts)))))
        check(g["n"] == n_ref, "gran seed%d per%d n=%d" % (seed, per, g["n"]))
        check(bits(g["total"]) == bits(total_ref),
              "gran seed%d per%d %r != %r" % (seed, per, g["total"], total_ref))
        if canonical is None:
            canonical = bits(g["total"])
        else:
            check(bits(g["total"]) == canonical, "gran seed%d per%d 不同位" % (seed, per))
    # 随机粒度切分（每片随机 1..4096 个取值）
    rnd = random.Random(seed + 999)
    cuts, pos = [], 0
    while pos < len(blob):
        step = rnd.randint(1, 4096) * 8
        cuts.append(blob[pos:pos + step])
        pos += step
    g = core.finalize(build_order(cuts, list(range(len(cuts)))))
    check(bits(g["total"]) == canonical, "gran random seed%d" % seed)
    # 随机顺序 + 随机树再切
    order = list(range(len(cuts))); rnd.shuffle(order)
    g2 = core.finalize(build_order(cuts, order))
    g3 = core.finalize(random_tree(cuts, rnd))
    check(bits(g2["total"]) == canonical and bits(g3["total"]) == canonical,
          "gran random order/tree seed%d" % seed)

# ---------------------------------------------------------------------------
print("[3] 极端/病态取值语料（随机有限位模式 + 指名边界值）")
BOUND = [
    0.0, -0.0, 5e-324, 1e-323, 3e-323, -5e-324,
    2.2250738585072014e-308, -2.2250738585072014e-308,  # 最小正规
    1.7976931348623157e308, -1.7976931348623157e308,    # 最大有限
    1e16, 1.0, -1e16, 3.0, -3.0, 1e-16,                # 近抵消
    1e150, -1e150, 5e149, -5e149, 1e-150, 3e-150,      # 尺度混排
    math.nextafter(1.0, 0.0), math.nextafter(1.0, 2.0),
    math.nextafter(5e-324, 1.0),
]
rnd = random.Random(424242)
extreme_docs = []
for trial in range(60):
    vals = list(BOUND)
    mode = trial % 5
    if mode == 0:  # 随机有限位模式
        for _ in range(rnd.randint(1, 300)):
            q = rnd.getrandbits(64)
            e = (q >> 52) & 0x7FF
            if e == 0x7FF:
                q &= ~(1 << 62)  # 清掉 exponent 全1 -> 有限（同时改指数段? no）
                q = (q & ~((0x7FF << 52))) | (rnd.randint(1, 2046) << 52)
            vals.append(struct.unpack("<d", struct.pack("<Q", q))[0])
    elif mode == 1:  # 极端尺度随机混排
        for _ in range(rnd.randint(1, 500)):
            vals.append(rnd.choice([
                rnd.uniform(-1e308, 1e308), rnd.uniform(-1e-300, 1e-300),
                rnd.choice([5e-324, 1e-323, 1e-322]),
                rnd.choice([1e150, -1e150, 1e-150, -1e-150]),
                rnd.gauss(0, 1),
            ]))
    elif mode == 2:  # 近抵消堆
        base = rnd.choice([1e16, 1e17, 1e18, 1e100, 1e200])
        for _ in range(rnd.randint(2, 200)):
            vals.append(base * rnd.choice([1, -1]))
            vals.append(rnd.uniform(-1, 1) * rnd.choice([1, 1e-1, 1e-16, 5e-324]))
    elif mode == 3:  # 次正规密集
        for _ in range(rnd.randint(1, 1000)):
            vals.append(struct.unpack("<d", struct.pack("<Q", rnd.randint(0, 2**52 - 1)))[0])
    else:  # 普通高斯大批量
        vals.extend(rnd.gauss(0, 1) for _ in range(rnd.randint(100, 3000)))
    rnd.shuffle(vals)
    # 随机切成 1..64 片
    parts, pos = [], 0
    sizes = [rnd.randint(1, 64) for _ in range(rnd.randint(1, 12))]
    idx = 0
    while pos < len(vals):
        c = min(sizes[idx % len(sizes)] if idx < len(sizes) else rnd.randint(1, 64),
                len(vals) - pos)
        parts.append(as_blob(vals[pos:pos + c]))
        pos += c
        idx += 1
    extreme_docs.append((parts, vals))
    n_ref, total_ref, err = ref_exact(parts)
    if err is not None:
        # 含溢出/特殊：我们的组件应给出对应错误
        try:
            g = core.finalize(build_order(parts, list(range(len(parts)))))
            check(False, "extreme trial%d 参照错误 %r 但组件成功 %r" % (trial, err, g))
        except ValueError as e:
            check(e.args[0] == err.args[0],
                  "extreme trial%d 错误码 %r != %d" % (trial, e.args, err.args[0]))
        continue
    r2 = random.Random(trial)
    cands = [
        core.finalize(build_order(parts, list(range(len(parts))))),
        core.finalize(build_order(parts, list(reversed(range(len(parts)))))),
        core.finalize(build_order(parts, (lambda s: (r2.shuffle(s), s)[1])(list(range(len(parts)))))),
        core.finalize(random_tree(parts, random.Random(trial + 1))),
    ]
    for g in cands:
        check(g["n"] == n_ref, "extreme t%d n %d!=%d" % (trial, g["n"], n_ref))
        check(bits(g["total"]) == bits(total_ref),
              "extreme t%d total %r != exact %r" % (trial, g["total"], total_ref))
    check(len({bits(g["total"]) for g in cands}) == 1, "extreme t%d 跨形态不一致" % trial)

# ---------------------------------------------------------------------------
print("[4] 与只读 witness 直接对拍（中小规模随机语料 + 公开语料）")
for case, seed in [("uniform", 1), ("sparse", 3), ("cancel", 5), ("scale", 7),
                  ("subnormal", 9), ("single", 2)]:
    parts, _ = cases.shards(case, seed)
    w = witness.finalize(witness.merge_all(parts))
    g = core.finalize(build_order(parts, list(range(len(parts)))))
    check(g["n"] == w["n"] and bits(g["total"]) == bits(w["total"]),
          "witness 公开 %s: core %r vs witness %r" % (case, g, w))
rnd = random.Random(31337)
for trial in range(25):
    vals = [rnd.choice([rnd.gauss(0, 1), rnd.uniform(-1e100, 1e100),
                         rnd.choice([1e16, -1e16, 1e-16, 5e-324, 1e150, -1e150])])
            for _ in range(rnd.randint(1, 400))]
    parts = []
    pos = 0
    while pos < len(vals):
        c = rnd.randint(1, 37)
        parts.append(as_blob(vals[pos:pos + c])); pos += c
    try:
        w = witness.finalize(witness.merge_all(parts))
    except (OverflowError, ValueError) as e:
        try:
            core.finalize(build_order(parts, list(range(len(parts)))))
            check(False, "witness trial%d 抛 %r 而 core 成功" % (trial, e))
        except ValueError as ce:
            expect = 40004 if isinstance(e, OverflowError) or e.args[0] == 40004 else None
            if expect:
                check(ce.args[0] == expect, "witness trial%d code %r" % (trial, ce.args))
        continue
    g = core.finalize(build_order(parts, list(range(len(parts)))))
    check(g["n"] == w["n"] and bits(g["total"]) == bits(w["total"]),
          "witness 随机 t%d: core %r witness %r" % (trial, g, w))

# ---------------------------------------------------------------------------
print("[5] 致命错误编号 + 空片跳过 + 失败后继续")
def expect_code(fn, code, label):
    try:
        fn()
        check(False, "%s 未抛错（期望 %d）" % (label, code))
    except ValueError as e:
        check(bool(e.args) and e.args[0] == code,
              "%s 错误码 %r != %d" % (label, e.args[:1], code))
    except Exception as e:  # noqa: BLE001
        check(False, "%s 抛了 %r 而非 ValueError(%d)" % (label, type(e).__name__, code))

for L in (1, 2, 3, 7, 9, 15, 100, 8 * 3 + 1):
    expect_code(lambda L=L: core.partial(b"\x00" * L), 40001, "len%d" % L)

special = {
    "qnan+": 0x7ff8000000000000, "qnan-": 0xfff8000000000000,
    "snan": 0x7ff0000000000001, "snan2": 0x7fffffffffffffff,
    "inf+": 0x7ff0000000000000, "inf-": 0xfff0000000000000,
}
for name, q in special.items():
    blob = struct.pack("<Q", q)
    expect_code(lambda b=blob: core.partial(b), 40002, "special " + name)
    mixed = as_blob([1.0, 2.0])[:8] + blob + as_blob([3.0])
    expect_code(lambda b=mixed: core.partial(b), 40002, "special-mixed " + name)

expect_code(lambda: core.partial(b"\x00" * (8 * (cases.MAXSHARD + 1))), 40003, "shard+1")
h_max = core.partial(b"\x00" * (8 * cases.MAXSHARD))
check(h_max[0] == cases.MAXSHARD and core.finalize(h_max) == {"n": cases.MAXSHARD, "total": 0.0},
      "恰好 262144 零值片应接受")

# 40006：与 witness.merge 同判定（n 严格大于 1048576）
z = b"\x00" * (8 * 262144)
h1 = core.partial(z); h2 = core.partial(z); h3 = core.partial(z); h4 = core.partial(z)
m12 = core.merge(h1, h2)
m34 = core.merge(h3, h4)
m_all = core.merge(m12, m34)  # 1048576 恰好 -> OK
check(m_all[0] == 1048576, "恰好 1048576 合并应允许")
h_one = core.partial(as_blob([1.0]))
expect_code(lambda: core.merge(m_all, h_one), 40006, "total+1")
# 直接五路满片（5*262144 = 1310720 > 1048576），合并到越界那一步必须 40006
h5 = core.partial(z)
expect_code(lambda: core.merge(m_all, h5), 40006, "五满片")
# 左折链：从 1 个满片起逐片合并，到第 5 片时总数越界 -> 40006
try:
    chain = core.partial(z)
    for _ in range(5):
        chain = core.merge(chain, core.partial(z))
    check(False, "五满片左折链未抛错")
except ValueError as e:
    check(e.args[0] == 40006, "五满片左折链 code=%r" % (e.args,))

# 40004：两个 1.7e308
ov = core.partial(cases.overflow_blob())
expect_code(lambda: core.finalize(core.merge(ov, core.partial(cases.overflow_blob()))),
            40004, "overflow 2x1.7e308")
ovn = core.partial(struct.pack("<d", -1.7e308))
expect_code(lambda: core.finalize(core.merge(ovn, ovn)), 40004, "overflow negative")
# 边界：最大有限 + 远小于半 ulp(≈2^970≈2e292) 的量，正确舍入仍回到 max
mx = struct.unpack("<d", struct.pack("<Q", 0x7fefffffffffffff))[0]
hmx = core.partial(as_blob([mx]))
g = core.finalize(core.merge(hmx, core.partial(as_blob([1.0]))))
n_ref, t_ref, e = ref_exact([as_blob([mx, 1.0])])
check(e is None and bits(g["total"]) == bits(t_ref) and bits(g["total"]) == bits(mx),
      "max + 1 边界逐位回到 max: got %r ref %r" % (g["total"], t_ref))
# max + 半 ulp 量级以下的极大次网格增量（加 2^970 的一半? 取 1e290）仍舍入到 max
g = core.finalize(core.merge(core.partial(as_blob([mx])),
                             core.partial(as_blob([1e290]))))
n_ref, t_ref, e = ref_exact([as_blob([mx, 1e290])])
check(e is None and bits(g["total"]) == bits(t_ref), "max + 1e290 边界逐位")
# max + max 必 40004
expect_code(lambda: core.finalize(core.merge(core.partial(as_blob([mx])),
                                             core.partial(as_blob([mx])))), 40004, "max+max")

# 空片跳过型
blank = core.partial(b"")
check(blank == (0, 0), "空句柄表示")
check(core.finalize(core.merge(blank, blank)) == {"n": 0, "total": 0.0}, "空+空 finalize")
good, gn = cases.shards("uniform", 5)
with_blank = [b"", good[0], b"", b""] + list(good[1:])
g = core.finalize(build_order(with_blank, list(range(len(with_blank)))))
n_ref, t_ref, _ = ref_exact(good)
check(g["n"] == n_ref and bits(g["total"]) == bits(t_ref), "空片混入不影响合计")
# 致命错误之后同一入口继续
g2 = core.finalize(build_order(good, list(range(len(good)))))
check(bits(g2["total"]) == bits(t_ref), "致命错误后复算")
for _ in range(50):
    core.partial(b"")
    core.merge(blank, blank)
check(core.finalize(blank)["total"] == 0.0, "空入口高频继续")

# ---------------------------------------------------------------------------
print("[6] 资源：tracemalloc 单次新增峰值 <= 4096（含极端位模式 2MB 半片）")
def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    err = None
    try:
        r = fn()
    except Exception as e:  # noqa: BLE001  峰值在抛出路径上同样有效
        r, err = None, e
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak, err

bigblob = b"".join(cases.shards("big", 5)[0])
# 262144 个随机有限位模式组成的 2MB 半片（指数全 1 的字改写为正规指数）
r3 = random.Random(8)
adv_words = []
for _ in range(262144):
    q = r3.getrandbits(64)
    if ((q >> 52) & 0x7FF) == 0x7FF:
        q = (q & ~(0x7FF << 52)) | (r3.randint(1, 2046) << 52)
    adv_words.append(q)
adv_blob = struct.pack("<%dQ" % len(adv_words), *adv_words)
# 大 K（指数段拉满到 2040 附近）但总和不溢出的宽指数片：每字指数受限
wide_words = []
r4 = random.Random(9)
for _ in range(262144):
    q = r4.getrandbits(64)
    q = (q & ~(0x7FF << 52)) | (r4.randint(1, 1100) << 52)
    wide_words.append(q)
wide_blob = struct.pack("<%dQ" % len(wide_words), *wide_words)
for name, blob, expect_err in (
        ("4KB", bigblob[:4096], None),
        ("1MB", bigblob[:1 << 20], None),
        ("4MB-gauss-half", bigblob[:4 << 20][:2 << 20], None),
        ("2MB-wideK-bounded", wide_blob, None),
        ("2MB-random-finite", adv_blob, 40004)):
    half = (len(blob) // 16) * 8
    lb, rb = blob[:half], blob[half:]
    lh = core.partial(lb); rh = core.partial(rb)
    _, p1, e1 = peak_of(lambda: core.partial(lb))
    _, p2, e2 = peak_of(lambda: core.merge(lh, rh))
    _, p3, e3 = peak_of(lambda: core.finalize(core.merge(lh, rh)))
    print("   %-20s partial peak=%6d (err=%s) merge peak=%6d (err=%s) finalize peak=%6d (err=%s)"
          % (name, p1, type(e1).__name__ if e1 else "-",
             p2, type(e2).__name__ if e2 else "-",
             p3, ("%s:%s" % (type(e3).__name__, e3.args[0])) if e3 else "-"))
    check(e1 is None and e2 is None, "%s partial/merge 不应出错: %r %r" % (name, e1, e2))
    if expect_err is None:
        check(e3 is None, "%s finalize 不应出错: %r" % (name, e3))
    else:
        check(isinstance(e3, ValueError) and e3.args[0] == expect_err,
              "%s finalize 期望 %d，实际 %r" % (name, expect_err, e3))
    check(p1 <= 4096 and p2 <= 4096 and p3 <= 4096,
          "内存峰值 %s: %d/%d/%d" % (name, p1, p2, p3))
st = core.stats()
check(st["alloc"] == 0, "stats alloc 必须恒 0，实际 %r" % st)

# ---------------------------------------------------------------------------
print("[7] 八线程并发：共享语料、不同树，结果逐位一致")
docs = []
for case in ("uniform", "sparse", "cancel", "scale", "subnormal", "many"):
    parts, _ = cases.shards(case, 41)
    n_ref, t_ref, _ = ref_exact(parts)
    docs.append((parts, n_ref, bits(t_ref)))
errors = []
barrier = threading.Barrier(8)
def worker(k):
    try:
        barrier.wait()
        for r in range(4):
            parts, nref, bref = docs[(k + r) % len(docs)]
            rnd = random.Random(k * 100 + r)
            for _ in range(5):
                g = core.finalize(random_tree(parts, rnd))
                if g["n"] != nref or bits(g["total"]) != bref:
                    errors.append("thread %d r%d mismatch" % (k, r))
                    return
            g = core.finalize(build_order(parts, list(reversed(range(len(parts))))))
            if g["n"] != nref or bits(g["total"]) != bref:
                errors.append("thread %d reverse mismatch" % k)
    except Exception as e:  # noqa: BLE001
        errors.append("thread %d %r" % (k, e))
ts = [threading.Thread(target=worker, args=(k,)) for k in range(8)]
for t in ts: t.start()
for t in ts: t.join()
check(not errors, "并发错误: %r" % errors[:3])

# 并发错误路径
errs2 = []
def err_worker(k):
    try:
        for _ in range(20):
            try:
                core.partial(b"\x00" * 7)
            except ValueError as e:
                if e.args[0] != 40001:
                    errs2.append("code %r" % e.args)
    except Exception as e:  # noqa: BLE001
        errs2.append(repr(e))
ts = [threading.Thread(target=err_worker, args=(k,)) for k in range(8)]
for t in ts: t.start()
for t in ts: t.join()
check(not errs2, "并发错误路径: %r" % errs2[:3])

# ---------------------------------------------------------------------------
print("[8] 统计计数器与重复运行稳定性")
core.reset_stats()
p = core.partial(cases.shards("uniform", 1)[0][0])
m = core.merge(p, p)
core.finalize(m)
st = core.stats()
check(st["calls"] == 3 and st["alloc"] == 0, "stats 语义 %r" % st)

# ---------------------------------------------------------------------------
print("[9] 性能：与 witness 交错计时的加速比、10x 规模每取值耗时涨幅")
def _build_left(parts):
    hs = [core.partial(p) for p in parts]
    acc = hs[0]
    for h in hs[1:]:
        acc = core.merge(acc, h)
    return acc

def _best_pair(a, b, reps=7):
    gc.disable()
    try:
        ta = tb = float("inf")
        for _ in range(reps):
            t0 = time.perf_counter(); a(); dt = time.perf_counter() - t0
            ta = min(ta, dt)
            t0 = time.perf_counter(); b(); dt = time.perf_counter() - t0
            tb = min(tb, dt)
        return ta, tb
    finally:
        gc.enable()

bulk12, nbulk12 = cases.shards("bulk", 12)
w_call = lambda: witness.finalize(witness.merge_all(bulk12))
c_call = lambda: core.finalize(_build_left(bulk12))
w_call(); c_call()  # 预热
tw, tc = _best_pair(w_call, c_call)
ratio = tw / max(tc, 1e-12)
print("   bulk n=%d witness_min=%.3f ms core_min=%.4f ms ratio=%.1fx (gate >=20)"
      % (nbulk12, tw * 1e3, tc * 1e3, ratio))
check(ratio >= 20.0, "加速比 %.1fx < 20x" % ratio)

small_parts = cases.shards("bulk", 21)[0]
big_parts = cases.shards("bulk", 22)[0]
n_small = sum(len(p) // 8 for p in small_parts)
n_big = sum(len(p) // 8 for p in big_parts * 10)
gc.disable()
try:
    ts = tb = float("inf")
    for _ in range(9):
        t0 = time.perf_counter(); core.finalize(_build_left(small_parts)); d1 = time.perf_counter() - t0
        ts = min(ts, d1)
        t0 = time.perf_counter(); core.finalize(_build_left(big_parts * 10)); d2 = time.perf_counter() - t0
        tb = min(tb, d2)
finally:
    gc.enable()
ps, pb = ts / n_small, tb / n_big
rise = pb / ps - 1.0
print("   scale: n=%d %.1f ns/val -> n=%d %.1f ns/val ; rise=%.2f%% (gate <=10%%)"
      % (n_small, ps * 1e9, n_big, pb * 1e9, 100 * rise))
check(rise <= 0.10, "10x 规模每取值耗时涨幅 %.1f%% > 10%%" % (100 * rise))

gc.collect()
print()
if FAILURES:
    print("EXTRA VERIFY FAILED: %d assertion groups, %d checks" % (len(FAILURES), CHECKS))
    for f in FAILURES[:40]:
        print(" -", f)
    sys.exit(1)
print("EXTRA VERIFY OK: %d assertions all passed" % CHECKS)
