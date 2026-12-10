"""批内归一化统计组件（仅标准库）。

数据布局：一片字节 = 16 字节头（行数 u32LE、维数 u32LE、保留 u64 必须为 0），
随后是 行数×维数 个小端 f64，行优先。输入是任意切分后的字节片段可迭代对象，
行边界与取值边界都可能落在片段中间；本模块以很小的定长工作区跨片段重组，
按“整行”粒度取景：尾部不足一整行的残行（哪怕其中含若干完整取值）整体丢弃。

数值方法（针对大偏移 / 大尺度 / 近抵消）：
  对每个维以该维第一个完整行的取值为锚点 a，先求残差 u = x - a。大常量偏移
  在减法中按 IEEE-754 就近精确消除（邻近同数量级相减满足 Sterbenz），随后在
  小量级残差上做 Welford 在线均值 / 离差平方和，避免“1e15 偏移 + O(1) 波动”
  时直接对 x 做均值中心化产生的量级性方差误差。最终
      m_j  = a_j + mean(u_j)
      sd_j = sqrt(M2_j / n)
  与只读高精度参照（Fraction 有理两遍）在验收容差 1e-12 内一致。

错误码（ValueError.args[0]，唯一编号）：
  40001 总行数/总维数为零（头部声明），或输入不足 16 字节，或 apply 的维数
        与 stats 句柄不符；
  40002 保留 u64 字段非零；
  40003 取值含 NaN / +Inf / -Inf；
  40004 行数 > 262144 或维数 > 64，或声明行数的完整行之后仍有多余字节。
  以上四类为致命型：立即终止当前调用（不返回结果）。
  40005 某维标准差 <= 1e-120：跳过该维，不计入均值/方差汇总，stds 槽位置 0，
        并计入 skipped_dims（跳过型，不报错）；
  40006 尾部不足一整行：残行整体丢弃，按已完整行计入 n（跳过型，不报错），
        同一入口可继续处理下一批。

模块级函数无跨批残留状态；计数器仅用于 bench 指标。并发调用各自持有局部
工作区，结果互不影响。
"""

import math
import struct
import threading
from array import array

__all__ = ["batch_stats", "apply", "reset_stats", "stats"]

MAXDIM = 64
MAXROWS = 262144
SKIP_STD = 1e-120
_INF = float("inf")
_HEADER = struct.Struct("<IIQ")

_STATS = {"calls": 0, "alloc": 0}
_LOCK = threading.Lock()
_FMT_CACHE = {}


def _row_fmt(dim):
    fmt = _FMT_CACHE.get(dim)
    if fmt is None:
        fmt = struct.Struct("<%dd" % dim)
        _FMT_CACHE[dim] = fmt
    return fmt


def reset_stats():
    """清零模块计数器（bench 使用）。不影响任何批处理状态。"""
    with _LOCK:
        _STATS["calls"] = 0
        _STATS["alloc"] = 0


def stats():
    """返回本模块计数器：调用次数、紧凑工作区数组分配次数。"""
    with _LOCK:
        return dict(_STATS)


class _Pull:
    """在片段可迭代对象上顺序取字节；只缓存“当前片段”，不复制整批。"""

    __slots__ = ("it", "chunk", "pos")

    def __init__(self, shards):
        self.it = iter(shards)
        self.chunk = b""
        self.pos = 0

    def _next_chunk(self):
        while True:
            try:
                chunk = next(self.it)
            except StopIteration:
                self.chunk = b""
                self.pos = 0
                return False
            if chunk:  # 空片段无害，直接跳过
                self.chunk = chunk
                self.pos = 0
                return True

    def read_header(self):
        """取满 16 字节头；流不足 16 字节返回 None。"""
        head = bytearray()
        while len(head) < 16:
            if self.pos < len(self.chunk):
                take = min(16 - len(head), len(self.chunk) - self.pos)
                head.extend(self.chunk[self.pos:self.pos + take])
                self.pos += take
                continue
            if not self._next_chunk():
                return None
        return bytes(head)


class _Framer:
    """按行优先布局把任意切分的字节流重组为完整行。

    每个完整行的 dim 个 f64 以一个 tuple 交给 consume(vals, row_no)；
    跨片段边界的行先拼进 <= dim*8（<=512B）的小缓冲。残行（尾部不足一行）
    只缓存在 rcarry 中，绝不提交。校验顺序与只读参照 _load/parse 完全一致。
    """

    __slots__ = ("pull", "rows_decl", "dim", "fmt", "rcarry",
                 "rows_done")

    def __init__(self, shards):
        pull = _Pull(shards)
        head = pull.read_header()
        if head is None:
            raise ValueError(40001)
        rows, dim, reserved = _HEADER.unpack(head)
        if rows == 0 or dim == 0:
            raise ValueError(40001)
        if reserved != 0:
            raise ValueError(40002)
        if dim > MAXDIM or rows > MAXROWS:
            raise ValueError(40004)
        self.pull = pull
        self.rows_decl = rows
        self.dim = dim
        self.fmt = _row_fmt(dim)
        self.rcarry = bytearray()   # 上一片末尾不足一整行的前缀，长度 < stride
        self.rows_done = 0

    def _accept(self, vals, consume):
        # 声明行数之外的字节一律按多余字节处理（且不再校验其中取值，
        # 与参照“先判 used==rows 再报 40004”的顺序一致）。
        if self.rows_done >= self.rows_decl:
            raise ValueError(40004)
        for v in vals:
            if v != v or v == _INF or v == -_INF:
                raise ValueError(40003)
        consume(vals, self.rows_done + 1)
        self.rows_done += 1

    def _feed(self, c, k, consume):
        dim = self.dim
        stride = dim * 8
        rcarry = self.rcarry

        while True:
            if rcarry:
                need = stride - len(rcarry)
                avail = len(c) - k
                if avail >= need:
                    rowbuf = bytes(rcarry) + c[k:k + need]
                    rcarry.clear()
                    k += need
                    vals = self.fmt.unpack(rowbuf)
                    self._accept(vals, consume)
                    rowbuf = None
                    vals = None
                    continue
                # 当前片段剩余字节仍凑不齐一整行：全部并入残行缓冲，等下一片。
                rcarry.extend(c[k:])
                return

            # 无跨片残前缀：直接在当前片段上按整行取景，避免复制。
            while k + stride <= len(c):
                vals = self.fmt.unpack_from(c, k)
                self._accept(vals, consume)
                k += stride
                vals = None
            if k < len(c):
                rcarry.extend(c[k:])  # 长度 < stride
            return

    def run(self, consume):
        pull = self.pull
        while True:
            c = pull.chunk
            k = pull.pos
            self._feed(c, k, consume)
            pull.pos = len(c)
            if not pull._next_chunk():
                break
        # 所有片段喂完：若已收满声明行数却仍有残留字节 => 多余字节 40004；
        # 若尚未收满 => 尾部残行，按 40006 静默丢弃。
        if self.rows_done == self.rows_decl and self.rcarry:
            raise ValueError(40004)


