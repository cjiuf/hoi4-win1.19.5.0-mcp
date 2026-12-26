# -*- coding: utf-8 -*-
"""732a951 实机复测新增 6 项问题与边界缺陷纯离线零注入回归测试。

覆盖项：
  #1  CB_AVAILABLE / 简报 wargoals / turnloop 过滤己方傀儡国、宗主国与同阵营盟友
  #2a legality 三值求值（Paradox NOT=NOR、IF/ELSE、is_hired_as_advisor、has_idea、DLC instance）与 idea_catalog/advisors 精准过滤
  #2b hoi4_inspect(topic='advisors') 尊重 limit 参数并优先排顾问；PP_CAP 无可雇顾问且无可升级法案时豁免 ack_streak_exceeded 死锁
  #3  overview 与 build_turn_brief 总师数/未编师快照原子同步，消除 read_scope 滞后撕裂
  #4  mapdata.live_province_map 全量迁移（armyops_win / battleplan / combat.neighbours_of / tactics 止损撤退）
  #5  孤立口袋矛头优先清剿、front_topology 孤立口袋停滞告警、move_divisions 停攻传参防呆与原生 AI 计划线二次送死预警
  #6  冷启动 _tech_by_name 未热时 tech_cost_days 回落静态 techdata，彻底消除科研进度 ?%
"""
import os
import struct
import sys
import types
import unittest
from unittest import mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CALLING = os.path.join(ROOT, "calling")
if CALLING not in sys.path:
    sys.path.insert(0, CALLING)


class _DummyCountry:
    def __init__(self, tag="GER", pp=800.0, ws=0.75, ptr=0x100000):
        self.tag = tag
        self.ptr = ptr
        self.tag_id = 1
        self.political_power = pp
        self.war_support = ws
        self.civilian_factories = 50
        self.military_factories = 40
        self.naval_dockyards = 10
        self.experience = {"army": 50.0, "navy": 20.0, "air": 30.0}

    def summary(self):
        return {
            "tag": self.tag,
            "political_power": self.political_power,
            "war_support": self.war_support,
            "stability": 0.8,
            "manpower": 500000,
            "fuel": 100000,
            "civilian_factories": self.civilian_factories,
            "military_factories": self.military_factories,
            "naval_dockyards": self.naval_dockyards,
            "experience": dict(self.experience),
        }


