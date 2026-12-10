# 约束核对表：q25_shardmerge2

每条约束都能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试即视为对应约束未完成（本次未修改 `check.py` / `cases.py` /
`witness.py` / `bench.py` 中任何一个，`git status` 可核）。**

## 实现原理（一句话）

每个有限 binary64 都精确等于 `K * 2**-1074`（`2**-1074` 即最小次正规 5e-324）。
`core/core.py` 用零拷贝 `memoryview.cast("Q")` 读原始位模式，把每个取值翻译成整数
`K` 并累加；句柄是不可变元组 `(n, T)`；`merge` 只做整数加法（天然满足结合/交换律，
与顺序、树形、切分粒度无关）；`finalize` 只做一次 `T / 2**1074` 的正确舍入
（CPython 整数真除法按 round-to-nearest-even），与只读参照“逐值 `Fraction` 精确求和
后 `float()`”是同一个有理数，故逐位相同。全程无浮点累加、无排序、无 Fraction 列表、
无 O(n) 工作缓冲。

## 环境与复现命令

```bash
# 验收解释器必须是 PATH 上的 uv CPython 3.12.16（witness 的 marshal 是 3.12 字节码）
$ which python && python --version
/home/gyr/.local/bin/python
Python 3.12.16

cd /home/gyr/feedback/uid79579/q25_shardmerge2
python check.py            # 官方验收：功能+精度+资源+边界+性能+稳定性（含 bench.main()）
python bench.py            # 只看指标
python extra_verify.py     # 本次新增的独立加严验证（5637 条断言，含随机/对拍/峰值/并发/性能）
```

`python check.py` 连续 4 次（含从 `/tmp` 以绝对路径调用 1 次）均 `exit=0`、末行
`OK shardmerge2`。

