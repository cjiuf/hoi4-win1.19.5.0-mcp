# -*- coding: utf-8 -*-
"""Windows x64 线程劫持注入器门面（HOI4 1.19.5.0）。

本模块保留 `Injector`（别名 `WinInjector`）注入调度门面与全量向后兼容符号：
- 纯字节汇编、栈帧对齐、双页内存布局与控制台参数打包位于 `_winject_asm.py`；
- 脏 PID 锁、冻结日志持久化、调用统计归因与 W^X 校验位于 `_winject_state.py`；
- Win32 ctypes 结构绑定与进程/窗口/线程枚举辅助位于 `_winject_win32.py`。
"""
import ctypes
import ctypes.wintypes as wt
import struct
import sys
import time

from . import _winject_asm as _asm
from . import _winject_state as _state
from . import _winject_win32 as _w32

# 重新导出双页分离内存布局常量
PAGE_SIZE = _asm.PAGE_SIZE
CODE_PAGE_SIZE = _asm.CODE_PAGE_SIZE
STUB_OFF = _asm.STUB_OFF
DATA_OFF = _asm.DATA_OFF
RES_OFF = _asm.RES_OFF
FLAG_OFF = _asm.FLAG_OFF
STACK_OFF = _asm.STACK_OFF
STACK_SIZE = _asm.STACK_SIZE
CONTROL_SIZE = _asm.CONTROL_SIZE
PAYLOAD_OFF = _asm.PAYLOAD_OFF
SCRATCH_SIZE = _asm.SCRATCH_SIZE

# 重新导出状态容器与纯状态管理接口（与 _winject_state 共享同一对象引用）
PAGE_READWRITE = _state.PAGE_READWRITE
PAGE_EXECUTE_READ = _state.PAGE_EXECUTE_READ
_default_frozen_file = _state._default_frozen_file
FROZEN_FILE = _state.FROZEN_FILE
clear_frozen = _state.clear_frozen
read_frozen = _state.read_frozen
_DIRTY_PIDS = _state._DIRTY_PIDS
_DIRTY_REASONS = _state._DIRTY_REASONS
_CALL_COUNTS = _state._CALL_COUNTS
_CALL_BREAKDOWN = _state._CALL_BREAKDOWN
_SKIP_CALLER_FILES = _state._SKIP_CALLER_FILES
_infer_caller = _state._infer_caller
call_count = _state.call_count
call_breakdown = _state.call_breakdown
reset_call_count = _state.reset_call_count
clear_dirty = _state.clear_dirty
dirty_status = _state.dirty_status
mark_dirty = _state.mark_dirty
is_dirty = _state.is_dirty
dirty_reason = _state.dirty_reason
validate_wx_prot = _state.validate_wx_prot
wx_code_write_steps = _state.wx_code_write_steps

# 重新导出 Win32 常量、ctypes 句柄、上下文结构与枚举函数
TH32CS_SNAPTHREAD = _w32.TH32CS_SNAPTHREAD
TH32CS_SNAPMODULE = _w32.TH32CS_SNAPMODULE
TH32CS_SNAPMODULE32 = _w32.TH32CS_SNAPMODULE32
THREAD_SUSPEND_RESUME = _w32.THREAD_SUSPEND_RESUME
THREAD_GET_CONTEXT = _w32.THREAD_GET_CONTEXT
THREAD_SET_CONTEXT = _w32.THREAD_SET_CONTEXT
THREAD_QUERY_INFORMATION = _w32.THREAD_QUERY_INFORMATION
THREAD_RIGHTS = _w32.THREAD_RIGHTS
PROCESS_ALL = _w32.PROCESS_ALL
MEM_COMMIT = _w32.MEM_COMMIT
MEM_RESERVE = _w32.MEM_RESERVE
MEM_RELEASE = _w32.MEM_RELEASE
CONTEXT_AMD64 = _w32.CONTEXT_AMD64
CONTEXT_FULL = _w32.CONTEXT_FULL
CONTEXT_ALL = _w32.CONTEXT_ALL
CTX_SIZE = _w32.CTX_SIZE
OFF_FLAGS = _w32.OFF_FLAGS
OFF_RAX, OFF_RCX, OFF_RDX, OFF_R8, OFF_R9 = (
    _w32.OFF_RAX, _w32.OFF_RCX, _w32.OFF_RDX, _w32.OFF_R8, _w32.OFF_R9,
)
OFF_RSP, OFF_RIP = _w32.OFF_RSP, _w32.OFF_RIP
ARG_REGS = _w32.ARG_REGS
_INVALID_HANDLE = _w32._INVALID_HANDLE
_SUSPEND_FAILED = _w32._SUSPEND_FAILED
_DEFAULT_IMAGE_SIZE = 0x38A3000

