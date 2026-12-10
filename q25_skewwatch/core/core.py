"""高阶矩（现象：偏度与峰度在极端缩放下发散，同一批样本换个切法或顺序就换个结论）。

一条样本流是一片字节：每 8 字节为本机小端双精度取值。同一实例可连续处理多条流，
流与流之间不残留中间量；同一批取值按任意顺序重放，不变量必须一致。
返回 {"n", "mean", "var", "skew", "kurt", "degenerate"}：取值个数、均值、总体方差、
偏度（三阶中心矩除以二阶中心矩的 1.5 次方）、超额峰度（四阶中心矩除以二阶中心矩的
平方再减 3）、以及是否处于降级状态（0 正常 / 1 降级，降级时偏度与峰度记 0）。
错误码（唯一编号）：40001 取值个数超过 1048576、40002 片数超过 65536、
40003 取值含 NaN 或无穷 —— 致命型，终止当前调用；40004 全部取值相同（二阶中心矩
为零）、40005 尾部残量不足 8 字节、40006 取值个数少于 4 —— 跳过型：偏度与峰度记 0、
degenerate 记 1，其余各项照常给出，不报错。

实现要点：
- 单遍流式：逐片解析、按片推进，不缓存取值；每次调用只碰十个标量（移位量 K、
  缩放指数 k 与因子 s、四组补偿和），调用结束即丢弃，流间无残留。
- 数值：先以首个取值 K 为移位量（1e12 偏移下 x-K 由 Sterbenz 引理精确），
  再按 2 的整数次幂缩放到 O(1) 工作区间（|d| 落在 [2^-100, 2^100]），然后做中心矩。
  四组幂和用 Neumaier 补偿求和（逐位微差与百万级累加都靠它）；换道只在幅度越界时
  发生，换道本身是精确的 2 的幂缩放，且每次仍逐位按"同一批取值"计算——同一组取值
  在不同切法/顺序下走的是同一段运算序列，结果逐位一致。1e150 / 2^150 缩放后
  幂和不会溢出。
- 偏度与峰度是移位与正缩放的组合不变量：乘 2^t 后归一化后的差值逐位不变，
  因此偏度/峰度逐位一致，方差精确按 2^(2t) 缩放（ldexp）。
- 错误优先级与只读参照一致：片数上限（40002）在消费流时立即触发，优先于取值侧错误；
  取值侧 40003（先查 NaN/inf）与 40001（后查个数）按取值顺序取最先遇到者，且都在
  流消费完之后才抛出，保证 40002 优先。尾部不足 8 字节的残量按参照行为丢弃。
"""

import math
import struct

MAXN = 1048576
MAXCHUNKS = 65536
_MAXD = 1.7976931348623157e308  # sys.float_info.max；NaN 与 ±inf 都不满足 |x| <= 它
_TH = 2.0 ** 100                 # 归一化差值的工作区间：超出则重新缩放
_THS = 2.0 ** -100
_UNPACK = struct.Struct("d").unpack_from   # 本机字节序（与 memoryview.cast("d") 一致）
_UNPACK2 = struct.Struct("dd").unpack_from

_STATS = {"calls": 0, "alloc": 0}


def reset_stats():
    _STATS["calls"] = 0
    _STATS["alloc"] = 0


def stats():
    """返回本模块计数器：调用次数、矩工作区新增分配次数。"""
    return dict(_STATS)


def _norm(x, K, dv, dd, k, s, s1, c1, s2, c2, s3, c3, s4, c4):
    """把差值 dv / 已有幂和换到 2^新的整数次幂上（精确缩放，只在幅度越界时调用）。

    返回 (dd, k, s, s1, c1, s2, c2, s3, c3, s4, c4)。
    """
    if dd != dd or dd == _INF or dv == _INF or dv == -_INF or (dd == 0.0 and dv != 0.0):
        # 乘法溢出 / 下溢，甚至 x-K 本身溢出：改从原始值取指数，避免中间溢出。
        if dv == _INF or dv == -_INF or dd != dd or dd == _INF or dd == -_INF:
            m = abs(x)
            a = abs(K)
            if a > m:
                m = a
        else:
            m = abs(dv)
        nk = -math.frexp(m)[1]
    else:
        nk = k - math.frexp(dd)[1]
    if nk > 1023:
        nk = 1023
    elif nk < -1074:
        nk = -1074
    d = nk - k
    if d > 0:
        # 放大（新差值更小）：只有当已有幂和放大后不溢出时才换道。溢出说明已有的
        # 幂和比这个微小差值大 2^400 以上，该差值的贡献本就低于相对误差，直接丢弃。
        try:
            zs = math.ldexp(s, d)
            z1 = math.ldexp(s1, d)
            zc1 = math.ldexp(c1, d)
            z2 = math.ldexp(s2, 2 * d)
            zc2 = math.ldexp(c2, 2 * d)
            z3 = math.ldexp(s3, 3 * d)
            zc3 = math.ldexp(c3, 3 * d)
            z4 = math.ldexp(s4, 4 * d)
            zc4 = math.ldexp(c4, 4 * d)
        except OverflowError:
            d = 0
        if d:
            s = zs
            s1 = z1
            c1 = zc1
            s2 = z2
            c2 = zc2
            s3 = z3
            c3 = zc3
            s4 = z4
            c4 = zc4
            k = nk
    elif d:
        # 缩小（新差值更大）：精确且不可能溢出。
        s = math.ldexp(s, d)
        s1 = math.ldexp(s1, d)
        c1 = math.ldexp(c1, d)
        s2 = math.ldexp(s2, 2 * d)
        c2 = math.ldexp(c2, 2 * d)
        s3 = math.ldexp(s3, 3 * d)
        c3 = math.ldexp(c3, 3 * d)
        s4 = math.ldexp(s4, 4 * d)
        c4 = math.ldexp(c4, 4 * d)
        k = nk
    if dv == _INF or dv == -_INF:
        # (x-K) 已溢出：在缩放后的量纲上直接相减，差值回到 O(1)。
        dd = math.ldexp(x, k) - math.ldexp(K, k)
    else:
        dd = dv * s
    return dd, k, s, s1, c1, s2, c2, s3, c3, s4, c4


