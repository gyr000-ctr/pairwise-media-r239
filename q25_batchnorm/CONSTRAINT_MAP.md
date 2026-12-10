# 约束核对表：q25_batchnorm

每条约束都能追到代码位置、对应测试与一次运行输出；缺任一项即视为该约束未完成。
**改动检查脚本或测试即视为对应约束未完成（改检查脚本 = 约束未完成）。**

本次交付只实现 `core/core.py`（桩 `NotImplementedError` → 完整组件），并新增两个
**可选**验证脚本 `mem_probe.py`、`hardening_fuzz.py`；`check.py` / `cases.py` /
`bench.py` / `witness.py` / `core/__init__.py` 均未修改（`git diff --name-only`
对这五个文件为空）。

环境：Python 3.12.16（`python3`）、Linux x86_64、12 核。以下原始输出均来自
2026-12-11 的实际运行；验收命令 `cd q25_batchnorm && python check.py` 多次运行
均以退出码 0、末行 `OK batchnorm` 结束。

| # | 约束 | 代码位置 | 对应测试 | 运行输出（命令 + 原始行） |
|---|---|---|---|---|
| C1 | 多种批形态在整批/逐取值/逐行/随机千组切分与逐字节喂入下逐项一致 | `core/core.py:109-194`（`_Framer` 跨片段按整行重组，行/值边界任意跨片）、`core/core.py:197-264`（`batch_stats`）、`core/core.py:267-326`（`apply`） | `check.py:207-233`（uniform/wide/single/const/mixed × whole/value/row/random(k=2,5,23,1000) + byte(k=2,3,dim≤8) + 行边界 k=2,3,5；每项同时与 `check.exact_stats` Fraction 参照和 `witness.batch_stats` 比对，归一化与 `exact_norm`、`witness.apply` 比对）；附加 `hardening_fuzz.py` 公开语料 10 种子 ×10 形态 + 每个字节切点穷举 | `python check.py` → 末行 `OK batchnorm`，退出码 0（连续 5 次）。`python hardening_fuzz.py` → `public corpus fuzz done; max rel err: {'ms': '4.572e-15', 'vs': '3.383e-16', 'nm': '4.780e-16', 'ns': '8.651e-15'}`，全部 ≤1e-12 |
| C2 | 同一实例连续处理不同批，切换后状态复位，结果与单跑一致 | 每次调用新建 `_Pull`/`_Framer` 与局部 `array` 工作区：`core/core.py:201-211`、`core/core.py:277-294`；模块级唯一可变状态是计数器 `_STATS`（`core/core.py:47-48`，锁保护），不含任何批数据；`reset_stats()` 仅清计数器 `core/core.py:59-63` | `check.py:236-245`（uniform/scale/wide/const/single 五文档，三轮 whole→value→whole 交叉连续调用，每轮都与 `exact_stats` 比对）；`check.py:357-360`（同一 hot 批高频 100 次） | `python check.py` → `OK batchnorm`（第二节、第九节通过）。`python bench.py` 中同一批指标跨进程复跑稳定，如 `case=offset ... mean_abs=4000000000000000 var_sum=1.0290763378143308` 两次运行逐字一致 |
| C3 | 与只读参照相对误差 ≤1e-12（1e15 偏移、1e150 尺度、近抵消、次正规） | 锚点残差 + Welford：`core/core.py:209-221`（`u=x-a` 消除大常量偏移后在小量级残差上在线累计）、终值 `core/core.py:234-253`（`m=a+mean(u)`、`sd=sqrt(M2/n)`）；归一化 Kahan 求和 `core/core.py:302-319` | `check.py:248-253`（offset/scale/cancel/subnormal/const × whole/value/row，`both()` 对 Fraction oracle 与 witness 双比对）；`hardening_fuzz.py` 对抗段：1e12~1e17 偏移、1e150/1e140/1e120/1e-150 混合尺度、近抵消加噪、次正规阶梯、1e-120 阈值 ±1e-10 网格、40 组随机指数/形状 | `python check.py` → `OK batchnorm`；bench 原始行：`case=offset ... mean_abs=4000000000000000 var_sum=1.0290763378143308 norm_max=3.495590688463786`、`case=scale ... mean_abs=3.2381071907974124e+149 var_sum=4.1106512860459089e+300`。`hardening_fuzz.py` → `adversarial fuzz done; max rel err: {'ms': '2.173e-14', 'vs': '8.290e-16', 'nm': '4.780e-16', 'ns': '1.660e-14'}`；阈值两侧 skipped 计数全部与 oracle 相同 |
| C4 | 常量维与残行两类跳过型不报错且计数正确，之后同一入口仍可继续 | 维跳过：`core/core.py:247-250`（`sd <= 1e-120` → `skipped_dims+1`、`dims_std` 槽置 0、不进 `mean_abs_sum/var_sum`），apply 按 `std==0.0` 计跳过 `core/core.py:295-297`；残行丢弃：跨片残前缀 `rcarry` `core/core.py:150-172`，EOF 时未收满声明行则静默丢弃 `core/core.py:182-194`（残行内已完整的取值也不提交，与参照行粒度一致） | `check.py:281-292`：wide seed17 切到 `行首+7*8+3`，以 `exact_stats(raw[:cut])`（n=7）比对 `[raw[:cut]]` 与 `[raw[:cut], b""]`；const seed19 断言 `batch_stats` 与 `apply` 的 `skipped_dims == 2`；`check.py:277-278` 坏批后复算 good | `python check.py` → `OK batchnorm`（若 skipped≠2 或 n≠7 会在 `check.py:284/289/292` `FAIL` 退出）。bench 原始行：`case=single bytes=24 n=1 dim=1 skipped=1 ...`、`case=const bytes=1552 n=32 dim=6 skipped=2 alloc=4 ...`。fuzz：`error-code tests done; failures so far: 0`（含截断批 n=0/skipped=dim） |
| C5 | 4 KB / 1 MB / 4 MB 三档新增内存峰值 ≤4 KB，工作区跨调用复用 | 只缓存当前片段 `_Pull`（`core/core.py:72-106`，不 `join`/不复制整批）；状态为 `array('d')` 定长紧凑数组（64 维×8B=512B/个，`core/core.py:205-211`）；结果 `dims_mean/dims_std` 也用 `array('d')`（若用 Python float list，仅返回体峰值即 4208B 超阈，已实测排除）；行 tuple 为瞬时对象 | `check.py:294-304`（三档 blob 各跑 `peak_of(batch_stats)` 与 `peak_of(apply)`，`peak > 4096` 即 `FAIL`）；`mem_probe.py` 同法三档 + 真实 4MiB；`hardening_fuzz.py` 真实 4MiB(8191×64) 峰值 | `python check.py` → `OK batchnorm`（第六节通过即峰值全部 ≤4096，否则打印 `FAIL ... 单次调用新增内存峰值 ...` 并退出 1）。`python mem_probe.py` 原始行：`4KB blen=4096 n=7 skip=0 | stats peak=3851 OK | apply peak=1822 OK (limit 4096)`、`1MB ... stats peak=3140 OK | apply peak=1444 OK`、`4MB ... stats peak=3140 OK | apply peak=1444 OK`、`4MiB real blen=4193808 n=8191 | stats peak=3140 | apply peak=1444`、`MEM PROBE PASS`（check 进程内格式缓存预热后 4KB 档复测峰值 3462）。`hardening_fuzz.py`：`4MiB peak batch_stats=3276 apply=1604 (limit 4096)` |
| C6 | 吞吐 ≥ 只读参照的 20 倍，规模放大 10 倍每取值耗时上升 ≤10%；8 线程并发一致 | 热路径直接 `struct.unpack_from` 在原片偏移取景（`core/core.py:165-169`）、行格式按维缓存（`core/core.py:51-57`）、Welford 单趟 O(行数×维数)、无 Fraction/大整数/列表分配；并发无共享可变批状态（计数器有锁但不覆盖计算段） | `check.py:307-324`（`best_pair` 交错 3 次各取 min 比 `witness.batch_stats([bulk])`；`per_value_pair` 9 次交错，small=bulk seed21 64×64=4096 值，big=big seed22 1024×64=65536 值，断言 `t_big ≤ 1.10*t_small`）；`check.py:327-356`（Barrier(8) 八线程各 2 轮、value 切分、stats+apply 双比对） | `python check.py` → `OK batchnorm`（第七、八节闸门通过；不达标会打印 `FAIL 吞吐只有只读参照的 ... 倍` 或 `规模放大 10 倍后 ...` 并退出 1）。`python bench.py`：`bulk values=4096 values_per_s=9476151`、`done`。`python hardening_fuzz.py`（同 check 计时法 reps=5/9，并加压到 12 线程）：`PERF bulk: witness=22.307 ms core=0.443 ms ratio=50.3x`、`SCALE per-value: small=104.8 ns big=103.3 ns growth=-1.37%`、`concurrency 12 threads x5 rounds done in 0.04s; errs=0; total FAILS=0` |
| C7 | 错误编号精确匹配，跳过型继续 / 致命型终止 | 40001：头不足 16B/零行/零维 `core/core.py:123-127`、apply 句柄不符 `core/core.py:278,283,289-291`；40002：保留字段非零 `core/core.py:128-129`；40003：NaN/±Inf `core/core.py:139-147`；40004：超行数/维数上限 `core/core.py:130-131`、声明行后多余字节 `core/core.py:142-143,192-194`。校验顺序与 `witness._load`/`check.parse` 逐条一致（头长→零值→保留→上限→逐行取值→尾余）；致命错误直接抛出终止当前调用，无返回 | `check.py:256-278`：7 个坏批（40001×2、40002、40003×3、40004 维超限）各以 `[blob]` 与逐字节 `[blob[i:i+1]]` 两种喂法调用，断言 `ValueError.args[0]` 精确编号且不允许其他异常；随后 `check.py:277-278` 坏批后复算 good | `python check.py` → `OK batchnorm`（任何编号不符会 `FAIL 畸形批错误码 ...` 退出 1）。`python hardening_fuzz.py` 扩展为 11 个坏批 ×（整包/逐字节/random 切分）并追加 262145 行、整行后多 1 字节、空流、15 字节头等：`error-code tests done; failures so far: 0`，最终 `ALL HARDENING CHECKS PASSED`（退出码 0） |

