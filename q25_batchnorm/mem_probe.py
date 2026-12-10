"""资源探针（可选）：复刻 check.py 第六节的 tracemalloc 峰值测量。

    cd q25_batchnorm && python mem_probe.py

对 4KB / 1MB / 4MB 三档输入分别测量 batch_stats 与 apply 的单次调用
新增 traced 内存峰值（阈值 4096 字节，与 check.py 的 MEM_MAX 一致）。
注意 cases.batch("big") 实际为 1024x64（约 512KB），故 1MB/4MB 切片
都回落到同一整批；hardening_fuzz.py 另含真实 4MiB（8191x64）测量。
"""
import os
import sys
import tracemalloc

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import cases  # noqa: E402
import core  # noqa: E402

MEM_MAX = 4096


def peak_of(fn):
    tracemalloc.start()
    tracemalloc.reset_peak()
    r = fn()
    _cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return r, peak


def main():
    big, _m = cases.batch("big", 5)
    print("base big bytes=%d (rows=1024 dim=64)" % len(big))
    ok = True
    for name, blob in (("4KB", big[:4096]),
                       ("1MB", big[:1 << 20]),
                       ("4MB", big[:4 << 20])):
        st, pk_s = peak_of(lambda: core.batch_stats([blob]))
        _nm, pk_a = peak_of(lambda: core.apply([blob], st))
        flag_s = "OK" if pk_s <= MEM_MAX else "OVER"
        flag_a = "OK" if pk_a <= MEM_MAX else "OVER"
        ok &= pk_s <= MEM_MAX and pk_a <= MEM_MAX
        print("%-3s blen=%7d n=%4d skip=%d | stats peak=%4d %s | "
              "apply peak=%4d %s (limit %d)"
              % (name, len(blob), st["n"], st["skipped_dims"],
                 pk_s, flag_s, pk_a, flag_a, MEM_MAX))
    # 真实 4 MiB 输入
    import struct
    rnd = __import__("random").Random(555)
    d = 64
    rows = ((4 << 20) - 16) // (d * 8)
    out = [cases.header(rows, d)]
    for _i in range(rows):
        out.append(struct.pack("<%dd" % d, *[rnd.gauss(0, 1) for _ in range(d)]))
    blob4m = b"".join(out)
    st, pk_s = peak_of(lambda: core.batch_stats([blob4m]))
    _nm, pk_a = peak_of(lambda: core.apply([blob4m], st))
    ok &= pk_s <= MEM_MAX and pk_a <= MEM_MAX
    print("4MiB real blen=%d n=%d | stats peak=%d | apply peak=%d"
          % (len(blob4m), st["n"], pk_s, pk_a))
    print("MEM PROBE", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
