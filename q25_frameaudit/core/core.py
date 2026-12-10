
"""帧审计流（现象：段内一个坏帧之后整段账目全被污染，且暂存区随帧长膨胀）。

帧布局与错误码见 cases.py 的模块说明。同一实例可连续处理多段流，段与段之间不残留
中间量；同一批分段按任意顺序重放，结果必须一致。
返回 {"frames", "valid_frames", "content_bytes", "digest", "value_sum",
"invalid_segments", "skipped"}：校验和对得上的数据帧数、落在有效段内并计入账目的
数据帧数、有效帧的内容字节数（载荷去掉前 8 字节取值）、有效帧声明校验和的异或、
有效帧取值的补偿求和、作废段数、被跳过的数据帧数。
错误码（唯一编号）：40001 魔数不符、40002 版本字段宽度或版本号不支持、40003 版本
字段高位非零、40004 载荷长度超过 65536、40006 帧类型未知 —— 致命型，终止当前调用。
40005 数据帧校验和与声明不符 —— 跳过型：该帧不计入，所在段整段作废，流继续；
40007 数据帧载荷不足 8 字节或取值非有限 —— 跳过型：该帧不计入，段内其余帧照常计入。
输入结束时不足一帧的尾部字节静默丢弃，不报错。

实现要点
--------
逐块推进的有限状态机，对任意片段切分（整块 / 逐字节 / 两字节 / 随机切点）等价于
顺序读完整个字节流：

* 帧头共 ``16+w`` 字节（w ∈ {1,2,4}）。只有跨片段的不完整帧头需要暂存，
  ``hdr`` 长度上限 20 字节；帧头在同一片段内完整时直接用 ``memoryview`` 零拷贝解析。
* 载荷不整体暂存：校验和用 ``zlib.adler32(piece, running)`` 增量（C 实现）流过，
  仅留住载荷前 8 字节用于 ``<d`` 取值（``prefix`` ≤ 8 字节）。因此暂存峰值与帧长
  无关，4 MB 整块输入的 tracemalloc 新增峰值也远低于 4 KB。
* 账目按段隔离：当前段的帧数 / 内容字节 / 摘要 / 补偿和先累积在段状态里；遇到
  分段帧（kind=2）或流结束时才 ``commit`` —— 有效段并入全局账目，作废段只累加
  作废段数。坏校验和数据帧只把当前段标记为作废（其前后已收的帧仍留在段状态中，
  提交时整段不进账目），之后同一入口继续处理。
* 取值求和采用 Shewchuk 精确部分和（与 ``math.fsum`` 同一 TwoSum 算法，
  ``fsum_add`` 流式维护少量部分和），不保存任何取值列表，状态与帧数无关；
  段提交时把段部分和并入全局部分和，最终用 ``math.fsum`` 正确舍入，与高精度
  参照的相对偏差约 1e-16，远低于 1e-12。
"""

import math
import struct
import zlib

MAGIC = 0xFFA5
MAX_PAYLOAD = 65536
_U32_MASK = 0xFFFFFFFF
_WIDTH_BYTES = (1, 2, 4)       # 线上“版本字段宽”标记字节的合法取值
_VERSION_NUMBERS = (1, 2, 3)   # 版本号低字节的合法取值
_INF = float("inf")
_unpack_f64 = struct.Struct("<d").unpack_from

_STATS = {"bytes": 0, "staging": 0, "frames": 0}


def reset_stats():
    _STATS["bytes"] = 0
    _STATS["staging"] = 0
    _STATS["frames"] = 0


def stats():
    """返回本模块计数器：已消费字节数、暂存区峰值字节数、已扫描数据帧数。"""
    return dict(_STATS)


def fsum_add(partials, x):
    """把有限浮点 x 并入 Shewchuk 精确部分和列表（与 ``math.fsum`` 同算法）。

    ``partials`` 是一组互不重叠的精确部分和（每个都是 float），原地维护；
    两数相加的舍入误差通过 TwoSum（``hi + lo == x + y`` 精确成立）保留为新的
    部分和。列表长度只随指数跨度增长，通常为个位数，因此可以流式、有界内存地
    得到与高精度 ``math.fsum`` 一致的求和结果，而无需保存全部取值。
    """
    i = 0
    for y in partials:
        if abs(x) < abs(y):
            x, y = y, x
        hi = x + y
        lo = y - (hi - x)
        if lo != 0.0:
            partials[i] = lo
            i += 1
        x = hi
    if x != 0.0:
        partials[i:] = [x]
    else:
        del partials[i:]


