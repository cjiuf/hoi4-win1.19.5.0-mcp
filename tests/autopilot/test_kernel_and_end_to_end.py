# -*- coding: utf-8 -*-
"""Autopilot 内核熔断、心跳签收、TurnLoop/TurnEngine 端到端与读档连续性单测。"""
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

from tests.autopilot._fixtures import AP, RD, TE, TL, AutopilotTestBase  # noqa: E402


class TestAutopilotKernelAndEndToEnd(AutopilotTestBase):
    """覆盖内核熔断地板、心跳签收续跑、TurnLoop/TurnEngine 端到端与读档连续性。"""

    # 1. 内核熔断地板运行时验证：PP 击穿 / 外部法案变动 / 心跳 / 硬上限 / no_progress
    def test_kernel_floor_runtime_triggers(self):
        r = AP.set_standing_orders(self.g, {
            "kernel_floor": {"max_autopilot_days": 60, "heartbeat_days": 30, "no_progress_limit": 3},
            "pp_policy": {"reserve_pp": 55},
        })
        self.assertTrue(r["ok"])

        # (a) PP 预算被外部事件击穿
        self.g.pp = 30.0
        tk_pp = AP.run_tick(self.g)
        self.assertTrue(any(t["floor"] == "pp_reserve_breach" for t in tk_pp["wake_triggers"]))
        self.g.pp = 120.0
        AP.run_tick(self.g)  # 恢复基准

        # (b) 外部事件强行改经济法案 -> external_law_or_regime_change
        self.g.active_ideas = ["civilian_economy", "limited_conscription", "export_focus"]
        tk_law = AP.run_tick(self.g)
        self.assertTrue(any(t["floor"] == "external_law_or_regime_change" for t in tk_law["wake_triggers"]))
        # 还原并切到心跳测试
        self.g.active_ideas = ["partial_economic_mobilisation", "limited_conscription", "export_focus"]

        # (c) 强制心跳 heartbeat_days = 30
        self.g.advance_days(30)
        tk_hb = AP.run_tick(self.g)
        self.assertTrue(any(t["floor"] == "heartbeat_days" for t in tk_hb["wake_triggers"]))
        # 模型确认接管后重置心跳，但总上限 max_autopilot_days=60 不重置
        AP.acknowledge_wakeup(self.g)
        self.g.advance_days(30)
        tk_max = AP.run_tick(self.g)
        self.assertTrue(any(t["floor"] == "max_autopilot_days" for t in tk_max["wake_triggers"]))

        # (d) no_progress：连续 3 次尝试选国策均失败且状态零变化 -> 熔断
        AP.set_standing_orders(self.g, {
            "kernel_floor": {"no_progress_limit": 3},
            "focus": {"queue": ["GER_remilitarize_the_rhineland"]},
        })
        self.g.fail_focus_set = True
        self.assertFalse(any(t["floor"] == "no_progress" for t in AP.run_tick(self.g)["wake_triggers"]))
        self.assertFalse(any(t["floor"] == "no_progress" for t in AP.run_tick(self.g)["wake_triggers"]))
        tk_np = AP.run_tick(self.g)
        self.assertTrue(any(t["floor"] == "no_progress" for t in tk_np["wake_triggers"]))

    # 2. TurnLoop + TurnEngine 端到端集成（自动消化常规事项 + CB 第一帧停表）
    def test_turnloop_and_turnengine_end_to_end_autopilot_and_cb_interrupt(self):
        # 通过 Plan DSL set_standing_orders 激活
        plan = {
            "actions": [{
                "op": "set_standing_orders",
                "args": {
                    "profile": {
                        "name": "GER_e2e",
                        "focus": {"queue": ["GER_remilitarize_the_rhineland", "GER_the_four_year_plan"]},
                        "research": {"queue": ["basic_machine_tools", "construction1"]},
                    }
                },
            }]
        }
        res_plan = TE.execute_plan(self.g, plan)
        self.assertTrue(res_plan["ok"], res_plan)
        self.assertTrue(AP.is_active(self.g))

        # 通过 hoi4_inspect 查询 3 个新增 topic 与增强的 research_available
        insp = TE.inspect_topics(self.g, [
            {"topic": "autopilot"},
            {"topic": "strategy_catalog", "filter": "construction_state"},
            {"topic": "idea_catalog", "slot": "economy"},
        ])
        self.assertTrue(insp["ok"])
        self.assertTrue(insp["results"][0]["data"]["active"])
        self.assertIn("infra_then_slots", insp["results"][1]["data"]["strategies"])
        self.assertTrue(any(x["key"] == "war_economy" for x in insp["results"][2]["data"]["items"]))

        insp_r = TE.inspect_topics(self.g, [{"topic": "research_available"}])
        self.assertTrue(insp_r["ok"])
        self.assertIn("details", insp_r["results"][0]["data"])
        self.assertIn("start_year", insp_r["results"][0]["data"]["details"][0])

        # 简报中渲染 Standing Orders 摘要
        br = TE.build_turn_brief(self.g)
        self.assertIn("自动驾驶 (Standing Orders)", br["markdown"])

        # TurnLoop.wait(autopilot=True, fast_forward=True)：
        # - 开跑前 autopilot 自动点掉第 1 个国策与 2 个科研槽并安全提速解暂停；
        # - 第 1 步模拟第 1 个国策完成 -> autopilot 静默切第 2 个国策，绝不打断等待；
        # - 第 2 步模拟对 POL 的 CB 就绪 -> Kernel Floor 立刻强制停表唤醒
        step_n = [0]

        def _fake_sleep(_s):
            step_n[0] += 1
            self.g.advance_days(2)
            if step_n[0] == 1:
                self.g.done_focuses.add("GER_remilitarize_the_rhineland")
                self.g.cur_focus = None
            elif step_n[0] == 2:
                self.g.wargoals = [{"target_tag": "POL", "wargoal": "take_state"}]

        with mock.patch("time.sleep", side_effect=_fake_sleep), \
             mock.patch.object(RD, "check_unpause_gate", return_value=None), \
             mock.patch.object(RD, "evaluate", return_value={"has_blocking": False, "blocking": []}):
            tl = TL.TurnLoop(self.g, poll=0.01)
            w = tl.wait(max_days=60, timeout_seconds=10, pause_on_wake=False,
                        respect_red_dots=True, autopilot=True, fast_forward=True)

        self.assertEqual(self.g.speed, 3)  # fast_forward 安全提速至 speed=3 (UI 4 速)
        self.assertEqual(self.g.cur_focus, "GER_the_four_year_plan")  # 自动切了第 2 个国策且未提前醒
        self.assertEqual(step_n[0], 2)  # 第 1 步未被打断，第 2 步 CB 一出立刻醒
        self.assertTrue(w.get("wargoal_woke"))
        self.assertTrue(w.get("paused"))
        self.assertIn("autopilot", w)
        self.assertGreaterEqual(w["autopilot"]["actions_taken"], 4)

    # 3. 读旧档/日期倒退自动作废旧 Standing Orders
    def test_session_continuity_auto_deactivates_on_save_backjump(self):
        self.g.ymd = (1937, 6, 1)
        AP.set_standing_orders(self.g, {"name": "old_save_orders"})
        self.assertTrue(AP.is_active(self.g))

        # 模拟玩家读回 1936.01.01 旧档
        self.g.ymd = (1936, 1, 1)
        self.assertFalse(AP.is_active(self.g))
        self.assertFalse(AP.status(self.g)["active"])

    # 4. E2: 心跳与上限可通过 Plan DSL ack_autopilot / autopilot_tick(ack=true) 免前台只读签收解锁
    def test_e2_ack_autopilot_unlocks_heartbeat_and_extend_max_days(self):
        AP.set_standing_orders(self.g, {
            "kernel_floor": {"max_autopilot_days": 60, "heartbeat_days": 30},
        })
        self.g.advance_days(31)
        tk_hb = AP.run_tick(self.g)
        self.assertTrue(any(w["floor"] == "heartbeat_days" for w in tk_hb["wake_triggers"]))

        # 通过 Plan DSL ack_autopilot 签收（0 注入，免前台）
        ack_plan = TE.execute_plan(self.g, {
            "actions": [{"op": "ack_autopilot", "args": {"reason": "巡检无异常，继续巡航"}}],
        })
        self.assertTrue(ack_plan["ok"], ack_plan)
        self.assertTrue(ack_plan["results"][0]["raw"]["acked"])

        # 签收后心跳不再卡死
        tk_after = AP.run_tick(self.g)
        self.assertFalse(any(w["floor"] == "heartbeat_days" for w in tk_after["wake_triggers"]))

        # 推进到 max_autopilot_days 后用 autopilot_tick(ack=true, extend_max_days=true) 续跑一轮
        self.g.advance_days(30)
        tk_max = AP.run_tick(self.g)
        self.assertTrue(any(w["floor"] == "max_autopilot_days" for w in tk_max["wake_triggers"]))
        ext_plan = TE.execute_plan(self.g, {
            "actions": [{"op": "autopilot_tick", "args": {"ack": True, "extend_max_days": True, "reason": "续跑至1938"}}],
        })
        self.assertTrue(ext_plan["ok"], ext_plan)
        self.assertTrue(ext_plan["results"][0]["raw"]["extended_max_days"])
        tk_ext = AP.run_tick(self.g)
        self.assertFalse(any(w["floor"] == "max_autopilot_days" for w in tk_ext["wake_triggers"]))


if __name__ == "__main__":
    unittest.main()
