"""Windows 进程内存读写后端与线程劫持注入器封装（ReadProcessMemory / VirtualQueryEx）。

Win32 结构体原型、常量、进程/模块枚举及线程局部读缓冲已下沉至 `_win32_types.py`，
本模块保留 `Backend`、`Injector`、`CallError` 与全部历史符号导出。
"""
from __future__ import annotations

import bisect
import ctypes
import os
import threading

try:
    from . import _win32_types as _WT
    from . import winject as _winject
except ImportError:
    import _win32_types as _WT
    import winject as _winject

k32 = _WT.k32
TH32CS_SNAPPROCESS = _WT.TH32CS_SNAPPROCESS
TH32CS_SNAPMODULE = _WT.TH32CS_SNAPMODULE
TH32CS_SNAPMODULE32 = _WT.TH32CS_SNAPMODULE32
INVALID_HANDLE_VALUE = _WT.INVALID_HANDLE_VALUE
PROCESS_QUERY_INFORMATION = _WT.PROCESS_QUERY_INFORMATION
PROCESS_QUERY_LIMITED_INFORMATION = _WT.PROCESS_QUERY_LIMITED_INFORMATION
PROCESS_VM_OPERATION = _WT.PROCESS_VM_OPERATION
PROCESS_VM_READ = _WT.PROCESS_VM_READ
PROCESS_VM_WRITE = _WT.PROCESS_VM_WRITE
MEM_COMMIT = _WT.MEM_COMMIT
MEM_IMAGE = _WT.MEM_IMAGE
MEM_MAPPED = _WT.MEM_MAPPED
PAGE_NOACCESS = _WT.PAGE_NOACCESS
PAGE_READONLY = _WT.PAGE_READONLY
PAGE_READWRITE = _WT.PAGE_READWRITE
PAGE_WRITECOPY = _WT.PAGE_WRITECOPY
PAGE_EXECUTE = _WT.PAGE_EXECUTE
PAGE_EXECUTE_READ = _WT.PAGE_EXECUTE_READ
PAGE_EXECUTE_READWRITE = _WT.PAGE_EXECUTE_READWRITE
PAGE_EXECUTE_WRITECOPY = _WT.PAGE_EXECUTE_WRITECOPY
PAGE_GUARD = _WT.PAGE_GUARD
ERROR_PARTIAL_COPY = _WT.ERROR_PARTIAL_COPY
ERROR_ACCESS_DENIED = _WT.ERROR_ACCESS_DENIED
MAX_USER_ADDR = _WT.MAX_USER_ADDR

PROCESSENTRY32W = _WT.PROCESSENTRY32W
MODULEENTRY32W = _WT.MODULEENTRY32W
MEMORY_BASIC_INFORMATION = _WT.MEMORY_BASIC_INFORMATION
_TlsReadState = _WT._TlsReadState
_RPM = _WT._RPM
_GET_LAST_ERR = _WT._GET_LAST_ERR
_err = _WT.win_err
find_pid = _WT.find_pid
_modules = _WT.list_modules
_protect_to_perms = _WT.protect_to_perms


