# -*- coding: utf-8 -*-
"""L0 进程内 DLL 统一命令后端适配器（`DllBridgeCommandBackend` / `AdaptiveTransportBackend`）。

职责：
  - 将 `hoi4_bridge.dll`（H1 主线程安全点 + 单帧原子微批）适配为标准 L0 CommandBackend 协议，
    让单人 MCP 的 `CommandPipeline` 与 `dispatch_command` 无需挂起主线程、无需在暂停态下
    强制解暂停偷跑游戏时间即可原子发令；
  - 严格遵守四层依赖红线：仅依赖 L0 `engine_abi`，零反向导入 `calling/`，import 期零 Win32 调用。
"""
from __future__ import annotations

import os
import struct
import sys
import time
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

from engine_abi.command import CommandSpec, register_transport_router
from engine_abi.transport.dll_bridge import (
    BridgeClient,
    BridgeError,
    attach_dll,
    default_dll_path,
)

TRANSPORT_DLL = "dll"
TRANSPORT_WINJECT = "winject"
TRANSPORT_AUTO = "auto"

_PROFILE_LOADER: Optional[Callable[[], Optional[Dict[str, Any]]]] = None
_SHARED_DLL_BACKEND: Optional["DllBridgeCommandBackend"] = None


def register_profile_loader(loader: Callable[[], Optional[Dict[str, Any]]]) -> None:
    """由上层平台模块注册惰性 PE Profile 加载器，避免 L0 反向 import `calling/`。"""
    global _PROFILE_LOADER
    _PROFILE_LOADER = loader


def select_transport_mode(override: Optional[str] = None) -> str:
    """读取 `HOI4_TRANSPORT`（`dll` | `auto` | `winject`），未设时保持 `winject` 向后兼容。"""
    raw = (override if override is not None else os.environ.get("HOI4_TRANSPORT", "")).strip().lower()
    if raw in (TRANSPORT_DLL, "bridge", "dll_bridge"):
        return TRANSPORT_DLL
    if raw in (TRANSPORT_AUTO, "prefer_dll"):
        return TRANSPORT_AUTO
    return TRANSPORT_WINJECT


