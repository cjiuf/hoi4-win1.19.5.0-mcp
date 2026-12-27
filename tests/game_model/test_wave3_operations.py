# -*- coding: utf-8 -*-
"""第三波全链路离线单测：州抵抗/顺从度实证偏移、Compact 差集补齐、13 项新操作与 7 项新多态外交。"""
from __future__ import annotations

import os
import struct
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
CALLING = os.path.join(ROOT, "calling")
if CALLING not in sys.path:
    sys.path.insert(0, CALLING)

import offsets as O  # noqa: E402
from calling.cmdwin_sub import constants as CW_CONST  # noqa: E402
from calling.domains._eb_states import _read_state_occupation  # noqa: E402
from game_model import ensure_operations_loaded  # noqa: E402
from game_model.air_ops import (  # noqa: E402
    delete_air_wings,
    detach_air_wings,
    set_air_wing_aggressiveness,
    set_air_wing_day_night,
    split_air_wing,
)
from game_model.diplomacy_ops import create_faction, request_foreign_manpower  # noqa: E402
from game_model.theater_navy_ops import (  # noqa: E402
    merge_armies,
    navy_repair_now,
    set_naval_deployment_target,
    set_state_garrison_template,
    support_attack,
    update_supply_node_settings,
)
from mcp_server.compact.actions import ACTION_HANDLERS, dispatch_action  # noqa: E402
from mcp_server.compact.specs import ALLOWED_ACTIONS, validate_plan  # noqa: E402


class _FakeProc:
    def __init__(self, base=0x140000000):
        self.base = base
        self.mem: dict[int, int] = {}

    def write(self, addr: int, data: bytes):
        base = int(addr)
        for i, b in enumerate(data):
            self.mem[base + i] = b

    def read(self, addr: int, size: int) -> bytes:
        base = int(addr)
        return bytes(self.mem.get(base + i, 0) for i in range(size))

    def i32(self, addr: int) -> int:
        return struct.unpack("<i", self.read(addr, 4))[0]

    def u64(self, addr: int) -> int:
        return struct.unpack("<Q", self.read(addr, 8))[0]

    def i64(self, addr: int) -> int:
        return struct.unpack("<q", self.read(addr, 8))[0]


class _FakeBackend:
    def __init__(self, can_ok=True, posted=1):
        self._next = 0x70000000
        self.can_ok = can_ok
        self.posted = posted
        self.allocs: list[tuple[int, int]] = []
        self.frees: list[tuple[int, int]] = []
        self.vts: list[tuple[int, int]] = []
        self.posted_cmds: list[int] = []

    def alloc(self, game, size: int) -> int:
        addr = self._next
        self._next += ((size + 0xFF) & ~0xFF)
        game.p.write(addr, b"\x00" * size)
        self.allocs.append((addr, size))
        return addr

    def free(self, game, addr: int, size: int = 0) -> None:
        self.frees.append((addr, size))

    def fake_vtable(self, game, vt_rva: int, size: int = 0x230) -> int:
        return 0x60000000

    def attach_fake_vtable(self, game, obj: int, vt_rva: int) -> None:
        self.vts.append((obj, vt_rva))

    def can_exec(self, game, cmd: int, fn_rva: int) -> bool:
        return self.can_ok

    def post_drained(self, game, cmd: int, seconds: float = 2.0) -> dict:
        self.posted_cmds.append(cmd)
        return {"posted": self.posted, "drained": bool(self.posted)}


class _FakeCountry:
    def __init__(self, tag: str, tag_id: int):
        self.tag = tag
        self.tag_id = tag_id