k32 = _w32.k32
user32 = _w32.user32
CallError = _w32.CallError
THREADENTRY32 = _w32.THREADENTRY32
MODULEENTRY32 = _w32.MODULEENTRY32
WNDENUMPROC = _w32.WNDENUMPROC
_VOID_P = _w32._VOID_P
_check = _w32._check
_ft = _w32._ft
_Ctx = _w32._Ctx
_proc_start_time = _w32._proc_start_time
list_threads = _w32.list_threads
window_threads = _w32.window_threads
main_thread = _w32.main_thread
game_window = _w32.game_window
focus_game = _w32.focus_game
module_base = _w32.module_base
find_pid = _w32.find_pid


def pick_idle_thread(pid, inj, image_base=None, image_size=0, skip=()):
    """筛选当前 RIP 停泊在游戏主模块镜像之外的空闲/等待线程。"""
    return _w32.pick_idle_thread(
        pid, inj, image_base=image_base, image_size=image_size,
        skip=skip, default_image_size=_DEFAULT_IMAGE_SIZE,
    )


def _write_frozen(pid, tids):
    """持久化当前挂起线程列表与目标进程创建时间。"""
    return _state.write_frozen(pid, tids, start_time=_proc_start_time(pid))


def resume_orphans(pid):
    """恢复上一次服务端异常退出前遗留的挂起孤儿线程，并防范 PID 复用。"""
    rec = read_frozen()
    if not rec:
        return {"found": False}
    now = _proc_start_time(pid) if int(rec.get("pid") or 0) == int(pid) else None
    report, tids = _state.evaluate_orphan_record(rec, pid, current_start_time=now)
    if tids is None:
        clear_frozen()
        return report
    resumed, failed = [], []
    for tid in tids:
        h = k32.OpenThread(THREAD_RIGHTS, False, tid)
        if not h:
            failed.append({"tid": tid, "error": "OpenThread failed"})
            continue
        try:
            if k32.ResumeThread(h) == _SUSPEND_FAILED:
                failed.append({"tid": tid, "error": "ResumeThread failed"})
            else:
                resumed.append(tid)
        finally:
            k32.CloseHandle(h)
    report["resumed"] = resumed
    report["failed"] = failed
    clear_frozen()
    return report


