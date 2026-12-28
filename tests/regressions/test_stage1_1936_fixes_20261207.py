# -*- coding: utf-8 -*-
"""1936 史实早战一阶段实测 P1 公式漂移与 P1/P2 缺陷纯离线零注入回归测试。

覆盖项：
  #1 P1 零注入 world_tension (CGameState+0x6B0 -> CWorldThreat+0x08 fixed 1e5) 与
        stability_parts 补齐 party_popularity_stability_factor（根除战支 -1%~-2% 与稳定度 -4.25% 漂移）
  #2 P1 turnloop 闸门 A 红点与 Standing Orders 抢跑竞态：命中例行红点（IDLE_DOCK/IDLE_RESEARCH/NO_FOCUS）先当帧补跑 autopilot.run_tick
  #3 P1 autopilot._tick_construction 与 housekeep_construction 按合并座数 sum(levels) 计数与扣槽防刷爆单州
  #4 P1 autopilot._tick_pp_policy 合并 active_character_advisors 跳过已在职人物顾问 + 失败冷却 + 简报标 [FAIL]
  #5 P2 idea_catalog 过滤 hidden_ideas 别国隐藏理念、特殊法案 visible/available 与 PP 费用校验
  #6 P2 动态本地化 6 项、decisions 过滤不可见危机模板、autopilot.status 字段兼容、冷启动科研候选与重设后合军推断
"""
import os
import sys
import types
import unittest
from unittest import mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CALLING = os.path.join(ROOT, "calling")
if CALLING not in sys.path:
    sys.path.insert(0, CALLING)


