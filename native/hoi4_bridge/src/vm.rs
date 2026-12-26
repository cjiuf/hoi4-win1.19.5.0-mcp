//! H1 单帧原子微批执行器（Mini-VM）：
//! 在 `CSession::Update` 主线程帧边界内，一次性原子完成：
//!   `OP_NEW` 分配 -> 字段写入 -> `CanExecute` -> `FN_POST` -> 失败自动释放（已入队绝不释放防 UAF）。

use serde::{Deserialize, Serialize};
use std::ptr;

pub const NUM_SLOTS: usize = 16;

#[derive(Debug, Clone, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum ArgVal {
    Imm { value: u64 },
    Slot { slot: u8 },
    SlotOffset { slot: u8, offset: u32 },
}

#[derive(Debug, Clone, Deserialize)]
#[serde(tag = "op", rename_all = "snake_case")]
pub enum VmOp {
    /// 调用游戏原生 `OP_NEW(size)` 分配内存，记录 `(slot, ptr, size)` 以便未入队时自动释放。
    Alloc { slot: u8, size: u64 },
    /// 向 `slots[slot] + offset` 进程内直接写入原始字节（十六进制字符串）。
    WriteBytes { slot: u8, offset: u32, hex: String },
    /// 将 `slots[src_slot]`（64 位指针/值）写入 `slots[dst_slot] + offset`。
    WriteSlotPtr { dst_slot: u8, offset: u32, src_slot: u8 },
    /// 从 `slots[src_slot] + offset` 读取 64 位值写入 `slots[out_slot]`。
    ReadU64 { out_slot: u8, src_slot: u8, offset: u32 },
    /// 在主线程同步调用最多 8 个参数的原生引擎函数（Win64 x64 ABI）。
    Call { out_slot: u8, fn_va: u64, args: Vec<ArgVal> },
    /// 将该槽位标记为已移交引擎队列所有权（成功后严禁释放，防止异步析构 UAF）。
    MarkEngineOwned { slot: u8 },
    /// 主动释放临时槽位（例如 ctor 临时缓冲）并移出清理表。
    FreeSlot { slot: u8 },
    /// 若 `slots[check_slot] == 0` 则中止当前批并释放所有未移交引擎的堆分配。
    AbortIfZero { check_slot: u8, reason: String },
}

#[derive(Debug, Clone, Serialize)]
pub struct BatchResult {
    pub ok: bool,
    pub aborted_reason: Option<String>,
    pub error: Option<String>,
    pub slots: [u64; NUM_SLOTS],
    pub freed_count: usize,
}

#[derive(Debug, Clone, Copy)]
struct AllocRecord {
    slot: u8,
    ptr: u64,
    size: u64,
    engine_owned: bool,
}

fn decode_hex(s: &str) -> Result<Vec<u8>, String> {
    let bytes = s.as_bytes();
    if bytes.len() % 2 != 0 {
        return Err("hex string length must be even".into());
    }
    let mut out = Vec::with_capacity(bytes.len() / 2);
    let val = |c: u8| -> Result<u8, String> {
        match c {
            b'0'..=b'9' => Ok(c - b'0'),
            b'a'..=b'f' => Ok(c - b'a' + 10),
            b'A'..=b'F' => Ok(c - b'A' + 10),
            _ => Err(format!("invalid hex byte: {}", c as char)),
        }
    };
    for pair in bytes.chunks_exact(2) {
        out.push((val(pair[0])? << 4) | val(pair[1])?);
    }
    Ok(out)
}

fn check_slot(slot: u8) -> Result<usize, String> {
    let idx = slot as usize;
    if idx >= NUM_SLOTS {
        return Err(format!("slot {} out of range 0..{}", slot, NUM_SLOTS));
    }
    Ok(idx)
}

fn resolve_arg(arg: &ArgVal, slots: &[u64; NUM_SLOTS]) -> Result<u64, String> {
    match arg {
        ArgVal::Imm { value } => Ok(*value),
        ArgVal::Slot { slot } => Ok(slots[check_slot(*slot)?]),
        ArgVal::SlotOffset { slot, offset } => {
            let base = slots[check_slot(*slot)?];
            if base == 0 {
                return Err(format!("slot {} is null for slot_offset", slot));
            }
            Ok(base.wrapping_add(*offset as u64))
        }
    }
}

unsafe fn call_op_new(op_new_va: u64, size: u64) -> u64 {
    let f: extern "system" fn(u64) -> u64 = std::mem::transmute(op_new_va);
    f(size)
}

unsafe fn call_op_delete(op_delete_va: u64, ptr: u64, size: u64) {
    if ptr != 0 && op_delete_va != 0 {
        let f: extern "system" fn(u64, u64) = std::mem::transmute(op_delete_va);
        f(ptr, size);
    }
}

unsafe fn free_unowned(allocs: &mut Vec<AllocRecord>, op_delete_va: u64) -> usize {
    let mut freed = 0usize;
    for rec in allocs.iter_mut().rev() {
        if !rec.engine_owned && rec.ptr != 0 {
            call_op_delete(op_delete_va, rec.ptr, rec.size);
            rec.ptr = 0;
            freed += 1;
        }
    }
    freed
}

