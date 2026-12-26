# -*- coding: utf-8 -*-
"""M3 离线单测：异构大模型适配器 + 遥测与秘密外交 + 4 国异构对局编排 + Web/OBS 观战台。"""
from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from types import SimpleNamespace
from unittest import mock

from arena import (
    ArenaMatchConfig,
    ArenaMatchRunner,
    ArenaTelemetry,
    CountrySlot,
    ModelSpec,
    SpectatorWebServer,
    build_llm_brain,
    parse_brain_decision,
)
from tests.fakes import make_minimal_profile


def _mini_profile():
    return make_minimal_profile(
        anchors={
            "FN_POST": {"value": 0x22C4250},
            "VT_BUILDING_REF": {"value": 0x3100000},
        },
        commands={
            "CAddConstructionCommand": {
                "vt": 0x3200100,
                "size": 0x58,
                "can_execute": 0x1100200,
            }
        },
    )


class _FakeClock:
    def __init__(self, start_raw: int = 17000000) -> None:
        self.raw = start_raw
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
        return {"ok": True, "active_count": len(self.masks)}

    def clear_all_ai_masks(self):
        self.masks.clear()
        return {"ok": True, "active_count": 0}

    def dispatch_command_spec(self, spec, **kwargs):
        self.dispatches.append((spec.cls, kwargs))
        return {"ok": True, "cmd_class": spec.cls, "elapsed_us": 42, "frame_seq": len(self.dispatches)}


class _FakeGame:
    def __init__(self, clock: _FakeClock, player_tag: str = "USA") -> None:
        self._clock = clock
        self._player = player_tag
        self._countries = {
            "GER": (1, 0x10010, {"civ": 90, "mic": 110, "nav": 20, "divs": 120, "states": 80}),
            "SOV": (3, 0x10030, {"civ": 85, "mic": 95, "nav": 15, "divs": 210, "states": 150}),
            "USA": (68, 0x10440, {"civ": 140, "mic": 70, "nav": 35, "divs": 60, "states": 54}),
            "ENG": (2, 0x10020, {"civ": 65, "mic": 60, "nav": 40, "divs": 75, "states": 62}),
        }
        self._queues = {t: [] for t in self._countries}

    def player_tag(self):
        return self._player

    def date_raw(self):
        return self._clock.date_raw()

    def date(self):
        return {"raw": self._clock.date_raw(), "text": f"1941.05.{1 + (self._clock.date_raw() % 28):02d}.01"}

    def country(self, tag: str):
        t = tag.upper()
        tid, ptr, st = self._countries[t]

        def _summary():
            return {
                "tag": t,
                "political_power": 150,
                "stability": 0.85,
                "war_support": 0.75,
                "manpower": 1_000_000,
                "fuel": 500_000.0,
                "civilian_factories": st["civ"],
                "military_factories": st["mic"],
                "naval_dockyards": st["nav"],
            }

        return SimpleNamespace(tag=t, tag_id=tid, ptr=ptr, summary=_summary)

    _c = country

    def states(self, tag: str):
        tid = self._countries[tag.upper()][0]
        return [{"id": tid * 10 + 1}, {"id": tid * 10 + 2}]

    def divisions(self, tag: str):
        return {"total": self._countries[tag.upper()][2]["divs"], "divisions": []}

    def wars(self, tag: str):
        if tag.upper() in ("GER", "SOV"):
            enemy = "SOV" if tag.upper() == "GER" else "GER"
            return {"at_war": True, "enemies": [enemy]}
        return {"at_war": False, "enemies": []}

    def construction_queue(self, tag: str):
        return list(self._queues[tag.upper()])

    def production_lines(self, tag: str):
        return []

    def current_focus(self, tag: str):
        return "industrial_effort"


