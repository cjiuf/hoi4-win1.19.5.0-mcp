# -*- coding: utf-8 -*-
"""L0 进程内 Rust DLL（`hoi4_bridge.dll`）Named Pipe 客户端与按需附加器。

严格遵循架构约束：
  - import 期零 Win32 API 调用、零进程探测、零硬编码 RVA；
  - 所有 RVA 由 `profile_<ver>.json` + `ABIContext` 动态构造握手包；
  - 支持注入假 `transport_io` 进行 100% 离线单测。
"""
from __future__ import annotations

import json
import os
import struct
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Protocol

from engine_abi.command import CommandSpec
from engine_abi.transport.batch import (
    build_alloc_batch,
    build_command_batch,
    build_ctor_command_batch,
    build_post_batch,
    build_raw_call_batch,
)

MINISTER_MILITARY = 0x01
MINISTER_INTERIOR = 0x02
MINISTER_POLITICAL = 0x04
MINISTER_FOREIGN = 0x08
MINISTER_ALL = 0x0F

_MAX_FRAME_BYTES = 4 * 1024 * 1024


class BridgeError(RuntimeError):
    """DLL Bridge 握手、通信或主线程微批执行失败时的结构化异常。"""

    def __init__(self, message: str, response: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.response = response or {}


class PipeTransportIO(Protocol):
    """可注入的双工字节流接口（便于离线单测）。"""

    def write(self, data: bytes) -> None: ...
    def read_exact(self, n: int) -> bytes: ...
    def close(self) -> None: ...


def default_pipe_name(pid: int) -> str:
    return rf"\\.\pipe\siliconokw_{int(pid)}"


def default_dll_path() -> str:
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(root, "tools", "win", "hoi4_bridge.dll")


def _extract_anchor(anchors: Dict[str, Any], name: str) -> int:
    entry = anchors.get(name)
    if not isinstance(entry, dict) or entry.get("value") is None:
        raise BridgeError(f"Profile 缺少必需锚点: {name}")
    return int(entry["value"])


def _extract_vtable(vtables: Dict[str, Any], cls: str) -> int:
    vals = vtables.get(cls)
    if not isinstance(vals, list) or not vals:
        raise BridgeError(f"Profile 缺少必需 RTTI 虚表: {cls}")
    return int(vals[0])


def build_handshake_payload(profile: Dict[str, Any], *, enable_h3: bool = True) -> Dict[str, Any]:
    """完全数据驱动地从 `profile_<ver>.json` 构造 DLL 握手地址表（零硬编码 RVA）。"""
    pe = profile.get("pe") or {}
    if not pe.get("timestamp") or not pe.get("size_of_image"):
        raise BridgeError("Profile 缺少 pe.timestamp 或 pe.size_of_image，无法通过版本门禁")
    anchors = profile.get("anchors") or {}
    vtables = profile.get("vtables") or {}
    return {
        "cmd": "handshake",
        "expected_timestamp": int(pe["timestamp"]),
        "expected_size_of_image": int(pe["size_of_image"]),
        "fn_session_update_rva": _extract_anchor(anchors, "FN_SESSION_UPDATE"),
        "op_new_rva": _extract_anchor(anchors, "OP_NEW"),
        "op_delete_rva": _extract_anchor(anchors, "OP_DELETE_SIZED"),
        "session_exec_busy_off": _extract_anchor(anchors, "SESSION_EXEC_BUSY_FLAG"),
        "session_busy_off": _extract_anchor(anchors, "SESSION_BUSY_FLAG"),
        "session_sp_bypass_off": _extract_anchor(anchors, "SESSION_SP_BYPASS"),
        "session_machine_id_off": _extract_anchor(anchors, "SESSION_MACHINE_ID"),
        "fn_ai_dispatch_modules_rva": (
            _extract_anchor(anchors, "FN_AI_DISPATCH_MODULES") if enable_h3 else 0
        ),
        "fn_country_ai_get_country_rva": _extract_anchor(anchors, "FN_COUNTRY_AI_GET_COUNTRY"),
        "ai_vt_country_ai_rva": _extract_vtable(vtables, "CCountryAI"),
        "ai_vt_military_rva": _extract_vtable(vtables, "CAIMilitaryMinister"),
        "ai_vt_interior_rva": _extract_vtable(vtables, "CAIInteriorMinister"),
        "ai_vt_political_rva": _extract_vtable(vtables, "CAIPoliticalMinister"),
        "ai_vt_foreign_rva": _extract_vtable(vtables, "CAIForeignMinister"),
    }


class _Win32PipeIO:
    """基于延迟加载 kernel32 的 Windows Named Pipe 同步客户端。"""

    def __init__(self, pipe_name: str, timeout_s: float = 3.0) -> None:
        if sys.platform != "win32":
            raise BridgeError("Windows Named Pipe 仅在 win32 平台可用")
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.ReadFile.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
        ]
        k32.ReadFile.restype = wintypes.BOOL
        k32.WriteFile.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
        ]
        k32.WriteFile.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        self._k32 = k32

        generic_rw = 0x80000000 | 0x40000000
        open_existing = 3
        invalid = wintypes.HANDLE(-1).value
        deadline = time.monotonic() + max(0.2, float(timeout_s))
        handle = invalid
        last_err = 0
        while time.monotonic() < deadline:
            handle = k32.CreateFileW(pipe_name, generic_rw, 0, None, open_existing, 0, None)
            if handle and handle != invalid:
                break
            last_err = ctypes.get_last_error()
            time.sleep(0.03)
        if not handle or handle == invalid:
            raise BridgeError(f"连接 Named Pipe 失败: {pipe_name} (winerr={last_err})")
        self._handle = handle

    def write(self, data: bytes) -> None:
        from ctypes import wintypes

        view = memoryview(data)
        total = len(view)
        sent = 0
        wrote = wintypes.DWORD(0)
        while sent < total:
            chunk = view[sent:].tobytes()
            ok = self._k32.WriteFile(self._handle, chunk, len(chunk), self._ctypes.byref(wrote), None)
            if not ok or wrote.value == 0:
                raise BridgeError(f"Named Pipe 写入失败 (winerr={self._ctypes.get_last_error()})")
            sent += wrote.value

    def read_exact(self, n: int) -> bytes:
        from ctypes import wintypes

        out = bytearray()
        got = wintypes.DWORD(0)
        while len(out) < n:
            need = n - len(out)
            buf = self._ctypes.create_string_buffer(need)
            ok = self._k32.ReadFile(self._handle, buf, need, self._ctypes.byref(got), None)
            if not ok or got.value == 0:
                raise BridgeError(f"Named Pipe 读取失败 (winerr={self._ctypes.get_last_error()})")
            out.extend(buf.raw[: got.value])
        return bytes(out)

    def close(self) -> None:
        if getattr(self, "_handle", None):
            self._k32.CloseHandle(self._handle)
            self._handle = 0


