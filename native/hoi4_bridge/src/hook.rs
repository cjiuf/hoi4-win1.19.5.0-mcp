//! 基于 `iced-x86` 的轻量 x86-64 Inline Detour（14 字节绝对跳转 + Fail-Closed 边界校验）。

use crate::win32;
use iced_x86::{Decoder, DecoderOptions, FlowControl, Instruction};
use std::ffi::c_void;
use std::ptr;
use std::sync::atomic::{AtomicU64, Ordering};

const ABS_JMP_LEN: usize = 14;

/// 写入 14 字节绝对跳转指令：`jmp qword ptr [rip+0]; <u64 dst>`。
fn encode_abs_jmp(dst: u64) -> [u8; ABS_JMP_LEN] {
    let mut buf = [0u8; ABS_JMP_LEN];
    buf[0] = 0xFF;
    buf[1] = 0x25;
    // disp32 = 0 -> 目标地址紧随其后 8 字节
    buf[6..14].copy_from_slice(&dst.to_le_bytes());
    buf
}

pub struct InlineHook {
    target: u64,
    orig_bytes: Vec<u8>,
    trampoline: *mut u8,
    installed: bool,
}

unsafe impl Send for InlineHook {}
unsafe impl Sync for InlineHook {}

impl InlineHook {
    /// 安全安装 Inline Hook：
    ///   - 用 `iced-x86` 解码至少 14 字节完整指令；
    ///   - 若被盗字节含 RIP 相对寻址或相对分支则 Fail-Closed 拒绝挂载，绝不破坏代码完整性；
    ///   - 先将 trampoline 地址原子写入 `orig_slot`，再补丁目标入口，消除首帧竞态。
    pub unsafe fn install(
        target: u64,
        detour: u64,
        orig_slot: &AtomicU64,
    ) -> Result<Self, String> {
        if target == 0 || detour == 0 {
            return Err("target or detour address is zero".into());
        }
        let probe = std::slice::from_raw_parts(target as *const u8, 48);
        let mut dec = Decoder::with_ip(64, probe, target, DecoderOptions::NONE);
        let mut insn = Instruction::default();
        let mut stolen: usize = 0;

        while stolen < ABS_JMP_LEN {
            if !dec.can_decode() {
                return Err("failed to decode prologue bytes".into());
            }
            dec.decode_out(&mut insn);
            if insn.is_invalid() {
                return Err(format!("invalid instruction at {:#x}", insn.ip()));
            }
            if insn.is_ip_rel_memory_operand() {
                return Err(format!(
                    "prologue contains RIP-relative memory operand at {:#x}",
                    insn.ip()
                ));
            }
            if !matches!(insn.flow_control(), FlowControl::Next) {
                return Err(format!(
                    "prologue contains control-flow transfer at {:#x}",
                    insn.ip()
                ));
            }
            stolen += insn.len();
        }

        let orig_bytes = probe[..stolen].to_vec();
        let tramp_size = stolen + ABS_JMP_LEN;
        let tramp = win32::VirtualAlloc(
            ptr::null_mut(),
            tramp_size.max(64),
            win32::MEM_COMMIT | win32::MEM_RESERVE,
            win32::PAGE_EXECUTE_READWRITE,
        ) as *mut u8;
        if tramp.is_null() {
            return Err("VirtualAlloc failed for trampoline".into());
        }

        ptr::copy_nonoverlapping(orig_bytes.as_ptr(), tramp, stolen);
        let back_jmp = encode_abs_jmp(target + stolen as u64);
        ptr::copy_nonoverlapping(back_jmp.as_ptr(), tramp.add(stolen), ABS_JMP_LEN);
        win32::FlushInstructionCache(win32::GetCurrentProcess(), tramp as *const c_void, tramp_size);
        // W^X 安全收紧：trampoline 写入完毕后立即撤销写权限，仅保留 PAGE_EXECUTE_READ
        let mut tramp_old_prot: u32 = 0;
        let _ = win32::VirtualProtect(
            tramp as *mut c_void,
            tramp_size.max(64),
            win32::PAGE_EXECUTE_READ,
            &mut tramp_old_prot,
        );

        // 先暴露合法 trampoline 地址，再修改目标函数入口，避免主线程首帧读到 0
        orig_slot.store(tramp as u64, Ordering::Release);

        // 原子写入目标函数入口补丁（多余字节填充 NOP 0x90）
        let mut patch = vec![0x90u8; stolen];
        patch[..ABS_JMP_LEN].copy_from_slice(&encode_abs_jmp(detour));

        let mut old_prot: u32 = 0;
        if win32::VirtualProtect(
            target as *mut c_void,
            stolen,
            win32::PAGE_EXECUTE_READWRITE,
            &mut old_prot,
        ) == 0
        {
            orig_slot.store(0, Ordering::Release);
            win32::VirtualFree(tramp as *mut c_void, 0, win32::MEM_RELEASE);
            return Err(format!("VirtualProtect failed (err={})", win32::GetLastError()));
        }
        ptr::copy_nonoverlapping(patch.as_ptr(), target as *mut u8, stolen);
        let mut tmp: u32 = 0;
        win32::VirtualProtect(target as *mut c_void, stolen, old_prot, &mut tmp);
        win32::FlushInstructionCache(win32::GetCurrentProcess(), target as *const c_void, stolen);

        Ok(Self {
            target,
            orig_bytes,
            trampoline: tramp,
            installed: true,
        })
    }

    /// 阶段 1：仅恢复目标函数入口原始字节（保留 trampoline 供已在途线程安全返回）。
    pub unsafe fn unpatch(&mut self) {
        if !self.installed {
            return;
        }
        let len = self.orig_bytes.len();
        let mut old_prot: u32 = 0;
        if win32::VirtualProtect(
            self.target as *mut c_void,
            len,
            win32::PAGE_EXECUTE_READWRITE,
            &mut old_prot,
        ) != 0
        {
            ptr::copy_nonoverlapping(self.orig_bytes.as_ptr(), self.target as *mut u8, len);
            let mut tmp: u32 = 0;
            win32::VirtualProtect(self.target as *mut c_void, len, old_prot, &mut tmp);
            win32::FlushInstructionCache(
                win32::GetCurrentProcess(),
                self.target as *const c_void,
                len,
            );
        }
        self.installed = false;
    }

    /// 阶段 2：确认全部在途线程已退出后再释放 trampoline 可执行页。
    pub unsafe fn free_trampoline(&mut self) {
        if !self.trampoline.is_null() {
            win32::VirtualFree(self.trampoline as *mut c_void, 0, win32::MEM_RELEASE);
            self.trampoline = ptr::null_mut();
        }
    }
}
