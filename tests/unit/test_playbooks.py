# -*- coding: utf-8 -*-
"""calling/playbooks.py 剧本查询、模式切换、门控筛选与破局策略离线单元测试。"""
from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
for _p in (ROOT, CALLING):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import playbooks as pb  # noqa: E402
from tests.fakes import FakeCountry  # noqa: E402


class TestPlaybookDataIntegrity(unittest.TestCase):
    """校验静态剧本表与非常规破局武器库的字段完整性与数值不变量。"""

    def test_major_tags_and_playbook_registry_complete(self) -> None:
        expected_majors = {"GER", "SOV", "USA", "ENG", "JAP", "ITA", "FRA"}
        self.assertEqual(pb.MAJOR_TAGS, expected_majors)
        self.assertTrue(expected_majors.issubset(set(pb.PLAYBOOKS.keys())))
        self.assertIn("DEFAULT", pb.PLAYBOOKS)

    def test_every_playbook_has_valid_required_fields(self) -> None:
        required_nonempty_lists = (
            "focus_priority",
            "tech_priority",
            "pp_spending_order",
            "political_decisions_priority",
            "forbidden_focus_keywords",
            "forbidden_tech_keywords",
        )
        for tag, book in pb.PLAYBOOKS.items():
            with self.subTest(tag=tag):
                self.assertIsInstance(book.get("name"), str)
                self.assertTrue(book["name"].strip(), f"{tag} 剧本名称不能为空")
                self.assertIsInstance(book.get("allow_manual_justification"), bool)
                self.assertIsInstance(book.get("manual_justify_after_year"), int)

                for field in required_nonempty_lists:
                    vals = book.get(field)
                    self.assertIsInstance(vals, list, f"{tag}.{field} 应为 list")
                    self.assertTrue(vals, f"{tag}.{field} 不应为空")
                    self.assertTrue(
                        all(isinstance(item, str) and item.strip() for item in vals),
                        f"{tag}.{field} 存在空字符串或非字符串元素",
                    )

                ratios = book.get("prod_ratios")
                self.assertIsInstance(ratios, dict)
                self.assertTrue(ratios)
                for k, v in ratios.items():
                    self.assertIsInstance(k, str)
                    self.assertGreaterEqual(v, 0.0)
                self.assertAlmostEqual(sum(ratios.values()), 1.0, places=6)

                by_year = book.get("target_divisions_by_year")
                self.assertIsInstance(by_year, dict)
                self.assertTrue(by_year)
                years = sorted(by_year.keys())
                prev_divs = 0
                for y in years:
                    self.assertGreaterEqual(y, 1936)
                    self.assertGreater(by_year[y], prev_divs)
                    prev_divs = by_year[y]

                self.assertGreater(book["stop_attack_org_ratio"], 0.0)
                self.assertLess(book["stop_attack_org_ratio"], book["min_attack_org_ratio"])
                self.assertLessEqual(book["min_attack_org_ratio"], 1.0)
                self.assertGreater(book["min_attack_str_ratio"], 0.0)
                self.assertLessEqual(book["min_attack_str_ratio"], 1.0)
                self.assertGreater(book["min_garrison_ratio"], 0.0)
                self.assertLess(book["min_garrison_ratio"], 1.0)

                for cheese_key in book.get("available_cheese_tactics") or []:
                    self.assertIn(cheese_key, pb.BREAKOUT_AND_CHEESE_ARSENAL)

    def test_ger_operative_tables_integrity(self) -> None:
        ger = pb.PLAYBOOKS["GER"]
        seq = ger["focus_sequence"]
        bl = set(ger["focus_blacklist"])
        self.assertGreater(len(seq), 10)
        seen_ids = set()
        for entry in seq:
            self.assertEqual(len(entry), 4)
            fid, min_divs, min_year, need_peace = entry
            self.assertIsInstance(fid, str)
            self.assertTrue(fid.strip())
            self.assertNotIn(fid, seen_ids, f"重复国策: {fid}")
            self.assertNotIn(fid, bl, f"主线国策不应出现在黑名单中: {fid}")
            seen_ids.add(fid)
            self.assertIsInstance(min_divs, int)
            self.assertGreaterEqual(min_divs, 0)
            self.assertIsInstance(min_year, int)
            self.assertGreaterEqual(min_year, 1936)
            self.assertIsInstance(need_peace, bool)

        rby = ger["research_by_year"]
        for y in (1936, 1937, 1938, 1939):
            self.assertIn(y, rby)
            self.assertTrue(rby[y])
            self.assertTrue(all(isinstance(t, str) and t.strip() for t in rby[y]))

        phases = ger["construction_phases"]
        self.assertTrue(phases)
        prev_until = (0, 0)
        for ph in phases:
            self.assertGreater(ph["until"], prev_until)
            prev_until = ph["until"]
            self.assertTrue(str(ph.get("building") or "").strip())

        pr = ger["production_rules"]
        self.assertAlmostEqual(sum(pr["ratios_normal"].values()), 1.0, places=6)
        self.assertAlmostEqual(sum(pr["ratios_rifle_surplus"].values()), 1.0, places=6)
        self.assertGreater(pr["rifle_stockpile_soft_cap"], 0)
        self.assertGreater(pr["rifle_max_factories"], 0)

        for fid, req_tags in ger["hold_focus_until_capitulated"].items():
            self.assertTrue(fid.strip())
            self.assertTrue(req_tags)
            self.assertTrue(all(isinstance(t, str) and t == t.upper() for t in req_tags))

    def test_breakout_arsenal_integrity_and_helper(self) -> None:
        expected_keys = {
            "paradrop_france_benelux",
            "dutch_east_indies_1936_gambit",
            "early_1936_anschluss_manpower_spam",
            "bathtub_sealion_uk_invasion",
            "order_66_military_access_kill",
        }
        self.assertEqual(set(pb.BREAKOUT_AND_CHEESE_ARSENAL.keys()), expected_keys)
        for key, item in pb.BREAKOUT_AND_CHEESE_ARSENAL.items():
            with self.subTest(tactic=key):
                self.assertTrue(str(item.get("name") or "").strip())
                self.assertTrue(str(item.get("applicable_when") or "").strip())
                self.assertTrue(str(item.get("mechanics_principle") or "").strip())
                targets = item.get("target_tags")
                self.assertIsInstance(targets, list)
                self.assertTrue(targets)
                steps_or_notes = (
                    item.get("execution_steps") or item.get("version_1_19_important_notes")
                )
                self.assertTrue(steps_or_notes)
                self.assertTrue(all(isinstance(s, str) and s.strip() for s in steps_or_notes))

        self.assertEqual(pb._p(a=1, b="x"), {"a": 1, "b": "x"})