def _pipe_exists(pipe_name: str) -> bool:
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    k32.WaitNamedPipeW.restype = wintypes.BOOL
    return bool(k32.WaitNamedPipeW(pipe_name, 50))


def attach_dll(pid: int, dll_path: Optional[str] = None, wait_timeout_s: float = 5.0) -> str:
    """将 `hoi4_bridge.dll` 按需附加到单机 `hoi4.exe`（若 Pipe 已就绪则幂等复用不重复加载）。"""
    if sys.platform != "win32":
        raise BridgeError("attach_dll 仅支持 Windows 平台")
    pipe_name = default_pipe_name(pid)
    if _pipe_exists(pipe_name):
        return pipe_name

    resolved_dll = os.path.abspath(dll_path or default_dll_path())
    if not os.path.isfile(resolved_dll):
        raise BridgeError(f"未找到 DLL 文件: {resolved_dll}，请先运行 native/hoi4_bridge/build_win.ps1")

    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.VirtualAllocEx.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD
    ]
    k32.VirtualAllocEx.restype = ctypes.c_void_p
    k32.VirtualFreeEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD]
    k32.VirtualFreeEx.restype = wintypes.BOOL
    k32.WriteProcessMemory.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    k32.WriteProcessMemory.restype = wintypes.BOOL
    k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    k32.GetModuleHandleW.restype = wintypes.HMODULE
    k32.GetProcAddress.argtypes = [wintypes.HMODULE, wintypes.LPCSTR]
    k32.GetProcAddress.restype = ctypes.c_void_p
    k32.CreateRemoteThread.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p,
        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ]
    k32.CreateRemoteThread.restype = wintypes.HANDLE
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.WaitForSingleObject.restype = wintypes.DWORD
    k32.GetExitCodeThread.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.GetExitCodeThread.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL

    access = 0x0002 | 0x0008 | 0x0010 | 0x0020 | 0x0400  # CREATE_THREAD|VM_OP|VM_READ|VM_WRITE|QUERY
    hproc = k32.OpenProcess(access, False, int(pid))
    if not hproc:
        raise BridgeError(f"OpenProcess(pid={pid}) 失败 (winerr={ctypes.get_last_error()})")

    wide_bytes = (resolved_dll + "\x00").encode("utf-16le")
    remote_buf = None
    hthread = None
    safe_to_free_remote = True
    try:
        remote_buf = k32.VirtualAllocEx(hproc, None, len(wide_bytes), 0x3000, 0x04)
        if not remote_buf:
            raise BridgeError(f"VirtualAllocEx 失败 (winerr={ctypes.get_last_error()})")
        written = ctypes.c_size_t(0)
        if not k32.WriteProcessMemory(hproc, remote_buf, wide_bytes, len(wide_bytes), ctypes.byref(written)):
            raise BridgeError(f"WriteProcessMemory 失败 (winerr={ctypes.get_last_error()})")
        load_lib = k32.GetProcAddress(k32.GetModuleHandleW("kernel32.dll"), b"LoadLibraryW")
        if not load_lib:
            raise BridgeError("无法解析 kernel32!LoadLibraryW")
        tid = wintypes.DWORD(0)
        hthread = k32.CreateRemoteThread(hproc, None, 0, load_lib, remote_buf, 0, ctypes.byref(tid))
        if not hthread:
            raise BridgeError(f"CreateRemoteThread 失败 (winerr={ctypes.get_last_error()})")
        wait_rc = int(k32.WaitForSingleObject(hthread, 10000))
        if wait_rc != 0:
            # 远程 LoadLibraryW 仍在运行，绝不可释放其正在读取的路径缓冲以防目标进程 UAF 崩溃
            safe_to_free_remote = False
            raise BridgeError(f"远程 LoadLibraryW 线程等待超时 (wait_rc={wait_rc})")
        exit_code = wintypes.DWORD(0)
        if k32.GetExitCodeThread(hthread, ctypes.byref(exit_code)) and exit_code.value == 0:
            raise BridgeError(f"目标进程 LoadLibraryW 返回 NULL，请检查 DLL 架构或运行库依赖: {resolved_dll}")
    finally:
        if hthread:
            k32.CloseHandle(hthread)
        if remote_buf and safe_to_free_remote:
            k32.VirtualFreeEx(hproc, remote_buf, 0, 0x8000)
        k32.CloseHandle(hproc)

    deadline = time.monotonic() + max(0.5, float(wait_timeout_s))
    while time.monotonic() < deadline:
        if _pipe_exists(pipe_name):
            return pipe_name
        time.sleep(0.03)
    raise BridgeError(f"DLL 已注入但超时未监听 Named Pipe: {pipe_name}")