class _FakeGame:
    def __init__(self):
        self.p = _FakeProc()
        self._inj = object()
        self.calls: list[tuple[int, tuple]] = []
        self.parity_calls: list[tuple[str, tuple, dict]] = []
        self._countries = {
            "GER": _FakeCountry("GER", 12),
            "ITA": _FakeCountry("ITA", 15),
            "POL": _FakeCountry("POL", 22),
        }

    def my_tag(self):
        return "GER"

    def player_tag(self):
        return "GER"

    def _c(self, tag=None):
        t = (tag or "GER").upper()
        return self._countries[t]

    def call(self, fn_va: int, args: tuple, **kwargs):
        self.calls.append((fn_va, args))
        return 0

    def order_groups(self, tag=None):
        return [
            {"name": "1st Army", "ptr": "0x200000", "handle": [41, 101]},
            {"name": "2nd Army", "ptr": "0x201000", "handle": [41, 102]},
            {"name": "3rd Army", "ptr": "0x202000", "handle": [41, 103]},
        ]

    def division_templates(self, tag=None):
        return [{"name": "MP Cavalry", "ptr": "0x300000", "handle": [33, 55]}]

    # Compact Part 3B 差集打桩
    def set_continuous_focus(self, key, tag=None):
        self.parity_calls.append(("set_continuous_focus", (key, tag), {}))
        return {"ok": True, "key": key}

    def drop_continuous_focus(self, tag=None):
        self.parity_calls.append(("drop_continuous_focus", (tag,), {}))
        return {"ok": True}

    def remove_idea(self, key, tag=None):
        self.parity_calls.append(("remove_idea", (key, tag), {}))
        return {"ok": True, "key": key}

    def remove_production_line(self, line, tag=None):
        self.parity_calls.append(("remove_production_line", (line, tag), {}))
        return {"ok": True, "line": line}

    def set_production_line_equipment(self, line, eq, tag=None, dry_run=False, **kw):
        self.parity_calls.append(("set_production_line_equipment", (line, eq, tag, dry_run), kw))
        return {"ok": True, "line": line, "equipment": eq}

    def promote_general(self, character, tag=None):
        self.parity_calls.append(("promote_general", (character, tag), {}))
        return {"ok": True, "character": character}

    def recruit_unit_leader(self, ltype=0, tag=None, dry_run=False):
        self.parity_calls.append(("recruit_unit_leader", (ltype, tag), {"dry_run": dry_run}))
        return {"ok": True, "type": ltype}

    def move_divisions(self, divs, prov, og, tag, mode, wait, limit, force, spread=False, max_per_province=None):
        self.parity_calls.append(("move_divisions", (prov, og, mode), {"spread": spread}))
        return {"ok": True, "province": prov}

    def assign_divisions_to_front(self, og, enemy_tag, mode, divs):
        self.parity_calls.append(("assign_divisions_to_front", (og, enemy_tag, mode, divs), {}))
        return {"ok": True}

    def execute_plan(self, og, oid, **kw):
        self.parity_calls.append(("execute_plan", (og, oid), kw))
        return {"ok": True, "order_id": oid, **kw}


