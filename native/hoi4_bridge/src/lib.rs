//! SiliconOKW 极简进程内 Rust DLL（M1）：
//!   - H1 (`CSession::Update`)：6 条件单机安全门禁 + 单帧原子微批执行器（0 挂起线程、0 外部写内存）
//!   - H3 (`CAICore::DispatchModules`)：无锁原子表实现「国家 × 4 大部长」精细静音（兼容多线程并行 AI）
//!   - Named Pipe (`\\.\pipe\siliconokw_<pid>`)：4 字节长度前缀 + UTF-8 JSON，仅暴露 4 个控制原语

mod hook;
mod vm;
mod win32;

use hook::InlineHook;
use serde::Deserialize;
use serde_json::json;
use std::ffi::c_void;
use std::ptr;
use std::sync::atomic::{AtomicBool, AtomicU64, AtomicU8, AtomicUsize, Ordering};
use std::sync::{Condvar, Mutex, OnceLock};
use std::time::{Duration, Instant};

const MAX_AI_MASKS: usize = 64;
const MAX_FRAME_BYTES: usize = 4 * 1024 * 1024;

// ======================== 全局运行态与无锁 AI 掩码表 ========================

static SELF_MODULE: AtomicU64 = AtomicU64::new(0);
static SHUTDOWN_REQ: AtomicBool = AtomicBool::new(false);
static H1_INFLIGHT: AtomicUsize = AtomicUsize::new(0);
static H3_INFLIGHT: AtomicUsize = AtomicUsize::new(0);
static H1_ORIG_FN: AtomicU64 = AtomicU64::new(0);
static H3_ORIG_FN: AtomicU64 = AtomicU64::new(0);
static H1_FRAME_SEQ: AtomicU64 = AtomicU64::new(0);
static H3_SKIP_COUNT: AtomicU64 = AtomicU64::new(0);

// 无锁 64 槽 AI 静音表（供并行 AI 工作线程无竞争读取）
static AI_MASK_ACTIVE: AtomicUsize = AtomicUsize::new(0);
static AI_MASK_PTRS: [AtomicU64; MAX_AI_MASKS] = [const { AtomicU64::new(0) }; MAX_AI_MASKS];
static AI_MASK_VALS: [AtomicU8; MAX_AI_MASKS] = [const { AtomicU8::new(0) }; MAX_AI_MASKS];
static AI_MASK_WRITE_LOCK: OnceLock<Mutex<()>> = OnceLock::new();

#[derive(Debug, Clone, Copy, Default)]
struct BridgeConfig {
    op_new_va: u64,
    op_delete_va: u64,
    session_exec_busy_off: u32,
    session_busy_off: u32,
    session_sp_bypass_off: u32,
    session_machine_id_off: u32,
    fn_country_ai_get_country_va: u64,
    ai_vt_country_ai_va: u64,
    ai_vt_military_va: u64,
    ai_vt_interior_va: u64,
    ai_vt_political_va: u64,
    ai_vt_foreign_va: u64,
}

static BRIDGE_CFG: OnceLock<Mutex<BridgeConfig>> = OnceLock::new();
static CFG_SNAP_OP_NEW: AtomicU64 = AtomicU64::new(0);
static CFG_SNAP_OP_DEL: AtomicU64 = AtomicU64::new(0);
static CFG_SNAP_STATE_OFF: AtomicU64 = AtomicU64::new(0x30);
static CFG_SNAP_EXEC_BUSY: AtomicU64 = AtomicU64::new(0x6CC);
static CFG_SNAP_BUSY_725: AtomicU64 = AtomicU64::new(0x725);
static CFG_SNAP_GUARD_741: AtomicU64 = AtomicU64::new(0x741);
static CFG_SNAP_SP_BYPASS: AtomicU64 = AtomicU64::new(0x3C);
static CFG_SNAP_MACHINE_ID: AtomicU64 = AtomicU64::new(0x84);
static CFG_SNAP_AI_GET_CO: AtomicU64 = AtomicU64::new(0);
static CFG_SNAP_AI_VT_CO: AtomicU64 = AtomicU64::new(0);
static CFG_SNAP_AI_VT_MIL: AtomicU64 = AtomicU64::new(0);
static CFG_SNAP_AI_VT_INT: AtomicU64 = AtomicU64::new(0);
static CFG_SNAP_AI_VT_POL: AtomicU64 = AtomicU64::new(0);
static CFG_SNAP_AI_VT_FOR: AtomicU64 = AtomicU64::new(0);

