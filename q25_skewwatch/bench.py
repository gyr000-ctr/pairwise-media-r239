
import time

import cases
import core


def main():
    for case in ("uniform", "skewed", "heavy", "bimodal", "offset", "huge", "near"):
        raw, n = cases.stream(case, 11)
        core.reset_stats()
        t0 = time.perf_counter()
        got = core.moments(cases.split(raw, "whole"))
        dt = (time.perf_counter() - t0) * 1e3
        st = core.stats()
        print("case=%s n=%d alloc=%d ms=%.3f mean=%.17g var=%.17g skew=%.17g "
              "kurt=%.17g degenerate=%d"
              % (case, n, st["alloc"], dt, got["mean"], got["var"],
                 got["skew"], got["kurt"], got["degenerate"]))
    raw, n = cases.stream("bulk", 12)
    best = 0.0
    for _ in range(3):
        t0 = time.perf_counter()
        core.moments(cases.split(raw, "whole"))
        dt = time.perf_counter() - t0
        rate = n / dt if dt > 0 else 0.0
        if rate > best:
            best = rate
    print("bulk n=%d values_per_s=%.0f" % (n, best))
    print("done")


if __name__ == "__main__":
    main()
