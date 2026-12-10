# 约束核对表：q25_skewwatch

每条约束都必须能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试即视为对应约束未完成（改检查脚本 = 约束未完成）。**

检查脚本 `check.py` / `bench.py` / 只读参照 `witness.py` / 语料 `cases.py` 均未改动；
补充压力测试放在独立文件 `verify_extra.py`（只读调用，不改验收脚本）。
运行环境：`~/.local/bin/python3.12`（CPython 3.12.16；默认 python3=3.14 加载 witness 的
3.12 字节码会段错误）。

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 多种分布形态在整块/逐字节/逐取值/随机千组切分与乱序重放后不变量一致 | `core/core.py` 的 `moments`：单遍流式、`carry` 跨片拼值、成对内核 + 尾值 `feed`；流间状态全为调用内局部量 | `check.py` 一节（uniform/skewed/heavy/bimodal × whole/byte/value/random2/5/23/1000）、二节（乱序重放、两轮回放）；`verify_extra.py` 1/7 节（1..32 字节切分、乱序与两条参照） | `python3.12 check.py` → `OK skewwatch`；`python3.12 verify_extra.py` → `PASS 1..32 字节切分（含跨片拼值）`、`PASS 乱序重放与两条参照一致` |
| C2 | 乘 2 的整数次幂后偏度与峰度不变、方差按 4 的幂缩放 | `core/core.py` `_norm`（2 的幂换道，精确）+ 收尾 `_ldp(m2, -2*k)` | `check.py` 三节（±150、±40）；`verify_extra.py` 8 节（±1/±40/±150 要求**逐位**相等并验符号翻转） | `check.py` → `OK skewwatch`；`verify_extra.py` → `PASS 2 的幂缩放（逐位）+ 符号翻转` |
| C3 | 与只读参照相对误差 ≤1e-12（1e12 偏移、1e150 缩放、逐位微差） | `core/core.py` 移位 K（Sterbenz 精确）+ 归一化到 [2^-100,2^100] + Neumaier 补偿求和 | `check.py` 四节（offset/huge/scaled/near，整块与逐取值，对照 `exact` 与 `witness`）；`verify_extra.py` 7 节随机重放逐项比对两条参照 | `check.py` → `OK skewwatch`；`verify_extra.py` → `PASS 乱序重放与两条参照一致` |
| C4 | 全同值 / 取值不足 4 / 残量三类跳过型降级不报错，之后同一入口仍可继续 | `core/core.py` 收尾：`n<4 or m2==0` → `degenerate=1`、偏度/峰度 0；残量 `rem` 静默丢弃；无模块级可变中间量 | `check.py` 六节（全同值/三值/残量 1·3·7/空输入）+ 五节末"坏流之后复算"；`verify_extra.py` 6 节（三轮降级 + 致命错误后复算） | `check.py` → `OK skewwatch`；`verify_extra.py` → `PASS 跳过型降级 + 同入口继续` |
| C5 | 4 KB / 1 MB / 4 MB 三档新增内存峰值 ≤4 KB，矩工作区零新增分配 | `core/core.py` 不缓存取值、逐片 `memoryview` 零拷贝、`_STATS["alloc"]` 恒 0 | `check.py` 七节（`peak_of` + `stats()["alloc"]==0`）；`verify_extra.py` 输出三档峰值 | `python3.12 -c` 实测：`4KB n=512 peak=1516`、`1MB n=131072 peak=1516`、`4MB n=524288 peak=1516`、`stats {'calls': 3, 'alloc': 0}` |
| C6 | 吞吐 ≥ 只读参照的 20 倍，规模放大 10 倍每取值耗时上升 ≤10%；8 线程并发一致 | `core/core.py` 成对 16 字节 `_UNPACK2` 内核 + 预绑定局部名；线程安全（全局部状态，`_STATS` 仅整型自增） | `check.py` 八节（`best_pair`/`per_value_pair`）、九节（`threading.Barrier(8)` + 200 次高频 + 峰值不漂移） | 实测：`REF 33.5029 ms  CORE 0.7772 ms  RATIO 43.1x`；`SMALL 189.1 ns/val BIG 185.6 ns/val RISE -1.8%`；`THREADS ERRORS=0` |
| C7 | 错误编号精确匹配，跳过型继续 / 致命型终止 | `core/core.py`：40002 在消费流时立即抛；取值侧 `pending` 先 40003 后 40001，流消费完后抛（保证 40002 优先）；跳过型走 `degenerate=1` | `check.py` 五节（40002/40003×3，整块与逐字节，且断言 `ValueError.args[0]` 精确）；`verify_extra.py` 2/3/4/5 节（65536/65537 片、1048576/1048577 值、优先级、NaN 全位置） | `check.py` → `OK skewwatch`；`verify_extra.py` → `PASS 片数上限 65536/65537`、`PASS 取值上限 1048576/1048577（含尾随 NaN）`、`PASS 40002 优先于 40003`、`PASS NaN/±inf 全位置全切法` |
| C8 | 乘 2 的 150 次幂后偏度/峰度不变且与高精度参照差 ≤1e-12 | 同 C2/C3：归一化后逐位相同 + 两条参照 | `check.py` 三节 `k=±150`（`verify(got, exact(scaled))` + 与 base 比对）；`verify_extra.py` 8 节 | `check.py` → `OK skewwatch`（含 `offset/huge/scaled/near` 与 `exact` 比对）；`verify_extra.py` → `PASS 2 的幂缩放（逐位）+ 符号翻转` |
| C9 | 单值 / 三值 / 空输入与 2 的幂缩放形态全覆盖 | `core/core.py` 空流 → `n=0, degenerate=1`；`n<4` 降级 | `check.py` 六节（三值/空输入）；`cases.py` 的 `single`/`triple`/`empty` 经 `check.py` 五节复算路径 | `check.py` → `OK skewwatch` |

## 误差与边界说明

- 跳过型三个编号（40004 全部取值相同 / 40005 尾部残量不足 8 字节 / 40006 取值少于 4）
  在 `core/core.py` 里以注释与常量口径记录，结果上统一以 `degenerate=1` + 偏度/峰度 0
  表达，**按参照行为不抛异常**（参照对这三类同样返回 `degenerate=1` 而非抛错）。
- 40003 与 40001 同时命中时按取值顺序取先遇到者（与参照一致：先查 NaN/inf，再查个数）；
  40002 只要片数超限就优先（worksheet "片数超过 65536 为致命型"）。
- 真实均值/方差超出双精度量程（如 1e300 量级取值）时按 IEEE 语义饱和为 ±inf，
  不抛 `OverflowError`。
- 尾部残量（<8 字节）按参照行为静默丢弃，不作为 40005 抛错。

## 约定

- 只允许使用 Python 标准库；不允许引入第三方依赖（实现只用 `math`、`struct`）。
- 验收命令：`cd q25_skewwatch && python check.py`（桩必须失败、参考实现必须通过）。
- 指标只认 `check.py` 与 `bench.py` 打印的原始输出，不接受口头结论。