## 逐条核对

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 同一批取值在左折/右折/乱序/蝴蝶/随机配对树下合计逐位相同 | `core/core.py:68-116`（`partial` 位模式→整数 K 累加 T，网格常量 `_GRID_DEN=1<<1074` 见 `:36`，解码 `:91-114`）；`core/core.py:119-130`（`merge` 仅 `(n, T)` 整数相加）；`core/core.py:133-155`（`finalize` 唯一舍入）。句柄为不可变 `(n,T)`，合并无顺序相关状态 | `check.py:148-161`（6 语料 × 左折 + `cases.orders` 四种顺序 + 6 次随机配对树，并与 `witness` 对拍）；树构造 `check.py:108-121`；八线程树与 100 次反序高频 `check.py:268-301`；`extra_verify.py` 第 [1] 节（8 类语料 × 种子 0..13 × 6 种顺序 × 8 棵随机树）与第 [3] 节（60 组极端语料 × 4 种形态，断言四种形态 `bits(total)` 集合大小为 1） | `$ python check.py` → 末行 `OK shardmerge2`（任一顺序/树不一致会在 `verify`/`fail` 处 `exit 1`）。`$ python extra_verify.py` → `EXTRA VERIFY OK: 5637 assertions all passed`，日志中无任何 `!! FAIL` |
| C2 | 每片 1 / 8 / 1024 个与整片四种粒度下取值数与合计一致 | 同 C1：重切只改变分片边界，`T=ΣK_i` 只依赖取值多重集；`merge` 整数加法与分片大小无关（`core/core.py:130`） | `check.py:164-177`（`per in (0, 8, 1024, 10**9)`，`per=0` 即每片 1 个；后续粒度要求 `got["total"] != base["total"]` 即判失败的**逐位**相等，n 同样逐位比）；切分器 `cases.py:73-78`；`extra_verify.py` 第 [2] 节（种子 0..4 × 1/8/1024/整片 + 每片 1..4096 随机切分 + 随机顺序/随机树） | `check.py` 全程通过（粒度逐位断言失败会打印 `FAIL 每片 %d 个取值时合计 ... 不同位`）；`extra_verify.py` 第 [2] 节无 FAIL，最终 `EXTRA VERIFY OK: 5637 assertions all passed` |
| C3 | 合计等于精确和的正确舍入，与只读参照差 ≤1e-12（1e16 抵消、1e±150、次正规） | 精确对齐：`core/core.py:30-37`（所有 binary64 是 `2**-1074` 整数倍）；解码 `:95-114`：`exp==0` 次正规/零 `K=frac`；正规 `K=(2**52|frac)<<(exp-1)`；符号位取负。收尾 `:147` `total_int / _GRID_DEN` 即对精确有理数 `T/2**1074` 做一次正确舍入，与 `check.py:79-92 exact_total` 的 `float(sum(Fraction(x)))` 同值同舍入 | `check.py:179-189`（cancel/scale/subnormal 种子 9 要求 `got["total"] != exp["total"]` 即**逐位**相同；scale 种子 21 整片 1e±150）；容差闸 `check.py:124-134`（`REL=1e-12`）；`extra_verify.py` [1]/[3] 对独立 Fraction 参照逐位比、[4] 与 `witness.finalize(witness.merge_all(parts))` 直接逐位对拍 31 组（含公开 6 语料 + 25 组随机） | `$ python bench.py` 原始行：`case=cancel ... n=6 total=1`；`case=scale ... n=7 total=9.9999999999999998e+149`；`case=subnormal ... n=6 total=7.9050503334599447e-323`。`check.py` 第三节逐位断言全部通过；`extra_verify.py` [4] 无 `witness ... mismatch`，总计 5637 断言通过。误差上界为 0.5 ulp（~1e-16 相对量级），远严于 1e-12 |
| C4 | 空分片跳过、合计超上限与四类结构性畸形各返回唯一编号，之后仍可继续 | 40001 长度非 8 倍数 `core/core.py:74-79`；40003 单片 `n>262144` `:80-82`；40002 指数全 1（NaN/±Inf，含 sNaN）`:100-103`；40006 合并后 `n>1048576`（严格大于，与 witness `merge` 字节码判定一致）`:126-129`；40004 正确舍入溢出（捕获真除法 `OverflowError`）`:146-149`；空片为跳过型，` :84-86` 返回 `(0,0)`，编号常量 `ERR_EMPTY_SHARD=40005`（`:52`）仅作契约编号、不抛错。除 `_STATS` 计数外无模块可变状态，致命抛出不污染后续调用 | `check.py:192-209`（7/9 字节→40001；nan/inf→40002；`8*(262144+1)` 零片→40003；坏片后 `build(good)` 复算）；`check.py:211-224`（`partial(b"")`、`merge(blank,blank)`→`{n:0,total:0.0}`、空片混入 `with_blank`、双 `1.7e308`→40004）；`extra_verify.py` [5]：长度 1..100 八档、6 种特殊位模式（±qNaN/sNaN/±Inf）及混排、262144 恰好接受/262145 报码、1048576 恰好允许/1048577 与五满片左折链→40006、±溢出与 `max+1`/`max+1e290`/`max+max` 边界、空片高频 50 次、错误后复算；[7] 八线程并发错误路径 | `check.py` 第四/五节通过（错误码断言要求 `ValueError` 且 `e.args[0]==code`，见 `check.py:204-208,222-224`）；`extra_verify.py` [5]/[7] 全部 `check` 通过，终行 `EXTRA VERIFY OK: 5637 assertions all passed` |
| C5 | 4 KB / 1 MB / 4 MB 三档单次合并与整批合并新增峰值 ≤4 KB；合并工作区分配计数为 0 | 零拷贝视图 `core/core.py:89`（`memoryview(shard).cast("Q")`，不复制字节、不展开 list/Fraction）；句柄仅元组与大整数；`_STATS["alloc"]` 全实现从不自增（计数器定义 `:13-14`，`reset_stats/stats` `:57-65`） | `check.py:226-247`：每档分别 `peak_of(core.partial(left_blob))`、`peak_of(core.merge(left,right))`、`peak_of(core.finalize(core.merge(left,right)))`，阈值 `MEM_MAX=4096`（`check.py:17`）；随后 `stats()["alloc"] != 0` 即 `fail`；`extra_verify.py` [6] 追加 2MB 全随机有限位模式（K 达 ~2098 位）与宽指数片两档 | `check.py` 第六节通过（否则打印 `FAIL 4MB 单次分片新增内存峰值 ...` 或 `FAIL 合并工作区被新增分配了 N 次`）。`extra_verify.py` [6] 原始峰值表（字节，tracemalloc peak）：`4KB partial=1116 merge=232 finalize=788`；`1MB 1152/236/796`；`4MB-gauss-half 1152/232/788`；`2MB-wideK-bounded 1176/248/808`；`2MB-random-finite 1556/376/1470`（该行 finalize 按契约抛 `ValueError:40004`，峰值仍含溢出除法路径）——全部 ≤4096；`stats alloc=0` 断言通过 |
| C6 | 吞吐 ≥ 只读参照 20 倍；规模放大 10 倍每取值耗时涨幅 ≤10%；8 线程并发逐位一致 | 热循环 `core/core.py:93-115` 为纯整数位解码与累加（实测 ~140 ns/取值），无排序/Fraction/列表拼接；线程安全：函数无共享可变状态，句柄不可变，`_STATS` 仅在入口做字典计数（GIL 下安全），并发测试不调用 reset | 性能闸 `check.py:249-266`（`best_pair` 3 轮交错取 min，`ACCEL=20.0`；`per_value_pair` 9 轮交错取 min，`DROP=0.10`，small=4096 值、big×10=40960 值）；并发闸 `check.py:268-294`（8 线程 Barrier，4 语料 × 各 2 轮随机树，`verify` 逐位/容差比对，收集 errors 后 `fail`）；`bench.py:8-34`；`extra_verify.py` [7]（8 线程 × 6 语料 × 5 树 + 反序 + 并发错误路径）与 [9]（同口径加速比/涨幅探针） | `$ python bench.py` 原始行：`bulk shards=32 values=4096 values_per_s=7035455`（check 内嵌三次运行分别 `7419578`、`7162053`、`~7.0e6`；各 case 行均带 `alloc=0`）。`extra_verify.py` [9] 原始行：`bulk n=4096 witness_min=25.120 ms core_min=0.6061 ms ratio=41.4x (gate >=20)`；`scale: n=4096 140.4 ns/val -> n=40960 141.7 ns/val ; rise=0.95% (gate <=10%)`（另一次独立探针为 41.2x / 1.7%）。`python check.py` 第七、八节通过并打印 `OK shardmerge2`（不达标会输出 `FAIL 吞吐只有只读参照的 ... 倍` 或 `FAIL 规模放大 10 倍后 ...` 或 `FAIL 并发不一致: ...`） |
| C7 | 错误编号精确匹配；跳过型继续 / 致命型终止 | 所有错误路径均 `raise ValueError(唯一编号)`，编号集中为常量 `core/core.py:44-53`；致命型在对应入口（`partial`/`merge`/`finalize`）当场抛出，当前调用链终止；空片不抛错且句柄 `(0,0)` 可继续 `merge`/`finalize`；实现不缓存任何分片/句柄，错误后同一入口立即可用 | `check.py:200-208`（只接受 `ValueError` 且 `e.args[0]` 精确等于期望码）、`check.py:218-224`（40004）、`check.py:209` 与 `check.py:295-301`（坏调用/并发后复算与 100 次高频反序）；`extra_verify.py` [5] 全编号矩阵 + [7] 并发错误码 | 三次 `python check.py` 连跑 + 一次绝对路径运行均 `exit=0` / `OK shardmerge2`；`python extra_verify.py` → `EXIT 0`、`EXTRA VERIFY OK: 5637 assertions all passed`（含全部错误码精确匹配与“失败后复算”断言） |