class TestPlaybookLookupAndMode(unittest.TestCase):
    """覆盖国家剧本查询、大小写归一化、默认兜底与运行模式管理。"""

    def setUp(self) -> None:
        self._saved_modes = dict(pb._ACTIVE_PLAYBOOK_MODES)
        pb._ACTIVE_PLAYBOOK_MODES.clear()

    def tearDown(self) -> None:
        pb._ACTIVE_PLAYBOOK_MODES.clear()
        pb._ACTIVE_PLAYBOOK_MODES.update(self._saved_modes)

    def test_get_playbook_case_insensitive_and_fallback(self) -> None:
        ger = FakeCountry("ger")
        self.assertIs(pb.get_playbook(ger.tag), pb.PLAYBOOKS["GER"])
        self.assertIs(pb.get_playbook("ger"), pb.PLAYBOOKS["GER"])
        self.assertIs(pb.get_playbook("GeR"), pb.PLAYBOOKS["GER"])
        for tag in ("SOV", "USA", "ENG", "JAP", "ITA", "FRA"):
            self.assertIs(pb.get_playbook(tag.lower()), pb.PLAYBOOKS[tag])

        # 未知国家及空值/异常参数兜底到 DEFAULT
        for unknown in ("POL", "BEL", "ZZZ", "", None, 123):
            self.assertIs(pb.get_playbook(unknown), pb.PLAYBOOKS["DEFAULT"])

    def test_get_and_set_playbook_mode_lifecycle(self) -> None:
        for major in ("GER", "sov", "Usa"):
            self.assertEqual(pb.get_playbook_mode(major), "historical")
        for minor in ("POL", "bel", "", None):
            self.assertEqual(pb.get_playbook_mode(minor), "minor_breakout")

        res = pb.set_playbook_mode("ger", "CHEESE_BREAKOUT")
        self.assertEqual(res, {"ok": True, "tag": "GER", "mode": "cheese_breakout"})
        self.assertEqual(pb.get_playbook_mode("GER"), "cheese_breakout")
        self.assertEqual(pb.get_playbook_mode("ger"), "cheese_breakout")
        # 不影响其他国家
        self.assertEqual(pb.get_playbook_mode("SOV"), "historical")

        # 空 mode 默认回落为 historical
        res_default = pb.set_playbook_mode("pol", "")
        self.assertEqual(res_default, {"ok": True, "tag": "POL", "mode": "historical"})
        self.assertEqual(pb.get_playbook_mode("POL"), "historical")

        res_minor = pb.set_playbook_mode("USA", "minor_breakout")
        self.assertEqual(res_minor, {"ok": True, "tag": "USA", "mode": "minor_breakout"})
        self.assertEqual(pb.get_playbook_mode("usa"), "minor_breakout")

        # 非法模式返回错误且不污染已有状态
        bad = pb.set_playbook_mode("GER", "blitz_only")
        self.assertFalse(bad["ok"])
        self.assertIn("invalid mode", bad["error"])
        self.assertEqual(pb.get_playbook_mode("GER"), "cheese_breakout")