class Backend:
    """原始进程内存访问后端（类型化读取辅助位于 mem.Proc）。"""

    def __init__(self, pid=None, exe_name="hoi4.exe"):
        self.exe_name = exe_name
        self.pid = pid or find_pid(exe_name)
        if not self.pid:
            raise RuntimeError("hoi4 process not found (is hoi4.exe running?)")
        self.h = k32.OpenProcess(
            PROCESS_QUERY_INFORMATION | PROCESS_VM_OPERATION | PROCESS_VM_READ | PROCESS_VM_WRITE,
            False, self.pid,
        )
        if not self.h:
            err = ctypes.get_last_error()
            if err == ERROR_ACCESS_DENIED:
                raise RuntimeError(
                    "OpenProcess(PID %d) denied (error 5). Start this Python process as "
                    "Administrator: reading another process needs PROCESS_VM_READ." % self.pid
                )
            raise _err("OpenProcess(PID %d)" % self.pid)
        self.modules = _modules(self.pid)
        self.maps = self._read_maps()
        self.image_base, self.image_size = self._image_info(exe_name)
        self.call_count = 0
        self._tls = threading.local()

    def _tls_bufs(self):
        """线程局部预分配 ctypes 缓冲区与标量槽位，避免热路径高频小读重复堆分配。"""
        st = getattr(self._tls, "s", None)
        if st is None:
            st = _TlsReadState()
            self._tls.s = st
        return st

    def close(self):
        h = getattr(self, "h", None)
        if not h:
            return
        try:
            k32.CloseHandle(h)
        except OSError:
            self.h = None
            return
        self.h = None

    def __del__(self):
        self.close()

    def _read_maps(self):
        out, addr = [], 0
        mbi = MEMORY_BASIC_INFORMATION()
        size = ctypes.sizeof(mbi)
        ranges = sorted((b, b + s, name, path) for b, s, name, path in self.modules)
        starts = [r[0] for r in ranges]
        while addr < MAX_USER_ADDR:
            if not k32.VirtualQueryEx(self.h, ctypes.c_void_p(addr), ctypes.byref(mbi), size):
                break
            base = int(mbi.BaseAddress or 0)
            rsize = int(mbi.RegionSize or 0)
            if rsize <= 0:
                break
            if mbi.State == MEM_COMMIT:
                path = ""
                idx = bisect.bisect_right(starts, base) - 1
                if idx >= 0:
                    mb, me, name, mpath = ranges[idx]
                    if mb <= base < me:
                        path = mpath or name
                out.append(dict(
                    start=base, end=base + rsize, perms=_protect_to_perms(mbi.Protect),
                    fileoff=0, path=path, type=int(mbi.Type), alloc=int(mbi.AllocationBase or 0),
                ))
            addr = base + rsize
        return out

    def _image_info(self, exe_name):
        want = {exe_name.lower(), exe_name.lower() + ".exe"}
        for base, size, name, path in self.modules:
            if name.lower() in want or os.path.basename(path).lower() in want:
                return base, size
        if self.modules:
            return self.modules[0][0], self.modules[0][1]
        raise RuntimeError("no module list for pid %d (try running as Administrator)" % self.pid)

    def _image_base(self, exe_name):
        return self._image_info(exe_name)[0]

    def refresh_maps(self):
        """重新扫描已提交内存区域以纳入对局运行期间新分配的堆区。"""
        try:
            self.modules = _modules(self.pid)
            self.maps = self._read_maps()
            self.image_base, self.image_size = self._image_info(self.exe_name)
        except (OSError, RuntimeError):
            return self.maps
        return self.maps

    def regions(self):
        return self.maps

    def read(self, addr, size):
        if size <= 0:
            return b""
        st = self._tls_bufs()
        if size <= 64:
            ok = _RPM(self.h, addr, st.buf64_ref, size, st.n_ref)
            got = st.n.value
            if ok or (_GET_LAST_ERR() == ERROR_PARTIAL_COPY and got):
                return st.buf64[:got]
            raise OSError(_GET_LAST_ERR(), "read %#x+%d" % (addr, size))
        buf = ctypes.create_string_buffer(size)
        ok = _RPM(self.h, addr, buf, size, st.n_ref)
        got = st.n.value
        if ok or (_GET_LAST_ERR() == ERROR_PARTIAL_COPY and got):
            return buf.raw[:got]
        raise OSError(_GET_LAST_ERR(), "read %#x+%d" % (addr, size))

    def _read_scalar(self, addr, slot_name: str, ref_name: str, nbytes: int):
        st = self._tls_bufs()
        if not _RPM(self.h, addr, getattr(st, ref_name), nbytes, st.n_ref) or st.n.value < nbytes:
            raise OSError(_GET_LAST_ERR() or ERROR_PARTIAL_COPY, "read %#x+%d" % (addr, nbytes))
        return getattr(st, slot_name).value

    def read_u8(self, addr):
        return self._read_scalar(addr, "u8", "u8_ref", 1)

    def read_u16(self, addr):
        return self._read_scalar(addr, "u16", "u16_ref", 2)

    def read_u32(self, addr):
        return self._read_scalar(addr, "u32", "u32_ref", 4)

    def read_i32(self, addr):
        return self._read_scalar(addr, "i32", "i32_ref", 4)

    def read_u64(self, addr):
        return self._read_scalar(addr, "u64", "u64_ref", 8)

    def read_i64(self, addr):
        return self._read_scalar(addr, "i64", "i64_ref", 8)

    def read_f32(self, addr):
        return self._read_scalar(addr, "f32", "f32_ref", 4)

    def read_f64(self, addr):
        return self._read_scalar(addr, "f64", "f64_ref", 8)

    def read_into(self, addr, buf, size=None):
        """直接读入可写缓冲区（bytearray / memoryview），零额外分配。"""
        n_req = len(buf) if size is None else int(size)
        if n_req <= 0:
            return 0
        if n_req > len(buf):
            raise ValueError("size %d exceeds buffer len %d" % (n_req, len(buf)))
        st = self._tls_bufs()
        dst = ctypes.byref(ctypes.c_char.from_buffer(buf))
        ok = _RPM(self.h, addr, dst, n_req, st.n_ref)
        got = int(st.n.value)
        if ok or (_GET_LAST_ERR() == ERROR_PARTIAL_COPY and got):
            return got
        raise OSError(_GET_LAST_ERR(), "read %#x+%d" % (addr, n_req))

    def write(self, addr, data):
        buf = ctypes.create_string_buffer(bytes(data), len(data))
        n = ctypes.c_size_t(0)
        ok = k32.WriteProcessMemory(self.h, ctypes.c_void_p(addr), buf, len(data), ctypes.byref(n))
        if not ok:
            raise OSError(ctypes.get_last_error(), "write %#x+%d" % (addr, len(data)))
        return n.value