class TestRetestFixes20261206(unittest.TestCase):
    # ================================================================= #1 CB_AVAILABLE 过滤傀儡国与同阵营
    def test_1_cb_available_and_turnloop_filter_subjects_and_allies(self):
        import diplomacy as DIP
        from autopilot.reddots import engine as RD
        from autopilot.turnloop import loop as TL

        class _FakeG:
            def __init__(self):
                self.p = types.SimpleNamespace(pid=99101)
                self._c_obj = _DummyCountry("GER", pp=100.0)

            def player_tag(self):
                return "GER"

            def player(self):
                return self._c_obj

            def _c(self, tag=None):
                return self._c_obj

            def country(self, tag=None):
                return self._c_obj

            def date(self):
                return {"text": "1941.10.28.09", "raw": 1941 * 365 * 24 + 300 * 24}

            def current_focus(self, tag=None):
                return {"key": "GER_panzer_troops_school"}

            def research_slots(self, tag=None):
                return [{"slot": 0, "slot_busy": True, "researching": "armor_tech_3"}]

            def construction_queue(self, tag=None):
                return [{"building": "arms_factory", "factories": 15}]

            def production_lines(self, tag=None):
                return [{"class": "CMilitaryProductionLine", "factories": 40}]

            def unassigned_divisions(self, tag=None):
                return []

            def decisions(self, tag=None, which="visible", rich=True):
                return []

            def politics(self, tag=None):
                return {"political_power": 100.0, "active_ideas": []}

        g = _FakeG()
        fake_rel = {
            "tag": "GER",
            "subjects": ["DEN"],
            "overlord": None,
            "faction": {"name": "Axis", "leader": "GER", "members": ["GER", "ITA", "HUN"]},
        }
        wgs = [
            {"target_tag": "DEN", "wargoal": "take_state_focus", "valid": True, "target_exists": True, "ptr": "0x1"},
            {"target_tag": "ITA", "wargoal": "annex_everything", "valid": True, "target_exists": True, "ptr": "0x2"},
        ]

        with mock.patch.object(DIP, "country_relations", return_value=fake_rel), \
             mock.patch.object(DIP, "country_wargoals_fast", return_value=(wgs, True)), \
             mock.patch.object(DIP, "justifying_fast", return_value=[]):
            non_decl = DIP.non_declarable_friendly_tags(g, "GER")
            self.assertEqual(non_decl, {"GER", "DEN", "ITA", "HUN"})

            RD._STATES.clear()
            ev = RD.evaluate(g, fast=True)
            codes = [x["code"] for x in (ev.get("blocking") or [])]
            self.assertNotIn("CB_AVAILABLE", codes)

            snap = TL.snapshot(g, signals=("wargoal",))
            self.assertEqual(snap.get("wargoals"), frozenset())

            # 若同时存在真实可宣战第三方目标 SWE，必须仅保留 SWE 并触发 CB_AVAILABLE
            wgs_with_swe = wgs + [
                {"target_tag": "SWE", "wargoal": "take_state_focus", "valid": True, "target_exists": True, "ptr": "0x3"}
            ]
            with mock.patch.object(DIP, "country_wargoals_fast", return_value=(wgs_with_swe, True)):
                RD._STATES.clear()
                ev2 = RD.evaluate(g, fast=True)
                cb_item = next((x for x in (ev2.get("blocking") or []) if x["code"] == "CB_AVAILABLE"), None)
                self.assertIsNotNone(cb_item)
                targets = [x["target"] for x in cb_item["detail"]["wargoals"]]
                self.assertEqual(targets, ["SWE"])

                snap2 = TL.snapshot(g, signals=("wargoal",))
                self.assertEqual(snap2.get("wargoals"), frozenset({("SWE", "take_state_focus")}))

    # ================================================================= #2a legality NOR/IF/ELSE/互斥 + multi-instance
    def test_2a_legality_nor_if_else_mutex_and_idea_catalog_filtering(self):
        import advisors as ADV
        import legality as LEG
        from domains.politics import PoliticsMixin

        st = {
            "tag": "GER",
            "government": "fascism",
            "focuses": {"GER_remilitarize_the_rhineland", "GER_prioritize_economic_growth"},
            "active_ideas": {"extensive_conscription", "war_economy", "krupp"},
            "active_advisors": {"ger_reinhard_heydrich", "reinhard_heydrich", "ger_ludwig_erhard", "ludwig_erhard"},
            "active_dlcs": {"La Resistance", "Gotterdammerung"},
        }

        # 1) Paradox NOT = { A B } 必须按 NOR 语义求值（GER_walter_ulbricht）
        ulbricht_vis = """
            NOT = {
                AND = {
                    has_government = fascism
                    has_completed_focus = GER_remilitarize_the_rhineland
                }
                has_completed_focus = GER_revive_the_kaiserreich_ww
            }
        """
        unk = []
        self.assertIs(LEG._eval_tristate(ulbricht_vis, st, unk), False)

        # 2) available 中含 unknown (is_country_leader = no) 且同块 OR 确定为 False -> 必须确定为 False
        ulbricht_avail = """
            is_country_leader = no
            OR = {
                has_completed_focus = GER_start_the_proletarian_revolution
                has_government = communism
            }
        """
        unk2 = []
        self.assertIs(LEG._eval_tristate(ulbricht_avail, st, unk2), False)

        # 3) GER_theodor_heuss IF/ELSE 链 -> 必须确定为 False
        heuss_avail = """
            IF = {
                limit = { NOT = { has_dlc = "Gotterdammerung" } }
                has_completed_focus = GER_reestablish_free_elections
            }
            ELSE = {
                has_completed_focus = GER_monarchist_sentiment
            }
        """
        unk3 = []
        self.assertIs(LEG._eval_tristate(heuss_avail, st, unk3), False)

        # 4) GER_walther_funk 与已在职的 GER_ludwig_erhard 互斥 -> 确定为 False
        funk_avail = """
            has_government = fascism
            GER_hjalmar_schacht = { is_hired_as_advisor = no }
            GER_ludwig_erhard = { is_hired_as_advisor = no }
        """
        unk4 = []
        self.assertIs(LEG._eval_tristate(funk_avail, st, unk4), False)

        # 5) idea_catalog 综合校验：双 instance 的 GER_ernst_thalmann、GER_walther_funk、GER_organization_todt、当日拒签记忆
        class _PolStub(PoliticsMixin):
            def __init__(self):
                self.p = types.SimpleNamespace(pid=99201)
                self._co = _DummyCountry("GER", pp=800.0, ws=0.75)

            def _c(self, tag=None):
                return self._co

            def country(self, tag=None):
                return self._co

            def date(self):
                return {"text": "1941.10.30.08", "raw": 1941 * 365 * 24 + 303 * 24 + 8}

            def politics(self, tag=None):
                return {
                    "political_power": 800.0,
                    "ruling_ideology": "fascism",
                    "active_ideas": ["extensive_conscription", "war_economy", "krupp"],
                }

            def _idea_entries(self, tag=None, which="all"):
                return [
                    {"key": "extensive_conscription", "ptr": 1, "category": 1},
                    {"key": "service_by_requirement", "ptr": 2, "category": 1},
                    {"key": "krupp", "ptr": 3, "category": 2},
                    {"key": "GER_organization_todt", "ptr": 4, "category": 2},
                ]

            def active_character_advisors(self, tag=None):
                return {
                    "source": "memory_zero_inject",
                    "active": [
                        {"idea_token": "GER_reinhard_heydrich", "slot": "political_advisor"},
                        {"idea_token": "GER_ludwig_erhard", "slot": "political_advisor"},
                    ],
                    "slots": {
                        "political_advisor": {
                            "used": 2,
                            "max": 3,
                            "full": False,
                            "active": ["GER_reinhard_heydrich", "GER_ludwig_erhard"],
                        },
                    },
                }

            def _active_dlcs(self, tag=None):
                return {"La Resistance", "Gotterdammerung"}

            def completed_focuses(self, tag=None):
                return ["GER_remilitarize_the_rhineland", "GER_prioritize_economic_growth"]

        fake_static_ideas = {
            "extensive_conscription": {"key": "extensive_conscription", "slot": "mobilization_laws", "is_law": True, "cost": 150},
            "service_by_requirement": {"key": "service_by_requirement", "slot": "mobilization_laws", "is_law": True, "cost": 150},
            "krupp": {"key": "krupp", "slot": "industrial_concern", "is_law": False, "cost": 150},
            "GER_organization_todt": {
                "key": "GER_organization_todt",
                "slot": "industrial_concern",
                "is_law": False,
                "cost": 75,
                "visible_block": "has_completed_focus = GER_form_organization_todt NOT = { has_completed_focus = GER_autonomous_organization_todt }",
                "available_block": None,
            },
        }
        fake_advs = [
            # 旧版非 GTD instance 排在前面，必须被 instance_allowed_block 过滤掉
            {
                "character": "GER_ernst_thalmann",
                "slot": "political_advisor",
                "idea_token": "ernst_thalmann",
                "cost": 150,
                "traits": ["communist_revolutionary"],
                "modifiers": {},
                "army_xp_per_day": 0.0,
                "instance_allowed_block": 'NOT = { has_dlc = "Gotterdammerung" }',
                "visible_block": None,
                "available_block": None,
                "mutually_exclusive_with": [],
            },
            # GTD 正式 instance
            {
                "character": "GER_ernst_thalmann",
                "slot": "political_advisor",
                "idea_token": "ernst_thalmann",
                "cost": 150,
                "traits": ["communist_revolutionary"],
                "modifiers": {},
                "army_xp_per_day": 0.0,
                "instance_allowed_block": 'has_dlc = "Gotterdammerung"',
                "visible_block": "NOT = { OR = { has_completed_focus = GER_remilitarize_the_rhineland has_completed_focus = GER_monarchist_sentiment } }",
                "available_block": "has_country_flag = GER_thalmann_freed_from_prison_flag",
                "mutually_exclusive_with": [],
            },
            {
                "character": "GER_walther_funk",
                "slot": "political_advisor",
                "idea_token": "walther_funk",
                "cost": 150,
                "traits": ["GER_reich_minister_of_economy"],
                "modifiers": {},
                "army_xp_per_day": 0.0,
                "instance_allowed_block": None,
                "visible_block": "has_government = fascism",
                "available_block": funk_avail,
                "mutually_exclusive_with": ["GER_hjalmar_schacht", "GER_ludwig_erhard"],
            },
            {
                "character": "GER_walter_ulbricht",
                "slot": "political_advisor",
                "idea_token": "GER_walter_ulbricht",
                "cost": 150,
                "traits": ["GER_inflexible_communist_organizer"],
                "modifiers": {},
                "army_xp_per_day": 0.0,
                "instance_allowed_block": None,
                "visible_block": ulbricht_vis,
                "available_block": ulbricht_avail,
                "mutually_exclusive_with": [],
            },
        ]

        pol_g = _PolStub()
        # 模拟当日引擎已拒绝 service_by_requirement
        pol_g._record_engine_rejected_idea("service_by_requirement", tag="GER")

        with mock.patch.object(ADV, "load_ideas_catalog", return_value=fake_static_ideas), \
             mock.patch.object(ADV, "load_advisors", return_value=fake_advs), \
             mock.patch.object(LEG, "ruling_ideology", return_value="fascism"), \
             mock.patch("combat.at_war", return_value=True):
            cat = pol_g.idea_catalog("GER", limit=120)

        by_key = {r["key"]: r for r in cat["items"]}
        self.assertFalse(by_key["GER_ernst_thalmann"]["available"])
        self.assertFalse(by_key["GER_walther_funk"]["available"])
        self.assertIn("GER_ludwig_erhard", by_key["GER_walther_funk"]["mutually_exclusive_with"])
        self.assertFalse(by_key["GER_walter_ulbricht"]["available"])
        self.assertFalse(by_key["GER_organization_todt"]["available"])
        self.assertEqual(by_key["GER_organization_todt"].get("slot_occupied_by"), ["krupp"])
        self.assertFalse(by_key["service_by_requirement"]["available"])
        self.assertTrue(by_key["service_by_requirement"].get("engine_rejected_today"))

    # ================================================================= #2b advisors limit & PP_CAP 无死锁
    def test_2b_advisors_limit_and_pp_cap_no_clear_spend_exemption(self):
        from autopilot.reddots import engine as RD
        from mcp_server.compact import runner as TE

        class _CatG:
            def __init__(self, has_actionable=False):
                self.p = types.SimpleNamespace(pid=99202)
                self._co = _DummyCountry("GER", pp=850.0, ws=0.75)
                self._has_actionable = has_actionable
                self._LAW_RANK = {"extensive_conscription": 3, "limited_conscription": 2, "service_by_requirement": 4}
                self.last_call = None

            def player_tag(self):
                return "GER"

            def player(self):
                return self._co

            def _c(self, tag=None):
                return self._co

            def country(self, tag=None):
                return self._co

            def date(self):
                return {"text": "1941.10.30.08", "raw": 1941 * 365 * 24 + 303 * 24 + 8}

            def current_focus(self, tag=None):
                return {"key": "GER_panzer_troops_school"}

            def research_slots(self, tag=None):
                return [{"slot": 0, "slot_busy": True, "researching": "armor_tech_3"}]

            def construction_queue(self, tag=None):
                return [{"building": "arms_factory", "factories": 15}]

            def production_lines(self, tag=None):
                return [{"class": "CMilitaryProductionLine", "factories": 40}]

            def unassigned_divisions(self, tag=None):
                return []

            def decisions(self, tag=None, which="visible", rich=True):
                return []

            def idea_catalog(self, tag=None, slot=None, filter_text="", include_advisors=True,
                             limit=120, advisors_first=False):
                self.last_call = {"limit": limit, "advisors_first": advisors_first}
                items = [
                    {"key": "extensive_conscription", "kind": "law", "slot": "mobilization_laws", "active": True, "available": True},
                    {"key": "limited_conscription", "kind": "law", "slot": "mobilization_laws", "active": False, "available": True},
                    {"key": "GER_heydrich", "kind": "advisor", "slot": "political_advisor", "active": True, "available": True, "slot_full": False},
                    {"key": "GER_funk", "kind": "advisor", "slot": "political_advisor", "active": False, "available": self._has_actionable, "slot_full": False},
                ]
                return {
                    "tag": "GER",
                    "total": len(items),
                    "returned": min(len(items), limit),
                    "limit": limit,
                    "truncated": len(items) > limit,
                    "advisor_slots": {"political_advisor": {"used": 2, "max": 3, "full": False}},
                    "items": items[:limit],
                }

        # 1) hoi4_inspect(topic='advisors', limit=200) 必须透传 limit=200 且开启 advisors_first=True
        g_none = _CatG(has_actionable=False)
        TE.inspect_topics(g_none, [{"topic": "advisors", "limit": 200}], tag="GER")
        self.assertEqual(g_none.last_call, {"limit": 200, "advisors_first": True})

        # 2) 无合法可雇顾问且无可升级法案 -> PP_CAP 标注 no_clear_spend=True，连续 9 次后普通 ack 仍放行不死锁
        RD._STATES.clear()
        ev = RD.evaluate(g_none, fast=True)
        pp_it = next(x for x in ev["blocking"] if x["code"] == "PP_CAP")
        self.assertTrue(pp_it["detail"].get("no_clear_spend"))
        st = RD._get_state(g_none)
        st["ack_streaks"]["PP_CAP"] = 9
        r_ok = RD.ack(g_none, "PP_CAP", "内阁满员且无合法可升级法案，暂存PP待决议", snooze_days=30, force=False, persist=False)
        self.assertTrue(r_ok["ok"], r_ok)
        self.assertEqual(r_ok["acked"]["snooze_days"], 30)

        # 3) 严格模式下若存在明确可雇顾问，则仍执行 ack_streak_exceeded 防糊弄硬拦
        g_some = _CatG(has_actionable=True)
        RD._STATES.clear()
        ev2 = RD.evaluate(g_some, fast=True)
        pp_it2 = next(x for x in ev2["blocking"] if x["code"] == "PP_CAP")
        self.assertFalse(pp_it2["detail"].get("no_clear_spend"))
        st2 = RD._get_state(g_some)
        st2["ack_streaks"]["PP_CAP"] = 3
        with mock.patch.dict(RD.CONFIG, {"strict_anti_gaming": True}):
            r_blk = RD.ack(g_some, "PP_CAP", "继续推迟雇佣顾问", snooze_days=30, force=False, persist=False)
        self.assertFalse(r_blk["ok"])
        self.assertEqual(r_blk.get("blocked_by"), "ack_streak_exceeded")

    # ================================================================= #3 简报总师/未编师快照原子同步
    def test_3_turn_brief_reconciles_late_deployed_divisions_inside_read_scope(self):
        from autopilot.reddots import engine as RD
        from mcp_server.compact import runner as TE

        # 模拟停表瞬间：overview 初次读到 207 师 / 0 未编师；随后在 reddots 阶段 CO_ARMIES 变为 220 师 / 13 未编师
        class _FakeProc:
            def __init__(self):
                self.pid = 99301
                self.base = 0x7FF600000000
                self.div_count = 207

            def u64(self, addr):
                return 0x200000

            def i32(self, addr):
                return self.div_count

        class _SyncG:
            def __init__(self):
                self.p = _FakeProc()
                self._co = _DummyCountry("GER", pp=120.0)
                self._unassigned_calls = 0

            def player_tag(self):
                return "GER"

            def player(self):
                return self._co

            def _c(self, tag=None):
                return self._co

            def country(self, tag=None):
                return self._co

            def date(self):
                return {"text": "1941.10.28.09", "raw": 1941 * 365 * 24 + 301 * 24 + 9}

            def overview(self, tag=None):
                # 首次 overview 返回旧的 207 / 0，随后模拟引擎在毫秒后把 13 个新师写入内存
                self.p.div_count = 220
                rs = getattr(self, "_read_scope", None)
                if isinstance(rs, dict):
                    rs[("unassigned_divisions", "GER")] = []  # 污染旧 read_scope 缓存
                return {
                    "date": "1941.10.28.09",
                    "alerts": [],
                    "factories": {"civ_total": 50, "mil_total": 40, "mil_free": 0, "dock_total": 10, "construction_queue_len": 1},
                    "army_summary": {"total_divisions": 207, "unassigned_divisions": 0},
                    "candidates": {"available_decisions": []},
                    "country": self._co.summary(),
                    "focus": {"current": "GER_panzer_troops_school", "name": "装甲学校"},
                    "research": [{"slot": 0, "slot_busy": True, "researching": "armor_tech_3", "percent": 50.0}],
                    "politics": {"active_ideas": []},
                    "production": [{"class": "CMilitaryProductionLine", "factories": 40}],
                    "construction": [{"building": "arms_factory", "factories": 15}],
                    "states": 60,
                }

            def unassigned_divisions(self, tag=None):
                rs = getattr(self, "_read_scope", None)
                if isinstance(rs, dict) and ("unassigned_divisions", "GER") in rs:
                    return rs[("unassigned_divisions", "GER")]
                self._unassigned_calls += 1
                res = list(range(1, 14))  # 13 个新部署未编师
                if isinstance(rs, dict):
                    rs[("unassigned_divisions", "GER")] = res
                return res

            def current_focus(self, tag=None):
                return {"key": "GER_panzer_troops_school"}

            def research_slots(self, tag=None):
                return [{"slot": 0, "slot_busy": True, "researching": "armor_tech_3", "percent": 50.0}]

            def construction_queue(self, tag=None):
                return [{"building": "arms_factory", "factories": 15}]

            def production_lines(self, tag=None):
                return [{"class": "CMilitaryProductionLine", "factories": 40}]

            def decisions(self, tag=None, which="visible", rich=True):
                return []

        g = _SyncG()
        RD._STATES.clear()
        with mock.patch("combat.enemy_tags", return_value=[]), \
             mock.patch("diplomacy.country_wargoals_fast", return_value=([], True)), \
             mock.patch("diplomacy.justifying_fast", return_value=[]), \
             mock.patch("events_win.open_events", return_value={"events": []}):
            res = TE.build_turn_brief(g, tag="GER", include_data=True)

        self.assertEqual(res["brief"]["army"]["total_divisions"], 220)
        self.assertEqual(res["brief"]["army"]["unassigned_divisions"], 13)
        self.assertIn("总师=220 | 未编师=13", res["markdown"])
        blocking_codes = [x["code"] for x in (res["brief"]["red_dots"].get("blocking") or [])]
        self.assertIn("UNASSIGNED_DIVS", blocking_codes)

    # ================================================================= #4 逐省控制图迁移
    def test_4_live_province_map_migrated_for_combat_and_target_line(self):
        import armyops_win as AW
        import combat as CB
        import mapdata as MD

        # 州级 owner_map 将孤立红省 6600/741 错报为 GER；逐省 controller_map 正确返回 SOV
        stale_owner = {100: "GER", 6600: "GER", 741: "GER"}
        live_ctrl = {100: "GER", 6600: "SOV", 741: "SOV"}
        adj = {100: {6600, 741}, 6600: {100, 741}, 741: {100, 6600}}
        ptype = {100: "land", 6600: "land", 741: "land"}

        g = types.SimpleNamespace(player=lambda: _DummyCountry("GER"))
        with mock.patch.object(MD, "province_controller_map", return_value=live_ctrl), \
             mock.patch.object(MD, "province_owner_map", return_value=(stale_owner, {})), \
             mock.patch.object(MD, "build_adjacency", return_value=adj), \
             mock.patch.object(MD, "load_definitions", return_value=({}, ptype)):
            self.assertEqual(MD.live_province_map(g), live_ctrl)
            self.assertEqual(CB.neighbours_of(g, 100, {"SOV"}), [741, 6600])
            self.assertEqual(AW.target_line(g, "SOV", depth="full", own_tag="GER"), [741, 6600])

        # 当 controller_map 为空时必须平滑回落 owner_map
        with mock.patch.object(MD, "province_controller_map", return_value={}), \
             mock.patch.object(MD, "province_owner_map", return_value=(stale_owner, {})):
            self.assertEqual(MD.live_province_map(g), stale_owner)

    # ================================================================= #5 孤立口袋清剿 + 停攻防呆 + AI线预警
    def test_5a_spearhead_prioritizes_adjacent_pocket_and_topology_flags_stalled_pocket(self):
        import front_topology as FT
        from micro import tactics as TC

        # 构造 1 个孤立口袋省 741（被我方 100/101 包围）与 1 个远端主战区（900..907）
        adj = {
            100: {741, 101},
            101: {741, 100},
            741: {100, 101},
            200: {900},
            900: {200, 901}, 901: {900, 902}, 902: {901, 903},
            903: {902, 904}, 904: {903, 905}, 905: {904, 906}, 906: {905},
        }
        ptype = {k: "land" for k in adj}
        owners = {100: "GER", 101: "GER", 200: "GER", 741: "SOV"}
        for ep in range(900, 907):
            owners[ep] = "SOV"
        st = {
            "target_tag": "SOV",
            "owners": owners,
            "own_tags": {"GER"},
            "adj": adj,
            "ptype": ptype,
            "terrain": {k: "plains" for k in adj},
            "enemy_provs": {741, 900, 901, 902, 903, 904, 905, 906},
            "border": {100, 101, 200},
            "ours_by": {},
            "theirs_by": {
                741: [{"ptr": 0xE1, "org_pct": 0.25, "str": 0.6}],
                900: [{"ptr": 0xE2, "org_pct": 0.9, "str": 1.0}],
            },
            "spearhead_rows": [
                {"ptr": 0xD1, "prov": 100, "moving": False, "org_pct": 0.95, "str_pct": 0.98, "str": 1.0, "oos": 0, "army_key": "army_7", "army_ptr": 0xA7},
                {"ptr": 0xD2, "prov": 101, "moving": False, "org_pct": 0.95, "str_pct": 0.98, "str": 1.0, "oos": 0, "army_key": "army_7", "army_ptr": 0xA7},
            ],
        }
        fake_tasks = [{"key": "army_7", "ptr": "0xa7", "mode": "encircle", "max_tiles": 2, "target_provinces": []}]
        g = types.SimpleNamespace(p=None)

        with mock.patch("divreserve.get_spearhead_tasks", return_value=fake_tasks), \
             mock.patch("doctrine.Theatre", side_effect=RuntimeError("offline")):
            res = TC.spearhead_tactical_step(g, st, tag="GER", dry_run=True)

        self.assertTrue(res["ok"])
        self.assertGreaterEqual(res["orders"], 1)
        t0 = res["tasks"][0]
        self.assertEqual(t0["target_tiles"][0], 741)
        self.assertTrue(t0["summary"][0].get("pocket_cleanup"))

        # 验证 front_topology.format_brief_section 渲染孤立口袋停滞提示
        brief_lines = FT.format_brief_section({
            "theatres": [{
                "theatre_id": "SOV#2",
                "region_hint": ["Odessa"],
                "front_provinces": 4,
                "our_divs": 12,
                "enemy_divs_visible": 6,
                "force_ratio": 2.0,
                "bubbles": {"green": 0, "yellow": 0, "red": 0},
                "active_combats": 0,
                "progress_7d": {},
                "is_isolated_pocket": True,
                "pocket_stalled": True,
                "pocket_provinces": [741, 9698],
            }]
        })
        joined = "\n".join(brief_lines)
        self.assertIn("孤立口袋待清剿", joined)
        self.assertIn("741", joined)

    def test_5b_move_divisions_cancel_attack_autofixes_enemy_target_and_warns_ai_plan(self):
        from micro import pathing as PA
        import unitorders as UO

        d_ptr = 0x1890A988340
        og_ptr = 0x20000010

        class _P:
            pid = 99501

            def u64(self, addr):
                return og_ptr

            def write(self, addr, data):
                pass

        class _G:
            def __init__(self):
                self.p = _P()
                self._inj = True
                self.cmd = types.SimpleNamespace(post=lambda c: 1)

            def player(self):
                return _DummyCountry("GER")

            def player_tag(self):
                return "GER"

            def order_groups(self, tag=None):
                return {
                    "groups": [{
                        "ptr": hex(og_ptr),
                        "name": "第9集团军",
                        "divisions": 24,
                        "executing": True,
                    }]
                }

        g = _G()
        built_targets = []

        def _fake_build_move(g_, d_, dst_, flags_, path=None):
            built_targets.append((d_, dst_, list(flags_)))
            return 0x5555, None

        # 师 d_ptr 站在 9554，正在强攻敌省 6556；调用方误传 province=6556 + cancel_attack=True
        with mock.patch.object(PA, "_alloc_errbuf", return_value=0x1000), \
             mock.patch.object(PA, "_reset_errbuf"), \
             mock.patch.object(UO, "province_of", return_value=9554), \
             mock.patch.object(UO, "movement", return_value=[6556]), \
             mock.patch.object(UO, "build_move", side_effect=_fake_build_move):
            res = PA.move_divisions(
                g, divisions=[d_ptr], province=6556,
                cancel_attack=True, wait=0.0, post=True, force=True,
            )

        self.assertTrue(res["ok"])
        # 必须自动纠正为原地省 9554 停攻，绝不把 6556 当移动目的地发出！
        self.assertEqual(built_targets[0][1], 9554)
        row0 = res["divisions"][0]
        self.assertTrue(row0.get("halted"))
        self.assertEqual(row0.get("cancelled_target"), 6556)
        self.assertEqual(row0.get("target"), 9554)
        # 所属集团军 executing=True，必须触发原生 AI 计划线二次送死预警
        self.assertIn("ai_battleplan_warning", res)
        self.assertEqual(res["executing_armies"][0]["name"], "第9集团军")

        # 省略 province 传 mode='halt' 也必须能成功原地停攻
        built_targets.clear()
        with mock.patch.object(PA, "_alloc_errbuf", return_value=0x1000), \
             mock.patch.object(PA, "_reset_errbuf"), \
             mock.patch.object(UO, "province_of", return_value=9554), \
             mock.patch.object(UO, "movement", return_value=[6556]), \
             mock.patch.object(UO, "build_move", side_effect=_fake_build_move):
            res2 = PA.move_divisions(
                g, divisions=[d_ptr], province=None,
                mode="halt", wait=0.0, post=True, force=True,
            )
        self.assertTrue(res2["ok"])
        self.assertEqual(built_targets[0][1], 9554)

    # ================================================================= #6 冷启动科研进度不报 ?%
    def test_6_cold_start_research_cost_falls_back_to_static_techdata(self):
        from domains.research import ResearchMixin
        import techdata as TD

        class _ColdResG(ResearchMixin):
            def __init__(self):
                self.p = types.SimpleNamespace(
                    pid=99601,
                    u64=lambda a: 0,
                    i32=lambda a: 0,
                    i64=lambda a: 0,
                )
                self._tech_by_name = None  # 冷启动：RTTI 模板扫描尚未就绪
                self._tech_by_id = {42: "assembly_line_production"}

            def _load_tech_db(self, wait_s=0.0):
                # 模拟后台扫描尚未完成，_tech_by_name 保持 None
                return

        g = _ColdResG()
        # 静态 techdefs.json 中已有 assembly_line_production 的研究成本，必须 0 延迟算清天数
        cost = g.tech_cost_days("assembly_line_production")
        self.assertIsNotNone(cost)
        self.assertGreater(cost, 50.0)

        # 同时验证自定义 techdata.load() 下的精确乘法（research_cost=1.5 * BASE_TECH_COST=110 -> 165.0）
        with mock.patch.object(TD, "load", return_value={"custom_tech": {"research_cost": 1.5}}):
            self.assertEqual(g.tech_cost_days("custom_tech"), round(1.5 * TD.BASE_TECH_COST, 1))

    # ================================================================= #7 P0 冷启动 TE_TEMPLATE 导入与直读
    def test_7_cold_start_tech_cost_days_with_live_tech_obj_uses_te_template(self):
        from domains.research import ResearchMixin
        from domains import _shared as SH

        tech_obj = 0x500000
        tmpl_ptr = 0x600000

        class _ColdProc:
            pid = 99701

            def u64(self, addr):
                if SH.TE_TEMPLATE is not None and addr == tech_obj + SH.TE_TEMPLATE:
                    return tmpl_ptr
                return 0

            def i32(self, addr):
                if addr == tmpl_ptr + SH.TT_RESEARCH_COST:
                    return 150000  # 1.5 * 110 = 165.0 天
                return 0

        class _ColdResObjG(ResearchMixin):
            def __init__(self):
                self.p = _ColdProc()
                self._tech_by_name = None
                self._tech_by_id = {}

            def _load_tech_db(self, wait_s=0.0):
                return

        g = _ColdResObjG()
        # 必须不抛 NameError: name 'TE_TEMPLATE' is not defined，且在 TE_TEMPLATE 存在时直读 165.0
        cost = g.tech_cost_days(None, tech_obj=tech_obj)
        if SH.TE_TEMPLATE is not None:
            self.assertEqual(cost, 165.0)

    # ================================================================= #8 P1 跨日拒签、同槽满与 PP_CAP 免死锁
    def test_8_session_rejection_slot_full_and_pp_cap_heavy_conscription(self):
        import advisors as ADV
        import legality as LEG
        from autopilot.reddots import engine as RD
        from domains.politics import PoliticsMixin

        class _SessPolG(PoliticsMixin):
            def __init__(self):
                self.p = types.SimpleNamespace(pid=99801)
                self._co = _DummyCountry("GER", pp=900.0, ws=0.75)
                self._co.manpower = 800000
                self.day = 100

            def player_tag(self):
                return "GER"

            def player(self):
                return self._co

            def _c(self, tag=None):
                return self._co

            def country(self, tag=None):
                return self._co

            def date(self):
                return {"text": "1941.11.19.01", "raw": self.day * 24 + 1}

            def politics(self, tag=None):
                return {
                    "political_power": 900.0,
                    "ruling_ideology": "fascism",
                    "active_ideas": ["extensive_conscription", "war_economy"],
                }

            def _idea_entries(self, tag=None, which="all"):
                return [
                    {"key": "extensive_conscription", "ptr": 1, "category": 1},
                    {"key": "service_by_requirement", "ptr": 2, "category": 1},
                    {"key": "war_economy", "ptr": 3, "category": 2},
                ]

            def active_character_advisors(self, tag=None):
                return {
                    "source": "memory_zero_inject",
                    "active": [
                        {"idea_token": "GER_reinhard_heydrich", "slot": "political_advisor"},
                        {"idea_token": "GER_ludwig_erhard", "slot": "political_advisor"},
                    ],
                    "slots": {
                        "political_advisor": {
                            "used": 2,
                            "max": 3,
                            "full": False,
                            "active": ["GER_reinhard_heydrich", "GER_ludwig_erhard"],
                        },
                    },
                }

            def completed_focuses(self, tag=None):
                return []

            def current_focus(self, tag=None):
                return {"key": "GER_panzer_troops_school"}

            def research_slots(self, tag=None):
                return [{"slot": 0, "slot_busy": True, "researching": "armor_tech_3"}]

            def construction_queue(self, tag=None):
                return [{"building": "arms_factory", "factories": 15}]

            def production_lines(self, tag=None):
                return [{"class": "CMilitaryProductionLine", "factories": 40}]

            def unassigned_divisions(self, tag=None):
                return []

            def decisions(self, tag=None, which="visible", rich=True):
                return []

        g = _SessPolG()
        fake_ideas = {
            "extensive_conscription": {"key": "extensive_conscription", "slot": "mobilization_laws", "is_law": True, "cost": 150},
            "service_by_requirement": {"key": "service_by_requirement", "slot": "mobilization_laws", "is_law": True, "cost": 150},
            "war_economy": {"key": "war_economy", "slot": "economy", "is_law": True, "cost": 150},
        }
        fake_advs = [
            {
                "character": "GER_franz_seldte", "slot": "political_advisor", "idea_token": "GER_franz_seldte",
                "cost": 150, "traits": [], "modifiers": {}, "army_xp_per_day": 0.0,
                "visible_block": "has_government = fascism", "available_block": "has_government = fascism",
                "instance_allowed_block": None, "mutually_exclusive_with": [],
            },
            {
                "character": "GER_hanns_kerrl", "slot": "political_advisor", "idea_token": "GER_hanns_kerrl",
                "cost": 150, "traits": [], "modifiers": {}, "army_xp_per_day": 0.0,
                "visible_block": "has_government = fascism", "available_block": "has_government = fascism",
                "instance_allowed_block": None, "mutually_exclusive_with": [],
            },
            {
                "character": "GER_hjalmar_schacht", "slot": "political_advisor", "idea_token": "hjalmar_schacht",
                "cost": 150, "traits": [], "modifiers": {}, "army_xp_per_day": 0.0,
                "visible_block": "has_dynamic_modifier = { modifier = GER_mefo_bills_modifier }",
                "available_block": None,
                "instance_allowed_block": None, "mutually_exclusive_with": [],
            },
        ]

        # 1) 记录第 100 天引擎拒绝 service_by_requirement 与 political_advisor 实质满槽
        g._record_engine_rejected_idea("service_by_requirement", tag="GER", ws=0.75)
        g._record_engine_slot_full(
            "political_advisor", tag="GER",
            active_fp=["GER_reinhard_heydrich", "GER_ludwig_erhard"],
        )

        # 推进到第 105 天（跨日、30 天内、战支未升），拒签与满槽标记仍有效
        g.day = 105
        with mock.patch.object(ADV, "load_ideas_catalog", return_value=fake_ideas), \
             mock.patch.object(ADV, "load_advisors", return_value=fake_advs), \
             mock.patch.object(LEG, "ruling_ideology", return_value="fascism"), \
             mock.patch("combat.at_war", return_value=True):
            cat = g.idea_catalog("GER", limit=120)
            by_k = {r["key"]: r for r in cat["items"]}
            self.assertFalse(by_k["service_by_requirement"]["available"])
            self.assertFalse(by_k["GER_franz_seldte"]["available"])
            self.assertFalse(by_k["GER_hanns_kerrl"]["available"])
            self.assertTrue(by_k["GER_hanns_kerrl"]["slot_full"])

            # 此时 PP_CAP 必须准确判出 no_clear_spend=True（不被未核验顾问或已拒法案卡死）
            RD._STATES.clear()
            ev = RD.evaluate(g, fast=True)
            pp_it = next(x for x in ev["blocking"] if x["code"] == "PP_CAP")
            self.assertTrue(pp_it["detail"].get("no_clear_spend"))

            # 即使清除 service_by_requirement 拒签缓存，80 万充裕人力下也不应被高惩戒征兵法锁死 PP_CAP
            g._engine_rejected_ideas.clear()
            RD._STATES.clear()
            ev2 = RD.evaluate(g, fast=True)
            pp_it2 = next(x for x in ev2["blocking"] if x["code"] == "PP_CAP")
            self.assertTrue(pp_it2["detail"].get("no_clear_spend"))

    # ================================================================= #9 P2 turnloop 过滤已开战敌国旧 CB
    def test_9_turnloop_wargoal_snapshot_filters_active_war_enemies(self):
        import combat as CB
        import diplomacy as DIP
        from autopilot.turnloop import loop as TL

        g = types.SimpleNamespace(
            date=lambda: {"text": "1941.11.19.01", "raw": 1941 * 365 * 24 + 322 * 24 + 1},
            player_tag=lambda: "GER",
        )
        wgs = [
            {"target_tag": "FRA", "wargoal": "take_state_focus"},
            {"target_tag": "GRE", "wargoal": "take_state_focus"},
            {"target_tag": "NOR", "wargoal": "take_state_focus"},
            {"target_tag": "POL", "wargoal": "take_state_focus"},
            {"target_tag": "DEN", "wargoal": "take_state_focus"},
            {"target_tag": "SWE", "wargoal": "take_state_focus"},
        ]
        with mock.patch.object(CB, "enemy_tags", return_value=["FRA", "GRE", "NOR", "POL"]), \
             mock.patch.object(DIP, "non_declarable_friendly_tags", return_value={"GER", "DEN"}), \
             mock.patch.object(DIP, "country_wargoals_fast", return_value=(wgs, True)), \
             mock.patch.object(DIP, "justifying_fast", return_value=[]):
            snap = TL.snapshot(g, signals=("wargoal",))

        self.assertEqual(snap.get("wargoals"), frozenset({("SWE", "take_state_focus")}))

    # ================================================================= #10 P2 战区简报溢出汇总不丢失大正面战线
    def test_10_front_brief_shows_overflow_theatres_within_token_budget(self):
        import front_topology as FT
        from mcp_server.compact import runner as TE

        theatres = []
        for idx, (tid, provs, ours, theirs) in enumerate([
            ("SOV#1", 40, 120, 95),
            ("SOV#2", 6, 15, 8),
            ("FRA#1", 12, 18, 10),
            ("YUG#1", 8, 6, 4),
            ("POL#1", 28, 0, 5),
            ("CZE#1", 10, 0, 3),
        ]):
            theatres.append({
                "theatre_id": tid,
                "region_hint": ["Reg%d" % idx],
                "front_provinces": provs,
                "our_divs": ours,
                "enemy_divs_visible": theirs,
                "force_ratio": round(ours / max(1, theirs), 2),
                "bubbles": {"green": 1, "yellow": 0, "red": 0},
                "active_combats": 1 if idx == 0 else 0,
                "progress_7d": {"net": 0, "window_days": 7},
            })
        lines = FT.format_brief_section({"theatres": theatres})
        txt = "\n".join(lines)
        self.assertLessEqual(TE._estimate_tokens(txt), FT.BRIEF_FRONT_MAX_TOKENS)
        self.assertIn("POL#1", txt)
        self.assertIn("CZE#1", txt)

    # ================================================================= #11 P2 新编集团军将领姓名 SSO 读取与兜底
    def test_11_og_info_reads_sso_leader_name_and_order_groups_backfills(self):
        import armyops_win as AW
        from domains.military_land import MilitaryLandMixin

        og_ptr = 0x300000
        ldr_ptr = 0x20EA94E7A00

        class _P:
            def u64(self, addr):
                if addr == og_ptr + AW.OG_LEADER:
                    return ldr_ptr
                return 0

            def u8(self, addr):
                return 0

            def i32(self, addr):
                return 13

            def read(self, addr, sz):
                return b"\x00" * sz

            def stdstring(self, addr):
                if addr == og_ptr + AW.OG_NAME:
                    return "第11集团军"
                if addr == ldr_ptr + AW.AL_NAME:
                    return "Sepp Dietrich"
                return ""

            def cstr(self, addr):
                return None

        g = types.SimpleNamespace(p=_P())
        with mock.patch("domains._shared.item_name", side_effect=lambda p, a: "Sepp Dietrich" if a == ldr_ptr + AW.AL_NAME else None):
            info = AW.og_info(g, og_ptr)
        self.assertEqual(info["leader"], "Sepp Dietrich")
        self.assertEqual(info["leader_ptr"], hex(ldr_ptr))

        # 若 og_info 仍未读到名字，order_groups 应通过 generals() 按 leader_ptr 补齐
        class _OgG(MilitaryLandMixin):
            def __init__(self):
                self.p = _P()
                self._co = _DummyCountry("GER")

            def country(self, tag=None):
                return self._co

            def player(self):
                return self._co

            def _rs_tag_key(self, tag=None):
                return "GER"

            def generals(self, tag=None):
                return [{"key": "GER_sepp_dietrich", "name": "Sepp Dietrich", "leader_ptr": hex(ldr_ptr)}]

        og_g = _OgG()
        fake_row = {
            "ptr": hex(og_ptr), "name": "第11集团军", "is_army_group": False,
            "divisions": 13, "leader_ptr": hex(ldr_ptr), "leader": None,
            "parent_group": None, "member_armies": None, "orders": 0,
        }
        with mock.patch("armyops.orders_groups", return_value=[og_ptr]), \
             mock.patch("armyops.og_info", return_value=dict(fake_row)):
            res = og_g.order_groups("GER")
        self.assertEqual(res["groups"][0]["leader"], "Sepp Dietrich")
        self.assertEqual(res["groups"][0]["leader_key"], "GER_sepp_dietrich")

    # ================================================================= #12 P2 STATE_152 / slots_free 非负 / lar_operative_event.6
    def test_12_loc_trailing_comment_state_slots_nonnegative_and_operative_event(self):
        import events_win as EW
        import loc as LOC
        import statemeta as SM

        # 1) 带行尾注释的本地化行（STATE_152）必须正确匹配
        m_en = LOC.LINE_RE.match(' STATE_152: "Upper Austria" # was Upper Austria\n')
        m_zh = LOC.LINE_RE.match(' STATE_152: "上奥地利" #was Upper Austria\n')
        self.assertIsNotNone(m_en)
        self.assertEqual(m_en.group(1), "STATE_152")
        self.assertEqual(m_en.group(2), "Upper Austria")
        self.assertIsNotNone(m_zh)
        self.assertEqual(m_zh.group(2), "上奥地利")

        # 2) Hannover (state 59) 已建 11 座工厂超出静态 8 槽时，绝不输出负数 -3
        with mock.patch.object(SM, "_load_states", return_value={59: {"name_key": "STATE_59", "category": "large_city"}}), \
             mock.patch.object(SM, "_load_categories", return_value={"large_city": 8}), \
             mock.patch.object(SM, "_load_slot_buildings", return_value={"arms_factory", "industrial_complex"}), \
             mock.patch.object(LOC, "get", return_value="Hannover"):
            m0 = SM.state_meta(59, buildings={"arms_factory": 6, "industrial_complex": 5}, slots_bonus=None)
            self.assertEqual(m0["slots_free"], 0)
            self.assertEqual(m0["slots_extra_inferred"], 3)
            # 带 +60% 工业科技加成时 total=12, slots_free=1
            m1 = SM.state_meta(59, buildings={"arms_factory": 6, "industrial_complex": 5}, slots_bonus=0.60)
            self.assertEqual(m1["building_slots_total"], 12)
            self.assertEqual(m1["slots_free"], 1)

        # 3) lar_operative_event.6 动态占位符全部展开，无裸 [From...] / [This...]
        raw_t = "[From.GetAdjective]特工被捕！"
        raw_d = (
            "试图渗透我们的行政部门并将机密信息泄露给[This.GetHerHis]上级的[This.GetName]已被抓获。"
            "经审问，[This.GetSheHe]供述[This.GetHerselfHimself]是[From.GetAgency]"
            "在[From.From.GetAdjective]土地上活动的海外特工。"
            "关于[From.GetAdjective]在[From.From.GetNameDef]行动的所有了解。"
        )
        out_t = EW.resolve_loc_text(raw_t, lang="zh", root_tag="GER", event_id="lar_operative_event.6")
        out_d = EW.resolve_loc_text(raw_d, lang="zh", root_tag="GER", event_id="lar_operative_event.6")
        self.assertNotIn("[", out_t)
        self.assertNotIn("[", out_d)
        self.assertIn("敌方特工被捕", out_t)
        self.assertIn("德国", out_d)
        self.assertIn("该特工", out_d)
        self.assertIn("敌方情报机构", out_d)


if __name__ == "__main__":
    unittest.main()
