# -*- coding: utf-8 -*-
"""Phase B 单测：L0 统一 CommandRunner 发令底座与 L1 @operation 注册表双模式路由。"""
from __future__ import annotations

import os
import struct
import sys
import unittest
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from engine_abi.command import CommandRunner, CommandSpec, dispatch_command
from game_model import ensure_operations_loaded


class _FakeProc:
    def __init__(self, base: int = 0x7FF600000000):
        self.base = base
        self.pid = 7777
        self.mem: dict[int, bytearray] = {}

    def write(self, addr: int, data: bytes) -> int:
        self.mem[int(addr)] = bytearray(data)
        return len(data)

    def read(self, addr: int, n: int) -> bytes:
        return bytes(self.mem.get(int(addr), b"\x00" * n))[:n]

    def u64(self, addr: int) -> int:
        return struct.unpack("<Q", self.read(addr, 8))[0]


class _FakeBackend:
    def __init__(self, *, can_ok: bool = True, post_ok: bool = True):
        self.can_ok = can_ok
        self.post_ok = post_ok
        self.next_ptr = 0x200000
        self.freed: list[int] = []
        self.attached_vts: list[tuple[int, int]] = []
        self.posted: list[tuple[int, dict]] = []

    def alloc(self, game, size: int) -> int:
        ptr = self.next_ptr
        self.next_ptr += 0x1000
        return ptr

    def free(self, game, ptr: int) -> None:
        self.freed.append(int(ptr))

    def can_exec(self, game, cmd_ptr: int, rva: int) -> bool:
        return self.can_ok

    def attach_fake_vtable(self, game, cmd_ptr: int, vt_rva: int) -> None:
        self.attached_vts.append((int(cmd_ptr), int(vt_rva)))

    def post_drained(self, game, cmd_ptr: int, **kw):
        self.posted.append((int(cmd_ptr), dict(kw)))
        return {"posted": 1 if self.post_ok else 0, "ok": self.post_ok, "drained": self.post_ok}


class _FakeAttachGame:
    def __init__(self):
        self.p = _FakeProc()
        self._inj = None
        self.attach_calls = 0
        self.detach_calls = 0

    def attach(self):
        self.attach_calls += 1
        self._inj = object()

    def detach(self):
        self.detach_calls += 1
        self._inj = None


class TestUnifiedCommandRunner(unittest.TestCase):
    def test_runner_lifecycle_hooks_attach_and_verify(self):
        g = _FakeAttachGame()
        be = _FakeBackend(can_ok=True, post_ok=True)
        events: list[str] = []
        spec = CommandSpec(cls="CFakeCommand", vt=0x2A00000, size=0x40, can_execute=0x1100000)

        runner = CommandRunner(backend=be, verify_version=False)
        res = runner.dispatch(
            g,
            spec,
            field_writes=[(0x28, "<i", 42)],
            seconds=1.25,
            pre_post_hook=lambda _g, _c: events.append("pre") or "ctx",
            post_cleanup_hook=lambda _g, _c, ctx: events.append(f"post:{ctx}"),
            verify=lambda: {"checked": True},
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["verified"], {"checked": True})
        self.assertEqual(events, ["pre", "post:ctx"])
        self.assertEqual(g.attach_calls, 1)
        self.assertEqual(g.detach_calls, 1)
        self.assertEqual(be.freed, [], "已入队命令严禁释放以防 UAF")
        self.assertEqual(len(be.posted), 1)
        self.assertAlmostEqual(be.posted[0][1]["seconds"], 1.25)
        # 省略 base_init 时必须自动填充 CCommand 基类 BASE_INIT（+0x0C=-1, +0x18=0xFFFF）与 +0x00=vt
        cmd_ptr = be.posted[0][0]
        header = bytes(g.p.mem[cmd_ptr])
        self.assertEqual(struct.unpack_from("<Q", header, 0x00)[0], g.p.base + spec.vt)
        self.assertEqual(struct.unpack_from("<i", header, 0x0C)[0], -1)
        self.assertEqual(struct.unpack_from("<H", header, 0x18)[0], 0xFFFF)

    def test_win_pipeline_dispatch_spec_bridges_to_unified_command(self):
        import calling.win_pipeline as wp
        g = _FakeAttachGame()
        be = _FakeBackend(can_ok=True, post_ok=True)
        spec = CommandSpec(cls="CBridgeSpecCmd", vt=0x2A00100, size=0x40, can_execute=0x1100100)
        pipe = wp.WinCommandPipeline(g, require_exact_version=False)
        res = pipe.dispatch_spec(spec, field_writes=[(0x28, "<i", 7)], backend=be)
        self.assertTrue(res["ok"])
        cmd_ptr = be.posted[0][0]
        header = bytes(g.p.mem[cmd_ptr])
        self.assertEqual(struct.unpack_from("<i", header, 0x0C)[0], -1)
        self.assertEqual(struct.unpack_from("<H", header, 0x18)[0], 0xFFFF)

    def test_can_execute_refused_frees_cmd_and_detaches(self):
        g = _FakeAttachGame()
        be = _FakeBackend(can_ok=False, post_ok=True)
        spec = CommandSpec(cls="CFakeCommand", vt=0x2A00000, size=0x40, can_execute=0x1100000)
        res = dispatch_command(g, spec, backend=be, verify_version=False)
        self.assertFalse(res["ok"])
        self.assertEqual(res["rejected"], "can_execute_false")
        self.assertEqual(len(be.freed), 1, "CanExecute 拒绝分支必须释放未入队 cmd")
        self.assertEqual(g.attach_calls, 1)
        self.assertEqual(g.detach_calls, 1)


