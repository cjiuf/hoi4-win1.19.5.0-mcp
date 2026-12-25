# -*- coding: utf-8 -*-
"""Windows 注入器 Win32 ctypes 原语与进程/窗口/线程枚举辅助（拆解自 winject.py）。"""
import ctypes
import ctypes.wintypes as wt
import struct
import subprocess
import sys
import time

# Win32 进程/线程/内存与 AMD64 CONTEXT 常量
TH32CS_SNAPTHREAD = 0x00000004
TH32CS_SNAPMODULE = 0x00000008
TH32CS_SNAPMODULE32 = 0x00000010

THREAD_SUSPEND_RESUME = 0x0002
THREAD_GET_CONTEXT = 0x0008
THREAD_SET_CONTEXT = 0x0010
THREAD_QUERY_INFORMATION = 0x0040
THREAD_RIGHTS = (
    THREAD_SUSPEND_RESUME | THREAD_GET_CONTEXT | THREAD_SET_CONTEXT | THREAD_QUERY_INFORMATION
)

PROCESS_ALL = 0x1F0FFF
MEM_COMMIT = 0x1000
MEM_RESERVE = 0x2000
MEM_RELEASE = 0x8000

CONTEXT_AMD64 = 1 << 20
CONTEXT_FULL = CONTEXT_AMD64 | 0x1 | 0x2 | 0x8
CONTEXT_ALL = CONTEXT_FULL | 0x4 | 0x10

CTX_SIZE = 0x4D0
OFF_FLAGS = 0x30
OFF_RAX, OFF_RCX, OFF_RDX, OFF_R8, OFF_R9 = 0x78, 0x80, 0x88, 0xB8, 0xC0
OFF_RSP, OFF_RIP = 0x98, 0xF8
ARG_REGS = (OFF_RCX, OFF_RDX, OFF_R8, OFF_R9)

_INVALID_HANDLE = 0xFFFFFFFFFFFFFFFF
_SUSPEND_FAILED = 0xFFFFFFFF

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)


class CallError(RuntimeError):
    """线程劫持远程调用或上下文校验失败异常。"""


class THREADENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ThreadID", wt.DWORD),
        ("th32OwnerProcessID", wt.DWORD), ("tpBasePri", wt.LONG),
        ("tpDeltaPri", wt.LONG), ("dwFlags", wt.DWORD),
    ]


class MODULEENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD), ("th32ModuleID", wt.DWORD), ("th32ProcessID", wt.DWORD),
        ("GlblcntUsage", wt.DWORD), ("ProccntUsage", wt.DWORD),
        ("modBaseAddr", ctypes.c_void_p), ("modBaseSize", wt.DWORD),
        ("hModule", wt.HMODULE), ("szModule", ctypes.c_char * 256),
        ("szExePath", ctypes.c_char * 260),
    ]


WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, ctypes.c_void_p, ctypes.c_void_p)
_P_FILETIME = ctypes.POINTER(wt.FILETIME)
_P_DWORD = ctypes.POINTER(wt.DWORD)
_P_SIZE_T = ctypes.POINTER(ctypes.c_size_t)
_VOID_P = ctypes.c_void_p