/// 在游戏主线程内原子执行单帧微批；slot 15 预置当前 `CSession*`。
pub unsafe fn execute_batch(
    ops: &[VmOp],
    session_ptr: u64,
    op_new_va: u64,
    op_delete_va: u64,
) -> BatchResult {
    let mut slots = [0u64; NUM_SLOTS];
    slots[15] = session_ptr;
    let mut allocs: Vec<AllocRecord> = Vec::with_capacity(8);

    for op in ops {
        let step_res: Result<Option<String>, String> = (|| match op {
            VmOp::Alloc { slot, size } => {
                let idx = check_slot(*slot)?;
                if op_new_va == 0 {
                    return Err("op_new_va is 0".into());
                }
                let p = call_op_new(op_new_va, *size);
                if p == 0 {
                    return Err(format!("OP_NEW({}) returned null", size));
                }
                ptr::write_bytes(p as *mut u8, 0, *size as usize);
                slots[idx] = p;
                allocs.push(AllocRecord {
                    slot: *slot,
                    ptr: p,
                    size: *size,
                    engine_owned: false,
                });
                Ok(None)
            }
            VmOp::WriteBytes { slot, offset, hex } => {
                let idx = check_slot(*slot)?;
                let base = slots[idx];
                if base == 0 {
                    return Err(format!("write_bytes on null slot {}", slot));
                }
                let bytes = decode_hex(hex)?;
                if !bytes.is_empty() {
                    ptr::copy_nonoverlapping(
                        bytes.as_ptr(),
                        (base + *offset as u64) as *mut u8,
                        bytes.len(),
                    );
                }
                Ok(None)
            }
            VmOp::WriteSlotPtr {
                dst_slot,
                offset,
                src_slot,
            } => {
                let di = check_slot(*dst_slot)?;
                let si = check_slot(*src_slot)?;
                let dst = slots[di];
                if dst == 0 {
                    return Err(format!("write_slot_ptr on null dst_slot {}", dst_slot));
                }
                let val = slots[si];
                ptr::write_unaligned((dst + *offset as u64) as *mut u64, val);
                Ok(None)
            }
            VmOp::ReadU64 {
                out_slot,
                src_slot,
                offset,
            } => {
                let oi = check_slot(*out_slot)?;
                let si = check_slot(*src_slot)?;
                let src = slots[si];
                if src == 0 {
                    return Err(format!("read_u64 on null src_slot {}", src_slot));
                }
                slots[oi] = ptr::read_unaligned((src + *offset as u64) as *const u64);
                Ok(None)
            }
            VmOp::Call {
                out_slot,
                fn_va,
                args,
            } => {
                let oi = check_slot(*out_slot)?;
                if *fn_va == 0 {
                    return Err("call fn_va is 0".into());
                }
                if args.len() > 8 {
                    return Err(format!("too many call args: {} (max 8)", args.len()));
                }
                let mut a = [0u64; 8];
                for (i, av) in args.iter().enumerate() {
                    a[i] = resolve_arg(av, &slots)?;
                }
                let f: extern "system" fn(u64, u64, u64, u64, u64, u64, u64, u64) -> u64 =
                    std::mem::transmute(*fn_va);
                slots[oi] = f(a[0], a[1], a[2], a[3], a[4], a[5], a[6], a[7]);
                Ok(None)
            }
            VmOp::MarkEngineOwned { slot } => {
                let idx = check_slot(*slot)?;
                let target_ptr = slots[idx];
                for rec in allocs.iter_mut().rev() {
                    if rec.slot == *slot && rec.ptr == target_ptr {
                        rec.engine_owned = true;
                        break;
                    }
                }
                Ok(None)
            }
            VmOp::FreeSlot { slot } => {
                let idx = check_slot(*slot)?;
                let target_ptr = slots[idx];
                for rec in allocs.iter_mut().rev() {
                    if rec.slot == *slot && rec.ptr == target_ptr && !rec.engine_owned {
                        call_op_delete(op_delete_va, rec.ptr, rec.size);
                        rec.ptr = 0;
                        break;
                    }
                }
                slots[idx] = 0;
                Ok(None)
            }
            VmOp::AbortIfZero { check_slot: cs, reason } => {
                let idx = check_slot(*cs)?;
                if slots[idx] == 0 {
                    return Ok(Some(reason.clone()));
                }
                Ok(None)
            }
        })();

        match step_res {
            Ok(None) => {}
            Ok(Some(reason)) => {
                let freed = free_unowned(&mut allocs, op_delete_va);
                return BatchResult {
                    ok: false,
                    aborted_reason: Some(reason),
                    error: None,
                    slots,
                    freed_count: freed,
                };
            }
            Err(err) => {
                let freed = free_unowned(&mut allocs, op_delete_va);
                return BatchResult {
                    ok: false,
                    aborted_reason: None,
                    error: Some(err),
                    slots,
                    freed_count: freed,
                };
            }
        }
    }

    // 正常完成后仅释放未标记归属引擎的临时缓冲（已 MarkEngineOwned 的命令绝不释放）
    let freed = free_unowned(&mut allocs, op_delete_va);
    BatchResult {
        ok: true,
        aborted_reason: None,
        error: None,
        slots,
        freed_count: freed,
    }
}