class TestOperationRegistryIntegration(unittest.TestCase):
    def test_registry_exposes_bound_l1_operations_for_both_modes(self):
        reg = ensure_operations_loaded()
        for act in ("set_decryption", "activate_decryption_bonus", "hide_decryption", "transport_units"):
            self.assertIsNotNone(reg.action_spec(act), f"Compact 动作 {act} 应已注册到 L1 REGISTRY")
        for tool_name in (
            "hoi4_cryptology_status",
            "hoi4_set_decryption",
            "hoi4_activate_decryption_bonus",
            "hoi4_hide_decryption",
            "hoi4_transport_units",
        ):
            self.assertIsNotNone(reg.tool_spec(tool_name), f"Full 工具 {tool_name} 应已注册到 L1 REGISTRY")
        self.assertIsNotNone(reg.topic_spec("cryptology"))
        self.assertIsNotNone(reg.topic_spec("operations_catalog"))

    def test_registry_strips_internal_backend_key_and_bridges_compact_topics(self):
        import subprocess
        from mcp_server.compact.actions import ACTION_HANDLERS
        from mcp_server.compact.inspect_topics import inspect_topics

        reg = ensure_operations_loaded()
        spec = reg.action_spec("set_decryption")
        self.assertIsNotNone(spec)
        # 外部 JSON 传入的 _backend 内部保留键必须被 validate_args 剥离
        cleaned, err = reg.validate_args(spec, {"target": "SOV", "_backend": {"spoof": True}})
        self.assertIsNone(err)
        self.assertNotIn("_backend", cleaned)

        # Compact ACTION_HANDLERS 应自动桥接全部 L1 声明式动作
        for act in ("set_decryption", "activate_decryption_bonus", "hide_decryption", "transport_units"):
            self.assertIn(act, ACTION_HANDLERS)

        # Compact inspect_topics 应可直调 L1 注册的只读主题（如 operations_catalog）
        fake_game = SimpleNamespace(p=_FakeProc())
        insp = inspect_topics(fake_game, [{"topic": "operations_catalog"}], tag="GER")
        self.assertTrue(insp["ok"])
        self.assertEqual(insp["results"][0]["topic"], "operations_catalog")
        self.assertTrue(insp["results"][0]["ok"])

        # 干净环境（仅仓库根目录在 sys.path）下 `import calling.*` 必须可用且与裸名共享单例、不劫持标准库 profile
        probe = (
            f"import sys; sys.path.insert(0, {ROOT!r}); "
            "import profile as std_prof; "
            "import calling.offsets as co; import offsets as bo; "
            "import calling.cmdwin as cc; import cmdwin as bc; "
            "assert co is bo and cc is bc; "
            "assert not hasattr(std_prof, 'verify_live_process'); "
            "print('CLEAN_OK')"
        )
        cp = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True, timeout=15)
        self.assertEqual(cp.returncode, 0, f"clean calling.* import failed: {cp.stderr}")
        self.assertIn("CLEAN_OK", cp.stdout)

    def test_registry_dry_run_dispatch_and_capability_fail_closed(self):
        reg = ensure_operations_loaded()
        fake_game = SimpleNamespace(
            p=_FakeProc(),
            _tags=["---", "GER", "SOV"],
            player_tag=lambda: "GER",
            _c=lambda t=None: SimpleNamespace(tag="GER", tag_id=1, ptr=0x100000),
            country=lambda t: SimpleNamespace(tag=str(t).upper(), tag_id=2, ptr=0x110000),
        )
        res = reg.dispatch_action(fake_game, "set_decryption", {"target": "SOV", "start": True, "dry_run": True})
        self.assertTrue(res["ok"])
        self.assertTrue(res["dry_run"])

        # 能力域熔断拦截校验
        disabled_caps = SimpleNamespace(is_available=lambda cap: cap != "intel")
        blocked = reg.dispatch_action(
            fake_game, "set_decryption", {"target": "SOV", "dry_run": True}, capabilities=disabled_caps
        )
        self.assertFalse(blocked["ok"])
        self.assertIn("已熔断", blocked["error"])


if __name__ == "__main__":
    unittest.main()
