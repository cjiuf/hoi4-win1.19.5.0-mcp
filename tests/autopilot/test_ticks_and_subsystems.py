# -*- coding: utf-8 -*-
"""Autopilot 全子系统执行、事件分类审计与科研/XP/PP/建造/产线/国策/DLC 策略单测。"""
from __future__ import annotations

import os
import sys
import unittest
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if not sys.path or sys.path[0] != _ROOT:
    if _ROOT in sys.path:
        sys.path.remove(_ROOT)
    sys.path.insert(0, _ROOT)

from tests.autopilot._fixtures import AP, EW, TE, AutopilotTestBase, FakeCountry  # noqa: E402


class TestAutopilotTicksAndSubsystems(AutopilotTestBase):
    """覆盖全子系统协同执行、事件分类与审计、科研/XP/PP/建造/产线/国策/DLC 策略。"""

    # 1. 全子系统确定性执行（国策 / 科技超前拦截 / PP 预算锁 / 建造 / 产线换代与配比 / 编组与选将）
    def test_full_subsystems_execution_and_guards(self):
        # 场景 1：focus on_blocked="wake" 对被阻塞的 GER_anschluss 绝不静默跳过
        r0 = AP.set_standing_orders(self.g, {
            "focus": {
                "queue": ["GER_anschluss", "GER_the_four_year_plan"],
                "on_blocked": "wake",
            },
        })
        self.assertTrue(r0["ok"], r0)
        tk0 = AP.run_tick(self.g)
        self.assertIsNone(self.g.cur_focus)
        self.assertTrue(any(w["floor"] == "interrupt_extra:focus_blocked" for w in tk0["wake_triggers"]))

        # 场景 2：全子系统协同运行
        self.g.pp = 180.0  # 180 - 150 = 30 < reserve_pp(55) -> 绝不能买
        r1 = AP.set_standing_orders(self.g, {
            "name": "GER_1936_full",
            "focus": {
                "must": ["GER_remilitarize_the_rhineland"],
                "queue": ["GER_the_four_year_plan"],
                "on_blocked": "wake",
            },
            "research": {
                "queue": ["advanced_machine_tools", "basic_machine_tools", "construction1"],
                "never": ["radio"],
                "max_ahead_years": 0.5,
                "fallback_strategy": {"strategy": "industry_first"},
            },
            "pp_policy": {
                "reserve_pp": 55,
                "strategy": "strict_agenda",
                "agenda": [
                    {"kind": "advisor", "key": "GER_martin_bormann"},
                    {"kind": "law", "key": "war_economy"},
                ],
                "auto_fallback_ideas": False,
            },
            "construction": {
                "target_queue_len": 3,
                "state_strategy": {"strategy": "infra_then_slots", "params": {"min_slots": 1}},
                "queue": [{"building": "infrastructure", "count": 1, "state": 59}],
                "rules": [
                    {"building": "industrial_complex", "until": {"any": [{"date_ge": [1937, 10]}, {"civ_ge": 70}]}},
                    {"building": "arms_factory", "when": {"always": True}},
                ],
            },
            "production": {
                "strategy": {
                    "strategy": "ratio_hysteresis",
                    "params": {
                        "ratios": {"inf": 0.3, "art": 0.2, "armor": 0.2, "air": 0.3},
                        "min_factories": {"infantry_equipment_1": 6},
                        "allocate_dockyards": True,
                    },
                },
                "upgrade_strategy": {
                    "strategy": "payback",
                    "params": {"max_payback_days": 45.0, "min_stockpile_days": 30.0},
                },
            },
            "divisions": {
                "auto_deploy": True,
                "assign_strategy": {
                    "strategy": "merge_existing_then_new",
                    "params": {
                        "max_per_army": 24,
                        "role_rules": [{"template_contains": ["panzer", "tank"], "role": "armor"}],
                    },
                },
                "general_strategy": {
                    "strategy": "trait_then_skill",
                    "params": {
                        "role_prefer_traits": {"armor": ["panzer_leader"]},
                        "min_skill": 3,
                    },
                },
            },
        })
        self.assertTrue(r1["ok"], r1)

        tk1 = AP.run_tick(self.g)
        self.assertTrue(tk1["ok"])
        # 国策选了 must
        self.assertEqual(self.g.cur_focus, "GER_remilitarize_the_rhineland")
        # 科研跳过了 1939 年超前科技 advanced_machine_tools，填了 1936 年的 basic_machine_tools & construction1
        res_running = {s["researching"] for s in self.g.slots}
        self.assertEqual(res_running, {"basic_machine_tools", "construction1"})
        # PP=180 < 150+55=205 -> 预算锁拦截，1 分没花
        self.assertEqual(self.g.pp, 180.0)
        self.assertEqual(len(self.g.hired_advisors), 0)
        # 建造：第 1 条显式 infrastructure@59 + 2 条 industrial_complex@64（infra 最高）
        self.assertEqual(len(self.g.const_queue), 3)
        self.assertEqual(self.g.const_queue[0]["building"], "infrastructure")
        self.assertEqual(self.g.const_queue[0]["state"], 59)
        self.assertEqual(self.g.const_queue[1]["building"], "industrial_complex")
        self.assertEqual(self.g.const_queue[1]["state"], 64)
        # 产线换代：步枪库存 100 天 >= 30 天已升级，轻坦库存仅 5 天 < 30 天未升级
        self.assertEqual(self.g.prod_lines[0]["equipment"], "infantry_equipment_1")
        self.assertEqual(self.g.prod_lines[2]["equipment"], "light_tank_chassis_1")
        # 空闲军工已全部分配，空闲船坞也已分配
        self.assertEqual(self.g.factory_allocation()["military_idle"], 0)
        self.assertEqual(self.g.dock_alloc_called, 1)
        # 部队：已自动下地；伞兵 0xd3 豁免留守；步兵 0xd2 并入 0xa1；装甲 0xd1 独立成军并指派古德里安
        self.assertEqual(self.g.deploy_called, 1)
        self.assertEqual([d["ptr"] for d in self.g.unassigned], ["0xd3"])
        armor_army = next((x for x in self.g.order_group_rows if x["ptr"] != "0xa1"), None)
        self.assertIsNotNone(armor_army)
        self.assertEqual(armor_army.get("leader_key"), "GER_heinz_guderian")

        # 涨 PP 到 215 >= 150 + 55 -> 顺利聘用鲍曼且剩 65 >= 55，绝不接着花破预算买第 2 项
        self.g.pp = 215.0
        self.g.advance_days(15)
        AP.run_tick(self.g)
        self.assertIn("GER_martin_bormann", self.g.hired_advisors)
        self.assertNotIn("war_economy", self.g.active_ideas)
        self.assertGreaterEqual(self.g.pp, 55.0)

        # 民工达 70 -> 建造规则自动从民工切为军工
        self.g.civ = 70
        self.g.const_queue = []
        AP.run_tick(self.g)
        self.assertTrue(all(x["building"] == "arms_factory" for x in self.g.const_queue))

    # 2. 事件分级：单选项/等价新闻自动放行，真实分歧立即熔断，unresolved_scope 绝不写
    def test_event_classification_auto_trivial_vs_decisive_and_unresolved_scope(self):
        AP.set_standing_orders(self.g, {"events": {"strategy": "auto_trivial"}})
        # 1) 单适用选项 -> 自动放行
        self.g.events_pending = [{
            "event_id": "news.1", "kind": "news_event",
            "options": [
                {"index": 1, "applicable": False, "effects": []},
                {"index": 2, "applicable": True, "effects": []},
            ],
        }]
        tk1 = AP.run_tick(self.g)
        self.assertFalse(tk1["should_wake"])
        self.assertEqual(self.g.events_answered, [("news.1", 2)])

        # 2) 等价纯新闻多选项 -> 自动放行
        self.g.events_pending = [{
            "event_id": "news.2", "kind": "news_event",
            "options": [
                {"index": 1, "applicable": True, "effects": []},
                {"index": 2, "applicable": True, "effects": []},
            ],
        }]
        tk2 = AP.run_tick(self.g)
        self.assertFalse(tk2["should_wake"])
        self.assertEqual(self.g.events_answered[-1], ("news.2", 1))

        # 3) 真实分歧多选项国家事件 -> Kernel Floor decisive_event 立即唤醒
        self.g.events_pending = [{
            "event_id": "germany.55", "kind": "country_event",
            "options": [
                {"index": 1, "applicable": True, "effects": ["annex_country = CZE"]},
                {"index": 2, "applicable": True, "effects": ["add_political_power = -50"]},
            ],
        }]
        tk3 = AP.run_tick(self.g)
        self.assertTrue(tk3["should_wake"])
        self.assertTrue(any(t["floor"] == "decisive_event" for t in tk3["wake_triggers"]))
        self.assertEqual(len(self.g.events_pending), 1)

        # 4) unresolved_scope -> 绝不发写命令
        self.g.events_pending = [{
            "event_id": "country_capitulated.0", "kind": "news_event",
            "unresolved_scope": True,
            "options": [{"index": 1, "applicable": None, "effects": []}],
        }]
        before_ans = len(self.g.events_answered)
        AP.run_tick(self.g)
        self.assertEqual(len(self.g.events_answered), before_ans)

    # 3. E1: 特别工程科技静态过滤 + slot_done 瞬态退避 + 真实空槽连拒 2 次拉黑顺延
    def test_e1_research_special_project_filter_slot_done_defer_and_temp_blacklist(self):
        import techdata as _td
        td = _td.load() or {}
        if "cavity_magnatron" in td:
            self.assertTrue(td["cavity_magnatron"].get("special_project_gated"))

        # (a) 槽 0 刚完成 concentrated_industry（slot_done=True）但引擎尚未清槽（拒绝写入）：
        #     绝不能重复点 concentrated_industry，且尝试 basic_machine_tools 失败后只退避该槽，
        #     不拉黑 basic_machine_tools、不累加 no_progress_streak；待清槽后立即点上
        self.g.slots = [
            {"slot": 0, "researching": "concentrated_industry", "slot_busy": True, "slot_done": True, "tech_ptr": "0x999"},
            {"slot": 1, "researching": "construction1", "slot_busy": True, "slot_done": False, "tech_ptr": "0x888"},
        ]
        self.g.fail_research_slots = {0}
        AP.set_standing_orders(self.g, {
            "research": {
                "queue": ["concentrated_industry", "basic_machine_tools"],
                "fallback_strategy": "none",
            },
        })
        t1 = AP.run_tick(self.g)
        self.assertEqual(t1["actions"][0]["action"], "start_research:basic_machine_tools@slot0")
        self.assertFalse(t1["actions"][0]["ok"])
        self.assertTrue(t1["actions"][0]["detail"]["slot_done_transient"])
        self.assertEqual(AP.status(self.g)["no_progress_streak"], 0)
        # 第二次 tick 跳过该未清槽，不反复死磕
        self.g.advance_days(1)
        t2 = AP.run_tick(self.g)
        self.assertEqual(t2["actions"], [])
        # 游戏次日清槽并将 concentrated_industry 记入已研后，未被拉黑的 basic_machine_tools 立刻点上
        self.g.fail_research_slots = set()
        self.g.researched_set.add("concentrated_industry")
        self.g.slots[0] = {"slot": 0, "researching": None, "slot_busy": False, "slot_done": False}
        self.g.advance_days(1)
        t3 = AP.run_tick(self.g)
        self.assertEqual(self.g.slots[0]["researching"], "basic_machine_tools")
        self.assertTrue(t3["actions"][0]["ok"])

        # (b) 真实空槽遇到 CanExecute 必拒科技 -> 同槽顺延尝试下一个合法科技，累计 2 次失败进临时黑名单
        self.g.slots = [
            {"slot": 0, "researching": None, "slot_busy": False, "slot_done": False},
        ]
        self.g.fail_research_techs = {"basic_machine_tools"}
        AP.set_standing_orders(self.g, {
            "research": {
                "queue": ["basic_machine_tools", "construction1", "radio"],
                "fallback_strategy": "none",
            },
        })
        t4 = AP.run_tick(self.g)
        # 同一个 tick 内 basic_machine_tools 失败后立刻顺延成功点上 construction1
        self.assertEqual(self.g.slots[0]["researching"], "construction1")
        self.assertEqual(len(t4["actions"]), 2)
        self.assertFalse(t4["actions"][0]["ok"])
        self.assertTrue(t4["actions"][1]["ok"])
        # 第二次再空槽遇到 basic_machine_tools 失败达 2 次 -> 进 temp_blacklist，第 3 次不再尝试
        self.g.slots[0] = {"slot": 0, "researching": None, "slot_busy": False, "slot_done": False}
        self.g.researched_set.add("construction1")
        t5 = AP.run_tick(self.g)
        self.assertTrue(t5["ok"])
        self.assertEqual(self.g.slots[0]["researching"], "radio")
        st_now = AP.get_active_state(self.g)
        self.assertIn("basic_machine_tools", st_now["research_temp_blacklist"])

    # 4. E3: xp_policy 自动升级主力步兵编制 + 显式学说解锁 + 弱编/三军 XP 囤废兜底提醒
    def test_e3_xp_policy_template_upgrade_doctrine_and_fallback_wakes(self):
        # 场景 A：配置 army_template_upgrades + doctrines
        self.g.xp_map = {"army": 85.0, "navy": 120.0, "air": 110.0}
        comp = AP.compile_profile(self.g, {
            "xp_policy": {
                "army_template_upgrades": [
                    {"preset": "inf_9_3", "min_xp": 45, "auto_rebalance": True},
                ],
                "doctrines": [
                    {"doctrine": "battlefield_support", "min_xp": 100},
                ],
            },
        })
        self.assertTrue(comp["ok"], comp)
        self.assertIn("xp_preview", comp["preview"])
        self.assertTrue(any("upgrade_template:inf_9_3" in a for a in comp["preview"]["xp_preview"]["next_actions"]))

        AP.set_standing_orders(self.g, {
            "xp_policy": {
                "army_template_upgrades": [
                    {"preset": "inf_9_3", "min_xp": 45, "auto_rebalance": True},
                ],
                "doctrines": [
                    {"doctrine": "battlefield_support", "min_xp": 100},
                ],
            },
        })
        tk = AP.run_tick(self.g)
        self.assertTrue(tk["ok"])
        self.assertEqual(self.g.templates_map["Infanterie-Division"]["line"].get("artillery_brigade"), 3)
        self.assertIn("battlefield_support", self.g.unlocked_doctrines)

        # 场景 B：未配置升级策略但陆军 XP=60 仍是 9步0炮弱编 + 海军 XP=320 闲置 -> 硬兜底唤醒且不死锁重复
        self.g.templates_map["Infanterie-Division"]["line"] = {"infantry": 9}
        self.g.xp_map = {"army": 60.0, "navy": 320.0, "air": 20.0}
        AP.set_standing_orders(self.g, {"name": "no_xp_cfg"})
        tk_b1 = AP.run_tick(self.g)
        floors_b1 = {w["floor"] for w in tk_b1["wake_triggers"]}
        self.assertIn("interrupt_extra:weak_infantry_template", floors_b1)
        self.assertIn("interrupt_extra:xp_cap", floors_b1)
        # 同一阶梯不重复死锁唤醒
        tk_b2 = AP.run_tick(self.g)
        self.assertFalse(any(w["floor"] in ("interrupt_extra:weak_infantry_template", "interrupt_extra:xp_cap") for w in tk_b2["wake_triggers"]))

    # 5. E4: 被事件退回未完成的国策（如 GER_ascension_of_todt）在 tier_score 兜底中不再重复死循环
    def test_e4_repeated_uncompleted_focus_guarded_in_tier_score(self):
        self.g.all_focus_keys.append("GER_ascension_of_todt")
        self.g.selectable_focus_rows = [
            {"key": "GER_ascension_of_todt", "id": "GER_ascension_of_todt", "tier": "S_historical", "score": 986, "reason": "hist"},
            {"key": "GER_the_four_year_plan", "id": "GER_the_four_year_plan", "tier": "S_historical", "score": 900, "reason": "ind"},
        ]
        AP.set_standing_orders(self.g, {"focus": {"fallback": "tier_score"}})
        AP.run_tick(self.g)
        self.assertEqual(self.g.cur_focus, "GER_ascension_of_todt")

        # 模拟事件 GER_inner_circle.01 选拒绝后 uncomplete_national_focus 退回未完成状态
        self.g.cur_focus = None
        AP.run_tick(self.g)
        # 绝不再重复点 GER_ascension_of_todt，自动顺延到下一个未启动过的国策
        self.assertEqual(self.g.cur_focus, "GER_the_four_year_plan")

    # 6. E6 + E10 + 隐藏 bug: 事件 journal 详记选项效果 + 纯新闻放行 + has_idea/has_war_with 求值 + inspect(events) 保留 effects
    def test_e6_e10_event_audit_pure_news_triggers_and_inspect_preserves_effects(self):
        # (a) events_win._trig 支持 has_idea 与 has_war_with 纯只读求值
        self.g.active_ideas = ["war_economy"]
        ctx_ev = EW._EvalCtx(self.g, "GER")
        self.assertFalse(EW._trig([("has_idea", "HOL_aloof_neutrality")], "GER", ctx=ctx_ev))
        self.assertTrue(EW._trig([("has_idea", "war_economy")], "GER", ctx=ctx_ev))

        # (b) 纯 0 副作用 news_event（如 mtg_news.3）：即使他国选项 applicable=None，推荐适用项仍安全放行，且 journal 记齐审计字段
        AP.set_standing_orders(self.g, {"events": {"strategy": "auto_trivial"}})
        self.g.events_pending = [{
            "event_id": "mtg_news.3", "kind": "news_event", "title": "美国中立法案",
            "recommended": 2, "recommendation_basis": "applicable_conditional",
            "auto_resolve_option": 2,
            "options": [
                {"index": 1, "name": "选项1", "applicable": False, "effects": []},
                {"index": 2, "name": "让巨人沉睡。", "applicable": True, "effects": []},
                {"index": 5, "name": "荷兰中立", "applicable": None, "effects": []},
            ],
        }]
        tk_n = AP.run_tick(self.g)
        self.assertFalse(tk_n["should_wake"])
        self.assertEqual(self.g.events_answered[-1], ("mtg_news.3", 2))
        det = tk_n["actions"][0]["detail"]
        self.assertEqual(det["kind"], "news_event")
        self.assertEqual(det["option_name"], "让巨人沉睡。")
        self.assertEqual(det["basis"], "applicable_conditional")

        # (c) 多选项剧情事件 GER_inner_circle.01 仍绝对熔断，且 hoi4_inspect(events) 必须保留 effects 与 auto_resolve_option
        self.g.events_pending = [{
            "event_id": "GER_inner_circle.01", "kind": "country_event", "title": "核心圈替换",
            "recommended": 1, "recommendation_basis": "applicable_unconditional",
            "auto_resolve_option": 1,
            "options": [
                {"index": 1, "name": "替换1", "applicable": True, "effects": ["set_variable = { GER_ascended_advisor_1 = 1 }"]},
                {"index": 4, "name": "拒绝", "applicable": True, "effects": ["uncomplete_national_focus = { focus = GER_ascension_of_todt }"]},
            ],
        }]
        insp_ev = TE.inspect_topics(self.g, [{"topic": "events"}])
        ev0 = insp_ev["results"][0]["data"]["events"][0]
        self.assertEqual(ev0["auto_resolve_option"], 1)
        self.assertTrue(ev0["options"][1]["effects"])
        tk_ic = AP.run_tick(self.g)
        self.assertTrue(any(w["floor"] == "decisive_event" for w in tk_ic["wake_triggers"]))

        # (d) 非新闻单选项带高危效果（declare_war）仍强制唤醒不静默点击
        self.g.events_pending = [{
            "event_id": "war_ultimatum.1", "kind": "country_event", "title": "最后通牒",
            "options": [{"index": 1, "name": "开战", "applicable": True, "effects": ["declare_war_on = { target = POL }"]}],
        }]
        tk_hi = AP.run_tick(self.g)
        self.assertTrue(any(w["floor"] == "decisive_event" for w in tk_hi["wake_triggers"]))

    # 7. E7: PP 议程留空时编译提示 + PP 逼近上限 (1500 / 1800 / 1950) 阶梯熔断防 2000 顶格浪费
    def test_e7_pp_near_cap_tiered_wakeup_even_with_empty_agenda(self):
        prof = {"pp_policy": {"agenda": [], "on_agenda_done": "hold", "reserve_pp": 250}}
        self.g.pp = 350.0
        comp = AP.compile_profile(self.g, prof)
        self.assertTrue(comp["ok"])
        self.assertTrue(any("agenda 为空" in w for w in comp["warnings"]), comp["warnings"])

        AP.set_standing_orders(self.g, prof)
        self.g.pp = 1550.0
        tk1 = AP.run_tick(self.g)
        self.assertTrue(any(w["floor"] == "interrupt_extra:pp_near_cap" for w in tk1["wake_triggers"]))
        # 同阶梯 (1600 < 1800) 不重复死锁轰炸
        self.g.pp = 1600.0
        tk2 = AP.run_tick(self.g)
        self.assertFalse(any(w["floor"] == "interrupt_extra:pp_near_cap" for w in tk2["wake_triggers"]))
        # 跨入 1800 阶梯再次唤醒
        self.g.pp = 1850.0
        tk3 = AP.run_tick(self.g)
        self.assertTrue(any(w["floor"] == "interrupt_extra:pp_near_cap" for w in tk3["wake_triggers"]))

    # 8. E8 + E11: 建造失败州 30 天冷却剔除（不再反复撞墙）+ 队列耗尽熔断 on_construction_queue_empty
    def test_e8_e11_construction_failed_state_cooldown_and_empty_queue_wake(self):
        # 州 64 (infra 最高) 模拟引擎拒建；首次失败后立刻改建州 52/59 且后续 tick 不再对州 64 撞墙
        self.g.fail_construction_states = {64}
        self.g.const_queue = []
        AP.set_standing_orders(self.g, {
            "construction": {
                "target_queue_len": 2,
                "state_strategy": {"strategy": "infra_then_slots", "params": {"min_slots": 1}},
                "queue": [{"building": "arms_factory", "count": 1}],
                "rules": [],
            },
            "interrupts_extra": {"on_construction_queue_empty": True},
        })
        AP.run_tick(self.g)
        self.assertEqual(len(self.g.const_queue), 1)
        self.assertEqual(self.g.const_queue[0]["state"], 52)  # 64 失败后立刻转到次高 infra=4 的 52 州
        calls_after_first = len([c for c in self.g.add_construction_calls if c[0] == 64])
        self.assertEqual(calls_after_first, 1)

        # 显式 queue 配额建完且无 rules -> 队列变空后立刻触发 on_construction_queue_empty 唤醒
        self.g.const_queue = []
        self.g.advance_days(5)
        tk_empty = AP.run_tick(self.g)
        self.assertTrue(any(w["floor"] == "interrupt_extra:construction_queue_empty" for w in tk_empty["wake_triggers"]))
        # 冷却期内绝不再试州 64
        self.assertEqual(len([c for c in self.g.add_construction_calls if c[0] == 64]), 1)

    # 9. E9: ratio_hysteresis 在 idle_mil==0 时按冷却期从严重超储步枪线受控抽厂补紧缺火炮线
    def test_e9_production_surplus_rebalance_with_min_floor_and_cooldown(self):
        self.g.mil = 16
        self.g.prod_lines = [
            {"index": 0, "equipment": "infantry_equipment_1", "factories": 12, "class": "CMilitaryProductionLine", "obsolete": False},
            {"index": 1, "equipment": "artillery_equipment_1", "factories": 2, "class": "CMilitaryProductionLine", "obsolete": False},
            {"index": 2, "equipment": "fighter_equipment_0", "factories": 2, "class": "CMilitaryProductionLine", "obsolete": False},
        ]
        # 步枪库存 67,729（严重超储 > 4x 安全线），idle_mil == 0
        self.g.stockpile_totals = {"infantry_equipment_1": 67729.0, "artillery_equipment_1": 500.0}
        AP.set_standing_orders(self.g, {
            "production": {
                "strategy": {
                    "strategy": "ratio_hysteresis",
                    "params": {
                        "ratios": {"inf": 0.25, "art": 0.45, "armor": 0.0, "air": 0.30},
                        "min_factories": {"inf": 4},
                        "rebalance_surplus": True,
                        "surplus_ratio_threshold": 2.5,
                        "rebalance_cooldown_days": 60,
                    },
                },
                "upgrade_strategy": "never",
            },
        })
        tk1 = AP.run_tick(self.g)
        # 步枪线应受控缩减（不低于 min_factories=4），火炮/空军紧缺线获得增厂且总军工守恒=16
        inf_f = self.g.prod_lines[0]["factories"]
        art_f = self.g.prod_lines[1]["factories"]
        air_f = self.g.prod_lines[2]["factories"]
        self.assertLess(inf_f, 12)
        self.assertGreaterEqual(inf_f, 4)
        self.assertGreater(art_f, 2)
        self.assertEqual(inf_f + art_f + air_f, 16)
        self.assertTrue(any("rebalance_shrink" in a["action"] for a in tk1["actions"]))
        self.assertTrue(any("rebalance_grow" in a["action"] for a in tk1["actions"]))

        # 冷却期内（+15 天 < 60 天）不再重复拆线保护生产效率
        self.g.advance_days(15)
        tk2 = AP.run_tick(self.g)
        self.assertFalse(any("rebalance_" in a["action"] for a in tk2["actions"]))

    # 10. 2026-11-26 实测 B4: _tick_pp_policy 自改核心法案后移除同槽旧法案，下帧不误报 external_law_or_regime_change
    def test_20261126_b4_pp_policy_replaces_same_slot_law_without_false_floor(self):
        # 关键顺序：limited_exports 在字母序上排在 autarkic_economy 之后，旧代码会覆写回 limited_exports
        self.g.active_ideas = {"limited_exports", "partial_economic_mobilisation", "limited_conscription"}
        self.g.pp = 300.0
        orig_add = self.g.add_idea

        def _swap_law(key, tag=None):
            if key == "autarkic_economy":
                self.g.active_ideas.discard("limited_exports")
                self.g.active_ideas.add("autarkic_economy")
                self.g.pp -= 150.0
                return {"ok": True}
            return orig_add(key, tag)

        self.g.add_idea = _swap_law
        AP.set_standing_orders(self.g, {
            "pp_policy": {
                "enabled": True,
                "reserve_pp": 50,
                "agenda": [{"kind": "law", "key": "autarkic_economy", "cost": 150}],
                "on_agenda_done": "hold",
            },
        })
        tk1 = AP.run_tick(self.g)
        self.assertTrue(any(a["action"] == "law:autarkic_economy" and a["ok"] for a in tk1["actions"]), tk1)
        st = AP.get_active_state(self.g)
        self.assertEqual((st.get("known_core_laws") or {}).get("trade_laws"), "autarkic_economy")

        # 下一帧检查地板：绝不得触发 external_law_or_regime_change
        tk2 = AP.run_tick(self.g, dry_run=True)
        self.assertFalse(
            any(w.get("floor") == "external_law_or_regime_change" for w in tk2["wake_triggers"]),
            tk2["wake_triggers"],
        )

    # 11. 2026-11-26 实测 B6: available_research / start_research 过滤未激活 DLC 互斥科技树
    def test_20261126_b6_research_filters_inactive_dlc_mutex_folders(self):
        from domains.research import ResearchMixin

        class _ResG(ResearchMixin):
            def __init__(self):
                self._tech_by_name = {
                    "early_transport_plane": 0x1001,
                    "early_fighter": 0x1002,
                    "fighter1": 0x1003,
                    "bba_early_transport_plane": 0x1004,
                    "basic_machine_tools": 0x1005,
                }
                self._tech_by_id = {}

            def _load_tech_db(self, wait_s=0.0):
                return

            def date(self):
                return {"year": 1936, "month": 10, "day": 14}

            def researched(self, tag=None):
                return ["early_fighter", "early_transport_plane"]

            def research_slots(self, tag=None):
                return [{"slot": 0, "researching": None, "slot_busy": False, "slot_done": False}]

            def _c(self, tag=None):
                return FakeCountry(tag="GER", tag_id=1)

        fake_defs = {
            "early_transport_plane": {"category": "air", "folder": "air_techs_folder", "year": 1936, "parents": []},
            "early_fighter": {"category": "air", "folder": "air_techs_folder", "year": 1936, "parents": []},
            "fighter1": {"category": "air", "folder": "air_techs_folder", "year": 1936, "parents": ["early_fighter"]},
            "bba_early_transport_plane": {"category": "air", "folder": "bba_air_techs_folder", "year": 1936, "parents": []},
            "basic_machine_tools": {"category": "industry", "folder": "industry_folder", "year": 1936, "parents": []},
        }
        rg = _ResG()
        with mock.patch("techdata.load", return_value=fake_defs):
            avail = rg.available_research("GER")
            self.assertIn("fighter1", avail)
            self.assertIn("basic_machine_tools", avail)
            self.assertNotIn("bba_early_transport_plane", avail)

            sr = rg.start_research("bba_early_transport_plane", slot=0, tag="GER")
            self.assertFalse(sr["ok"])
            self.assertEqual(sr["blocked_by"], "inactive_dlc_folder")
            self.assertEqual(sr["equivalent_tech"], "early_transport_plane")
            self.assertTrue(sr["equivalent_researched"])


if __name__ == "__main__":
    unittest.main()