## 受保护文件完整性

```bash
$ git -C /home/gyr/feedback/uid79579 status --short
 M q25_shardmerge2/core/core.py      # 唯一被修改的既有交付文件（桩 -> 实现）
 M q25_shardmerge2/CONSTRAINT_MAP.md # 本核对表（按任务要求填写）
?? q25_shardmerge2/extra_verify.py  # 新增的独立加严验证脚本（不参与验收闸门）
?? artifacts/                        # 工作区元数据（会话开始即存在，未改动）
```

`check.py`、`cases.py`、`witness.py`、`bench.py` 均未修改（不在改动列表中）。
`extra_verify.py` 仅 `import cases/core/witness` 做只读比对，可随时删除而不影响
`python check.py` 验收。

## 结论

C1–C7 全部满足：`python check.py` 在指定的 CPython 3.12.16 下连续通过；合计在所有
顺序/树形/粒度下逐位相同且等于精确和的正确舍入（并与只读 witness 逐位一致）；五类
致命错误返回 40001/40002/40003/40004/40006 唯一编号并终止，空片（40005 跳过型）
不贡献取值且句柄照常可用；单次新增峰值实测 ≤1556 B（限 4096 B）、`alloc=0`；
单核加速比实测约 41×（限 20×）、10× 规模每取值耗时涨幅 ≤1.7%（限 10%）；
8 线程并发逐位一致。
