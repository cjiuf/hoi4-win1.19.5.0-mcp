# -*- coding: utf-8 -*-
"""L0 统一合规发令管道（`CommandPipeline` / `CommandResult`）。

将原 `calling/win_pipeline.py` 中的发令生命周期收口至 L0 底座，与
`engine_abi/command.py::dispatch_command` 共用同一版本门禁与底层 backend：
  - 精确 PE 版本门禁（`engine_abi.version_gate.ensure_live_version`）；
  - 自动 `attach` / `detach` 生命周期管理；
  - `attach_fake_vtable`（slot 0 -> `FN_NOOP_DTOR`）防跨堆释放；
  - `CanExecute` 前置探针（含 `dry_run` 仅探针不投递）；
  - `pre_post_hook` / `post_cleanup_hook` 与 `post_drained` / `enqueue`；
  - 统一 `readback_fn` 回读验真与 `CommandResult` 标准化回执。
"""
from __future__ import annotations

from dataclasses import dataclass, field
import struct
from typing import Any, Callable, Dict, Optional

from engine_abi.command import _resolve_backend, dispatch_command
from engine_abi.version_gate import ensure_live_version


@dataclass
class CommandResult:
    """L0 统一命令执行结果结构。"""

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


class CommandPipeline:
    """L0 统一合规命令构造、校验、投递与回读验真管道。"""

    def __init__(
        self,
        game: Any,
        *,
        require_exact_version: bool = True,
        only_if_live: bool = False,
        check_pe: Optional[bool] = None,
        backend: Any = None,
        transport: Optional[str] = None,
    ) -> None:
        self.game = game
        self.require_exact_version = bool(require_exact_version)
        self.only_if_live = bool(only_if_live)
        self.check_pe = check_pe
        self.backend = backend
        self.transport = transport

    def _be(self) -> Any:
        return _resolve_backend(self.backend, game=self.game, transport=self.transport)

    def verify(self, *, force: bool = False) -> Dict[str, Any]:
        if not self.require_exact_version:
            return {"ok": True, "status": "gate_disabled"}
        return ensure_live_version(
            self.game,
            force=force,
            only_if_live=self.only_if_live,
            check_pe=self.check_pe,
        )

    def attach_fake_vtable(self, cmd: int, vt_rva: int, size: int = 0xC0) -> int:
        """为命令对象挂接 slot 0 = NOOP_DTOR 的私有虚表，防止丢弃时 CRT 崩溃。"""
        be = self._be()
        fake = be.fake_vtable(self.game, int(vt_rva), size=int(size))
        self.game.p.write(int(cmd), struct.pack("<Q", fake))
        return fake

    def can_exec(self, cmd: int, can_exec_rva: int) -> bool:
        return bool(self._be().can_exec(self.game, int(cmd), int(can_exec_rva)))

    def enqueue(self, cmd: int, *, tick: Optional[int] = None, seq: Optional[int] = None) -> int:
        self.verify()
        return self._be().enqueue(self.game, int(cmd), tick=tick, seq=seq)

    def post_drained(
        self,
        cmd: int,
        *,
        seconds: float = 2.0,
        done_fn: Optional[Callable[[], bool]] = None,
    ) -> Dict[str, Any]:
        self.verify()
        be = self._be()
        if done_fn is not None:
            return be.post_drained(self.game, int(cmd), seconds=seconds, done_fn=done_fn)
        return be.post_drained(self.game, int(cmd), seconds=seconds)

    def _dispatch_with_hooks(
        self,
        cmd: int,
        pre_post_hook: Optional[Callable[[Any, int], Any]],
        post_cleanup_hook: Optional[Callable[[Any, int, Any], None]],
        drain: bool,
        seconds: float,
        done_fn: Optional[Callable[[], bool]],
    ):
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

    def _apply_readback(self, cmd: int, post_res: Any, posted: int, readback_fn):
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

    def _free_unposted(self, cmd: int) -> None:
        if not cmd:
            return
        try:
            be = self._be()
        except RuntimeError:
            return
        free_fn = getattr(be, "free", None)
        if callable(free_fn):
            free_fn(self.game, int(cmd))

    def run(
        self,
        *,
        build_fn: Callable[[Any], int],
        vt_rva: Optional[int] = None,
        fake_vt_size: int = 0xC0,
        can_exec_rva: Optional[int] = None,
        can_exec_fn: Optional[Callable[[Any, int], bool]] = None,
        pre_post_hook: Optional[Callable[[Any, int], Any]] = None,
        post_cleanup_hook: Optional[Callable[[Any, int, Any], None]] = None,
        drain: bool = True,
        seconds: float = 2.0,
        done_fn: Optional[Callable[[], bool]] = None,
        dry_run: bool = False,
        free_on_reject: bool = False,
        readback_fn: Optional[Callable[[Any, int, Any], Dict[str, Any]]] = None,
    ) -> CommandResult:
        """执行完整的合规命令发送生命周期（支持自定义构造器、dry_run 探针、DLL 免挂起通道与可选拒绝回收）。"""
        self.verify()
        g = self.game
        need_attach = True
        try:
            need_attach = bool(getattr(self._be(), "requires_game_attach", True))
        except RuntimeError:
            need_attach = True
        own_attach = (
            need_attach
            and getattr(g, "_inj", None) is None
            and hasattr(g, "attach")
            and hasattr(g, "detach")
        )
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
                if free_on_reject:
                    self._free_unposted(cmd)
                return CommandResult(
                    ok=(True if can_ok is None else bool(can_ok)),
                    cmd=cmd,
                    can_execute=can_ok,
                    posted=0,
                    extra={"dry_run": True},
                )
            if can_ok is False:
                if free_on_reject:
                    self._free_unposted(cmd)
                return CommandResult(
                    ok=False,
                    cmd=cmd,
                    can_execute=False,
                    posted=0,
                    blocked_by="can_execute_refused",
                    error="CanExecute refused",
                )
            post_res, posted, drained = self._dispatch_with_hooks(
                cmd, pre_post_hook, post_cleanup_hook, drain, seconds, done_fn
            )
            ok, err, extra = self._apply_readback(cmd, post_res, posted, readback_fn)
            return CommandResult(
                ok=ok, cmd=cmd, can_execute=can_ok, posted=posted, drained=drained, error=err, extra=extra
            )
        finally:
            if own_attach:
                g.detach()

    def dispatch_spec(self, spec: Any, **kwargs: Any) -> Dict[str, Any]:
        """以声明式 `CommandSpec` 发射合规命令（直通 `engine_abi.command.dispatch_command`）。"""
        if not kwargs.get("dry_run"):
            self.verify()
        kwargs.setdefault("backend", self.backend)
        if self.transport is not None:
            kwargs.setdefault("transport", self.transport)
        kwargs.setdefault("verify_version", False)
        return dispatch_command(self.game, spec, **kwargs)