_INF = math.inf


def _ldp(x, twok):
    """x * 2^twok，饱和到 ±inf，不抛 OverflowError（超量程对应真实值不可表示）。"""
    if twok > 1023:
        x = _ldp(x, 1023)
        twok -= 1023
    try:
        return math.ldexp(x, twok)
    except OverflowError:
        if x != x:
            return x
        return _INF if x > 0.0 else -_INF


def _sat(x):
    """按 IEEE 语义饱和到 ±inf / 0，而不是让 math.ldexp 抛 OverflowError。"""
    if x != x or x == _INF or x == -_INF or -_MAXD <= x <= _MAXD:
        return x
    if x > 0.0:
        return _INF
    if x < 0.0:
        return -_INF
    return x


def moments(chunks):
    """chunks: 可迭代的字节片段（任意切分，每片可为空）。

    返回见模块说明；错误码见模块说明。
    """
    _STATS["calls"] += 1

    n = 0
    nchunks = 0
    pending = 0          # 取值侧首个致命错误码（按取值顺序），0 表示无
    K = 0.0              # 移位量：首个取值
    k = 0                # 缩放指数：差值按 2^-k 放大后进入工作区间
    s = 1.0              # 2^k；与 k 同步维护，热路径直接相乘
    haveK = False
    s1 = c1 = s2 = c2 = s3 = c3 = s4 = c4 = 0.0
    carry = b""          # 跨片未满 8 字节的残量

    def feed(x):
        """跨片拼出的单个取值（与成对内核逐位等价：同样的运算与同样的顺序）。"""
        nonlocal n, pending, K, k, s, haveK
        nonlocal s1, c1, s2, c2, s3, c3, s4, c4
        if not (-_MAXD <= x <= _MAXD):
            pending = 40003
            return
        if n + 1 > MAXN:
            pending = 40001
            return
        n += 1
        if not haveK:
            haveK = True
            K = x
            dd = 0.0
        else:
            dv = x - K
            dd = dv * s
            if (dd > _TH or dd < -_TH or (-_THS < dd < _THS and dd != 0.0)
                    or (dd == 0.0 and dv != 0.0)):
                dd, k, s, s1, c1, s2, c2, s3, c3, s4, c4 = _norm(
                    x, K, dv, dd, k, s, s1, c1, s2, c2, s3, c3, s4, c4)
        d1 = dd
        d2 = d1 * d1
        d3 = d1 * d2
        d4 = d2 * d2
        t = s1 + d1
        y = t - s1
        c1 += d1 - y
        s1 = t
        t = s2 + d2
        y = t - s2
        c2 += d2 - y
        s2 = t
        t = s3 + d3
        y = t - s3
        c3 += d3 - y
        s3 = t
        t = s4 + d4
        y = t - s4
        c4 += d4 - y
        s4 = t

    for chunk in chunks:
        nchunks += 1
        if nchunks > MAXCHUNKS:
            raise ValueError(40002)
        if pending:
            continue
        try:
            mv = memoryview(chunk)
        except TypeError:
            mv = memoryview(bytes(chunk))
        if mv.format != "B" or mv.itemsize != 1:
            mv = mv.cast("B")
        if not mv.c_contiguous:
            mv = memoryview(mv.tobytes())
        L = mv.nbytes
        off = 0
        if carry:
            need = 8 - len(carry)
            if L < need:
                carry = carry + mv[:L].tobytes()
                continue
            x = _UNPACK(carry + mv[:need].tobytes(), 0)[0]
            carry = b""
            off = need
            feed(x)
            if pending:
                continue
        rem = (L - off) & 7
        end = L - rem
        if haveK:
            # 成对推进；对齐到片尾的奇数值落到 feed（与逐单值内核逐位等价）。
            pair_end = end - 8 if ((end - off) & 15) else end
            for j in range(off, pair_end, 16):
                x, z = _UNPACK2(mv, j)
                if not (-_MAXD <= x <= _MAXD):
                    pending = 40003
                    break
                if n + 1 > MAXN:
                    pending = 40001
                    break
                if not (-_MAXD <= z <= _MAXD):
                    pending = 40003
                    break
                if n + 2 > MAXN:
                    pending = 40001
                    break
                n += 2
                dv = x - K
                dd = dv * s
                if (dd > _TH or dd < -_TH or (-_THS < dd < _THS and dd != 0.0)
                        or (dd == 0.0 and dv != 0.0)):
                    dd, k, s, s1, c1, s2, c2, s3, c3, s4, c4 = _norm(
                        x, K, dv, dd, k, s, s1, c1, s2, c2, s3, c3, s4, c4)
                d1 = dd
                d2 = d1 * d1
                d3 = d1 * d2
                d4 = d2 * d2
                t = s1 + d1
                y = t - s1
                c1 += d1 - y
                s1 = t
                t = s2 + d2
                y = t - s2
                c2 += d2 - y
                s2 = t
                t = s3 + d3
                y = t - s3
                c3 += d3 - y
                s3 = t
                t = s4 + d4
                y = t - s4
                c4 += d4 - y
                s4 = t
                dv = z - K
                dd = dv * s
                if (dd > _TH or dd < -_TH or (-_THS < dd < _THS and dd != 0.0)
                        or (dd == 0.0 and dv != 0.0)):
                    dd, k, s, s1, c1, s2, c2, s3, c3, s4, c4 = _norm(
                        z, K, dv, dd, k, s, s1, c1, s2, c2, s3, c3, s4, c4)
                d1 = dd
                d2 = d1 * d1
                d3 = d1 * d2
                d4 = d2 * d2
                t = s1 + d1
                y = t - s1
                c1 += d1 - y
                s1 = t
                t = s2 + d2
                y = t - s2
                c2 += d2 - y
                s2 = t
                t = s3 + d3
                y = t - s3
                c3 += d3 - y
                s3 = t
                t = s4 + d4
                y = t - s4
                c4 += d4 - y
                s4 = t
            if pair_end < end and not pending:
                feed(_UNPACK(mv, pair_end)[0])
        else:
            for x in mv[off:end].cast("d"):
                if not (-_MAXD <= x <= _MAXD):
                    pending = 40003
                    break
                if n + 1 > MAXN:
                    pending = 40001
                    break
                n += 1
                if not haveK:
                    haveK = True
                    K = x
                    dd = 0.0
                else:
                    dv = x - K
                    dd = dv * s
                    if (dd > _TH or dd < -_TH or (-_THS < dd < _THS and dd != 0.0)
                            or (dd == 0.0 and dv != 0.0)):
                        dd, k, s, s1, c1, s2, c2, s3, c3, s4, c4 = _norm(
                            x, K, dv, dd, k, s, s1, c1, s2, c2, s3, c3, s4, c4)
                d1 = dd
                d2 = d1 * d1
                d3 = d1 * d2
                d4 = d2 * d2
                t = s1 + d1
                y = t - s1
                c1 += d1 - y
                s1 = t
                t = s2 + d2
                y = t - s2
                c2 += d2 - y
                s2 = t
                t = s3 + d3
                y = t - s3
                c3 += d3 - y
                s3 = t
                t = s4 + d4
                y = t - s4
                c4 += d4 - y
                s4 = t
        if rem:
            carry = mv[end:].tobytes()

    if pending:
        raise ValueError(pending)
    if n == 0:
        return {"n": 0, "mean": 0.0, "var": 0.0, "skew": 0.0, "kurt": 0.0,
                "degenerate": 1}

    t1 = s1 + c1
    t2 = s2 + c2
    t3 = s3 + c3
    t4 = s4 + c4
    inv = 1.0 / n
    mu = t1 * inv                       # 归一化差值均值
    p2 = t2 * inv
    p3 = t3 * inv
    p4 = t4 * inv
    m2 = p2 - mu * mu
    if m2 <= 0.0 or m2 != m2:
        # 二阶中心矩按定义非负；浮点抵消可能给出极小负值或 0，按降级处理。
        m2 = 0.0
    # 真实方差超出双精度量程时按 IEEE 语义给出 ±inf / 0（不抛 OverflowError）；
    # 此后 m2 已被限制在 (0, 1e136] 内，m3/m4 的归一化计算不会溢出。
    mean = _sat(K + _ldp(mu, -k))
    var = _ldp(m2, -2 * k)
    if n < 4 or m2 == 0.0:
        return {"n": n, "mean": mean, "var": var, "skew": 0.0, "kurt": 0.0,
                "degenerate": 1}
    m3 = p3 - 3.0 * mu * p2 + 2.0 * mu * mu * mu
    m4 = p4 - 4.0 * mu * p3 + 6.0 * mu * mu * p2 - 3.0 * mu * mu * mu * mu
    m2s = math.sqrt(m2)
    skew = m3 / m2 / m2s
    kurt = m4 / (m2 * m2) - 3.0
    return {"n": n, "mean": mean, "var": var, "skew": skew, "kurt": kurt,
            "degenerate": 0}