class TestM3ProvidersAndTelemetry(unittest.TestCase):
    def test_heterogeneous_providers_openai_anthropic_gemini_and_fallback(self):
        calls = []

        def fake_post(url, headers, body, timeout_s):
            calls.append((url, headers, body))
            payload = json.dumps(
                {
                    "thought_summary": f"来自 {body.get('model', 'gemini')} 的战略决策",
                    "intents": [
                        {
                            "kind": "queue_construction",
                            "params": {"building": "arms_factory", "level": 1},
                            "ttl_days": 15,
                            "priority": 80,
                            "dedup_key": "build_mic",
                        },
                        {"kind": "cheat_nuke_all", "params": {}},
                    ],
                    "diplomatic_messages": [{"to": "SOV", "content": "准备谈判"}],
                },
                ensure_ascii=False,
            )
            if "anthropic" in url:
                return {"content": [{"type": "text", "text": f"```json\n{payload}\n```"}]}
            if "generativelanguage" in url:
                return {"candidates": [{"content": {"parts": [{"text": payload}]}}]}
            return {"choices": [{"message": {"content": payload}}]}

        view = {
            "observer": "GER",
            "date": "1941.05.01.01",
            "date_raw": 17000000,
            "fog_mode": "realistic",
            "self": {"economy": {"civilian_factories": 90, "military_factories": 110}, "military": {"at_war": True}},
            "others": {"SOV": {"visibility": "low"}},
        }
        env = {"OPENAI_API_KEY": "k-oa", "ANTHROPIC_API_KEY": "k-ant", "GEMINI_API_KEY": "k-gem"}
        with mock.patch.dict(os.environ, env, clear=False):
            for spec in (
                ModelSpec(provider="openai_compat", model="gpt-5.4", label="GPT"),
                ModelSpec(provider="anthropic", model="claude-4-sonnet", label="Claude"),
                ModelSpec(provider="gemini", model="gemini-2.5-pro", label="Gemini"),
            ):
                brain = build_llm_brain("GER", spec, http_post=fake_post)
                dec = brain(view)
                self.assertEqual(len(dec.intents), 1)  # 非法 cheat_nuke_all 被过滤
                self.assertEqual(dec.intents[0].kind, "queue_construction")
                self.assertEqual(dec.diplomatic_messages[0]["to"], "SOV")

        self.assertEqual(len(calls), 3)
        self.assertIn("Bearer k-oa", calls[0][1]["Authorization"])
        self.assertEqual(calls[1][1]["x-api-key"], "k-ant")
        self.assertEqual(calls[2][1]["x-goog-api-key"], "k-gem")
        self.assertNotIn("k-gem", calls[2][0])

        # 缺 Key 时启用降级启发式应平滑返回而非崩溃
        with mock.patch.dict(os.environ, {}, clear=True):
            fb_brain = build_llm_brain(
                "GER",
                ModelSpec(provider="anthropic", model="claude-4-sonnet"),
                http_post=fake_post,
                fallback_to_heuristic=True,
            )
            fb_dec = fb_brain(view)
            self.assertIn("降级启发式", fb_dec.thought_summary)
            self.assertGreaterEqual(len(fb_dec.intents), 1)

    def test_parse_brain_decision_handles_fenced_json_and_blocks_host_speed(self):
        raw = (
            '说明前缀\n```json\n{"thought_summary":"稳固防线",'
            '"intents":[{"kind":"set_game_speed","params":{"speed":2}},'
            '{"kind":"set_research_policy","params":{"tracks":["industry","air"]}}]}\n```'
        )
        dec = parse_brain_decision("SOV", raw, 17000100)
        self.assertEqual(dec.thought_summary, "稳固防线")
        # 参赛国 AI 严禁偷发 set_game_speed，只保留合法战略策略意图
        self.assertEqual(len(dec.intents), 1)
        self.assertEqual(dec.intents[0].kind, "set_research_policy")

    def test_telemetry_secret_diplomacy_and_jsonl(self):
        with tempfile.TemporaryDirectory() as td:
            log_path = os.path.join(td, "arena.jsonl")
            tel = ArenaTelemetry(match_id="m3-test", mode="lockstep", log_jsonl_path=log_path)
            tel.register_country("GER", model_label="Claude", provider="anthropic")
            tel.register_country("SOV", model_label="Gemini", provider="gemini")
            tel.record_thought(
                "GER",
                {
                    "ok": True,
                    "intents_count": 1,
                    "thought_summary": "东线集结",
                    "diplomatic_messages": [{"to": "SOV", "content": "互不侵犯条约续签？"}],
                },
                date="1941.05.01.01",
                date_raw=17000000,
            )
            self.assertEqual(len(tel.inbox_for("SOV")), 1)
            self.assertEqual(tel.inbox_for("SOV")[0]["from"], "GER")
            self.assertEqual(tel.inbox_for("ENG"), [])
            self.assertTrue(os.path.isfile(log_path))


