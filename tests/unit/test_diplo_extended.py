# -*- coding: utf-8 -*-
"""扩展外交动作（26 项通用壳 + 占领区移交/接管 + 志愿军派遣）单元测试。"""
import os
import struct
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
if CALLING not in sys.path:
    sys.path.insert(0, CALLING)

import _diplo_extended as de  # noqa: E402
from cmdwin_sub import constants as C  # noqa: E402


class _FakeGame:
    def _c(self, tag):
        return SimpleNamespace(tag=tag or "USA", tag_id=68)

    def country(self, tag):
        return SimpleNamespace(tag=tag, tag_id=2)


class TestDiploExtended(unittest.TestCase):
    def test_diplo_action_specs_include_faction_and_blockade(self):
        self.assertEqual(len(C.DIPLO_ACTION_SPECS), 33)
        for key in (
            "join_faction",
            "offer_join_faction",
            "leave_faction",
            "assume_faction_leadership",
            "kick_from_faction",
            "dismantle_faction",
            "naval_blockade",
        ):
            self.assertIn(key, C.DIPLO_ACTION_SPECS)
            spec = C.DIPLO_ACTION_SPECS[key]
            self.assertGreater(spec["vt"], 0)
            self.assertGreater(spec["ctor"], 0)
            self.assertGreaterEqual(spec["size"], 0x78)

    def test_state_control_dry_run_and_validation(self):
        g = _FakeGame()
        ok_ask = de.send_state_control_action(g, "ask", "ENG", [12, 34], tag="USA", dry_run=True)
        self.assertTrue(ok_ask["ok"])
        self.assertEqual(ok_ask["class"], "CAskForStateControlAction")
        self.assertEqual(ok_ask["state_ids"], [12, 34])

        ok_give = de.send_state_control_action(g, "give", "ENG", [56], tag="USA", dry_run=True)
        self.assertTrue(ok_give["ok"])
        self.assertEqual(ok_give["class"], "CGiveStateControlAction")

        bad_kind = de.send_state_control_action(g, "steal", "ENG", [12], dry_run=True)
        self.assertFalse(bad_kind["ok"])
        bad_empty = de.send_state_control_action(g, "ask", "ENG", [], dry_run=True)
        self.assertFalse(bad_empty["ok"])
        bad_neg = de.send_state_control_action(g, "ask", "ENG", [-1], dry_run=True)
        self.assertFalse(bad_neg["ok"])

    def test_send_volunteer_dry_run_and_validation(self):
        g = _FakeGame()
        ok = de.send_volunteer_action(
            g, "ENG", ["0x123400001269"], tag="USA", send_air_volunteers=True, dry_run=True
        )
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["class"], "CSendVolunteerAction")
        self.assertTrue(ok["send_air_volunteers"])
        self.assertEqual(ok["division_handles"], ["0x123400001269"])

        bad_empty = de.send_volunteer_action(g, "ENG", [], dry_run=True)
        self.assertFalse(bad_empty["ok"])
        bad_zero = de.send_volunteer_action(g, "ENG", [0], dry_run=True)
        self.assertFalse(bad_zero["ok"])

    def test_fake_vtable_size_covers_full_diplo_action_vtable(self):
        """行为验证：所有外交动作构造均以 size=0x230（70 槽）创建假虚表，绝不截断 0x1E0/0x208/0x210。"""
        import cmdwin
        import cmdwin_sub.core as core_mod
        import cmdwin_sub.diplomacy as dip_mod

        class _MemProc:
            def __init__(self, base=0x140000000):
                self.base = base
                self.mem = {}

            def read(self, addr, size):
                return bytes(self.mem.get(addr + i, 0) for i in range(size))

            def write(self, addr, data):
                for i, b in enumerate(data):
                    self.mem[addr + i] = b

        class _LiveGame(_FakeGame):
            def __init__(self):
                self._inj = object()
                self.p = _MemProc()
                self.calls = []

            def call(self, addr, args, **kw):
                self.calls.append((addr, args))
                return 0

        # 1. 验证 cmdwin_sub.diplomacy 三条动作构造路径真实传入 fake_vtable(..., size=0x280) 覆盖 71/72 槽子类
        dip_vt_calls = []
        alloc_cursor = [0x900000]

        def _spy_alloc(_g, sz):
            addr = alloc_cursor[0]
            alloc_cursor[0] += max(0x100, ((int(sz) + 0xFF) // 0x100) * 0x100)
            return addr

        def _spy_fake_vtable(_g, vt, size=0xC0):
            dip_vt_calls.append((int(vt), int(size)))
            return 0x140000000 + int(vt)

        def _spy_attach_fake_vtable(_g, _ptr, vt):
            return 0x140000000 + int(vt)

        live_g = _LiveGame()
        with mock.patch.object(cmdwin, "alloc", side_effect=_spy_alloc), \
             mock.patch.object(cmdwin, "fake_vtable", side_effect=_spy_fake_vtable), \
             mock.patch.object(cmdwin, "attach_fake_vtable", side_effect=_spy_attach_fake_vtable):
            dip_mod.make_declare_war(live_g, to_id=2, from_id=68)
            dip_mod.make_justify_wargoal(live_g, to_id=2, from_id=68)
            dip_mod.make_diplomatic_action(live_g, "join_faction", to_id=2, from_id=68)

        self.assertEqual(
            dip_vt_calls,
            [
                (int(C.VT_DECLARE_WAR), 0x280),
                (int(C.VT_GENERATE_WARGOAL), 0x280),
                (int(C.DIPLO_ACTION_SPECS["join_faction"]["vt"]), 0x280),
            ],
            "三条外交动作构造路径均必须以 size=0x280 建立覆盖 71/72 槽的假虚表",
        )
        self.assertTrue(all(sz == 0x280 and sz != 0x1D8 for _, sz in dip_vt_calls))

        # 2. 验证 _diplo_extended 三条扩展外交路径真实传入 fake_vtable(..., size=0x230)
        ext_vt_calls = []

        class _SpyCW:
            def __init__(self):
                self._n = 0xA00000

            def alloc(self, _g, sz):
                a = self._n
                self._n += max(0x100, int(sz))
                return a

            def fake_vtable(self, _g, vt, size=0xB0):
                ext_vt_calls.append((int(vt), int(size)))
                return 0x140000000 + int(vt)

            def attach_fake_vtable(self, _g, _ptr, _vt):
                return None

            def can_exec(self, _g, _cmd, _fn):
                return True

            def post_drained(self, _g, _cmd, seconds=2.0):
                return {"posted": 1, "drained": True}

            def free(self, _g, _ptr):
                return None

        spy_cw = _SpyCW()
        r_ask = de.send_state_control_action(_LiveGame(), "ask", "ENG", [12], tag="USA", cmdwin_mod=spy_cw)
        r_give = de.send_state_control_action(_LiveGame(), "give", "ENG", [34], tag="USA", cmdwin_mod=spy_cw)
        r_vol = de.send_volunteer_action(_LiveGame(), "ENG", ["0x123400001269"], tag="USA", cmdwin_mod=spy_cw)
        self.assertTrue(r_ask["ok"] and r_give["ok"] and r_vol["ok"])
        self.assertEqual(len(ext_vt_calls), 3)
        self.assertTrue(all(sz == 0x230 for _, sz in ext_vt_calls))

        # 3. 端到端验证 core.fake_vtable(size=0x230) + attach_fake_vtable 真实保留 0x1E0/0x208/0x210/0x228 槽位
        mem_g = _LiveGame()
        vt_rva = int(C.VT_DECLARE_WAR)
        vt_va = mem_g.p.base + vt_rva
        # 填充 70 槽虚表（每槽写入唯一标记地址），随后让 core.fake_vtable 复制并改写 slot 0
        for slot_off in range(0, 0x230, 8):
            mem_g.p.write(vt_va + slot_off, struct.pack("<Q", 0x141000000 + slot_off))
        act_ptr = 0xB00000
        alloc_sizes = []

        def _rec_alloc(_g, sz):
            alloc_sizes.append(int(sz))
            return 0xC00000

        with mock.patch.object(cmdwin, "alloc", side_effect=_rec_alloc):
            fake_vt = core_mod.fake_vtable(mem_g, vt_rva, size=0x230)
            attached_vt = core_mod.attach_fake_vtable(mem_g, act_ptr, vt_rva)

        self.assertEqual(alloc_sizes, [0x230])
        self.assertEqual(attached_vt, fake_vt, "attach_fake_vtable 应复用已缓存的 0x230 假虚表而非退化为 0xB0")
        self.assertEqual(struct.unpack("<Q", mem_g.p.read(act_ptr, 8))[0], fake_vt)
        self.assertEqual(struct.unpack("<Q", mem_g.p.read(fake_vt, 8))[0], mem_g.p.base + C.FN_NOOP_DTOR)
        for critical_off in (0x1E0, 0x208, 0x210, 0x228):
            self.assertEqual(
                struct.unpack("<Q", mem_g.p.read(fake_vt + critical_off, 8))[0],
                0x141000000 + critical_off,
                f"假虚表偏移 {hex(critical_off)} 必须被完整保留，不可被 0x1D8 截断",
            )

    def test_live_canexec_reject_frees_all_buffers_while_enqueued_keeps_them(self):
        class _LiveGame(_FakeGame):
            def __init__(self):
                self._inj = object()
                self.p = SimpleNamespace(base=0x140000000, write=lambda a, b: None)

            def call(self, addr, args, **kw):
                return 0

        class _FakeCW:
            def __init__(self, can_ok):
                self.can_ok = can_ok
                self._n = 0x800000
                self.freed = []

            def alloc(self, g, sz):
                a = self._n
                self._n += 0x100
                return a

            def fake_vtable(self, g, vt, size=0x230):
                return vt

            def attach_fake_vtable(self, g, ptr, vt):
                return None

            def can_exec(self, g, cmd, fn):
                return self.can_ok

            def post_drained(self, g, cmd, seconds=2.0):
                return {"posted": 1, "drained": True}

            def free(self, g, ptr):
                self.freed.append(ptr)

        # CanExecute=False: 释放 cmd + buf + act 共 3 块
        cw_rej = _FakeCW(can_ok=False)
        rej = de.send_state_control_action(_LiveGame(), "give", "ENG", [12, 34], tag="USA", cmdwin_mod=cw_rej)
        self.assertFalse(rej["ok"])
        self.assertEqual(len(cw_rej.freed), 3)

        # 正常入队: 0 释放防 UAF
        cw_ok = _FakeCW(can_ok=True)
        ok = de.send_volunteer_action(_LiveGame(), "ENG", ["0x123400001269"], tag="USA", cmdwin_mod=cw_ok)
        self.assertTrue(ok["ok"])
        self.assertEqual(cw_ok.freed, [])


if __name__ == "__main__":
    unittest.main()
