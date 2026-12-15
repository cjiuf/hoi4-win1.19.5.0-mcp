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


def dispatch_command(
    game: Any,
    spec: CommandSpec,
    *,
    field_writes: Sequence[Tuple[int, str, Any]] = (),
    base_init: Optional[bytes] = None,
    dry_run: bool = False,
    check_can_execute: bool = True,
    backend: Any = None,
    verify: Optional[Callable[[], Any]] = None,
    extra_meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """标准化合规命令发射入口（支持注入自定义 backend 供全离线单测）。"""
    meta = dict(extra_meta or {})
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "command": spec.cls,
            "vt": hex(spec.vt),
            "size": hex(spec.size),
            "fields_count": len(field_writes),
            **meta,
        }

    if backend is None:
        import cmdwin as backend  # 延迟接入现有 Windows 命令通道，避免 L0 硬耦合 calling/

    p = game.p
    cmd_ptr = backend.alloc(game, spec.size)
    if not cmd_ptr:
        return {"ok": False, "command": spec.cls, "error": "alloc_failed", **meta}

    # 初始化命令头（虚表 + 基类头部）与自定义字段
    p.write(cmd_ptr, b"\x00" * spec.size)
    if base_init:
        p.write(cmd_ptr, base_init[: spec.size])
    p.write(cmd_ptr, struct.pack("<Q", p.base + spec.vt))
    _write_fields(p, cmd_ptr, field_writes)

    # 引擎原生 CanExecute(cmd, NULL) 合法性前置校验（防作弊 + 零崩溃拦截）
    if check_can_execute and spec.can_execute:
        allowed, raw_rc = _run_can_execute(game, cmd_ptr, spec.can_execute, backend)
        if not allowed:
            if hasattr(backend, "free"):
                backend.free(game, cmd_ptr)
            return {
                "ok": False,
                "command": spec.cls,
                "rejected": "can_execute_false",
                "can_execute_rc": raw_rc,
                **meta,
            }

    # 挂载免跨堆释放虚表并投递至引擎 CCommandQueue
    backend.attach_fake_vtable(game, cmd_ptr, spec.vt)
    posted = backend.post_drained(game, cmd_ptr) if hasattr(backend, "post_drained") else backend.post(game, cmd_ptr)
    ok = bool(posted.get("ok", posted.get("posted"))) if isinstance(posted, dict) else bool(posted)
    res: Dict[str, Any] = {
        "ok": ok,
        "command": spec.cls,
        "posted": posted,
        **meta,
    }
    if ok and callable(verify):
        res["verified"] = verify()
    return res