CallError = _winject.CallError


class Injector(_winject.Injector):
    """线程劫持远程调用注入器封装（核心实现见 calling/process/winject.py）。"""

    def __init__(self, proc, scratch_size=0x2000):
        super().__init__(proc.pid)
        self.p = proc
        self.base = getattr(proc, "base", 0) or 0
        self.text = None

    def attach(self):
        super().attach()
        return []

    def detach(self):
        super().detach()

    def where(self):
        return "windows: thread hijack (tid %s)" % self.last_tid

    def getregs(self, tid=None):
        raise CallError("windows backend: getregs not implemented yet")

    def setregs(self, r, tid=None):
        raise CallError("windows backend: setregs not implemented yet")

    def getfpregs(self, tid=None):
        raise CallError("windows backend: getfpregs not implemented yet")

    def setfpregs(self, raw, tid=None):
        raise CallError("windows backend: setfpregs not implemented yet")

    def call(self, func_addr, args=(), scratch_writer=None, timeout=5.0, xmm_zero=True):
        if scratch_writer is not None:
            raise CallError(
                "windows backend: scratch_writer is not supported in Injector.call; "
                "allocate via cmdwin.alloc/winject payload instead"
            )
        res = super().call(func_addr, args, timeout=timeout)
        be = getattr(self.p, "be", None)
        if be is not None and hasattr(be, "call_count"):
            be.call_count += 1
        return res


if __name__ == "__main__":
    import sys
    import time as _t

    print("platform :", sys.platform)
    pid = find_pid(os.environ.get("HOI4_EXE") or "hoi4.exe")
    print("pid      :", pid)
    if not pid:
        raise SystemExit("hoi4.exe not running")

    b = Backend(pid)
    print("image_base: %#x" % b.image_base)
    print("modules  :", len(b.modules))
    print("regions  :", len(b.maps), "committed")
    hdr = b.read(b.image_base, 0x40)
    print("MZ       :", hdr[:2], "| PE offset:", hex(int.from_bytes(hdr[0x3C:0x40], "little")))
    if hdr[:2] != b"MZ":
        raise SystemExit("image_base does not point at a PE header")

    big = max((m for m in b.maps if "r" in m["perms"]), key=lambda m: m["end"] - m["start"])
    t0, n, addr = _t.time(), 0, big["start"]
    while addr < big["end"] and n < (64 << 20):
        chunk = min(1 << 20, big["end"] - addr)
        try:
            n += len(b.read(addr, chunk))
        except OSError:
            break
        addr += chunk
    dt = _t.time() - t0
    print("read     : %.1f MB in %.3fs (%.1f MB/s)" % (n / 1e6, dt, n / 1e6 / max(dt, 1e-9)))
    print("OK - read path works")