def _resolve_profile(game: Any, explicit_profile: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if isinstance(explicit_profile, dict) and explicit_profile:
        return explicit_profile
    abi = getattr(game, "abi", None)
    abi_prof = getattr(abi, "profile", None) if abi is not None else None
    if isinstance(abi_prof, dict) and abi_prof:
        return abi_prof
    if _PROFILE_LOADER is not None:
        loaded = _PROFILE_LOADER()
        if isinstance(loaded, dict) and loaded:
            return loaded
    raise BridgeError("缺少当前游戏版本的 PE Profile，无法与 hoi4_bridge.dll 握手")


def _anchor_val(profile: Dict[str, Any], name: str, *, required: bool = True) -> int:
    entry = (profile.get("anchors") or {}).get(name)
    if isinstance(entry, dict) and entry.get("value") is not None:
        return int(entry["value"])
    if required:
        raise BridgeError(f"Profile 缺少必需锚点: {name}")
    return 0


def _game_pid(game: Any) -> int:
    proc = getattr(game, "p", None)
    pid = int(getattr(proc, "pid", 0) or 0)
    if pid <= 0:
        raise BridgeError("游戏句柄缺少有效进程 PID，无法连接 hoi4_bridge.dll")
    return pid


def _default_client_factory(pid: int, profile: Dict[str, Any], dll_path: Optional[str], enable_h3: bool) -> BridgeClient:
    pipe_name = attach_dll(pid, dll_path=dll_path)
    cli = BridgeClient(pid, pipe_name=pipe_name)
    try:
        cli.handshake(profile, enable_h3=enable_h3)
    except Exception:
        cli.close()
        raise
    return cli


class DllBridgeCommandBackend:
    """基于 `hoi4_bridge.dll` 的 L0 统一命令后端（0 挂起线程 + 暂停态同帧原子落令）。"""

    transport_name: str = TRANSPORT_DLL
    requires_game_attach: bool = False

    def __init__(
        self,
        *,
        profile: Optional[Dict[str, Any]] = None,
        dll_path: Optional[str] = None,
        enable_h3: bool = False,
        timeout_ms: int = 3000,
        client_factory: Optional[Callable[[int, Dict[str, Any], Optional[str], bool], Any]] = None,
    ) -> None:
        self._explicit_profile = profile
        self._dll_path = dll_path
        self._enable_h3 = bool(enable_h3)
        self._timeout_ms = int(timeout_ms)
        self._client_factory = client_factory or _default_client_factory
        self._client: Any = None
        self._client_pid: int = 0
        self._active_profile: Dict[str, Any] = {}

    def close(self) -> None:
        """关闭已缓存的 Named Pipe 连接（不主动卸载已注入 DLL，确保后续复用幂等）。"""
        cli = self._client
        self._client = None
        self._client_pid = 0
        if cli is not None and callable(getattr(cli, "close", None)):
            try:
                cli.close()
            except OSError:
                pass

    def _ensure_client(self, game: Any) -> Tuple[Any, Dict[str, Any]]:
        pid = _game_pid(game)
        if self._client is not None and self._client_pid == pid and self._active_profile:
            return self._client, self._active_profile
        self.close()
        prof = _resolve_profile(game, self._explicit_profile)
        cli = self._client_factory(pid, prof, self._dll_path, self._enable_h3)
        self._client = cli
        self._client_pid = pid
        self._active_profile = prof
        return cli, prof

    def _image_base(self, game: Any, cli: Any) -> int:
        base = int(getattr(cli, "image_base", 0) or 0)
        if base:
            return base
        return int(getattr(getattr(game, "p", None), "base", 0) or 0)

    def status(self) -> Dict[str, Any]:
        return {
            "transport": self.transport_name,
            "connected": self._client is not None,
            "pid": self._client_pid,
            "image_base": int(getattr(self._client, "image_base", 0) or 0),
            "dll_path": os.path.abspath(self._dll_path or default_dll_path()),
        }

    # ------------------------------ 单帧原子快通道（1 次 Pipe RPC 完成整条命令）
    def dispatch_spec(
        self,
        game: Any,
        spec: CommandSpec,
        *,
        field_writes: Sequence[Tuple[int, str, Any]] = (),
        string_fields: Sequence[Tuple[int, str]] = (),
        handle_array_fields: Sequence[Tuple[int, Sequence[Any], int]] = (),
        i32_array_fields: Sequence[Tuple[int, Sequence[int], int]] = (),
        base_init: Optional[bytes] = None,
        check_can_execute: bool = True,
        dry_run: bool = False,
        timeout_ms: Optional[int] = None,
    ) -> Dict[str, Any]:
        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "command": spec.cls,
                "vt": hex(spec.vt),
                "size": hex(spec.size),
                "transport": TRANSPORT_DLL,
            }
        cli, prof = self._ensure_client(game)
        fn_post_rva = _anchor_val(prof, "FN_POST")
        raw = cli.dispatch_command_spec(
            spec,
            fn_post_rva=fn_post_rva,
            field_writes=field_writes,
            string_fields=string_fields,
            handle_array_fields=handle_array_fields,
            i32_array_fields=i32_array_fields,
            base_init=base_init,
            check_can_execute=check_can_execute,
            dry_run=False,
            timeout_ms=int(timeout_ms or self._timeout_ms),
        )
        ok = bool(raw.get("ok"))
        aborted = raw.get("aborted_reason")
        cmd_ptr = int(raw.get("cmd_ptr") or 0)
        res: Dict[str, Any] = {
            "ok": ok,
            "command": spec.cls,
            "cmd_ptr": hex(cmd_ptr) if cmd_ptr else "0x0",
            "transport": TRANSPORT_DLL,
            "elapsed_us": int(raw.get("elapsed_us") or 0),
            "frame_seq": int(raw.get("frame_seq") or 0),
            "freed_count": int(raw.get("freed_count") or 0),
            "posted": {
                "ok": ok,
                "posted": 1 if ok else 0,
                "drained": ok,
                "transport": TRANSPORT_DLL,
                "elapsed_us": int(raw.get("elapsed_us") or 0),
                "frame_seq": int(raw.get("frame_seq") or 0),
            },
        }
        if aborted == "can_execute_false":
            res["can_execute"] = False
            res["rejected"] = "can_execute_false"
        elif aborted:
            res["rejected"] = str(aborted)
        if raw.get("error"):
            res["error"] = str(raw["error"])
        return res

    # ------------------------------ 兼容分步原语接口（供 CommandPipeline.run 复用）
    def call(self, game: Any, fn_va: int, args: Sequence[int] = ()) -> int:
        cli, _ = self._ensure_client(game)
        return int(cli.call_main_thread(int(fn_va), [int(a) for a in args], timeout_ms=self._timeout_ms))

    def alloc(self, game: Any, size: int) -> int:
        cli, _ = self._ensure_client(game)
        return int(cli.alloc_main_thread(int(size), timeout_ms=self._timeout_ms))

    def free(self, game: Any, ptr: int) -> int:
        if not ptr:
            return 0
        cli, prof = self._ensure_client(game)
        op_del = _anchor_val(prof, "OP_DELETE", required=False)
        if not op_del:
            return 0
        base = self._image_base(game, cli)
        return int(cli.call_main_thread(base + op_del, [int(ptr)], timeout_ms=self._timeout_ms))

    def can_exec(self, game: Any, cmd: int, fn_rva: int) -> bool:
        cli, _ = self._ensure_client(game)
        base = self._image_base(game, cli)
        rc = cli.call_main_thread(base + int(fn_rva), [int(cmd), 0], timeout_ms=self._timeout_ms)
        return (int(rc) & 0xFF) != 0

    def fake_vtable(self, game: Any, vt_rva: int, size: int = 0xC0) -> int:
        cache = getattr(game, "_fake_vts", None)
        if cache is None:
            cache = {}
            game._fake_vts = cache
        key = int(vt_rva)
        entry = cache.get(key)
        if entry is not None:
            cached_ptr, cached_size = entry if isinstance(entry, tuple) else (entry, 0xC0)
            if cached_size >= int(size):
                return int(cached_ptr)
        cli, prof = self._ensure_client(game)
        noop_rva = _anchor_val(prof, "FN_NOOP_DTOR")
        base = self._image_base(game, cli)
        p = game.p
        blob = bytearray(p.read(base + key, int(size)))
        struct.pack_into("<Q", blob, 0, base + noop_rva)
        fake = self.alloc(game, int(size))
        p.write(fake, bytes(blob))
        cache[key] = (fake, int(size))
        return int(fake)

    def attach_fake_vtable(self, game: Any, cmd: int, vt_rva: int, size: Optional[int] = None) -> int:
        fake = self.fake_vtable(game, vt_rva, size=int(size) if size is not None else 0xC0)
        game.p.write(int(cmd), struct.pack("<Q", fake))
        return fake

    def post(self, game: Any, cmd: int, force: int = 1) -> int:
        cli, prof = self._ensure_client(game)
        fn_post_rva = _anchor_val(prof, "FN_POST")
        res = cli.post_main_thread(fn_post_rva, int(cmd), force_post=int(force), timeout_ms=self._timeout_ms)
        return int(res.get("posted") or 0)

    def enqueue(self, game: Any, cmd: int, *, tick: Optional[int] = None, seq: Optional[int] = None) -> int:
        return self.post(game, cmd, force=1)

    def post_drained(
        self,
        game: Any,
        cmd: int,
        *,
        seconds: float = 2.0,
        done_fn: Optional[Callable[[], bool]] = None,
    ) -> Dict[str, Any]:
        """在主线程帧边界投递并等待当帧排空，暂停态绝不解暂停偷跑时钟。"""
        cli, prof = self._ensure_client(game)
        fn_post_rva = _anchor_val(prof, "FN_POST")
        res = cli.post_main_thread(fn_post_rva, int(cmd), force_post=1, timeout_ms=self._timeout_ms)
        if res.get("ok") and callable(done_fn):
            deadline = time.monotonic() + min(max(0.1, float(seconds or 0.5)), 2.0)
            while time.monotonic() < deadline:
                try:
                    if bool(done_fn()):
                        break
                except (OSError, KeyError, AttributeError, TypeError, ValueError, RuntimeError):
                    time.sleep(0.02)
                    continue
                time.sleep(0.02)
        return res


