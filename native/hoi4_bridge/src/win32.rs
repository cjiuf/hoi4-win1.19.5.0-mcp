//! 极简 Win32 FFI 绑定（零外部 windows-sys 依赖，适配 windows-gnu/msvc 工具链）。

use std::ffi::c_void;

pub type Handle = *mut c_void;
pub type HModule = *mut c_void;
pub type Bool = i32;

pub const INVALID_HANDLE_VALUE: Handle = -1isize as Handle;
pub const DLL_PROCESS_ATTACH: u32 = 1;
pub const DLL_PROCESS_DETACH: u32 = 0;

pub const PAGE_EXECUTE_READ: u32 = 0x20;
pub const PAGE_EXECUTE_READWRITE: u32 = 0x40;
pub const MEM_COMMIT: u32 = 0x1000;
pub const MEM_RESERVE: u32 = 0x2000;
pub const MEM_RELEASE: u32 = 0x8000;

pub const PIPE_ACCESS_DUPLEX: u32 = 0x00000003;
pub const PIPE_TYPE_BYTE: u32 = 0x00000000;
pub const PIPE_READMODE_BYTE: u32 = 0x00000000;
pub const PIPE_WAIT: u32 = 0x00000000;
pub const ERROR_PIPE_CONNECTED: u32 = 535;

#[link(name = "kernel32")]
extern "system" {
    pub fn GetCurrentProcess() -> Handle;
    pub fn GetCurrentProcessId() -> u32;
    pub fn GetModuleHandleW(lp_module_name: *const u16) -> HModule;
    pub fn DisableThreadLibraryCalls(h_lib_module: HModule) -> Bool;
    pub fn CreateThread(
        lp_thread_attributes: *mut c_void,
        dw_stack_size: usize,
        lp_start_address: extern "system" fn(*mut c_void) -> u32,
        lp_parameter: *mut c_void,
        dw_creation_flags: u32,
        lp_thread_id: *mut u32,
    ) -> Handle;
    pub fn FreeLibraryAndExitThread(h_lib_module: HModule, dw_exit_code: u32) -> !;
    pub fn VirtualProtect(
        lp_address: *mut c_void,
        dw_size: usize,
        fl_new_protect: u32,
        lpfl_old_protect: *mut u32,
    ) -> Bool;
    pub fn VirtualAlloc(
        lp_address: *mut c_void,
        dw_size: usize,
        fl_allocation_type: u32,
        fl_protect: u32,
    ) -> *mut c_void;
    pub fn VirtualFree(lp_address: *mut c_void, dw_size: usize, dw_free_type: u32) -> Bool;
    pub fn FlushInstructionCache(
        h_process: Handle,
        lp_base_address: *const c_void,
        dw_size: usize,
    ) -> Bool;
    pub fn CreateNamedPipeW(
        lp_name: *const u16,
        dw_open_mode: u32,
        dw_pipe_mode: u32,
        n_max_instances: u32,
        n_out_buffer_size: u32,
        n_in_buffer_size: u32,
        n_default_time_out: u32,
        lp_security_attributes: *mut c_void,
    ) -> Handle;
    pub fn ConnectNamedPipe(h_named_pipe: Handle, lp_overlapped: *mut c_void) -> Bool;
    pub fn DisconnectNamedPipe(h_named_pipe: Handle) -> Bool;
    pub fn ReadFile(
        h_file: Handle,
        lp_buffer: *mut c_void,
        n_number_of_bytes_to_read: u32,
        lp_number_of_bytes_read: *mut u32,
        lp_overlapped: *mut c_void,
    ) -> Bool;
    pub fn WriteFile(
        h_file: Handle,
        lp_buffer: *const c_void,
        n_number_of_bytes_to_write: u32,
        lp_number_of_bytes_written: *mut u32,
        lp_overlapped: *mut c_void,
    ) -> Bool;
    pub fn FlushFileBuffers(h_file: Handle) -> Bool;
    pub fn CloseHandle(h_object: Handle) -> Bool;
    pub fn GetLastError() -> u32;
    pub fn Sleep(dw_milliseconds: u32);
}

/// 将 UTF-8 字符串编码为以 NUL 结尾的 UTF-16 缓冲区。
pub fn to_wide_null(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

/// 读取当前主模块 PE 头的 `(image_base, timestamp, size_of_image)`。
pub unsafe fn read_main_pe_fingerprint() -> Result<(u64, u32, u32), &'static str> {
    let base = GetModuleHandleW(std::ptr::null()) as usize;
    if base == 0 {
        return Err("GetModuleHandleW(NULL) returned 0");
    }
    let dos_magic = *(base as *const u16);
    if dos_magic != 0x5A4D {
        return Err("invalid DOS MZ header");
    }
    let e_lfanew = *((base + 0x3C) as *const u32) as usize;
    let nt = base + e_lfanew;
    let pe_sig = *(nt as *const u32);
    if pe_sig != 0x0000_4550 {
        return Err("invalid PE signature");
    }
    let timestamp = *((nt + 4 + 4) as *const u32);
    let size_of_image = *((nt + 24 + 0x38) as *const u32);
    Ok((base as u64, timestamp, size_of_image))
}