class TestM3ArenaRunnerAndSpectatorWeb(unittest.TestCase):
    def test_four_power_heterogeneous_lockstep_and_web_obs_server(self):
        clock = _FakeClock()
        game = _FakeGame(clock, player_tag="ENG")
        bridge = _FakeBridge()

        def fake_post(url, headers, body, timeout_s):
            text = json.dumps(
                {
                    "thought_summary": "扩建军工并向对手发报",
                    "intents": [
                        {
                            "kind": "queue_construction",
                            "params": {"building": "infrastructure", "level": 1},
                            "ttl_days": 20,
                        }
                    ],
                    "diplomatic_messages": [{"to": "USA", "content": "保持沟通"}],
                },
                ensure_ascii=False,
            )
            if "anthropic" in url:
                return {"content": [{"type": "text", "text": text}]}
            if "generativelanguage" in url:
                return {"candidates": [{"content": {"parts": [{"text": text}]}}]}
            return {"choices": [{"message": {"content": text}}]}

        cfg = ArenaMatchConfig(
            match_id="ww2-4power",
            mode="lockstep",
            step_days=7,
            slots=[
                CountrySlot("GER", ModelSpec(provider="anthropic", model="claude-4-sonnet", label="Claude")),
                CountrySlot("SOV", ModelSpec(provider="gemini", model="gemini-2.5-pro", label="Gemini")),
                CountrySlot("USA", ModelSpec(provider="openai_compat", model="gpt-5.4", label="GPT")),
                CountrySlot("ENG", ModelSpec(provider="heuristic", model="heur-v1", label="Heuristic")),
            ],
        )
        env = {"OPENAI_API_KEY": "oa", "ANTHROPIC_API_KEY": "ant", "GEMINI_API_KEY": "gem"}
        with mock.patch.dict(os.environ, env, clear=False):
            runner = ArenaMatchRunner(
                game, bridge, _mini_profile(), cfg, pause_ctrl=clock, http_post=fake_post
            )
            web = SpectatorWebServer(runner.telemetry, host="127.0.0.1", port=0)
            url = web.start()
            try:
                reps = runner.run_lockstep_campaign(turns=2, step_days=7)
                self.assertEqual(len(reps), 2)
                self.assertGreaterEqual(len(bridge.dispatches), 8)
                self.assertTrue(len(runner.telemetry.inbox_for("USA")) >= 2)

                with urllib.request.urlopen(url, timeout=3.0) as r:
                    html = r.read().decode("utf-8")
                    self.assertEqual(r.status, 200)
                    self.assertIn("SILICONOKW ARENA", html)

                with urllib.request.urlopen(web.obs_url, timeout=3.0) as r:
                    self.assertEqual(r.status, 200)

                with urllib.request.urlopen(url + "api/state", timeout=3.0) as r:
                    state = json.loads(r.read().decode("utf-8"))
                    self.assertEqual(state["match_id"], "ww2-4power")
                    self.assertEqual(state["meta"]["turn"], 2)
                    self.assertEqual(set(state["roster"].keys()), {"GER", "SOV", "USA", "ENG"})
                    self.assertGreaterEqual(len(state["timeline"]), 2)
                    self.assertGreaterEqual(len(state["thoughts"]), 8)
                    self.assertGreaterEqual(len(state["diplomacy"]), 2)

                with urllib.request.urlopen(url + "api/health", timeout=3.0) as r:
                    health = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(health["ok"])

                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(url + "no-such-route", timeout=3.0)
                self.assertEqual(ctx.exception.code, 404)
            finally:
                web.stop()
                runner.cleanup()

    def test_realtime_runner_never_pauses_and_rejects_duplicate_owner(self):
        clock = _FakeClock()
        clock.paused = False
        game = _FakeGame(clock, player_tag="GER")
        bridge = _FakeBridge()

        bad_cfg = ArenaMatchConfig(
            mode="realtime",
            slots=[CountrySlot("SOV"), CountrySlot("sov")],
        )
        with self.assertRaises(ValueError):
            ArenaMatchRunner(game, bridge, _mini_profile(), bad_cfg, pause_ctrl=clock)

        cfg = ArenaMatchConfig(
            match_id="human-vs-sov",
            mode="realtime",
            slots=[CountrySlot("SOV", ModelSpec(provider="heuristic", label="SOV-AI"))],
            observer_tags=["GER"],
        )
        runner = ArenaMatchRunner(game, bridge, _mini_profile(), cfg, pause_ctrl=clock)
        try:
            runner.step_realtime_once()
            time.sleep(0.08)
            runner.step_realtime_once()
            self.assertEqual(clock.set_paused_calls, 0)
            snap = runner.telemetry.snapshot()
            self.assertEqual(snap["mode"], "realtime")
            self.assertIn("GER", snap["roster"])
            self.assertEqual(snap["roster"]["GER"]["role"], "human")
        finally:
            runner.cleanup()

    def test_observe_mode_when_player_tag_raises_runtime_error(self):
        clock = _FakeClock()
        game = _FakeGame(clock, player_tag="GER")

        def _observe_player_tag():
            raise RuntimeError("could not determine the played country (tag index 0, name '---')")

        game.player_tag = _observe_player_tag
        bridge = _FakeBridge()
        cfg = ArenaMatchConfig(
            match_id="observe-6power",
            mode="lockstep",
            step_days=7,
            slots=[
                CountrySlot("GER", ModelSpec(provider="heuristic", label="GER-AI")),
                CountrySlot("SOV", ModelSpec(provider="heuristic", label="SOV-AI")),
            ],
        )
        runner = ArenaMatchRunner(game, bridge, _mini_profile(), cfg, pause_ctrl=clock)
        try:
            rep = runner.run_lockstep_turn(step_days=7)
            self.assertTrue(rep["masks"]["GER"]["ok"])
            self.assertTrue(rep["masks"]["SOV"]["ok"])
            self.assertEqual(len(bridge.masks), 2)
        finally:
            runner.cleanup()


if __name__ == "__main__":
    unittest.main()
