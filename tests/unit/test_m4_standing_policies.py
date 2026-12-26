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

    def test_review_regressions_building_dict_max_dockyards_xor_and_realtime_cables(self):
        """回归测试：嵌套 building_types 字典、max_dockyards 缩步、已研/在研 XOR 互斥、实时模式密电透传。"""
        from arena.agent import BrainDecision, CountryAgent
        from arena.clocks import RealtimeAsyncDriver
        import time as _time

        # 1) max_dockyards 键名识别（重巡实机返回 max_dockyards=5 而非 line_cap）
        naval_lines = [
            {"index": 0, "equipment": "ship_hull_cruiser_2", "factories": 4, "max_dockyards": 5, "class": "CNavalProductionLine"},
            {"index": 1, "equipment": "convoy_1", "factories": 8, "max_dockyards": 15, "class": "CNavalProductionLine"},
        ]
        nav_plan = plan_factory_overflow(
            naval_lines, 3, is_naval=True, policy=FactoryOverflowPolicy(dock_weights={"cruiser": 0.9, "convoy": 0.1})
        )
        by_idx = {x["line_index"]: x["delta"] for x in nav_plan}
        self.assertEqual(by_idx[0], 1)
        self.assertEqual(by_idx[1], 2)

        # 2) 已研与在研槽位 XOR 互斥拦截
        slots = [
            {"slot": 0, "slot_busy": True, "researching": "mobile_warfare"},
            {"slot": 1, "slot_busy": False, "researching": None},
        ]
        avail = [
            {"key": "dispersed_industry", "ahead_years": 0.0, "cost_days": 120, "categories": ["industry"], "xor": ["concentrated_industry"], "score": 2000},
            {"key": "superior_firepower", "ahead_years": 0.0, "cost_days": 120, "categories": ["land_doctrine"], "xor": ["mobile_warfare"], "score": 1900},
            {"key": "electronic_mechanical_engineering", "ahead_years": 0.0, "cost_days": 120, "categories": ["electronics"], "xor": [], "score": 1000},
        ]
        picks = plan_research_assignments(slots, avail, existing_techs=["concentrated_industry"])
        self.assertEqual(len(picks), 1)
        self.assertEqual(picks[0]["tech_key"], "electronic_mechanical_engineering")

        # 3) building_types() 嵌套字典解析 + 步长 5 遇拒自动缩步为 1 + resources(include_trade=False)
        res_kwargs_seen = []
        steps_seen = []

        class _StepBridge:
            image_base = 0x7FF700000000

            def set_ai_mask(self, ptr, mask):
                return {"ok": True}

            def clear_all_ai_masks(self):
                return {"ok": True}

            def dispatch_command_spec(self, spec, **kwargs):
                fw = kwargs.get("field_writes") or []
                if spec.cls == "CAddProductionLineFactoriesCommand":
                    delta = next(v for off, _fmt, v in fw if off == 0x30)
                    steps_seen.append(delta)
                    if delta > 1:
                        return {"ok": False, "aborted_reason": "can_execute_false"}
                return {"ok": True, "elapsed_us": 25, "frame_seq": 1}

        class _LiveShapedGame:
            def player_tag(self):
                return "GER"

            def date_raw(self):
                return 17010000

            def date(self):
                return {"raw": 17010000, "text": "1942.06.01.01"}

            def _c(self, tag):
                return SimpleNamespace(tag=tag.upper(), tag_id=3, ptr=0x20000, summary=lambda: {"civilian_factories": 50, "military_factories": 50})

            def states(self, tag):
                return [{"id": 219}]

            def divisions(self, tag):
                return {"total": 100}

            def wars(self, tag):
                return {"at_war": False, "enemies": []}

            def construction_queue(self, tag):
                return []

            def building_types(self):
                return {"synthetic_refinery": {"id": 19999, "name": "炼油厂", "province_level": False}}

            def factory_allocation(self, tag):
                return {"military_idle": 3, "naval_idle": 0}

            def production_lines(self, tag):
                return [{"index": 0, "equipment": "fighter_equipment_2", "factories": 10, "class": "CMilitaryProductionLine"}]

            def production_line_handle(self, tag, idx):
                return (77 << 32) | 56

            def resources(self, tag, *, include_trade=True, include_ledger=False):
                res_kwargs_seen.append((include_trade, include_ledger))
                return {"shortages": {}}

        prof = make_minimal_profile(
            anchors={"FN_POST": {"value": 0x22C4250}, "VT_BUILDING_REF": {"value": 0x3100000}},
            commands={
                "CAddConstructionCommand": {"vt": 0x3200100, "size": 0x58, "can_execute": 0x1100200},
                "CAddProductionLineFactoriesCommand": {"vt": 0x3200200, "size": 56, "can_execute": 0x1100300},
            },
        )
        ex = FastIntentExecutor(_LiveShapedGame(), _StepBridge(), prof)
        bb = IntentBlackboard("SOV")
        bb.publish([make_intent("SOV", "queue_construction", {"building": "synthetic_refinery"}, issued_date_raw=100)])
        reps = ex.flush_blackboard(bb, current_date_raw=100)
        self.assertEqual(reps[0]["status"], "executed")
        self.assertEqual(reps[0]["detail"]["building_type_id"], 19999)
        self.assertEqual(res_kwargs_seen, [(False, True)])
        self.assertEqual(steps_seen, [3, 1, 1, 1])  # 首次步长 3 遇拒后自动缩步为 1×3 打满

        # 4) RealtimeAsyncDriver 必须透传 diplomatic_messages
        class _Clock:
            def is_paused(self):
                return False

            def set_paused(self, _p):
                raise AssertionError("realtime mode must never pause")

            def date_raw(self):
                return 17010000

        ag = CountryAgent(
            "SOV",
            lambda _v: BrainDecision(
                intents=[],
                thought_summary="实时发报",
                diplomatic_messages=[{"to": "USA", "content": "实时秘密电报"}],
            ),
        )
        rt = RealtimeAsyncDriver(_LiveShapedGame(), _StepBridge(), ex, [ag], pause_ctrl=_Clock())
        try:
            rt.step_once_nonblocking()
            _time.sleep(0.05)
            rep2 = rt.step_once_nonblocking()
            sov_done = rep2["completed_slow_brains"].get("SOV") or {}
            self.assertTrue(sov_done.get("ok"))
            self.assertEqual(sov_done.get("diplomatic_messages"), [{"to": "USA", "content": "实时秘密电报"}])
            self.assertIn("think_ms", sov_done)
        finally:
            rt.stop(clear_masks=False)


if __name__ == "__main__":
    unittest.main()
