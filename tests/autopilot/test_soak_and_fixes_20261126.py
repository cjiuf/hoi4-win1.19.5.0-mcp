# -*- coding: utf-8 -*-
"""2026-11-26 长跑回归（s1–s13）、缺陷修复（a1–n4）与 RedDotGuard 离线单测。"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if not sys.path or sys.path[0] != _ROOT:
    if _ROOT in sys.path:
        sys.path.remove(_ROOT)
    sys.path.insert(0, _ROOT)

from tests.autopilot._fixtures import (  # noqa: E402
    AP,
    DIP,
    OW,
    RD,
    TE,
    TL,
    AutopilotTestBase,
    FakeCountry,
    FakeProcess,
)


class TestAutopilotSoakAndFixes20261126(AutopilotTestBase):
    """覆盖 2026-11-26 长跑 s1–s13、fix a1–n4 与 MCP server _CALL 清理回归。"""

    # 1. 长跑 §1/§2/§13: ack_autopilot 吸收核心法案/政体基线、不再误渲染 [FAIL]、消除矛盾 warning
    def test_soak20261126_s1_s2_s13_ack_absorbs_law_receipt_ok_and_pp_warning(self):
        # §13: auto_fallback_ideas=True 且 agenda=[] 时不应再警告"不会消费政治点数"
        cp = AP.compile_profile(self.g, {
            "pp_policy": {"enabled": True, "reserve_pp": 40, "agenda": [], "auto_fallback_ideas": True},
        })
        self.assertTrue(cp["ok"], cp)
        self.assertFalse(any("不会消费政治点数" in w for w in cp["warnings"]), cp["warnings"])

        # §1: 外部法案变化触发 external_law_or_regime_change 后，通过 Plan DSL ack_autopilot 签收
        self.g.active_ideas = {"limited_exports", "partial_economic_mobilisation", "limited_conscription"}
        AP.set_standing_orders(self.g, {"name": "law_ack_test"})
        self.g.active_ideas.discard("limited_exports")
        self.g.active_ideas.add("autarkic_economy")
        tk_before = AP.run_tick(self.g, dry_run=True)
        self.assertTrue(any(w["floor"] == "external_law_or_regime_change" for w in tk_before["wake_triggers"]))

        plan_ack = TE.execute_plan(self.g, {
            "actions": [{
                "op": "ack_autopilot",
                "args": {"reason": "trade_laws -> autarkic_economy 已知晓，继续跑", "extend_max_days": False},
            }],
        })
        self.assertTrue(plan_ack["ok"], plan_ack)
        self.assertTrue(plan_ack["results"][0]["raw"]["acked"])
        # §2: 成功返回带 reason 字段必须渲染为 [OK]，严禁误标 [FAIL]
        self.assertTrue(plan_ack["results"][0]["summary"].startswith("[OK] "), plan_ack["results"][0]["summary"])
        self.assertNotIn("[FAIL]", plan_ack["receipt_text"])
        # §1: 签收后基线已同步，再次 run_tick(dry_run=True) 不再反复报 external_law_or_regime_change
        tk_after = AP.run_tick(self.g, dry_run=True)
        self.assertFalse(any(w["floor"] == "external_law_or_regime_change" for w in tk_after["wake_triggers"]), tk_after)

    # 2. 长跑 §3: declare_war Plan DSL 支持 ack_co_belligerents
    def test_soak20261126_s3_declare_war_accepts_ack_co_belligerents(self):
        ok, errs = TE.validate_plan({
            "actions": [{"op": "declare_war", "args": {"target": "HOL", "ack_co_belligerents": True}}],
        })
        self.assertTrue(ok, errs)
        self.assertEqual(errs, [])

    # 3. 长跑 §4: 杜绝未完成科技误判 slot_done 与幽灵 OBSOLETE_LINE 死循环
    def test_soak20261126_s4_obsolete_requires_active_variant_and_researched_slot_done(self):
        import equipmeta as _em

        fake_eq_data = {
            "version": _em._CACHE_VERSION,
            "equipments": {
                "artillery_equipment_1": {
                    "key": "artillery_equipment_1", "archetype": "artillery_equipment",
                    "parent": None, "year": 1936, "visual_level": 0,
                    "stats": {"soft_attack": 25.0}, "types": ["artillery"],
                },
                "artillery_equipment_2": {
                    "key": "artillery_equipment_2", "archetype": "artillery_equipment",
                    "parent": "artillery_equipment_1", "year": 1939, "visual_level": 1,
                    "stats": {"soft_attack": 30.0}, "types": ["artillery"],
                },
            },
            "tech_to_eq": {"artillery1": ["artillery_equipment_2"]},
            "eq_to_tech": {"artillery_equipment_2": "artillery1"},
        }
        lines = [{
            "index": 2, "equipment": "artillery_equipment_1", "factories": 14,
            "output_per_day": 45.0, "output_units_per_day": 12.8, "unit_cost": 3.5,
            "class": "CMilitaryProductionLine",
        }]
        avail_no_art2 = ["infantry_equipment_1", "artillery_equipment_1"]
        with mock.patch.object(_em, "load", return_value=fake_eq_data):
            # artillery_equipment_2 不在 PS_VARIANTS_ACTIVE 时，默认绝不可伪造幽灵 OBSOLETE_LINE
            self.assertEqual(_em.check_tech_unlocks_obsolete(["artillery1"], lines, avail_no_art2), [])
            # 当 artillery_equipment_2 真正进入 PS_VARIANTS_ACTIVE 时才正常报警
            hits_real = _em.check_tech_unlocks_obsolete(["artillery1"], lines, avail_no_art2 + ["artillery_equipment_2"])
            self.assertEqual(len(hits_real), 1)
            self.assertEqual(hits_real[0]["upgrade_to"], "artillery_equipment_2")

            # TurnLoop: artillery1 从槽中离开但不在 g.researched()（中途换槽/取消）绝不触发 OBSOLETE_LINE
            self.g.prod_lines = list(lines)
            self.g._active_variant_names = lambda tag=None: avail_no_art2 + ["artillery_equipment_2"]
            self.g.slots = [{"slot": 0, "researching": "artillery1", "slot_busy": True, "slot_done": False}]
            self.g.researched_set = {"gw_artillery"}  # artillery1 尚未真正完成
            step_i = [0]

            def _fake_sleep(_s):
                step_i[0] += 1
                self.g.advance_days(2)
                if step_i[0] == 1:
                    self.g.slots = [{"slot": 0, "researching": "radio", "slot_busy": True, "slot_done": False}]

            with mock.patch("time.sleep", side_effect=_fake_sleep), \
                 mock.patch.object(RD, "check_unpause_gate", return_value=None), \
                 mock.patch.object(RD, "evaluate", return_value={"has_blocking": False, "blocking": [], "acked": []}):
                tl = TL.TurnLoop(self.g, poll=0.01)
                w = tl.wait(max_days=2, timeout_seconds=5, signals=("research",),
                            pause_on_wake=False, respect_red_dots=True, autopilot=False)
        self.assertFalse(any("OBSOLETE_LINE" in str(r) for r in w.get("woke_because") or ()), w)

    # 4. 长跑 §5: 和平会议已执行 done 且条约已应用 (+0xDD=1, +0x1C8>0, +0x1F8=0) 时不再报 open=True
    def test_soak20261126_s5_peace_conference_finalized_not_reported_open(self):
        import peacewin as PW

        proc = FakeProcess(base=0x140000000, pid=34324, default_zero=True)
        gs, arr, conf = 0x20000000, 0x21000000, 0x22000000
        proc.map_bytes(conf, b"\x00" * 0x240)
        proc.put_u64(proc.base + OW.G_GAMESTATE, gs)
        proc.put_u64(gs + PW.GS_PEACE_CONF + 0x08, arr)
        proc.put_i32(gs + PW.GS_PEACE_CONF + 0x14, 1)
        proc.put_u64(arr, conf)

        g_p = types.SimpleNamespace(p=proc, date=lambda: {"text": "1936.09.27.00"})
        with self._unpatch_peace_readonly():
            # 开会中（+0xDD=0, +0x1F8=1）-> open=True, finalized=False
            proc.put_u8(conf + 0xDD, 0)
            proc.put_u8(conf + 0xDC, 1)
            proc.put_u64(conf + 0x1F8 + 8, 1)
            self.assertEqual(PW.live_conference_readonly(g_p), conf)
            s_open = PW.summary(g_p)
            self.assertTrue(s_open["open"])
            self.assertFalse(s_open["finalized"])

            # 执行 done 后条约已应用（+0xDD=1, +0x1C8=1, +0x1F8=0）-> live_conference_readonly=None
            proc.put_u8(conf + 0xDD, 1)
            proc.put_u8(conf + 0xDC, 0)
            proc.put_u64(conf + 0x1C8 + 8, 1)
            proc.put_u64(conf + 0x1F8 + 8, 0)
            self.assertIsNone(PW.live_conference_readonly(g_p))
            s_done = PW.summary(g_p)
            self.assertFalse(s_done["open"])
            self.assertTrue(s_done["finalized"])
            self.assertTrue(s_done["treaty_applied"])

    # 5. 长跑 §6 & §12: 亡国僵尸 CB 自动过滤；war_readiness 走 justifying_fast 不触发全堆慢扫
    def test_soak20261126_s6_s12_annexed_wargoal_filtered_and_war_readiness_uses_fast_justifying(self):
        from domains.battleplan_orders import BattleplanOrdersMixin

        # (a) _decode_wargoal_obj 对已吞并国 (exists=False) 标记 target_exists=False & valid=False
        proc = FakeProcess(default_zero=True)
        w_addr = 0x30000000
        proc.put_u64(w_addr + DIP.WG_ID, 12345)
        proc.put_i32(w_addr + DIP.WG_OWNER, 1)
        proc.put_i32(w_addr + DIP.WG_TARGET, 8)
        proc.put_u64(w_addr + DIP.WG_TYPE, 0x99999)
        rec_dead = DIP._decode_wargoal_obj(
            proc, w_addr, {0x99999: "take_state"},
            lambda idx: {1: "GER", 8: "HOL"}.get(idx),
            exists_fn=lambda t: t != "HOL",
        )
        self.assertFalse(rec_dead["target_exists"])
        self.assertFalse(rec_dead["valid"])
        self.assertEqual(rec_dead["invalid_reason"], "target_annexed")

        # (b) war_readiness_check 在未 monkey-patch justifying 时应优先走 justifying_fast
        class _MiniWR(BattleplanOrdersMixin):
            GER_SNOWBALL = ("GER_anschluss", "GER_demand_sudetenland")
            _c = lambda self, tag=None: FakeCountry(tag=(tag or "GER").upper(), ptr=0x100)  # noqa: E731
            divisions = lambda self, tag=None, limit=1, deep=False: {"count": 40, "source": "mock", "verified": True}  # noqa: E731
            equipment_stockpile = lambda self, tag=None: {"stockpile": [{"equipment": "infantry_equipment_1", "count": 5000}]}  # noqa: E731
            completed_focuses = lambda self, tag=None: ["GER_anschluss", "GER_demand_sudetenland"]  # noqa: E731
            date = lambda self: {"year": 1939}  # noqa: E731
            _border_divisions = lambda self, tgt, tag=None: {"border_provinces": 4, "divisions_count": 40, "divisions_on_border": 16}  # noqa: E731
            _front_plan_check = lambda self, tgt, tag=None: {"ok": True, "enemy_tag": tgt, "armies": [{"assigned_divisions": 16, "offensive_lines": 1}]}  # noqa: E731
            _front_directive_check = lambda self, tgt: {"ok": True}  # noqa: E731

        called = {"fast": 0, "slow": 0}

        def _fast_stub(g, tag=None):
            called["fast"] += 1
            return []

        def _orig_just_guard(g):
            called["slow"] += 1
            return []

        _orig_just_guard.__name__ = "justifying"
        with mock.patch.object(DIP, "war_escalation_forecast", return_value={}), \
             mock.patch.object(DIP, "country_wargoals_direct", return_value=([], True)), \
             mock.patch.object(DIP, "justifying_fast", side_effect=_fast_stub), \
             mock.patch.object(DIP, "justifying", new=_orig_just_guard):
            _MiniWR().war_readiness_check("POL")
        self.assertEqual(called["fast"], 1)
        self.assertEqual(called["slow"], 0)

    # 6. 长跑 §7/§8/§11: focus/construction 提醒与 decisive_event/WAR 唤醒去重
    def test_soak20261126_s7_s8_s11_warnings_and_wake_dedup(self):
        # §7 & §8 编译期清晰提示
        cp = AP.compile_profile(self.g, {
            "focus": {"enabled": True, "on_blocked": "skip", "queue": ["GER_anschluss"]},
            "construction": {
                "enabled": True,
                "rules": [{"building": "arms_factory", "when": {"mil_ge": 40}, "max_in_queue": 4}],
            },
        })
        self.assertTrue(cp["ok"], cp)
        wtxt = "\n".join(cp["warnings"])
        self.assertIn("fallback='none'", wtxt)
        self.assertIn("when/until", wtxt)

        # §8 唤醒文案带 gated 规则说明；§7 唤醒文案带 selectable_focuses 数量与 fallback 提示
        self.g.mil = 39
        self.g.const_queue = []
        self.g.sel_focuses = [{"key": "GER_demand_sudetenland", "tier": "S0_snowball", "score": 90}]
        AP.set_standing_orders(self.g, {
            "focus": {"enabled": True, "on_blocked": "skip", "queue": ["GER_anschluss"]},
            "construction": {
                "enabled": True,
                "rules": [{"building": "arms_factory", "when": {"mil_ge": 40}, "max_in_queue": 4}],
            },
        })
        tk = AP.run_tick(self.g)
        dets = " | ".join(str(x.get("detail") or "") for x in tk["wake_triggers"])
        self.assertIn("fallback='tier_score'", dets)
        self.assertIn("gated by when/until", dets)

        # §11: 同一分歧事件 lar_news.11 在 wake_triggers 中只出现 1 次
        self.g.events_pending = [{
            "event_id": "lar_news.11", "title": "Test News", "kind": "news_event",
            "options": [
                {"index": 1, "name": "A", "applicable": True, "effects": ["add_political_power = 10"]},
                {"index": 2, "name": "B", "applicable": True, "effects": ["add_stability = 0.05"]},
            ],
        }]
        tk_ev = AP.run_tick(self.g, dry_run=True)
        ev_wakes = [w for w in tk_ev["wake_triggers"] if w.get("floor") == "decisive_event"]
        self.assertEqual(len(ev_wakes), 1, ev_wakes)

    # 7. 长跑 §9 & §10: deploy_to_border 遵守 max_divisions/floor 补给上限；notifications/cancelled 立即停表
    def test_soak20261126_s9_s10_deploy_supply_budget_and_cancel_notification(self):
        import divreserve as dr
        import mapdata as md
        import micro.directives as mm_dir
        import micro.front_state as mm_fs
        import micro.pathing as mm_path
        import server as _srv
        import staff_supply as ss
        import unitorders as uo

        # 构造 8 个 HOL 边境省（每省浮点补给 1.97，总计 15.76）+ 26 个内陆师，传 max_divisions=15, reserve_divisions=11
        border_ids = list(range(1, 9))
        owners = {p: "GER" for p in range(1, 20)}
        adj = {p: {10} for p in border_ids}
        adj[10] = set(border_ids)
        ptype = {p: "land" for p in owners}
        div_pos = {0x1000 + i: 10 for i in range(26)}
        dep_g = types.SimpleNamespace(_inj=object(), player_tag=lambda: "GER", order_groups=lambda tag=None: {"groups": []})

        with mock.patch.object(md, "province_owner_map", return_value=(owners, {})), \
             mock.patch.object(md, "build_adjacency", return_value=adj), \
             mock.patch.object(md, "load_definitions", return_value=({}, ptype)), \
             mock.patch.object(uo, "province_of", side_effect=lambda g, d: div_pos[d]), \
             mock.patch.object(dr, "filter_out", side_effect=lambda g, ds: (ds, [])), \
             mock.patch.object(ss, "front_budget", return_value={"per_province": {p: 1.97 for p in border_ids}}), \
             mock.patch.object(ss, "load", return_value={}), \
             mock.patch.object(mm_path, "_resolve", return_value=list(div_pos.keys())), \
             mock.patch.object(mm_path, "_border_provinces", return_value=border_ids), \
             mock.patch.object(mm_path, "_allowed_tags", return_value={"GER"}), \
             mock.patch.object(mm_dir, "_load_front_state", return_value={}), \
             mock.patch.object(mm_fs, "_front_state", return_value={}), \
             mock.patch.object(mm_path, "_alloc_errbuf", return_value=0), \
             mock.patch.object(mm_path, "_run_move", return_value=(True, 0x999, [1], None, None)), \
             mock.patch.object(DIP, "country_relations", return_value={"tag": "GER", "faction": None, "subjects": [], "overlord": None, "at_war_with": []}), \
             mock.patch.object(DIP, "war_escalation_forecast", return_value={"co_belligerents": []}):
            res = mm_path.deploy_to_border(dep_g, "HOL", include_unassigned=False, max_divisions=15, reserve_divisions=11)
        # 每省 floor(1.97)=1，8 省最多派 8 师（<= 15 预算），绝不触发假 supply overload
        self.assertLessEqual(res["divisions_deployed"], 15)
        self.assertGreater(res["held_in_reserve"], 0)
        self.assertFalse(any("supply overload" in w for w in res.get("warnings") or ()), res.get("warnings"))

        # §10: mcp/server.py 收到 notifications/cancelled 时应置位 cancel 事件并触发零注入停表
        ev = threading.Event()
        alive_th = types.SimpleNamespace(is_alive=lambda: True)
        paused_called = [0]
        orig_call = dict(_srv._CALL)
        try:
            _srv._CALL.update(thread=alive_th, cancel=ev, name="hoi4_wait_and_brief")
            with mock.patch.object(_srv, "_emergency_pause_game", side_effect=lambda: paused_called.__setitem__(0, paused_called[0] + 1)):
                r = _srv.handle({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}})
            self.assertIsNone(r)
            self.assertTrue(ev.is_set())
            self.assertEqual(paused_called[0], 1)
        finally:
            _srv._CALL.clear()
            _srv._CALL.update(orig_call)

    # 8. A1 & A7: justifying_fast O(1) 直读零堆扫描、health_board 复用与工期模型校正
    def test_fix20261126_a1_a7_justifying_o1_and_estimate_days(self):
        import macros as _mc

        # A7: 不再误加 30 天（WARGOAL_JUSTIFY_TENSION_FROM_PRODUCTION 是紧张度系数）
        self.assertEqual(DIP._estimate_days(1, 0), 200.0)
        self.assertEqual(DIP._estimate_days(2, 0), 250.0)
        self.assertEqual(DIP._estimate_days(1, 1), 300.0)

        # A1: Windows PE 下 _win_direct_timed_activities 返回空且 direct_ok=True 时绝不调 oi.live_instances
        oi_calls = {"instances": 0, "live_instances": 0}

        class _BoomOI:
            def instances(self, cls):
                oi_calls["instances"] += 1
                raise AssertionError("should not fall back to oi.instances when direct_ok=True and 0 justifications")

            def live_instances(self, cls):
                oi_calls["live_instances"] += 1
                raise AssertionError("should not fall back to 3.8GB oi.live_instances scan")

        fake_g = types.SimpleNamespace(p=FakeProcess(pid=99991), _oi=_BoomOI(), tags=lambda: ["GER"])
        with mock.patch.object(DIP, "_win_direct_timed_activities", return_value=([], False, True)):
            rows = self._orig_justifying_fast(fake_g, tag="GER")
        self.assertEqual(rows, [])
        self.assertEqual(oi_calls["live_instances"], 0)
        self.assertEqual(oi_calls["instances"], 0)

        # A1 冗余消除: build_turn_brief 复用 overview() 刚刚算完的 _last_overview_hb
        hb_sentinel = {"ok": True, "score": 88, "alerts": []}
        self.g._last_overview_hb = ("GER", time.monotonic(), hb_sentinel)
        hb_calls = [0]

        def _count_hb(*a, **kw):
            hb_calls[0] += 1
            return {"ok": True, "score": 50, "alerts": []}

        with mock.patch.object(_mc, "strategic_health_board", side_effect=_count_hb), \
             mock.patch("mcp_server.compact.runner._window_guard", return_value=(True, None, {"focused": True})), \
             mock.patch("autopilot.reddots.engine.evaluate", return_value={"has_blocking": False, "blocking": [], "acked": [], "advisory": []}):
            res = TE.build_turn_brief(self.g, include_data=True)
        self.assertEqual(hb_calls[0], 0)
        self.assertIs(res["brief"]["health_board"], hb_sentinel)

    # 9. A3 & N4: advisors 缓存、idea_catalog 循环提外 + returned/limit/truncated
    def test_fix20261126_a3_n4_advisors_cache_and_idea_catalog(self):
        import advisors as _adv
        import combat as _cb
        import legality as _leg
        from domains.politics import PoliticsMixin

        with tempfile.TemporaryDirectory() as td:
            cl_dir = os.path.join(td, "common", "country_leader")
            ch_dir = os.path.join(td, "common", "characters")
            os.makedirs(cl_dir, exist_ok=True)
            os.makedirs(ch_dir, exist_ok=True)
            with open(os.path.join(cl_dir, "00_traits.txt"), "w", encoding="utf-8") as fh:
                fh.write("@xp_med = 0.09\nleader_traits = {\n\tarmy_chief_test = {\n\t\texperience_gain_army = @xp_med\n\t}\n}\n")
            with open(os.path.join(ch_dir, "GER.txt"), "w", encoding="utf-8") as fh:
                fh.write("characters = {\n\tGER_test_adv = {\n\t\tadvisor = {\n\t\t\tslot = army_chief\n\t\t\tidea_token = GER_test_adv_tok\n\t\t\tcost = 100\n\t\t\ttraits = { army_chief_test }\n\t\t}\n\t}\n}\n")
            tr1 = _adv.load_traits(td)
            self.assertAlmostEqual(tr1["army_chief_test"]["experience_gain_army"], 0.09)
            tr1["army_chief_test"]["experience_gain_army"] = 99.0
            # 第二次命中缓存且隔离副本
            tr2 = _adv.load_traits(td)
            self.assertAlmostEqual(tr2["army_chief_test"]["experience_gain_army"], 0.09)
            adv1 = _adv.load_advisors("GER", td)
            self.assertEqual(len(adv1), 1)
            adv1[0]["traits"].append("mutated")
            adv2 = _adv.load_advisors("GER", td)
            self.assertEqual(adv2[0]["traits"], ["army_chief_test"])

        # PoliticsMixin.idea_catalog: c.summary() 只调 1 次、不调 wars()、legality._state() 只调 1 次
        counts = {"summary": 0, "wars": 0, "leg_state": 0}

        class _CountingCo(FakeCountry):
            def summary(self):
                counts["summary"] += 1
                return super().summary()

        class _MiniPol(PoliticsMixin):
            _LAW_GATE = {
                "war_economy": (0.50, True), "tot_economic_mobilisation": (0.80, True),
                "extensive_conscription": (0.0, False), "service_by_requirement": (0.0, True),
                "all_adults_serve": (0.0, True), "scraping_the_barrel": (0.0, True),
            }
            _c = lambda self, tag=None: _CountingCo(tag="GER", pp=200.0, war_support=0.4)  # noqa: E731
            politics = lambda self, tag=None: {"political_power": 200, "active_ideas": ["partial_economic_mobilisation"]}  # noqa: E731
            _idea_entries = lambda self, tag=None, which="all": [{"key": k} for k in self._LAW_GATE]  # noqa: E731

            def wars(self, tag=None):
                counts["wars"] += 1
                return {"at_war": False}

        fake_advs = [
            {"character": "GER_adv_%02d" % i, "idea_token": "tok_%02d" % i,
             "slot": "political_advisor", "cost": 150, "traits": [],
             "visible_block": "has_government = fascism", "available_block": None}
            for i in range(15)
        ]
        with mock.patch.object(_adv, "load_ideas_catalog", return_value={k: {"slot": "economy", "is_law": True, "cost": 150} for k in _MiniPol._LAW_GATE}), \
             mock.patch.object(_adv, "load_advisors", return_value=fake_advs), \
             mock.patch.object(_cb, "at_war", return_value=False), \
             mock.patch.object(_leg, "_state", side_effect=lambda g, t: (counts.__setitem__("leg_state", counts["leg_state"] + 1) or {"ideology": "fascism", "focuses": set()})), \
             mock.patch.object(_leg, "_eval", return_value=True):
            cat = _MiniPol().idea_catalog("GER", limit=5)

        self.assertEqual(counts["summary"], 1)
        self.assertEqual(counts["wars"], 0)
        self.assertEqual(counts["leg_state"], 1)
        self.assertGreater(cat["total"], 5)
        self.assertEqual(cat["returned"], 5)
        self.assertEqual(cat["limit"], 5)
        self.assertTrue(cat["truncated"])
        self.assertEqual(len(cat["items"]), 5)

    # 10. N1 & A10 & A8: 工厂口径统一 + surplus_ratio/ratio 对齐
    def test_fix20261126_n1_a10_a8_factories_and_surplus_ratio(self):
        import equipmeta as _em
        import macros as _mc
        from domains.overview import OverviewMixin
        from housekeep import HousekeepMixin

        # N1 & A10: raw=73, available=70, used=70, idle=0 时 overview 与 housekeep_production 均报 0 闲置
        set_calls = []

        class _FakeFGame(OverviewMixin, HousekeepMixin):
            p = FakeProcess(pid=12345)
            _c = lambda self, tag=None: FakeCountry(tag="GER", ptr=0, pp=50.0, civ=40, mil=73, dock=20)  # noqa: E731
            player = lambda self: self._c()  # noqa: E731
            production_lines = lambda self, tag=None, include_obsolete=True: [{"index": 0, "class": "CMilitaryProductionLine", "equipment": "infantry_equipment_1", "factories": 70}]  # noqa: E731
            _upgrade_production_lines = lambda self, tag=None: []  # noqa: E731
            _cap_deprioritized_lines = lambda self, tag=None, rules=None: []  # noqa: E731
            _housekeep_dockyards = lambda self, tag=None: []  # noqa: E731
            equipment_stockpile = lambda self, tag=None: {"totals_by_equipment": {}}  # noqa: E731
            divisions = lambda self, tag=None, limit=1: {"count": 40}  # noqa: E731

            def factory_allocation(self, tag=None):
                return {
                    "source": "engine_production_status",
                    "military_raw_buildings": 73, "military_available": 70, "military_used": 70, "military_idle": 0,
                    "naval_raw_buildings": 20, "naval_available": 18, "naval_used": 0, "naval_idle": 18,
                }

            def set_production_amount(self, idx, amt, tag=None, auto_reclaim=True):
                set_calls.append((idx, amt))
                return {"ok": True, "after": amt}

        fg = _FakeFGame()
        fc = fg._factory_counts("GER", fg.player().summary(), fg.production_lines())
        self.assertEqual(fc["mil_total"], 70)
        self.assertEqual(fc["mil_raw"], 73)
        self.assertEqual(fc["mil_free"], 0)
        self.assertEqual(fc["dock_total"], 18)
        self.assertEqual(fc["dock_free"], 18)

        hp = fg.housekeep_production("GER")
        self.assertEqual(hp["idle"], 0)
        self.assertEqual(hp["total"], 70)
        self.assertEqual(set_calls, [])

        # A8: compute_surplus_lines 同时含 ratio 与 surplus_ratio；rebalance_production 不再打印 0.0x
        lines = [
            {"index": 0, "class": "CMilitaryProductionLine", "equipment": "infantry_equipment_1", "factories": 25},
            {"index": 1, "class": "CMilitaryProductionLine", "equipment": "artillery_equipment_1", "factories": 5},
            {"index": 2, "class": "CMilitaryProductionLine", "equipment": "small_plane_airframe_1", "factories": 5},
        ]
        st_tot = {"infantry_equipment_1": 17061, "artillery_equipment_1": 100}
        srows = _em.compute_surplus_lines(lines, st_tot, total_mil=35, div_count=30)
        self.assertEqual(len(srows), 1)
        self.assertEqual(srows[0]["ratio"], srows[0]["surplus_ratio"])
        self.assertGreater(srows[0]["surplus_ratio"], 2.5)

        reb_g = types.SimpleNamespace(
            player_tag=lambda: "GER",
            production_lines=lambda tag=None, include_obsolete=False: list(lines),
            factory_allocation=lambda tag=None: {"source": "engine_production_status", "military_available": 35, "military_idle": 0},
            equipment_stockpile=lambda tag=None: {"totals_by_equipment": dict(st_tot)},
            divisions=lambda tag=None, limit=1: {"count": 30},
        )
        reb = _mc.rebalance_production(reb_g, dry_run=True)
        self.assertTrue(reb["rifle_surplus_detected"])
        inf_ch = [c for c in reb["plan"] if c["line"] == 0]
        self.assertTrue(inf_ch, reb["plan"])
        self.assertNotIn("0.0x", inf_ch[0]["reason"])
        self.assertIn("2.8x", inf_ch[0]["reason"])

    # 11. A11 & N2 & N3 & A9: 和会入口直停、dry_run days_elapsed、0 船线不谎报、时钟推进提示
    def test_fix20261126_a11_n2_n3_a9_peace_days_dockyards_clock(self):
        # A11: 和会已开启时 autopilot=False 立即返回 peace_open=True（0 秒不空转）
        self.g.peace_open = True
        tl = TL.TurnLoop(self.g, poll=0.05)
        with mock.patch("peacewin.live_conference_readonly", return_value=0x123456), \
             mock.patch.object(TL.TurnLoop, "_force_pause_safe", return_value=True):
            wres = tl.wait(max_days=7, timeout_seconds=5, autopilot=False, respect_red_dots=False)
        self.assertTrue(wres.get("peace_open"))
        self.assertFalse(wres.get("timed_out"))
        self.assertEqual(wres.get("waited_game_days"), 0.0)
        self.assertIn("peace conference already open", wres["woke_because"][0])
        self.g.peace_open = False

        # N2: dry_run=True 实时计算 days_elapsed（不滞后、不写盘）
        self.g.ymd = (1936, 1, 1)
        set_r = AP.set_standing_orders(self.g, {
            "production": {
                "enabled": True,
                "strategy": {"strategy": "ratio_hysteresis", "params": {"allocate_dockyards": True}},
            }
        })
        self.assertTrue(set_r.get("ok"), set_r)
        st0 = AP.get_active_state(self.g)
        self.assertIsNotNone(st0)
        st0["days_elapsed"] = 91.08
        self.g.advance_days(134)
        # N3: 0 造船线 + dock=18 时 dry_run=True 不谎报 allocate_dockyards:18
        self.g.dock = 18
        self.g.mil = 10
        self.g.prod_lines = [{"index": 0, "class": "CMilitaryProductionLine", "equipment": "infantry_equipment_1", "factories": 10}]
        tk_dry = AP.run_tick(self.g, dry_run=True)
        self.assertEqual(tk_dry["days_elapsed"], 134.0)
        self.assertEqual(AP.get_active_state(self.g)["days_elapsed"], 91.08)
        self.assertFalse(any("allocate_dockyards" in a.get("action", "") for a in tk_dry["actions"]), tk_dry["actions"])

        # N3 正例: 有 1 条 0 厂驱逐舰线（上限 10）时 dry_run 精确预报 allocate_dockyards:10
        self.g.prod_lines.append({"index": 1, "class": "CNavalProductionLine", "equipment": "ship_hull_light_1", "factories": 0})
        tk_dry2 = AP.run_tick(self.g, dry_run=True)
        self.assertTrue(any(a.get("action") == "allocate_dockyards:10" for a in tk_dry2["actions"]), tk_dry2["actions"])

        # A9: execute_plan 上报 date_before/date_after/clock_advanced_hours/clock_note
        def _adv_dispatch(g, op, args, tag):
            g.advance_days(1)
            return {"ok": True}

        with mock.patch("mcp_server.compact.runner._process_alive", return_value=True), \
             mock.patch("mcp_server.compact.runner._window_guard", return_value=(True, None, {"focused": True})), \
             mock.patch("mcp_server.compact.runner._dispatch_action", side_effect=_adv_dispatch):
            ep = TE.execute_plan(self.g, {"actions": [{"op": "housekeep", "args": {}}]}, persist_state=False)
        self.assertEqual(ep["clock_advanced_hours"], 24)
        self.assertIn("post_drained", ep.get("clock_note") or "")

    # 12. RedDotGuard busy 检查: mcp/server.py _run_with_timeout 结束后清空 _CALL
    def test_fix20261126_reddot_guard_busy_check_clears_after_call(self):
        import server as _srv

        orig_call = dict(_srv._CALL)
        try:
            out = _srv._run_with_timeout(lambda a: {"ok": True, "v": a["x"]}, {"x": 42}, "test_tool")
            self.assertEqual(out, {"ok": True, "v": 42})
            self.assertIsNone(_srv._CALL.get("name"))
            self.assertIsNone(_srv._CALL.get("thread"))
        finally:
            _srv._CALL.clear()
            _srv._CALL.update(orig_call)


if __name__ == "__main__":
    unittest.main()
