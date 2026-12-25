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

    def test_severity_grading_and_stable_state_signature(self):
        from unittest.mock import patch

        # 仅盟友州失地 -> 降级 advisory（非阻塞），避免远方沦陷盟友引发停表风暴
        ally_only = [{"state_id": 327, "owner": "PHI", "is_mine": False,
                      "enemy_tags": ["JAP"], "enemy_prov_count": 3, "total_prov_count": 8,
                      "sample_provinces": [10, 11, 12]}]
        ctx_ally = rd_rules.RedDotContext(
            g=SimpleNamespace(), tag="USA", country=None,
            date_text="1942.01.12", date_raw=100, state={}, at_war=True, fast=False,
        )
        with patch.object(dm, "find_hostile_landings", return_value=ally_only):
            items_a = dm.detect_hostile_landing(ctx_ally)
        self.assertEqual(len(items_a), 1)
        self.assertEqual(items_a[0]["severity"], "advisory")

        # 本土州失守 -> strict；同一州内单省数波动（1 省 -> 2 省）签名保持稳定，不重复作废 ack
        mine_1 = [{"state_id": 378, "owner": "USA", "is_mine": True,
                   "enemy_tags": ["JAP"], "enemy_prov_count": 1, "total_prov_count": 10,
                   "sample_provinces": [1]}]
        mine_2 = [{"state_id": 378, "owner": "USA", "is_mine": True,
                   "enemy_tags": ["JAP"], "enemy_prov_count": 2, "total_prov_count": 10,
                   "sample_provinces": [1, 2]}]
        mine_new_state = mine_2 + [{"state_id": 629, "owner": "USA", "is_mine": True,
                                    "enemy_tags": ["JAP"], "enemy_prov_count": 1,
                                    "total_prov_count": 3, "sample_provinces": [50]}]
        ctx_m = rd_rules.RedDotContext(
            g=SimpleNamespace(), tag="USA", country=None,
            date_text="1942.01.12", date_raw=100, state={}, at_war=True, fast=False,
        )
        with patch.object(dm, "find_hostile_landings", return_value=mine_1):
            it1 = dm.detect_hostile_landing(ctx_m)[0]
        with patch.object(dm, "find_hostile_landings", return_value=mine_2):
            it2 = dm.detect_hostile_landing(ctx_m)[0]
        with patch.object(dm, "find_hostile_landings", return_value=mine_new_state):
            it3 = dm.detect_hostile_landing(ctx_m)[0]
        self.assertEqual(it1["severity"], "strict")
        self.assertEqual(it1["signature"], it2["signature"])
        self.assertEqual(it1["tier"], it2["tier"])
        self.assertNotEqual(it2["signature"], it3["signature"])
        self.assertGreater(it3["tier"], it2["tier"])

    def test_fast_scan_throttles_within_same_day_and_refreshes_on_new_day(self):
        from unittest.mock import patch

        shared_state = {}
        hit = [{"state_id": 378, "owner": "USA", "is_mine": True,
                "enemy_tags": ["JAP"], "enemy_prov_count": 1, "total_prov_count": 10,
                "sample_provinces": [1]}]
        calls = []

        def _fake_find(_g, _tag):
            calls.append(1)
            return hit

        ctx_d1 = rd_rules.RedDotContext(
            g=SimpleNamespace(), tag="USA", country=None,
            date_text="1942.01.12", date_raw=100, state=shared_state, at_war=True, fast=True,
        )
        ctx_d2 = rd_rules.RedDotContext(
            g=SimpleNamespace(), tag="USA", country=None,
            date_text="1942.01.13", date_raw=124, state=shared_state, at_war=True, fast=True,
        )
        ctx_full = rd_rules.RedDotContext(
            g=SimpleNamespace(), tag="USA", country=None,
            date_text="1942.01.13", date_raw=124, state=shared_state, at_war=True, fast=False,
        )
        with patch.object(dm, "find_hostile_landings", side_effect=_fake_find):
            dm.detect_hostile_landing(ctx_d1)
            dm.detect_hostile_landing(ctx_d1)  # 同日快扫命中缓存
            self.assertEqual(len(calls), 1)
            dm.detect_hostile_landing(ctx_d2)  # 跨日重扫
            self.assertEqual(len(calls), 2)
            dm.detect_hostile_landing(ctx_full)  # fast=False 强制实时扫描
            self.assertEqual(len(calls), 3)


if __name__ == "__main__":
    unittest.main()
