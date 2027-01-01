# -*- coding: utf-8 -*-
"""L0 CommandPipeline & dispatch_command 对接 `hoi4_bridge.dll` 后端全离线单测。

验证覆盖：
  1. `batch.py`：`base_init` 从 +0x00 精确对齐不偏移、64 位打包句柄、`i32_array_fields`、`check_can_execute=False`；
  2. `dispatch_command` 原子快通道：1 次 Pipe RPC 单帧完成、0 次 `game.attach()`、`verify()` 正常回读、CanExecute 拒绝透传；
  3. `CommandPipeline.run` 免挂起通道：`requires_game_attach=False` 跳过 `winject` 附着、`alloc`/`can_exec`/`post_drained` 全走主线程；
  4. `AdaptiveTransportBackend`：`auto` 模式优先 DLL、缺失/失败时记录结构化原因并回退 `winject`；`dll` 模式 Fail-Closed；
  5. 进程重启/PID 变化自动关闭旧连接并重建，以及 `mcp_server.runtime.get_transport_status()` 只读快照。
"""
from __future__ import annotations

import os
import struct
import sys
import unittest
from typing import Any, Dict, List

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from engine_abi.command import CommandRunner, CommandSpec, dispatch_command
from engine_abi.pipeline import CommandPipeline
from engine_abi.transport import (
    TRANSPORT_AUTO,
    TRANSPORT_DLL,
    TRANSPORT_WINJECT,
    AdaptiveTransportBackend,
    BridgeError,
    DllBridgeCommandBackend,
    build_command_batch,
    select_transport_mode,
)
from game_model._abi_offsets import build_base_init_bytes
from mcp_server.runtime import get_transport_status
from tests.fakes import FakeGame, make_minimal_profile


def _make_full_profile() -> Dict[str, Any]:
    prof = make_minimal_profile(
        anchors={
            "FN_SESSION_UPDATE": {"value": 0x1000},
            "OP_NEW": {"value": 0x1100},
            "OP_DELETE": {"value": 0x1180},
            "OP_DELETE_SIZED": {"value": 0x1200},
            "FN_NOOP_DTOR": {"value": 0x1280},
            "FN_POST": {"value": 0x1500},
            "SESSION_EXEC_BUSY_FLAG": {"value": 0x6CC},
            "SESSION_BUSY_FLAG": {"value": 0x725},
            "SESSION_SP_BYPASS": {"value": 0x3C},
            "SESSION_MACHINE_ID": {"value": 0x84},
            "FN_AI_DISPATCH_MODULES": {"value": 0x1300},
            "FN_COUNTRY_AI_GET_COUNTRY": {"value": 0x1400},
        },
    )
    prof["vtables"] = {
        "CCountryAI": [0x2000],
        "CAIMilitaryMinister": [0x2100],
        "CAIInteriorMinister": [0x2200],
        "CAIPoliticalMinister": [0x2300],
        "CAIForeignMinister": [0x2400],
    }
    return prof


