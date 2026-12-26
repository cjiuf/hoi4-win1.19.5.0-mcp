# -*- coding: utf-8 -*-
"""Phase 5 代码复审检出的 P1/P2 缺陷回归单测。"""
from __future__ import annotations

import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
CALLING = ROOT / "calling"
for _p in (str(ROOT), str(CALLING)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


class TestPhase5ReviewFixes(unittest.TestCase):
    """覆盖 Phase 5 复审修复的全部边界与回归场景。"""

    def test_chassis_inherit_when_archetype_equals_parent(self):
        """P1-1: archetype == parent 时仍应正常继承基类槽位与属性。"""
        from designmeta_sub.parser_chassis import _resolve_chassis_entry

        raw = {
            "base_tank": {
                "key": "base_tank",
                "archetype": None,
                "parent": None,
                "year": 1936,
                "is_archetype": True,
                "is_buildable": False,
                "type": "armor",
                "type_override": None,
                "allowed_types": [],
                "interface_category": "interface_category_armor",
                "file": "tank_chassis.txt",
                "slots_mode": {
                    "main_armament_slot": {
                        "required": True,
                        "allowed_module_categories": ["tank_gun"],
                    }
                },
                "default_modules": {"main_armament_slot": "tank_small_cannon"},
                "module_count_limits": [],
                "upgrades": ["tank_nsb_engine_upgrade"],
                "stats": {"soft_attack": 10.0},
                "resources": {"steel": 2.0},
            },
            "derived_tank": {
                "key": "derived_tank",
                "archetype": "base_tank",
                "parent": "base_tank",
                "year": 1938,
                "is_archetype": False,
                "is_buildable": True,
                "type": None,
                "type_override": None,
                "allowed_types": [],
                "interface_category": None,
                "file": "tank_chassis.txt",
                "slots_mode": "inherit",
                "default_modules": {},
                "module_count_limits": [],
                "upgrades": [],
                "stats": {},
                "resources": {},
            },
        }
        resolved = _resolve_chassis_entry("derived_tank", raw, {}, {}, set())
        self.assertIn("main_armament_slot", resolved["module_slots"])
        self.assertEqual(resolved["base_stats"].get("soft_attack"), 10.0)
        self.assertIn("tank_nsb_engine_upgrade", resolved["upgrades"])

    def test_pdx_parser_find_game_dir_override_and_priority(self):
        """5a P1-1: 显式无效路径不回退宿主目录；未指定时 config.game_dir 优先于环境变量。"""
        import config as _cfg
        import pdx_parser

        # 显式传入不存在路径，不得回退到真实安装目录（使用当前根盘符下的必然不存在路径，避免触发断联网络盘 SMB 超时）
        missing_dir = str(ROOT / "__definitely_not_existing_hoi4_dir__")
        self.assertIsNone(pdx_parser.find_game_dir(override=missing_dir))
        self.assertIsNone(pdx_parser.find_game_dir(game_dir=missing_dir))

        # 未显式传参时，优先使用 config.game_dir（即使环境变量存在）
        fake_dir = str(ROOT)
        with mock.patch.dict(os.environ, {"HOI4_GAME_DIR": str(CALLING), "HOI4_PATH": str(CALLING)}):
            with mock.patch.object(_cfg, "game_dir", return_value=fake_dir):
                self.assertEqual(pdx_parser.find_game_dir(), fake_dir)

    def test_pdx_parser_operators_quotes_and_inline_macro(self):
        """5a P1-2: 多字符比较符、引号内 #/} 与同行 @macro 后接命名块均应正确解析。"""
        import pdx_parser

        scalars, _ = pdx_parser.parse_block_items(
            "has_war_support >= 0.25\nnum_of_factories <= 50\nfoo == 2\nbar = 1"
        )
        self.assertEqual(
            scalars,
            [("has_war_support>=", "0.25"), ("num_of_factories<=", "50"), ("foo==", "2"), ("bar", "1")],
        )

        # 双引号内的 # 不得被截断
        src = 'name = "color #FF0000" }\nnext = { a = 1 } # real comment\n'
        cleaned = pdx_parser.strip_comments(src)
        self.assertIn('"color #FF0000" }', cleaned)
        self.assertNotIn("real comment", cleaned)

        # 双引号内的 } 不得提前闭合大括号
        brace_txt = 'a = "}" b = 1 } rest'
        end_pos, closed = pdx_parser.skip_braces(brace_txt, 0)
        self.assertTrue(closed)
        self.assertEqual(brace_txt[end_pos:].strip(), "rest")

        # 同行 @macro 定义后紧跟命名块不应被整行吞掉
        _, subblocks = pdx_parser.parse_block_items("@x = 1 foo = { a = 1 }")
        self.assertEqual(len(subblocks), 1)
        self.assertEqual(subblocks[0][0], "foo")

    def test_events_loc_handles_none_kind(self):
        """5c P2: _country_display_name(kind=None) 落入英文兜底时不抛 AttributeError。"""
        from events_sub import loc as ev_loc

        with mock.patch.object(ev_loc, "_live_country_name", return_value=None), \
             mock.patch.object(ev_loc, "_load_full_loc", return_value={}):
            name = ev_loc._country_display_name("GER", None, "en", g=None)
            self.assertIsInstance(name, str)
            self.assertTrue(len(name) > 0)

    def test_events_db_bidirectional_sync(self):
        """5c P1-3: _set_cached_db 同时写回 events_win 与 calling.events_win。"""
        from events_sub import db as ev_db

        fake_a = types.SimpleNamespace(_DB=None)
        fake_b = types.SimpleNamespace(_DB=None)
        marker = {"test": 1}
        orig_db = ev_db._DB
        try:
            with mock.patch.dict(sys.modules, {"events_win": fake_a, "calling.events_win": fake_b}):
                ev_db._set_cached_db(marker)
                self.assertIs(fake_a._DB, marker)
                self.assertIs(fake_b._DB, marker)
        finally:
            ev_db._DB = orig_db

    def test_combat_war_status_lazy_battles_fallback(self):
        """5f P1-4: 仅导入 combat_sub.war_status 时也能惰性解析 combats 函数。"""
        from combat_sub import war_status

        with mock.patch.object(war_status, "cb_hook", return_value=None):
            orig = sys.modules.pop("combat_sub.battles", None)
            try:
                fn = war_status._get_combats_fn()
                self.assertTrue(callable(fn))
            finally:
                if orig is not None:
                    sys.modules["combat_sub.battles"] = orig

    def test_coastal_checks_respects_zero_min_naval_supremacy(self):
        """5e P2: min_naval_supremacy=0.0 不得被 falsy 回退为 0.50。"""
        import paradrop_sm
        from paradrop_sub import coastal_checks

        task = {
            "tag": "GER",
            "target_enemy": "ENG",
            "naval_source_province": 100,
            "sea_regions": [18],
            "min_naval_supremacy": 0.0,
        }
        with mock.patch.object(paradrop_sm, "_check_troops_at_port", return_value={"ok": True}), \
             mock.patch.object(paradrop_sm, "_estimate_naval_supremacy", return_value={"min_ratio": 0.0}):
            res = coastal_checks.evaluate_coastal_readiness(
                None, task, cur_enemies={"ENG"}
            )
            self.assertTrue(res["checks"]["naval_supremacy_ok"])
            self.assertEqual(res["checks"]["min_naval_supremacy"], 0.0)
            self.assertTrue(res["ready"])

    def test_mcp_server_no_lambda_pollution_and_politics_edge_cases(self):
        """5a/5b: server.__dict__ 无 '<lambda>' 污染，且 hoi4_set_focus / hoi4_ideas_available 边界稳健。"""
        mcp_dir = str(ROOT / "mcp")
        if mcp_dir not in sys.path:
            sys.path.insert(0, mcp_dir)
        import server as srv

        self.assertNotIn("<lambda>", srv.__dict__)

        # hoi4_set_focus 缺参与非法 ptr 均返回结构化错误
        r_missing = srv.HANDLERS["hoi4_set_focus"]({})
        self.assertFalse(r_missing["ok"])
        self.assertEqual(r_missing.get("blocked_by"), "missing_parameter")

        r_bad_ptr = srv.HANDLERS["hoi4_set_focus"]({"ptr": "not_a_hex"})
        self.assertFalse(r_bad_ptr["ok"])
        self.assertEqual(r_bad_ptr.get("blocked_by"), "invalid_parameter")

        # hoi4_ideas_available(legal_only=True, limit=1) 遵循 limit
        fake_g = mock.Mock()
        fake_g.recommended_ideas.return_value = {
            "ideas": [{"id": "war_economy"}, {"id": "total_mobilization"}],
        }
        with mock.patch("tools.politics.game", return_value=fake_g):
            r_ideas = srv.HANDLERS["hoi4_ideas_available"]({"legal_only": True, "limit": 1})
            self.assertEqual(r_ideas["count"], 2)
            self.assertEqual(len(r_ideas["ideas"]), 1)


if __name__ == "__main__":
    unittest.main()
