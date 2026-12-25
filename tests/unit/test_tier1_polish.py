# -*- coding: utf-8 -*-
"""第一档优化离线单元测试：实时资源缺额（红点+简报）、消费品建造判定与驻军法案增强。"""
from __future__ import annotations

import os
import struct
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
for _p in (ROOT, CALLING):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _resource_balance as rb  # noqa: E402
from autopilot.reddots import detectors_economy as det_eco  # noqa: E402
from autopilot.reddots import engine as rd_engine  # noqa: E402
from autopilot.reddots.rules import DEFAULT_CONFIG, RedDotContext  # noqa: E402
from calling.domains.overview import OverviewMixin  # noqa: E402
from game_model import garrison as gar  # noqa: E402
from mcp_server.compact import brief_collect as bc  # noqa: E402
from mcp_server.compact import brief_render as br  # noqa: E402


class _ResGame:
    """支持 `include_trade` 参数的最小资源假对象。"""

    def __init__(self, payload, legacy_sig: bool = False) -> None:
        self._payload = payload
        self._legacy = legacy_sig
        self.calls: list[tuple] = []

    def resources(self, tag=None, **kwargs):
        if self._legacy and kwargs:
            raise TypeError("legacy resources() does not accept include_trade")
        self.calls.append((tag, dict(kwargs)))
        return self._payload


def _make_rd_ctx(g) -> RedDotContext:
    return RedDotContext(
        g=g,
        tag="GER",
        country=object(),
        date_text="1938.05.01.12",
        date_raw=100,
        state={},
        at_war=False,
        fast=False,
        config=dict(DEFAULT_CONFIG),
    )


class _DummyOverview(OverviewMixin):
    """仅用于验证 `_light_alerts` 建造卡死告警的最小桩对象。"""

    def __init__(self, cons_rows, civ: int) -> None:
        self._cons_rows = cons_rows
        self._civ = civ

    def current_focus(self, tag=None):
        return {"key": "rhineland", "progress": 10}

    def research_slots(self, tag=None):
        return [{"slot": 0, "tech": "electronic_mechanical_engineering"}]

    def construction_queue(self, tag=None):
        return list(self._cons_rows)

    def unassigned_divisions(self, tag=None):
        return []

    def _factory_counts(self, tag, summary, lines):
        return {"mil_free": 0, "dock_free": 0}

    def armies(self, tag=None):
        return {"armies": []}

    def air_wings(self, tag=None):
        return []

    def fleets(self, tag=None):
        return []