struct HookHolder {
    h1: Option<InlineHook>,
    h3: Option<InlineHook>,
}

static HOOKS: OnceLock<Mutex<HookHolder>> = OnceLock::new();

// ======================== H1 单帧微批同步槽 ========================

struct PendingBatch {
    ops: Vec<vm::VmOp>,
    done: bool,
    result: Option<vm::BatchResult>,
    elapsed_us: u64,
    frame_seq: u64,
}

static HAS_PENDING_BATCH: AtomicBool = AtomicBool::new(false);
static BATCH_SLOT: OnceLock<(Mutex<Option<PendingBatch>>, Condvar)> = OnceLock::new();

fn batch_sync() -> &'static (Mutex<Option<PendingBatch>>, Condvar) {
    BATCH_SLOT.get_or_init(|| (Mutex::new(None), Condvar::new()))
}

struct InflightGuard(&'static AtomicUsize);
impl InflightGuard {
    #[inline]
    fn enter(counter: &'static AtomicUsize) -> Self {
        counter.fetch_add(1, Ordering::Acquire);
        Self(counter)
    }
}
impl Drop for InflightGuard {
    #[inline]
    fn drop(&mut self) {
        self.0.fetch_sub(1, Ordering::Release);
    }
}

// ======================== AI 静音掩码表操作 ========================

fn ai_mask_clear_all() -> usize {
    let _g = AI_MASK_WRITE_LOCK
        .get_or_init(|| Mutex::new(()))
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    for i in 0..MAX_AI_MASKS {
        AI_MASK_VALS[i].store(0, Ordering::Release);
        AI_MASK_PTRS[i].store(0, Ordering::Release);
    }
    AI_MASK_ACTIVE.store(0, Ordering::Release);
    0
}

fn ai_mask_set_entry(country_ptr: u64, mask: u8) -> Result<usize, String> {
    let _g = AI_MASK_WRITE_LOCK
        .get_or_init(|| Mutex::new(()))
        .lock()
        .unwrap_or_else(|e| e.into_inner());
    let masked = mask & 0x0F;
    let mut existing: Option<usize> = None;
    let mut free_idx: Option<usize> = None;
    for i in 0..MAX_AI_MASKS {
        let p = AI_MASK_PTRS[i].load(Ordering::Acquire);
        if p == country_ptr {
            existing = Some(i);
            break;
        }
        if p == 0 && free_idx.is_none() {
            free_idx = Some(i);
        }
    }
    if masked == 0 {
        if let Some(i) = existing {
            AI_MASK_VALS[i].store(0, Ordering::Release);
            AI_MASK_PTRS[i].store(0, Ordering::Release);
        }
    } else if let Some(i) = existing {
        AI_MASK_VALS[i].store(masked, Ordering::Release);
    } else if let Some(i) = free_idx {
        AI_MASK_VALS[i].store(masked, Ordering::Release);
        AI_MASK_PTRS[i].store(country_ptr, Ordering::Release);
    } else {
        return Err(format!("AI mask table full (max {})", MAX_AI_MASKS));
    }
    let mut active = 0usize;
    for i in 0..MAX_AI_MASKS {
        if AI_MASK_PTRS[i].load(Ordering::Acquire) != 0 && AI_MASK_VALS[i].load(Ordering::Acquire) != 0 {
            active += 1;
        }
    }
    AI_MASK_ACTIVE.store(active, Ordering::Release);
    Ok(active)
}

#[inline]
fn ai_mask_lookup(country_ptr: u64) -> u8 {
    if country_ptr == 0 || AI_MASK_ACTIVE.load(Ordering::Acquire) == 0 {
        return 0;
    }
    for i in 0..MAX_AI_MASKS {
        if AI_MASK_PTRS[i].load(Ordering::Acquire) == country_ptr {
            return AI_MASK_VALS[i].load(Ordering::Acquire);
        }
    }
    0
}

// ======================== H1: CSession::Update Detour ========================

extern "system" fn detour_session_update(session: *mut u8) -> u8 {
    let _guard = InflightGuard::enter(&H1_INFLIGHT);
    let seq = H1_FRAME_SEQ.fetch_add(1, Ordering::Relaxed) + 1;

    let has_batch = HAS_PENDING_BATCH.load(Ordering::Acquire);
    let has_masks = AI_MASK_ACTIVE.load(Ordering::Acquire) > 0;
    if !session.is_null() && (has_batch || has_masks) {
        unsafe {
            let state_off = CFG_SNAP_STATE_OFF.load(Ordering::Relaxed) as usize;
            let guard_off = CFG_SNAP_GUARD_741.load(Ordering::Relaxed) as usize;
            let state = ptr::read_unaligned(session.add(state_off) as *const i32);
            let exec_busy = *session.add(CFG_SNAP_EXEC_BUSY.load(Ordering::Relaxed) as usize);
            let _flag_725 = *session.add(CFG_SNAP_BUSY_725.load(Ordering::Relaxed) as usize);
            let flag_741 = *session.add(guard_off);
            let sp_bypass = *session.add(CFG_SNAP_SP_BYPASS.load(Ordering::Relaxed) as usize);
            let machine_id =
                ptr::read_unaligned(session.add(CFG_SNAP_MACHINE_ID.load(Ordering::Relaxed) as usize) as *const i32);

            // 单机硬护栏（无论是否有微批，只要开启 H3 静音或收到写批均实时检测联机并 Fail-Closed）
            if sp_bypass == 0 || machine_id != 1 {
                if has_masks {
                    ai_mask_clear_all();
                }
                if has_batch {
                    let (lock, cv) = batch_sync();
                    let mut slot = lock.lock().unwrap_or_else(|e| e.into_inner());
                    if let Some(pb) = slot.as_mut() {
                        if !pb.done {
                            pb.result = Some(vm::BatchResult {
                                ok: false,
                                aborted_reason: Some("mp_fail_closed".into()),
                                error: Some(format!(
                                    "multiplayer detected (sp_bypass={}, machine_id={})",
                                    sp_bypass, machine_id
                                )),
                                slots: [0u64; vm::NUM_SLOTS],
                                freed_count: 0,
                            });
                            pb.frame_seq = seq;
                            pb.done = true;
                            HAS_PENDING_BATCH.store(false, Ordering::Release);
                            cv.notify_all();
                        }
                    }
                }
            } else if has_batch && state == 2 && exec_busy == 0 && flag_741 == 0 {
                // 主线程安全点（observe 旁观者模式下 +0x725 为 0，不作为阻塞条件）：
                // 单机护栏 + 对局运行态 state==2 + 非重入 exec_busy==0 && flag_741==0 满足即同帧原子执行微批
                let (lock, cv) = batch_sync();
                let mut slot = lock.lock().unwrap_or_else(|e| e.into_inner());
                if let Some(pb) = slot.as_mut() {
                    if !pb.done {
                        let t0 = Instant::now();
                        let res = vm::execute_batch(
                            &pb.ops,
                            session as u64,
                            CFG_SNAP_OP_NEW.load(Ordering::Relaxed),
                            CFG_SNAP_OP_DEL.load(Ordering::Relaxed),
                        );
                        pb.elapsed_us = t0.elapsed().as_micros() as u64;
                        pb.frame_seq = seq;
                        pb.result = Some(res);
                        pb.done = true;
                        HAS_PENDING_BATCH.store(false, Ordering::Release);
                        cv.notify_all();
                    }
                }
            }
        }
    }

    let orig = H1_ORIG_FN.load(Ordering::Acquire);
    if orig != 0 {
        let f: extern "system" fn(*mut u8) -> u8 = unsafe { std::mem::transmute(orig) };
        f(session)
    } else {
        1
    }
}

// ======================== H3: CAICore::DispatchModules Detour ========================

#[repr(C)]
struct PdxArray {
    data: *mut *mut c_void,
    cap: i32,
    count: i32,
    alloc: *mut c_void,
}

extern "system" fn detour_ai_dispatch_modules(
    modules_arr: *mut PdxArray,
    thunk: extern "system" fn(*mut c_void),
) {
    let _guard = InflightGuard::enter(&H3_INFLIGHT);
    let orig = H3_ORIG_FN.load(Ordering::Acquire);

    if AI_MASK_ACTIVE.load(Ordering::Acquire) != 0 && !modules_arr.is_null() {
        unsafe {
            let data = (*modules_arr).data;
            let count = (*modules_arr).count;
            if !data.is_null() && count > 0 && count <= 32 {
                let first_mod = *data as *const u8;
                if !first_mod.is_null() {
                    let core_ptr = ptr::read_unaligned(first_mod.add(0x08) as *const u64);
                    let expected_core_vt = CFG_SNAP_AI_VT_CO.load(Ordering::Relaxed);
                    let get_co_fn = CFG_SNAP_AI_GET_CO.load(Ordering::Relaxed);
                    if core_ptr != 0
                        && expected_core_vt != 0
                        && get_co_fn != 0
                        && ptr::read_unaligned(core_ptr as *const u64) == expected_core_vt
                    {
                        let get_co: extern "system" fn(u64) -> u64 = std::mem::transmute(get_co_fn);
                        let country_ptr = get_co(core_ptr);
                        let mask = ai_mask_lookup(country_ptr);
                        if mask != 0 {
                            let vt_mil = CFG_SNAP_AI_VT_MIL.load(Ordering::Relaxed);
                            let vt_int = CFG_SNAP_AI_VT_INT.load(Ordering::Relaxed);
                            let vt_pol = CFG_SNAP_AI_VT_POL.load(Ordering::Relaxed);
                            let vt_for = CFG_SNAP_AI_VT_FOR.load(Ordering::Relaxed);
                            for i in 0..(count as usize) {
                                let m = *data.add(i);
                                if m.is_null() {
                                    continue;
                                }
                                let m_vt = ptr::read_unaligned(m as *const u64);
                                let bit: u8 = if m_vt == vt_mil {
                                    0x01
                                } else if m_vt == vt_int {
                                    0x02
                                } else if m_vt == vt_pol {
                                    0x04
                                } else if m_vt == vt_for {
                                    0x08
                                } else {
                                    0
                                };
                                if (mask & bit) != 0 {
                                    H3_SKIP_COUNT.fetch_add(1, Ordering::Relaxed);
                                    continue;
                                }
                                thunk(m);
                            }
                            return;
                        }
                    }
                }
            }
        }
    }

    if orig != 0 {
        let f: extern "system" fn(*mut PdxArray, extern "system" fn(*mut c_void)) =
            unsafe { std::mem::transmute(orig) };
        f(modules_arr, thunk);
    }
}

// ======================== Named Pipe 4 原语协议 ========================

#[derive(Debug, Deserialize)]
#[serde(tag = "cmd", rename_all = "snake_case")]
enum RpcRequest {
    Handshake {
        expected_timestamp: u32,
        expected_size_of_image: u32,
        fn_session_update_rva: u32,
        op_new_rva: u32,
        op_delete_rva: u32,
        session_exec_busy_off: u32,
        session_busy_off: u32,
        session_sp_bypass_off: u32,
        session_machine_id_off: u32,
        #[serde(default = "default_session_state_off")]
        session_state_off: u32,
        #[serde(default = "default_session_guard_off")]
        session_update_guard_off: u32,
        fn_ai_dispatch_modules_rva: u32,
        fn_country_ai_get_country_rva: u32,
        ai_vt_country_ai_rva: u32,
        ai_vt_military_rva: u32,
        ai_vt_interior_rva: u32,
        ai_vt_political_rva: u32,
        ai_vt_foreign_rva: u32,
    },
    ExecFrameBatch {
        ops: Vec<vm::VmOp>,
        #[serde(default = "default_timeout_ms")]
        timeout_ms: u64,
    },
    AiMaskSet {
        #[serde(default)]
        country_ptr: u64,
        #[serde(default)]
        mask: u8,
        #[serde(default)]
        clear_all: bool,
    },
    Shutdown,
}

fn default_timeout_ms() -> u64 {
    3000
}

fn default_session_state_off() -> u32 {
    0x30
}

fn default_session_guard_off() -> u32 {
    0x741
}

fn uninstall_all_hooks() {
    ai_mask_clear_all();
    HAS_PENDING_BATCH.store(false, Ordering::Release);
    let holders = HOOKS.get_or_init(|| Mutex::new(HookHolder { h1: None, h3: None }));
    let mut taken_h3: Option<InlineHook> = None;
    let mut taken_h1: Option<InlineHook> = None;
    if let Ok(mut guard) = holders.lock() {
        // 阶段 1：仅恢复原函数入口字节，阻止新线程进入 detour（此时保留 trampoline！）
        if let Some(mut h3) = guard.h3.take() {
            unsafe { h3.unpatch() };
            taken_h3 = Some(h3);
        }
        if let Some(mut h1) = guard.h1.take() {
            unsafe { h1.unpatch() };
            taken_h1 = Some(h1);
        }
    }
    // 阶段 2：等待全部已在途线程离开 H1 / H3 detour 与 trampoline
    let deadline = Instant::now() + Duration::from_millis(2000);
    while (H1_INFLIGHT.load(Ordering::Acquire) > 0 || H3_INFLIGHT.load(Ordering::Acquire) > 0)
        && Instant::now() < deadline
    {
        unsafe { win32::Sleep(2) };
    }
    unsafe { win32::Sleep(50) };
    // 阶段 3：清零原函数指针并释放 trampoline 可执行页
    H3_ORIG_FN.store(0, Ordering::Release);
    H1_ORIG_FN.store(0, Ordering::Release);
    if let Some(mut h3) = taken_h3 {
        unsafe { h3.free_trampoline() };
    }
    if let Some(mut h1) = taken_h1 {
        unsafe { h1.free_trampoline() };
    }
}

fn handle_request(req: RpcRequest) -> (serde_json::Value, bool) {
    match req {
        RpcRequest::Handshake {
            expected_timestamp,
            expected_size_of_image,
            fn_session_update_rva,
            op_new_rva,
            op_delete_rva,
            session_exec_busy_off,
            session_busy_off,
            session_sp_bypass_off,
            session_machine_id_off,
            session_state_off,
            session_update_guard_off,
            fn_ai_dispatch_modules_rva,
            fn_country_ai_get_country_rva,
            ai_vt_country_ai_rva,
            ai_vt_military_rva,
            ai_vt_interior_rva,
            ai_vt_political_rva,
            ai_vt_foreign_rva,
        } => {
            let (base, ts, sz) = match unsafe { win32::read_main_pe_fingerprint() } {
                Ok(v) => v,
                Err(e) => return (json!({"ok": false, "error": e}), false),
            };
            if ts != expected_timestamp || sz != expected_size_of_image {
                return (
                    json!({
                        "ok": false,
                        "error": "pe_fingerprint_mismatch",
                        "actual_timestamp": ts,
                        "actual_size_of_image": sz,
                    }),
                    false,
                );
            }

            let cfg = BridgeConfig {
                op_new_va: base + op_new_rva as u64,
                op_delete_va: base + op_delete_rva as u64,
                session_exec_busy_off,
                session_busy_off,
                session_sp_bypass_off,
                session_machine_id_off,
                fn_country_ai_get_country_va: base + fn_country_ai_get_country_rva as u64,
                ai_vt_country_ai_va: base + ai_vt_country_ai_rva as u64,
                ai_vt_military_va: base + ai_vt_military_rva as u64,
                ai_vt_interior_va: base + ai_vt_interior_rva as u64,
                ai_vt_political_va: base + ai_vt_political_rva as u64,
                ai_vt_foreign_va: base + ai_vt_foreign_rva as u64,
            };
            *BRIDGE_CFG
                .get_or_init(|| Mutex::new(BridgeConfig::default()))
                .lock()
                .unwrap_or_else(|e| e.into_inner()) = cfg;
            CFG_SNAP_OP_NEW.store(cfg.op_new_va, Ordering::Release);
            CFG_SNAP_OP_DEL.store(cfg.op_delete_va, Ordering::Release);
            CFG_SNAP_STATE_OFF.store(session_state_off as u64, Ordering::Release);
            CFG_SNAP_EXEC_BUSY.store(cfg.session_exec_busy_off as u64, Ordering::Release);
            CFG_SNAP_BUSY_725.store(cfg.session_busy_off as u64, Ordering::Release);
            CFG_SNAP_GUARD_741.store(session_update_guard_off as u64, Ordering::Release);
            CFG_SNAP_SP_BYPASS.store(cfg.session_sp_bypass_off as u64, Ordering::Release);
            CFG_SNAP_MACHINE_ID.store(cfg.session_machine_id_off as u64, Ordering::Release);
            CFG_SNAP_AI_GET_CO.store(cfg.fn_country_ai_get_country_va, Ordering::Release);
            CFG_SNAP_AI_VT_CO.store(cfg.ai_vt_country_ai_va, Ordering::Release);
            CFG_SNAP_AI_VT_MIL.store(cfg.ai_vt_military_va, Ordering::Release);
            CFG_SNAP_AI_VT_INT.store(cfg.ai_vt_interior_va, Ordering::Release);
            CFG_SNAP_AI_VT_POL.store(cfg.ai_vt_political_va, Ordering::Release);
            CFG_SNAP_AI_VT_FOR.store(cfg.ai_vt_foreign_va, Ordering::Release);

            let holders = HOOKS.get_or_init(|| Mutex::new(HookHolder { h1: None, h3: None }));
            let mut hguard = holders.lock().unwrap_or_else(|e| e.into_inner());
            if hguard.h1.is_none() {
                let target = base + fn_session_update_rva as u64;
                match unsafe {
                    InlineHook::install(
                        target,
                        detour_session_update as *const () as usize as u64,
                        &H1_ORIG_FN,
                    )
                } {
                    Ok(hk) => {
                        hguard.h1 = Some(hk);
                    }
                    Err(e) => return (json!({"ok": false, "error": format!("H1 install failed: {}", e)}), false),
                }
            }
            if hguard.h3.is_none() && fn_ai_dispatch_modules_rva != 0 {
                let target = base + fn_ai_dispatch_modules_rva as u64;
                match unsafe {
                    InlineHook::install(
                        target,
                        detour_ai_dispatch_modules as *const () as usize as u64,
                        &H3_ORIG_FN,
                    )
                } {
                    Ok(hk) => {
                        hguard.h3 = Some(hk);
                    }
                    Err(e) => return (json!({"ok": false, "error": format!("H3 install failed: {}", e)}), false),
                }
            }

            (
                json!({
                    "ok": true,
                    "bridge_version": "0.1.0",
                    "pid": unsafe { win32::GetCurrentProcessId() },
                    "image_base": base,
                    "timestamp": ts,
                    "size_of_image": sz,
                    "h1_installed": hguard.h1.is_some(),
                    "h3_installed": hguard.h3.is_some(),
                    "frame_seq": H1_FRAME_SEQ.load(Ordering::Relaxed),
                    "h3_skip_count": H3_SKIP_COUNT.load(Ordering::Relaxed),
                }),
                false,
            )
        }
        RpcRequest::ExecFrameBatch { ops, timeout_ms } => {
            if H1_ORIG_FN.load(Ordering::Acquire) == 0 {
                return (json!({"ok": false, "error": "H1 not installed; call handshake first"}), false);
            }
            let (lock, cv) = batch_sync();
            let mut slot = lock.lock().unwrap_or_else(|e| e.into_inner());
            *slot = Some(PendingBatch {
                ops,
                done: false,
                result: None,
                elapsed_us: 0,
                frame_seq: 0,
            });
            HAS_PENDING_BATCH.store(true, Ordering::Release);

            let wait = Duration::from_millis(timeout_ms.clamp(50, 15000));
            let deadline = Instant::now() + wait;
            while slot.as_ref().map_or(false, |pb| !pb.done) {
                let rem = deadline.saturating_duration_since(Instant::now());
                if rem.is_zero() {
                    break;
                }
                let (new_slot, _to) = cv
                    .wait_timeout(slot, rem)
                    .unwrap_or_else(|e| e.into_inner());
                slot = new_slot;
            }
            HAS_PENDING_BATCH.store(false, Ordering::Release);
            let taken = slot.take();
            match taken {
                Some(pb) if pb.done => match pb.result {
                    Some(res) => (
                        json!({
                            "ok": res.ok,
                            "aborted_reason": res.aborted_reason,
                            "error": res.error,
                            "slots": res.slots,
                            "freed_count": res.freed_count,
                            "elapsed_us": pb.elapsed_us,
                            "frame_seq": pb.frame_seq,
                        }),
                        false,
                    ),
                    None => (
                        json!({
                            "ok": false,
                            "error": "batch_done_without_result",
                            "frame_seq": pb.frame_seq,
                        }),
                        false,
                    ),
                },
                _ => (
                    json!({
                        "ok": false,
                        "error": "frame_batch_timeout",
                        "frame_seq": H1_FRAME_SEQ.load(Ordering::Relaxed),
                    }),
                    false,
                ),
            }
        }
        RpcRequest::AiMaskSet {
            country_ptr,
            mask,
            clear_all,
        } => {
            if clear_all {
                let cnt = ai_mask_clear_all();
                return (
                    json!({
                        "ok": true,
                        "active_count": cnt,
                        "h3_skip_count": H3_SKIP_COUNT.load(Ordering::Relaxed),
                    }),
                    false,
                );
            }
            match ai_mask_set_entry(country_ptr, mask) {
                Ok(cnt) => (
                    json!({
                        "ok": true,
                        "active_count": cnt,
                        "h3_skip_count": H3_SKIP_COUNT.load(Ordering::Relaxed),
                    }),
                    false,
                ),
                Err(e) => (json!({"ok": false, "error": e}), false),
            }
        }
        RpcRequest::Shutdown => {
            SHUTDOWN_REQ.store(true, Ordering::Release);
            uninstall_all_hooks();
            (
                json!({
                    "ok": true,
                    "shutdown": true,
                    "frame_seq": H1_FRAME_SEQ.load(Ordering::Relaxed),
                    "h3_skip_count": H3_SKIP_COUNT.load(Ordering::Relaxed),
                }),
                true,
            )
        }
    }
}

unsafe fn read_exact(pipe: win32::Handle, buf: &mut [u8]) -> bool {
    let mut done = 0usize;
    while done < buf.len() {
        let mut got: u32 = 0;
        let ok = win32::ReadFile(
            pipe,
            buf.as_mut_ptr().add(done) as *mut c_void,
            (buf.len() - done) as u32,
            &mut got,
            ptr::null_mut(),
        );
        if ok == 0 || got == 0 {
            return false;
        }
        done += got as usize;
    }
    true
}

unsafe fn write_all(pipe: win32::Handle, buf: &[u8]) -> bool {
    let mut done = 0usize;
    while done < buf.len() {
        let mut wrote: u32 = 0;
        let ok = win32::WriteFile(
            pipe,
            buf.as_ptr().add(done) as *const c_void,
            (buf.len() - done) as u32,
            &mut wrote,
            ptr::null_mut(),
        );
        if ok == 0 || wrote == 0 {
            return false;
        }
        done += wrote as usize;
    }
    true
}

extern "system" fn pipe_worker_thread(_param: *mut c_void) -> u32 {
    let pid = unsafe { win32::GetCurrentProcessId() };
    let pipe_name = win32::to_wide_null(&format!(r"\\.\pipe\siliconokw_{}", pid));

    while !SHUTDOWN_REQ.load(Ordering::Acquire) {
        let pipe = unsafe {
            win32::CreateNamedPipeW(
                pipe_name.as_ptr(),
                win32::PIPE_ACCESS_DUPLEX,
                win32::PIPE_TYPE_BYTE | win32::PIPE_READMODE_BYTE | win32::PIPE_WAIT,
                1,
                65536,
                65536,
                0,
                ptr::null_mut(),
            )
        };
        if pipe == win32::INVALID_HANDLE_VALUE {
            unsafe { win32::Sleep(200) };
            continue;
        }
        let connected = unsafe {
            let r = win32::ConnectNamedPipe(pipe, ptr::null_mut());
            r != 0 || win32::GetLastError() == win32::ERROR_PIPE_CONNECTED
        };
        if !connected {
            unsafe { win32::CloseHandle(pipe) };
            continue;
        }

        let mut should_exit = false;
        loop {
            let mut len_buf = [0u8; 4];
            if !unsafe { read_exact(pipe, &mut len_buf) } {
                break;
            }
            let msg_len = u32::from_le_bytes(len_buf) as usize;
            if msg_len == 0 || msg_len > MAX_FRAME_BYTES {
                break;
            }
            let mut payload = vec![0u8; msg_len];
            if !unsafe { read_exact(pipe, &mut payload) } {
                break;
            }
            let (resp_val, exit_now) = match serde_json::from_slice::<RpcRequest>(&payload) {
                Ok(req) => handle_request(req),
                Err(e) => (json!({"ok": false, "error": format!("bad_json: {}", e)}), false),
            };
            let resp_bytes = serde_json::to_vec(&resp_val).unwrap_or_else(|_| b"{\"ok\":false}".to_vec());
            let resp_len = (resp_bytes.len() as u32).to_le_bytes();
            if !unsafe { write_all(pipe, &resp_len) && write_all(pipe, &resp_bytes) } {
                break;
            }
            unsafe { win32::FlushFileBuffers(pipe) };
            if exit_now {
                should_exit = true;
                break;
            }
        }

        unsafe {
            win32::DisconnectNamedPipe(pipe);
            win32::CloseHandle(pipe);
        }
        if should_exit {
            break;
        }
        // 客户端异常断连（未发 Shutdown）时自动清空 H3 静音表，防止受管 AI 永久瘫痪
        ai_mask_clear_all();
    }

    let hmod = SELF_MODULE.load(Ordering::Acquire) as win32::HModule;
    if !hmod.is_null() {
        unsafe { win32::FreeLibraryAndExitThread(hmod, 0) };
    }
    0
}

#[no_mangle]
pub extern "system" fn DllMain(
    h_module: win32::HModule,
    ul_reason_for_call: u32,
    lp_reserved: *mut c_void,
) -> win32::Bool {
    match ul_reason_for_call {
        win32::DLL_PROCESS_ATTACH => {
            SELF_MODULE.store(h_module as u64, Ordering::Release);
            SHUTDOWN_REQ.store(false, Ordering::Release);
            unsafe {
                win32::DisableThreadLibraryCalls(h_module);
                let th = win32::CreateThread(
                    ptr::null_mut(),
                    0,
                    pipe_worker_thread,
                    ptr::null_mut(),
                    0,
                    ptr::null_mut(),
                );
                if !th.is_null() {
                    win32::CloseHandle(th);
                }
            }
            1
        }
        win32::DLL_PROCESS_DETACH => {
            SHUTDOWN_REQ.store(true, Ordering::Release);
            // Windows Loader Lock 保护：进程终止（lp_reserved != NULL）时其他线程已被冻结，
            // 严禁在 DllMain 中等锁或 Sleep 等待在途计数；仅在显式 FreeLibrary 且 Hook 未卸时清理。
            if lp_reserved.is_null() {
                uninstall_all_hooks();
            }
            1
        }
        _ => 1,
    }
}