## 复现命令

```bash
cd q25_batchnorm
python check.py            # 验收（功能+精度+资源+边界+性能+稳定性），期望末行 OK batchnorm、退出码 0
python bench.py            # 只看指标（吞吐、峰值相关 alloc 计数、各形态数值）
python mem_probe.py        # 可选：4KB/1MB/4MB + 真实 4MiB 的 tracemalloc 峰值表，期望 MEM PROBE PASS
python hardening_fuzz.py   # 可选：Fraction oracle 差分 + 穷举切点 + 病态数值 + 错误码 + 4MiB + 性能/并发加固
```

## 设计要点与约束的对应关系

- **任意切块 + 字节边界**：`_Pull` 只持有当前片段，`read_header` 跨片凑满 16 字节头；
  `_Framer._feed` 用 `< stride` 的 `rcarry` 跨片拼整行，行内用缓存的
  `struct.Struct("<%dd" % dim)` 在原片偏移上 `unpack_from`，不复制整批、不依赖
  片段可重复迭代（生成器亦可）。
- **残行语义与参照一致**：参照在 `at + dim*8 > len(buf)` 时直接 break，即不解析
  残行中的任何取值；本实现同样只提交字节数凑满整行的行，残行整体丢弃（40006，
  不报错）。
- **大偏移/近抵消精度**：直接对 `1e15` 量级 x 做均值中心化时，float64 在该量级
  ULP≈0.125，舍入后的均值会带来最高约 q²/4≈4e-3 的方差偏置；改为以首行取值为
  锚点做精确邻近减法（Sterbenz），在 O(1) 残差上 Welford，实测对 Fraction 高精度
  参照的最大相对误差 ≤2.2e-14（容差 1e-12）。
- **跳过判定**：`sd <= 1e-120` 与参照同一阈值、同一 `sqrt(float(var))` 口径；
  次正规列的方差在 float 下溢为 0，两侧一致跳过。
- **内存**：O(dim) 工作区（3 个 `array('d')` + 瞬时行 tuple），输入字节不复制；
  返回的 `dims_mean/dims_std` 为紧凑 `array('d')`，`apply` 按下标读取，与
  `check.py` 的字典/下标协议完全兼容。
- **无批间残留**：所有批状态为调用内局部对象；并发 12 线程结果与单线程一致。

## 约定

- 只允许使用 Python 标准库；不允许引入第三方依赖。（实现仅用 `math`/`struct`/
  `threading`/`array`；两个可选脚本也只用标准库。）
- 验收命令：`cd q25_batchnorm && python check.py`（桩必须失败、参考实现必须通过）。
  桩状态下运行确认为 `NotImplementedError`（`core/core.py` 原桩 `raise NotImplementedError`）。
- 指标只认 `check.py` 与 `bench.py` 打印的原始输出，不接受口头结论。