class TestFocusAndTechFilters(unittest.TestCase):
    """覆盖国策评分门控、黑名单与国策/科技关键词禁用逻辑。"""

    def test_focus_scores_respects_year_division_and_peace_gates(self) -> None:
        # 1936 和平 0 师：所有 1936 零门槛国策放行，首项为 2000，步长 -5
        s36_peace = pb.focus_scores("ger", year=1936, divisions=0, at_war=False)
        self.assertEqual(s36_peace["GER_remilitarize_the_rhineland"], 2000)
        self.assertEqual(s36_peace["GER_reorganize_the_wehrmacht"], 1995)
        self.assertIn("GER_party_chancellor_bormann", s36_peace)
        self.assertNotIn("GER_coal_liquefaction", s36_peace)
        self.assertNotIn("GER_anschluss", s36_peace)

        # 1936 战时：need_peace=True 的莱茵兰被过滤，need_peace=False 的保留
        s36_war = pb.focus_scores("GER", year=1936, divisions=0, at_war=True)
        self.assertNotIn("GER_remilitarize_the_rhineland", s36_war)
        self.assertEqual(s36_war["GER_reorganize_the_wehrmacht"], 1995)

        # 德奥合并需要 1937 + 54 师 + 和平
        self.assertNotIn("GER_anschluss", pb.focus_scores("GER", 1937, 53, False))
        self.assertNotIn("GER_anschluss", pb.focus_scores("GER", 1936, 60, False))
        self.assertNotIn("GER_anschluss", pb.focus_scores("GER", 1937, 60, True))
        s37_ok = pb.focus_scores("GER", 1937, 54, False)
        self.assertIn("GER_anschluss", s37_ok)
        self.assertEqual(s37_ok["GER_anschluss"], 2000 - 14 * 5)

        # 但泽需要 100 师 / 1939 / 和平；对苏战争需要 90 师 / 1941 / 允许战时
        s41_war = pb.focus_scores("GER", 1941, 100, True)
        self.assertNotIn("GER_danzig_or_war", s41_war)
        self.assertIn("GER_war_with_the_ussr", s41_war)

        s41_peace = pb.focus_scores("GER", 1941, 100, False)
        self.assertIn("GER_danzig_or_war", s41_peace)
        self.assertIn("GER_war_with_the_ussr", s41_peace)
        self.assertGreater(s41_peace["GER_danzig_or_war"], s41_peace["GER_war_with_the_ussr"])

        # 无 focus_sequence 的国家返回空字典
        self.assertEqual(pb.focus_scores("USA", 1940, 120, False), {})
        self.assertEqual(pb.focus_scores("POL", 1940, 120, False), {})

    def test_blacklist_returns_isolated_set(self) -> None:
        ger_bl = pb.blacklist("ger")
        self.assertIsInstance(ger_bl, set)
        self.assertIn("GER_oppose_hitler", ger_bl)
        self.assertIn("GER_danzig_for_slovakia", ger_bl)
        self.assertIn("form_organization_todt", ger_bl)
        # 修改返回值不应污染静态数据
        ger_bl.add("DUMMY_TEST_FOCUS")
        self.assertNotIn("DUMMY_TEST_FOCUS", pb.blacklist("GER"))

        self.assertEqual(pb.blacklist("SOV"), set())
        self.assertEqual(pb.blacklist("UNKNOWN"), set())

    def test_is_focus_forbidden_and_is_tech_forbidden(self) -> None:
        # 德国国策禁用（大小写不敏感子串）
        self.assertTrue(pb.is_focus_forbidden("ger", "GER_OPPOSE_HITLER"))
        self.assertTrue(pb.is_focus_forbidden("GER", "ger_plan_z_navy"))
        self.assertTrue(pb.is_focus_forbidden("GER", "GER_befriend_japan"))
        self.assertFalse(pb.is_focus_forbidden("GER", "GER_anschluss"))
        self.assertFalse(pb.is_focus_forbidden("GER", ""))
        self.assertFalse(pb.is_focus_forbidden("GER", None))

        # 其他大国与小国（DEFAULT）差异
        self.assertTrue(pb.is_focus_forbidden("SOV", "start_civil_war_event"))
        self.assertTrue(pb.is_focus_forbidden("USA", "turn_communist_focus"))
        self.assertFalse(pb.is_focus_forbidden("POL", "turn_communist_focus"))
        self.assertTrue(pb.is_focus_forbidden("POL", "military_coup"))

        # 科技禁用
        self.assertTrue(pb.is_tech_forbidden("GER", "improved_BATTLESHIP_hull"))
        self.assertTrue(pb.is_tech_forbidden("GER", "early_carrier"))
        self.assertTrue(pb.is_tech_forbidden("GER", "strategic_bomber1"))
        self.assertTrue(pb.is_tech_forbidden("GER", "basic_heavy_tank_chassis"))
        self.assertFalse(pb.is_tech_forbidden("GER", "basic_medium_tank_chassis"))
        self.assertFalse(pb.is_tech_forbidden("GER", ""))
        self.assertFalse(pb.is_tech_forbidden("GER", None))

        # 其他大国不禁用战列舰但禁用超重/战略轰炸机
        self.assertFalse(pb.is_tech_forbidden("USA", "basic_battleship"))
        self.assertTrue(pb.is_tech_forbidden("USA", "super_heavy_tank"))
        self.assertTrue(pb.is_tech_forbidden("POL", "strategic_bomber2"))


