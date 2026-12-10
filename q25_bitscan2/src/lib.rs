//! 位图批量计数：现状实现与待提速的高频调用段入口。
//!
//! 批量位图布局：32 字节头（查询条数 u32、每条的字数 u32、flags u32、保留 u32、
//! 偏置 f64、步长 f64），随后是基准位图（字数 个字，小端 u64），再随后是
//! 查询条数 条查询位图，每条同样是 字数 个字。
//!
//! `scan_batch` 逐项交出：查询条数、字数、基准置位数、查询置位数总和、命中数总和
//! （每条查询与基准按位与后的置位数之和）、被基准完全覆盖的查询条数、查询字混合
//! 值的异或、尾部残量字节数，以及加权得分
//! `偏置 * 命中数总和 + 步长 * 命中位置编号总和`。

use std::alloc::{GlobalAlloc, Layout, System};
use std::cell::Cell;

// ---- 堆分配观测：记录本线程的新增峰值与分配次数 ----

thread_local! {
    static LIVE: Cell<isize> = const { Cell::new(0) };
    static PEAK: Cell<isize> = const { Cell::new(0) };
    static ALLOCS: Cell<u64> = const { Cell::new(0) };
}

pub struct Tracker;

unsafe impl GlobalAlloc for Tracker {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        let p = System.alloc(layout);
        if !p.is_null() {
            count();
            bump(layout.size() as isize);
        }
        p
    }

    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        System.dealloc(ptr, layout);
        shrink(layout.size() as isize);
    }

    unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
        let p = System.realloc(ptr, layout, new_size);
        if !p.is_null() {
            count();
            bump(new_size as isize - layout.size() as isize);
        }
        p
    }
}

fn count() {
    let _ = ALLOCS.try_with(|c| c.set(c.get() + 1));
}

fn bump(d: isize) {
    let _ = LIVE.try_with(|live| {
        let n = live.get() + d;
        live.set(n);
        let _ = PEAK.try_with(|peak| {
            if n > peak.get() {
                peak.set(n);
            }
        });
    });
}

fn shrink(d: isize) {
    let _ = LIVE.try_with(|live| live.set(live.get() - d));
}

#[global_allocator]
static GLOBAL: Tracker = Tracker;

/// 一次调用的分配记账。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Mem {
    pub peak: usize,
    pub allocs: u64,
}

/// 在闭包执行期间记录本线程的新增分配峰值与分配次数。
pub fn measure<R>(f: impl FnOnce() -> R) -> (R, Mem) {
    let base = LIVE.with(|c| c.get());
    PEAK.with(|p| p.set(base));
    ALLOCS.with(|c| c.set(0));
    let r = f();
    let peak = PEAK.with(|p| p.get());
    let allocs = ALLOCS.with(|c| c.get());
    (r, Mem { peak: (peak - base).max(0) as usize, allocs })
}

// ---- 错误码 ----

#[repr(u32)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Code {
    /// 头部不足 32 字节。
    HeaderTooShort = 40001,
    /// 每条的字数为 0 或超过 524288。
    WordsOutOfRange = 40002,
    /// flags 或保留字段非零。
    FlagsNotZero = 40003,
    /// 查询条数为 0 或超过 4096，或查询条数×字数超过 1048576。
    BadQueries = 40004,
    /// 主体字节数与声明不符（不足，或多出整字以上）。
    LengthMismatch = 40005,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Report {
    pub queries: u64,
    pub words: u64,
    pub base_bits: u64,
    pub total_bits: u64,
    pub total_hits: u64,
    pub covered: u64,
    pub digest: u32,
    pub residues: u64,
    pub score: f64,
}

pub const MAX_WORDS: usize = 524_288;
pub const MAX_QUERIES: usize = 4096;
pub const MAX_BODY_WORDS: usize = 1_048_576;

/// 位编号平面的掩码：第 p 个掩码里，位置 j 的 bit p 为 1 的那些位被置位。
pub const fn plane_mask(p: u32) -> u64 {
    let mut j = 0u32;
    let mut m = 0u64;
    while j < 64 {
        if (j >> p) & 1 == 1 {
            m |= 1u64 << j;
        }
        j += 1;
    }
    m
}

pub static PLANES: [u64; 6] = [
    plane_mask(0),
    plane_mask(1),
    plane_mask(2),
    plane_mask(3),
    plane_mask(4),
    plane_mask(5),
];

