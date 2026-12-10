
import time

import cases
import core


def main():
    for case in ("uniform", "wide", "single", "offset", "scale", "const", "mixed"):
        raw, _m = cases.batch(case, 11)
        dim = int.from_bytes(raw[4:8], "little")
        core.reset_stats()
        t0 = time.perf_counter()
        st = core.batch_stats(cases.split(raw, "whole"))
        t1 = time.perf_counter()
        nm = core.apply(cases.split(raw, "whole"), st)
        t2 = time.perf_counter()
        s = core.stats()
        print("case=%s bytes=%d n=%d dim=%d skipped=%d alloc=%d stats_ms=%.3f "
              "apply_ms=%.3f mean_abs=%.17g var_sum=%.17g norm_max=%.17g"
              % (case, len(raw), st["n"], dim, st["skipped_dims"], s["alloc"],
                 (t1 - t0) * 1e3, (t2 - t1) * 1e3, st["mean_abs_sum"],
                 st["var_sum"], nm["norm_abs_max"]))
    raw, _m = cases.batch("bulk", 12)
    n = int.from_bytes(raw[0:4], "little") * int.from_bytes(raw[4:8], "little")
    best = 0.0
    for _ in range(3):
        t0 = time.perf_counter()
        core.batch_stats(cases.split(raw, "whole"))
        dt = time.perf_counter() - t0
        rate = n / dt if dt > 0 else 0.0
        if rate > best:
            best = rate
    print("bulk values=%d values_per_s=%.0f" % (n, best))
    print("done")


if __name__ == "__main__":
    main()
