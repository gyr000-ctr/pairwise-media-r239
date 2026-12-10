
"""分片合并（现象：同一批取值按不同顺序合并，合计末位跟着变，分片越多差得越大）。

一个分片是一片字节：每 8 字节为本机小端双精度取值，分片长度可以是 0。
partial(shard) 交出这一片的句柄；merge(a, b) 把两个句柄合成一个；finalize(h) 交出
{"n", "total"}：取值总数与合计。同一批取值无论按什么顺序合并、合并成什么形状的树，
finalize 给出的 total 必须逐位相同，且必须等于这批取值精确和的正确舍入。
错误码（唯一编号）：40001 分片字节数不是 8 的倍数、40002 取值含 NaN 或无穷、
40003 单片取值个数超过 262144、40004 合计超出双精度上限、40006 合并后取值总数超过
1048576 —— 致命型，终止当前调用；40005 空分片 —— 跳过型：不贡献取值，句柄照常可用。
"""

_STATS = {"calls": 0, "alloc": 0}


def reset_stats():
    _STATS["calls"] = 0
    _STATS["alloc"] = 0


def stats():
    """返回本模块计数器：入口调用次数、合并工作区新增分配次数。"""
    return dict(_STATS)


def partial(shard):
    """shard: 一片字节（长度可以是 0）。返回句柄。"""
    raise NotImplementedError


def merge(a, b):
    """合并两个句柄，返回新句柄。"""
    raise NotImplementedError


def finalize(handle):
    """交出 {"n", "total"}。"""
    raise NotImplementedError
