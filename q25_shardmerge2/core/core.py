"""分片合并组件（q25_shardmerge2）。

核心思想：每一个有限的二进制64取值 x 都可以**精确**表示为

    x = K * 2**-1074

其中 K 是整数（2**-1074 是最小次正规数 5e-324 的精确值）。因此一批取值的精确和就是
整数 T = Σ K_i 乘以 2**-1074：

* `partial` 用零拷贝的 `memoryview.cast('Q')` 直接读原始 uint64 位模式，按 IEEE-754
  位段把每个取值翻译成整数 K，逐片累加出 (n, T) 句柄——不复制字节、不构造 Fraction、
  不做任何浮点加法；
* `merge` 只是两个句柄的 (n, T) 整数相加。整数加法满足结合律/交换律，所以无论左折、
  右折、乱序、蝴蝶还是随机配对树，无论分片怎么重切，合并出的 T 与 n 都逐位相同；
* `finalize` 只在最后做一次正确舍入：`T / 2**1074`（CPython 整数真除法按
  round-to-nearest-even 给出精确有理数 T/2**1074 的正确舍入二进制64），与只读参照
  “逐值 Fraction 精确求和后 float()”的结果逐位一致。

错误码（ValueError 的唯一参数）：
    40001 分片字节数不是 8 的倍数
    40002 取值含 NaN 或无穷
    40003 单片取值个数超过 262144
    40004 合计超出双精度上限（正确舍入结果为无穷）
    40005 空分片（跳过型：partial(b"") 正常返回空句柄，不贡献取值）
    40006 合并后取值总数超过 1048576（与只读参照 merge 的判定一致：严格大于）

实现只使用 Python 标准库；句柄是不可变的 `(n, T)` 元组，可被任意线程并发使用。
"""

# 单片 / 合并后取值数上限（与 cases.py / check.py / witness 一致）
MAXSHARD = 262144
MAXVALS = 1048576

# 所有二进制64（含次正规）都是 2**-1074 的整数倍
_GRID_SHIFT = 1074
_GRID_DEN = 1 << _GRID_SHIFT

# uint64 位段
_SIGN_BIT = 1 << 63
_EXP_SHIFT = 52
_EXP_MASK = 0x7FF
_FRAC_MASK = (1 << 52) - 1
_IMPLICIT_ONE = 1 << 52
_EXP_SPECIAL = 0x7FF  # 指数全 1：Inf / NaN

# 错误编号
ERR_BAD_LENGTH = 40001
ERR_NONFINITE = 40002
ERR_SHARD_TOO_LARGE = 40003
ERR_OVERFLOW = 40004
ERR_EMPTY_SHARD = 40005  # 跳过型编号；空片不抛错，仅由句柄 n=0 体现
ERR_TOTAL_TOO_LARGE = 40006

_STATS = {"calls": 0, "alloc": 0}


def reset_stats():
    """清零入口调用计数与合并工作区分配计数（本实现无工作区缓冲，alloc 恒为 0）。"""
    _STATS["calls"] = 0
    _STATS["alloc"] = 0


def stats():
    """返回本模块计数器：calls=公开入口调用次数，alloc=合并工作区新增分配次数。"""
    return dict(_STATS)


def partial(shard):
    """把一片字节（每 8 字节一个本机小端 binary64，长度可为 0）变成句柄 `(n, T)`。

    逐片交出句柄；校验顺序与只读参照一致：长度 -> 单片数量上限 -> 逐值有限性扫描。
    空分片是跳过型：返回 `(0, 0)`，不贡献取值，句柄可照常参与 merge/finalize。
    """
    _STATS["calls"] += 1

    nbytes = len(shard)
    if nbytes % 8 != 0:
        raise ValueError(ERR_BAD_LENGTH)

    n = nbytes >> 3
    if n > MAXSHARD:
        raise ValueError(ERR_SHARD_TOO_LARGE)

    if n == 0:
        # 40005 为跳过型编号：空片安静跳过，句柄照常可用。
        return (0, 0)

    # 零拷贝视图：不复制 shard 的字节，峰值内存只有视图与逐值临时整数。
    words = memoryview(shard).cast("Q")

    total = 0
    frac_mask = _FRAC_MASK
    implicit_one = _IMPLICIT_ONE
    sign_bit = _SIGN_BIT
    exp_mask = _EXP_MASK
    exp_special = _EXP_SPECIAL

    for q in words:
        exp = (q >> _EXP_SHIFT) & exp_mask
        if exp == exp_special:
            # 指数全 1：小数段为 0 是 ±Inf，否则是 NaN（含 signaling NaN）。
            raise ValueError(ERR_NONFINITE)
        frac = q & frac_mask
        if exp == 0:
            # 次正规 / 零：x = (-1)^s * frac * 2**-1074，K = ±frac。
            k = frac
        else:
            # 正规数：x = (-1)^s * (2**52 + frac) * 2**(exp - 1075)
            #         = (-1)^s * ((2**52 + frac) << (exp - 1)) * 2**-1074
            k = (frac | implicit_one) << (exp - 1)
        if q & sign_bit:
            total -= k
        else:
            total += k

    return (n, total)


def merge(a, b):
    """两两合并两个句柄，返回新句柄 `(n_a + n_b, T_a + T_b)`。

    纯整数加法，与合并顺序/树形无关；合并后取值总数严格超过 1048576 时
    抛 ValueError(40006)（与只读参照 witness.merge 的判定完全一致）。
    """
    _STATS["calls"] += 1

    n = a[0] + b[0]
    if n > MAXVALS:
        raise ValueError(ERR_TOTAL_TOO_LARGE)
    return (n, a[1] + b[1])


def finalize(handle):
    """交出 `{"n": 取值总数, "total": 精确和的正确舍入 binary64}`。

    全程只做一次浮点转换：精确整数比 T / 2**1074 的正确舍入。若正确舍入结果
    超出双精度范围（整数真除法抛 OverflowError），转成致命错误 ValueError(40004)。
    """
    _STATS["calls"] += 1

    n, total_int = handle
    if n == 0 or total_int == 0:
        # 空批，或所有取值精确抵消为 0（T 恰为 0）：合计就是 +0.0。
        return {"n": n, "total": 0.0}

    try:
        total = total_int / _GRID_DEN
    except OverflowError:
        raise ValueError(ERR_OVERFLOW)
    if total != total or total in (float("inf"), float("-inf")):
        # 理论上不可达（位模式扫描已拒绝 NaN/Inf，真除法溢出走上面的分支），
        # 保留防御性判定以保证契约。
        raise ValueError(ERR_OVERFLOW)

    return {"n": n, "total": total}
