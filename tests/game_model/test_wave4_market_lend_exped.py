# -*- coding: utf-8 -*-
"""第四波离线单测：远征军、租借法案与国际军火市场挂售/撤回/清空/自动审批/采购合同。"""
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

from game_model import ensure_operations_loaded  # noqa: E402
from game_model._abi_offsets import load_scalars  # noqa: E402
from game_model.market_lend_ops import (  # noqa: E402
    market_clear_stockpile,
    market_purchase_equipment,
    market_sell_equipment,
    market_set_automation,
    send_expeditionary_force,
    send_lend_lease,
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
        self._next = 0x71000000
        self.can_ok = can_ok
        self.posted = posted
        self.allocs: list[tuple[int, int]] = []
        self.frees: list[int] = []
        self.posted_cmds: list[int] = []
        self.vtable_sizes: list[tuple[int, int]] = []

    def alloc(self, game, size: int) -> int:
        addr = self._next
        self._next += ((size + 0xFF) & ~0xFF)
        game.p.write(addr, b"\x00" * size)
        self.allocs.append((addr, size))
        return addr

    def free(self, game, addr: int) -> None:
        self.frees.append(addr)

    def fake_vtable(self, game, vt_rva: int, size: int = 0x230) -> int:
        self.vtable_sizes.append((vt_rva, size))
        return 0x60000000

    def attach_fake_vtable(self, game, obj: int, vt_rva: int) -> None:
        return None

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
    def __init__(self, *, can_make_contract: int = 1):
        self.p = _FakeProc()
        self._inj = object()
        self.can_make_contract = can_make_contract
        self.calls: list[tuple[int, tuple]] = []
        self._countries = {
            "GER": _FakeCountry("GER", 12),
            "ITA": _FakeCountry("ITA", 15),
            "SWE": _FakeCountry("SWE", 31),
        }
        sc = load_scalars()
        gs_va = 0x5000000
        mkt_va = 0x5100000
        self.p.write(self.p.base + int(sc["G_GAMESTATE"]), struct.pack("<Q", gs_va))
        self.p.write(gs_va + int(sc["GS_INTERNATIONAL_MARKET"]), struct.pack("<Q", mkt_va))
        self.p.write(gs_va + int(sc["GS_DATE_TICK"]), struct.pack("<i", 19410622))

    def player_tag(self):
        return "GER"

    def _c(self, tag=None):
        return self._countries[(tag or "GER").upper()]

    def equipment_variants(self, tag=None):
        t = (tag or "GER").upper()
        if t == "SWE":
            return {"variants": [{"key": "infantry_equipment_1", "name": "Mauser m/38", "ptr": "0x920000"}]}
        return {
            "variants": [
                {"key": "infantry_equipment_1", "name": "Kar98k", "ptr": "0x910000"},
                {"key": "artillery_equipment_1", "name": "leFH 18", "ptr": "0x910100"},
            ]
        }

    def call(self, fn_va: int, args: tuple, **kwargs):
        self.calls.append((fn_va, args))
        sc = load_scalars()
        if fn_va == self.p.base + int(sc["MARKET_FN_CAN_MAKE_CONTRACT"]):
            return self.can_make_contract
        return 0


class TestWave4MarketLendExped(unittest.TestCase):
    def test_send_expeditionary_force_layout_and_refuse_cleanup(self):
        g = _FakeGame()
        b = _FakeBackend()
        res = send_expeditionary_force(g, "ITA", divisions=[[20, 101], [20, 102]], backend=b)
        self.assertTrue(res["ok"])
        self.assertEqual(res["divisions_count"], 2)
        act = b.allocs[0][0]
        self.assertEqual(g.p.i32(act + 0x14), 12)
        self.assertEqual(g.p.i32(act + 0x1C), 15)
        self.assertEqual(g.p.i32(act + 0x84), 2)

        b_ref = _FakeBackend(can_ok=False)
        res_ref = send_expeditionary_force(g, "ITA", divisions=[[20, 101]], backend=b_ref)
        self.assertFalse(res_ref["ok"])
        self.assertEqual(len(b_ref.frees), 3)  # handle array + cmd + act

    def test_send_lend_lease_calls_pctor_and_equipment_storage_add(self):
        sc = load_scalars()
        g = _FakeGame()
        b = _FakeBackend()
        res = send_lend_lease(
            g,
            "ITA",
            once={"infantry_equipment_1": 1500},
            monthly={"artillery_equipment_1": 50},
            production_pct={"infantry_equipment_1": 25},
            fuel_daily=12.5,
            fuel_percentage=10,
            backend=b,
        )
        self.assertTrue(res["ok"])
        act = b.allocs[0][0]
        self.assertEqual(g.p.i64(act + 0x78), 1250000)
        self.assertEqual(g.p.i64(act + 0x80), 10000)

        pctor_va = g.p.base + int(sc["DIPLO_ACT_LEND_LEASE_PCTOR"])
        add_va = g.p.base + int(sc["EQ_STORAGE_ADD"])
        pctor_calls = [c for c in g.calls if c[0] == pctor_va]
        add_calls = [c for c in g.calls if c[0] == add_va]
        self.assertEqual(len(pctor_calls), 1)
        self.assertEqual(len(add_calls), 3)
        # 验证三个槽位偏移 +0x88 (monthly), +0xC8 (pct), +0x108 (once)
        self.assertEqual(add_calls[0][1], (act + 0x88, 0x910100, 50 * 100000))
        self.assertEqual(add_calls[1][1], (act + 0xC8, 0x910000, 25000))
        self.assertEqual(add_calls[2][1], (act + 0x108, 0x910000, 1500 * 100000))

    def test_market_sell_clear_and_automation(self):
        sc = load_scalars()
        g = _FakeGame()
        b = _FakeBackend()

        r_sell = market_sell_equipment(
            g,
            reserve={"infantry_equipment_1": 2000},
            release={"artillery_equipment_1": 100},
            backend=b,
        )
        self.assertTrue(r_sell["ok"])
        cmd = b.posted_cmds[-1]
        self.assertEqual(g.p.i32(cmd + 0xA8), 12)
        add_va = g.p.base + int(sc["EQ_STORAGE_ADD"])
        add_calls = [c[1] for c in g.calls if c[0] == add_va]
        self.assertIn((cmd + 0x28, 0x910000, 2000 * 100000), add_calls)
        self.assertIn((cmd + 0x68, 0x910100, 100 * 100000), add_calls)

        r_clr = market_clear_stockpile(g, backend=b)
        self.assertTrue(r_clr["ok"])
        self.assertEqual(g.p.i32(b.posted_cmds[-1] + 0x28), 12)

        r_auto = market_set_automation(g, True, backend=b)
        self.assertTrue(r_auto["ok"])
        self.assertEqual(g.p.i32(b.posted_cmds[-1] + 0x28), 12)
        self.assertEqual(g.p.read(b.posted_cmds[-1] + 0x2C, 1)[0], 1)

    def test_market_purchase_draft_and_can_make_contract_gate(self):
        sc = load_scalars()
        g = _FakeGame(can_make_contract=1)
        b = _FakeBackend()
        res = market_purchase_equipment(
            g, "SWE", {"infantry_equipment_1": 500}, factories=3, backend=b
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["seller"], "SWE")
        self.assertEqual(res["factories"], 3)
        # 校验 draft 写入 seller=31, buyer=12, speed=3 且调用了 MakeContractDefinition 与 param_ctor
        draft_va = b.allocs[1][0]
        self.assertEqual(g.p.i32(draft_va + 0x00), 31)
        self.assertEqual(g.p.i32(draft_va + 0x04), 12)
        self.assertEqual(g.p.i32(draft_va + 0x68), 3)
        called_vas = [c[0] for c in g.calls]
        self.assertIn(g.p.base + int(sc["MARKET_FN_CAN_MAKE_CONTRACT"]), called_vas)
        self.assertIn(g.p.base + int(sc["MARKET_FN_MAKE_CONTRACT"]), called_vas)
        self.assertIn(g.p.base + int(sc["DIPLO_ACT_MARKET_PURCHASE_PCTOR"]), called_vas)

        # 引擎 CanMakeContractDefinition 拒绝时必须安全拦截并回收全部堆块
        g_deny = _FakeGame(can_make_contract=0)
        b_deny = _FakeBackend()
        res_deny = market_purchase_equipment(
            g_deny, "SWE", {"infantry_equipment_1": 500}, factories=2, backend=b_deny
        )
        self.assertFalse(res_deny["ok"])
        self.assertIn("CanMakeContractDefinition", res_deny["error"])
        self.assertEqual(len(b_deny.posted_cmds), 0)
        self.assertEqual(len(b_deny.frees), 3)  # draft + out_def + act

    def test_wave4_registry_and_compact_plan_dsl_routing(self):
        reg = ensure_operations_loaded()
        ops = (
            "send_expeditionary_force",
            "send_lend_lease",
            "market_sell_equipment",
            "market_clear_stockpile",
            "market_set_automation",
            "market_purchase_equipment",
        )
        for op in ops:
            self.assertIsNotNone(reg.action_spec(op))
            self.assertIn(op, ALLOWED_ACTIONS)
            self.assertIn(op, ACTION_HANDLERS)

        g = _FakeGame()
        plan = {
            "actions": [
                {"op": "send_expeditionary_force", "args": {"target": "ITA", "divisions": ["0x100001"], "dry_run": True}},
                {"op": "send_lend_lease", "args": {"target": "ITA", "once": {"infantry_equipment_1": 500}, "dry_run": True}},
                {"op": "market_sell_equipment", "args": {"reserve": {"infantry_equipment_1": 1000}, "dry_run": True}},
                {"op": "market_clear_stockpile", "args": {"dry_run": True}},
                {"op": "market_set_automation", "args": {"auto_accept": True, "dry_run": True}},
                {"op": "market_purchase_equipment", "args": {"seller": "SWE", "equipments": {"infantry_equipment_1": 300}, "factories": 2, "dry_run": True}},
            ]
        }
        ok, errs = validate_plan(plan)
        self.assertTrue(ok, f"Wave 4 Plan 校验失败: {errs}")
        for step in plan["actions"]:
            res = dispatch_action(g, step["op"], step["args"], "GER")
            self.assertTrue(res.get("ok"), f"{step['op']} dry_run 失败: {res}")


    def test_live_regressions_packed_handle_variant_ptr_and_vtable_size(self):
        """实机回归：打包句柄不误判为堆指针、stockpile.variant_ptr 可解析、CLendLeaseAction 假虚表 >= 0x240。"""
        from game_model._abi_offsets import is_live_cpp_ptr
        from game_model._equip_storage import resolve_variant_ptr

        # 1. 打包句柄 0x100000045 不对齐且不在虚表区间，绝不可当作 C++ 对象指针解引用
        p = _FakeProc(base=0x7FF780000000)
        self.assertFalse(is_live_cpp_ptr(p, 0x100000045))
        p.write(0x13CF72242B0, struct.pack("<Q", 0x7FF7829F7748))
        self.assertTrue(is_live_cpp_ptr(p, 0x13CF72242B0))

        # 2. equipment_stockpile 返回 variant_ptr 字段时精准解析
        class _StockGame:
            def equipment_variants(self, tag=None):
                return {"variants": []}

            def equipment_stockpile(self, tag=None):
                return {
                    "stockpile": [
                        {"equipment": "artillery_equipment_1", "variant_ptr": "0x13d279888e0", "count": 1736.0}
                    ]
                }

        self.assertEqual(resolve_variant_ptr(_StockGame(), "artillery_equipment_1", "GER"), 0x13D279888E0)

        # 3. send_lend_lease 创建的假虚表必须 >= 0x240 覆盖 72 槽 CLendLeaseAction 虚表
        g = _FakeGame()
        b = _FakeBackend()
        res = send_lend_lease(g, "ITA", once={"infantry_equipment_1": 100}, backend=b)
        self.assertTrue(res["ok"])
        self.assertTrue(b.vtable_sizes)
        self.assertGreaterEqual(b.vtable_sizes[0][1], 0x240)


if __name__ == "__main__":
    unittest.main()
