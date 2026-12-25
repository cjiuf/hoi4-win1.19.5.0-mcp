# -*- coding: utf-8 -*-
"""敌军登陆/失守告警（HOSTILE_LANDING）单元测试。"""
import os
import sys
import unittest
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
CALLING = os.path.join(ROOT, "calling")
if CALLING not in sys.path:
    sys.path.insert(0, CALLING)

from autopilot.reddots import detectors_military as dm  # noqa: E402
from autopilot.reddots import rules as rd_rules  # noqa: E402


class TestHostileLanding(unittest.TestCase):
    def test_detects_allied_and_own_breaches(self):
        owner_map = {1: "USA", 2: "USA", 10: "PHI", 11: "PHI", 20: "JAP"}
        ctrl_map = {1: "USA", 2: "JAP", 10: "PHI", 11: "PSR", 20: "JAP"}
        s2p = {378: [1, 2], 327: [10, 11], 524: [20]}
        hits = dm.find_hostile_landings(
            SimpleNamespace(),
            "USA",
            allies={"USA", "PHI"},
            enemies={"JAP", "PSR"},
            owner_map=owner_map,
            ctrl_map=ctrl_map,
            state_to_provs=s2p,
        )
        self.assertEqual([h["state_id"] for h in hits], [378, 327])
        self.assertTrue(hits[0]["is_mine"])
        self.assertEqual(hits[0]["enemy_tags"], ["JAP"])
        self.assertFalse(hits[1]["is_mine"])
        self.assertEqual(hits[1]["enemy_tags"], ["PSR"])

    def test_peace_and_strict_codes(self):
        self.assertIn("HOSTILE_LANDING", rd_rules.STRICT_CODES)
        self.assertIn("HOSTILE_LANDING", rd_rules.NON_IGNORABLE_CODES)
        ctx = rd_rules.RedDotContext(
            g=SimpleNamespace(), tag="USA", country=None,
            date_text="1942.01.01", date_raw=1, state={}, at_war=False, fast=True,
        )
        self.assertEqual(dm.detect_hostile_landing(ctx), [])

    def test_default_maps_unpacks_tuple_return(self):
        from unittest.mock import patch
        import mapdata
        from mapdata_sub import live_controllers as lc

        with patch.object(lc, "province_owner_map", return_value=({1: "PHI"}, {})), \
             patch.object(lc, "province_controller_map", return_value={1: "PSR"}), \
             patch.object(mapdata, "load_state_provinces", return_value=({327: [1]}, {1: 327})):
            hits = dm.find_hostile_landings(
                SimpleNamespace(),
                "USA",
                allies={"USA", "PHI"},
                enemies={"PSR"},
            )
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["state_id"], 327)
        self.assertEqual(hits[0]["enemy_tags"], ["PSR"])


if __name__ == "__main__":
    unittest.main()