class Injector:
    """Windows x64 线程劫持注入器（严格 W^X 双页分离内存模型）。"""

    def __init__(self, pid, tid=None):
        self.pid = pid
        self.tid = tid
        self.h = None
        self.scratch = None
        self.call_count = 0
        self.last_tid = None
        self.dirty = False
        self._code_prot = None
        self.frozen = []
        self._extra_handles = []

    def attach(self):
        """打开目标进程句柄并以 PAGE_READWRITE 分配双页分离 scratch 内存。"""
        if self.h and self.scratch:
            return
        if not self.h:
            self.h = k32.OpenProcess(PROCESS_ALL, False, self.pid)
            if not self.h:
                raise CallError("OpenProcess(%d) failed, GetLastError=%d" %
                                (self.pid, ctypes.get_last_error()))
        if not self.scratch:
            self.scratch = k32.VirtualAllocEx(
                self.h, None, SCRATCH_SIZE, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE
            )
            if not self.scratch:
                err = ctypes.get_last_error()
                k32.CloseHandle(self.h)
                self.h = None
                raise CallError("VirtualAllocEx failed, GetLastError=%d" % err)
            self._code_prot = PAGE_READWRITE

    def _set_code_protect(self, prot):
        """切换 Page 0 代码页保护属性，严格维持 W^X（RW <-> RX，禁止同时可写可执行）。"""
        try:
            valid_prot = _state.validate_wx_prot(prot)
        except ValueError as exc:
            raise CallError(str(exc)) from exc
        old = wt.DWORD(0)
        _check(
            k32.VirtualProtectEx(
                self.h, _VOID_P(self.scratch + STUB_OFF), CODE_PAGE_SIZE,
                valid_prot, ctypes.byref(old),
            ),
            "VirtualProtectEx(%#x, prot=%#x)" % (self.scratch + STUB_OFF, valid_prot),
        )
        self._code_prot = valid_prot
        return old.value

    def detach(self):
        """解冻残留线程、回收句柄与远程 scratch（标脏时故意保留 scratch 防踩踏）。"""
        self._thaw()
        for h in self._extra_handles:
            k32.CloseHandle(h)
        self._extra_handles = []
        if self.dirty:
            print("[clausewitz] injector dirty - thread left inside game code, "
                  "scratch page leaked on purpose", file=sys.stderr)
            self.scratch = None
            self._code_prot = None
        elif self.scratch and self.h:
            k32.VirtualFreeEx(self.h, _VOID_P(self.scratch), 0, MEM_RELEASE)
            self.scratch = None
            self._code_prot = None
        if self.h:
            k32.CloseHandle(self.h)
            self.h = None

    def _freeze(self, only=None, all_threads=False):
        """挂起指定线程（默认仅挂起劫持目标线程）并同步持久化冻结日志。"""
        if self.frozen:
            return
        tids = list_threads(self.pid) if all_threads else [only]
        for tid in tids:
            if tid is None:
                continue
            h = k32.OpenThread(THREAD_RIGHTS, False, tid)
            if not h:
                continue
            if k32.SuspendThread(h) == _SUSPEND_FAILED:
                k32.CloseHandle(h)
                continue
            self.frozen.append((h, tid))
            self._sync_frozen()

    def _sync_frozen(self):
        """保持磁盘冻结日志与当前内存挂起线程集合严格一致。"""
        tids = [t for _h, t in self.frozen]
        if tids:
            _write_frozen(self.pid, tids)
        else:
            clear_frozen()

    def _thaw(self):
        """恢复全部由本注入器挂起的线程并清理冻结日志。"""
        for h, _tid in self.frozen:
            k32.ResumeThread(h)
            k32.CloseHandle(h)
        self.frozen = []
        clear_frozen()

    def _read(self, addr, n):
        """通过 ReadProcessMemory 读取目标进程指定地址的字节切片。"""
        buf = ctypes.create_string_buffer(n)
        got = ctypes.c_size_t()
        _check(k32.ReadProcessMemory(self.h, _VOID_P(addr), buf, n, ctypes.byref(got)),
               "ReadProcessMemory(%#x)" % addr)
        return buf.raw[:got.value]

    def _write(self, addr, data):
        """通过 WriteProcessMemory 向目标进程写入字节切片。"""
        raw = bytes(data)
        buf = ctypes.create_string_buffer(raw, len(raw))
        got = ctypes.c_size_t()
        _check(k32.WriteProcessMemory(self.h, _VOID_P(addr), buf, len(raw), ctypes.byref(got)),
               "WriteProcessMemory(%#x)" % addr)

    def _get_ctx(self, h):
        """读取目标线程完整 AMD64 CONTEXT。"""
        c = _Ctx()
        c.set(OFF_FLAGS, CONTEXT_ALL)
        _check(k32.GetThreadContext(h, c.ptr()), "GetThreadContext")
        return c

    def _prepare_hijack_thread(self, thread_id, all_threads, debug):
        """阶段 1：检查脏锁、确保窗口置前并挂起目标线程，快照其原始上下文。"""
        if self.dirty or _state.is_dirty(self.pid):
            raise CallError(
                "injector is dirty: an earlier call timed out while the thread was "
                "inside game code. Give the game time to finish, then call "
                "winject.clear_dirty(%d) and re-attach." % self.pid)
        own = False
        if not self.frozen:
            want_freeze = thread_id or self.tid or main_thread(self.pid)
            if not focus_game(self.pid):
                raise CallError(
                    "game window is not in the foreground (pid %d): refusing to "
                    "hijack the render thread. Bring 'Hearts of Iron IV (DirectX 11)' "
                    "to the front (and keep it there) and retry." % self.pid)
            self._freeze(only=want_freeze, all_threads=all_threads)
            own = True
        want = thread_id or self.tid or main_thread(self.pid)
        pool = {tid: h for h, tid in self.frozen}
        cand = want if want in pool else (self.frozen[0][1] if self.frozen else None)
        if cand is None:
            raise CallError("no frozen thread to hijack")
        h = pool[cand]
        if debug:
            print("   hijack tid %d (window thread %s), %d frozen" %
                  (cand, main_thread(self.pid), len(self.frozen)))
        try:
            old = self._get_ctx(h)
            saved = ctypes.string_at(old.addr, CTX_SIZE)
        except Exception:
            if own:
                self._thaw()
            raise
        return cand, h, old, saved, own

    def _stage_stub_and_data(self, func_addr, args, layout):
        """阶段 2：编译 stub 并按 W^X 写入 Page 0 代码页，清零 Page 1+ 数据控制区。"""
        code = _asm.build_call_stub(func_addr, args, layout["res"], layout["flag"])
        code_page = _asm.build_code_page(code)
        pre_prots, post_prot = _state.wx_code_write_steps(self._code_prot)
        for prot in pre_prots:
            self._set_code_protect(prot)
        self._write(layout["stub"], code_page)
        self._set_code_protect(post_prot)
        k32.FlushInstructionCache(self.h, _VOID_P(layout["stub"]), CODE_PAGE_SIZE)
        data_buf = _asm.build_data_control_buffer(self.scratch, layout["rsp"])
        self._write(layout["data"], data_buf)
        self._write(layout["flag"], b"\0\0\0\0")
        self._write(layout["res"], b"\0" * 8)
        return len(code)

    def _launch_stub_thread(self, cand, h, old, saved, args, layout, own):
        """阶段 3：重定向线程上下文至 stub，回读核验落地后恢复线程运行。"""
        reg_args = _asm.pack_register_args(args)
        new = _Ctx(old.addr)
        new.set(OFF_RIP, layout["stub"])
        new.set(OFF_RSP, layout["rsp"])
        new.set(OFF_RAX, 0)
        for off, val in zip(ARG_REGS, reg_args):
            new.set(off, val)
        _check(k32.SetThreadContext(h, new.ptr()), "SetThreadContext")
        try:
            chk = self._get_ctx(h)
            if chk.get(OFF_RIP) != layout["stub"] or chk.get(OFF_RSP) != layout["rsp"]:
                got_r = tuple(chk.get(o) for o in ARG_REGS)
                raise CallError(
                    "context did not take effect: rip=%#x rsp=%#x args=%s want=%s" % (
                        chk.get(OFF_RIP), chk.get(OFF_RSP),
                        tuple("%#x" % v for v in got_r), tuple("%#x" % v for v in reg_args),
                    ))
            _check(k32.ResumeThread(h) != _SUSPEND_FAILED, "ResumeThread")
        except Exception:
            k32.SetThreadContext(h, _Ctx(saved).ptr())
            raise
        self.frozen = [(hh, tt) for hh, tt in self.frozen if tt != cand]
        self._extra_handles.append(h)
        self._sync_frozen()

    def _poll_flag(self, flag_addr, deadline, interval):
        """在截止时间戳前轮询完成标志槽，置位后立即返回 True。"""
        while time.time() < deadline:
            if self._read(flag_addr, 4) != b"\0\0\0\0":
                return True
            time.sleep(interval)
        return False

    def _wait_stub_completion(self, cand, h, func_addr, layout, stub_len, timeout):
        """阶段 4：等待完成标志（含宽限期）；若超时滞留游戏代码则标脏拦截。"""
        if self._poll_flag(layout["flag"], time.time() + timeout, 0.001):
            return False, 0
        if self._poll_flag(layout["flag"], time.time() + max(2.0, timeout * 0.25), 0.005):
            return False, 0
        rip = self._get_ctx(h).get(OFF_RIP)
        if not _asm.is_rip_in_stub(rip, layout["stub"], stub_len):
            reason = "timeout %.1fs: tid %d still inside %#x (RIP=%#x)" % (
                timeout, cand, func_addr, rip
            )
            self.dirty = True
            _state.mark_dirty(self.pid, reason=reason)
            raise CallError(
                "%s; no context was restored and the thread was left running. "
                "Wait for the game to settle before the next call." % reason)
        return True, rip

    def _restore_thread_context(self, h, saved, layout, stub_len, timed_out_in_stub, timed_out_rip):
        """阶段 5：挂起已停泊线程、复核超时状态、恢复原始上下文并关闭线程句柄。"""
        _check(k32.SuspendThread(h) != _SUSPEND_FAILED, "SuspendThread(restore)")
        completed_flag = False
        parked_at_jmp = False
        try:
            if timed_out_in_stub:
                completed_flag = self._read(layout["flag"], 4) != b"\0\0\0\0"
                stopped_rip = self._get_ctx(h).get(OFF_RIP)
                parked_at_jmp = _asm.is_rip_at_park(stopped_rip, layout["stub"], stub_len)
                timed_out_rip = stopped_rip
            _check(k32.SetThreadContext(h, _Ctx(saved).ptr()), "SetThreadContext(restore)")
        finally:
            k32.ResumeThread(h)
        if h in self._extra_handles:
            self._extra_handles.remove(h)
            k32.CloseHandle(h)
        return completed_flag, parked_at_jmp, timed_out_rip

    def call(self, func_addr, args=(), timeout=5.0, thread_id=None, debug=False,
             all_threads=False):
        """在目标进程中通过线程劫持调用 `func_addr(*args)` 并返回 64 位无符号结果。"""
        self.attach()
        cand, h, old, saved, own = self._prepare_hijack_thread(thread_id, all_threads, debug)
        try:
            layout = _asm.scratch_layout(self.scratch)
            stub_len = self._stage_stub_and_data(func_addr, args, layout)
            self._launch_stub_thread(cand, h, old, saved, args, layout, own)
        except Exception:
            if own:
                self._thaw()
            raise
        timed_out_in_stub, timed_out_rip = self._wait_stub_completion(
            cand, h, func_addr, layout, stub_len, timeout
        )
        completed_flag, parked_at_jmp, timed_out_rip = self._restore_thread_context(
            h, saved, layout, stub_len, timed_out_in_stub, timed_out_rip
        )
        if timed_out_in_stub and not (completed_flag or parked_at_jmp):
            if own:
                self._thaw()
            raise CallError(
                "timeout %.1fs: tid %d was still inside stub before completion "
                "(RIP=%#x, flag=0); context restored without returning stale 0."
                % (timeout, cand, timed_out_rip))
        self.call_count += 1
        _state.record_call(self.pid)
        self.last_tid = cand
        out = struct.unpack("<Q", self._read(layout["res"], 8))[0]
        if own:
            self._thaw()
        return out

    def call_i64(self, func_addr, args=(), **kw):
        """调用远程函数并将 64 位返回值解释为有符号整数。"""
        return _asm.u64_to_i64(self.call(func_addr, args, **kw))

    def prepare_console_args(self, strings, alloc, off=PAYLOAD_OFF):
        """在 scratch 载荷区布置 `SResult` + `CPdxArray<CString>` 并写入目标进程。"""
        sres, arr, buf = _asm.pack_console_args_buffer(self.scratch, strings, alloc, off=off)
        self._write(sres, buf)
        return sres, arr

    def run_console_cmd(self, func_addr, strings, alloc, timeout=30.0):
        """调用单条游戏控制台命令实现，返回 `(ok, message)`。"""
        sres, arr = self.prepare_console_args(strings, alloc)
        self.call(func_addr, (sres, arr), timeout=timeout)
        ok = self._read(sres, 1)[0]
        head = self._read(sres + 8, 0x20)
        n, cap, heap_ptr = _asm.parse_msvc_string_header(head)
        msg = self._read(sres + 8, n) if cap <= 15 else self._read(heap_ptr, n)
        return ok, msg.decode("utf-8", "replace")


WinInjector = Injector
