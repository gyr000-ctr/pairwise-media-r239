
import time

import cases
import core


def main():
    for case in ("uniform", "single", "sparse", "cancel", "scale", "subnormal"):
        parts, n = cases.shards(case, 11)
        core.reset_stats()
        t0 = time.perf_counter()
        h = None
        for p in parts:
            h = core.partial(p) if h is None else core.merge(h, core.partial(p))
        got = core.finalize(h if h is not None else core.partial(b""))
        dt = (time.perf_counter() - t0) * 1e3
        st = core.stats()
        print("case=%s shards=%d values=%d alloc=%d ms=%.3f n=%d total=%.17g"
              % (case, len(parts), n, st["alloc"], dt, got["n"], got["total"]))
    parts, n = cases.shards("bulk", 12)
    best = 0.0
    for _ in range(3):
        t0 = time.perf_counter()
        h = None
        for p in parts:
            h = core.partial(p) if h is None else core.merge(h, core.partial(p))
        core.finalize(h)
        dt = time.perf_counter() - t0
        rate = n / dt if dt > 0 else 0.0
        if rate > best:
            best = rate
    print("bulk shards=%d values=%d values_per_s=%.0f" % (len(parts), n, best))
    print("done")


if __name__ == "__main__":
    main()