# 显式绑定全部 Win32 API 签名，避免 64 位句柄/指针被 ctypes 默认截断为 c_int
for _fn, _args, _res in (
    (user32.GetForegroundWindow, (), _VOID_P),
    (user32.SetForegroundWindow, (_VOID_P,), wt.BOOL),
    (user32.ShowWindow, (_VOID_P, ctypes.c_int), wt.BOOL),
    (user32.EnumWindows, (WNDENUMPROC, _VOID_P), wt.BOOL),
    (user32.GetWindowThreadProcessId, (_VOID_P, _P_DWORD), wt.DWORD),
    (user32.GetWindowTextLengthW, (_VOID_P,), ctypes.c_int),
    (user32.GetWindowTextW, (_VOID_P, ctypes.c_wchar_p, ctypes.c_int), ctypes.c_int),
    (k32.OpenProcess, (wt.DWORD, wt.BOOL, wt.DWORD), _VOID_P),
    (k32.GetProcessTimes, (_VOID_P, _P_FILETIME, _P_FILETIME, _P_FILETIME, _P_FILETIME), wt.BOOL),
    (k32.OpenThread, (wt.DWORD, wt.BOOL, wt.DWORD), _VOID_P),
    (k32.SuspendThread, (_VOID_P,), wt.DWORD),
    (k32.ResumeThread, (_VOID_P,), wt.DWORD),
    (k32.GetThreadContext, (_VOID_P, _VOID_P), wt.BOOL),
    (k32.SetThreadContext, (_VOID_P, _VOID_P), wt.BOOL),
    (k32.VirtualAllocEx, (_VOID_P, _VOID_P, ctypes.c_size_t, wt.DWORD, wt.DWORD), _VOID_P),
    (k32.VirtualProtectEx, (_VOID_P, _VOID_P, ctypes.c_size_t, wt.DWORD, _P_DWORD), wt.BOOL),
    (k32.VirtualFreeEx, (_VOID_P, _VOID_P, ctypes.c_size_t, wt.DWORD), wt.BOOL),
    (k32.WriteProcessMemory, (_VOID_P, _VOID_P, _VOID_P, ctypes.c_size_t, _P_SIZE_T), wt.BOOL),
    (k32.ReadProcessMemory, (_VOID_P, _VOID_P, _VOID_P, ctypes.c_size_t, _P_SIZE_T), wt.BOOL),
    (k32.FlushInstructionCache, (_VOID_P, _VOID_P, ctypes.c_size_t), wt.BOOL),
    (k32.CreateToolhelp32Snapshot, (wt.DWORD, wt.DWORD), _VOID_P),
    (k32.Thread32First, (_VOID_P, ctypes.POINTER(THREADENTRY32)), wt.BOOL),
    (k32.Thread32Next, (_VOID_P, ctypes.POINTER(THREADENTRY32)), wt.BOOL),
    (k32.Module32First, (_VOID_P, ctypes.POINTER(MODULEENTRY32)), wt.BOOL),
    (k32.Module32Next, (_VOID_P, ctypes.POINTER(MODULEENTRY32)), wt.BOOL),
    (k32.GetThreadTimes, (_VOID_P, _P_FILETIME, _P_FILETIME, _P_FILETIME, _P_FILETIME), wt.BOOL),
    (k32.CloseHandle, (_VOID_P,), wt.BOOL),
):
    _fn.argtypes = _args
    _fn.restype = _res


def _facade_api(name, default):
    """优先读取 winject 门面上的属性，保证测试对 `winject.k32` / `user32` 的猴补丁透传。"""
    for mod_name in ("process.winject", "calling.process.winject", "winject"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, name):
            return getattr(mod, name)
    return default


def _check(ok, what):
    """校验 Win32 API 返回值，失败时附带 GetLastError 抛出 CallError。"""
    if not ok:
        raise CallError("%s failed, GetLastError=%d" % (what, ctypes.get_last_error()))


def _ft(ft):
    """将 Win32 FILETIME 结构体拼接为 64 位 100ns 时间戳整数。"""
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


def list_threads(pid):
    """枚举目标进程当前的全部线程 ID。"""
    api = _facade_api("k32", k32)
    snap = api.CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0)
    if not snap or snap == _INVALID_HANDLE:
        raise CallError("CreateToolhelp32Snapshot(t) failed")
    out = []
    try:
        te = THREADENTRY32()
        te.dwSize = ctypes.sizeof(THREADENTRY32)
        ok = api.Thread32First(snap, ctypes.byref(te))
        while ok:
            if te.th32OwnerProcessID == pid:
                out.append(te.th32ThreadID)
            ok = api.Thread32Next(snap, ctypes.byref(te))
    finally:
        api.CloseHandle(snap)
    return out


def window_threads(pid):
    """返回属于 `pid` 的所有顶层窗口 `(tid, title)` 列表。"""
    u32 = _facade_api("user32", user32)
    out = []

    def cb(h, _):
        p = wt.DWORD()
        t = u32.GetWindowThreadProcessId(_VOID_P(h), ctypes.byref(p))
        if p.value == pid:
            n = u32.GetWindowTextLengthW(_VOID_P(h))
            buf = ctypes.create_unicode_buffer(n + 1)
            u32.GetWindowTextW(_VOID_P(h), buf, n + 1)
            out.append((t, buf.value))
        return True

    u32.EnumWindows(WNDENUMPROC(cb), 0)
    return out


def main_thread(pid):
    """返回拥有游戏主窗口的渲染/主线程 ID。"""
    cands = window_threads(pid)
    for t, title in cands:
        if "hearts of iron" in title.lower():
            return t
    return cands[0][0] if cands else None