class AdaptiveTransportBackend:
    """支持 `auto` 模式的自适应传输后端：优先 `hoi4_bridge.dll`，仅在不可用时受控回退 `winject`。"""

    transport_name: str = TRANSPORT_AUTO

    def __init__(
        self,
        dll_backend: DllBridgeCommandBackend,
        fallback_backend: Any,
    ) -> None:
        self._dll = dll_backend
        self._fallback = fallback_backend
        self.last_active: str = TRANSPORT_AUTO
        self.last_fallback_reason: str = ""

    def _can_try_dll(self) -> bool:
        if self._dll._client is not None:
            return True
        if self._dll._client_factory is not _default_client_factory:
            return True
        dll_file = os.path.abspath(self._dll._dll_path or default_dll_path())
        return os.path.isfile(dll_file)

    def _fallback_with_diag(self, exc: Exception) -> Any:
        self.last_active = TRANSPORT_WINJECT
        self.last_fallback_reason = f"{type(exc).__name__}: {exc}"
        print(
            f"[engine_abi.transport] auto 模式 DLL 不可用，已回退 winject: {self.last_fallback_reason}",
            file=sys.stderr,
            flush=True,
        )
        return self._fallback

    def resolve_for_game(self, game: Any) -> Any:
        """为当前 `game` 选定本轮实际生效的底层 backend（DLL 就绪返回 DLL，否则返回 winject）。"""
        if not self._can_try_dll():
            self.last_active = TRANSPORT_WINJECT
            self.last_fallback_reason = "hoi4_bridge.dll not found"
            return self._fallback
        try:
            self._dll._ensure_client(game)
            self.last_active = TRANSPORT_DLL
            self.last_fallback_reason = ""
            return self._dll
        except (BridgeError, OSError, RuntimeError, ValueError, KeyError) as exc:
            return self._fallback_with_diag(exc)

    def status(self) -> Dict[str, Any]:
        return {
            "mode": TRANSPORT_AUTO,
            "active": self.last_active,
            "fallback_reason": self.last_fallback_reason,
            "dll": self._dll.status(),
        }