class TestWave3Operations(unittest.TestCase):
    def test_state_resistance_and_compliance_offsets_and_reader(self):
        self.assertEqual(O.ST_RESISTANCE_OBJ, 0x268)
        self.assertEqual(O.ST_RESISTANCE, 0x278)
        self.assertEqual(O.ST_COMPLIANCE, 0x2A8)
        self.assertEqual(O.ST_RESISTANCE_TARGET, 0x290)
        self.assertEqual(O.ST_RESISTANCE_ACTIVE, 0x470)

        p = _FakeProc()
        state_va = 0x500000
        buf = bytearray(0x500)
        struct.pack_into("<q", buf, O.ST_RESISTANCE, 34500)        # 34.5%
        struct.pack_into("<q", buf, O.ST_COMPLIANCE, 61250)        # 61.25%
        struct.pack_into("<q", buf, O.ST_RESISTANCE_TARGET, 40000) # 40.0%
        buf[O.ST_RESISTANCE_ACTIVE] = 1
        p.write(state_va, bytes(buf))

        res, comp, tgt, active = _read_state_occupation(p, state_va, is_core=False)
        self.assertAlmostEqual(res, 0.345)
        self.assertAlmostEqual(comp, 0.613)
        self.assertAlmostEqual(tgt, 0.4)
        self.assertTrue(active)

        # 核心州且 operational_status == 0 时保持 None 语义
        buf[O.ST_RESISTANCE_ACTIVE] = 0
        p.write(state_va, bytes(buf))
        res_c, comp_c, tgt_c, active_c = _read_state_occupation(p, state_va, is_core=True)
        self.assertIsNone(res_c)
        self.assertIsNone(comp_c)
        self.assertIsNone(tgt_c)
        self.assertFalse(active_c)

    def test_new_diplomatic_actions_registered_in_both_catalogs(self):
        expected_7 = {
            "request_market_access",
            "request_license_access",
            "peace_proposal",
            "transfer_spymaster",
            "transfer_head_of_operations",
            "transfer_head_of_cryptology",
            "transfer_head_of_counter_intel",
        }
        self.assertTrue(expected_7.issubset(set(CW_CONST.DIPLO_ACTION_SPECS.keys())))
        for act in expected_7:
            ok, errs = validate_plan({"actions": [{"op": "diplomatic_action", "args": {"action": act, "target": "ITA", "dry_run": True}}]})
            self.assertTrue(ok, f"diplomatic_action={act} 校验失败: {errs}")

    def test_theater_navy_and_air_commands_exact_memory_layouts(self):
        g = _FakeGame()
        b = _FakeBackend()

        # 1. set_state_garrison_template
        r1 = set_state_garrison_template(g, 10, "MP Cavalry", backend=b)
        self.assertTrue(r1["ok"])
        cmd1 = b.posted_cmds[-1]
        self.assertEqual(g.p.i32(cmd1 + 0x28), 12)
        self.assertEqual(g.p.i32(cmd1 + 0x2C), 10)
        self.assertEqual(g.p.u64(cmd1 + 0x30), 33 | (55 << 32))

        # 2. update_supply_node_settings
        r2 = update_supply_node_settings(g, 6521, motorization="heavy", disable_for_allies=True, backend=b)
        self.assertTrue(r2["ok"])
        cmd2 = b.posted_cmds[-1]
        self.assertEqual(g.p.i32(cmd2 + 0x28), 12)
        self.assertEqual(g.p.read(cmd2 + 0x2C, 4), bytes([1, 1, 2, 1]))
        self.assertEqual(g.p.i32(cmd2 + 0x30), 6521)

        # 3. navy_repair_now
        r3 = navy_repair_now(g, [50, 7], port_province=6389, backend=b)
        self.assertTrue(r3["ok"])
        cmd3 = b.posted_cmds[-1]
        self.assertEqual(g.p.u64(cmd3 + 0x28), 50 | (7 << 32))
        self.assertEqual(g.p.i32(cmd3 + 0x30), 6389)

        # 4. set_naval_deployment_target
        r4 = set_naval_deployment_target(g, [60, 9], task_force=[50, 7], fleet=[51, 3], port_province=6389, backend=b)
        self.assertTrue(r4["ok"])
        cmd4 = b.posted_cmds[-1]
        self.assertEqual(g.p.u64(cmd4 + 0x28), 60 | (9 << 32))
        self.assertEqual(g.p.u64(cmd4 + 0x30), 50 | (7 << 32))
        self.assertEqual(g.p.u64(cmd4 + 0x38), 51 | (3 << 32))
        self.assertEqual(g.p.i32(cmd4 + 0x40), 6389)

        # 5. support_attack
        r5 = support_attack(g, 3544, divisions=[[20, 88]], backend=b)
        self.assertTrue(r5["ok"])
        cmd5 = b.posted_cmds[-1]
        self.assertEqual(g.p.u64(cmd5 + 0x28), 20 | (88 << 32))
        self.assertEqual(g.p.i32(cmd5 + 0x30), 3544)

        # 6. merge_armies
        r6 = merge_armies(g, "1st Army", ["2nd Army", "3rd Army"], backend=b)
        self.assertTrue(r6["ok"])
        cmd6 = b.posted_cmds[-1]
        self.assertEqual(g.p.u64(cmd6 + 0x28), 41 | (101 << 32))
        self.assertEqual(g.p.i32(cmd6 + 0x3C), 2)

        # 7-11. 5 条空军联队命令
        r7 = set_air_wing_day_night(g, [80, 11], "night", backend=b)
        self.assertTrue(r7["ok"])
        self.assertEqual(g.p.i32(b.posted_cmds[-1] + 0x30), 1)

        r8 = set_air_wing_aggressiveness(g, [80, 11], "high", backend=b)
        self.assertTrue(r8["ok"])
        self.assertEqual(g.p.i32(b.posted_cmds[-1] + 0x30), 2)

        r9 = split_air_wing(g, [80, 11], count=50, backend=b)
        self.assertTrue(r9["ok"])
        self.assertEqual(g.p.i32(b.posted_cmds[-1] + 0x30), 50)

        r10 = delete_air_wings(g, [[80, 11], [80, 12]], backend=b)
        self.assertTrue(r10["ok"])
        cmd10 = b.posted_cmds[-1]
        self.assertEqual(g.p.i32(cmd10 + 0x34), 2)
        self.assertEqual(g.p.i32(cmd10 + 0x40), 12)

        r11 = detach_air_wings(g, [[80, 11]], backend=b)
        self.assertTrue(r11["ok"])
        self.assertEqual(g.p.i32(b.posted_cmds[-1] + 0x34), 1)

    def test_param_diplo_create_faction_sso_heap_and_refuse_cleanup(self):
        g = _FakeGame()
        b = _FakeBackend()

        # 短阵营名（SSO <= 15B）
        r_short = create_faction(g, "ITA", "Iron Pact", backend=b)
        self.assertTrue(r_short["ok"])
        act_addr = b.allocs[0][0]
        self.assertEqual(g.p.read(act_addr + 0x78, 9), b"Iron Pact")
        self.assertEqual(g.p.u64(act_addr + 0x88), 9)
        self.assertEqual(g.p.u64(act_addr + 0x90), 15)

        # 长阵营名（> 15B 远程堆分配）+ CanExecute 拒令释放全部堆块
        b_refuse = _FakeBackend(can_ok=False)
        r_long = create_faction(g, "ITA", "Continental Defense Coalition", backend=b_refuse)
        self.assertFalse(r_long["ok"])
        self.assertFalse(r_long["can_execute"])
        self.assertEqual(len(b_refuse.frees), 3)  # heap str + cmd + act 全部回收

        # request_foreign_manpower
        r_mp = request_foreign_manpower(g, "ITA", 50000, backend=b)
        self.assertTrue(r_mp["ok"])
        mp_act = b.allocs[-2][0]
        self.assertEqual(g.p.i32(mp_act + 0x78), 50000)

    def test_compact_parity_and_wave3_registry_routing(self):
        reg = ensure_operations_loaded()
        wave3_ops = [
            "set_state_garrison_template",
            "update_supply_node_settings",
            "navy_repair_now",
            "set_naval_deployment_target",
            "support_attack",
            "merge_armies",
            "set_air_wing_day_night",
            "set_air_wing_aggressiveness",
            "split_air_wing",
            "delete_air_wings",
            "detach_air_wings",
            "create_faction",
            "request_foreign_manpower",
        ]
        for op in wave3_ops:
            self.assertIsNotNone(reg.action_spec(op), f"L1 REGISTRY 缺少 {op}")
            self.assertIn(op, ALLOWED_ACTIONS)
            self.assertIn(op, ACTION_HANDLERS)

        # 验证 Part 3B 12 项差集通过 Compact Plan DSL 校验与分发
        g = _FakeGame()
        sample_plan = {
            "actions": [
                {"op": "set_continuous_focus", "args": {"key": "continuous_repair"}},
                {"op": "drop_continuous_focus", "args": {}},
                {"op": "remove_idea", "args": {"key": "mefo_bills_1"}},
                {"op": "remove_production_line", "args": {"line": 2}},
                {"op": "set_production_line_equipment", "args": {"line": 0, "equipment": "infantry_equipment_2"}},
                {"op": "promote_general", "args": {"character": "GER_erwin_rommel"}},
                {"op": "recruit_unit_leader", "args": {"type": 0, "dry_run": True}},
                {"op": "move_divisions", "args": {"province": 6521, "orders_group": "0x200000"}},
                {"op": "assign_divisions", "args": {"orders_group": "0x200000", "enemy_tag": "POL"}},
                {"op": "execute_plan", "args": {"orders_group": "0x200000", "executing": False}},
                {"op": "create_faction", "args": {"target": "ITA", "faction_name": "Axis II", "dry_run": True}},
                {"op": "request_foreign_manpower", "args": {"target": "ITA", "amount": 25000, "dry_run": True}},
            ]
        }
        ok, errs = validate_plan(sample_plan)
        self.assertTrue(ok, f"Plan 校验失败: {errs}")
        for step in sample_plan["actions"]:
            res = dispatch_action(g, step["op"], step["args"], "GER")
            self.assertTrue(res.get("ok"), f"{step['op']} 执行失败: {res}")


if __name__ == "__main__":
    unittest.main()
