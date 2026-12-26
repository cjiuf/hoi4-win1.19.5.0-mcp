# -*- coding: utf-8 -*-
"""第一波强 LLM 体验升级离线单测：产线溢出预占位、5 速放开、宽松红点、宣战放行、去剧本死锁与非最小化后台放行。"""
from __future__ import annotations

import os
import sys
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
MCP_DIR = os.path.join(ROOT, "mcp")
for _p in (ROOT, CALLING, MCP_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)


class _FakeOverflowMem:
    """模拟带有 +0xE8 requested_factories 与 ML_FACTORIES 的产线内存。"""

    def __init__(self, line_ptr, assigned, requested, cap=150):
        self.pid = 77881
        self.line_ptr = line_ptr
        self.assigned = assigned
        self.requested = requested
        self.cap = cap

    def u64(self, addr):
        return 0x2000

    def i32(self, addr):
        from domains._shared import ML_FACTORIES
        if addr == self.line_ptr + ML_FACTORIES:
            return self.assigned
        if addr == self.line_ptr + 0xE8:
            return self.requested
        return 0


class TestFirstWaveLLMUnleashed(unittest.TestCase):
    def test_production_reserve_overflow_sets_requested_slots_when_idle_zero(self):
        """idle=0 时 reserve_overflow=True 应推进 +0xE8 灰格预占位并返回 ok=True 且不拆他线。"""
        from domains._eco_set_amount import EconomySetAmountMixin
        import domains._eco_set_amount as esa

        line_ptr = 0x500000
        mem = _FakeOverflowMem(line_ptr, assigned=15, requested=15, cap=150)
        sent_deltas = []

        class _G(EconomySetAmountMixin):
            def __init__(self):
                self.p = mem

            def _c(self, tag=None):
                return types.SimpleNamespace(tag="GER", ptr=0x1000)

            def handle_of(self, ptr):
                return {"id": 42, "type": 56}

            def factory_allocation(self, tag=None):
                return {"source": "engine_production_status", "military_idle": 0, "naval_idle": 0}

            def send_command(self, name, payload, tag=None):
                amt = int(payload["amount"])
                if amt >= 0x80000000:
                    amt -= 0x100000000
                sent_deltas.append(amt)
                nxt = mem.requested + amt
                if 0 <= nxt <= mem.cap:
                    mem.requested = nxt

            def _settle(self, _dt=0.0):
                pass

            def production_lines(self, tag=None, include_obsolete=True):
                return [{"line": 0, "equipment": "infantry_equipment_2"}]

        g = _G()
        with mock.patch.object(esa, "_arr", return_value=[line_ptr]), \
             mock.patch.object(esa, "_auto_reclaim_surplus_factories") as m_reclaim, \
             mock.patch.object(sys, "platform", "win32"):
            res = g.set_production_amount(0, 30, tag="GER", reserve_overflow=True)

        self.assertTrue(res["ok"], res)
        self.assertEqual(res["after"], 15)
        self.assertEqual(res["requested_after"], 30)
        self.assertEqual(res["reserved_overflow"], 15)
        self.assertTrue(res["reserve_overflow"])
        self.assertEqual(sum(sent_deltas), 15)
        m_reclaim.assert_not_called()

    def test_reddots_default_trust_mode_allows_concise_and_repeated_acks(self):
        """默认信任模式下允许简短 ack、一键项 ack 及多次签收，不再触发反糊弄封死。"""
        from autopilot.reddots import engine as RD

        fg = types.SimpleNamespace(p=types.SimpleNamespace(pid=77882), player_tag=lambda: "GER")
        RD.reset_state(fg, persist=False)
        fake_ev = {
            "ok": True, "tag": "GER", "date": "1941.01.01", "date_raw": 17000000,
            "at_war": False, "has_blocking": True,
            "blocking": [
                {"code": "IDLE_MIL", "tier": 3, "signature": "IDLE_MIL:3", "detail": {}},
                {"code": "PP_CAP", "tier": 500, "signature": "PP_CAP:500", "detail": {}},
            ],
            "acked": [], "advisory": [],
        }
        self.assertFalse(RD.CONFIG.get("strict_anti_gaming", False))
        with mock.patch.object(RD, "evaluate", return_value=fake_ev):
            r1 = RD.ack(fg, "IDLE_MIL", "稍后", persist=False)
            self.assertTrue(r1["ok"], r1)
            self.assertEqual(r1["acked"]["snooze_days"], int(RD.CONFIG["default_snooze_days"]))
            for idx in range(5):
                r = RD.ack(fg, f"CUSTOM_{idx}", "ok", persist=False)
                self.assertTrue(r["ok"], r)
        RD.reset_state(fg, persist=False)

    def test_selectable_focuses_and_score_tech_default_unbiased(self):
        """默认国策不再隐藏 GER_oppose_hitler（仅标 advisory_note），科技评分不硬叠剧本 +1200。"""
        from domains import focus as _df
        import focusplan
        import techdata

        class _G(_df.FocusMixin):
            def __init__(self):
                self.p = types.SimpleNamespace(pid=77883, u64=lambda _a: 0x3000)

            def _c(self, tag=None):
                return types.SimpleNamespace(tag="GER", tag_id=1, ptr=0x1000)

            def date_raw(self):
                return 16970000

            def date(self):
                return {"year": 1936}

            def focus_tree(self, tag=None):
                return [0x9000]

            def _can_start_focus_cmd(self, ptr, tid):
                return True

        g = _G()
        fake_meta = {"focuses": {"GER_oppose_hitler": {"prereq_groups": [], "mutex": [], "days": 70}}, "plans": {"GER": []}}
        with mock.patch.object(_df, "_arr", return_value=[]), \
             mock.patch.object(_df, "item_name", return_value="GER_oppose_hitler"), \
             mock.patch.object(focusplan, "load", return_value=fake_meta):
            res_default = g.selectable_focuses("GER")
            self.assertIn("GER_oppose_hitler", res_default["focuses"])
            self.assertEqual(res_default["selectable"][0].get("advisory_note"), "civil_war_or_alt_history_branch")

            res_strict = g.selectable_focuses("GER", allow_civil_war=False)
            self.assertNotIn("GER_oppose_hitler", res_strict["focuses"])

        s_plain = techdata.score_tech("electronic_mechanical_engineering", "electronics", ["electronics"], 1936, 1936, tag="GER")
        s_pb = techdata.score_tech("electronic_mechanical_engineering", "electronics", ["electronics"], 1936, 1936, tag="GER", use_playbook=True)
        self.assertLess(s_plain, 1000)
        self.assertGreater(s_pb, s_plain + 500)

    def test_window_guard_allows_unfocused_visible_window_but_blocks_minimized(self):
        """窗口可见仅失焦默认放行，最小化仍拦截防 DX11 崩溃。"""
        from mcp_server.compact import state_guards as sg
        import windowstate

        g = types.SimpleNamespace(p=types.SimpleNamespace(pid=77884))
        with mock.patch.object(sys, "platform", "win32"), \
             mock.patch.dict(os.environ, {"HOI4_REQUIRE_FOREGROUND_FOCUS": "0"}):
            with mock.patch.object(windowstate, "state", return_value={"minimized": False, "visible": True, "focused": False}):
                ok, reason, _ = sg._window_guard(g)
                self.assertTrue(ok)
                self.assertIsNone(reason)
            with mock.patch.object(windowstate, "state", return_value={"minimized": True, "visible": True, "focused": False}):
                ok2, reason2, _ = sg._window_guard(g)
                self.assertFalse(ok2)
                self.assertEqual(reason2, "window_minimized")


if __name__ == "__main__":
    unittest.main()
