# -*- coding: utf-8 -*-
"""扩展外交动作（26 项通用壳 + 占领区移交/接管 + 志愿军派遣）单元测试。"""
import os
import sys
import unittest
from types import SimpleNamespace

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
        self.assertEqual(len(C.DIPLO_ACTION_SPECS), 26)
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
        # 1.19.5.0 CDiplomaticAction 派生类虚表共 70 槽 (0x230)；0x1D8 会截断 0x1E0/0x208/0x210 导致 0x11C2418 崩溃
        import cmdwin_sub.diplomacy as dip_mod
        import inspect

        src = inspect.getsource(dip_mod)
        self.assertNotIn("size=0x1D8", src)
        self.assertGreaterEqual(src.count("size=0x230"), 3)
        ext_src = inspect.getsource(de)
        self.assertIn("size=0x230", ext_src)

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