class _FakeBridgeClient:
    """无 Win32 依赖的假 BridgeClient，用于记录每次主线程 RPC 与单帧微批调用。"""

    def __init__(self, pid: int, *, image_base: int = 0x140000000, dispatch_ok: bool = True, aborted: str | None = None):
        self.pid = pid
        self.image_base = image_base
        self.dispatch_ok = dispatch_ok
        self.aborted = aborted
        self.closed = False
        self.dispatched: List[Dict[str, Any]] = []
        self.calls: List[tuple[int, List[int]]] = []
        self.allocs: List[int] = []
        self.posts: List[tuple[int, int]] = []
        self._next_ptr = 0x20000000

    def dispatch_command_spec(self, spec: CommandSpec, **kwargs: Any) -> Dict[str, Any]:
        self.dispatched.append({"spec": spec, **kwargs})
        return {
            "ok": self.dispatch_ok,
            "dry_run": False,
            "cmd_class": spec.cls,
            "cmd_ptr": 0x21000040,
            "aborted_reason": self.aborted,
            "error": None,
            "freed_count": 0 if self.dispatch_ok else 1,
            "elapsed_us": 88,
            "frame_seq": 12,
        }

    def alloc_main_thread(self, size: int, timeout_ms: int = 3000) -> int:
        self.allocs.append(size)
        ptr = self._next_ptr
        self._next_ptr += max(0x100, (size + 0xF) & ~0xF)
        return ptr

    def call_main_thread(self, fn_va: int, args: List[int], timeout_ms: int = 3000) -> int:
        self.calls.append((fn_va, list(args)))
        return 1

    def post_main_thread(self, fn_post_rva: int, cmd_ptr: int, *, force_post: int = 1, timeout_ms: int = 3000) -> Dict[str, Any]:
        self.posts.append((fn_post_rva, cmd_ptr))
        return {"ok": True, "posted": 1, "drained": True, "elapsed_us": 55, "frame_seq": 13, "transport": "dll"}

    def close(self) -> None:
        self.closed = True


class _TrackAttachGame(FakeGame):
    """记录 attach/detach 调用次数的 FakeGame，用于证明 DLL 后端严格 0 挂起线程。"""

    def __init__(self, pid: int = 4242) -> None:
        super().__init__()
        self.p.pid = pid
        self.attach_count = 0
        self.detach_count = 0

    def attach(self) -> None:
        self.attach_count += 1

    def detach(self) -> None:
        self.detach_count += 1


