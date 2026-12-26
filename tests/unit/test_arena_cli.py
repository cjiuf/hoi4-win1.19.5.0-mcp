# -*- coding: utf-8 -*-
"""一键启动器 `arena/cli.py` 离线单元测试（零 Win32、零外网）。"""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from arena.cli import parse_country_specs, run_arena_cli
from tests.fakes import make_minimal_profile


class _FakeClock:
    def __init__(self) -> None:
        self.raw = 17010000
        self.paused = True
        self.set_paused_calls = 0

    def is_paused(self) -> bool:
        return self.paused

    def set_paused(self, paused: bool) -> None:
        self.set_paused_calls += 1
        self.paused = bool(paused)
        if not self.paused:
            self.raw += 24 * 7

    def date_raw(self) -> int:
        return self.raw


class _FakeBridge:
    def __init__(self) -> None:
        self.image_base = 0x7FF700000000
        self.masks = {}
        self.dispatches = []

    def set_ai_mask(self, ptr: int, mask: int):
        self.masks[ptr] = mask
        return {"ok": True}

    def clear_all_ai_masks(self):
        self.masks.clear()
        return {"ok": True}

    def dispatch_command_spec(self, spec, **kwargs):
        self.dispatches.append(spec.cls)
        return {"ok": True, "elapsed_us": 30, "frame_seq": len(self.dispatches)}


class _FakeGame:
    def __init__(self, clock: _FakeClock) -> None:
        self._clock = clock

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False

    def player_tag(self):
        return "USA"

    def date_raw(self):
        return self._clock.date_raw()

    def date(self):
        return {"raw": self._clock.date_raw(), "text": "1942.06.01.01"}

    def _c(self, tag: str):
        t = tag.upper()
        tid = {"GER": 1, "SOV": 3, "USA": 68}[t]
        return SimpleNamespace(
            tag=t,
            tag_id=tid,
            ptr=0x10000 + tid * 16,
            summary=lambda: {"civilian_factories": 80, "military_factories": 90, "naval_dockyards": 10},
        )

    def states(self, tag: str):
        return [{"id": 100}, {"id": 101}]

    def divisions(self, tag: str):
        return {"total": 100}

    def wars(self, tag: str):
        return {"at_war": False, "enemies": []}

    def construction_queue(self, tag: str):
        return []

    def production_lines(self, tag: str):
        return []


class TestArenaCLI(unittest.TestCase):
    def test_parse_country_specs_mixed_heterogeneous_syntax(self):
        slots = parse_country_specs(
            "GER:cn:deepseek-v4.1-flash,SOV@anthropic:claude-4-sonnet,USA",
            default_provider="openai_compat",
            default_model="gpt-5.4",
            base_url="http://127.0.0.1:7863/v1",
            api_key_env="ARENA_LOCAL_KEY",
        )
        self.assertEqual([s.tag for s in slots], ["GER", "SOV", "USA"])
        self.assertEqual(slots[0].model.provider, "openai_compat")
        self.assertEqual(slots[0].model.model, "cn:deepseek-v4.1-flash")
        self.assertTrue(slots[0].model.base_url.endswith("/v1/chat/completions"))
        self.assertEqual(slots[1].model.provider, "anthropic")
        self.assertEqual(slots[1].model.model, "claude-4-sonnet")
        self.assertEqual(slots[1].model.base_url, "")
        self.assertEqual(slots[2].model.model, "gpt-5.4")

    def test_run_arena_cli_lockstep_and_realtime_offline(self):
        clock = _FakeClock()
        bridge = _FakeBridge()
        prof = make_minimal_profile(
            anchors={"FN_POST": {"value": 0x22C4250}, "VT_BUILDING_REF": {"value": 0x3100000}},
            commands={
                "CAddConstructionCommand": {"vt": 0x3200100, "size": 0x58, "can_execute": 0x1100200},
                "CSetGameSpeedCommand": {"vt": 0x3200200, "size": 0x30, "ctor": 0xF84510},
            },
        )
        rc = run_arena_cli(
            [
                "--mode", "lockstep",
                "--countries", "GER,SOV",
                "--provider", "heuristic",
                "--turns", "1",
                "--step-days", "7",
                "--host-speed", "5",
                "--web-port", "-1",
            ],
            game_factory=lambda: _FakeGame(clock),
            bridge_factory=lambda: bridge,
            profile_loader=lambda: prof,
            pause_ctrl=clock,
        )
        self.assertEqual(rc, 0)
        self.assertIn("CSetGameSpeedCommand", bridge.dispatches)
        self.assertIn("CAddConstructionCommand", bridge.dispatches)

        # realtime 模式绝不调用 set_paused
        rt_clock = _FakeClock()
        rt_clock.paused = False
        rc_rt = run_arena_cli(
            [
                "--mode", "realtime",
                "--countries", "SOV",
                "--observer", "USA",
                "--provider", "heuristic",
                "--duration", "0.15",
                "--web-port", "-1",
            ],
            game_factory=lambda: _FakeGame(rt_clock),
            bridge_factory=lambda: bridge,
            profile_loader=lambda: prof,
            pause_ctrl=rt_clock,
        )
        self.assertEqual(rc_rt, 0)
        self.assertEqual(rt_clock.set_paused_calls, 0)


if __name__ == "__main__":
    unittest.main()
