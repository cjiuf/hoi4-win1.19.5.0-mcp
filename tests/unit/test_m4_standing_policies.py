# -*- coding: utf-8 -*-
"""M4 离线单测：溢出产能 3 层优先级、空科研槽自动续研、LLM 实战修补（防偷改速度 & reasoning_content）。"""
from __future__ import annotations

import json
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from arena.providers import ModelSpec, build_llm_brain, build_strategy_prompt
from autopilot.fast_executor import FastIntentExecutor
from autopilot.intent import IntentBlackboard, make_intent
from autopilot.standing_policies import (
    FactoryOverflowPolicy,
    ResearchAutoPolicy,
    StandingPolicyStore,
    plan_factory_overflow,
    plan_research_assignments,
)
from tests.fakes import make_minimal_profile


class TestStandingPoliciesLogic(unittest.TestCase):
    def test_factory_overflow_three_tier_priority(self):
        lines = [
            {"index": 0, "equipment": "infantry_equipment_2", "factories": 10, "class": "CMilitaryProductionLine"},
            {"index": 1, "equipment": "fighter_equipment_2", "factories": 10, "class": "CMilitaryProductionLine"},
            {"index": 2, "equipment": "artillery_equipment_2", "factories": 10, "class": "CMilitaryProductionLine"},
        ]
        pol = FactoryOverflowPolicy(
            mil_weights={"fighter": 0.60, "artillery": 0.25, "infantry": 0.15},
            max_per_line=50,
            respect_resources=True,
            deficit_threshold=-100,
        )

        # L1 战备赤字急诊：步枪缺口 -5000，应优先补给步枪线（即使战斗机权重更高）
        p1 = plan_factory_overflow(lines, 4, policy=pol, stockpile_totals={"infantry_equipment_2": -5000})
        self.assertEqual(p1[0]["line_index"], 0)
        self.assertEqual(p1[0]["reason"], "L1_deficit_emergency")
        self.assertEqual(p1[0]["delta"], 4)

        # L2 慢脑权重最大欠配优先：无赤字、无资源短缺，战斗机权重 60% 欠配最大
        p2 = plan_factory_overflow(lines, 5, policy=pol)
        self.assertEqual(p2[0]["line_index"], 1)
        self.assertEqual(p2[0]["reason"], "L2_weight_target")
        self.assertEqual(sum(x["delta"] for x in p2), 5)

        # L3 战略资源防爆顺延：铝严重短缺(-20)，飞机线受阻，溢出厂自动顺延至不缺资源的火炮线
        p3 = plan_factory_overflow(lines, 4, policy=pol, resource_shortages={"aluminium": -20.0})
        self.assertNotIn(1, [x["line_index"] for x in p3])
        self.assertEqual(p3[0]["line_index"], 2)

    def test_naval_dockyard_per_ship_cap(self):
        lines = [
            {"index": 0, "equipment": "ship_hull_heavy_2", "factories": 4, "class": "CNavalProductionLine"},
            {"index": 1, "equipment": "convoy_1", "factories": 10, "class": "CNavalProductionLine"},
        ]
        pol = FactoryOverflowPolicy(dock_weights={"capital": 0.80, "convoy": 0.20})
        plan = plan_factory_overflow(lines, 4, is_naval=True, policy=pol)
        by_idx = {x["line_index"]: x["delta"] for x in plan}
        # 主力舰单线上限 5 坞，因此最多只能再加 1 坞，其余 3 坞自动流向运输船线
        self.assertEqual(by_idx[0], 1)
        self.assertEqual(by_idx[1], 3)

    def test_research_three_tier_priority_and_xor_guard(self):
        slots = [
            {"slot": 0, "slot_busy": True},
            {"slot": 1, "slot_busy": False},
            {"slot": 2, "slot_busy": False},
        ]
        avail = [
            {"key": "concentrated_industry3", "ahead_years": 0.0, "cost_days": 150, "categories": ["industry"], "xor": ["dispersed_industry3"], "score": 1200},
            {"key": "dispersed_industry3", "ahead_years": 0.0, "cost_days": 150, "categories": ["industry"], "xor": ["concentrated_industry3"], "score": 1150},
            {"key": "fighter3", "ahead_years": 2.0, "cost_days": 200, "categories": ["air_equipment"], "xor": [], "score": 1500},
            {"key": "improved_infantry_weapons", "ahead_years": 0.0, "cost_days": 120, "categories": ["infantry_weapons"], "xor": [], "score": 800},
        ]
        pol = ResearchAutoPolicy(
            queue=("concentrated_industry3", "dispersed_industry3"),
            tracks=("air", "infantry"),
            max_ahead_years=0.5,
        )
        picks = plan_research_assignments(slots, avail, pol)
        self.assertEqual(len(picks), 2)
        # 槽 1 选显式队列首项 concentrated_industry3
        self.assertEqual(picks[0], {"slot": 1, "tech_key": "concentrated_industry3", "reason": "L1_explicit_queue"})
        # 槽 2 自动跳过互斥项 dispersed_industry3 及超前 2 年的 fighter3，命中合法步兵科技
        self.assertEqual(picks[1], {"slot": 2, "tech_key": "improved_infantry_weapons", "reason": "L2_track_scored"})

        # 全部超前时触发 L3 零空转兜底
        all_ahead = [{"key": "jet_fighter", "ahead_years": 3.0, "cost_days": 180, "categories": ["air"], "xor": [], "score": 500}]
        fb = plan_research_assignments([{"slot": 0, "slot_busy": False}], all_ahead, pol)
        self.assertEqual(fb, [{"slot": 0, "tech_key": "jet_fighter", "reason": "L3_zero_idle_fallback"}])