class TestPipelineDllBackend(unittest.TestCase):
    def test_batch_base_init_alignment_packed_handle_and_i32_array(self) -> None:
        """base_init 必须从 +0x00 精确写入（+0x00 随后覆写 vt），并支持 64 位打包句柄与 i32 数组。"""
        spec = CommandSpec(cls="CTestWave3Cmd", vt=0x2A97128, size=0x60, can_execute=0x19D46D0)
        base = 0x140000000
        bi = build_base_init_bytes(0x28)
        plan = build_command_batch(
            spec,
            image_base=base,
            fn_post_rva=0x22C4250,
            field_writes=[(0x28, "<i", 9)],
            handle_array_fields=[(0x30, [0x0000000100000045, (69, 2)], base + 0x30FD000)],
            i32_array_fields=[(0x48, [101, 102, 103], base + 0x30FD000)],
            base_init=bi,
            check_can_execute=False,
        )
        ops = plan["ops"]
        # 1) base_init 写在 offset=0，随后 offset=0 覆写 vt（绝不可误写到 offset=0x08）
        wb_ops = [o for o in ops if o["op"] == "write_bytes" and o["slot"] == plan["cmd_slot"]]
        self.assertEqual(wb_ops[0]["offset"], 0)
        self.assertEqual(bytes.fromhex(wb_ops[0]["hex"]), bi)
        self.assertEqual(wb_ops[1]["offset"], 0)
        self.assertEqual(struct.unpack("<Q", bytes.fromhex(wb_ops[1]["hex"]))[0], base + spec.vt)

        # 2) check_can_execute=False 时仅 1 次 call（FN_POST）
        calls = [o for o in ops if o["op"] == "call"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["fn_va"], base + 0x22C4250)

        # 3) 3 次 alloc（cmd + handle array + i32 array）全部标记归属引擎
        alloc_slots = [o["slot"] for o in ops if o["op"] == "alloc"]
        owned_slots = [o["slot"] for o in ops if o["op"] == "mark_engine_owned"]
        self.assertEqual(len(alloc_slots), 3)
        self.assertEqual(owned_slots, alloc_slots)

        # 4) 核实打包句柄与 i32 数组内容
        h_writes = [bytes.fromhex(o["hex"]) for o in ops if o["op"] == "write_bytes" and o["slot"] == alloc_slots[1]]
        self.assertEqual(h_writes[0], struct.pack("<Qii", 0x0000000100000045, 69, 2))
        i_writes = [bytes.fromhex(o["hex"]) for o in ops if o["op"] == "write_bytes" and o["slot"] == alloc_slots[2]]
        self.assertEqual(i_writes[0], struct.pack("<iii", 101, 102, 103))

    def test_dispatch_command_and_pipeline_use_dll_fast_path_zero_attach(self) -> None:
        """dispatch_command 与 CommandPipeline.dispatch_spec 走 DLL 单帧快通道，严格 0 次 winject attach。"""
        prof = _make_full_profile()
        created: List[_FakeBridgeClient] = []

        def _factory(pid: int, _prof: Dict[str, Any], _dll: Any, enable_h3: bool) -> _FakeBridgeClient:
            self.assertFalse(enable_h3, "单人 MCP 默认只启用 H1，不拦截原版 AI (enable_h3=False)")
            cli = _FakeBridgeClient(pid)
            created.append(cli)
            return cli

        be = DllBridgeCommandBackend(profile=prof, client_factory=_factory)
        g = _TrackAttachGame(pid=7001)
        spec = CommandSpec(cls="CStratAirDayNightCommand", vt=0x2A97128, size=0x38, can_execute=0x19D46D0)

        # 1) dispatch_command 直通原子快通道
        res = dispatch_command(
            g,
            spec,
            field_writes=[(0x28, "<Q", 0x100000045), (0x30, "<i", 1)],
            base_init=build_base_init_bytes(),
            verify_version=False,
            backend=be,
            verify=lambda: {"day_night": 1},
            extra_meta={"wing": "0x100000045"},
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["transport"], TRANSPORT_DLL)
        self.assertEqual(res["cmd_ptr"], "0x21000040")
        self.assertEqual(res["verified"], {"day_night": 1})
        self.assertEqual(res["wing"], "0x100000045")
        self.assertEqual(g.attach_count, 0)
        self.assertEqual(g.detach_count, 0)
        self.assertEqual(len(created), 1)
        self.assertEqual(len(created[0].dispatched), 1)

        # 2) CommandPipeline.dispatch_spec 同 PID 复用同一个 BridgeClient
        pipe = CommandPipeline(g, require_exact_version=False, backend=be)
        res2 = pipe.dispatch_spec(spec, field_writes=[(0x30, "<i", 2)])
        self.assertTrue(res2["ok"])
        self.assertEqual(len(created), 1)
        self.assertEqual(len(created[0].dispatched), 2)

        # 3) 模拟游戏重启换 PID：自动关闭旧连接并重新建立新客户端
        g.p.pid = 7002
        runner = CommandRunner(backend=be, verify_version=False)
        res3 = runner.dispatch(g, spec, field_writes=[(0x30, "<i", 0)])
        self.assertTrue(res3["ok"])
        self.assertEqual(len(created), 2)
        self.assertTrue(created[0].closed)
        self.assertEqual(created[1].pid, 7002)

    def test_dispatch_command_dll_can_execute_rejection(self) -> None:
        """DLL 微批内 CanExecute 拒绝时必须透传 can_execute=False 与 rejected='can_execute_false'。"""
        prof = _make_full_profile()
        be = DllBridgeCommandBackend(
            profile=prof,
            client_factory=lambda pid, *_: _FakeBridgeClient(pid, dispatch_ok=False, aborted="can_execute_false"),
        )
        g = _TrackAttachGame(pid=7100)
        spec = CommandSpec(cls="CTestRejectCmd", vt=0x3000, size=0x40, can_execute=0x4000)
        res = dispatch_command(g, spec, verify_version=False, backend=be)
        self.assertFalse(res["ok"])
        self.assertIs(res["can_execute"], False)
        self.assertEqual(res["rejected"], "can_execute_false")
        self.assertEqual(res["freed_count"], 1)
        self.assertEqual(g.attach_count, 0)

    def test_command_pipeline_run_skips_winject_attach_with_dll_backend(self) -> None:
        """分步 CommandPipeline.run 使用 DLL 后端时跳过 game.attach/detach，且走主线程 CanExecute + FN_POST。"""
        prof = _make_full_profile()
        cli = _FakeBridgeClient(pid=7200)
        be = DllBridgeCommandBackend(profile=prof, client_factory=lambda *_: cli)
        g = _TrackAttachGame(pid=7200)
        # 在假进程中写入源虚表字节供 fake_vtable 读取
        g.p.write(g.p.base + 0x3000, b"\xAA" * 0xC0)
        cmd_addr = g.p.alloc(0x40)

        pipe = CommandPipeline(g, require_exact_version=False, backend=be)
        out = pipe.run(
            build_fn=lambda _g: cmd_addr,
            vt_rva=0x3000,
            can_exec_rva=0x4000,
            drain=True,
            readback_fn=lambda _g, _cmd, pr: {"ok": bool(pr.get("drained")), "from_dll": pr.get("transport")},
        )
        self.assertTrue(out.ok)
        self.assertIs(out.can_execute, True)
        self.assertEqual(out.posted, 1)
        self.assertTrue(out.drained)
        self.assertEqual(out.extra.get("from_dll"), "dll")
        self.assertEqual(g.attach_count, 0)
        self.assertEqual(g.detach_count, 0)
        self.assertEqual(len(cli.posts), 1)
        self.assertEqual(cli.posts[0], (0x1500, cmd_addr))

    def test_adaptive_transport_auto_fallback_and_dll_fail_closed(self) -> None:
        """auto 模式在 DLL 附着失败时透明回退 winject；dll 模式严格 Fail-Closed 抛 BridgeError。"""
        self.assertEqual(select_transport_mode("auto"), TRANSPORT_AUTO)
        self.assertEqual(select_transport_mode("dll"), TRANSPORT_DLL)
        self.assertEqual(select_transport_mode("winject"), TRANSPORT_WINJECT)
        self.assertEqual(select_transport_mode(""), TRANSPORT_WINJECT)

        def _broken_factory(*_a: Any) -> Any:
            raise BridgeError("simulated_pipe_unavailable")

        dll_be = DllBridgeCommandBackend(profile=_make_full_profile(), client_factory=_broken_factory)

        class _FallbackWinject:
            transport_name = TRANSPORT_WINJECT
            requires_game_attach = True

            def __init__(self) -> None:
                self.posted = 0

            def alloc(self, game: Any, size: int) -> int:
                return game.p.alloc(size)

            def attach_fake_vtable(self, _g: Any, _c: int, _vt: int) -> None:
                return None

            def post_drained(self, _g: Any, _c: int, **_kw: Any) -> Dict[str, Any]:
                self.posted += 1
                return {"posted": 1, "drained": True}

        fb = _FallbackWinject()
        adaptive = AdaptiveTransportBackend(dll_be, fb)
        g = _TrackAttachGame(pid=7300)
        spec = CommandSpec(cls="CTestFallbackCmd", vt=0x3000, size=0x40)

        # 1) auto 模式自动降级到 winject 且记录诊断原因
        res = dispatch_command(g, spec, verify_version=False, backend=adaptive)
        self.assertTrue(res["ok"])
        self.assertEqual(fb.posted, 1)
        self.assertEqual(adaptive.last_active, TRANSPORT_WINJECT)
        self.assertIn("simulated_pipe_unavailable", adaptive.last_fallback_reason)
        self.assertEqual(g.attach_count, 1)

        # 2) 显式 dll 模式严格 Fail-Closed
        with self.assertRaises(BridgeError):
            dispatch_command(g, spec, verify_version=False, backend=dll_be)

        # 3) runtime 状态查询 0 注入只读
        st = get_transport_status("auto")
        self.assertEqual(st["mode"], TRANSPORT_AUTO)
        self.assertIn("dll_exists", st)

    def test_env_hoi4_transport_dll_routes_automatically_without_explicit_backend(self) -> None:
        """设置 HOI4_TRANSPORT=dll 时，CommandPipeline / dispatch_command 无需显式传 backend 即自动走 DLL。"""
        import engine_abi.transport.backend as _tb

        cli = _FakeBridgeClient(pid=7400)
        custom_dll = DllBridgeCommandBackend(profile=_make_full_profile(), client_factory=lambda *_: cli)
        old_env = os.environ.get("HOI4_TRANSPORT")
        old_shared = _tb._SHARED_DLL_BACKEND
        try:
            os.environ["HOI4_TRANSPORT"] = "dll"
            _tb._SHARED_DLL_BACKEND = custom_dll
            g = _TrackAttachGame(pid=7400)
            spec = CommandSpec(cls="CStratAirDayNightCommand", vt=0x2A97128, size=0x38, can_execute=0x19D46D0)
            pipe = CommandPipeline(g, require_exact_version=False)
            res = pipe.dispatch_spec(spec, field_writes=[(0x30, "<i", 1)])
            self.assertTrue(res["ok"])
            self.assertEqual(res["transport"], TRANSPORT_DLL)
            self.assertEqual(g.attach_count, 0)
            self.assertEqual(len(cli.dispatched), 1)
        finally:
            _tb._SHARED_DLL_BACKEND = old_shared
            if old_env is None:
                os.environ.pop("HOI4_TRANSPORT", None)
            else:
                os.environ["HOI4_TRANSPORT"] = old_env

    def test_cmdwin_primitives_auto_route_to_dll_backend(self) -> None:
        """传统 calling.cmdwin 原语在 DLL 通道激活时自动免挂起直走主线程 Named Pipe。"""
        import calling.cmdwin as CW

        cli = _FakeBridgeClient(pid=7500)
        custom_dll = DllBridgeCommandBackend(profile=_make_full_profile(), client_factory=lambda *_: cli)
        g = _TrackAttachGame(pid=7500)
        g.p.write(g.p.base + CW.VT_SET_RESEARCH, b"\x11" * 0xC0)
        g._cmdwin_dll_backend = custom_dll

        def _forbid_winject(*_a: Any, **_kw: Any) -> int:
            raise AssertionError("DLL 模式下不应退回 winject game.call")

        g.call = _forbid_winject  # type: ignore[method-assign]
        invalidated = {"n": 0}
        g.invalidate_read_scope = lambda: invalidated.__setitem__("n", invalidated["n"] + 1)  # type: ignore[attr-defined]
        res = CW.set_research(g, 0x33000000, slot=1, tag_id=2, check=True)
        self.assertTrue(res["ok"])
        self.assertEqual(g.attach_count, 0)
        self.assertGreaterEqual(len(cli.allocs), 2)
        self.assertEqual(len(cli.calls), 1)  # CanExecute
        self.assertEqual(len(cli.posts), 1)  # post_drained -> post_main_thread
        self.assertGreaterEqual(invalidated["n"], 1)

        # 验证 player_tag_ptr / call_engine 也全走 DLL 不回落 winject
        g.p.write(g.p.base + CW.O.G_IDLER, struct.pack("<Q", 0x20010000))
        g.p.write(0x20010000, struct.pack("<Q", 0x20020000))
        g.p.write(0x20020000 + CW.IDLER_VT_TAG, struct.pack("<Q", 0x140999000))
        CW.player_tag_ptr(g)
        self.assertEqual(cli.calls[-1][0], 0x140999000)

        # 只读模式下 DLL 快通道同样严格拦截写调用
        g.read_only = True
        with self.assertRaises(Exception):
            CW.alloc(g, 0x40)
        with self.assertRaises(Exception):
            CW.post_drained(g, 0x20000000)


if __name__ == "__main__":
    unittest.main()
