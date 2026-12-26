# -*- coding: utf-8 -*-
"""Windows (PE) 统一发令管道与精确版本门禁。

目标：
1. 将分散在 `cmdwin` / `trade_win` / `events_win` / `armyops_win` / `api.HOI4.attach`
   中的发令前置护栏收口到单一真源：
   - 精确版本指纹校验（fail-closed）：通过 `profile.verify_live_process(proc)` 校验
     运行中 `hoi4.exe` 的 PE `TimeDateStamp` + `SizeOfImage`，非 `exact` 时拒绝一切
     线程注入与进程内存写入，而只读查询保持可用。
   - 统一 `attach_fake_vtable`（slot 0 -> `FN_NOOP_DTOR`，防止引擎丢弃命令时走 CRT
     deleting destructor 导致进程崩溃）。
   - 统一 `CanExecute` 预检、`pre_post_hook` / `post_cleanup_hook`（如事件作用域借用
     与 `finally` 归还）以及 `post_drained` / `enqueue` 生命周期。
2. 保持 100% 向后兼容：所有底层操作仍委托 `cmdwin` 导出函数，不破坏现有单测对
   `cmdwin.post_drained` / `cmdwin.enqueue` 的 monkeypatch 夹具。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional

import engine_abi.version_gate as _VG

_ALLOW_OVERRIDE_ENV = _VG._ALLOW_OVERRIDE_ENV
_OVERRIDE_WARNED = _VG._OVERRIDE_WARNED
VersionMismatchError = _VG.VersionMismatchError
_env_override_enabled = _VG._env_override_enabled
_extract_proc = _VG._extract_proc
_format_mismatch_message = _VG._format_mismatch_message
clear_version_cache = _VG.clear_version_cache
ensure_live_version = _VG.ensure_live_version
is_live_proc = _VG.is_live_proc


@dataclass
class CommandResult:
    """Windows 统一命令执行结果结构。"""

    ok: bool
    cmd: int = 0
    can_execute: Optional[bool] = None
    posted: int = 0
    drained: Optional[bool] = None
    blocked_by: str = ""
    error: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "ok": bool(self.ok),
            "cmd": self.cmd,
            "posted": self.posted,
        }
        if self.can_execute is not None:
            out["can_execute"] = self.can_execute
        if self.drained is not None:
            out["drained"] = self.drained
        if self.blocked_by:
            out["blocked_by"] = self.blocked_by
        if self.error:
            out["error"] = self.error
        if self.extra:
            out.update(self.extra)
        return out


class WinCommandPipeline:
    """Windows 命令统一构造、校验与投递管道。"""

    def __init__(
        self,
        game: Any,
        *,
        require_exact_version: bool = True,
        only_if_live: bool = False,
        check_pe: Optional[bool] = None,
    ):
        self.game = game
        self.require_exact_version = bool(require_exact_version)
        self.only_if_live = bool(only_if_live)
        self.check_pe = check_pe

    def verify(self, *, force: bool = False) -> Dict[str, Any]:
        if not self.require_exact_version:
            return {"ok": True, "status": "gate_disabled"}
        return ensure_live_version(
            self.game,
            force=force,
            only_if_live=self.only_if_live,
            check_pe=self.check_pe,
        )

    def attach_fake_vtable(self, cmd: int, vt_rva: int, size: int = 0xB0) -> int:
        """为命令对象挂接 slot 0 = NOOP_DTOR 的私有虚表，防止丢弃时 CRT 崩溃。"""
        import cmdwin
        fake = cmdwin.fake_vtable(self.game, int(vt_rva), size=int(size))
        import struct
        self.game.p.write(int(cmd), struct.pack("<Q", fake))
        return fake

    def can_exec(self, cmd: int, can_exec_rva: int) -> bool:
        import cmdwin
        return bool(cmdwin.can_exec(self.game, int(cmd), int(can_exec_rva)))

    def enqueue(self, cmd: int, *, tick: Optional[int] = None, seq: Optional[int] = None) -> int:
        self.verify()
        import cmdwin
        return cmdwin.enqueue(self.game, int(cmd), tick=tick, seq=seq)

    def post_drained(
        self,
        cmd: int,
        *,
        seconds: float = 2.0,
        done_fn: Optional[Callable[[], bool]] = None,
    ) -> Dict[str, Any]:
        self.verify()
        import cmdwin
        if done_fn is not None:
            return cmdwin.post_drained(self.game, int(cmd), seconds=seconds, done_fn=done_fn)
        return cmdwin.post_drained(self.game, int(cmd), seconds=seconds)

    def _dispatch_with_hooks(self, cmd: int, pre_post_hook, post_cleanup_hook, drain: bool, seconds: float, done_fn):
        g = self.game
        hook_ctx, hook_ran = None, False
        try:
            if pre_post_hook is not None:
                hook_ctx = pre_post_hook(g, cmd)
                hook_ran = True
            if drain:
                post_res = self.post_drained(cmd, seconds=seconds, done_fn=done_fn)
                posted = int(bool(post_res.get("posted") if isinstance(post_res, dict) else post_res))
                drained = post_res.get("drained") if isinstance(post_res, dict) else None
            else:
                post_res = self.enqueue(cmd)
                posted, drained = int(bool(post_res)), None
            return post_res, posted, drained
        finally:
            if hook_ran and post_cleanup_hook is not None:
                post_cleanup_hook(g, cmd, hook_ctx)

    def _apply_readback(self, cmd: int, post_res, posted: int, readback_fn):
        extra: Dict[str, Any] = {"post_result": post_res} if isinstance(post_res, dict) else {}
        ok, err = bool(posted), ""
        if readback_fn is not None:
            rb = readback_fn(self.game, cmd, post_res) or {}
            if isinstance(rb, dict):
                if "ok" in rb:
                    ok = bool(rb["ok"])
                if rb.get("error"):
                    err = str(rb["error"])
                for k, v in rb.items():
                    if k not in ("ok", "error"):
                        extra[k] = v
        return ok, err, extra

    def run(
        self, *, build_fn: Callable[[Any], int], vt_rva: Optional[int] = None,
        fake_vt_size: int = 0xB0, can_exec_rva: Optional[int] = None,
        can_exec_fn: Optional[Callable[[Any, int], bool]] = None,
        pre_post_hook: Optional[Callable[[Any, int], Any]] = None,
        post_cleanup_hook: Optional[Callable[[Any, int, Any], None]] = None,
        drain: bool = True, seconds: float = 2.0,
        done_fn: Optional[Callable[[], bool]] = None, dry_run: bool = False,
        readback_fn: Optional[Callable[[Any, int, Any], Dict[str, Any]]] = None,
    ) -> CommandResult:
        """执行完整的 Windows 命令发送生命周期。"""
        self.verify()
        g = self.game
        own_attach = getattr(g, "_inj", None) is None and hasattr(g, "attach") and hasattr(g, "detach")
        if own_attach:
            g.attach()
        try:
            cmd = int(build_fn(g))
            if vt_rva is not None:
                self.attach_fake_vtable(cmd, vt_rva, size=fake_vt_size)
            can_ok: Optional[bool] = (
                bool(can_exec_fn(g, cmd)) if can_exec_fn is not None
                else (self.can_exec(cmd, can_exec_rva) if can_exec_rva is not None else None)
            )
            if dry_run:
                return CommandResult(ok=(True if can_ok is None else bool(can_ok)), cmd=cmd, can_execute=can_ok, posted=0, extra={"dry_run": True})
            if can_ok is False:
                return CommandResult(ok=False, cmd=cmd, can_execute=False, posted=0, blocked_by="can_execute_refused", error="CanExecute refused")
            post_res, posted, drained = self._dispatch_with_hooks(cmd, pre_post_hook, post_cleanup_hook, drain, seconds, done_fn)
            ok, err, extra = self._apply_readback(cmd, post_res, posted, readback_fn)
            return CommandResult(ok=ok, cmd=cmd, can_execute=can_ok, posted=posted, drained=drained, error=err, extra=extra)
        finally:
            if own_attach:
                g.detach()

    def dispatch_spec(self, spec: Any, **kwargs: Any) -> Dict[str, Any]:
        """桥接至 L0 `engine_abi.command.dispatch_command`，逐步将双轨发令底座收口为单轨。"""
        import cmdwin
        from engine_abi.command import dispatch_command
        if not kwargs.get("dry_run"):
            self.verify()
        kwargs.setdefault("backend", cmdwin)
        kwargs.setdefault("verify_version", False)
        return dispatch_command(self.game, spec, **kwargs)
