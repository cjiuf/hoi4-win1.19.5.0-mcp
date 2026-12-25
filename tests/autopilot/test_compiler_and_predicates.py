# -*- coding: utf-8 -*-
"""Autopilot 谓词树、策略注册表、编译器干跑校验与阶段机离线单测。"""
from __future__ import annotations

import os
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if not sys.path or sys.path[0] != _ROOT:
    if _ROOT in sys.path:
        sys.path.remove(_ROOT)
    sys.path.insert(0, _ROOT)

from tests.autopilot._fixtures import AP, AutopilotTestBase  # noqa: E402


class TestAutopilotCompilerAndPredicates(AutopilotTestBase):
    """覆盖谓词树求值、策略注册表、不可关闭内核地板、干跑校验与阶段机。"""

    # 1. 显式谓词树语法与求值
    def test_predicate_tree_rejects_implicit_and_or_and_evaluates_correctly(self):
        errs, _ = AP.validate_predicate({"date_ge": [1937, 10], "or_civ_ge": 70})
        self.assertTrue(any("禁止" in e or "隐式" in e for e in errs), errs)

        errs2, _ = AP.validate_predicate({"date_ge": [1937, 10], "civ_ge": 70})
        self.assertTrue(any("并列键" in e for e in errs2), errs2)

        errs3, _ = AP.validate_predicate({"war_support_ge": 50})
        self.assertTrue(any("0.0..1.0" in e for e in errs3), errs3)

        # 合法嵌套谓词树 + world_tension 不可观测显式警告
        pred = {
            "any": [
                {"all": [{"date_ge": [1937, 10]}, {"civ_ge": 70}]},
                {"world_tension_ge": 0.25},
                {"at_war": True},
            ]
        }
        errs4, warns4 = AP.validate_predicate(pred, observable_tension=False)
        self.assertEqual(errs4, [])
        self.assertTrue(any("world_tension_ge" in w for w in warns4), warns4)

        ctx = {"date_ymd": (1937, 11, 1), "civ_total": 60, "at_war": False, "world_tension": None}
        self.assertFalse(AP.eval_predicate(pred, ctx))
        ctx["civ_total"] = 70
        self.assertTrue(AP.eval_predicate(pred, ctx))
        ctx["civ_total"] = 50
        ctx["at_war"] = True
        self.assertTrue(AP.eval_predicate(pred, ctx))

    # 2. Strategy Registry 与拒绝裸布尔/旧隐式字段
    def test_strategy_registry_and_bare_bool_rejection(self):
        cat = AP.strategy_catalog()
        self.assertTrue(cat["ok"])
        self.assertIn("construction_state", cat["strategies"])
        self.assertIn("infra_then_slots", cat["strategies"]["construction_state"])
        self.assertIn("formula", cat["strategies"]["construction_state"]["infra_then_slots"])

        bad = AP.compile_profile(self.g, {
            "construction": {"state_order": "max_infra"},
            "production": {"auto_upgrade_max_payback_days": 45},
            "divisions": {"auto_assign_general": True, "split_by_role": True},
        })
        self.assertFalse(bad["ok"])
        joined = "\n".join(bad["errors"])
        self.assertIn("state_order", joined)
        self.assertIn("auto_upgrade_max_payback_days", joined)
        self.assertIn("auto_assign_general", joined)
        self.assertIn("split_by_role", joined)

    # 3. 不可关闭的 Kernel Floor 强校验
    def test_kernel_floor_cannot_be_disabled(self):
        for bad_prof in (
            {"disable_kernel_floor": True},
            {"kernel_floor": {"wargoal_or_cb": False}},
            {"kernel_floor": {"max_autopilot_days": 0}},
            {"kernel_floor": {"heartbeat_days": False}},
            {"interrupts_extra": {"wargoal_or_cb": False}},
        ):
            r = AP.set_standing_orders(self.g, bad_prof)
            self.assertFalse(r["ok"], f"应当拒绝关闭地板: {bad_prof}")
            self.assertEqual(r["blocked_by"], "compile_failed")

    # 4. 三段式 compile(dry_run)：错别字 / XOR / 不可逆国策 / PP 曲线 / 选州策略差异
    def test_compile_dry_run_catches_typos_xor_irreversible_and_projects_pp(self):
        bad = AP.compile_profile(self.g, {
            "focus": {"queue": ["GER_typo_nonexistent", "GER_oppose_hitler"]},
            "research": {"queue": ["concentrated_industry", "dispersed_industry", "fake_tech_xyz"]},
            "pp_policy": {"agenda": [{"kind": "law", "key": "nonexistent_law_999"}]},
        })
        self.assertFalse(bad["ok"])
        msg = "\n".join(bad["errors"])
        self.assertIn("GER_typo_nonexistent", msg)
        self.assertIn("GER_oppose_hitler", msg)
        self.assertIn("XOR", msg)
        self.assertIn("fake_tech_xyz", msg)
        self.assertIn("nonexistent_law_999", msg)

        # 合法 dry_run：比较 infra_then_slots 与 max_free_slots 选州差异 + PP 预测
        good_infra = AP.set_standing_orders(self.g, {
            "name": "GER_opening",
            "construction": {
                "state_strategy": {"strategy": "infra_then_slots", "params": {"min_slots": 1}},
                "rules": [{"building": "industrial_complex", "when": {"always": True}}],
            },
            "pp_policy": {
                "reserve_pp": 55,
                "agenda": [
                    {"kind": "advisor", "key": "GER_martin_bormann"},
                    {"kind": "law", "key": "war_economy"},
                ],
            },
        }, dry_run=True)
        self.assertTrue(good_infra["ok"], good_infra)
        self.assertFalse(good_infra["activated"])
        self.assertFalse(AP.is_active(self.g))
        # Brandenburg(64) infra=5 slots=3 应排在 Hannover(59) infra=3 slots=7 之前，满槽 99 应被跳过
        top_ids = [s["state"] for s in good_infra["preview"]["construction_preview"]["top_states"]]
        self.assertEqual(top_ids[0], 64)
        self.assertNotIn(99, top_ids)
        self.assertEqual(good_infra["preview"]["pp_projection"]["total_agenda_cost"], 300)

        good_slots = AP.compile_profile(self.g, {
            "construction": {
                "state_strategy": {"strategy": "max_free_slots", "params": {"min_slots": 1}},
                "rules": [{"building": "industrial_complex", "when": {"always": True}}],
            },
        })
        self.assertTrue(good_slots["ok"])
        top_slots = [s["state"] for s in good_slots["preview"]["construction_preview"]["top_states"]]
        self.assertEqual(top_slots[0], 59)  # Hannover slots_free=7 第一

    # 5. 阶段机 + sticky=True 永不回退
    def test_phase_machine_and_sticky_no_rollback(self):
        self.g.ymd = (1938, 6, 1)
        prof = {
            "name": "multi_phase",
            "phases": [
                {"name": "peace", "enter_when": {"always": True}, "sticky": False, "profile": {}},
                {"name": "prewar", "enter_when": {"date_ge": [1938, 9]}, "sticky": False, "profile": {}},
                {"name": "war", "enter_when": {"at_war": True}, "sticky": True, "profile": {}},
            ],
        }
        r = AP.set_standing_orders(self.g, prof)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["active_phase"], "peace")

        self.g.ymd = (1938, 10, 1)
        t1 = AP.run_tick(self.g)
        self.assertEqual(t1["phase"], "prewar")
        self.assertTrue(t1["phase_changed"])

        self.g.enemies = ["POL"]
        t2 = AP.run_tick(self.g)
        self.assertEqual(t2["phase"], "war")

        # 和平后 at_war=False，但 war 阶段标记 sticky=True -> 绝不回滚
        self.g.enemies = []
        t3 = AP.run_tick(self.g)
        self.assertEqual(t3["phase"], "war")

    # 6. P1-1: construction.queue[] 严格校验白名单与 when/until 显式谓词树
    def test_p1_1_construction_queue_validates_predicates_and_rejects_unknown_keys(self):
        # 复现 T3：queue 项携带禁止的隐式 or_* 键必须报错拒绝
        bad_or = AP.compile_profile(self.g, {
            "construction": {
                "queue": [{
                    "building": "industrial_complex",
                    "count": 2,
                    "until": {"date_ge": [1937, 10], "or_at_war": True, "or_civ_ge": 70},
                }],
            },
        })
        self.assertFalse(bad_or["ok"])
        self.assertTrue(any("隐式" in e or "禁止" in e for e in bad_or["errors"]), bad_or["errors"])

        # queue 项未知拼写键必须报错拒绝
        bad_key = AP.compile_profile(self.g, {
            "construction": {"queue": [{"building": "industrial_complex", "counts": 2}]},
        })
        self.assertFalse(bad_key["ok"])
        self.assertTrue(any("counts" in e for e in bad_key["errors"]), bad_key["errors"])

        # 合法显式 until 谓词真实生效：civ >= 30 时跳过民工直接排军工
        self.g.civ = 35
        self.g.const_queue = []
        ok_q = AP.set_standing_orders(self.g, {
            "construction": {
                "target_queue_len": 2,
                "queue": [
                    {"building": "industrial_complex", "count": 4, "until": {"civ_ge": 30}},
                    {"building": "arms_factory", "count": 2},
                ],
            },
        })
        self.assertTrue(ok_q["ok"], ok_q)
        AP.run_tick(self.g)
        self.assertEqual(len(self.g.const_queue), 2)
        self.assertTrue(all(x["building"] == "arms_factory" for x in self.g.const_queue))

    # 7. P1-2: 既有建造队列交互（不盲撑爆 target_queue_len + count_existing_in_queue 抵扣）
    def test_p1_2_construction_count_existing_in_queue_and_queue_full_warning(self):
        # 模拟实测存档：玩家已排 6 座民工
        self.g.const_queue = [
            {"index": i, "state": 59, "building": "industrial_complex", "factories": 15 if i == 0 else 0}
            for i in range(6)
        ]
        # 默认 count_existing_in_queue=False：编译期明确给出两条提示且不把队列撑爆到 6+6
        c_def = AP.compile_profile(self.g, {
            "construction": {
                "target_queue_len": 6,
                "queue": [
                    {"building": "industrial_complex", "count": 4},
                    {"building": "arms_factory", "count": 2},
                ],
            },
        })
        self.assertTrue(c_def["ok"])
        wtxt = "\n".join(c_def["warnings"])
        self.assertIn("target_queue_len=6", wtxt)
        self.assertIn("count_existing_in_queue=true", wtxt)
        self.assertEqual(c_def["preview"]["construction_preview"]["will_add_now"], [])

        # 显式 count_existing_in_queue=True：6 座已有民工自动抵扣 4 座民工配额；腾出 1 个空位后立刻排军工
        ok_ex = AP.set_standing_orders(self.g, {
            "construction": {
                "target_queue_len": 6,
                "count_existing_in_queue": True,
                "queue": [
                    {"building": "industrial_complex", "count": 4},
                    {"building": "arms_factory", "count": 2},
                ],
            },
        })
        self.assertTrue(ok_ex["ok"], ok_ex)
        self.assertEqual(ok_ex["preview"]["construction_preview"]["next_building"], "arms_factory")
        # 模拟 1 座民工完工，队列降为 5
        self.g.const_queue.pop(0)
        AP.run_tick(self.g)
        self.assertEqual(len(self.g.const_queue), 6)
        self.assertEqual(self.g.const_queue[-1]["building"], "arms_factory")

    # 8. P2-1: 单一真源 preview 与真实 dry-run tick 严格一致 + 在研科技 XOR 编译期拦截
    def test_p2_1_preview_matches_dry_run_tick_single_source_of_truth(self):
        # 槽 0 正在研究 concentrated_industry，队列塞入互斥的 dispersed_industry -> 编译期直接拦截
        self.g.slots = [
            {"slot": 0, "researching": "concentrated_industry", "slot_busy": True, "slot_done": False},
            {"slot": 1, "researching": None, "slot_busy": False, "slot_done": False},
        ]
        bad_xor = AP.compile_profile(self.g, {
            "research": {"queue": ["dispersed_industry"]},
        })
        self.assertFalse(bad_xor["ok"])
        self.assertTrue(any("XOR" in e for e in bad_xor["errors"]), bad_xor["errors"])

        # focus 仅配 tier_score 回落（must/queue 为空）+ research 队列仅有 1939 超前科技且 fallback=none：
        # preview 必须真实预告 tier_score 选出的国策，并诚实报告 research 无法填槽
        comp = AP.compile_profile(self.g, {
            "focus": {"fallback": "tier_score"},
            "research": {"queue": ["advanced_machine_tools"], "max_ahead_years": 0.5, "fallback_strategy": "none"},
        })
        self.assertTrue(comp["ok"], comp)
        self.assertEqual(comp["preview"]["focus_preview"]["next_planned"], ["GER_remilitarize_the_rhineland"])
        self.assertEqual(comp["preview"]["research_preview"]["next_planned"], [])
        self.assertTrue(comp["preview"]["research_preview"]["blocked_or_wake"])
        # 激活后再跑 dry_run tick，动作清单与编译期 preview.next_tick_actions 完全一致
        AP.set_standing_orders(self.g, {
            "focus": {"fallback": "tier_score"},
            "research": {"queue": ["advanced_machine_tools"], "max_ahead_years": 0.5, "fallback_strategy": "none"},
        })
        tk_dry = AP.run_tick(self.g, dry_run=True)
        self.assertEqual(tk_dry["actions"], comp["preview"]["next_tick_actions"])

    # 9. P2-2: reserve_pp > pp_now 编译告警 + 正常攒 PP 不误醒 + 负/零 PP 日增才熔断 + >2000 硬拒
    def test_p2_2_pp_reserve_warning_and_stalled_nonpositive_gain_wake(self):
        # cost(150) + reserve_pp(1900) > 2000 -> 数学上永不可买，编译直接拒绝
        bad_cap = AP.compile_profile(self.g, {
            "pp_policy": {
                "reserve_pp": 1900,
                "agenda": [{"kind": "law", "key": "war_economy"}],
            },
        })
        self.assertFalse(bad_cap["ok"])
        self.assertTrue(any("2000" in e for e in bad_cap["errors"]), bad_cap["errors"])

        # reserve_pp=400 > pp=338：编译期给清晰 warning（含预计等待天数），运行期正常攒钱绝不误醒
        self.g.pp = 338.0
        self.g.pp_daily = 1.5
        prof = {
            "pp_policy": {
                "reserve_pp": 400,
                "agenda": [{"kind": "advisor", "key": "GER_martin_bormann"}],
            },
        }
        c = AP.compile_profile(self.g, prof)
        self.assertTrue(c["ok"])
        self.assertTrue(any("reserve_pp=400" in w and "天" in w for w in c["warnings"]), c["warnings"])

        AP.set_standing_orders(self.g, prof)
        for _ in range(5):
            self.g.advance_days(1)
            self.g.pp += 1.5
            tk = AP.run_tick(self.g)
            self.assertFalse(tk["should_wake"])

        # 若政治点日增跌到 <= 0（停滞/负增长）导致永不可能攒够 -> 立刻触发 interrupt_extra:pp_stalled 唤醒
        self.g.pp_daily = -0.2
        tk_stalled = AP.run_tick(self.g)
        self.assertTrue(any(w["floor"] == "interrupt_extra:pp_stalled" for w in tk_stalled["wake_triggers"]))

    # 10. P3-1: interrupts_extra 与各子系统未知键一律硬拒
    def test_p3_1_unknown_keys_rejected_across_interrupts_extra_and_subsystems(self):
        bad = AP.compile_profile(self.g, {
            "kernel_floor": {"max_days_typo": 90},
            "interrupts_extra": {"on_wargoal_or_cb": True},
            "focus": {"bad_focus_field": 1},
            "pp_policy": {"agenda": [{"kind": "law", "key": "war_economy", "bad_item_key": 1}]},
        })
        self.assertFalse(bad["ok"])
        msg = "\n".join(bad["errors"])
        self.assertIn("max_days_typo", msg)
        self.assertIn("on_wargoal_or_cb", msg)
        self.assertIn("bad_focus_field", msg)
        self.assertIn("bad_item_key", msg)

    # 11. E5: tier_preference 排除 S0_snowball 编译硬拦截 + allow_skip_snowball 显式放行与告警
    def test_e5_tier_preference_blocks_dropping_s0_snowball_unless_explicit(self):
        bad = AP.compile_profile(self.g, {
            "focus": {
                "fallback": "tier_score",
                "tier_preference": ["S0_playbook", "S_historical"],
            },
        })
        self.assertFalse(bad["ok"])
        self.assertTrue(any("S0_snowball" in e for e in bad["errors"]), bad["errors"])

        ok_skip = AP.compile_profile(self.g, {
            "focus": {
                "fallback": "tier_score",
                "tier_preference": ["S0_playbook", "S_historical"],
                "allow_skip_snowball": True,
            },
        })
        self.assertTrue(ok_skip["ok"], ok_skip)
        self.assertTrue(any("S0_snowball" in w for w in ok_skip["warnings"]), ok_skip["warnings"])

    # 12. 2026-11-26 实测 B3: compile_profile 对列表字段传裸布尔返回结构化报错而非裸 TypeError
    def test_20261126_b3_compile_profile_rejects_bool_in_list_fields(self):
        res = AP.compile_profile(self.g, {
            "xp_policy": {
                "army_template_upgrades": True,
                "doctrines": False,
            },
            "pp_policy": {"agenda": True},
            "construction": {"queue": True, "rules": 123},
            "focus": {"must": True, "queue": "GER_rhineland"},
            "research": {"queue": True},
        })
        self.assertFalse(res["ok"])
        errs_joined = "\n".join(res["errors"])
        for field in (
            "xp_policy.army_template_upgrades",
            "xp_policy.doctrines",
            "pp_policy.agenda",
            "construction.queue",
            "construction.rules",
            "focus.must",
            "focus.queue",
            "research.queue",
        ):
            self.assertIn(field, errs_joined, f"missing structured error for {field}: {res['errors']}")


if __name__ == "__main__":
    unittest.main()
