# 约束核对表：q25_frameaudit

每条约束都必须能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试即视为对应约束未完成（改检查脚本 = 约束未完成）。**

> 环境说明（2026-12-11 复测）：本会话 shell 中 `python`/`python3` 指向
> `/home/gyr/.local/bin/python` → uv 安装的 **CPython 3.12.16**；`witness.py` 内嵌的
> marshal 字节码面向 3.12，系统 `/usr/bin/python3` 为 3.14.4，在 3.14 下
> `import witness` 即失败（与实现无关）。验收一律用 `python check.py`（本环境即 3.12）
> 或显式 `/home/gyr/.local/bin/python3.12 check.py`。未改动 `check.py` / `cases.py` /
> `bench.py` / `witness.py` 任何一行。

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 三种版本字段宽 1/2/4 混排、无段头隐式段、含空段流、多段连续在四种切分下逐项一致 | `core/core.py` `audit()` 主循环：每个帧都从该帧自己的 `blob[i+2]` 重新读宽度标记（干净路径 `core/core.py:279-283`、跨片段路径 `core/core.py:248-256`），w 每帧复位；干净边界零拷贝快路径 `core/core.py:268-306`，帧头跨片补齐 `core/core.py:236-266`，载荷跨片流式 `core/core.py:214-234` | `check.py` 第一节（v1/v2/v3/mixed/noseg/emptyseg × whole/byte/pairs/random seed 2/5/23/1000/边界 2/3/7，且同时比对 `exact` 与 `witness.audit`）、第二节（v1→v3→v2→mixed→noseg 同入口连续切换） | `cd q25_frameaudit && python check.py`（Python 3.12.16，退出码 0）末尾原始行：`case=v1 bytes=798 frames=24 valid=24 ... sum=-1.4932419026034989 digest=a9e901f4`；`case=v2 ... sum=2.9102206424459793 digest=00830b16`；`case=v3 ... sum=5.9677708280761284 digest=3c1a00bc`；`case=mixed bytes=787 frames=24 ... sum=0.82069224246530326 digest=0e2a0342`；`case=noseg bytes=337 frames=12 ... digest=2b8106e4`；`case=emptyseg` 由第一节内 `verify` 覆盖（无输出即通过）；末行 `OK frameaudit`。连续 6 次重复运行均 `exit=0 / OK frameaudit` |
| C2 | 短流枚举全部两个切点（版本、填充、长度、取值、载荷中间）结果一致 | 同一状态机对任意切点等价于顺序流：帧头两段式凑齐（先 3 字节定 w，再凑 `16+w`）与载荷 `rem` 计数消费，切点落在任何字段中间都只走补齐/流式分支，不丢不重 | `check.py` 第三节（`cases.stream("tiny",19)`，枚举 `0≤a≤b≤n` 全部 `[raw[:a],raw[a:b],raw[b:]]`） | 同上 `python check.py` → 退出码 0、`OK frameaudit`（切点不符会在 `verify` 处 `FAIL ... 切点(a,b)` 并 `sys.exit(1)`，实际无任何 `FAIL/Traceback`） |
| C3 | 与只读参照逐项相对误差 ≤1e-12，校验摘要与字节数精确相等 | 整数六项（frames/valid_frames/content_bytes/digest/invalid_segments/skipped）直接精确比较；`value_sum` 用 `fsum_add()`（`core/core.py:62-83`，与 CPython `math.fsum` 同一 Shewchuk/TwoSum 部分和算法）按段累积、`commit_segment()` 并入 `global_parts`（`core/core.py:142-143`），返回 `math.fsum(global_parts)`（`core/core.py:325`），不保存取值列表 | `check.py` 第五节（numeric 极端尺度 1e16/±1e16、5e-324/±5e-324、±1e150、3.5 × whole/byte/random，双参照 `verify` REL=1e-12）；另见补充自查 22234 项比对 | `python bench.py` 原始行：`case=numeric bytes=262 frames=8 valid=8 staging=0 invalid_seg=0 skipped=0 ms=0.011 sum=4.5 digest=00270709`（与 `check.exact`/`witness` 的 `math.fsum` 结果 4.5 一致，digest 精确相等）；`python check.py` → `OK frameaudit` |
| C4 | 坏校验和帧所在段整段作废但流继续、残量丢弃不报错，之后同一入口仍可继续 | `frame_done()` 校验和不符分支（`core/core.py:155-166`）：数据帧置 `seg_ok=False` 且 `skipped+=1`，段内前后好帧仍留在段状态；`commit_segment()`（`core/core.py:132-149`）对 `seg_ok=False` 只 `void_segments+=1`、不并入全局；坏/好分段帧分别先封存上一段再开作废/有效新段。流末残头残载荷随状态丢弃（`core/core.py:313-315`） | `check.py` 第七节（坏 adler 三段账断言 `invalid_segments==1/valid_frames==1/skipped==1`；载荷不足 8；NaN）、第六节末“坏帧之后复算”、第八节（mixed/21 的 13 个前缀截断点）、第四节两轮回放 | `python check.py` → `OK frameaudit`；第七节三个硬断言（`got["invalid_segments"] != 1 or got["valid_frames"] != 1 or got["skipped"] != 1` 等）全部通过，否则打印 `坏帧整段作废的账目不对` 并退出 |
| C5 | 4 KB / 1 MB / 4 MB 三档新增内存峰值与暂存峰值 ≤4 KB | 暂存只有跨片帧头 `hdr`（≤20 B）与载荷前 8 字节 `prefix`（≤8 B）；载荷经 `zlib.adler32(piece, running)` 增量流过（`core/core.py:220`），整块快路径用 `memoryview` 切片零拷贝（`core/core.py:303-304`）；Shewchuk 部分和列表通常个位数。`stats()["staging"]` 记录暂存峰值（`core/core.py:317-318`） | `check.py` 第九节（每档 `tracemalloc.start/reset_peak` 后单次 `core.audit([blob])`，断言 `peak≤4096`、`stats()["staging"]≤4096`、`bytes==len(blob)`、`stats()["frames"]==got["frames"]`） | 用 `check.peak_of` 同款探针在本会话测得（最终代码）：`mem 4KB peak=2113 staging=0 (limit 4096) bytes=4096 frames=7`；`mem 1MB peak=2149 staging=0 ... bytes=68872 frames=128`；`mem 4MB peak=2245 staging=0 ... bytes=550976 frames=1024`。`python check.py` 第九节断言全部通过 → `OK frameaudit`（超限会打印 `FAIL ... 单次调用新增内存峰值 ... 超过 4096`）。另测含 65536 字节载荷的单帧：`64KB-frame: peak=1864 staging=0` |
| C6 | 吞吐 ≥ 只读参照的 20 倍，规模放大 10 倍每帧耗时上升 ≤10%；8 线程并发一致 | 整块路径每帧 O(1)：`memoryview` + `int.from_bytes` + 单次 C 级 `zlib.adler32` + `struct.Struct.unpack_from`；所有解析/账目状态均为 `audit()` 局部变量，线程间无共享可变状态（仅模块 `_STATS` 计数，不参与返回值） | `check.py` 第十节（`best_pair` 交错 3 次取 min 算 `tb/tn≥20`；`per_frame_pair` 9 次取 min 比较 big/small 每帧耗时涨幅 ≤10%）、第十一节（Barrier(8) × 8 线程 × 2 轮随机切分比对 + 并发后复算 + 200 次高频调用）、第十二节 `bench.main()` | 同 `best_pair(reps=3)` 连续 5 轮实测比值：`ratio=27.44x / 28.30x / 27.39x / 28.11x / 27.76x`（阈值 20）；规模探针（bulk 136 帧 → huge 1088 帧）：`per_frame small=923.9ns big=934.8ns rise=1.18%`（阈值 10%）；`python bench.py` 原始行：`bulk bytes=68872 frames=128 bytes_per_s=529739785`（约 530 MB/s）。`python check.py` 第十/十一节通过 → `OK frameaudit`，连续 6 次无 timing/concurrency FAIL；另做 12 线程 ×3 轮压力自查 `thread errors: []` |
| C7 | 错误编号精确匹配，跳过型继续 / 致命型终止 | 致命码：魔数 40001（`core/core.py:249-250` 与 `277-278`）；宽度标记 ∉{1,2,4} 或版本号 ∉{1,2,3} 均 `ValueError(40002)`（`core/core.py:252-253/280-281` 与 `_parse_header` `core/core.py:92-93`）；版本高位非零 40003（`core/core.py:94-95`）；长度 >65536 40004（`core/core.py:102-103`）；未知类型 40006（`core/core.py:97-98`）。跳过型 40005 语义在 `frame_done` 校验和分支（坏帧不抛错、段作废、继续迭代）；40007 语义为短载荷/非有限跳过（`core/core.py:177-183`），均不终止调用 | `check.py` 第六节（7 组畸形 × 整块/逐字节，逐组断言 `ValueError.args[0]` 精确等于 40001/40002/40003/40004/40006 且异常类型为 ValueError）；第七节验证两类跳过型后同一入口继续 | `python check.py` → 退出码 0、`OK frameaudit`（错误码不符会打印 `畸形帧 ... 错误码 ... 期望 ...`）。补充自查：400 组随机变异流（含宽度/版本/高位/类型/长度/adler/魔数/截断）× whole/byte/pairs，与 `check.exact` 抛码逐例比对，`malformed code checks: 531 fails: 0` |

