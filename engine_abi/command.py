# -*- coding: utf-8 -*-
"""统一合规命令发令管线（`CommandRunner`）。

将散落在 `intel_win` / `projects_win` / `variant_win` / `airops_win` / `navalops_win` /
`armyops_win` / `peacewin` 中重复 70+ 次的发令样板收敛为一条标准化、可离线测试的管线：
  1. 从 Profile v2 自动解析命令 `vt / ctor / size / can_execute`（零手工 RVA）；
  2. `dry_run=True` 时执行 0 注入预检并返回结构化预览；
  3. `dry_run=False` 时依次执行：`alloc` -> `BASE_INIT`/字段写入（或真 ctor）->
     `CanExecute` 前置校验 -> `attach_fake_vtable` -> `post_drained` -> 可选回读验真。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

from .version_gate import ensure_live_version

# CCommand 基类统一初始化布局（+0x08..+0x24），用于无参构造或手工组装命令头
BASE_INIT = [
    (0x08, "<B", 0), (0x0C, "<i", -1), (0x10, "<q", 0),
    (0x18, "<H", 0xFFFF), (0x1A, "<q", 0), (0x22, "<H", 0),
]


@dataclass(frozen=True)
class CommandSpec:
    """单个原生 `C*Command` 对象的 ABI 描述。"""

    cls: str
    vt: int
    size: int
    ctor: Optional[int] = None
    can_execute: Optional[int] = None
    execute: Optional[int] = None

    @classmethod
    def from_profile(cls_type, profile: Optional[Dict[str, Any]], cmd_class: str) -> Optional["CommandSpec"]:
        spec = ((profile or {}).get("commands") or {}).get(cmd_class)
        if not isinstance(spec, dict) or not spec.get("vt") or not spec.get("size"):
            return None
        return cls_type(
            cls=cmd_class,
            vt=int(spec["vt"]),
            size=int(spec["size"]),
            ctor=int(spec["ctor"]) if spec.get("ctor") else None,
            can_execute=int(spec["can_execute"]) if spec.get("can_execute") else None,
            execute=int(spec["execute"]) if spec.get("execute") else None,
        )


def _pack_field_value(fmt: str, value: Any) -> bytes:
    return struct.pack(fmt, value)


def _write_fields(proc: Any, cmd_ptr: int, writes: Sequence[Tuple[int, str, Any]]) -> None:
    """按 `(offset, struct_fmt_or_'raw', value)` 清单将字段写入刚分配的命令对象。"""
    for off, fmt, val in writes:
        blob = bytes(val) if fmt == "raw" else _pack_field_value(fmt, val)
        proc.write(cmd_ptr + int(off), blob)


def _write_stdstring_fields(
    game: Any,
    backend: Any,
    cmd_ptr: int,
    string_fields: Sequence[Tuple[int, str]],
) -> list[int]:
    """按 MSVC x64 `std::string` 布局写入字符串字段（>15B 经引擎分配器堆分配），返回分配指针列表。"""
    allocated: list[int] = []
    for off, text in string_fields:
        raw = str(text).encode("utf-8")
        n = len(raw)
        if n <= 15:
            buf = bytearray(32)
            buf[:n] = raw
            struct.pack_into("<QQ", buf, 16, n, 15)
            game.p.write(cmd_ptr + int(off), bytes(buf))
            continue
        cap = (n + 16) & ~15
        heap_ptr = backend.alloc(game, cap)
        if not heap_ptr:
            raise RuntimeError(f"引擎堆分配 std::string 失败（size={cap}）")
        allocated.append(int(heap_ptr))
        game.p.write(heap_ptr, raw + b"\x00")
        game.p.write(cmd_ptr + int(off), struct.pack("<QQQQ", heap_ptr, 0, n, cap - 1))
    return allocated


def _write_handle_array_fields(
    game: Any,
    backend: Any,
    cmd_ptr: int,
    handle_array_fields: Sequence[Tuple[int, Sequence[Tuple[int, int]], int]],
) -> list[int]:
    """按引擎 `CPdxArray<Handle>`（24B：`ptr/cap/count/alloc_va`）布局写入句柄数组，返回分配指针列表。"""
    allocated: list[int] = []
    for off, handles, alloc_va in handle_array_fields:
        items = list(handles)
        count = len(items)
        raw = b"".join(
            struct.pack("<Q", int(h) & 0xFFFFFFFFFFFFFFFF)
            if isinstance(h, int)
            else struct.pack("<ii", int(h[0]), int(h[1]))
            for h in items
        )
        arr_ptr = backend.alloc(game, max(8, len(raw)))
        if not arr_ptr:
            raise RuntimeError(f"引擎堆分配 CPdxArray<Handle> 失败（count={count}）")
        allocated.append(int(arr_ptr))
        if raw:
            game.p.write(arr_ptr, raw)
        game.p.write(
            cmd_ptr + int(off),
            struct.pack("<QiiQ", int(arr_ptr), count, count, int(alloc_va)),
        )
    return allocated


def _write_i32_array_fields(
    game: Any,
    backend: Any,
    cmd_ptr: int,
    i32_array_fields: Sequence[Tuple[int, Sequence[int], int]],
) -> list[int]:
    """按引擎 `CPdxArray<int32>`（24B：`ptr/cap/count/alloc_va`）布局写入整型数组，返回分配指针列表。"""
    allocated: list[int] = []
    for off, values, alloc_va in i32_array_fields:
        items = [int(v) for v in values]
        count = len(items)
        raw = b"".join(struct.pack("<i", v) for v in items)
        arr_ptr = backend.alloc(game, max(8, len(raw)))
        if not arr_ptr:
            raise RuntimeError(f"引擎堆分配 CPdxArray<int32> 失败（count={count}）")
        allocated.append(int(arr_ptr))
        if raw:
            game.p.write(arr_ptr, raw)
        game.p.write(
            cmd_ptr + int(off),
            struct.pack("<QiiQ", int(arr_ptr), count, count, int(alloc_va)),
        )
    return allocated


def _free_ptrs(backend: Any, game: Any, ptrs: Sequence[int]) -> None:
    """安全释放已分配但未投递（或被拒绝）的引擎堆指针列表。"""
    if not hasattr(backend, "free"):
        return
    for ptr in ptrs:
        if ptr:
            backend.free(game, ptr)


def _run_can_execute(game: Any, cmd_ptr: int, can_exec_rva: Optional[int], backend: Any = None) -> Tuple[bool, Optional[int]]:
    """调用原生 `CCommand::CanExecute(this, NULL)` 预检（第二参数为可选 CString* 错误缓冲，必须传 0）。"""
    if not can_exec_rva:
        return True, None
    try:
        if backend is not None and callable(getattr(backend, "can_exec", None)):
            allowed = bool(backend.can_exec(game, cmd_ptr, can_exec_rva))
            return allowed, int(allowed)
        rc = int(game.call(game.p.base + can_exec_rva, (cmd_ptr, 0), absolute=True, force=True) or 0)
        return (rc & 0xFF) != 0, rc
    except Exception:
        return False, None


_DEFAULT_BACKEND: Any = None
_DEFAULT_BACKEND_LOADER: Optional[Callable[[], Any]] = None
_TRANSPORT_ROUTER: Optional[Callable[..., Any]] = None


def register_default_backend(backend: Any) -> None:
    """由上层平台实现（如 `calling.cmdwin`）主动注入默认命令通道，保持 L0 零反向依赖。"""
    global _DEFAULT_BACKEND
    _DEFAULT_BACKEND = backend


def register_default_backend_loader(loader: Callable[[], Any]) -> None:
    """注册惰性默认命令通道加载器（仅在首次未显式传 backend 时触发，零冷启动开销）。"""
    global _DEFAULT_BACKEND_LOADER
    _DEFAULT_BACKEND_LOADER = loader


def register_transport_router(router: Callable[..., Any]) -> None:
    """由 `engine_abi.transport` 主动注册传输层路由函数，保持 `transport -> command` 单向依赖。"""
    global _TRANSPORT_ROUTER
    _TRANSPORT_ROUTER = router


def _resolve_backend(
    backend: Any,
    *,
    game: Any = None,
    transport: Optional[str] = None,
) -> Any:
    global _DEFAULT_BACKEND
    if backend is not None:
        if game is not None and callable(getattr(backend, "resolve_for_game", None)):
            return backend.resolve_for_game(game)
        return backend

    chosen = _DEFAULT_BACKEND
    if chosen is None and _DEFAULT_BACKEND_LOADER is not None:
        loaded = _DEFAULT_BACKEND_LOADER()
        if loaded is not None:
            _DEFAULT_BACKEND = loaded
            chosen = loaded

    if _TRANSPORT_ROUTER is not None:
        routed = _TRANSPORT_ROUTER(chosen, mode=transport, game=game)
        if routed is not None:
            return routed

    if chosen is None:
        raise RuntimeError("未注册命令 backend：请先导入 calling.cmdwin 或显式传入 backend")
    return chosen


def _build_header_blob(spec: CommandSpec, image_base: int, base_init: Optional[bytes]) -> bytes:
    """组装命令初始内存块（默认自动填充 CCommand 基类 BASE_INIT 并写入 +0x00 虚表指针）。"""
    buf = bytearray(spec.size)
    if base_init is not None:
        chunk = bytes(base_init)[: spec.size]
        buf[: len(chunk)] = chunk
    else:
        for off, fmt, val in BASE_INIT:
            if off + struct.calcsize(fmt) <= spec.size:
                struct.pack_into(fmt, buf, off, val)
    if spec.size >= 8:
        struct.pack_into("<Q", buf, 0, int(image_base) + int(spec.vt))
    return bytes(buf)


def _prepare_cmd_memory(
    game: Any,
    backend: Any,
    spec: CommandSpec,
    field_writes: Sequence[Tuple[int, str, Any]],
    string_fields: Sequence[Tuple[int, str]],
    handle_array_fields: Sequence[Tuple[int, Sequence[Tuple[int, int]], int]],
    i32_array_fields: Sequence[Tuple[int, Sequence[int], int]],
    base_init: Optional[bytes],
) -> Tuple[int, list[int]]:
    p = game.p
    cmd_ptr = backend.alloc(game, spec.size)
    if not cmd_ptr:
        return 0, []
    aux_ptrs: list[int] = []
    try:
        p.write(cmd_ptr, _build_header_blob(spec, p.base, base_init))
        _write_fields(p, cmd_ptr, field_writes)
        if string_fields:
            aux_ptrs.extend(_write_stdstring_fields(game, backend, cmd_ptr, string_fields))
        if handle_array_fields:
            aux_ptrs.extend(_write_handle_array_fields(game, backend, cmd_ptr, handle_array_fields))
        if i32_array_fields:
            aux_ptrs.extend(_write_i32_array_fields(game, backend, cmd_ptr, i32_array_fields))
    except Exception:
        _free_ptrs(backend, game, [*aux_ptrs, cmd_ptr])
        raise
    return int(cmd_ptr), aux_ptrs


def _post_with_hooks(
    game: Any,
    backend: Any,
    cmd_ptr: int,
    *,
    seconds: Optional[float],
    done_fn: Optional[Callable[[], bool]],
    pre_post_hook: Optional[Callable[[Any, int], Any]],
    post_cleanup_hook: Optional[Callable[[Any, int, Any], None]],
) -> Any:
    hook_ctx, hook_ran = None, False
    try:
        if pre_post_hook is not None:
            hook_ctx = pre_post_hook(game, cmd_ptr)
            hook_ran = True
        if hasattr(backend, "post_drained"):
            kw: Dict[str, Any] = {}
            if seconds is not None:
                kw["seconds"] = float(seconds)
            if done_fn is not None:
                kw["done_fn"] = done_fn
            return backend.post_drained(game, cmd_ptr, **kw)
        return backend.post(game, cmd_ptr)
    finally:
        if hook_ran and post_cleanup_hook is not None:
            post_cleanup_hook(game, cmd_ptr, hook_ctx)


def _try_fast_dispatch(
    game: Any,
    backend: Any,
    spec: CommandSpec,
    *,
    field_writes: Sequence[Tuple[int, str, Any]],
    string_fields: Sequence[Tuple[int, str]],
    handle_array_fields: Sequence[Tuple[int, Sequence[Tuple[int, int]], int]],
    i32_array_fields: Sequence[Tuple[int, Sequence[int], int]],
    base_init: Optional[bytes],
    check_can_execute: bool,
    verify: Optional[Callable[[], Any]],
    meta: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """当后端支持单帧原子微批（如 `DllBridgeCommandBackend`）时直走零挂起快通道。"""
    dispatch_spec = getattr(backend, "dispatch_spec", None)
    if not callable(dispatch_spec):
        return None
    res = dispatch_spec(
        game,
        spec,
        field_writes=field_writes,
        string_fields=string_fields,
        handle_array_fields=handle_array_fields,
        i32_array_fields=i32_array_fields,
        base_init=base_init,
        check_can_execute=check_can_execute,
        dry_run=False,
    )
    out = {**res, **meta}
    if out.get("ok") and callable(verify):
        out["verified"] = verify()
    return out


def dispatch_command(
    game: Any,
    spec: CommandSpec,
    *,
    field_writes: Sequence[Tuple[int, str, Any]] = (),
    string_fields: Sequence[Tuple[int, str]] = (),
    handle_array_fields: Sequence[Tuple[int, Sequence[Tuple[int, int]], int]] = (),
    i32_array_fields: Sequence[Tuple[int, Sequence[int], int]] = (),
    base_init: Optional[bytes] = None,
    dry_run: bool = False,
    check_can_execute: bool = True,
    verify_version: bool = True,
    manage_attach: bool = True,
    seconds: Optional[float] = None,
    done_fn: Optional[Callable[[], bool]] = None,
    pre_post_hook: Optional[Callable[[Any, int], Any]] = None,
    post_cleanup_hook: Optional[Callable[[Any, int, Any], None]] = None,
    backend: Any = None,
    transport: Optional[str] = None,
    verify: Optional[Callable[[], Any]] = None,
    extra_meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """标准化合规命令发射入口（支持版本门禁、DLL 单帧原子微批、自动 attach/detach、钩子与离线 backend 注入）。"""
    meta = dict(extra_meta or {})
    if dry_run:
        return {
            "ok": True, "dry_run": True, "command": spec.cls,
            "vt": hex(spec.vt), "size": hex(spec.size),
            "fields_count": len(field_writes) + len(string_fields) + len(handle_array_fields) + len(i32_array_fields),
            **meta,
        }

    if verify_version:
        ensure_live_version(game, only_if_live=True)
    backend = _resolve_backend(backend, game=game, transport=transport)

    if pre_post_hook is None and post_cleanup_hook is None:
        fast = _try_fast_dispatch(
            game, backend, spec,
            field_writes=field_writes, string_fields=string_fields,
            handle_array_fields=handle_array_fields, i32_array_fields=i32_array_fields,
            base_init=base_init, check_can_execute=check_can_execute,
            verify=verify, meta=meta,
        )
        if fast is not None:
            return fast

    need_attach = bool(getattr(backend, "requires_game_attach", True))
    own_attach = bool(
        manage_attach
        and need_attach
        and getattr(game, "_inj", None) is None
        and callable(getattr(game, "attach", None))
        and callable(getattr(game, "detach", None))
    )
    if own_attach:
        game.attach()
    try:
        cmd_ptr, aux_ptrs = _prepare_cmd_memory(
            game, backend, spec, field_writes, string_fields, handle_array_fields, i32_array_fields, base_init
        )
        if not cmd_ptr:
            return {"ok": False, "command": spec.cls, "error": "alloc_failed", **meta}

        if check_can_execute and spec.can_execute:
            allowed, raw_rc = _run_can_execute(game, cmd_ptr, spec.can_execute, backend)
            if not allowed:
                _free_ptrs(backend, game, [*aux_ptrs, cmd_ptr])
                return {
                    "ok": False, "command": spec.cls, "cmd_ptr": hex(cmd_ptr),
                    "can_execute": False, "rejected": "can_execute_false",
                    "can_execute_rc": raw_rc, **meta,
                }

        backend.attach_fake_vtable(game, cmd_ptr, spec.vt)
        posted = _post_with_hooks(
            game, backend, cmd_ptr,
            seconds=seconds, done_fn=done_fn,
            pre_post_hook=pre_post_hook, post_cleanup_hook=post_cleanup_hook,
        )
        ok = bool(posted.get("ok", posted.get("posted"))) if isinstance(posted, dict) else bool(posted)
        if not ok:
            enqueued = bool(posted.get("posted")) if isinstance(posted, dict) else bool(posted)
            if not enqueued:
                _free_ptrs(backend, game, [*aux_ptrs, cmd_ptr])
        res: Dict[str, Any] = {"ok": ok, "command": spec.cls, "cmd_ptr": hex(cmd_ptr), "posted": posted, **meta}
        if ok and callable(verify):
            res["verified"] = verify()
        return res
    finally:
        if own_attach:
            game.detach()


class CommandRunner:
    """L0 统一合规命令运行器：收口版本门禁、生命周期、预检、免跨堆释放与回读验真。"""

    def __init__(
        self,
        backend: Any = None,
        *,
        transport: Optional[str] = None,
        verify_version: bool = True,
        manage_attach: bool = True,
    ) -> None:
        self.backend = backend
        self.transport = transport
        self.verify_version = bool(verify_version)
        self.manage_attach = bool(manage_attach)

    def dispatch(self, game: Any, spec: CommandSpec, **kwargs: Any) -> Dict[str, Any]:
        kwargs.setdefault("backend", self.backend)
        if self.transport is not None:
            kwargs.setdefault("transport", self.transport)
        kwargs.setdefault("verify_version", self.verify_version)
        kwargs.setdefault("manage_attach", self.manage_attach)
        return dispatch_command(game, spec, **kwargs)