def get_shared_dll_backend() -> DllBridgeCommandBackend:
    """获取进程内复用的默认 `DllBridgeCommandBackend` 单例。"""
    global _SHARED_DLL_BACKEND
    if _SHARED_DLL_BACKEND is None:
        _SHARED_DLL_BACKEND = DllBridgeCommandBackend(enable_h3=False)
    return _SHARED_DLL_BACKEND


def reset_shared_dll_backend() -> None:
    """关闭并清空全局复用 DLL 后端（进程重连或测试隔离时调用）。"""
    global _SHARED_DLL_BACKEND
    if _SHARED_DLL_BACKEND is not None:
        _SHARED_DLL_BACKEND.close()
        _SHARED_DLL_BACKEND = None


def resolve_transport_backend(
    fallback_backend: Any,
    *,
    mode: Optional[str] = None,
    game: Any = None,
    dll_backend: Optional[DllBridgeCommandBackend] = None,
) -> Any:
    """按 `HOI4_TRANSPORT` 或显式 `mode` 路由到 `winject` / `dll` / `auto` 对应后端。"""
    eff = select_transport_mode(mode)
    if eff == TRANSPORT_WINJECT:
        return fallback_backend
    dll_be = dll_backend if dll_backend is not None else get_shared_dll_backend()
    if eff == TRANSPORT_DLL:
        return dll_be
    adapter = AdaptiveTransportBackend(dll_be, fallback_backend)
    if game is not None:
        return adapter.resolve_for_game(game)
    return adapter


def describe_transport_status(mode: Optional[str] = None) -> Dict[str, Any]:
    """返回当前单人 MCP 传输通道配置与 DLL 连接快照（0 注入只读诊断）。"""
    eff = select_transport_mode(mode)
    dll_file = os.path.abspath(default_dll_path())
    shared = _SHARED_DLL_BACKEND
    return {
        "mode": eff,
        "env_HOI4_TRANSPORT": os.environ.get("HOI4_TRANSPORT", ""),
        "dll_exists": os.path.isfile(dll_file),
        "dll_path": dll_file,
        "dll_connected": bool(shared is not None and shared._client is not None),
        "dll_pid": int(shared._client_pid) if shared is not None else 0,
    }


register_transport_router(resolve_transport_backend)
