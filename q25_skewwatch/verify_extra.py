"""补充验证：check.py 之外的边界/数值/切分压力测试（不改动 check.py）。

用法：cd q25_skewwatch && python verify_extra.py
"""
import array
import math
import random

import cases
import check
import core
import witness

INF = float("inf")


def ok(cond, msg):
    if not cond:
        raise SystemExit("FAIL " + msg)


def close(g, e, tag):
    ok(g is not None, tag + " 不是数值")
    ok(abs(g - e) <= 1e-12 * max(abs(e), 1e-300), "%s %r 期望 %r" % (tag, g, e))


def main():
    # 1) 逐字节 1..7 字节切分：跨片拼值路径（carry）逐位等价
    rnd = random.Random(5)
    raw = array.array("d", [rnd.uniform(-2, 2) for _ in range(4096)]).tobytes()
    exp = check.exact(raw)
    n = len(raw)
    for step in (1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 13, 16, 17, 24, 31, 32):
        parts = [raw[i:i + step] for i in range(0, n, step)]
        ok(len(parts) <= 65536, "片数超限")
        got = core.moments(parts)
        ok(got["n"] == exp["n"], "step%d n" % step)
        for key in ("mean", "var", "skew", "kurt"):
            close(got[key], exp[key], "step%d %s" % (step, key))
    print("PASS 1..32 字节切分（含跨片拼值）")

    # 2) 片数上限边界：恰好 65536 片可用，65537 片 -> 40002
    big = array.array("d", [rnd.uniform(-2, 2) for _ in range(40960)]).tobytes()
    parts = [big[i:i + 8] for i in range(0, len(big), 8)]
    parts += [b""] * (65536 - len(parts))
    ok(core.moments(parts)["n"] == 40960, "65536 片")
    try:
        core.moments(parts + [b""])
        ok(False, "65537 片未报错")
    except ValueError as e:
        ok(e.args[0] == 40002, "65537 片错误码 %r" % (e.args[:1],))
    ok(witness.moments(parts)["n"] == 40960, "参照 65536 片")
    print("PASS 片数上限 65536/65537")

    # 3) 取值个数上限：1048576 可用，1048577 -> 40001
    vals = array.array("d", [1.0] * 1048576).tobytes()
    ok(core.moments([vals])["n"] == 1048576, "1048576 值")
    ok(witness.moments([vals])["n"] == 1048576, "参照 1048576 值")
    fills = [
        (40001, lambda: array.array("d", [1.0] * 1048577).tobytes()),
        # 参照与实现都按取值顺序先查 NaN/inf（40003）再查个数（40001）
        (40003, lambda: array.array("d", [float("nan")] + [1.0] * 1048576).tobytes()),
        (40003, lambda: array.array("d", [1.0] * 1048576
                                    + [float("nan")]).tobytes()),
    ]
    for want, fill in fills:
        blob = fill()
        nvals = len(blob) // 8
        splittings = [("整块", [blob])]
        if nvals <= 65536:
            splittings.append(("逐值", [blob[i:i + 8]
                                       for i in range(0, len(blob), 8)]))
        for label, parts in splittings:
            try:
                core.moments(parts)
                ok(False, "超上限未报错")
            except ValueError as e:
                ok(e.args[0] == want, "超上限错误码 %r 期望 %d" % (e.args[:1], want))
            try:
                witness.moments([blob])
            except ValueError as e:
                ok(e.args[0] == want, "参照超上限错误码 %r" % (e.args[:1],))
    print("PASS 取值上限 1048576/1048577（含尾随 NaN）")

    # 4) 40002 优先于取值侧错误
    nanblob = array.array("d", [1.0, 2.0, float("nan")]).tobytes()
    parts = [b""] * 65536 + [nanblob]
    try:
        core.moments(parts)
        ok(False, "未报错")
    except ValueError as e:
        ok(e.args[0] == 40002, "优先级 %r" % (e.args[:1],))
    print("PASS 40002 优先于 40003")

    # 5) NaN / ±inf 在每个位置、每种切法
    for value in (float("nan"), INF, -INF):
        for pos in range(6):
            vals = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
            vals[pos] = value
            blob = array.array("d", vals).tobytes()
            for mode_parts in ([blob],
                              [blob[i:i + 8] for i in range(0, len(blob), 8)],
                              [blob[i:i + 3] for i in range(0, len(blob), 3)],
                              [blob[i:i + 8] for i in range(0, len(blob), 8)][::-1]):
                try:
                    core.moments(mode_parts)
                    ok(False, "畸形未报错")
                except ValueError as e:
                    ok(e.args[0] == 40003, "畸形错误码 %r" % (e.args[:1],))
                try:
                    witness.moments(mode_parts[:1])
                except ValueError as e:
                    ok(e.args[0] == 40003, "参照畸形错误码 %r" % (e.args[:1],))
    print("PASS NaN/±inf 全位置全切法")

    # 6) 跳过型：致命错误之后同一入口仍可继续
    good = cases.stream("uniform", 5)[0]
    for _ in range(3):
        try:
            core.moments([bad_after_nan()])
        except ValueError as e:
            ok(e.args[0] == 40003, "复算前畸形")
        check.verify(core.moments(cases.split(good, "byte")), check.exact(good),
                     "畸形后复算")
    same = array.array("d", [7.25] * 9).tobytes()
    few = array.array("d", [1.0, 2.0, 3.0]).tobytes()
    tail = cases.stream("uniform", 23)[0]
    for _ in range(3):
        for blob, want_n in ((same, 9), (few, 3),
                             (tail[:len(tail) - 5], None),
                             (b"", 0), (b"\x01\x02\x03\x04", 0)):
            got = core.moments([blob])
            check.verify(got, check.exact(blob), "跳过型")
            if want_n is not None:
                ok(got["n"] == want_n and got["degenerate"] == 1, "跳过型标记")
    print("PASS 跳过型降级 + 同入口继续")

    # 7) 随机重放 / 每片字节与只读参照逐项一致
    for case in ("uniform", "skewed", "heavy", "bimodal", "offset", "huge",
                 "scaled", "near"):
        raw, _n = cases.stream(case, 13)
        exp = check.exact(raw)
        for _ in range(4):
            units = [raw[i:i + 8] for i in range(0, len(raw), 8)]
            random.shuffle(units)
            got = core.moments(units)
            got2 = witness.moments(units)
            for key in ("n", "mean", "var", "skew", "kurt", "degenerate"):
                g, w, e = got[key], got2[key], exp[key]
                if key in ("n", "degenerate"):
                    ok(g == w == e, "%s %s" % (case, key))
                else:
                    floor = 1e-300 if key == "var" else 1.0
                    ok(abs(g - w) <= 1e-12 * max(abs(w), floor),
                       "%s 与只读参照 %s 不一致" % (case, key))
                    ok(abs(g - e) <= 1e-12 * max(abs(e), floor),
                       "%s 与整块参照 %s 不一致" % (case, key))
    print("PASS 乱序重放与两条参照一致")

    # 8) 缩放不变量：±2^150 逐位一致，方差 4 的幂缩放；符号翻转对称
    for case in ("uniform", "skewed", "heavy", "bimodal", "offset"):
        raw, _n = cases.stream(case, 17)
        base = core.moments([raw])
        for k in (-150, -40, -1, 1, 40, 150):
            scaled = check.rescaled(raw, k)
            got = core.moments([scaled])
            ok(not got["degenerate"], "缩放后降级")
            ok(got["skew"] == base["skew"], "%s 2^%d skew 非逐位一致" % (case, k))
            ok(got["kurt"] == base["kurt"], "%s 2^%d kurt 非逐位一致" % (case, k))
            want = base["var"] * math.ldexp(1.0, 2 * k)
            close(got["var"], want, "%s 2^%d var" % (case, k))
            check.verify(got, check.exact(scaled), "%s 2^%d" % (case, k))
        neg = array.array("d", [-x for x in memoryview(raw).cast("d")]).tobytes()
        got = core.moments([neg])
        ok(got["skew"] == -base["skew"] and got["kurt"] == base["kurt"],
           "%s 符号翻转对称性" % case)
    print("PASS 2 的幂缩放（逐位）+ 符号翻转")

    # 9) 极端量程：1e-300 与 1e300 混合下的重排一致（不溢出、不抖动）
    rnd = random.Random(11)
    vals = ([rnd.gauss(0, 1) * 1e300 for _ in range(16)]
            + [rnd.gauss(0, 1) * 1e-300 for _ in range(16)])
    blob = array.array("d", vals).tobytes()
    base = None
    for _ in range(5):
        perm = list(vals)
        rnd.shuffle(perm)
        got = core.moments([array.array("d", perm).tobytes()])
        if base is None:
            base = got
        else:
            for key in ("mean", "var", "skew", "kurt"):
                if key == "var" and abs(base[key]) == math.inf:
                    continue  # 1e300 量级方差按 IEEE 语义饱和为 inf
                close(got[key], base[key], "极端量程重排 %s" % key)
    print("PASS 1e300/1e-300 混合重排")

    # 10) 各种容器形态：array / memoryview / bytearray / 单字节 list / 生成器
    vals = [rnd.gauss(0, 1) for _ in range(50)]
    blob = array.array("d", vals).tobytes()
    exp = check.exact(blob)
    for label, parts in (("array", [array.array("d", vals)]),
                         ("memoryview", [memoryview(blob)]),
                         ("bytearray", [bytearray(blob)]),
                         ("one-byte", [[b] for b in blob]),
                         ("generator", (bytes([b]) for b in blob)),
                         ("mixed", [blob[:1], memoryview(blob[1:])])):
        got = core.moments(parts)
        check.verify(got, exp, label)
    print("PASS 容器形态")

    import bench
    bench.main()
    print("OK verify_extra")


def bad_after_nan():
    return array.array("d", [1.0, 2.0, float("nan"), 3.0]).tobytes()


if __name__ == "__main__":
    main()
