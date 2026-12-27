# -*- coding: utf-8 -*-
"""2026-12-27 代码审查 P0/P1/P2 修复专项离线回归测试（对齐 Game 真源契约，防 Mock 漂移）。"""
from __future__ import annotations

import os
import struct
import sys
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
for _p in (ROOT, CALLING):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from game_model import (  # noqa: E402
    _abi_offsets as ABI,
    _equip_storage as EQ,
    diplomacy_ops as DOPS,
    logistics_ops as LOPS,
    market_lend_ops as MOPS,
    tactical_ops as TOPS,
    theater_navy_ops as TNOPS,
)


class _MemProc:
    def __init__(self, base: int = 0x7FF780000000):
        self.pid = 99027
        self.base = base
        self.mem: dict[int, int] = {}

    def write(self, addr: int, data: bytes) -> None:
        base = int(addr)
        for i, b in enumerate(data):
            self.mem[base + i] = b

    def read(self, addr: int, size: int) -> bytes:
        base = int(addr)
        return bytes(self.mem.get(base + i, 0) for i in range(size))

    def u8(self, addr: int) -> int:
        return self.read(addr, 1)[0]

    def i32(self, addr: int) -> int:
        return struct.unpack("<i", self.read(addr, 4))[0]

    def u64(self, addr: int) -> int:
        return struct.unpack("<Q", self.read(addr, 8))[0]


class _RecorderBackend:
    def __init__(self, *, can_ok: bool = True, posted: int = 1, sized_attach: bool = False):
        self._next = 0x72000000
        self.can_ok = can_ok
        self.posted = posted
        self.allocs: list[tuple[int, int]] = []
        self.frees: list[int] = []
        self.vts: list[tuple[int, int]] = []
        self.posted_cmds: list[int] = []
        self._sized_attach = sized_attach

    def alloc(self, game, size: int) -> int:
        addr = self._next
        self._next += ((size + 0xFF) & ~0xFF)
        game.p.write(addr, b"\x00" * size)
        self.allocs.append((addr, size))
        return addr

    def free(self, game, ptr: int) -> None:
        self.frees.append(ptr)

    def fake_vtable(self, game, vt_rva: int, size: int = 0xC0) -> int:
        self.vts.append((vt_rva, size))
        return 0x61000000

    def attach_fake_vtable(self, game, obj: int, vt_rva: int, **kwargs) -> None:
        if "size" in kwargs:
            self.vts.append((vt_rva, kwargs["size"]))

    def can_exec(self, game, cmd: int, fn_rva: int) -> bool:
        return self.can_ok

    def post_drained(self, game, cmd: int, seconds: float = 2.0) -> dict:
        self.posted_cmds.append(cmd)
        return {"ok": bool(self.posted), "posted": self.posted, "drained": bool(self.posted)}


