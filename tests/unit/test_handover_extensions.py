# -*- coding: utf-8 -*-
"""交接后续任务离线单测：密码破译 L1、CTransportUnitCommand、行动名解析、12 Compact 动作与 14 Full 工具。"""
from __future__ import annotations

import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
MCP_DIR = os.path.join(ROOT, "mcp")
for _p in (ROOT, CALLING, MCP_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from game_model import cryptology as CR
from game_model import operations_catalog as OC
from game_model import transport_unit as TU
from mcp_server.compact import runner as TE
from tests.fakes import FakeGame, FakeProcess


class _FakeCmdBackend:
    def __init__(self, post_ok: bool = True):
        self.post_ok = post_ok
        self.freed = []
        self.fake_vts = []
        self.posted = []

    def alloc(self, game, size):
        return game.p.alloc(size)

    def free(self, game, ptr):
        self.freed.append(ptr)

    def attach_fake_vtable(self, game, cmd_ptr, vt_rva):
        self.fake_vts.append((cmd_ptr, vt_rva))

    def post_drained(self, game, cmd_ptr):
        self.posted.append(cmd_ptr)
        return {"posted": 1 if self.post_ok else 0, "drained": bool(self.post_ok)}


class _RichFakeGame(FakeGame):
    """带国家映射与 OI 单例的最小离线假游戏对象。"""

    def __init__(self, *, call_handler=None, op_db_ptr: int = 0):
        super().__init__(proc=FakeProcess(base=0x140000000), call_handler=call_handler)
        self._tags = ["---", "GER", "ENG", "SOV"]
        self._tag2idx = {1: 0, 2: 1, 3: 2}
        self._c_ptrs = {
            "GER": (1, self.p.alloc(0x1200)),
            "ENG": (2, self.p.alloc(0x1200)),
            "SOV": (3, self.p.alloc(0x1200)),
        }
        self._op_db_ptr = op_db_ptr
        self.oi = SimpleNamespace(
            singleton=lambda cls: self._op_db_ptr if cls == "COperationsDatabase" else 0
        )

    def _load_tags(self):
        return None

    def player_tag(self):
        return "GER"

    def _c(self, tag=None):
        t = str(tag or "GER").upper()
        tid, ptr = self._c_ptrs[t]
        return SimpleNamespace(tag=t, tag_id=tid, ptr=ptr)

    def country(self, tag):
        return self._c(tag)


class TestHandoverExtensions(unittest.TestCase):
    def test_cryptology_l1_status_and_commands(self):
        g = _RichFakeGame(call_handler=lambda addr, args, **kw: 1)
        sc = CR.load_scalars(g)
        cptr = g._c("GER").ptr
        ag = g.p.alloc(0x200)
        cr = g.p.alloc(0x80)
        arr = g.p.alloc(0x100)
        g.p.put_u64(cptr + sc["CO_INTELLIGENCE_AGENCY"], ag)
        g.p.put_u8(ag + sc["INTEL_AG_CREATED"], 1)
        g.p.put_u64(ag + sc["INTEL_AG_CRYPTO"], cr)
        g.p.put_u8(cr + sc["CRYPTO_DEPT_ACTIVE"], 1)
        g.p.put_u64(cr + sc["CRYPTO_STATES_DATA"], arr)
        g.p.put_i32(cr + sc["CRYPTO_STATES_COUNT"], 1)
        g.p.put_i32(arr + sc["CRYPTO_ST_TARGET_TAG"], 3)
        g.p.put_i32(arr + sc["CRYPTO_ST_ACTIVATED_DAYS"], 15)
        g.p.put_u8(arr + sc["CRYPTO_ST_IS_DECRYPTING"], 1)
        g.p.put_u8(arr + sc["CRYPTO_ST_BONUS_ACTIVE"], 1)
        g.p.put_u64(arr + sc["CRYPTO_ST_PROGRESS_RAW"], 123456)

        st = CR.cryptology_status(g, "GER")
        self.assertTrue(st["ok"])
        self.assertTrue(st["department_active"])
        self.assertEqual(st["count"], 1)
        self.assertEqual(st["entries"][0]["target_tag"], "SOV")
        self.assertEqual(st["entries"][0]["activated_days"], 15)

        be = _FakeCmdBackend(post_ok=True)
        r_dry = CR.set_decryption(g, "SOV", start=True, tag="GER", dry_run=True, backend=be)
        self.assertTrue(r_dry["ok"] and r_dry["dry_run"])
        self.assertEqual(be.posted, [])

        r_live = CR.set_decryption(g, "SOV", start=True, tag="GER", backend=be)
        self.assertTrue(r_live["ok"])
        cmd_ptr = be.posted[-1]
        self.assertEqual(g.p.i32(cmd_ptr + sc["CRYPTO_CMD_OFF_OWNER"]), 1)
        self.assertEqual(g.p.i32(cmd_ptr + sc["CRYPTO_CMD_OFF_TARGET"]), 3)
        self.assertEqual(g.p.u8(cmd_ptr + sc["CRYPTO_CMD_OFF_START"]), 1)

        r_act = CR.activate_decryption_bonus(g, "SOV", tag="GER", backend=be)
        self.assertTrue(r_act["ok"])
        r_hide = CR.hide_decryption(g, "SOV", tag="GER", backend=be)
        self.assertTrue(r_hide["ok"])

        # CanExecute 拒绝时释放内存且不入队
        g_rej = _RichFakeGame(call_handler=lambda addr, args, **kw: 0)
        be_rej = _FakeCmdBackend()
        r_rej = CR.hide_decryption(g_rej, "ENG", tag="GER", backend=be_rej)
        self.assertFalse(r_rej["ok"])
        self.assertEqual(r_rej["rejected"], "can_execute_false")
        self.assertEqual(len(be_rej.freed), 1)
        self.assertEqual(be_rej.posted, [])

    def test_transport_unit_layout_auto_source_and_guards(self):
        g = _RichFakeGame(call_handler=lambda addr, args, **kw: 1)
        sc = TU.load_scalars(g)

        # 构造活体 CArmy 与其当前 CProvince*
        prov = g.p.alloc(0x100)
        g.p.put_i32(prov + sc["PROV_ID"], 6521)
        div = g.p.alloc(0x280)
        div_handle = (51 & 0xFFFFFFFF) | (777 << 32)
        g.p.put_u64(div + sc["ORDER_CARMY_HANDLE"], div_handle)
        g.p.put_u64(div + sc["ORDER_CARMY_PROVINCE"], prov)

        be = _FakeCmdBackend(post_ok=True)
        r_dry = TU.transport_units(g, 9296, divisions=[hex(div)], tag="GER", dry_run=True, backend=be)
        self.assertTrue(r_dry["ok"] and r_dry["dry_run"])
        self.assertEqual(r_dry["results"][0]["source_province"], 6521)
        self.assertEqual(be.posted, [])

        r_live = TU.transport_units(g, 9296, divisions=[hex(div)], tag="GER", backend=be)
        self.assertTrue(r_live["ok"])
        cmd_ptr = be.posted[0]
        self.assertEqual(g.p.u64(cmd_ptr + 0x28), g.p.base + sc["INVASION_VT_UNIT_NAVAL_MOVE_ACT"])
        self.assertEqual(g.p.u32(cmd_ptr + 0x30), sc["INVASION_UNIT_NAVAL_MOVE_TOKEN"])
        self.assertEqual(g.p.u64(cmd_ptr + 0x38), div_handle)
        self.assertEqual(g.p.i32(cmd_ptr + 0x40), 9296)
        self.assertEqual(g.p.i32(cmd_ptr + 0x44), 6521)
        self.assertEqual(g.p.u8(cmd_ptr + 0x48), 0)
        self.assertEqual(g.p.u64(cmd_ptr + 0x50), div_handle)

        # 同省拦截
        r_same = TU.transport_units(g, 6521, divisions=[hex(div)], tag="GER", backend=be)
        self.assertFalse(r_same["ok"])

        # CanExecute 拒绝释放
        g_rej = _RichFakeGame(call_handler=lambda addr, args, **kw: 0)
        be_rej = _FakeCmdBackend()
        r_rej = TU.transport_units(
            g_rej, 9296, divisions=[[51, 88]], source_province=6521, tag="GER", backend=be_rej
        )
        self.assertFalse(r_rej["ok"])
        self.assertEqual(len(be_rej.freed), 1)

    def test_operations_catalog_and_create_operation_name_resolution(self):
        # 构造 COperationsDatabase Robin Hood 哈希表（mask=7, stride=0x38）
        g = _RichFakeGame()
        sc = OC.load_scalars(g)
        db = g.p.alloc(0x100)
        buckets = g.p.alloc(12 * 0x38)
        g._op_db_ptr = db
        g.p.put_u64(db + sc["INTEL_OPDB_BUCKETS"], buckets)
        g.p.put_i32(db + sc["INTEL_OPDB_COUNT"], 3)
        g.p.put_i32(db + sc["INTEL_OPDB_MASK"], 7)
        g.p.put_u8(db + sc["INTEL_OPDB_MAX_PSL"], 2)

        def _put_msvc_str(addr, text):
            raw = text.encode("utf-8")
            n = len(raw)
            if n <= 15:
                g.p.write(addr, raw + b"\x00" * (16 - n))
                g.p.put_u64(addr + 0x10, n)
                g.p.put_u64(addr + 0x18, 15)
            else:
                buf = g.p.alloc(n + 16)
                g.p.write(buf, raw + b"\x00")
                g.p.put_u64(addr, buf)
                g.p.put_u64(addr + 0x10, n)
                g.p.put_u64(addr + 0x18, n + 15)

        def _put_bucket(slot_idx, op_id, key_str):
            b = buckets + slot_idx * 0x38
            g.p.put_u8(b + 0x04, 1)
            g.p.put_i32(b + 0x08, op_id)
            g.p.put_u64(b + 0x10, 0x200000 + slot_idx * 0x100)
            _put_msvc_str(b + 0x18, key_str)

        _put_bucket(1, 4102, "operation_collaboration_government")
        _put_bucket(3, 4109, "operation_capture_cipher")
        _put_bucket(6, 4115, "operation_infiltrate_army")

        cat = OC.read_live_operations_catalog(g)
        self.assertEqual(len(cat), 3)

        oid1, k1, _, err1 = OC.resolve_operation_id(g, "operation_collaboration_government")
        self.assertEqual((oid1, k1, err1), (4102, "operation_collaboration_government", None))

        oid2, k2, _, err2 = OC.resolve_operation_id(g, "capture_cipher")
        self.assertEqual((oid2, k2, err2), (4109, "operation_capture_cipher", None))

        oid3, k3, _, err3 = OC.resolve_operation_id(g, "infiltrate_army")
        self.assertEqual((oid3, k3, err3), (4115, "operation_infiltrate_army", None))

        oid_bad, _, _, err_bad = OC.resolve_operation_id(g, "operation_")
        self.assertIsNone(oid_bad)
        self.assertIn("多个模糊匹配", err_bad)

        # 端到端测试 intel_win.create_operation 接收字符串行动名（dry_run=True）
        import intel_win as IW

        ag = g.p.alloc(0x200)
        g.p.put_u64(g._c("GER").ptr + sc["CO_INTELLIGENCE_AGENCY"], ag)
        g.p.put_u8(ag + sc["INTEL_AG_CREATED"], 1)
        res = IW.create_operation(g, "collaboration_government", "SOV", tag="GER", dry_run=True)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["operation_id"], 4102)
        self.assertEqual(res["operation_key"], "operation_collaboration_government")

    def test_compact_12_new_actions_validation_and_dispatch(self):
        plan = {
            "actions": [
                {"op": "create_operation", "args": {"operation": "capture_cipher", "target": "SOV", "dry_run": True}},
                {"op": "deploy_air_wing", "args": {"state": 64, "equipment": "small_plane_airframe_1", "amount": 100, "dry_run": True}},
                {"op": "set_army_leader", "args": {"army": "0x1000", "general": "Guderian", "dry_run": True}},
                {"op": "order_new_fallback", "args": {"army": "0x1000", "provinces": [6521, 6522], "dry_run": True}},
                {"op": "create_area_defense", "args": {"army": "0x1000", "states": [64, 65], "flags": 31, "dry_run": True}},
                {"op": "edit_area_defense_states", "args": {"army": "0x1000", "order_id": 7, "states": [64], "mode": "replace", "dry_run": True}},
                {"op": "set_area_defense_setting", "args": {"army": "0x1000", "order_id": 7, "mask": 1, "enabled": True, "dry_run": True}},
                {"op": "send_state_control_action", "args": {"kind": "give", "target": "ITA", "states": [16], "dry_run": True}},
                {"op": "send_volunteer_action", "args": {"target": "SPA", "divisions": ["0x2000"], "air_volunteers": True, "dry_run": True}},
                {"op": "set_decryption", "args": {"target": "ENG", "start": True, "dry_run": True}},
                {"op": "activate_decryption_bonus", "args": {"target": "ENG", "dry_run": True}},
                {"op": "hide_decryption", "args": {"target": "ENG", "dry_run": True}},
                {"op": "transport_units", "args": {"target": 9296, "divisions": ["0x2000"], "source": 6521, "dry_run": True}},
            ]
        }
        ok, errs = TE.validate_plan(plan)
        self.assertTrue(ok, f"Plan DSL 校验失败: {errs}")
        # 验证每个动作都已注册到 ACTION_HANDLERS
        from mcp_server.compact.actions import ACTION_HANDLERS
        for act in plan["actions"]:
            self.assertIn(act["op"], ACTION_HANDLERS)

    def test_full_mcp_14_new_tools_registered(self):
        import server as MCP
        names = {t["name"] for t in MCP.TOOLS}
        expected_new = {
            "hoi4_cryptology_status",
            "hoi4_set_decryption",
            "hoi4_activate_decryption_bonus",
            "hoi4_hide_decryption",
            "hoi4_deploy_air_wing",
            "hoi4_set_army_leader",
            "hoi4_order_new_fallback",
            "hoi4_create_area_defense",
            "hoi4_edit_area_defense_states",
            "hoi4_set_area_defense_setting",
            "hoi4_send_state_control",
            "hoi4_send_volunteers",
            "hoi4_naval_topology",
            "hoi4_transport_units",
        }
        missing = expected_new - names
        self.assertEqual(missing, set(), f"缺失 Full MCP 工具: {missing}")

    def test_hermetic_find_pid_guard(self):
        import process
        with mock.patch.dict(os.environ, {"HOI4_HERMETIC_NO_LIVE": "1"}):
            self.assertIsNone(process.find_pid("hoi4.exe"))


if __name__ == "__main__":
    unittest.main()