class TestResourceShortageIntegration(unittest.TestCase):
    def test_detector_triggers_on_single_or_total_shortage_as_advisory(self) -> None:
        # 单项缺额 >= 8 触发
        g = _ResGame({
            "balance_source": "engine_resource_manager",
            "shortages": {"rubber": -6.0, "steel": -18.5},
            "available": {"steel": 120.0, "rubber": 10.0},
            "consumption": {"steel": 138.5, "rubber": 16.0},
        })
        items = det_eco.detect_resource_shortage(_make_rd_ctx(g))
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual(it["code"], "RESOURCE_SHORTAGE")
        self.assertEqual(it["severity"], "advisory")
        self.assertEqual(list(it["detail"]["shortages"].keys()), ["steel", "rubber"])
        self.assertIn("steel -18", it["title"])
        self.assertEqual(g.calls, [("GER", {"include_trade": False, "include_ledger": True})])

        # 多项小缺额合计 >= 12 触发（每项 < 8 但总和 13）
        g_tot = _ResGame({
            "balance_source": "engine_resource_manager",
            "shortages": {"steel": -7.0, "aluminium": -6.0},
        })
        items_tot = det_eco.detect_resource_shortage(_make_rd_ctx(g_tot))
        self.assertEqual(len(items_tot), 1)
        self.assertEqual(items_tot[0]["detail"]["total_deficit"], 13.0)

    def test_detector_silent_for_minor_shortage_or_legacy_payload_and_supports_fallback(self) -> None:
        # 轻微缺口（单项 < 8 且合计 < 12）不触发
        g_small = _ResGame({
            "balance_source": "engine_resource_manager",
            "shortages": {"steel": -5.0, "rubber": -3.0},
        })
        self.assertEqual(det_eco.detect_resource_shortage(_make_rd_ctx(g_small)), [])

        # 非 engine_resource_manager 口径直接跳过，防误报
        g_untrusted = _ResGame({"shortages": {"steel": -99.0}})
        self.assertEqual(det_eco.detect_resource_shortage(_make_rd_ctx(g_untrusted)), [])

        # 旧签名 resources(tag) 回退依然可用
        g_leg = _ResGame(
            {"balance_source": "engine_resource_manager", "shortages": {"oil": -20.0}},
            legacy_sig=True,
        )
        items = det_eco.detect_resource_shortage(_make_rd_ctx(g_leg))
        self.assertEqual(len(items), 1)
        self.assertIn("oil", items[0]["detail"]["shortages"])

        # 确认已注册进引擎 DETECTORS 且被渲染为非阻塞提醒
        self.assertIn(det_eco.detect_resource_shortage, rd_engine.DETECTORS)
        sec = rd_engine.format_briefing_section({"blocking": [], "advisory": items})
        self.assertTrue(any("RESOURCE_SHORTAGE" in line for line in sec))
        self.assertIn("hoi4_inspect", items[0]["suggested_actions"][1])

    def test_brief_collect_and_render_resource_shortages(self) -> None:
        g = _ResGame({
            "balance_source": "engine_resource_manager",
            "shortages": {"tungsten": -4.25, "steel": -18.5},
        })
        collected = bc._collect_resource_shortages(g, "GER")
        self.assertEqual(list(collected.items()), [("steel", -18.5), ("tungsten", -4.25)])
        self.assertEqual(bc._collect_resource_shortages(_ResGame({"shortages": {"steel": -10}}), "GER"), {})

        base_data = {
            "country": {"political_power": 100, "stability": 0.7, "war_support": 0.5, "manpower": 500000, "fuel": 10000},
            "factories": {"civ_total": 40, "construction_queue_len": 3, "mil_total": 30, "mil_free": 0, "dock_total": 10},
            "states_count": 20,
            "army": {"total_divisions": 30, "unassigned_divisions": 0},
            "war": {"at_war": False, "enemies": []},
            "resource_shortages": collected,
        }
        lines = br._render_core_stats(base_data)
        res_lines = [ln for ln in lines if "资源缺额" in ln]
        self.assertEqual(len(res_lines), 1)
        self.assertIn("steel -18.5", res_lines[0])
        self.assertIn("tungsten -4.2", res_lines[0])

        # 无缺额时不渲染该行，零 token 开销
        base_data["resource_shortages"] = {}
        lines_clean = br._render_core_stats(base_data)
        self.assertFalse(any("资源缺额" in ln for ln in lines_clean))


class TestConstructionCgBoundHeuristic(unittest.TestCase):
    def test_is_cg_bound_construction_cases(self) -> None:
        # 1) 早期高消费品带未满尾项 -> 免报
        rows_tail = [{"factories": 15}, {"factories": 15}, {"factories": 6}, {"factories": 0}]
        self.assertTrue(rb.is_cg_bound_construction(rows_tail, 60))

        # 2) 早期高消费品恰好 15 的倍数且 >=25% -> 免报
        rows_exact = [{"factories": 15}, {"factories": 15}, {"factories": 0}, {"factories": 0}]
        self.assertTrue(rb.is_cg_bound_construction(rows_exact, 80))

        # 3) 全队列打满 15 厂 -> 免报 STALLED
        self.assertTrue(rb.is_cg_bound_construction([{"factories": 15}, {"factories": 15}], 150))

        # 4) 后期大国 200 民工仅前 2 项在建、后 10 项全 0（15% < 25%）-> 必须报警
        rows_late_stalled = [{"factories": 15}, {"factories": 15}] + [{"factories": 0}] * 10
        self.assertFalse(rb.is_cg_bound_construction(rows_late_stalled, 200))

        # 5) 前置 0 厂卡死导致后面项仍在建 -> 必须报警
        rows_front_zero = [{"factories": 0}, {"factories": 15}, {"factories": 15}, {"factories": 6}]
        self.assertFalse(rb.is_cg_bound_construction(rows_front_zero, 80))

        # 6) 任一项显式标记 stalled=True -> 必须报警
        rows_marked = [{"factories": 15}, {"factories": 15}, {"factories": 5, "stalled": True}]
        self.assertFalse(rb.is_cg_bound_construction(rows_marked, 70))

    def test_overview_light_alerts_reports_late_game_stall(self) -> None:
        rows_late_stalled = [{"factories": 15}, {"factories": 15}] + [{"factories": 0}] * 10
        ov = _DummyOverview(rows_late_stalled, civ=200)
        alerts = ov._light_alerts(
            "GER", {"civilian_factories": 200}, [], {"key": "rhineland"}, _cons=rows_late_stalled
        )
        self.assertTrue(any(a.startswith("CONSTRUCTION_STALLED:") for a in alerts))

        rows_tail = [{"factories": 15}, {"factories": 15}, {"factories": 6}, {"factories": 0}, {"factories": 0}, {"factories": 0}]
        ov_ok = _DummyOverview(rows_tail, civ=80)
        alerts_ok = ov_ok._light_alerts(
            "GER", {"civilian_factories": 80}, [], {"key": "rhineland"}, _cons=rows_tail
        )
        self.assertFalse(any(a.startswith("CONSTRUCTION_STALLED:") for a in alerts_ok))