/// 字混合值，`digest` 就是各查询字混合值的异或。
pub fn mix(w: u64) -> u32 {
    let mut x = w ^ (w >> 33);
    x = x.wrapping_mul(0xff51_afd7_ed55_8ccd);
    x ^= x >> 33;
    x = x.wrapping_mul(0xc4ce_b9fe_1a85_ec53);
    ((x ^ (x >> 33)) & 0xFFFF_FFFF) as u32
}

fn word_at(body: &[u8], idx: usize) -> u64 {
    let mut b = [0u8; 8];
    b.copy_from_slice(&body[idx * 8..idx * 8 + 8]);
    u64::from_le_bytes(b)
}

fn header(data: &[u8]) -> Result<(usize, usize, f64, f64, usize), Code> {
    if data.len() < 32 {
        return Err(Code::HeaderTooShort);
    }
    let m = u32::from_le_bytes([data[0], data[1], data[2], data[3]]) as usize;
    let w = u32::from_le_bytes([data[4], data[5], data[6], data[7]]) as usize;
    let flags = u32::from_le_bytes([data[8], data[9], data[10], data[11]]);
    let res = u32::from_le_bytes([data[12], data[13], data[14], data[15]]);
    if w == 0 || w > MAX_WORDS {
        return Err(Code::WordsOutOfRange);
    }
    if flags != 0 || res != 0 {
        return Err(Code::FlagsNotZero);
    }
    if m == 0 || m > MAX_QUERIES || m * w > MAX_BODY_WORDS {
        return Err(Code::BadQueries);
    }
    let bias = f64::from_le_bytes([
        data[16], data[17], data[18], data[19], data[20], data[21], data[22], data[23],
    ]);
    let step = f64::from_le_bytes([
        data[24], data[25], data[26], data[27], data[28], data[29], data[30], data[31],
    ]);
    let need = 32 + (m + 1) * w * 8;
    if data.len() < need {
        return Err(Code::LengthMismatch);
    }
    let extra = data.len() - need;
    if extra >= 8 {
        return Err(Code::LengthMismatch);
    }
    Ok((m, w, bias, step, extra))
}

/// 现状实现：把基准位图与每条查询位图都摊成逐位表，再铺成二维网格二次归集。
pub fn baseline(data: &[u8]) -> Result<Report, Code> {
    let (m, w, bias, step, residues) = header(data)?;
    let body = &data[32..];
    let mut base: Vec<u8> = Vec::with_capacity(w * 64);
    for k in 0..w {
        let word = word_at(body, k);
        for b in 0..64usize {
            base.push(((word >> b) & 1) as u8);
        }
    }
    let stride = w * 8;
    let mut rows: Vec<Vec<(u32, f64)>> = Vec::with_capacity(m);
    for i in 0..m {
        let off = stride + i * stride;
        let mut row: Vec<(u32, f64)> = Vec::new();
        for k in 0..w {
            let word = word_at(body, off / 8 + k);
            for b in 0..64usize {
                if (word >> b) & 1 == 1 {
                    let pos = (k * 64 + b) as u32;
                    row.push((pos, bias + (pos as f64) * step));
                }
            }
        }
        rows.push(row);
    }
    let base_bits = base.iter().filter(|v| **v == 1).count() as u64;
    let mut total_bits = 0u64;
    let mut total_hits = 0u64;
    let mut covered = 0u64;
    let mut digest = 0u32;
    let mut acc = 0.0f64;
    let mut comp = 0.0f64;
    for i in 0..m {
        let off = (stride + i * stride) / 8;
        let mut bits = 0u64;
        let mut hits = 0u64;
        let mut miss = false;
        for k in 0..w {
            let word = word_at(body, off + k);
            digest ^= mix(word);
            for d in 0..64usize {
                if (word >> d) & 1 == 1 {
                    bits += 1;
                    let pos = k * 64 + d;
                    if base[pos] == 1 {
                        hits += 1;
                    } else {
                        miss = true;
                    }
                }
            }
        }
        total_bits += bits;
        total_hits += hits;
        if !miss {
            covered += 1;
        }
        for &(pos, val) in rows[i].iter() {
            if base[pos as usize] == 1 {
                let t = acc + val;
                if acc.abs() >= val.abs() {
                    comp += (acc - t) + val;
                } else {
                    comp += (val - t) + acc;
                }
                acc = t;
            }
        }
    }
    Ok(Report {
        queries: m as u64,
        words: w as u64,
        base_bits,
        total_bits,
        total_hits,
        covered,
        digest,
        residues: residues as u64,
        score: acc + comp,
    })
}

// ---- 待实现 ----

/// 逐项返回基准位图与查询位图的统计量与加权得分；错误码见 Code。
pub fn scan_batch(data: &[u8]) -> Result<Report, Code> {
    todo!()
}