def game_window(pid):
    """返回游戏顶层窗口句柄 HWND，未找到则返回 None。"""
    u32 = _facade_api("user32", user32)
    found = []

    def cb(h, _):
        p = wt.DWORD()
        u32.GetWindowThreadProcessId(_VOID_P(h), ctypes.byref(p))
        if p.value == pid:
            n = u32.GetWindowTextLengthW(_VOID_P(h))
            buf = ctypes.create_unicode_buffer(n + 1)
            u32.GetWindowTextW(_VOID_P(h), buf, n + 1)
            if "hearts of iron" in buf.value.lower():
                found.append(h)
                return False
        return True

    u32.EnumWindows(WNDENUMPROC(cb), 0)
    return found[0] if found else None


def focus_game(pid, settle=0.45):
    """将游戏窗口置前并等待稳定，避免劫持处于 D3D 设备丢失恢复中的渲染线程。"""
    u32 = _facade_api("user32", user32)
    hwnd = _facade_api("game_window", game_window)(pid)
    if not hwnd:
        return False
    if u32.GetForegroundWindow() == hwnd:
        return True
    u32.ShowWindow(_VOID_P(hwnd), 9)
    u32.SetForegroundWindow(_VOID_P(hwnd))
    time.sleep(settle)
    return u32.GetForegroundWindow() == hwnd


def module_base(pid, name):
    """查询目标进程中指定模块的基址，未命中返回 None。"""
    api = _facade_api("k32", k32)
    snap = api.CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, pid)
    if not snap or snap == _INVALID_HANDLE:
        return None
    try:
        me = MODULEENTRY32()
        me.dwSize = ctypes.sizeof(MODULEENTRY32)
        ok = api.Module32First(snap, ctypes.byref(me))
        while ok:
            if me.szModule.decode("latin-1").lower() == name.lower():
                return me.modBaseAddr
            ok = api.Module32Next(snap, ctypes.byref(me))
    finally:
        api.CloseHandle(snap)
    return None


def pick_idle_thread(pid, inj, image_base=None, image_size=0, skip=(), default_image_size=0):
    """筛选当前 RIP 停泊在游戏主模块镜像之外的空闲/等待线程。"""
    api = _facade_api("k32", k32)
    if image_base is None:
        image_base = module_base(pid, "hoi4.exe")
    limit = image_base + (image_size or default_image_size)
    out = []
    for tid in sorted(list_threads(pid)):
        if tid in skip:
            continue
        h = api.OpenThread(THREAD_GET_CONTEXT | THREAD_SUSPEND_RESUME, False, tid)
        if not h:
            continue
        try:
            rip = inj._get_ctx(h).get(OFF_RIP)
        finally:
            api.CloseHandle(h)
        if not (image_base <= rip < limit):
            out.append((tid, rip))
    return out


class _Ctx:
    """16 字节对齐的 AMD64 CONTEXT 缓冲区封装。"""

    def __init__(self, copy_from=None):
        self.raw = ctypes.create_string_buffer(CTX_SIZE + 16)
        self.addr = (ctypes.addressof(self.raw) + 15) & ~15
        self.base = ctypes.addressof(self.raw)
        if copy_from is not None:
            ctypes.memmove(self.addr, copy_from, CTX_SIZE)
        else:
            ctypes.memset(self.addr, 0, CTX_SIZE)

    def off(self, o):
        return self.addr - self.base + o

    def get(self, o):
        return struct.unpack_from("<Q", self.raw, self.off(o))[0]

    def set(self, o, v):
        struct.pack_into("<Q", self.raw, self.off(o), v & 0xFFFFFFFFFFFFFFFF)

    def ptr(self):
        return _VOID_P(self.addr)


def _proc_start_time(pid):
    """获取进程创建时间（秒，来自 FILETIME），用于防止 PID 复用误恢复。"""
    api = _facade_api("k32", k32)
    h = api.OpenProcess(0x1000, False, int(pid))
    if not h:
        return None
    try:
        c, e, k, u = (wt.FILETIME(), wt.FILETIME(), wt.FILETIME(), wt.FILETIME())
        if not api.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e),
                                   ctypes.byref(k), ctypes.byref(u)):
            return None
        return _ft(c) / 1e7
    finally:
        api.CloseHandle(h)


def find_pid(name="hoi4.exe"):
    """按进程镜像名查询首个匹配进程的 PID，未找到返回 None。"""
    out = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq %s" % name, "/FO", "CSV", "/NH"],
        capture_output=True, text=True,
    ).stdout
    for line in out.splitlines():
        parts = [x.strip('"') for x in line.split('","')]
        if len(parts) > 1 and parts[0].lower() == name.lower():
            return int(parts[1])
    return None
