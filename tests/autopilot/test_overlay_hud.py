# -*- coding: utf-8 -*-
"""进程外透明悬浮窗（双模式遥测、交互控制 API、窗口锚定与热键边沿）跨平台离线单测。"""
from __future__ import annotations

import json
import types
import unittest
import urllib.error
import urllib.request
from typing import Any, Dict

from arena.spectator_web import SpectatorWebServer
from arena.telemetry import ArenaTelemetry
from mcp_server.overlay.client import OverlayDataClient, normalize_overlay_view
from mcp_server.overlay.formatters import format_tab_body, tabs_for_source
from mcp_server.overlay.mcp_telemetry import McpTelemetry, McpTelemetryServer
from mcp_server.overlay.win32_tracker import (
    HotkeyEdgeDetector,
    VK_F9,
    VK_F10,
    WindowRect,
    compute_overlay_geometry,
)


class _FakeMem:
    def __init__(self) -> None:
        self.base = 0x140000000
        self._u64: Dict[int, int] = {self.base + 0x100: 0x200000}
        self._bytes: Dict[int, bytes] = {0x200000 + 0x6C1: b"\x01"}

    def u64(self, addr: int) -> int:
        return self._u64.get(int(addr), 0)

    def u8(self, addr: int) -> int:
        return self._bytes.get(int(addr), b"\x00")[0]

    def write(self, addr: int, data: bytes) -> None:
        self._bytes[int(addr)] = bytes(data)


class _FakePlayer:
    tag = "GER"
    civilian_factories = 42
    military_factories = 35
    naval_dockyards = 12
    political_power = 185.0
    stability_base = 0.78
    war_support_base = 0.65

    def manpower(self) -> int:
        return 1_250_000

    def summary(self) -> Dict[str, Any]:
        return {
            "tag": self.tag,
            "civilian_factories": self.civilian_factories,
            "military_factories": self.military_factories,
            "naval_dockyards": self.naval_dockyards,
            "political_power": self.political_power,
            "stability": self.stability_base,
            "war_support": self.war_support_base,
            "manpower": self.manpower(),
        }


class _FakeGame:
    def __init__(self) -> None:
        self.p = _FakeMem()
        self.abi = types.SimpleNamespace(resolved={"G_IDLER": 0x100, "SESSION_IDLER_PAUSED": 0x6C1})
        self.last_speed: Any = None

    def date(self) -> Dict[str, Any]:
        # 严格对齐真源 calling/api_clock.py::date() 的返回键名 `text`（非 `date`）
        return {"text": "1939.09.01.01", "raw": 1939090101}

    def player(self) -> _FakePlayer:
        return _FakePlayer()

    def set_game_speed(self, speed: int, measure_seconds: int = 0) -> Dict[str, Any]:
        self.last_speed = (speed, measure_seconds)
        return {"ok": True, "speed": speed}