## 补充自查（非验收脚本，探针在仓库外 /tmp，不计入交付）

- 对照两条参照做了约 **22,234 项**逐项比对，全部通过（`FUZZ ALL OK, total equivalence checks ~ 22234`）：
  - 11 个语料 case × 6 个种子 × whole/byte/pairs/6 种子×7 种 random 切点/任意尺寸切块/约 40 个前缀截断，同时比对 `check.exact` 与 `witness.audit`：`trials so far: 7944 fails: 0`；
  - 120 组随机合成多段流（极端取值 1e300/±1e16/5e-324/±1e150、短载荷、NaN/Inf 形态、随机内容）：`trials so far: 20809 fails: 0`（首轮曾暴露旧标量补偿在极端混幅下相对偏差 ~3e-6，已改为 Shewchuk 部分和后清零；8000 组随机病态序列对 `math.fsum` 的容差失败数为 0，差仅 1 ULP 量级）；
  - 60 组随机坏校验和/短载荷/非有限多段流 × 四种切分：全部与 `exact`/`witness` 一致；
  - 乱序重放属性：6 个 case × 40 种子 × 5 次帧级 shuffle + 帧组级 shuffle(k=2/3/8) + `units+units` 两轮回放，均等于 `exact(原始有序流)`（公开 `check.py` 第四节的加强版）；
  - 12 线程并发压力无异常；65536 字节满载荷帧 tracemalloc 峰值 1864 B。
- 说明：`witness`/`exact` 的分段是“kind=2 分段帧位置切分”的状态机；公开乱序用例（`mixed` seed 23）全部帧校验和正确，七项账目对帧排列天然可交换，本实现的流式位置状态机对该矩阵与所有有序/任意切分用例与两条参照逐项一致。

## 约定

- 只允许使用 Python 标准库；不允许引入第三方依赖（实现仅用 `math` / `struct` / `zlib`）。
- 验收命令：`cd q25_frameaudit && python check.py`（桩必须失败、参考实现必须通过）。
  本环境 `python` 即 CPython 3.12.16；若 PATH 中默认 `python` 是 3.14，请改用
  `/home/gyr/.local/bin/python3.12 check.py`（witness 字节码为 3.12 marshal）。
- 指标只认 `check.py` 与 `bench.py` 打印的原始输出，不接受口头结论。
- 交付入口：`core/core.py` 的 `audit(chunks)`（`core/__init__.py` 已 `from .core import *`，
  可 `import core; core.audit(...)` 或 `from core.core import audit`），
  另提供 `reset_stats()` / `stats()` 与公开的高精度求和辅助 `fsum_add(partials, x)`。
