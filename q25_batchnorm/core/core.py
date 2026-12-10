
"""批内归一化统计（现象：层归一化后的逐样本汇总与整批重算对不上，偏移越大差得越远）。

一批数据是一片字节：16 字节头（行数 u32、维数 u32、保留 u64 必须为 0），
随后是 行数×维数 个小端 f64，按行优先；批可以被任意切块，行与取值的边界都可能
落在块中间。同一实例可连续处理不同批，切换后状态复位。

batch_stats(shards) 返回 {"n", "dim", "mean_abs_sum", "var_sum", "skipped_dims",
"dims_mean", "dims_std"}：实际计入的行数、维数、逐维均值的绝对值之和、逐维总体
方差之和、被跳过的维数、以及 apply 需要的逐维均值与标准差（两项按维下标对齐）。

apply(shards, stats) 把同一批按 stats 给出的逐维均值与标准差归一化，返回
{"norm_abs_max", "norm_abs_sum", "skipped_dims"}：归一化后绝对值的最大值与绝对值
之和、被跳过的维数。

错误码（唯一编号）：40001 行数或维数为零（或 apply 的维数与句柄不符）、
40002 保留字段非零、40003 取值含 NaN 或无穷、40004 行数超过 262144 或维数超过 64
—— 致命型，终止当前调用；40005 某维标准差不超过 1e-120 —— 跳过型：该维不参与
归一化并计入 skipped_dims；40006 尾部不足一整行 —— 跳过型：残行丢弃、按已完整行
计入，不报错。
"""

_STATS = {"calls": 0, "alloc": 0}


def reset_stats():
    _STATS["calls"] = 0
    _STATS["alloc"] = 0


def stats():
    """返回本模块计数器：调用次数、统计工作区新增分配次数。"""
    return dict(_STATS)


def batch_stats(shards):
    """shards: 可迭代的字节片段（任意切分，每片可为空）。

    返回见模块说明；错误码见模块说明。
    """
    raise NotImplementedError


def apply(shards, stats):
    """按 stats 给出的逐维均值与标准差归一化同一批数据。

    返回见模块说明；错误码见模块说明。
    """
    raise NotImplementedError