class BridgeClient:
    """`hoi4_bridge.dll` 4 原语 RPC 客户端。"""

    def __init__(
        self,
        pid: int,
        *,
        pipe_name: Optional[str] = None,
        transport_io: Optional[PipeTransportIO] = None,
        connect_timeout_s: float = 3.0,
    ) -> None:
        self.pid = int(pid)
        self.pipe_name = pipe_name or default_pipe_name(self.pid)
        self._io: PipeTransportIO = (
            transport_io
            if transport_io is not None
            else _Win32PipeIO(self.pipe_name, timeout_s=connect_timeout_s)
        )
        self.image_base: int = 0
        self.handshake_info: Dict[str, Any] = {}
        self._rpc_lock = threading.Lock()

    def _rpc(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        if len(raw) > _MAX_FRAME_BYTES:
            raise BridgeError(f"RPC 请求超限: {len(raw)} bytes")
        with self._rpc_lock:
            self._io.write(struct.pack("<I", len(raw)) + raw)
            hdr = self._io.read_exact(4)
            resp_len = struct.unpack("<I", hdr)[0]
            if resp_len == 0 or resp_len > _MAX_FRAME_BYTES:
                raise BridgeError(f"非法 RPC 响应帧长度: {resp_len}")
            body = self._io.read_exact(resp_len)
            return json.loads(body.decode("utf-8"))

    def handshake(self, profile: Dict[str, Any], *, enable_h3: bool = True) -> Dict[str, Any]:
        req = build_handshake_payload(profile, enable_h3=enable_h3)
        resp = self._rpc(req)
        if not resp.get("ok"):
            raise BridgeError(f"DLL handshake 拒绝: {resp.get('error')}", resp)
        self.image_base = int(resp.get("image_base") or 0)
        self.handshake_info = dict(resp)
        return resp

    def exec_frame_batch(self, ops: List[Dict[str, Any]], timeout_ms: int = 3000) -> Dict[str, Any]:
        return self._rpc({"cmd": "exec_frame_batch", "ops": list(ops), "timeout_ms": int(timeout_ms)})

    def call_main_thread(self, fn_va: int, args: List[int], timeout_ms: int = 3000) -> int:
        resp = self.exec_frame_batch(build_raw_call_batch(fn_va, args), timeout_ms=timeout_ms)
        if not resp.get("ok"):
            raise BridgeError(f"主线程调用失败: {resp.get('error') or resp.get('aborted_reason')}", resp)
        return int((resp.get("slots") or [0])[0])

    def alloc_main_thread(self, size: int, timeout_ms: int = 3000) -> int:
        """在引擎主线程通过原生 `OP_NEW` 分配持久化堆内存块。"""
        resp = self.exec_frame_batch(build_alloc_batch(size), timeout_ms=timeout_ms)
        if not resp.get("ok"):
            raise BridgeError(f"主线程分配失败: {resp.get('error') or resp.get('aborted_reason')}", resp)
        return int((resp.get("slots") or [0])[0])

    def post_main_thread(
        self,
        fn_post_rva: int,
        cmd_ptr: int,
        *,
        force_post: int = 1,
        timeout_ms: int = 3000,
    ) -> Dict[str, Any]:
        """在主线程帧边界将已构造命令通过 `FN_POST` 原子入队（暂停态当帧生效）。"""
        if not self.image_base:
            raise BridgeError("请先调用 handshake() 获取运行期 image_base")
        ops = build_post_batch(self.image_base + int(fn_post_rva), int(cmd_ptr), force_post=force_post)
        resp = self.exec_frame_batch(ops, timeout_ms=timeout_ms)
        return {
            "ok": bool(resp.get("ok")),
            "posted": 1 if resp.get("ok") else 0,
            "drained": bool(resp.get("ok")),
            "aborted_reason": resp.get("aborted_reason"),
            "error": resp.get("error"),
            "elapsed_us": resp.get("elapsed_us", 0),
            "frame_seq": resp.get("frame_seq", 0),
            "transport": "dll",
        }

    def dispatch_command_spec(
        self,
        spec: CommandSpec,
        *,
        fn_post_rva: int,
        field_writes=(),
        string_fields=(),
        handle_array_fields=(),
        i32_array_fields=(),
        base_init: Optional[bytes] = None,
        check_can_execute: bool = True,
        ctor_args=None,
        dry_run: bool = False,
        timeout_ms: int = 3000,
    ) -> Dict[str, Any]:
        if dry_run:
            return {"ok": True, "dry_run": True, "cmd_class": spec.cls, "cmd_size": spec.size}
        if not self.image_base:
            raise BridgeError("请先调用 handshake() 获取运行期 image_base")
        if ctor_args is not None:
            plan = build_ctor_command_batch(
                spec,
                image_base=self.image_base,
                fn_post_rva=fn_post_rva,
                ctor_args=ctor_args,
            )
        else:
            plan = build_command_batch(
                spec,
                image_base=self.image_base,
                fn_post_rva=fn_post_rva,
                field_writes=field_writes,
                string_fields=string_fields,
                handle_array_fields=handle_array_fields,
                i32_array_fields=i32_array_fields,
                base_init=base_init,
                check_can_execute=check_can_execute,
            )
        resp = self.exec_frame_batch(plan["ops"], timeout_ms=timeout_ms)
        slots = resp.get("slots") or []
        cmd_slot = plan.get("cmd_slot")
        cmd_ptr = int(slots[cmd_slot]) if (cmd_slot is not None and cmd_slot < len(slots)) else 0
        return {
            "ok": bool(resp.get("ok")),
            "dry_run": False,
            "cmd_class": spec.cls,
            "cmd_ptr": cmd_ptr,
            "aborted_reason": resp.get("aborted_reason"),
            "error": resp.get("error"),
            "freed_count": resp.get("freed_count", 0),
            "elapsed_us": resp.get("elapsed_us", 0),
            "frame_seq": resp.get("frame_seq", 0),
        }

    def set_ai_mask(self, country_ptr: int, mask: int) -> Dict[str, Any]:
        if int(country_ptr) <= 0:
            raise ValueError(f"country_ptr 必须为有效非零地址，收到 {country_ptr!r}")
        if not (0 <= int(mask) <= MINISTER_ALL):
            raise ValueError(f"mask 必须在 0..0xF，收到 {mask!r}")
        resp = self._rpc({"cmd": "ai_mask_set", "country_ptr": int(country_ptr), "mask": int(mask)})
        if not resp.get("ok"):
            raise BridgeError(f"ai_mask_set 失败: {resp.get('error')}", resp)
        return resp

    def clear_all_ai_masks(self) -> Dict[str, Any]:
        resp = self._rpc({"cmd": "ai_mask_set", "clear_all": True})
        if not resp.get("ok"):
            raise BridgeError(f"clear_all_ai_masks 失败: {resp.get('error')}", resp)
        return resp

    def shutdown(self) -> Dict[str, Any]:
        try:
            return self._rpc({"cmd": "shutdown"})
        finally:
            self.close()

    def close(self) -> None:
        self._io.close()
