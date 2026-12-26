"""Win32 进程/模块/内存枚举结构体定义、常量与线程局部预分配读缓冲槽。"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt

k32 = ctypes.WinDLL("kernel32", use_last_error=True)

TH32CS_SNAPPROCESS = 0x00000002
TH32CS_SNAPMODULE = 0x00000008
TH32CS_SNAPMODULE32 = 0x00000010
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_VM_OPERATION = 0x0008
PROCESS_VM_READ = 0x0010
PROCESS_VM_WRITE = 0x0020

MEM_COMMIT = 0x1000
MEM_IMAGE = 0x1000000
MEM_MAPPED = 0x40000

PAGE_NOACCESS = 0x01
PAGE_READONLY = 0x02
PAGE_READWRITE = 0x04
PAGE_WRITECOPY = 0x08
PAGE_EXECUTE = 0x10
PAGE_EXECUTE_READ = 0x20
PAGE_EXECUTE_READWRITE = 0x40
PAGE_EXECUTE_WRITECOPY = 0x80
PAGE_GUARD = 0x100

ERROR_PARTIAL_COPY = 299
ERROR_ACCESS_DENIED = 5
MAX_USER_ADDR = 0x7FFFFFFFFFFF


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD),
        ("cntUsage", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wt.DWORD),
        ("cntThreads", wt.DWORD),
        ("th32ParentProcessID", wt.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wt.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


class MODULEENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD),
        ("th32ModuleID", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("GlblcntUsage", wt.DWORD),
        ("ProccntUsage", wt.DWORD),
        ("modBaseAddr", ctypes.POINTER(ctypes.c_byte)),
        ("modBaseSize", wt.DWORD),
        ("hModule", wt.HMODULE),
        ("szModule", ctypes.c_wchar * 256),
        ("szExePath", ctypes.c_wchar * 260),
    ]


class MEMORY_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p),
        ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", wt.DWORD),
        ("__alignment1", wt.DWORD),
        ("RegionSize", ctypes.c_size_t),
        ("State", wt.DWORD),
        ("Protect", wt.DWORD),
        ("Type", wt.DWORD),
        ("__alignment2", wt.DWORD),
    ]


k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
k32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
k32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
k32.Module32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
k32.Module32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
k32.OpenProcess.restype = wt.HANDLE
k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
k32.CloseHandle.argtypes = [wt.HANDLE]
k32.ReadProcessMemory.argtypes = [
    wt.HANDLE, ctypes.c_uint64, wt.LPVOID, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t),
]
k32.WriteProcessMemory.argtypes = [
    wt.HANDLE, wt.LPVOID, wt.LPCVOID, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t),
]
k32.VirtualQueryEx.argtypes = [
    wt.HANDLE, wt.LPCVOID, ctypes.POINTER(MEMORY_BASIC_INFORMATION), ctypes.c_size_t,
]
k32.VirtualQueryEx.restype = ctypes.c_size_t

_RPM = k32.ReadProcessMemory
_GET_LAST_ERR = ctypes.get_last_error


def win_err(msg: str):
    return ctypes.WinError(ctypes.get_last_error(), msg)


def find_pid(name="hoi4.exe"):
    """按映像名（忽略大小写）查找首个匹配进程 PID，同时兼容裸名 'hoi4'。"""
    want = {name.lower(), name.lower() + ".exe"}
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE_VALUE:
        return None
    try:
        e = PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(e)
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            if e.szExeFile.lower() in want:
                return int(e.th32ProcessID)
            ok = k32.Process32NextW(snap, ctypes.byref(e))
        return None
    finally:
        k32.CloseHandle(snap)


def list_modules(pid: int) -> list:
    """枚举指定进程的 `[(base, size, exe_name, full_path)]` 模块列表。"""
    out = []
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, pid)
    if snap == INVALID_HANDLE_VALUE:
        return out
    try:
        m = MODULEENTRY32W()
        m.dwSize = ctypes.sizeof(m)
        ok = k32.Module32FirstW(snap, ctypes.byref(m))
        while ok:
            out.append((
                int(ctypes.cast(m.modBaseAddr, ctypes.c_void_p).value or 0),
                int(m.modBaseSize), m.szModule, m.szExePath,
            ))
            ok = k32.Module32NextW(snap, ctypes.byref(m))
    finally:
        k32.CloseHandle(snap)
    return out


def protect_to_perms(protect: int) -> str:
    """将 Windows 页保护位映射为统一的 'rwx' 权限串。"""
    if protect & PAGE_GUARD:
        return "---g"
    p = protect & 0xFF
    readable = p in (
        PAGE_READONLY, PAGE_READWRITE, PAGE_WRITECOPY,
        PAGE_EXECUTE_READ, PAGE_EXECUTE_READWRITE, PAGE_EXECUTE_WRITECOPY,
    )
    writable = p in (PAGE_READWRITE, PAGE_WRITECOPY, PAGE_EXECUTE_READWRITE, PAGE_EXECUTE_WRITECOPY)
    executable = p in (PAGE_EXECUTE, PAGE_EXECUTE_READ, PAGE_EXECUTE_READWRITE, PAGE_EXECUTE_WRITECOPY)
    return ("r" if readable else "-") + ("w" if writable else "-") + ("x" if executable else "-")


class _TlsReadState:
    """线程局部预分配读缓冲与标量槽，零堆分配供 Backend 复用。"""
    __slots__ = (
        "n", "n_ref", "buf64", "buf64_ref",
        "u8", "u8_ref", "u16", "u16_ref",
        "u32", "u32_ref", "i32", "i32_ref",
        "u64", "u64_ref", "i64", "i64_ref",
        "f32", "f32_ref", "f64", "f64_ref",
    )

    def __init__(self):
        self.n = ctypes.c_size_t(0)
        self.n_ref = ctypes.byref(self.n)
        self.buf64 = (ctypes.c_char * 64)()
        self.buf64_ref = ctypes.byref(self.buf64)
        self.u8 = ctypes.c_uint8(0)
        self.u8_ref = ctypes.byref(self.u8)
        self.u16 = ctypes.c_uint16(0)
        self.u16_ref = ctypes.byref(self.u16)
        self.u32 = ctypes.c_uint32(0)
        self.u32_ref = ctypes.byref(self.u32)
        self.i32 = ctypes.c_int32(0)
        self.i32_ref = ctypes.byref(self.i32)
        self.u64 = ctypes.c_uint64(0)
        self.u64_ref = ctypes.byref(self.u64)
        self.i64 = ctypes.c_int64(0)
        self.i64_ref = ctypes.byref(self.i64)
        self.f32 = ctypes.c_float(0.0)
        self.f32_ref = ctypes.byref(self.f32)
        self.f64 = ctypes.c_double(0.0)
        self.f64_ref = ctypes.byref(self.f64)
