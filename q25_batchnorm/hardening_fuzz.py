"""独立加固验证（可选，不属于验收脚本）：

    cd q25_batchnorm && python hardening_fuzz.py

以 check.exact_stats/exact_norm 的 Fraction 高精度 oracle 与 witness 为参照，
覆盖公开语料多种子、全部切分方式、逐字节/逐切点穷举、病态数值（1e15 偏移、
1e150 尺度、近抵消、次正规、1e-120 阈值两侧）、错误码顺序、真实 4MiB 输入
的 4KB 峰值、20x 性能倍数、10x 规模每取值耗时、12 线程并发。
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

TASK = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TASK)

import cases  # noqa: E402
import core  # noqa: E402
import witness  # noqa: E402
import check as ck  # noqa: E402

FAILS = []
MAXERR = {"ms": 0.0, "vs": 0.0, "nm": 0.0, "ns": 0.0}


def relerr(g, e):
    return abs(g - e) / max(abs(e), 1e-300)


def cmp_stats(got, exp, tag):
    for k in ("n", "dim", "skipped_dims"):
        if got.get(k) != exp[k]:
            FAILS.append("%s: %s=%r exp %r" % (tag, k, got.get(k), exp[k]))
    for k, key in (("mean_abs_sum", "ms"), ("var_sum", "vs")):
        g = float(got[k]); e = float(exp[k])
        r = relerr(g, e)
        MAXERR[key] = max(MAXERR[key], r)
        if r > 1e-12:
            FAILS.append("%s: %s g=%.17g e=%.17g rel=%.3e" % (tag, k, g, e, r))


def cmp_norm(got, exp, tag):
    if got.get("skipped_dims") != exp["skipped_dims"]:
        FAILS.append("%s: norm skipped %r exp %r" %
                     (tag, got.get("skipped_dims"), exp["skipped_dims"]))
    for k, key in (("norm_abs_max", "nm"), ("norm_abs_sum", "ns")):
        g = float(got[k]); e = float(exp[k])
        r = relerr(g, e)
        MAXERR[key] = max(MAXERR[key], r)
        if r > 1e-12:
            FAILS.append("%s: %s g=%.17g e=%.17g rel=%.3e" % (tag, k, g, e, r))


def check_blob(raw, tag, splits=("whole", "value", "row", "byte", "random")):
    exp = ck.exact_stats(raw)
    en = ck.exact_norm(raw, exp)
    dim = exp["dim"]
    part_sets = []
    for mode in splits:
        if mode == "whole":
            part_sets.append(("whole", [raw]))
        elif mode == "value":
            part_sets.append(("value", cases.split(raw, "value")))
        elif mode == "row":
            part_sets.append(("row", cases.split(raw, "row", dim=dim)))
        elif mode == "byte" and dim <= 8:
            part_sets.append(("byte", cases.split(raw, "byte")))
        elif mode == "random":
            for seed in (1, 2, 7, 42, 1234, 99991):
                for k in (1, 2, 3, 17, 1000):
                    part_sets.append(("rand s%d k%d" % (seed, k),
                                      cases.split(raw, "random", seed=seed, k=k)))
    # exhaustive single-cut at every byte boundary (small blobs only)
    if len(raw) <= 4000:
        for cut in range(0, len(raw) + 1):
            part_sets.append(("cut@%d" % cut, [raw[:cut], raw[cut:]]))
    for name, parts in part_sets:
        tag = "%s/%s" % (tag, name)
        try:
            got = core.batch_stats(parts)
        except Exception as e:  # noqa: BLE001
            FAILS.append("%s: batch_stats raised %r" % (tag, e))
            continue
        cmp_stats(got, exp, tag + "/stats")
        if "/cut@" not in tag:
            try:
                wref = witness.batch_stats(parts)
                cmp_stats(got, wref, tag + "/vs-witness")
            except Exception as e:  # noqa: BLE001
                FAILS.append("%s: witness.batch_stats raised %r" % (tag, e))
        try:
            nm = core.apply(parts, got)
            cmp_norm(nm, en, tag + "/norm")
            if "/cut@" not in tag:
                wn = witness.apply(parts, exp)
                cmp_norm(nm, wn, tag + "/norm-vs-witness")
        except Exception as e:  # noqa: BLE001
            FAILS.append("%s: apply raised %r" % (tag, e))


def make_blob(rows, dim, gen, reserved=0, header_rows=None, header_dim=None):
    hr = rows if header_rows is None else header_rows
    hd = dim if header_dim is None else header_dim
    out = [cases.header(hr, hd, reserved)]
    for i in range(rows):
        row = [gen(i, j) for j in range(dim)]
        out.append(struct.pack("<%dd" % dim, *row))
    return b"".join(out)


# ---------- 1. public corpus, many seeds ----------
for case in ("uniform", "wide", "single", "const", "mixed", "offset",
             "scale", "cancel", "subnormal", "bulk"):
    for seed in (1, 7, 11, 13, 19, 21, 31, 41, 77, 2026):
        raw, _ = cases.batch(case, seed)
        check_blob(raw, "pub/%s/s%d" % (case, seed))
print("public corpus fuzz done; max rel err:", {k: "%.3e" % v for k, v in MAXERR.items()})

# ---------- 2. adversarial numeric constructions ----------
rnd = random.Random(20261211)

def gen_offset(i, j):
    return 1e15 + rnd.gauss(0, rnd.choice([0.5, 0.0625, 1.0, 1e-6]))

for rows, dim in ((256, 4), (64, 1), (32, 6), (128, 2)):
    check_blob(make_blob(rows, dim, gen_offset), "adv/offset-mix r%d d%d" % (rows, dim))

def gen_bigscale(i, j):
    return rnd.gauss(0, 1) * rnd.choice([1e150, 1e140, 1e120, 1e-150, 1e-120])
check_blob(make_blob(128, 4, gen_bigscale), "adv/scale-mix")

def gen_cancel(i, j):
    return 1e9 + (i * 2 - 63) + j * 0.25 + rnd.gauss(0, 1e-9)
check_blob(make_blob(64, 3, gen_cancel), "adv/cancel-noise")

# near-cancellation at bigger offsets with tiny spreads
for off in (1e12, 1e14, 1e15, 3.162277660168379e15, 1e16, 1e17):
    def gen_near(i, j, off=off):
        return off + (i - 32) * 0.5 + j * 1e-3
    check_blob(make_blob(64, 3, gen_near), "adv/nearoff/%g" % off)

# subnormal ladder
def gen_sub(i, j):
    return 5e-324 * (1 + (i * 7 + j) % 9) * (1 if (i + j) % 2 else 2)
check_blob(make_blob(32, 2, gen_sub), "adv/subnormal")

# threshold knife-edge: two-value columns with sd ~ 1e-120 on both sides
for eps in (-1e-10, -1e-12, -1e-15, 0.0, 1e-15, 1e-12, 1e-10):
    d = 2e-120 * (1.0 + eps)
    def gen_edge(i, j, d=d):
        return 0.0 if i == 0 else d
    raw = make_blob(2, 8, gen_edge)
    exp = ck.exact_stats(raw)
    got = core.batch_stats([raw])
    tag = "adv/threshold eps=%g" % eps
    if got["skipped_dims"] != exp["skipped_dims"]:
        FAILS.append("%s: skip core=%d oracle=%d (sd0=%r sd1=%r)" %
                     (tag, got["skipped_dims"], exp["skipped_dims"],
                      got["dims_std"][0], exp["dims_std"][0]))
    cmp_stats(got, exp, tag)
    en = ck.exact_norm(raw, exp)
    cmp_norm(core.apply([raw], got), en, tag)

# constant columns mixed with live ones, various constant values incl subnormal const
def gen_constmix(i, j):
    if j in (1, 4):
        return [7.5, 0.0, 1e15, 1e-300, -3.25][j % 5] if j != 4 else 0.0
    return rnd.gauss(0, 1)
check_blob(make_blob(32, 6, gen_constmix), "adv/constmix")

# random arbitrary finite values across exponent range, many shapes
def safe_check(raw, tag, **kw):
    try:
        ck.exact_stats(raw)
    except Exception as e:  # noqa: BLE001 - oracle itself cannot represent this envelope
        print("skip oracle-unsupported %s: %r" % (tag, e), flush=True)
        return
    check_blob(raw, tag, **kw)

for t in range(40):
    rows = rnd.choice([1, 2, 3, 7, 16, 33, 64, 100])
    dim = rnd.choice([1, 2, 3, 8, 16, 32, 64])
    emax = rnd.choice([-300, -100, -10, 0, 10, 100, 150])
    def gen_rand(i, j, emax=emax):
        e = rnd.uniform(-300, min(150, emax + 10))
        g = max(-4.0, min(4.0, rnd.gauss(0, 1)))
        return g * (10.0 ** e)
    safe_check(make_blob(rows, dim, gen_rand), "adv/random%d r%d d%d e%d" % (t, rows, dim, emax),
               splits=("whole", "value", "row", "random"))
print("adversarial fuzz done; max rel err:", {k: "%.3e" % v for k, v in MAXERR.items()}, flush=True)

# ---------- 3. malformed / boundary codes ----------
good, _ = cases.batch("uniform", 5)
bad = [
    (40001, b""),
    (40001, b"\x00" * 15),
    (40001, cases.header(0, 4) + b"\x00" * 16),
    (40001, cases.header(4, 0) + b"\x00" * 16),
    (40002, cases.header(2, 2, 1) + struct.pack("<4d", 1, 2, 3, 4)),
    (40003, cases.header(1, 2) + struct.pack("<2d", 1.0, float("nan"))),
    (40003, cases.header(1, 2) + struct.pack("<2d", float("inf"), 1.0)),
    (40003, cases.header(1, 2) + struct.pack("<2d", float("-inf"), 1.0)),
    (40004, cases.header(2, 65) + b"\x00" * 16),
    (40004, cases.header(262145, 1) + b"\x00" * 16),
    (40004, cases.header(1, 1) + struct.pack("<d", 1.0) + b"\x00"),  # extra byte
]
for code, blob in bad:
    for parts in ([blob], [blob[i:i + 1] for i in range(len(blob))],
                  cases.split(blob, "random", seed=3, k=7)):
        try:
            core.batch_stats(parts)
            FAILS.append("bad code %d not raised for %d-byte blob" % (code, len(blob)))
        except ValueError as e:
            if not e.args or e.args[0] != code:
                FAILS.append("bad blob %d raised %r" % (code, e.args[:1]))
        except Exception as e:  # noqa: BLE001
            FAILS.append("bad blob %d raised %r" % (code, e))
# truncated header-declared batch -> n=0 skip result, no raise
trunc = cases.header(4, 8) + b"\x00" * 30
st = core.batch_stats([trunc])
if st["n"] != 0 or st["skipped_dims"] != 8:
    FAILS.append("truncated: n=%r skip=%r" % (st["n"], st["skipped_dims"]))
# recovery after fatal
core.batch_stats(cases.split(good, "value", dim=8))
print("error-code tests done; failures so far:", len(FAILS))

# ---------- 4. real 4 MiB input memory peak ----------
M = 4 << 20
d64 = 64
rows4 = (M - 16) // (d64 * 8)
rnd2 = random.Random(555)
parts4 = [rnd2.gauss(0, 1) for _ in range(d64)]
chunks = [cases.header(rows4, d64)]
for i in range(rows4):
    chunks.append(struct.pack("<%dd" % d64, *[rnd2.gauss(0, 1) for _ in range(d64)]))
blob4m = b"".join(chunks)
print("real 4MiB blob: len=%d rows=%d" % (len(blob4m), rows4))

def peak_of(fn):
    tracemalloc.start(); tracemalloc.reset_peak()
    r = fn()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak

st4, p_stat = peak_of(lambda: core.batch_stats([blob4m]))
nm4, p_app = peak_of(lambda: core.apply([blob4m], st4))
print("4MiB peak batch_stats=%d apply=%d (limit 4096); n=%d skip=%d" %
      (p_stat, p_app, st4["n"], st4["skipped_dims"]))
if p_stat > 4096 or p_app > 4096:
    FAILS.append("4MiB memory peak stat=%d apply=%d" % (p_stat, p_app))
# correctness of the 4MiB one against oracle would be slow-ish Fraction; spot check vs witness? witness too slow.
# verify my 4MiB stats with a fast independent float two-pass fsum oracle
import math as _m
cols = [[] for _ in range(d64)]
for i in range(st4["n"]):
    row = struct.unpack_from("<%dd" % d64, blob4m, 16 + i * d64 * 8)
    for j, v in enumerate(row):
        cols[j].append(v)
ma = 0.0; vs = 0.0; sk = 0
for j in range(d64):
    mu = _m.fsum(cols[j]) / len(cols[j])
    var = _m.fsum((x - mu) ** 2 for x in cols[j]) / len(cols[j])
    sd = _m.sqrt(var)
    if sd <= 1e-120:
        sk += 1; continue
    ma += abs(mu); vs += var
if st4["skipped_dims"] != sk or abs(st4["mean_abs_sum"] - ma) > 1e-10 * max(ma, 1e-300) \
   or abs(st4["var_sum"] - vs) > 1e-10 * max(vs, 1e-300):
    FAILS.append("4MiB stats mismatch: mine ma=%.12g vs=%.12g sk=%d; oracle ma=%.12g vs=%.12g sk=%d"
                 % (st4["mean_abs_sum"], st4["var_sum"], st4["skipped_dims"], ma, vs, sk))
print("4MiB independent float oracle check done")

# ---------- 5. performance ratio + scale growth, check-style ----------
bulk, _ = cases.batch("bulk", 12)
small, _ = cases.batch("bulk", 21)
bigp, _ = cases.batch("big", 22)

def best_pair(a, b, reps=5):
    gc.disable()
    try:
        ta = tb = float("inf")
        for _ in range(reps):
            t0 = time.perf_counter(); a(); dt = time.perf_counter() - t0; ta = min(ta, dt)
            t0 = time.perf_counter(); b(); dt = time.perf_counter() - t0; tb = min(tb, dt)
        return ta, tb
    finally:
        gc.enable()

tw, tm = best_pair(lambda: witness.batch_stats([bulk]),
                  lambda: core.batch_stats([bulk]))
print("PERF bulk: witness=%.3f ms core=%.3f ms ratio=%.1fx" % (tw * 1e3, tm * 1e3, tw / tm))
if tw / max(tm, 1e-9) < 20:
    FAILS.append("perf ratio %.1f < 20" % (tw / tm))

def per_value_pair(smallfn, bigfn, ns, nb, reps=9):
    gc.disable()
    try:
        ts = tb = float("inf")
        for _ in range(reps):
            t0 = time.perf_counter(); smallfn(); dt = time.perf_counter() - t0; ts = min(ts, dt)
            t0 = time.perf_counter(); bigfn(); dt = time.perf_counter() - t0; tb = min(tb, dt)
        return ts / ns, tb / nb
    finally:
        gc.enable()

ts, tb = per_value_pair(lambda: core.batch_stats([small]),
                        lambda: core.batch_stats([bigp]), 64 * 64, 1024 * 64)
print("SCALE per-value: small=%.1f ns big=%.1f ns growth=%.2f%%" %
      (ts * 1e9, tb * 1e9, (tb / ts - 1) * 100))
if tb > 1.10 * ts:
    FAILS.append("scale growth %.1f%% > 10%%" % ((tb / ts - 1) * 100))

# fragmented hot path timing (value split) for awareness
parts_v = cases.split(bulk, "value")
t0 = time.perf_counter()
for _ in range(20):
    core.batch_stats(parts_v)
dt = (time.perf_counter() - t0) / 20
print("value-split bulk(4098 shards): %.3f ms/call" % (dt * 1e3))

# ---------- 6. concurrency stress ----------
jobs = []
for case in ("uniform", "wide", "offset", "const", "scale", "cancel", "mixed"):
    raw, _ = cases.batch(case, 41)
    jobs.append((raw, ck.exact_stats(raw), ck.exact_norm(raw, ck.exact_stats(raw))))
errs = []
bar = threading.Barrier(12)

def worker(k):
    try:
        bar.wait()
        for r in range(5):
            raw, exp, en = jobs[(k + r) % len(jobs)]
            dim = int.from_bytes(raw[4:8], "little")
            parts = cases.split(raw, "value", dim=dim) if r % 2 == 0 else cases.split(raw, "random", seed=k, k=50)
            for _ in range(2):
                g = core.batch_stats(parts)
                cmp_stats(g, exp, "thread%d" % k)
                cmp_norm(core.apply(parts, g), en, "thread%d" % k)
    except Exception as e:  # noqa: BLE001
        errs.append("thread %d: %r" % (k, e))

ths = [threading.Thread(target=worker, args=(k,)) for k in range(12)]
t0 = time.perf_counter()
for t in ths: t.start()
for t in ths: t.join()
print("concurrency 12 threads x5 rounds done in %.2fs; errs=%d; total FAILS=%d"
      % (time.perf_counter() - t0, len(errs), len(FAILS)))
FAILS.extend(errs)

print("\n==== MAX REL ERRORS ====", {k: "%.3e" % v for k, v in MAXERR.items()})
if FAILS:
    print("\n".join("FAIL: " + f for f in FAILS[:60]))
    print("TOTAL FAILURES:", len(FAILS))
    sys.exit(1)
print("ALL HARDENING CHECKS PASSED")
