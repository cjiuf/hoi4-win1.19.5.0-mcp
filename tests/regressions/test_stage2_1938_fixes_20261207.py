# -*- coding: utf-8 -*-
"""1937~1938 第二阶段实测第四节全部 12 项缺陷纯离线零注入回归测试。

覆盖项：
  #1  stability_parts 直读 CO_MODIFIER_TOTALS (+0x5B8) + CO_STABILITY_PROPAGANDA (+0x14C0 Q15) + CO_STABILITY_COASTAL_PROT (+0x1600)
  #2  工厂口径三端统一：PS_CIV_TOTAL_FIXED (+0x390) / PS_MIL_TOTAL_FIXED (+0x2D0) / PS_DOCK_TOTAL_FIXED (+0x330)
      在 inspect(country) / factory_allocation / overview 三端完全一致（含贸易民工与附庸进贡）
  #3  Country.summary() 暴露 world_tension 字段
  #4  inspect(topic='templates') 透出 battalions 别名（与 line 同源）及 battalion_count
  #5  hoi4_run_plan 中 design_equipment / design_equipment_preset 默认 dry_run=False，显式 dry_run=True 回执标 [DRY_RUN]
  #6  set_production_amount 同批减厂后目标线已有灰格请求 (cur_req >= amount > cur_assigned) 短轮询等待结算不再假 [FAIL]
  #7  autopilot._tick_production ratio_hysteresis 不复活手动清零的 0 厂旧产线
  #8  reddots.ack 对 ARMY_XP_CAP / AIR_XP_CAP 预签收与近档位签收不再涨 1~2 XP 即复燃，且透明回报截断原因
  #9  autopilot._tick_pp_policy 通过 advisors.load_advisors 反查 manstein <-> GER_erich_von_manstein 识别已在职角色顾问
  #10 active_character_advisors 隔离德国核心圈三人组，常规 political_advisor 正确按 2/3 计槽不误判满槽
  #11 autopilot._tick_focus 在 on_blocked='skip' 下遇未结算待答事件（如 germany.4 / germany.50）暂缓跳主线队列
  #12 bftb_turkey.126 [FROM.GetNameDefCap] 本地化展开、纯通知多选项新闻 MUN_czech.news.1 降级不阻断、
      turn_brief 底部可用决议与 inspect(decisions) 同步过滤未运行计时任务模板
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


class TestStage2_1938Fixes20261207(unittest.TestCase):
    # ================================================================= #1/#2/#3 稳定度、三端工厂与世界紧张度
    def test_1_stability_flat_modifiers_propaganda_factory_totals_and_world_tension(self):
        import api as API
        import offsets as O
        from domains.economy import EconomyMixin
        from domains.overview import OverviewMixin
        from domains.stats_vars import StatsVarsMixin

        gs_ptr = 0x1000000
        wt_ptr = 0x1100000
        co_ptr = 0x2000000
        pol_ptr = 0x2100000
        party_ptr = 0x2200000
        prod_ptr = 0x2300000
        flat_mod_ptr = 0x2400000

        # 模拟实机活档 CO_MODIFIER_TOTALS (+0x5B8)：
        # mid 0x8D (141, stability_factor) = +0.05，mid 0x90 (144, stability_popularity_factor) = +0.10
        flat_mod_bytes = struct.pack("<i4xqi4xq", 0x8D, int(0.05 * O.FIXED), 0x90, int(0.10 * O.FIXED))

        class _MemP:
            pid = 99101

            def u64(self, addr):
                return {
                    gs_ptr + O.GS_WORLD_THREAT: wt_ptr,
                    co_ptr + O.CO_POLITICS: pol_ptr,
                    pol_ptr + O.PO_RULING_SUB: party_ptr,
                    co_ptr + O.CO_PRODUCTION_STATUS: prod_ptr,
                    co_ptr + O.CO_MODIFIER_TOTALS: flat_mod_ptr,
                }.get(addr, 0)

            def i32(self, addr):
                return {
                    co_ptr + O.CO_MODIFIER_TOTALS + 0x0C: 2,
                    prod_ptr + 0x2F0: 66,   # mil_used
                    prod_ptr + 0x308: 0,    # mil_res
                    prod_ptr + 0x350: 10,   # dock_used
                    prod_ptr + 0x368: 0,    # dock_res
                    prod_ptr + O.PS_CIV_TRADE_EXPORT: 8,  # 贸易出口获利民工 8（顶栏总厂口径扣除）
                }.get(addr, 0)

            def i64(self, addr):
                return {
                    wt_ptr + O.WT_TENSION: int(0.27 * O.FIXED),
                    co_ptr + O.CO_STABILITY_BASE: int(0.85 * O.FIXED),
                    co_ptr + O.CO_WARSUPPORT_BASE: int(0.70 * O.FIXED),
                    co_ptr + O.CO_STABILITY_PROPAGANDA: 0,
                    co_ptr + O.CO_STABILITY_COASTAL_PROT: 0,
                    party_ptr + 0x88: int(round(37.757 * O.FIXED)),  # 37.757%
                    # CProductionStatus: 91 民（80本土+3保护国+8贸易出口）- 8贸易 = 83，+ 67军 + 10坞 = 160！
                    prod_ptr + O.PS_CIV_TOTAL_FIXED: 91 * O.FIXED,
                    prod_ptr + O.PS_MIL_TOTAL_FIXED: 67 * O.FIXED,
                    prod_ptr + O.PS_DOCK_TOTAL_FIXED: 10 * O.FIXED,
                    pol_ptr + O.PO_POLITICAL_POWER: 479 * O.FIXED,
                }.get(addr, 0)

            def try_read(self, addr, n):
                if addr == flat_mod_ptr:
                    return flat_mod_bytes[:n]
                return b""

            def read(self, addr, n):
                return self.try_read(addr, n)

        class _FullG(StatsVarsMixin, EconomyMixin, OverviewMixin):
            def __init__(self):
                self.p = _MemP()
                self.gamestate = gs_ptr
                self._c_obj = API.Country(self, "GER", 1, co_ptr)

            def _c(self, tag=None):
                return self._c_obj

            def _rs_tag_key(self, tag=None):
                return "GER"

            def modifier_id(self, name):
                # 复现实机活档：真实键名为 stability_popularity_factor (144)，party_popularity_stability_factor 返回 None！
                return {"stability_factor": 0x8D, "stability_popularity_factor": 0x90, "war_support_factor": 0x8E}.get(name)

        g = _FullG()
        c = g._c("GER")
        # 1) 稳定度 = 0.85 + 0.05 + 0.37757 * (0.15 + 0.10) = 0.9943925 -> 屏幕 99%！
        parts = c.stability_parts
        self.assertAlmostEqual(parts["modifiers"], 0.05, places=5)
        self.assertAlmostEqual(parts["party_factor_mod"], 0.10, places=5)
        self.assertAlmostEqual(parts["total"], 0.9943925, places=4)

        # 2) Country.summary() / factory_allocation() / overview._factory_counts() 三端对齐 83/67/10 (=160)
        with mock.patch.object(c, "_win_building_counts", return_value=(80, 66, 10)), \
             mock.patch.object(c, "manpower", return_value={"available": 1000000}), \
             mock.patch.object(type(c), "name", new_callable=mock.PropertyMock, return_value="Germany"), \
             mock.patch.object(type(c), "is_player", new_callable=mock.PropertyMock, return_value=True), \
             mock.patch.object(type(c), "nukes", new_callable=mock.PropertyMock, return_value=0), \
             mock.patch.object(type(c), "state_count", new_callable=mock.PropertyMock, return_value=33), \
             mock.patch.object(type(c), "fuel", new_callable=mock.PropertyMock, return_value=50000.0):
            s = c.summary()
        self.assertEqual((s["civilian_factories"], s["military_factories"], s["naval_dockyards"]), (83, 67, 10))
        self.assertEqual(s["civilian_from_trade"], 8)
        self.assertEqual(s["civilian_total_with_trade"], 91)
        self.assertEqual(s["raw_buildings"], {"civilian": 80, "military": 66, "dockyards": 10})
        self.assertAlmostEqual(s["world_tension"], 0.27, places=4)

        with mock.patch.object(type(c), "civilian_factories", new_callable=mock.PropertyMock, return_value=80), \
             mock.patch.object(type(c), "military_factories", new_callable=mock.PropertyMock, return_value=66), \
             mock.patch.object(type(c), "naval_dockyards", new_callable=mock.PropertyMock, return_value=10):
            fa = g.factory_allocation("GER")
            fc = g._factory_counts("GER", s, [])
        self.assertEqual(fa["civilian_factories"], 83)
        self.assertEqual(fa["civilian_from_trade"], 8)
        self.assertEqual(fa["civilian_total_with_trade"], 91)
        self.assertEqual(fa["civilian_raw_buildings"], 80)
        self.assertEqual((fc["civ_total"], fc["mil_total"], fc["dock_total"]), (83, 67, 10))

    # ================================================================= #4/#5 inspect(templates) 与 design_equipment 默认 dry_run
    def test_2_templates_battalions_alias_and_run_plan_design_dry_run_semantics(self):
        from mcp_server.compact import runner as TE

        class _TplG:
            p = None

            def template_composition(self, tag=None, only=None):
                return [
                    {"index": 0, "name": "Panzer-Division", "line": {"medium_armor": 7, "motorized": 7}, "support": {"engineer": 1}, "ptr": "0x1000"},
                ]

        insp = TE.inspect_topics(_TplG(), [{"topic": "templates"}], tag="GER")["results"][0]["data"]
        t0 = insp["templates"][0]
        self.assertEqual(t0["battalions"], {"medium_armor": 7, "motorized": 7})
        self.assertEqual(t0["battalion_count"], 14)

        # design_equipment / design_equipment_preset 在 run_plan 默认 dry_run=False
        got_calls = []

        class _DesG:
            def design_equipment_preset(self, **kw):
                got_calls.append(("preset", kw["dry_run"]))
                return {"ok": True, "dry_run": kw["dry_run"], "status": "dry_run" if kw["dry_run"] else "verified"}

            def design_equipment(self, **kw):
                got_calls.append(("custom", kw["dry_run"]))
                return {"ok": True, "dry_run": kw["dry_run"], "status": "dry_run" if kw["dry_run"] else "verified"}

        dg = _DesG()
        r_pre = TE._dispatch_action(dg, "design_equipment_preset", {"preset": "cas_1938"}, "GER")
        r_cus = TE._dispatch_action(dg, "design_equipment", {"chassis": "small_plane_airframe_1", "name": "Bf 109 E-5", "modules": {"fixed_main_weapon_slot": "aircraft_cannon_1_2x"}}, "GER")
        r_dry = TE._dispatch_action(dg, "design_equipment_preset", {"preset": "cas_1938", "dry_run": True}, "GER")
        self.assertEqual(got_calls, [("preset", False), ("custom", False), ("preset", True)])
        self.assertTrue(TE._summarize_action_result("design_equipment_preset", {"preset": "cas_1938"}, r_pre).startswith("[OK]"))
        self.assertTrue(TE._summarize_action_result("design_equipment_preset", {"preset": "cas_1938", "dry_run": True}, r_dry).startswith("[DRY_RUN]"))
        self.assertTrue(r_cus["ok"])

    # ================================================================= #6 批量 set_production 同批灰格等待结算防假 FAIL
    def test_3_set_production_waits_for_grey_request_settlement_without_false_fail(self):
        import offsets as O
        from domains.economy import EconomyMixin

        line_ptr = 0x500000
        prod_ptr = 0x510000
        co_ptr = 0x520000
        arr_ptr = 0x530000
        state = {"assigned": 1, "req": 3, "settles": 0}

        class _ProdP:
            def u64(self, addr):
                if addr == co_ptr + O.CO_PRODUCTION_STATUS:
                    return prod_ptr
                if addr == prod_ptr + O.PS_MIL_LINES:
                    return arr_ptr
                return 0

            def i32(self, addr):
                if addr == prod_ptr + O.PS_MIL_LINES + 0x0C:
                    return 1
                if addr == line_ptr + O.ML_FACTORIES:
                    return state["assigned"]
                if addr == line_ptr + 0xE8:
                    return state["req"]
                return 0

            def read(self, addr, n):
                if addr == arr_ptr:
                    return struct.pack("<Q", line_ptr)[:n]
                return b"\x00" * n

        class _ProdG(EconomyMixin):
            def __init__(self):
                self.p = _ProdP()

            def _c(self, tag=None):
                return types.SimpleNamespace(ptr=co_ptr, tag="GER")

            def handle_of(self, ptr):
                return {"type": 56, "id": 12}

            def factory_allocation(self, tag=None):
                return {"source": "engine_production_status", "military_idle": 2, "naval_idle": 0}

            def _settle(self, sec=0.18):
                state["settles"] += 1
                if state["settles"] >= 2:
                    state["assigned"] = 3

        res = _ProdG().set_production_amount(0, 3, tag="GER", auto_reclaim=False)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["after"], 3)
        self.assertGreaterEqual(state["settles"], 2)

    # ================================================================= #7/#9/#11 autopilot 产线不复活、曼施坦因在职、事件窗口不跳国策
    def test_4_autopilot_keeps_zero_line_stopped_detects_manstein_and_holds_focus_on_pending_event(self):
        import advisors as ADV
        import autopilot as AP

        # #7: 手动把 #13 旧战机线设为 0 厂、新开 #14 新战机线 4 厂；ratio_hysteresis 绝不复活 #13！
        set_calls = []

        class _ApProdG:
            def production_lines(self, tag=None, include_obsolete=False):
                return [
                    {"index": 13, "class": "CMilitaryProductionLine", "equipment": "small_plane_airframe_1", "factories": 0},
                    {"index": 14, "class": "CMilitaryProductionLine", "equipment": "small_plane_airframe_1", "factories": 4},
                ]

            def set_production_amount(self, idx, amt, tag=None):
                set_calls.append((idx, amt))
                return {"ok": True}

        st_cfg_p = {
            "production": {
                "enabled": True,
                "strategy": {
                    "strategy": "ratio_hysteresis",
                    "params": {
                        "ratios": {"air": 1.0},
                        "min_factories": {"air": 6},
                        "hysteresis_factories": 1,
                    },
                },
                "upgrade_strategy": {"strategy": "never", "params": {}},
            }
        }
        AP._tick_production(_ApProdG(), {}, st_cfg_p, {"tag": "GER", "mil_total": 8, "dock_total": 0})
        self.assertTrue(set_calls)
        self.assertTrue(all(idx == 14 for idx, _ in set_calls), set_calls)

        # #9: active_character_advisors 返回 idea_token='manstein' 时，自动识别议程中的 GER_erich_von_manstein 已在职
        hired = []

        class _ApPpG:
            def active_character_advisors(self, tag=None):
                return {"active": [{"idea_token": "manstein", "slot": "theorist"}], "source": "memory_zero_inject"}

            def hire_advisor(self, key, tag=None, slot_override=None):
                hired.append(key)
                return {"ok": False, "error": "already hired"}

        fake_adv_rows = [{"character": "GER_erich_von_manstein", "idea_token": "manstein", "slot": "theorist"}]
        st_pp = {}
        st_cfg_pp = {
            "pp_policy": {
                "enabled": True,
                "reserve_pp": 50,
                "strategy": {"strategy": "greedy_agenda"},
                "agenda": [{"kind": "advisor", "key": "GER_erich_von_manstein", "cost": 150}],
            }
        }
        with mock.patch.object(ADV, "load_advisors", return_value=fake_adv_rows):
            AP._tick_pp_policy(_ApPpG(), st_pp, st_cfg_pp, {"tag": "GER", "political_power": 300.0, "active_ideas": [], "date_raw": 1000})
        self.assertEqual(hired, [])
        self.assertIn("GER_erich_von_manstein", st_pp["pp_agenda_done"])

        # #11: on_blocked='skip' 在存在待答事件 germany.4 时暂缓跳过 GER_demand_sudetenland，绝不乱选支线国策
        started_focuses = []

        class _ApFocG:
            def selectable_focuses(self, tag=None):
                return {
                    "selectable": [{"key": "GER_naval_rearmament"}],
                    "blocked": ["GER_demand_sudetenland: missing Anschluss state"],
                }

            def set_focus(self, key, tag=None):
                started_focuses.append(key)
                return {"ok": True}

        st_foc = {}
        st_cfg_foc = {
            "focus": {
                "enabled": True,
                "must": ["GER_demand_sudetenland"],
                "queue": ["GER_first_vienna_award"],
                "on_blocked": "skip",
                "fallback": "tier_score",
            }
        }
        ctx_foc = {
            "tag": "GER",
            "date": "1938.04.28.04",
            "current_focus": None,
            "completed_focuses": {"GER_anschluss"},
            "pending_events": [{"event_id": "germany.4"}],
        }
        AP._tick_focus(_ApFocG(), st_foc, st_cfg_foc, ctx_foc)
        self.assertEqual(started_focuses, [])
        self.assertNotIn("GER_demand_sudetenland", st_foc.get("focus_deferred") or [])

    # ================================================================= #8/#10/#12 XP 红点稳态、核心圈槽位隔离、本地化/纯新闻/决议过滤
    def test_5_xp_ack_stability_inner_circle_slot_isolation_and_loc_news_brief_decisions(self):
        import advisors as ADV
        import events_win as EW
        import offsets as O
        from autopilot.reddots import engine as RD
        from mcp_server.compact import runner as TE
        from domains.politics import PoliticsMixin

        # #8: ARMY_XP_CAP 在 278 (距下一档 280 仅 2 点) 签收后，涨到 281 不再立刻复燃
        class _XpG:
            def __init__(self, xp):
                self.xp = xp
                self.p = types.SimpleNamespace(pid=99501)
                self._h = 5000

            def player_tag(self):
                return "GER"

            def date(self):
                return {"text": "1938.06.01.01", "raw": self._h}

            def _c(self, tag=None):
                return types.SimpleNamespace(tag="GER", experience={"army": self.xp, "navy": 0.0, "air": 0.0})

        xg = _XpG(278.0)
        RD.reset_state(xg, persist=False)
        fake_raw = lambda _g, fast=False: {
            "ok": True,
            "tag": "GER",
            "date": "1938.06.01.01",
            "date_raw": _g._h,
            "at_war": False,
            "items": [{
                "code": "ARMY_XP_CAP",
                "title": "陆军经验达 %.1f" % _g.xp,
                "detail": {"service": "army", "xp": _g.xp, "tier": 280 if _g.xp >= 280 else 150},
                "suggested_actions": [],
                "severity": "block",
                "tier": 280 if _g.xp >= 280 else 150,
                "signature": "ARMY_XP_CAP:%d" % (280 if _g.xp >= 280 else 150),
            }],
        }
        with mock.patch.object(RD, "_scan_raw", side_effect=fake_raw):
            ack_r = RD.ack(xg, "ARMY_XP_CAP", "等待攒齐45点改7中坦7摩步主力装甲编制", snooze_days=30, persist=False)
            self.assertTrue(ack_r["ok"], ack_r)
            self.assertEqual(ack_r["acked"]["tier"], 280)
            xg.xp = 281.0
            xg._h += 4  # 仅过 4 小时涨了 3 点 XP
            ev2 = RD.evaluate(xg, fast=True)
            self.assertEqual([x["code"] for x in ev2["blocking"]], [])

        # #10: 德国核心圈三人组 (martin_bormann / GER_hermann_goring / todt) 与常规 political_advisor 3 槽隔离
        co_ptr = 0x600000
        cc_ptr = 0x610000
        arr_ptr = 0x620000
        advisors_mem = [
            (0x630000, "martin_bormann", "political_advisor"),
            (0x630100, "GER_hermann_goring", "political_advisor"),
            (0x630200, "todt", "political_advisor"),
            (0x630300, "hjalmar_schacht", "political_advisor"),
            (0x630400, "joachim_von_ribbentrop", "political_advisor"),
        ]
        str_map = {}
        for ptr_a, tok_s, sl_s in advisors_mem:
            str_map[ptr_a + O.ADV_TOKEN] = tok_s
            str_map[ptr_a + O.ADV_SLOT] = sl_s

        class _PolP:
            def u64(self, addr):
                if addr == co_ptr + O.CO_CHARACTERS:
                    return cc_ptr
                if addr == cc_ptr + O.CC_ACTIVE_ADVISORS:
                    return arr_ptr
                return 0

            def i32(self, addr):
                if addr == cc_ptr + O.CC_ACTIVE_ADVISORS + 0x0C:
                    return len(advisors_mem)
                return 0

            def read(self, addr, n):
                if addr == arr_ptr:
                    return struct.pack("<%dQ" % len(advisors_mem), *[x[0] for x in advisors_mem])[:n]
                return b"\x00" * n

        class _PolG(PoliticsMixin):
            def __init__(self):
                self.p = _PolP()

            def _c(self, tag=None):
                return types.SimpleNamespace(ptr=co_ptr, tag="GER")

        with mock.patch("domains.politics.item_name", side_effect=lambda _p, a: str_map.get(a, "")), \
             mock.patch.object(ADV, "load_advisors", return_value=[]):
            ca_res = _PolG().active_character_advisors("GER")
        pa_slot = ca_res["slots"]["political_advisor"]
        self.assertEqual(pa_slot["used"], 2)
        self.assertFalse(pa_slot["full"])
        self.assertTrue(pa_slot["inner_circle_isolated"])
        self.assertEqual(len(pa_slot["inner_circle_active"]), 3)

        # #12a: bftb_turkey.126 [FROM.GetNameDefCap] -> 土耳其
        out_tur = EW.resolve_loc_text("[FROM.GetNameDefCap]呈递投资项目", lang="zh", root_tag="GER", event_id="bftb_turkey.126")
        self.assertNotIn("[", out_tur)
        self.assertIn("土耳其", out_tur)

        # #12b: 纯通知多选项新闻事件 MUN_czech.news.1（选项均无实质脚本效果但含未知 trigger）不进入 PENDING_EVENT
        fake_ev_g = types.SimpleNamespace(p=types.SimpleNamespace(pid=99502), player_tag=lambda: "GER", date=lambda: {"text": "1938.08.01.01", "raw": 6000})
        RD.reset_state(fake_ev_g, persist=False)
        with mock.patch.object(EW, "pending", return_value=[{"event_id": "MUN_czech.news.1", "slot": 0}]), \
             mock.patch.object(EW, "info", return_value={
                 "ok": True, "kind": "news_event", "title": "苏台德危机新闻",
                 "options": [{"name": "a", "effects": []}, {"name": "b", "effects": []}],
             }), \
             mock.patch.object(EW, "applicable_options", return_value=[
                 {"index": 0, "name": "a", "applicable": None},
                 {"index": 1, "name": "b", "applicable": None},
             ]):
            # 直接调用 _scan_raw 检验事件分类：应进入 NEWS_EVENT (advisory) 而非 PENDING_EVENT
            _co_ev = types.SimpleNamespace(tag="GER", summary=lambda: {})
            fake_ev_g.country = lambda tag=None: _co_ev
            fake_ev_g.player = lambda: _co_ev
            fake_ev_g._c = lambda tag=None: _co_ev
            fake_ev_g.current_focus = lambda tag=None: {"key": "GER_first_vienna_award"}
            fake_ev_g.research_slots = lambda tag=None: [{"slot_busy": True}]
            fake_ev_g.decisions = lambda tag=None, which="visible", rich=True: []
            fake_ev_g.factory_allocation = lambda tag=None: {"military_idle": 0, "naval_idle": 0}
            fake_ev_g.construction_queue = lambda tag=None: [{"state": 64, "levels": 1}]
            fake_ev_g.unassigned_divisions = lambda tag=None: []
            fake_ev_g.order_groups = lambda tag=None: {"groups": []}
            fake_ev_g.production_lines = lambda tag=None, include_obsolete=False: []
            fake_ev_g.equipment_stockpile = lambda tag=None: {}
            fake_ev_g.training_queue = lambda tag=None: []
            fake_ev_g.wars = lambda tag=None: []
            fake_ev_g.wargoals = lambda tag=None: []
            fake_ev_g.justifying = lambda tag=None: []
            scan = RD._scan_raw(fake_ev_g, fast=True)
            codes_by_sev = {it["code"]: it["severity"] for it in scan["items"]}
            self.assertNotIn("PENDING_EVENT", codes_by_sev)
            self.assertEqual(codes_by_sev.get("NEWS_EVENT"), "advisory")

        # #12c: overview._light_candidates 在裁剪前过滤未运行计时任务，确保 turn_brief 底端与 inspect(decisions) 一致
        from domains.overview import OverviewMixin

        class _DecBriefG(OverviewMixin):
            def decisions(self, tag=None, which="visible", rich=False):
                return []

            def research_slots(self, tag=None):
                return [{"slot_busy": True}]

        cand_ov = _DecBriefG()._light_candidates("GER", lines=[], dec_rows=[
            {"key": "GER_mefo_bills_mission", "mine": True, "days_mission_timeout": 90, "available": ""},
            {"key": "improved_worker_conditions", "mine": True, "visible": "", "available": ""},
        ])
        self.assertEqual([d["key"] for d in cand_ov["available_decisions"]], ["improved_worker_conditions"])


if __name__ == "__main__":
    unittest.main()
