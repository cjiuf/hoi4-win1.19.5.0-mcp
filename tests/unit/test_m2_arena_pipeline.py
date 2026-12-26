# -*- coding: utf-8 -*-
"""M2 全离线集成单元测试：多国快照 + 战争迷雾 + 耐过期意图 + 快脑落令 + 双时钟驱动。"""
from __future__ import annotations

import os
import sys
import time
import unittest
from types import SimpleNamespace
from typing import Any, Dict, List

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from arena import BrainDecision, CountryAgent, LockstepDriver, RealtimeAsyncDriver
from autopilot.fast_executor import FastIntentExecutor
from autopilot.intent import IntentBlackboard, make_intent
from engine_abi.transport import MINISTER_ALL
from game_model.country_snapshot import collect_multi_country_snapshot, read_consistent
from game_model.fog import FogPolicy, IntelVisibilityFilter
from tests.fakes import make_minimal_profile


class _FakeArenaGame:
    """纯内存多国假游戏后端（含 GER/SOV/USA 三国状态，供离线测试双时钟与迷雾）。"""

    def __init__(self, *, player: str = "USA", start_date_raw: int = 17014801) -> None:
        self._player = player
        self._date_raw = start_date_raw
        self._countries = {
            "GER": SimpleNamespace(tag="GER", tag_id=2, ptr=0x1A000200),
            "SOV": SimpleNamespace(tag="SOV", tag_id=3, ptr=0x1A000300),
            "USA": SimpleNamespace(tag="USA", tag_id=4, ptr=0x1A000400),
        }
        self._states = {
            "GER": [{"id": 64}, {"id": 55}],
            "SOV": [{"id": 219}, {"id": 1004}],
            "USA": [{"id": 361}],
        }
        self._overviews = {
            "GER": {"pp": 120, "cic": 70, "mic": 95, "nav": 20, "manpower": 800000},
            "SOV": {"pp": 85, "cic": 65, "mic": 88, "nav": 12, "manpower": 2400000},
            "USA": {"pp": 200, "cic": 140, "mic": 60, "nav": 45, "manpower": 1500000},
        }
        self._divisions = {"GER": [1] * 140, "SOV": [1] * 180, "USA": [1] * 60}
        self._wars = {"GER": ["SOV"], "SOV": ["GER"], "USA": []}
        self._incoming = {
            "SOV": [{"handle": "0x55AA11", "handle_int": 0x55AA11, "sender": "ENG"}],
        }
        self._events = [{"owner_tag": "SOV", "owner_tag_id": 3, "event_id": "soviet.1"}]

    def player_tag(self) -> str:
        return self._player

    def _c(self, tag: str) -> Any:
        return self._countries[tag.upper()]

    def date_raw(self) -> int:
        return self._date_raw

    def date(self) -> Dict[str, Any]:
        return {"raw": self._date_raw, "text": f"raw:{self._date_raw}"}

    def overview(self, tag: str) -> Dict[str, Any]:
        return dict(self._overviews[tag.upper()])

    def states(self, tag: str) -> List[Dict[str, Any]]:
        return list(self._states[tag.upper()])

    def divisions(self, tag: str) -> List[int]:
        return list(self._divisions[tag.upper()])

    def wars(self, tag: str) -> List[str]:
        return list(self._wars[tag.upper()])

    def construction_queue(self, tag: str) -> List[Dict[str, Any]]:
        return []

    def production_lines(self, tag: str) -> List[Dict[str, Any]]:
        return []

    def current_focus(self, tag: str) -> Dict[str, Any]:
        return {"key": f"{tag}_focus"}

    def incoming_diplomatic_actions(self, tag: str) -> Dict[str, Any]:
        return {"ok": True, "actions": list(self._incoming.get(tag.upper(), []))}

    def pending_events(self, only_player: bool = False) -> List[Dict[str, Any]]:
        return list(self._events)


class _FakePauseCtrl:
    """可编程时钟控制器：解暂停时按每次 date_raw() 步进 24h，并记录全部暂停/解暂停操作。"""

    def __init__(self, game: _FakeArenaGame, *, paused: bool = True, hours_per_poll: int = 24) -> None:
        self.game = game
        self._paused = paused
        self.hours_per_poll = hours_per_poll
        self.pause_calls: List[bool] = []

    def is_paused(self) -> bool:
        return self._paused

    def set_paused(self, paused: bool) -> None:
        self._paused = bool(paused)
        self.pause_calls.append(self._paused)

    def date_raw(self) -> int:
        if not self._paused:
            self.game._date_raw += self.hours_per_poll
        return self.game._date_raw