class TestReview20261227Regressions(unittest.TestCase):
    def test_p0_deploy_training_line_uses_real_conveyors_lines_detail(self):
        """P0-1: 无 training_lines() 时，deploy_training_line 必须经真源 conveyors().lines_detail 解析排线句柄。"""
        p = _MemProc()
        be = _RecorderBackend()
        line_a_h = 58 | (901 << 32)
        line_b_h = 58 | (902 << 32)

        class _RealShapeGame:
            def __init__(self):
                self.p = p

            def player_tag(self):
                return "GER"

            def _c(self, tag=None):
                return types.SimpleNamespace(tag="GER", tag_id=12, ptr=0x13C00001000)

            def conveyors(self, tag=None):
                # 与 Game.conveyors() 真源返回结构完全一致，不包含不存在的 training_lines()
                return [
                    {
                        "ptr": "0x13c00020000",
                        "handle": [57, 10],
                        "packed_handle": 57 | (10 << 32),
                        "lines_detail": [
                            {"line_ptr": "0x13c00021000", "progress": 0.25, "handle": [58, 901], "packed_handle": line_a_h},
                            {"line_ptr": "0x13c00022000", "progress": 0.85, "handle": [58, 902], "packed_handle": line_b_h},
                        ],
                    }
                ]

        g = _RealShapeGame()
        self.assertFalse(hasattr(g, "training_lines"))
        res = TOPS.deploy_training_line(g, conveyor_index=0, backend=be)
        self.assertTrue(res["ok"], res)
        cmd = be.posted_cmds[-1]
        # 应优先选择该传送带内进度最高的排线 line_b_h（0.85 > 0.25）
        self.assertEqual(p.u64(cmd + 0x28), line_b_h)

        # 越界下标绝不发出垃圾句柄
        with self.assertRaises(ValueError):
            TOPS.deploy_training_line(g, conveyor_index=5, backend=be)

    def test_p0_production_line_row_has_ptr_and_resolves_convert_and_naval_deploy(self):
        """P0-2 & P0-3: production_lines() 含 ptr，按行号/名称解析不发垃圾句柄，CFleet 用 +0x08、CTaskForce 用 +0x18。"""
        from calling.domains._eco_lines import _build_production_line_row

        p = _MemProc()
        be = _RecorderBackend()
        sc = ABI.load_scalars()

        # 1) 验证 _build_production_line_row 真源输出包含 ptr 字段
        ln0_ptr = 0x13C10001000
        ln1_ptr = 0x13C10002000
        tf_ptr = 0x13C10003000
        fl_ptr = 0x13C10004000
        # 写入合法虚表使 is_live_cpp_ptr 判定为活体指针
        for ptr in (ln0_ptr, ln1_ptr, tf_ptr, fl_ptr):
            p.write(ptr, struct.pack("<Q", p.base + 0x2A00100))
        ln0_h = 56 | (201 << 32)
        ln1_h = 57 | (202 << 32)
        tf_h = 50 | (301 << 32)
        fl_h = 49 | (401 << 32)
        p.write(ln0_ptr + 0x08, struct.pack("<Q", ln0_h))
        p.write(ln1_ptr + 0x08, struct.pack("<Q", ln1_h))
        p.write(tf_ptr + int(sc["NAVAL_TF_HANDLE_OFF"]), struct.pack("<Q", tf_h))
        p.write(fl_ptr + int(sc["NAVAL_FLEET_HANDLE_OFF"]), struct.pack("<Q", fl_h))
        # 在 CFleet+0x18 故意放垃圾值，确保绝不会错读 +0x18
        p.write(fl_ptr + 0x18, struct.pack("<Q", 0xDEADBEEFCAFEBABE))

        # 验证真源 _build_production_line_row 含 ptr
        with mock.patch("calling.domains._eco_lines._read_line_core_fields", return_value=(1, "Kar98k", [55, 1], 0.5, 5.0, "CMilitaryProductionLine", 5, 0.5, 0.1, 1)), \
             mock.patch("calling.domains._eco_lines._read_mil_line_efficiency", return_value=(0.5, 50.0)):
            fake_g_row = types.SimpleNamespace(_eq_by_id={1: "infantry_equipment_1"})
            built_row = _build_production_line_row(fake_g_row, p, 0, ln0_ptr, {}, ({}, {}, {}, {}))
            self.assertEqual(built_row["ptr"], hex(ln0_ptr))

        class _RealProdGame:
            def __init__(self):
                self.p = p

            def player_tag(self):
                return "GER"

            def _c(self, tag=None):
                return types.SimpleNamespace(tag="GER", tag_id=12, ptr=0x13C00001000)

            def handle_of(self, ptr: int):
                raw = p.u64(ptr + 0x08)
                return {"type": raw & 0xFFFFFFFF, "id": raw >> 32}

            def production_lines(self, tag=None, include_obsolete=True):
                # 与真源一致：只有 index / ptr / equipment，没有 handle
                return [
                    {"index": 0, "ptr": hex(ln0_ptr), "equipment": "infantry_equipment_1"},
                    {"index": 1, "ptr": hex(ln1_ptr), "equipment": "ship_hull_light_2"},
                ]

        g = _RealProdGame()
        # 行号 0 与装备名均可精准解析（无 handle 字段）
        r_conv = LOPS.set_production_convert(g, 0, True, backend=be)
        self.assertTrue(r_conv["ok"], r_conv)
        self.assertEqual(p.u64(be.posted_cmds[-1] + 0x28), ln0_h)

        r_conv_name = LOPS.set_production_convert(g, "infantry_equipment_1", False, backend=be)
        self.assertTrue(r_conv_name["ok"], r_conv_name)
        self.assertEqual(p.u64(be.posted_cmds[-1] + 0x28), ln0_h)

        # 不存在的行号绝不把小整数 9 当成 64 位句柄发出
        r_bad = LOPS.set_production_convert(g, 9, True, backend=be)
        self.assertFalse(r_bad["ok"])

        # set_naval_deployment_target: 传行号 1 + 活体 CFleet* + 活体 CTaskForce*
        r_nav = TNOPS.set_naval_deployment_target(
            g, 1, task_force=hex(tf_ptr), fleet=hex(fl_ptr), port_province=6389, backend=be
        )
        self.assertTrue(r_nav["ok"], r_nav)
        cmd_nav = be.posted_cmds[-1]
        self.assertEqual(p.u64(cmd_nav + 0x28), ln1_h)
        self.assertEqual(p.u64(cmd_nav + 0x30), tf_h)
        self.assertEqual(p.u64(cmd_nav + 0x38), fl_h)
        self.assertEqual(p.i32(cmd_nav + 0x40), 6389)

        # 船坞行号不存在时抛 ValueError，不发垃圾句柄
        with self.assertRaises(ValueError):
            TNOPS.set_naval_deployment_target(g, 99, port_province=6389, backend=be)

    def test_p0_diplomacy_71slot_and_core_23slot_fake_vtable_sizes(self):
        """P0-4 & P1-4: 4 项情报交接外交（71 槽 0x238）使用 0x280 假虚表，CCommand 默认 0xC0 覆盖 23 槽。"""
        import cmdwin
        from calling.cmdwin_sub import core as cw_core, diplomacy as cw_dip

        p = _MemProc()
        recorded_sizes: list[tuple[int, int]] = []
        fake_game = types.SimpleNamespace(
            p=p,
            call=lambda *a, **kw: 0,
        )

        def _fake_vt(g, vt_rva, size=0xC0):
            recorded_sizes.append((vt_rva, size))
            return 0x62000000

        with mock.patch.object(cmdwin, "alloc", side_effect=[0x70001000, 0x70002000] * 4), \
             mock.patch.object(cmdwin, "fake_vtable", side_effect=_fake_vt), \
             mock.patch.object(cmdwin, "attach_fake_vtable", return_value=0x62000000):
            for key in (
                "transfer_spymaster",
                "transfer_head_of_operations",
                "transfer_head_of_cryptology",
                "transfer_head_of_counter_intel",
            ):
                cw_dip.make_diplomatic_action(fake_game, key, to_id=15, from_id=12)

        self.assertEqual(len(recorded_sizes), 4)
        for vt_rva, sz in recorded_sizes:
            self.assertGreaterEqual(sz, 0x238, f"vt={hex(vt_rva)} size={hex(sz)} < 0x238")

        # core.attach_fake_vtable 支持可选 size= 参数且默认 0xC0 (>= 0xB8)
        default_calls: list[int] = []
        with mock.patch.object(cmdwin, "fake_vtable", side_effect=lambda g, vt, size=0xC0: (default_calls.append(size), 0x63000000)[1]):
            cw_core.attach_fake_vtable(fake_game, 0x70003000, 0x2A073C8)
            cw_core.attach_fake_vtable(fake_game, 0x70003000, 0x2A26818, size=0x280)
        self.assertEqual(default_calls, [0xC0, 0x280])

    def test_p1_packed_handle_not_dereferenced_in_logistics_and_extended_parity(self):
        """P1-1: 打包句柄 0x100000045 在 logistics_ops 与 extended_parity 中绝不被当活体指针解引用。"""
        from mcp_server.compact.actions import extended_parity as EP

        p = _MemProc()
        packed_og = 68 | (1 << 32)  # 0x100000044
        packed_fl = 49 | (1 << 32)  # 0x100000031
        live_fl = 0x13C20001000
        p.write(live_fl, struct.pack("<Q", p.base + 0x29DF3D8))
        p.write(live_fl + 0x08, struct.pack("<Q", packed_fl))
        p.write(live_fl + 0x18, struct.pack("<Q", 0xBAD0BAD0BAD0BAD0))

        class _StrictGame:
            def __init__(self):
                self.p = p

            def order_groups(self, tag=None):
                return {"groups": []}

            def handle_of(self, ptr: int):
                raise AssertionError(f"不应把打包句柄 {hex(ptr)} 当指针调用 handle_of")

        g = _StrictGame()
        h_og, ptr_og, _ = LOPS._resolve_order_group(g, hex(packed_og), "GER")
        self.assertEqual(h_og, packed_og)
        self.assertEqual(ptr_og, 0)

        # extended_parity._resolve_fleet_handle_for_remove: 打包句柄原样返回；活体指针读 +0x08
        fake_nw = types.SimpleNamespace()
        with mock.patch.dict(sys.modules, {"navalops_win": fake_nw}):
            self.assertEqual(EP._resolve_fleet_handle_for_remove(g, hex(packed_fl), "GER"), packed_fl)
            self.assertEqual(EP._resolve_fleet_handle_for_remove(g, [49, 1], "GER"), packed_fl)
            self.assertEqual(EP._resolve_fleet_handle_for_remove(g, hex(live_fl), "GER"), packed_fl)

    def test_p1_attach_air_wings_uses_context_manager_and_list_handles(self):
        """P1-2: attach_air_wings 必须经 with g: 附着加锁，并支持 [type, id] 与十进制联队句柄。"""
        from mcp_server.compact.actions import extended_parity as EP

        entered = []
        captured = {}

        class _CtxGame:
            def __enter__(self):
                entered.append("enter")
                return self

            def __exit__(self, *a):
                entered.append("exit")

            def order_groups(self, tag=None):
                return {"groups": [{"name": "1. Armee", "ptr": "0x13c30001000"}]}

            def handle_of(self, ptr: int):
                return {"type": 68, "id": 7}

        fake_aw = types.SimpleNamespace(
            country_wings=lambda g, t, refresh=False: [],
            make_attach=lambda g, hs, ah: (captured.update(handles=hs, army_h=ah), 0x70009000)[1],
        )
        fake_cw = types.SimpleNamespace(
            post_drained=lambda g, cmd: {"posted": 1, "drained": True},
        )
        g = _CtxGame()
        with mock.patch.dict(sys.modules, {"airops_win": fake_aw, "cmdwin": fake_cw}):
            res = EP._act_attach_air_wings(
                g,
                {"orders_group": "0x13c30001000", "wings": [[40, 11], "0x200000028", str(40 | (3 << 32))]},
                "GER",
            )
        self.assertTrue(res["ok"], res)
        self.assertEqual(entered, ["enter", "exit"])
        self.assertEqual(captured["handles"], [40 | (11 << 32), 0x200000028, 40 | (3 << 32)])

    def test_p1_custom_diplo_frees_temp_buffers_on_success_and_enforces_version_gate(self):
        """P1-3: send_lend_lease / market_purchase 成功时回收全部临时入参块，且三条路径均执行版本门禁。"""
        sc = ABI.load_scalars()
        p = _MemProc()
        gs_va, mkt_va = 0x5000000, 0x5100000
        p.write(p.base + int(sc["G_GAMESTATE"]), struct.pack("<Q", gs_va))
        p.write(gs_va + int(sc["GS_INTERNATIONAL_MARKET"]), struct.pack("<Q", mkt_va))
        p.write(gs_va + int(sc["GS_DATE_TICK"]), struct.pack("<i", 19410622))

        class _LiveLikeGame:
            def __init__(self):
                self.p = p
                self._inj = object()
                self._countries = {
                    "GER": types.SimpleNamespace(tag="GER", tag_id=12),
                    "ITA": types.SimpleNamespace(tag="ITA", tag_id=15),
                    "SWE": types.SimpleNamespace(tag="SWE", tag_id=31),
                }

            def player_tag(self):
                return "GER"

            def _c(self, tag=None):
                return self._countries[(tag or "GER").upper()]

            def equipment_variants(self, tag=None):
                return {"variants": [{"key": "infantry_equipment_1", "ptr": "0x910000"}]}

            def call(self, fn_va: int, args: tuple, **kw):
                if fn_va == p.base + int(sc["MARKET_FN_CAN_MAKE_CONTRACT"]):
                    return 1
                return 0

        g = _LiveLikeGame()
        b_ll = _RecorderBackend()
        r_ll = MOPS.send_lend_lease(g, "ITA", once={"infantry_equipment_1": 100}, backend=b_ll)
        self.assertTrue(r_ll["ok"], r_ll)
        # alloc 顺序: [act, scope, f_buf, t_buf, cmd]；成功时 scope/f_buf/t_buf 必须全部释放，act/cmd 不释放防 UAF
        act_va, scope_va, f_va, t_va, cmd_va = [a[0] for a in b_ll.allocs]
        self.assertEqual(set(b_ll.frees), {scope_va, f_va, t_va})
        self.assertNotIn(act_va, b_ll.frees)
        self.assertNotIn(cmd_va, b_ll.frees)

        b_mp = _RecorderBackend()
        r_mp = MOPS.market_purchase_equipment(g, "SWE", {"infantry_equipment_1": 100}, factories=2, backend=b_mp)
        self.assertTrue(r_mp["ok"], r_mp)
        # alloc 顺序: [act, draft, out_def, scope, cmd]；成功时 draft/out_def/scope 全部释放
        act2, draft2, out2, scope2, cmd2 = [a[0] for a in b_mp.allocs]
        self.assertEqual(set(b_mp.frees), {draft2, out2, scope2})
        self.assertNotIn(act2, b_mp.frees)
        self.assertNotIn(cmd2, b_mp.frees)

        # 三条绕过 dispatch_command 的路径均须执行 ensure_live_version 版本门禁
        b_gate = _RecorderBackend()
        with mock.patch.object(EQ, "ensure_live_version", side_effect=RuntimeError("version_mismatch")):
            with self.assertRaises(RuntimeError):
                MOPS.send_lend_lease(g, "ITA", once={"infantry_equipment_1": 100}, backend=b_gate)
        with mock.patch.object(DOPS, "ensure_live_version", side_effect=RuntimeError("version_mismatch")):
            with self.assertRaises(RuntimeError):
                DOPS.create_faction(g, "ITA", "New Pact", backend=b_gate)
        with mock.patch.object(MOPS, "ensure_live_version", side_effect=RuntimeError("version_mismatch")):
            with self.assertRaises(RuntimeError):
                MOPS.market_sell_equipment(g, reserve={"infantry_equipment_1": 100}, backend=b_gate)
        # 门禁拒绝发生在远程 alloc 之前，零堆分配
        self.assertEqual(b_gate.allocs, [])

    def test_p2_is_live_cpp_ptr_accepts_4gb_page_aligned_heap_ptr(self):
        """P2-2: 低 32 位落在 [0x200, 0x1000) 且首 qword 为有效虚表的堆指针不被误判为打包句柄。"""
        p = _MemProc(base=0x7FF780000000)
        heap_near_4gb = 0x1C400000800
        p.write(heap_near_4gb, struct.pack("<Q", 0x7FF782A00100))
        self.assertTrue(ABI.is_live_cpp_ptr(p, heap_near_4gb))
        self.assertFalse(ABI.is_live_cpp_ptr(p, 0x0000000100000045))


if __name__ == "__main__":
    unittest.main()