class TestFastExecutorPoliciesAndLLMFixes(unittest.TestCase):
    def test_fast_executor_runs_standing_policies_and_dispatches_h1(self):
        dispatched = []

        class _FakeBridge:
            image_base = 0x7FF700000000

            def dispatch_command_spec(self, spec, **kwargs):
                dispatched.append((spec.cls, kwargs.get("field_writes")))
                return {"ok": True, "elapsed_us": 40, "frame_seq": len(dispatched)}

        class _FakeGame:
            def _c(self, tag):
                return SimpleNamespace(tag=tag.upper(), tag_id=1, ptr=0x10000)

            def factory_allocation(self, tag):
                return {"military_idle": 7, "naval_idle": 0}

            def production_lines(self, tag):
                return [{"index": 0, "equipment": "fighter_equipment_2", "factories": 10, "class": "CMilitaryProductionLine"}]

            def production_line_handle(self, tag, idx):
                return (99 << 32) | 56

            def research_slots(self, tag):
                return [{"slot": 2, "slot_busy": False}]

            def available_research_detailed(self, tag):
                return [{"key": "computing_machine", "ahead_years": 0.0, "cost_days": 140, "categories": ["electronics"], "xor": [], "score": 1000}]

            def tech_template_ptr(self, key):
                return 0x1DB40001000 if key == "computing_machine" else 0

        profile = make_minimal_profile(
            anchors={"FN_POST": {"value": 0x22C4250}, "VT_BUILDING_REF": {"value": 0x3100000}},
            commands={
                "CAddProductionLineFactoriesCommand": {"vt": 0x3200200, "size": 56, "can_execute": 0x1100300},
                "CSetResearchCommand": {"vt": 0x3200300, "size": 64, "can_execute": 0x1100400},
            },
        )
        store = StandingPolicyStore()
        ex = FastIntentExecutor(_FakeGame(), _FakeBridge(), profile, policy_store=store)
        bb = IntentBlackboard("GER")
        bb.publish([
            make_intent("GER", "set_factory_policy", {"mil_weights": {"fighter": 1.0}, "max_per_line": 40}, issued_date_raw=100),
            make_intent("GER", "set_research_policy", {"queue": ["computing_machine"]}, issued_date_raw=100),
        ])
        reps = ex.flush_blackboard(bb, current_date_raw=100)
        kinds = [r["kind"] for r in reps]
        self.assertIn("set_factory_policy", kinds)
        self.assertIn("set_research_policy", kinds)
        self.assertEqual(kinds.count("auto_factory_overflow"), 2)  # 7 厂分 5 + 2 两步单帧落令
        self.assertEqual(kinds.count("auto_research"), 1)
        self.assertEqual(dispatched[0][0], "CAddProductionLineFactoriesCommand")
        self.assertEqual(dispatched[-1][0], "CSetResearchCommand")

    def test_prompt_excludes_speed_and_reasoning_content_fallback(self):
        sys_p, _ = build_strategy_prompt({"observer": "SOV", "date": "1942.06.01", "date_raw": 100, "self": {}, "others": {}})
        self.assertNotIn("set_game_speed", sys_p)
        self.assertIn("set_factory_policy", sys_p)
        self.assertIn("set_research_policy", sys_p)

        def fake_post(url, headers, body, timeout_s):
            payload = json.dumps({"thought_summary": "来自思考链兜底", "intents": []}, ensure_ascii=False)
            return {"choices": [{"message": {"content": "", "reasoning_content": payload}}]}

        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "k"}, clear=False):
            spec = ModelSpec(provider="openai_compat", model="deepseek-r1")
            self.assertGreaterEqual(spec.max_tokens, 2048)
            brain = build_llm_brain("GER", spec, http_post=fake_post)
            dec = brain({"observer": "GER", "date_raw": 100, "self": {}, "others": {}})
            self.assertEqual(dec.thought_summary, "来自思考链兜底")


if __name__ == "__main__":
    unittest.main()