class TestTargetsWarRulesAndBreakout(unittest.TestCase):
    """覆盖目标师数、战争国策等待、战线规则与非常规破局策略摘要。"""

    def setUp(self) -> None:
        self._saved_modes = dict(pb._ACTIVE_PLAYBOOK_MODES)
        pb._ACTIVE_PLAYBOOK_MODES.clear()

    def tearDown(self) -> None:
        pb._ACTIVE_PLAYBOOK_MODES.clear()
        pb._ACTIVE_PLAYBOOK_MODES.update(self._saved_modes)

    def test_get_target_divisions_boundaries_and_empty_fallback(self) -> None:
        self.assertEqual(pb.get_target_divisions("ger", 1930), 65)
        self.assertEqual(pb.get_target_divisions("GER", 1936), 65)
        self.assertEqual(pb.get_target_divisions("GER", 1938), 110)
        self.assertEqual(pb.get_target_divisions("GER", 1941), 200)
        self.assertEqual(pb.get_target_divisions("GER", 1946), 200)

        self.assertEqual(pb.get_target_divisions("POL", 1935), 24)
        self.assertEqual(pb.get_target_divisions("POL", 1939), 65)
        self.assertEqual(pb.get_target_divisions("POL", 1945), 85)

        # target_divisions_by_year 为空时返回兜底值 60
        with patch.dict(pb.PLAYBOOKS, {"TST": {"name": "空师数测试", "target_divisions_by_year": {}}}):
            self.assertEqual(pb.get_target_divisions("TST", 1939), 60)

    def test_is_focus_held_by_war_state(self) -> None:
        self.assertFalse(pb.is_focus_held_by_war_state("GER", "GER_anschluss", ["POL"], []))
        self.assertTrue(pb.is_focus_held_by_war_state("GER", "GER_around_maginot", ["POL"], None))
        self.assertTrue(pb.is_focus_held_by_war_state("GER", "GER_around_maginot", ["POL"], ["FRA"]))
        self.assertFalse(pb.is_focus_held_by_war_state("GER", "GER_around_maginot", ["POL"], ["pol"]))

        # 双前置投降条件：仅投降一个仍应等待，两者皆投降才放行
        self.assertTrue(pb.is_focus_held_by_war_state("GER", "GER_war_with_the_ussr", [], ["POL"]))
        self.assertTrue(pb.is_focus_held_by_war_state("GER", "GER_war_with_the_ussr", [], ["FRA"]))
        self.assertFalse(
            pb.is_focus_held_by_war_state("GER", "GER_war_with_the_ussr", [], ["pol", "fra"])
        )
        self.assertFalse(pb.is_focus_held_by_war_state("USA", "GER_around_maginot", ["POL"], []))

    def test_get_front_allocation_rule(self) -> None:
        self.assertIsNone(pb.get_front_allocation_rule("GER", ["SOV", "ENG"]))
        fake_book = {
            "name": "战线规则测试",
            "war_Front_priorities": [
                {"condition_enemy": "", "ratio": 0.1},
                {"condition_enemy": "SOV", "ratio": 0.7, "note": "东线主攻"},
                {"condition_enemy": "ENG", "ratio": 0.3, "note": "海岸守备"},
            ],
        }
        with patch.dict(pb.PLAYBOOKS, {"TST": fake_book}):
            self.assertIsNone(pb.get_front_allocation_rule("TST", None))
            self.assertIsNone(pb.get_front_allocation_rule("TST", ["FRA"]))
            hit_sov = pb.get_front_allocation_rule("TST", ["fra", "sov"])
            self.assertEqual(hit_sov["note"], "东线主攻")
            hit_eng = pb.get_front_allocation_rule("TST", ["ENG"])
            self.assertEqual(hit_eng["note"], "海岸守备")

    def test_get_breakout_tactics_major_scenarios(self) -> None:
        # 1) 德国 1936 和平历史模式
        out36 = pb.get_breakout_tactics("ger", year=1936)
        self.assertEqual(out36["tag"], "GER")
        self.assertFalse(out36["is_minor"])
        self.assertEqual(out36["current_mode"], "historical")
        self.assertIn("大国史实稳健模式", out36["policy_note"])
        self.assertEqual(
            out36["recommended_for_current_situation"],
            ["early_1936_anschluss_manpower_spam"],
        )
        self.assertEqual(
            set(out36["arsenal"].keys()),
            {
                "early_1936_anschluss_manpower_spam",
                "dutch_east_indies_1936_gambit",
                "paradrop_france_benelux",
                "bathtub_sealion_uk_invasion",
            },
        )
        sample = out36["arsenal"]["paradrop_france_benelux"]
        self.assertTrue(sample["name"])
        self.assertTrue(sample["applicable_when"])
        self.assertTrue(sample["mechanics_principle"])
        self.assertTrue(sample["execution_steps"])
        self.assertEqual(sample["version_1_19_notes"], [])

        # 2) 德国 1939 与英法开战且战线僵持：不重复添加推荐项
        out39 = pb.get_breakout_tactics("GER", year=1939, active_enemy_tags=["fra", "eng"], stalled=True)
        self.assertIn("小国/非常规破局模式", out39["policy_note"])
        self.assertEqual(
            out39["recommended_for_current_situation"],
            ["paradrop_france_benelux", "bathtub_sealion_uk_invasion"],
        )

        # 3) 切换为 cheese_breakout 模式后即使未开战也输出破局策略提示
        pb.set_playbook_mode("GER", "cheese_breakout")
        out_cheese = pb.get_breakout_tactics("GER", year=1937)
        self.assertEqual(out_cheese["current_mode"], "cheese_breakout")
        self.assertIn("小国/非常规破局模式", out_cheese["policy_note"])

        # 4) available_cheese_tactics 为空的大国（USA）自动开放全部武器库
        out_usa = pb.get_breakout_tactics("USA", year=1940, stalled=True)
        self.assertEqual(set(out_usa["arsenal"].keys()), set(pb.BREAKOUT_AND_CHEESE_ARSENAL.keys()))
        self.assertEqual(
            out_usa["recommended_for_current_situation"],
            ["paradrop_france_benelux", "bathtub_sealion_uk_invasion"],
        )

    def test_get_breakout_tactics_minor_and_edge_cases(self) -> None:
        # 中小国 1936 和平：推荐荷兰+军通杀+伞击法国
        out_pol = pb.get_breakout_tactics("pol", year=1936)
        self.assertEqual(out_pol["tag"], "POL")
        self.assertTrue(out_pol["is_minor"])
        self.assertEqual(out_pol["current_mode"], "minor_breakout")
        self.assertIn("小国/非常规破局模式", out_pol["policy_note"])
        self.assertEqual(
            out_pol["recommended_for_current_situation"],
            [
                "dutch_east_indies_1936_gambit",
                "order_66_military_access_kill",
                "paradrop_france_benelux",
            ],
        )
        self.assertEqual(set(out_pol["arsenal"].keys()), set(pb.BREAKOUT_AND_CHEESE_ARSENAL.keys()))
        self.assertTrue(out_pol["arsenal"]["order_66_military_access_kill"]["version_1_19_notes"])

        # 中小国已开战：不再推荐 1936 和平开局偷荷兰/军通杀
        out_pol_war = pb.get_breakout_tactics("POL", year=1937, active_enemy_tags=["GER"])
        self.assertEqual(out_pol_war["recommended_for_current_situation"], ["paradrop_france_benelux"])

        # 中小国 1940 和平且未僵持：无默认推荐
        out_pol_40 = pb.get_breakout_tactics("POL", year=1940)
        self.assertEqual(out_pol_40["recommended_for_current_situation"], [])

        # 空 tag 容错 + 过滤不存在于武器库的无效键
        with patch.dict(
            pb.PLAYBOOKS,
            {"TST": {"name": "非法武器库键测试", "available_cheese_tactics": ["nonexistent_key", "bathtub_sealion_uk_invasion"]}},
        ):
            out_tst = pb.get_breakout_tactics("TST", year=1940)
            self.assertEqual(list(out_tst["arsenal"].keys()), ["bathtub_sealion_uk_invasion"])

        out_empty = pb.get_breakout_tactics("", year=1936)
        self.assertEqual(out_empty["tag"], "")
        self.assertTrue(out_empty["is_minor"])


if __name__ == "__main__":
    unittest.main()