class TestStage1Fixes20261207(unittest.TestCase):
    # ================================================================= #1 P1 稳定度与战支公式
    def test_1_world_tension_zero_inject_and_stability_party_factor_formula(self):
        import api as API
        import offsets as O
        from domains.stats_vars import StatsVarsMixin

        gs_ptr = 0x1000000
        wt_ptr = 0x2000000
        co_ptr = 0x3000000
        pol_ptr = 0x3100000
        party_ptr = 0x3200000

        class _MemP:
            pid = 88101

            def __init__(self, tension_f, stab_base, ws_base, pop_pct):
                self.tension_f = tension_f
                self.stab_base = stab_base
                self.ws_base = ws_base
                self.pop_pct = pop_pct  # 0..100

            def u64(self, addr):
                if addr == gs_ptr + O.GS_WORLD_THREAT:
                    return wt_ptr
                if addr == co_ptr + O.CO_POLITICS:
                    return pol_ptr
                if addr == pol_ptr + O.PO_RULING_SUB:
                    return party_ptr
                return 0

            def i64(self, addr):
                if addr == wt_ptr + O.WT_TENSION:
                    return int(round(self.tension_f * O.FIXED))
                if addr == co_ptr + O.CO_STABILITY_BASE:
                    return int(round(self.stab_base * O.FIXED))
                if addr == co_ptr + O.CO_WARSUPPORT_BASE:
                    return int(round(self.ws_base * O.FIXED))
                if addr == party_ptr + 0x88:
                    return int(round(self.pop_pct * O.FIXED))
                return 0

        class _MiniG(StatsVarsMixin):
            def __init__(self, p):
                self.p = p
                self.gamestate = gs_ptr

        # 场景 A: 1936.03.13（紧张度 4%，base+mod 战支 0.50 -> 真实 0.516，应放行 war_economy！）
        p_mar = _MemP(tension_f=0.04, stab_base=0.70, ws_base=0.45, pop_pct=40.0)
        g_mar = _MiniG(p_mar)
        self.assertAlmostEqual(g_mar.world_tension(), 0.04, places=5)

        c_mar = API.Country(g_mar, "GER", 1, co_ptr)
        with mock.patch.object(
            c_mar, "_win_modifier_value",
            side_effect=lambda k: {"war_support_factor": 0.05, "stability_factor": 0.05}.get(k, 0.0),
        ):
            ws_parts = c_mar.war_support_parts()
            self.assertTrue(ws_parts["tension_known"])
            self.assertAlmostEqual(ws_parts["tension_term"], 0.016, places=5)
            self.assertAlmostEqual(ws_parts["total"], 0.516, places=5)
            self.assertGreater(c_mar.war_support(), 0.50)

        # 场景 B: 1936.07.29（紧张度 5%，元首原则后 party_pop=45%, party_popularity_stability_factor=+0.10）
        p_jul = _MemP(tension_f=0.05, stab_base=0.70, ws_base=0.45, pop_pct=45.0)
        g_jul = _MiniG(p_jul)
        c_jul = API.Country(g_jul, "GER", 1, co_ptr)
        with mock.patch.object(
            c_jul, "_win_modifier_value",
            side_effect=lambda k: {
                "war_support_factor": 0.05,
                "stability_factor": 0.05,
                "party_popularity_stability_factor": 0.10,
            }.get(k, 0.0),
        ):
            st_parts = c_jul.stability_parts
            self.assertAlmostEqual(st_parts["party_factor_mod"], 0.10, places=5)
            # 0.70 + 0.05 + 0.45 * (0.15 + 0.10) = 0.8625 -> 屏幕 86%
            self.assertAlmostEqual(st_parts["total"], 0.8625, places=5)
            # 0.45 + 0.05 + 0.05 * 0.4 = 0.52 -> 屏幕 52%
            self.assertAlmostEqual(c_jul.war_support(), 0.52, places=5)

    # ================================================================= #2 P1 红点门禁与 Standing Orders 抢跑竞态
    def test_2_turnloop_runs_autopilot_before_blocking_on_solvable_red_dot(self):
        from autopilot.reddots import engine as RD
        from autopilot.turnloop import loop as TL

        # 模拟 1936.08.08 同日刚跑完 1 次 tick，3 小时后新建船坞完工触发 IDLE_DOCK：
        # 闸门 A 必须先当帧补跑一次 autopilot.run_tick() 消解 IDLE_DOCK，绝不抢跑停表！
        state_box = {"idle_dock": 0, "ap_calls": 0, "hour": 1000}

        class _FakeG:
            p = None

            def date(self):
                return {"text": "1936.08.08.%02d" % (state_box["hour"] % 24), "raw": state_box["hour"]}

            def date_raw(self):
                return state_box["hour"]

            def player_tag(self):
                return "GER"

            def game_speed(self):
                return {"speed": 3, "ui_speed": 4}

        g = _FakeG()

        def _fake_snap(g_, signals=None):
            return {"date": "1936.08.08.01", "date_raw": state_box["hour"], "tag": "GER"}

        def _fake_rd_eval(g_, fast=True, ignore_codes=None):
            if state_box["idle_dock"] > 0:
                return {
                    "ok": True,
                    "has_blocking": True,
                    "blocking": [{"code": "IDLE_DOCK", "title": "1 座空闲船坞"}],
                    "acked": [],
                }
            return {"ok": True, "has_blocking": False, "blocking": [], "acked": []}

        class _FakeAP:
            @staticmethod
            def is_active(g_):
                return True

            @staticmethod
            def get_active_state(g_):
                return {"profile": {"name": "test"}}

            @staticmethod
            def check_kernel_floor(g_, st, prev_snap=None, cur_snap=None):
                return []

            @staticmethod
            def status(g_):
                return {"active": True, "current_phase": "p1", "days_elapsed": 1.0, "journal_tail": []}

            @staticmethod
            def run_tick(g_, prev_snap=None, cur_snap=None):
                state_box["ap_calls"] += 1
                if state_box["idle_dock"] > 0:
                    state_box["idle_dock"] = 0
                    return {"ok": True, "actions": [{"domain": "production", "action": "dockyard:#8 +1", "ok": True}], "wake_triggers": []}
                return {"ok": True, "actions": [], "wake_triggers": []}

        tick_seq = [0]

        def _fake_sleep(sec):
            tick_seq[0] += 1
            if tick_seq[0] == 1:
                state_box["hour"] += 3
                state_box["idle_dock"] = 1  # 未满 24h 时冒出 IDLE_DOCK
            else:
                state_box["hour"] += 24  # 达到 max_days=1 正常结束

        tl = TL.TurnLoop(g, poll=0.01)
        with mock.patch.object(TL, "snapshot", side_effect=_fake_snap), \
             mock.patch.object(TL.TurnLoop, "_force_pause_safe", return_value=True), \
             mock.patch.object(RD, "evaluate", side_effect=_fake_rd_eval), \
             mock.patch.object(RD, "check_unpause_gate", return_value=None), \
             mock.patch("time.sleep", side_effect=_fake_sleep), \
             mock.patch.dict(sys.modules, {"autopilot": _FakeAP}):
            res = tl.wait(max_days=1, signals=(), pause_on_wake=True, respect_red_dots=True, autopilot=True)

        # IDLE_DOCK 必须被当帧 autopilot.run_tick() 消化掉，最终按时间到期正常醒来，绝非 red_dot 抢跑停表！
        self.assertGreaterEqual(state_box["ap_calls"], 2)
        self.assertFalse(res.get("red_dot_paused"))
        self.assertNotEqual(res.get("wake_kind"), "red_dot")

    # ================================================================= #3 P1 建造队列合并座数计数
    def test_3_construction_counts_merged_levels_in_autopilot_and_housekeep(self):
        import autopilot as AP
        from housekeep import HousekeepMixin

        # 1) autopilot._tick_construction: 队列已有 州42×4 + 州51×2 = 6 座（2 行），target_queue_len=6 必须立即停止续塞！
        adds = []

        class _BuildG:
            def construction_queue(self, tag=None):
                return [
                    {"state": 42, "building": "industrial_complex", "levels": 4},
                    {"state": 51, "building": "industrial_complex", "levels": 2},
                ]

            def add_construction(self, sid, bldg, tag=None):
                adds.append((sid, bldg))
                return {"ok": True}

        st_cfg = {
            "construction": {
                "enabled": True,
                "target_queue_len": 6,
                "state_strategy": {"strategy": "highest_infra_free_slot", "params": {}},
                "rules": [{"building": "industrial_complex"}],
            }
        }
        res_ap = AP._tick_construction(_BuildG(), {}, st_cfg, {"tag": "GER", "date_raw": 1000})
        self.assertEqual(adds, [])
        self.assertEqual(res_ap["actions"], [])

        # 2) housekeep_construction: 初始 州51×1，加 1 座后合并成 州51×2 + 州42×4（共 2 行 6 座），ok 必须为 True！
        class _HkG(HousekeepMixin):
            def __init__(self):
                self.p = types.SimpleNamespace(pid=88301)
                self.queue = [{"state": 51, "building": "industrial_complex", "levels": 2}]

            def _c(self, tag=None):
                return types.SimpleNamespace(tag="GER")

            def construction_queue(self, tag=None):
                return list(self.queue)

            def _pick_building(self, tag=None, queued_synth=0):
                return "industrial_complex"

            def _state_priority(self, tag=None):
                return [51, 42]

            def state_detail(self, sid, tag=None):
                return {"slots_free": 3 if sid == 51 else 6, "buildings": {}}

            def add_construction(self, sid, bldg):
                for r in self.queue:
                    if r["state"] == sid and r["building"] == bldg:
                        r["levels"] += 1
                        return {"ok": True}
                self.queue.append({"state": sid, "building": bldg, "levels": 1})
                return {"ok": True}

        hk = _HkG()
        res_hk = hk.housekeep_construction("GER", target=6)
        self.assertTrue(res_hk["ok"], res_hk)
        self.assertEqual(res_hk["before"], 2)
        self.assertEqual(res_hk["after"], 6)
        # state 51 只有 3 空槽且队列已占 2 座 -> 最多再给 state 51 加 1 座（不超 3 槽），其余 3 座给 state 42
        st51_lv = next(r["levels"] for r in hk.queue if r["state"] == 51)
        st42_lv = next(r["levels"] for r in hk.queue if r["state"] == 42)
        self.assertEqual(st51_lv, 3)
        self.assertEqual(st42_lv, 3)

    # ================================================================= #4 P1 pp_policy 人物顾问在职检出 + 失败展示
    def test_4_pp_policy_detects_active_character_advisors_and_marks_fail_in_brief(self):
        import autopilot as AP

        hired_calls = []

        class _PpG:
            def active_character_advisors(self, tag=None):
                return {
                    "source": "memory_zero_inject",
                    "active": [
                        {"idea_token": "hjalmar_schacht", "slot": "political_advisor"},
                        {"idea_token": "ludwig_beck", "slot": "army_chief"},
                    ],
                }

            def hire_advisor(self, key, tag=None, slot_override=None):
                hired_calls.append(key)
                return {"ok": False, "error": "CAddAdvisorCommand::CanExecute rejects"}

        st = {}
        st_cfg = {
            "pp_policy": {
                "enabled": True,
                "reserve_pp": 50,
                "strategy": {"strategy": "greedy_agenda"},
                "agenda": [
                    {"kind": "advisor", "key": "GER_hjalmar_schacht", "cost": 75},
                    {"kind": "advisor", "key": "GER_ludwig_beck", "cost": 100},
                    {"kind": "advisor", "key": "GER_walther_funk", "cost": 150},
                ],
            }
        }
        ctx = {"tag": "GER", "political_power": 300.0, "active_ideas": [], "date_raw": 1000}
        r1 = AP._tick_pp_policy(_PpG(), st, st_cfg, ctx)
        # 沙赫特与贝克已在职，绝不重复调用 hire_advisor，仅尝试未在职的 funk
        self.assertEqual(hired_calls, ["GER_walther_funk"])
        self.assertIn("GER_hjalmar_schacht", st["pp_agenda_done"])
        self.assertIn("GER_ludwig_beck", st["pp_agenda_done"])
        # funk 失败后写入 30 天冷却表，下一 tick 绝不重复撞墙
        self.assertIn("GER_walther_funk", st["pp_agenda_failed"])
        hired_calls.clear()
        r2 = AP._tick_pp_policy(_PpG(), st, st_cfg, {"tag": "GER", "political_power": 300.0, "active_ideas": [], "date_raw": 1024})
        self.assertEqual(hired_calls, [])
        self.assertEqual(r2["actions"], [])

        # 简报渲染失败动作必须显式标 [FAIL]
        md_lines = AP.format_briefing_section({
            "active": True,
            "name": "test",
            "current_phase": "p1",
            "days_elapsed": 10,
            "days_until_heartbeat": 20,
            "ticks": 5,
            "journal_tail": [
                {"domain": "pp_policy", "action": "advisor:GER_walther_funk", "ok": False},
                {"domain": "focus", "action": "set:GER_four_year_plan", "ok": True},
            ],
        })
        txt = "\n".join(md_lines)
        self.assertIn("pp_policy:advisor:GER_walther_funk[FAIL]", txt)
        self.assertIn("focus:set:GER_four_year_plan", txt)

    # ================================================================= #5 P2 idea_catalog 过滤 hidden_ideas 与特殊法案
    def test_5_idea_catalog_filters_hidden_ideas_special_laws_and_low_pp(self):
        import advisors as ADV
        import legality as LEG
        from domains.politics import PoliticsMixin

        class _CatPolG(PoliticsMixin):
            def __init__(self):
                self.p = types.SimpleNamespace(pid=88501)
                self._co = types.SimpleNamespace(
                    tag="GER", tag_id=1, political_power=2.0,
                    summary=lambda: {"tag": "GER", "political_power": 2.0, "war_support": 0.35},
                )

            def _c(self, tag=None):
                return self._co

            def country(self, tag=None):
                return self._co

            def politics(self, tag=None):
                return {"political_power": 2.0, "ruling_ideology": "fascism", "active_ideas": ["limited_conscription"]}

            def _idea_entries(self, tag=None, which="all"):
                return [
                    {"key": "JAP_army_faction_tier_1", "ptr": 1, "category": 1},
                    {"key": "autarkic_economy_improved", "ptr": 2, "category": 2},
                    {"key": "special_economic_zones", "ptr": 3, "category": 2},
                    {"key": "disarmed_nation", "ptr": 4, "category": 3},
                    {"key": "limited_conscription", "ptr": 5, "category": 3},
                ]

            def active_character_advisors(self, tag=None):
                return {"active": [], "slots": {}, "source": "unavailable"}

            def completed_focuses(self, tag=None):
                return []

        fake_static = {
            "JAP_army_faction_tier_1": {"key": "JAP_army_faction_tier_1", "slot": "hidden_ideas", "is_law": False, "cost": 0},
            "autarkic_economy_improved": {
                "key": "autarkic_economy_improved", "slot": "trade_laws", "is_law": True, "cost": 150,
                "visible_block": "original_tag = GER has_completed_focus = GER_autarky_achieved",
            },
            "special_economic_zones": {
                "key": "special_economic_zones", "slot": "trade_laws", "is_law": True, "cost": 0,
                "visible_block": "original_tag = RAJ has_completed_focus = RAJ_special_economic_zones",
                "available_block": "always = no",
            },
            "disarmed_nation": {"key": "disarmed_nation", "slot": "mobilization_laws", "is_law": True, "cost": 150},
            "limited_conscription": {"key": "limited_conscription", "slot": "mobilization_laws", "is_law": True, "cost": 150},
        }

        with mock.patch.object(ADV, "load_ideas_catalog", return_value=fake_static), \
             mock.patch.object(ADV, "load_advisors", return_value=[]), \
             mock.patch.object(LEG, "ruling_ideology", return_value="fascism"), \
             mock.patch("combat.at_war", return_value=False):
            cat = _CatPolG().idea_catalog("GER", limit=120)

        by_k = {r["key"]: r for r in cat["items"]}
        self.assertNotIn("JAP_army_faction_tier_1", by_k)
        self.assertFalse(by_k["autarkic_economy_improved"]["available"])
        self.assertFalse(by_k["special_economic_zones"]["available"])
        self.assertFalse(by_k["disarmed_nation"]["available"])
        self.assertIn("150 political power", by_k["disarmed_nation"]["block_reason"])

    # ================================================================= #6 P2 杂项综合回归
    def test_6_scripted_loc_decisions_filter_autopilot_status_and_cold_research_cands(self):
        import autopilot as AP
        import events_win as EW
        import legality as LEG
        from mcp_server.compact import runner as TE

        # 1) 6 项动态本地化展开无方括号残留
        class _LocG:
            def player_tag(self):
                return "GER"

            def politics(self, tag=None):
                return {"ruling_ideology": "fascism", "active_ideas": []}

            def completed_focuses(self, tag=None):
                return []

        lg = _LocG()
        fake_sdefs = {
            "GetStrengthenKriegsmarineName": [("", "GER_strengthen_kriegsmarine_loc")],
            "GetAutobahnName": [("", "GER_autobahn_loc")],
            "GetKfdWagenNames": [("", "GER_kdf_wagen_loc")],
            "GetReichsWerkeName": [("", "GER_reichswerke_loc")],
        }
        fake_loc = {
            "GER_strengthen_kriegsmarine_loc": "海军力量",
            "GER_autobahn_loc": "帝国高速公路",
            "GER_kdf_wagen_loc": "国民轿车工厂",
            "GER_reichswerke_loc": "帝国工业集团",
            "AUS_DEF": "奥地利",
            "AUS": "奥地利",
            "AFG_DEF": "阿富汗",
            "AFG": "阿富汗",
        }
        orig_sdefs = EW._load_scripted_loc_defs()
        orig_loc = EW._load_full_loc("zh")
        sdefs_merged = {**fake_sdefs, **(orig_sdefs or {})}
        loc_merged = {**fake_loc, **(orig_loc or {})}
        with mock.patch("events_sub.loc_resolve._load_scripted_loc_defs", return_value=sdefs_merged), \
             mock.patch.object(EW, "_load_full_loc", return_value=loc_merged):
            for raw, eid in [
                ("加强[GetStrengthenKriegsmarineName]", None),
                ("建设[GetAutobahnName]", None),
                ("[GetKfdWagenNames]", None),
                ("建立[GetReichsWerkeName]", None),
                ("[FROM.GetNameDefCap]取缔德意志国家社会主义工人党", "AUS_political_events.15"),
                ("[FROM.GetName]寻求投资；[SOU.GetAdjective]/[FROM.GetNonIdeologyName]", "AFG_political_events.20"),
            ]:
                out = EW.resolve_loc_text(raw, lang="zh", g=lg, root_tag="GER", event_id=eid)
                self.assertNotIn("[", out, f"unresolved bracket in {raw!r} -> {out!r}")

        # 2) inspect(topic='decisions') 过滤不可见危机模板与未满足 visible 的 GER_plan_z
        class _DecG:
            def country(self, tag=None):
                return types.SimpleNamespace(tag="GER")

            def player(self):
                return types.SimpleNamespace(tag="GER")

            def completed_focuses(self, tag=None):
                return []

            def politics(self, tag=None):
                return {"active_ideas": ["limited_conscription"], "ruling_ideology": "fascism"}

            def decisions(self, tag=None, which="visible", rich=True):
                if which == "active":
                    return []
                return [
                    {"key": "GER_plan_z", "mine": True, "visible": "has_completed_focus = GER_plan_z", "days_mission_timeout": 1800},
                    {"key": "draft_dodging_mission", "mine": True, "visible": "OR = { has_idea = draft_dodging }", "days_mission_timeout": 90},
                    {"key": "GER_imminent_proletarian_revolution_mission", "mine": True, "visible": "tag = GER has_country_flag = GER_the_proletarian_revolution_flag", "days_mission_timeout": 120},
                    {"key": "improved_worker_conditions", "mine": True, "visible": "", "available": ""},
                ]

        with mock.patch.object(LEG, "ruling_ideology", return_value="fascism"):
            dec_res = TE.inspect_topics(_DecG(), [{"topic": "decisions"}], tag="GER")["results"][0]["data"]
        self.assertEqual([d["key"] for d in dec_res], ["improved_worker_conditions"])

        # 3) autopilot.status() 同时提供 phase 与 journal 兼容字段
        fake_st = {
            "profile": {"name": "GER_v1", "tag": "GER", "phases": [{"name": "p1"}], "kernel_floor": {"max_autopilot_days": 180, "heartbeat_days": 60}},
            "current_phase": "p1",
            "started_date_raw": 1000,
            "journal": [{"domain": "focus", "action": "set:GER_rhineland", "ok": True}],
        }
        with mock.patch.object(AP, "get_active_state", return_value=fake_st), \
             mock.patch.object(AP, "_safe_date", return_value={"raw": 1024}):
            st_out = AP.status(types.SimpleNamespace(), tag="GER")
        self.assertEqual(st_out["phase"], "p1")
        self.assertEqual(st_out["current_phase"], "p1")
        self.assertEqual(len(st_out["journal"]), 1)
        self.assertEqual(st_out["journal"], st_out["journal_tail"])

        # 4) autopilot._tick_divisions 重设后能推断未标记第 3 军角色并合并，不另建第 4 军
        merged = []
        created = []

        class _DivG:
            p = None

            def unassigned_divisions(self, tag=None):
                return [0xD10, 0xD11]

            def order_groups(self, tag=None):
                return {
                    "groups": [{
                        "ptr": "0x300000", "name": "第3集团军", "is_army_group": False,
                        "divisions": 2, "leader_ptr": "0x9000",
                    }]
                }

            def add_divisions_to_army(self, og, divisions=None, tag=None):
                merged.append((hex(og), list(divisions or ())))
                return {"ok": True}

            def create_army(self, divisions, tag=None):
                created.append(list(divisions))
                return {"ok": True}

        d_cfg = {
            "divisions": {
                "enabled": True,
                "auto_deploy": False,
                "assign_strategy": {
                    "strategy": "merge_existing_then_new",
                    "params": {
                        "max_per_army": 24,
                        "role_rules": [{"role": "infantry", "template_contains": ["Infanterie"]}],
                    },
                },
                "general_strategy": {"strategy": "none", "params": {}},
            }
        }
        st_div = {}  # 刚重设，army_roles 为空
        with mock.patch("divreserve.is_paradrop_division", return_value=(False, "")), \
             mock.patch("divreserve.is_protected_army", return_value=(False, "")), \
             mock.patch("armyops_win.divisions_of", return_value=[0xD01, 0xD02]), \
             mock.patch.object(AP, "_division_template_name", return_value="Infanterie-Division"):
            AP._tick_divisions(_DivG(), st_div, d_cfg, {"tag": "GER"})

        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0][0], "0x300000")
        self.assertEqual(created, [])

        # 5) 冷启动时 _tech_by_name 尚未就绪，available_research(wait_s=0) 走静态候选池零阻塞返回候选
        from domains.research import ResearchMixin

        class _ColdResG(ResearchMixin):
            def __init__(self):
                self.p = types.SimpleNamespace(pid=88601)
                self._tech_by_name = None
                self._tech_by_id = {1: "infantry_weapons"}

            def _load_tech_db(self, wait_s=60):
                # 模拟后台 RTTI 扫描尚未完成，wait_s=0 立即返回且 _tech_by_name 仍为 None
                return

            def date(self):
                return {"year": 1936, "text": "1936.01.01.12", "raw": 1000}

            def researched(self, tag=None):
                return ["infantry_weapons"]

            def research_slots(self, tag=None):
                return [{"slot": 1, "slot_busy": False, "researching": None}]

            def _c(self, tag=None):
                return types.SimpleNamespace(tag="GER")

            def _inactive_dlc_folders(self, defs, researched=None, tag=None):
                return set()

            def _active_dlcs(self, tag=None):
                return set()

        fake_defs = {
            "basic_machine_tools": {
                "category": "industry", "folder": "industry_folder", "year": 1936,
                "parents": [], "categories": ["industry"],
            },
            "electronic_mechanical_engineering": {
                "category": "computing", "folder": "electronics_folder", "year": 1936,
                "parents": [], "categories": ["electronics"],
            },
        }
        with mock.patch("techdata.load", return_value=fake_defs):
            cold_cands = _ColdResG().available_research("GER", wait_s=0)
        self.assertIn("basic_machine_tools", cold_cands)
        self.assertIn("electronic_mechanical_engineering", cold_cands)


if __name__ == "__main__":
    unittest.main()