class OverlayHudUnitTests(unittest.TestCase):
    def test_geometry_anchors_offset_and_clamp(self) -> None:
        win = WindowRect(
            hwnd=1234, left=100, top=50, right=2020, bottom=1130,
            minimized=False, visible=True, foreground=True, title="Hearts of Iron IV",
        )
        x_tr, y_tr = compute_overlay_geometry(win, 440, 340, anchor="top-right")
        self.assertEqual((x_tr, y_tr), (2020 - 440 - 16, 50 + 64))

        x_bl, y_bl = compute_overlay_geometry(win, 440, 340, anchor="bottom-left")
        self.assertEqual((x_bl, y_bl), (100 + 16, 1130 - 340 - 16))

        # 极大偏移必须钳制在游戏窗口内，绝不飞出屏幕外
        x_clamped, y_clamped = compute_overlay_geometry(win, 440, 340, anchor="top-right", offset=(5000, -5000))
        self.assertEqual(x_clamped, 2020 - 440 - 4)
        self.assertEqual(y_clamped, 50 + 4)

    def test_hotkey_edge_detector_fires_once_per_press(self) -> None:
        state = {VK_F9: False, VK_F10: False}
        det = HotkeyEdgeDetector(lambda vk: state[vk])
        self.assertEqual(det.poll_pressed((VK_F9, VK_F10)), [])

        state[VK_F9] = True
        self.assertEqual(det.poll_pressed((VK_F9, VK_F10)), [VK_F9])
        # 持续按住不重复触发
        self.assertEqual(det.poll_pressed((VK_F9, VK_F10)), [])
        state[VK_F9] = False
        self.assertEqual(det.poll_pressed((VK_F9, VK_F10)), [])
        state[VK_F9] = True
        state[VK_F10] = True
        self.assertEqual(det.poll_pressed((VK_F9, VK_F10)), [VK_F9, VK_F10])

    def test_arena_human_cable_and_http_actions(self) -> None:
        tel = ArenaTelemetry(match_id="test-arena", mode="realtime")
        tel.register_country("GER", model_label="Human", provider="human", role="human")
        tel.register_country("SOV", model_label="SOV·kimi", provider="openai_compat", role="ai")
        tel.register_country("USA", model_label="USA·glm", provider="openai_compat", role="ai")

        tel.record_human_cable("GER", "SOV", "互不侵犯条约是否继续有效？")
        tel.record_human_cable("GER", "ALL", "通告各国：维持欧洲现状。")

        sov_inbox = tel.inbox_for("SOV")
        usa_inbox = tel.inbox_for("USA")
        ger_inbox = tel.inbox_for("GER")
        self.assertEqual(len(sov_inbox), 2)
        self.assertEqual(len(usa_inbox), 1)
        self.assertEqual(len(ger_inbox), 0)

        paused_box = {"paused": True}

        def _handle(payload: Dict[str, Any]) -> Dict[str, Any]:
            act = payload.get("action")
            if act == "toggle_pause":
                paused_box["paused"] = not paused_box["paused"]
                tel.update_status(paused=paused_box["paused"])
                return {"ok": True, "paused": paused_box["paused"]}
            if act == "send_cable":
                c = tel.record_human_cable(payload.get("from", "GER"), payload.get("to", ""), payload.get("content", ""))
                return {"ok": True, "cable": c}
            raise ValueError(f"unsupported:{act}")

        srv = SpectatorWebServer(tel, host="127.0.0.1", port=0, action_handler=_handle)
        url = srv.start()
        try:
            client = OverlayDataClient(mode="arena", arena_url=url, mcp_url="")
            view = client.poll()
            self.assertTrue(view["connected"])
            self.assertEqual(view["source"], "arena")
            self.assertEqual(view["default_sender"], "GER")
            self.assertIn("SOV", view["cable_targets"])
            self.assertIn("ALL", view["cable_targets"])

            r1 = client.send_action({"action": "toggle_pause"})
            self.assertTrue(r1["ok"])
            self.assertFalse(r1["paused"])

            r2 = client.send_action({"action": "send_cable", "from": "GER", "to": "USA", "content": "保持中立"})
            self.assertTrue(r2["ok"])
            self.assertEqual(len(tel.inbox_for("USA")), 2)

            r3 = client.send_action({"action": "bad_op"})
            self.assertFalse(r3["ok"])
        finally:
            srv.stop()

    def test_mcp_telemetry_server_actions_and_busy_guard(self) -> None:
        game = _FakeGame()
        busy = {"flag": False}
        tel = McpTelemetry(profile="compact")
        tel.record_call("hoi4_turn_brief", ok=True, elapsed_ms=42.5, result={"ok": True, "date": "1939.09.01.01", "paused": True})

        srv = McpTelemetryServer(
            tel,
            game_getter=lambda: game,
            busy_check=lambda: busy["flag"],
            call_info_getter=lambda: ("hoi4_run_plan", 1.2) if busy["flag"] else (None, 0.0),
            host="127.0.0.1",
            port=0,
            poll_interval_s=60.0,
        )
        url = srv.start()
        try:
            client = OverlayDataClient(mode="auto", arena_url="", mcp_url=url)
            ref = client.send_action({"action": "refresh"})
            # 首次 poll 前 active_source 还是 offline，所以先 poll 自动发现 MCP
            self.assertFalse(ref["ok"])
            view = client.poll()
            self.assertTrue(view["connected"])
            self.assertEqual(view["source"], "mcp")
            self.assertEqual(len(view["mcp_calls"]), 1)

            ref2 = client.send_action({"action": "refresh"})
            self.assertTrue(ref2["ok"])
            view2 = client.poll()
            self.assertEqual(view2["date"], "1939.09.01.01")
            self.assertEqual(view2["mcp_country"]["tag"], "GER")
            self.assertTrue(view2["paused"])

            # 切换暂停（零注入 1 字节写）
            p_res = client.send_action({"action": "toggle_pause"})
            self.assertTrue(p_res["ok"])
            self.assertFalse(p_res["paused"])

            # 调速 UI 4 档 -> 引擎底层 3 档
            s_res = client.send_action({"action": "set_speed", "speed": 4})
            self.assertTrue(s_res["ok"])
            self.assertEqual(game.last_speed, (3, 0))

            # 工具忙时同时礼貌拒绝调速与暂停切换，防并发写脏游戏内存
            busy["flag"] = True
            s_busy = client.send_action({"action": "set_speed", "speed": 2})
            self.assertFalse(s_busy["ok"])
            self.assertTrue(s_busy.get("busy"))
            p_busy = client.send_action({"action": "toggle_pause"})
            self.assertFalse(p_busy["ok"])
            self.assertTrue(p_busy.get("busy"))

            # 非法 bool speed 与跨站 Origin / 非 JSON Content-Type 必须拦截
            busy["flag"] = False
            self.assertFalse(client.send_action({"action": "set_speed", "speed": True})["ok"])
            bad_origin_req = urllib.request.Request(
                f"{url}api/action",
                data=b'{"action":"toggle_pause"}',
                headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx_o:
                urllib.request.urlopen(bad_origin_req, timeout=2.0)
            self.assertEqual(ctx_o.exception.code, 403)
            bad_ct_req = urllib.request.Request(
                f"{url}api/action",
                data=b'{"action":"toggle_pause"}',
                headers={"Content-Type": "text/plain"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx_c:
                urllib.request.urlopen(bad_ct_req, timeout=2.0)
            self.assertEqual(ctx_c.exception.code, 415)

            # /api/health 可用
            with urllib.request.urlopen(f"{url}api/health", timeout=2.0) as resp:
                h = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(h["ok"])
                self.assertEqual(h["source"], "mcp")
        finally:
            srv.stop()

    def test_formatters_cover_all_modes_and_tabs(self) -> None:
        offline = normalize_overlay_view(None, source="offline")
        self.assertIn("未检测到活跃数据源", format_tab_body(offline, "overview"))

        arena_raw = {
            "mode": "lockstep",
            "meta": {"date": "1940.05.10.01", "turn": 3, "paused": True, "status": "running"},
            "roster": {"GER": {"model_label": "GER·ds", "role": "ai", "color": "#94a3b8"}},
            "latest_countries": {"GER": {"civ": 50, "mic": 60, "dockyards": 15, "divisions": 120, "states": 35, "at_war": True}},
            "thoughts": [{"tag": "GER", "date": "1940.05.10.01", "ok": True, "think_ms": 820, "thought_summary": "推进西线"}],
            "diplomacy": [{"from": "HUMAN", "to": "GER", "date": "1940.05.10.01", "content": "增援装甲", "human": True}],
            "executions": [{"tag": "GER", "kind": "queue_construction", "status": "applied", "elapsed_us": 420}],
        }
        aview = normalize_overlay_view(arena_raw, source="arena")
        for key, _lbl in tabs_for_source("arena"):
            txt = format_tab_body(aview, key)
            self.assertTrue(len(txt) > 5)
        self.assertIn("推进西线", format_tab_body(aview, "thoughts"))
        self.assertIn("★ HUMAN -> GER", format_tab_body(aview, "diplomacy"))

        mcp_raw = {
            "meta": {
                "profile": "compact",
                "status": "connected",
                "date": "1936.02.01.01",
                "paused": True,
                "transport": {"mode": "auto", "dll_connected": True},
                "running_call": None,
            },
            "country": {"tag": "GER", "civ": 32, "mic": 28, "dockyards": 10, "pp": 120, "stability": 0.8, "war_support": 0.6, "manpower": 800000},
            "reddots": [{"code": "EMPTY_RESEARCH", "severity": "strict", "message": "科研槽空闲"}],
            "calls": [{"tool": "hoi4_turn_brief", "ok": True, "elapsed_ms": None, "summary": "ok"}],
        }
        mview = normalize_overlay_view(mcp_raw, source="mcp")
        ov_txt = format_tab_body(mview, "overview")
        self.assertIn("DLL已连", ov_txt)
        self.assertIn("! [EMPTY_RESEARCH]", ov_txt)
        self.assertIn("hoi4_turn_brief", format_tab_body(mview, "calls"))

    def test_runtime_telemetry_port_conflict_and_overlay_cleanup(self) -> None:
        from mcp_server import runtime as rt

        rt.stop_mcp_telemetry()
        # 用真实 McpTelemetryServer 占位，验证 Windows 下禁用 SO_REUSEADDR 后双实例精确触发 OSError 降级
        holder = McpTelemetryServer(McpTelemetry(), host="127.0.0.1", port=0, poll_interval_s=60.0)
        holder.start()
        busy_port = holder.address[1]
        try:
            url = rt.start_mcp_telemetry(lambda: None, port=busy_port, launch_overlay=False)
            self.assertIsNone(url)
        finally:
            holder.stop()

        # 验证 stop_mcp_telemetry() 能清理挂起的悬浮窗子进程
        class _FakeProc:
            def __init__(self) -> None:
                self.terminated = False

            def poll(self):
                return 0 if self.terminated else None

            def terminate(self) -> None:
                self.terminated = True

            def wait(self, timeout: float = 0.0) -> int:
                return 0

        fp = _FakeProc()
        rt._MCP_OVERLAY_PROC = fp
        rt.stop_mcp_telemetry()
        self.assertTrue(fp.terminated)
        self.assertIsNone(rt._MCP_OVERLAY_PROC)


if __name__ == "__main__":
    unittest.main()