class _FakeBridgeClient:
    def __init__(self) -> None:
        self.image_base = 0x7FF700000000
        self.masks: Dict[int, int] = {}
        self.dispatched: List[Dict[str, Any]] = []
        self.cleared_count = 0

    def set_ai_mask(self, country_ptr: int, mask: int) -> Dict[str, Any]:
        self.masks[int(country_ptr)] = int(mask)
        return {"ok": True, "active_count": len(self.masks), "h3_skip_count": 10}

    def clear_all_ai_masks(self) -> Dict[str, Any]:
        self.masks.clear()
        self.cleared_count += 1
        return {"ok": True, "active_count": 0}

    def dispatch_command_spec(self, spec: Any, **kwargs: Any) -> Dict[str, Any]:
        self.dispatched.append({"cls": spec.cls, **kwargs})
        return {"ok": True, "elapsed_us": 35, "freed_count": 0, "frame_seq": len(self.dispatched)}


def _arena_profile() -> Dict[str, Any]:
    return make_minimal_profile(
        anchors={
            "FN_POST": {"value": 0x22C4250},
            "VT_BUILDING_REF": {"value": 0x29EE730},
        },
        commands={
            "CAddConstructionCommand": {"vt": 0x2A10000, "size": 0x50, "can_execute": 0x11ECDB0},
            "CIncomingDiplomaticActionActingCommand": {"vt": 0x2A12000, "size": 0x40, "can_execute": 0x11F08A0},
            "CSetNationalFocusCommand": {"vt": 0x2A11000, "size": 0x38, "ctor": 0x11CE000, "can_execute": 0x11F2940},
            "CSetGameSpeedCommand": {"vt": 0x29F3A80, "size": 0x30, "ctor": 0xF84510},
        },
    )