class TestGarrisonMultiFileAndVerify(unittest.TestCase):
    def test_parse_all_txt_files_and_mod_override(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            occ_dir = os.path.join(td, "common", "occupation_laws")
            os.makedirs(occ_dir, exist_ok=True)
            with open(os.path.join(occ_dir, "occupation_laws.txt"), "w", encoding="utf-8") as fh:
                fh.write(
                    "local_police = {\n\tresistance_target = -0.15\n}\n"
                    "martial_law = {\n\tresistance_target = -0.50\n}\n"
                )
            with open(os.path.join(occ_dir, "01_dlc_mod_laws.txt"), "w", encoding="utf-8") as fh:
                fh.write(
                    "martial_law = {\n\tresistance_target = -0.65\n}\n"
                    "mod_special_garrison = {\n\tcompliance_gain = 0.05\n}\n"
                    "skip_missing = {\n\tmissing_garrison_law = yes\n}\n"
                )
            with open(os.path.join(occ_dir, "README.md"), "w", encoding="utf-8") as fh:
                fh.write("ignored_law = {\n}\n")

            laws = gar.parse_occupation_laws_file(td)
            by_key = {row["key"]: row["modifiers"] for row in laws}
            self.assertEqual([row["key"] for row in laws], ["local_police", "martial_law", "mod_special_garrison"])
            self.assertEqual(by_key["martial_law"]["resistance_target"], -0.65)
            self.assertEqual(by_key["mod_special_garrison"]["compliance_gain"], 0.05)

    def test_set_default_occupation_policy_verify_matched_flag(self) -> None:
        from tests.unit.test_mio_garrison import _FakeBackend, _FakeCountry, _FakeGame, _FakeMem

        class _UpdatingBackend(_FakeBackend):
            def __init__(self, mem, law_ptr, new_key: str) -> None:
                super().__init__(mem)
                self._law_ptr = law_ptr
                self._new_key = new_key

            def post_drained(self, game, cmd_ptr: int) -> dict:
                res = super().post_drained(game, cmd_ptr)
                if self._new_key:
                    self.mem.write_stdstring(self._law_ptr + 0x10, self._new_key)
                return res

        with tempfile.TemporaryDirectory() as td:
            occ_dir = os.path.join(td, "common", "occupation_laws")
            os.makedirs(occ_dir, exist_ok=True)
            with open(os.path.join(occ_dir, "occupation_laws.txt"), "w", encoding="utf-8") as fh:
                fh.write("secret_police = {\n}\nmartial_law = {\n}\n")

            mem = _FakeMem()
            c_ptr, occ_ptr, law_ptr = 0x100000, 0x120000, 0x130000
            mem.map_block(c_ptr, 0x1100)
            mem.map_block(occ_ptr, 0x200)
            mem.map_block(law_ptr, 0x80)
            mem.write(c_ptr + 0xFD0, struct.pack("<Q", occ_ptr))
            mem.write(occ_ptr + 0x118, struct.pack("<Q", law_ptr))
            mem.write_stdstring(law_ptr + 0x10, "martial_law")
            game = _FakeGame(mem, _FakeCountry(c_ptr, 2), [], td)

            # 后端未回写：verified.matched 应为 False
            res_unmatched = gar.set_default_occupation_policy(game, "secret_police", backend=_FakeBackend(mem))
            self.assertTrue(res_unmatched["ok"])
            self.assertEqual(res_unmatched["verified"]["default_law"], "martial_law")
            self.assertFalse(res_unmatched["verified"]["matched"])

            # 后端正确落盘：verified.matched 应为 True
            res_matched = gar.set_default_occupation_policy(
                game, "secret_police", backend=_UpdatingBackend(mem, law_ptr, "secret_police")
            )
            self.assertTrue(res_matched["ok"])
            self.assertEqual(res_matched["verified"]["default_law"], "secret_police")
            self.assertTrue(res_matched["verified"]["matched"])


if __name__ == "__main__":
    unittest.main()