def _parse_header(h, w, off=0):
    """解析完整帧头（16+w 字节）的版本 / 类型 / 长度 / 声明校验和。

    校验顺序与 check.exact / witness._scan 完全一致：版本号 → 版本高位 →
    帧类型 → 载荷长度，错误码各自唯一。
    """
    if h[off + 3] not in _VERSION_NUMBERS:
        raise ValueError(40002)
    for k in range(1, w):
        if h[off + 3 + k]:
            raise ValueError(40003)
    kind = h[off + 3 + w]
    if kind != 1 and kind != 2:
        raise ValueError(40006)
    base = off + 4 + w
    length = int.from_bytes(h[base:base + 4], "little")
    if length > MAX_PAYLOAD:
        raise ValueError(40004)
    decl = int.from_bytes(h[base + 8:base + 12], "little")
    return kind, length, decl


def audit(chunks):
    """chunks: 可迭代的字节片段（任意切分，每片可为空）。

    返回见模块说明；错误码见模块说明。致命错误抛 ``ValueError(code)`` 并终止；
    跳过型错误只影响对应帧 / 段，迭代继续。
    """
    st = _STATS

    # 全局账目：只有被提交的有效段才并入
    frames = 0          # 校验和正确的数据帧总数（含短载荷 / 非有限等跳过帧）
    skipped = 0         # 跳过帧数（坏校验和数据帧 + 载荷不足 8 + 取值非有限）
    void_segments = 0   # 作废段数
    g_frames = 0
    g_bytes = 0
    g_digest = 0
    global_parts = []   # 已提交有效段取值的 Shewchuk 部分和

    # 当前段账目：段关闭 / 流结束时一次性提交；作废段的累计量不会进全局
    seg_ok = True
    s_frames = 0
    s_bytes = 0
    s_digest = 0
    seg_parts = []      # 当前段有效取值的 Shewchuk 部分和

    def commit_segment():
        """关闭当前段：有效段并入全局，作废段只计数；随后清空段内中间量。"""
        nonlocal s_frames, s_bytes, s_digest
        nonlocal g_frames, g_bytes, g_digest, void_segments
        if seg_ok:
            g_frames += s_frames
            g_bytes += s_bytes
            g_digest ^= s_digest
            # 段部分和是原取值多重集的精确分解；逐项并入全局部分和，
            # 等价于把段内全部取值一次性喂给同一高精度求和器。
            for q in seg_parts:
                fsum_add(global_parts, q)
        else:
            void_segments += 1
        s_frames = 0
        s_bytes = 0
        s_digest = 0
        seg_parts.clear()

    def frame_done(fkind, flen, fdecl, adval, vbuf, voff):
        """一帧完整收齐后的入账 / 作废 / 跳过判定（语义对齐两条参照）。"""
        nonlocal frames, skipped, seg_ok
        nonlocal s_frames, s_bytes, s_digest
        if adval != fdecl:
            # 校验和不符：该帧不计入。
            if fkind == 2:
                # 分段帧：先封存上一段（按其 ok 状态入账或计作废），
                # 再开启一个作废的新段。
                commit_segment()
                seg_ok = False
            else:
                # 数据帧：所在段整段作废（段内其余帧的累计保留到提交时一并排除）
                seg_ok = False
                skipped += 1
            return

        if fkind == 2:
            # 校验和正确的分段帧：封存上一段，开启新的有效段
            commit_segment()
            seg_ok = True
            return

        # 校验和正确的数据帧：frames 统计所有好校验和数据帧
        frames += 1
        st["frames"] += 1
        if flen < 8:
            skipped += 1
            return
        val = _unpack_f64(vbuf, voff)[0]
        if val != val or val == _INF or val == -_INF:  # NaN / +Inf / -Inf
            skipped += 1
            return

        # 有效取值：计入当前段的高精度部分和（即使当前段已被前面的坏帧标记作废，
        # 也照常累计，提交时整段排除 —— 与参照的“先收集后提交”一致）
        s_frames += 1
        s_bytes += flen - 8
        s_digest ^= fdecl
        fsum_add(seg_parts, val)

    # ---- 跨片段解析状态 ----
    hdr = bytearray()     # 拼接头阶段的不完整帧头（≤ 16+w ≤ 20 字节）
    hneed = 3             # 帧头尚未凑齐的目标长度：先到 3 字节读宽度标记
    width = 0
    kind = 0
    length = 0
    decl = 0

    rem = 0               # 当前帧还需接收的载荷字节数；0 表示帧头阶段
    adler_state = 1       # 增量 adler32 初值（空载荷 adler = 1）
    prefix = bytearray()  # 载荷前 8 字节（f64 取值），≤ 8 字节
    stage_peak = 0        # 本次调用暂存缓冲的峰值字节数

    for chunk in chunks:
        if not chunk:
            continue
        st["bytes"] += len(chunk)
        mv = memoryview(chunk)
        n = len(mv)
        p = 0

        while p < n:
            if rem:
                # ===== 载荷阶段：直接在片段上流式消费，增量校验 =====
                take = n - p
                if take > rem:
                    take = rem
                piece = mv[p:p + take]
                adler_state = zlib.adler32(piece, adler_state) & _U32_MASK
                if len(prefix) < 8:
                    keep = 8 - len(prefix)
                    if keep > take:
                        keep = take
                    prefix += piece[:keep]
                rem -= take
                p += take
                if rem:
                    continue
                # 载荷收齐：判定本帧
                frame_done(kind, length, decl, adler_state, prefix, 0)
                prefix.clear()
                adler_state = 1
                continue

            if hdr:
                # ===== 帧头跨片段：把当前片段字节补进 hdr =====
                want = hneed - len(hdr)
                take = n - p
                if take > want:
                    take = want
                hdr += mv[p:p + take]
                p += take
                if len(hdr) > stage_peak:
                    stage_peak = len(hdr)
                if len(hdr) < hneed:
                    continue
                if hneed == 3:
                    if (hdr[0] | (hdr[1] << 8)) != MAGIC:
                        raise ValueError(40001)
                    wb = hdr[2]
                    if wb not in _WIDTH_BYTES:
                        raise ValueError(40002)
                    width = wb
                    hneed = 16 + width
                    continue
                kind, length, decl = _parse_header(hdr, width)
                hdr.clear()
                hneed = 3
                if length == 0:
                    frame_done(kind, 0, decl, 1, None, 0)
                else:
                    rem = length
                    adler_state = 1
                    prefix = bytearray()
                continue

            # ===== 干净边界：帧头起点就在当前片段的 p 处 =====
            avail = n - p
            if avail < 3:
                hdr += mv[p:]
                p = n
                if len(hdr) > stage_peak:
                    stage_peak = len(hdr)
                continue

            if (mv[p] | (mv[p + 1] << 8)) != MAGIC:
                raise ValueError(40001)
            wb = mv[p + 2]
            if wb not in _WIDTH_BYTES:
                raise ValueError(40002)
            width = wb
            hlen = 16 + width

            if avail < hlen:
                # 帧头本身被切点截断：留存已有部分，等下一片
                hdr += mv[p:]
                hneed = hlen
                p = n
                if len(hdr) > stage_peak:
                    stage_peak = len(hdr)
                continue

            kind, length, decl = _parse_header(mv, width, p)
            p += hlen

            if length == 0:
                frame_done(kind, 0, decl, 1, None, 0)
                continue

            if n - p >= length:
                # 整帧载荷都在当前片段：一次 C 级 adler，memoryview 零拷贝
                adval = zlib.adler32(mv[p:p + length]) & _U32_MASK
                frame_done(kind, length, decl, adval, mv, p)
                p += length
                continue

            # 载荷跨过片段边界：转入流式接收，本片段剩余字节由循环顶部处理
            rem = length
            adler_state = 1
            prefix = bytearray()

    # 输入结束：不足一帧的残头 / 残载荷随状态丢弃（不调用 frame_done）；
    # 最后一个段（含无段头隐式段）在此提交。
    commit_segment()

    if stage_peak > st["staging"]:
        st["staging"] = stage_peak

    return {
        "frames": frames,
        "valid_frames": g_frames,
        "content_bytes": g_bytes,
        "digest": g_digest & _U32_MASK,
        "value_sum": math.fsum(global_parts),
        "invalid_segments": void_segments,
        "skipped": skipped,
    }
