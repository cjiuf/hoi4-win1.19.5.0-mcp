# -*- coding: utf-8 -*-
"""第二波 12 项 T0 高价值玩法命令离线字节级布局 + 双模式路由单测。"""
from __future__ import annotations

import os
import struct
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
MCP_DIR = os.path.join(ROOT, "mcp")
for _p in (ROOT, CALLING, MCP_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from game_model import ensure_operations_loaded, logistics_ops, tactical_ops


class _FakeProc:
    def __init__(self, base: int = 0x140000000):
        self.pid = 88201
        self.base = base
        self.mem: dict[int, bytearray] = {}

    def alloc_region(self, addr: int, size: int) -> None:
        self.mem[addr] = bytearray(size)

    def _locate(self, addr: int, size: int):
        for start, buf in self.mem.items():
            if start <= addr and addr + size <= start + len(buf):
                return buf, addr - start
        raise KeyError(f"unmapped addr {addr:#x} size={size}")

    def write(self, addr: int, data: bytes) -> None:
        buf, off = self._locate(addr, len(data))
        buf[off : off + len(data)] = data

    def read(self, addr: int, size: int) -> bytes:
        buf, off = self._locate(addr, size)
        return bytes(buf[off : off + size])

    def u8(self, addr: int) -> int:
        return self.read(addr, 1)[0]

    def i32(self, addr: int) -> int:
        return struct.unpack("<i", self.read(addr, 4))[0]

    def u32(self, addr: int) -> int:
        return struct.unpack("<I", self.read(addr, 4))[0]

    def u64(self, addr: int) -> int:
        return struct.unpack("<Q", self.read(addr, 8))[0]


class _FakeBackend:
    def __init__(self, *, allow_can_exec: bool = True, post_ok: bool = True):
        self.next_ptr = 0x20000000
        self.allow_can_exec = allow_can_exec
        self.post_ok = post_ok
        self.allocated: list[tuple[int, int]] = []
        self.freed: list[int] = []
        self.fake_vtables: list[tuple[int, int]] = []
        self.posted: list[int] = []

    def alloc(self, game, size: int) -> int:
        ptr = self.next_ptr
        self.next_ptr += ((size + 0xFF) & ~0xFF)
        game.p.alloc_region(ptr, max(size, 64))
        self.allocated.append((ptr, size))
        return ptr

    def free(self, game, ptr: int) -> None:
        self.freed.append(ptr)

    def can_exec(self, game, cmd_ptr: int, can_exec_rva: int) -> bool:
        return self.allow_can_exec

    def attach_fake_vtable(self, game, cmd_ptr: int, vt_rva: int) -> None:
        self.fake_vtables.append((cmd_ptr, vt_rva))

    def post_drained(self, game, cmd_ptr: int, **kwargs):
        self.posted.append(cmd_ptr)
        return {"ok": self.post_ok, "posted": int(self.post_ok), "drained": self.post_ok}


class _FakeGame:
    def __init__(self):
        self.p = _FakeProc()
        self.og_ptr = 0x30000000
        self.p.alloc_region(self.og_ptr, 0x100)
        self.p.write(self.og_ptr + 0x38, b"\x00")
        self.div_ptr = 0x31000000
        self.p.alloc_region(self.div_ptr, 0x100)
        # ORDER_CARMY_HANDLE = 0x18
        self.p.write(self.div_ptr + 0x18, struct.pack("<ii", 51, 777))

    def player_tag(self):
        return "GER"

    def _c(self, tag=None):
        return types.SimpleNamespace(tag=str(tag or "GER").upper(), tag_id=7, ptr=0x40000000)

    def order_groups(self, tag=None):
        return {"groups": [{"name": "1. Armee", "ptr": hex(self.og_ptr), "handle": [68, 101]}]}

    def production_lines(self, tag=None, include_obsolete=True):
        return [{"line": 0, "equipment": "infantry_equipment_2", "handle": [56, 202]}]

    def division_templates(self, tag=None):
        return [{"index": 0, "name": "Kavallerie-Division", "handle": [52, 303]}]

    def training_lines(self, tag=None):
        return [{"index": 0, "line_handle": [58, 404]}]

    def find_focus(self, key, tag=None):
        return 0x50001234 if key == "GER_rhineland" else 0

    def states(self, tag=None):
        return [{"id": 64, "ptr": hex(0x60004321)}]


class TestWave2T0Operations(unittest.TestCase):
    def test_motorization_and_readback_verify(self):
        g = _FakeGame()
        be = _FakeBackend()

        # 模拟引擎 Execute 将 +0x38 置为 2（heavy_motorized）
        orig_post = be.post_drained

        def _post_and_mutate(game, cmd_ptr, **kw):
            lvl = game.p.u8(cmd_ptr + 0x30)
            game.p.write(game.og_ptr + 0x38, bytes([lvl]))
            return orig_post(game, cmd_ptr, **kw)

        be.post_drained = _post_and_mutate
        res = logistics_ops.set_army_motorization(g, "1. Armee", "heavy_motorized", backend=be)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["verified"], {"motorization_after": 2, "matched": True})
        cmd = int(res["cmd_ptr"], 16)
        self.assertEqual(g.p.u64(cmd + 0x28), (68 | (101 << 32)))
        self.assertEqual(g.p.u8(cmd + 0x30), 2)

        with self.assertRaises(ValueError):
            logistics_ops.set_army_motorization(g, "1. Armee", 9, backend=be)

    def test_build_railway_writes_i32_array_and_frees_on_reject(self):
        g = _FakeGame()
        be = _FakeBackend(allow_can_exec=True)
        res = logistics_ops.build_railway(g, [6521, 6522, 6523], level=3, move_to_top=True, backend=be)
        self.assertTrue(res["ok"], res)
        cmd = int(res["cmd_ptr"], 16)
        self.assertEqual(g.p.i32(cmd + 0x28), 7)
        self.assertEqual(g.p.i32(cmd + 0x48), 3)
        self.assertEqual(g.p.u8(cmd + 0x4C), 1)
        arr_ptr, cap, cnt, alloc_va = struct.unpack("<QiiQ", g.p.read(cmd + 0x30, 24))
        self.assertEqual((cap, cnt), (3, 3))
        self.assertGreater(alloc_va, g.p.base)
        self.assertEqual(struct.unpack("<3i", g.p.read(arr_ptr, 12)), (6521, 6522, 6523))
        self.assertEqual(be.freed, [])  # 已入队严禁释放

        # CanExecute 拒绝时必须释放全部堆分配（cmd + i32 数组）
        be_rej = _FakeBackend(allow_can_exec=False)
        res_rej = logistics_ops.build_railway(g, [10, 11], level=2, backend=be_rej)
        self.assertFalse(res_rej["ok"])
        self.assertEqual(res_rej["rejected"], "can_execute_false")
        self.assertEqual(len(be_rej.freed), 2)

    def test_naval_access_repair_priority_convert_and_garrison_template(self):
        g = _FakeGame()
        be = _FakeBackend()

        r_nav = logistics_ops.set_naval_region_access(g, [16, 18], access="blocked", backend=be)
        self.assertTrue(r_nav["ok"])
        cmd_nav = int(r_nav["cmd_ptr"], 16)
        self.assertEqual(g.p.i32(cmd_nav + 0x28), 7)
        self.assertEqual(g.p.u8(cmd_nav + 0x48), 2)
        self.assertEqual(g.p.u8(cmd_nav + 0x49), 0)
        arr_ptr, cap, cnt, _ = struct.unpack("<QiiQ", g.p.read(cmd_nav + 0x30, 24))
        self.assertEqual((cap, cnt), (2, 2))
        self.assertEqual(struct.unpack("<2i", g.p.read(arr_ptr, 8)), (16, 18))

        r_rep = logistics_ops.set_max_repair_factories(g, 12, backend=be)
        self.assertTrue(r_rep["ok"])
        self.assertEqual(g.p.i32(int(r_rep["cmd_ptr"], 16) + 0x2C), 12)

        for cat, expected_cls in (
            ("reinforcement", "CSetCountryReinforcementPriorityCommand"),
            ("upgrade", "CSetCountryUpgradePriorityCommand"),
            ("garrison", "CSetCountryGarrisonPriorityCommand"),
        ):
            r_pr = logistics_ops.set_equipment_priority(g, cat, "high", backend=be)
            self.assertTrue(r_pr["ok"])
            self.assertEqual(r_pr["command"], expected_cls)
            self.assertEqual(g.p.i32(int(r_pr["cmd_ptr"], 16) + 0x2C), 2)

        r_cv = logistics_ops.set_production_convert(g, 0, convert=True, backend=be)
        self.assertTrue(r_cv["ok"])
        cmd_cv = int(r_cv["cmd_ptr"], 16)
        self.assertEqual(g.p.u64(cmd_cv + 0x28), 56 | (202 << 32))
        self.assertEqual(g.p.u8(cmd_cv + 0x30), 1)

        r_gt = logistics_ops.set_main_garrison_template(g, "Kavallerie-Division", backend=be)
        self.assertTrue(r_gt["ok"])
        cmd_gt = int(r_gt["cmd_ptr"], 16)
        self.assertEqual(g.p.i32(cmd_gt + 0x28), 7)
        self.assertEqual(g.p.u64(cmd_gt + 0x2C), 52 | (303 << 32))

    def test_tactical_ops_redeploy_deploy_disband_bypass_and_scorch(self):
        g = _FakeGame()
        be = _FakeBackend()

        r_sr = tactical_ops.strategic_redeploy(g, 6521, divisions=[hex(g.div_ptr)], append=True, backend=be)
        self.assertTrue(r_sr["ok"], r_sr)
        cmd_sr = int(r_sr["results"][0]["cmd_ptr"], 16)
        self.assertEqual(g.p.u32(cmd_sr + 0x30), 0x364A)
        self.assertEqual(g.p.u64(cmd_sr + 0x38), 51 | (777 << 32))
        self.assertEqual(g.p.i32(cmd_sr + 0x40), 6521)
        self.assertEqual(g.p.u8(cmd_sr + 0x44), 1)

        r_dep = tactical_ops.deploy_training_line(g, conveyor_index=0, backend=be)
        self.assertTrue(r_dep["ok"])
        self.assertEqual(g.p.u64(int(r_dep["cmd_ptr"], 16) + 0x28), 58 | (404 << 32))

        r_dis = tactical_ops.disband_divisions(g, [hex(g.div_ptr)], backend=be)
        self.assertTrue(r_dis["ok"])
        cmd_dis = int(r_dis["results"][0]["cmd_ptr"], 16)
        self.assertEqual(g.p.u64(cmd_dis + 0x28), 51 | (777 << 32))
        self.assertEqual(g.p.u8(cmd_dis + 0x30), 0)
        self.assertEqual(g.p.i32(cmd_dis + 0x34), 7)

        r_bp = tactical_ops.bypass_focus(g, "GER_rhineland", backend=be)
        self.assertTrue(r_bp["ok"])
        cmd_bp = int(r_bp["cmd_ptr"], 16)
        self.assertEqual(g.p.i32(cmd_bp + 0x28), 7)
        self.assertEqual(g.p.u64(cmd_bp + 0x30), 0x50001234)

        r_sc = tactical_ops.set_scorched_state(g, 64, scorched=True, backend=be)
        self.assertTrue(r_sc["ok"])
        cmd_sc = int(r_sc["cmd_ptr"], 16)
        self.assertEqual(g.p.i32(cmd_sc + 0x28), 7)
        self.assertEqual(g.p.u64(cmd_sc + 0x30), 0x60004321)
        self.assertEqual(g.p.u8(cmd_sc + 0x38), 1)

    def test_dual_mode_registry_compact_and_full_wiring(self):
        """12 个新操作在 L1 registry、Compact Plan DSL 与 Full MCP 三处严格对齐。"""
        import server as MCP
        from mcp_server.compact import actions as compact_actions
        from mcp_server.compact.specs import validate_plan

        reg = ensure_operations_loaded()
        full_names = {t["name"] for t in MCP.TOOLS}
        wave2_actions = [
            "set_army_motorization", "build_railway", "set_naval_region_access",
            "set_max_repair_factories", "set_equipment_priority", "set_production_convert",
            "set_main_garrison_template", "strategic_redeploy", "deploy_training_line",
            "disband_divisions", "bypass_focus", "set_scorched_state",
        ]
        for act in wave2_actions:
            self.assertIsNotNone(reg.action_spec(act), f"missing L1 action: {act}")
            self.assertIn(f"hoi4_{act}", full_names, f"missing Full MCP tool: hoi4_{act}")

        sample_plan = [
            {"op": "set_army_motorization", "args": {"orders_group": "1. Armee", "level": "motorized", "dry_run": True}},
            {"op": "build_railway", "args": {"provinces": [100, 101], "level": 2, "dry_run": True}},
            {"op": "set_naval_region_access", "args": {"regions": [16], "access": "blocked", "dry_run": True}},
            {"op": "set_max_repair_factories", "args": {"max_factories": 10, "dry_run": True}},
            {"op": "set_equipment_priority", "args": {"category": "reinforcement", "priority": "high", "dry_run": True}},
            {"op": "set_production_convert", "args": {"line": 0, "convert": True, "dry_run": True}},
            {"op": "set_main_garrison_template", "args": {"template": "Kavallerie-Division", "dry_run": True}},
            {"op": "strategic_redeploy", "args": {"target_province": 6521, "divisions": ["0x31000000"], "dry_run": True}},
            {"op": "deploy_training_line", "args": {"conveyor_index": 0, "dry_run": True}},
            {"op": "disband_divisions", "args": {"divisions": ["0x31000000"], "dry_run": True}},
            {"op": "bypass_focus", "args": {"focus_key": "GER_rhineland", "dry_run": True}},
            {"op": "set_scorched_state", "args": {"state_id": 64, "scorched": True, "dry_run": True}},
        ]
        ok_plan, errs = validate_plan({"actions": sample_plan})
        self.assertTrue(ok_plan, f"Compact plan validation errors: {errs}")
        self.assertEqual(errs, [])
        g = _FakeGame()
        for step in sample_plan:
            out = compact_actions.dispatch_action(g, step["op"], step["args"], "GER")
            self.assertTrue(out.get("ok"), f"Compact dry_run failed for {step['op']}: {out}")


if __name__ == "__main__":
    unittest.main()