class TestM2ArenaPipeline(unittest.TestCase):
    def test_read_consistent_retries_transient_error_and_drift(self) -> None:
        calls = {"n": 0}

        def _flaky():
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError("concurrent resize")
            if calls["n"] == 2:
                return {"v": 1}
            return {"v": 2}

        res = read_consistent(_flaky, retries=4, retry_delay_s=0.0, signature_fn=lambda d: d["v"])
        self.assertEqual(res, {"v": 2})
        self.assertGreaterEqual(calls["n"], 4)

    def test_multi_country_snapshot_and_fog_of_war_isolation(self) -> None:
        g = _FakeArenaGame()
        world = collect_multi_country_snapshot(g, ["GER", "SOV", "USA"])
        self.assertEqual(world["tags"], ["GER", "SOV", "USA"])
        self.assertEqual(len(world["countries"]["SOV"]["incoming_diplomacy"]), 1)
        self.assertEqual(len(world["countries"]["SOV"]["pending_events"]), 1)

        fog = IntelVisibilityFilter(FogPolicy(mode="realistic", default_enemy_intel=0.35))
        ger_view = fog.filter_world_for(world, "GER")
        self.assertNotIn("country_ptr", ger_view["self"])
        # 敌国 SOV 不得泄露裸指针、内部事件、待决外交或精确师数
        sov_seen = ger_view["others"]["SOV"]
        self.assertNotIn("country_ptr", sov_seen)
        self.assertNotIn("incoming_diplomacy", sov_seen)
        self.assertNotIn("pending_events", sov_seen)
        self.assertIn("band", sov_seen["estimated_divisions"])
        lo, hi = sov_seen["estimated_divisions"]["band"]
        self.assertLessEqual(lo, 180)
        self.assertGreaterEqual(hi, 180)
        self.assertLess(lo, hi)

    def test_intent_blackboard_ttl_expiry_and_dedup(self) -> None:
        bb = IntentBlackboard("SOV")
        i_old = make_intent("SOV", "queue_construction", {"building": "infrastructure"}, issued_date_raw=1000, ttl_days=5, dedup_key="build_infra")
        i_new = make_intent("SOV", "queue_construction", {"building": "arms_factory"}, issued_date_raw=1010, ttl_days=5, dedup_key="build_infra")
        i_exp = make_intent("SOV", "set_focus", {"focus_ptr": 0x1234}, issued_date_raw=100, ttl_days=2)
        bb.publish([i_old, i_exp], thought_summary="round1", date_raw=1000)
        bb.publish([i_new], thought_summary="round2", date_raw=1010)

        due = bb.drain_due(current_date_raw=1050)
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0].params["building"], "arms_factory")
        self.assertEqual(i_old.status, "superseded")
        self.assertEqual(i_exp.status, "expired")

    def test_lockstep_driver_parallel_ger_vs_sov_turn(self) -> None:
        g = _FakeArenaGame(player="USA", start_date_raw=10000)
        pause = _FakePauseCtrl(g, paused=True, hours_per_poll=24)
        bridge = _FakeBridgeClient()
        exec_ = FastIntentExecutor(g, bridge, _arena_profile())

        def _brain(tag: str):
            def _fn(view: Dict[str, Any]) -> BrainDecision:
                time.sleep(0.03)
                return BrainDecision(
                    intents=[
                        make_intent(
                            tag,
                            "queue_construction",
                            {"building": "infrastructure"},
                            issued_date_raw=int(view["date_raw"]),
                        )
                    ],
                    thought_summary=f"{tag} 扩建后方基建",
                )
            return _fn

        ger = CountryAgent("GER", _brain("GER"), minister_mask=MINISTER_ALL)
        sov = CountryAgent("SOV", _brain("SOV"), minister_mask=MINISTER_ALL)
        driver = LockstepDriver(g, bridge, exec_, [ger, sov], observer_tags=["USA"], pause_ctrl=pause)

        report = driver.run_turn(step_days=3, poll_interval_s=0.001)
        self.assertEqual(report["mode"], "lockstep")
        self.assertEqual(report["advance"]["delta_hours"], 72)
        self.assertTrue(pause.is_paused())
        # GER 和 SOV 均应被 H3 静音，且两者各在暂停态成功落令 1 条 CAddConstructionCommand
        self.assertEqual(set(bridge.masks.keys()), {0x1A000200, 0x1A000300})
        self.assertEqual(len(bridge.dispatched), 2)
        self.assertEqual({d["cls"] for d in bridge.dispatched}, {"CAddConstructionCommand"})
        driver.cleanup()
        self.assertEqual(bridge.masks, {})

    def test_realtime_async_driver_never_pauses_human_and_flushes_late_intents(self) -> None:
        g = _FakeArenaGame(player="USA", start_date_raw=20000)
        pause = _FakePauseCtrl(g, paused=False, hours_per_poll=0)
        bridge = _FakeBridgeClient()
        exec_ = FastIntentExecutor(g, bridge, _arena_profile())

        def _slow_sov(view: Dict[str, Any]) -> BrainDecision:
            time.sleep(0.04)
            return BrainDecision(
                intents=[
                    make_intent(
                        "SOV",
                        "reply_diplomacy",
                        {"decision": "accept", "handle_int": 0x55AA11},
                        issued_date_raw=int(view["date_raw"]),
                    )
                ],
                thought_summary="异步接受英方外交提议",
            )

        sov = CountryAgent("SOV", _slow_sov, think_interval_days=5)
        driver = RealtimeAsyncDriver(g, bridge, exec_, [sov], observer_tags=["USA"], pause_ctrl=pause)
        driver.arm_ai_masks()
        try:
            r1 = driver.step_once_nonblocking()
            self.assertEqual(r1["dispatched_slow_brains"], ["SOV"])
            # 模拟人类不暂停下游戏已继续流逝 48 小时
            g._date_raw += 48
            time.sleep(0.08)
            r2 = driver.step_once_nonblocking()
            self.assertIn("SOV", r2["completed_slow_brains"])
            self.assertEqual(len(bridge.dispatched), 1)
            self.assertEqual(bridge.dispatched[0]["cls"], "CIncomingDiplomaticActionActingCommand")
            # 铁律：RealtimeAsyncDriver 全程绝不允许替人类调用 set_paused！
            self.assertEqual(pause.pause_calls, [])
        finally:
            driver.stop(clear_masks=True)
        self.assertEqual(bridge.masks, {})


if __name__ == "__main__":
    unittest.main()