def batch_stats(shards):
    """统计同一批片段的逐维指标。

    返回 dict：n（实际完整行数）、dim、mean_abs_sum（非跳过维的
    |均值| 顺序累加）、var_sum（非跳过维总体方差的顺序累加）、
    skipped_dims、dims_mean、dims_std（后两者为 array('d')，按下标对齐；
    被跳过维的 std 为 0.0）。
    """
    with _LOCK:
        _STATS["calls"] += 1
        _STATS["alloc"] += 3  # mean / m2 / anchor 三个定长紧凑工作数组

    fr = _Framer(shards)
    dim = fr.dim

    # 紧凑工作区：64 个 f64 仅 512B/数组，保证单次调用新增峰值远小于 4KB。
    mean_u = array("d", [0.0]) * dim   # 残差均值（结束时改写为原始均值 m）
    m2 = array("d", [0.0]) * dim       # 残差离差平方和（结束时改写为 sd）
    anchor = array("d", [0.0]) * dim   # 每维第一个完整行的锚点

    def consume(vals, row_no):
        if row_no == 1:
            for j in range(dim):
                anchor[j] = vals[j]
            return
        inv_n = 1.0 / row_no
        for j in range(dim):
            u = vals[j] - anchor[j]
            mu = mean_u[j]
            d = u - mu
            mu_new = mu + d * inv_n
            mean_u[j] = mu_new
            m2[j] = m2[j] + d * (u - mu_new)

    fr.run(consume)
    used = fr.rows_done

    skipped = 0
    mean_abs_sum = 0.0
    var_sum = 0.0
    if used == 0:
        # 没有任何完整行：参照对空列逐维计 skipped，均值/方差汇总为 0。
        skipped = dim
        # mean_u / m2 保持全 0，即 dims_mean=0、dims_std=0。
    else:
        for j in range(dim):
            m = anchor[j] + mean_u[j]
            mean_u[j] = m
            var = m2[j] / used
            sd = math.sqrt(var)
            if sd <= SKIP_STD:
                skipped += 1
                m2[j] = 0.0
                continue
            m2[j] = sd
            mean_abs_sum += abs(m)
            var_sum += var

    result = {
        "n": used,
        "dim": dim,
        "mean_abs_sum": mean_abs_sum,
        "var_sum": var_sum,
        "skipped_dims": skipped,
        "dims_mean": mean_u,
        "dims_std": m2,
    }
    return result


def apply(shards, stats):
    """按 batch_stats 给出的 dims_mean/dims_std 归一化同一批片段。

    返回 {"norm_abs_max", "norm_abs_sum", "skipped_dims"}。
    归一化绝对值之和用 Kahan 补偿累加（行优先流式，工作区 O(dim)）。
    """
    with _LOCK:
        _STATS["calls"] += 1
        _STATS["alloc"] += 1  # 行重组路径无独立行数组；此处计 Framer 缓冲组

    if not isinstance(stats, dict):
        raise ValueError(40001)
    try:
        means = stats["dims_mean"]
        stds = stats["dims_std"]
    except (KeyError, TypeError):
        raise ValueError(40001)

    fr = _Framer(shards)
    dim = fr.dim
    stat_dim = stats.get("dim")
    if stat_dim is not None and stat_dim != dim:
        raise ValueError(40001)
    if len(means) != dim or len(stds) != dim:
        raise ValueError(40001)

    skipped = 0
    for j in range(dim):
        if stds[j] == 0.0:
            skipped += 1

    total = 0.0
    comp = 0.0
    peak = 0.0

    def consume(vals, row_no):
        nonlocal total, comp, peak
        for j in range(dim):
            sd = stds[j]
            if sd == 0.0:
                continue
            m = means[j]
            z = (vals[j] - m) / sd
            if z < 0.0:
                z = -z
            if z > peak:
                peak = z
            # Kahan 补偿求和
            y = z - comp
            t = total + y
            comp = (t - total) - y
            total = t

    fr.run(consume)

    return {
        "norm_abs_max": peak,
        "norm_abs_sum": total,
        "skipped_dims": skipped,
    }
