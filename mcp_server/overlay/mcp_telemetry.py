# -*- coding: utf-8 -*-
"""L3 单人 MCP 轻量只读遥测中心与本机回环控制服务（默认 127.0.0.1:18421）。

特点：
  - 仅监听本机回环，供游戏内透明悬浮窗实时拉取 MCP 运行态与发送安全交互操作；
  - 严格遵守 `busy_check`：当 MCP 工作线程正在访问游戏内存时，后台采样跳过、调速礼貌拒绝，
    绝不与 `winject` / `hoi4_bridge` 争抢内存；
  - 零第三方依赖、模块 import 期无 Win32 / 进程探测，全跨平台安全导入。
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from engine_abi.transport import describe_transport_status
from engine_abi.version_gate import ensure_live_version
from game_model._abi_offsets import load_scalars

DEFAULT_MCP_TELEMETRY_PORT = 18421
_MAX_POST_BYTES = 16384
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class _ExclusiveThreadingHTTPServer(ThreadingHTTPServer):
    """禁用 Windows SO_REUSEADDR 双绑，保证端口冲突时准确抛 OSError 触发降级。"""

    allow_reuse_address = False


def _origin_is_loopback(origin: str) -> bool:
    if not origin:
        return True
    parsed = urlparse(origin)
    return parsed.scheme in ("http", "https") and (parsed.hostname or "").lower() in _LOOPBACK_HOSTS


def _summarize_tool_result(result: Any) -> str:
    if isinstance(result, dict):
        if result.get("error"):
            return str(result["error"])[:140]
        if result.get("blocked_by"):
            return f"blocked: {result['blocked_by']}"
        if result.get("date") and result.get("paused") is not None:
            return f"date={result.get('date')} paused={result.get('paused')}"
        if "ok" in result:
            keys = [k for k in ("action", "topic", "status", "applied", "count") if k in result]
            if keys:
                return ", ".join(f"{k}={result[k]}" for k in keys)[:140]
            return "ok" if result["ok"] else "failed"
    return str(result or "")[:140]


class McpTelemetry:
    """线程安全的单人 MCP 运行态与工具调用遥测缓冲。"""

    def __init__(self, *, profile: str = "full", max_calls: int = 48) -> None:
        self._lock = threading.Lock()
        self._started_at = time.time()
        self._max_calls = max(16, int(max_calls))
        self._meta: Dict[str, Any] = {
            "profile": str(profile),
            "status": "waiting_game",
            "date": "",
            "date_raw": 0,
            "paused": None,
            "speed": None,
            "running_call": None,
            "running_s": 0.0,
            "transport": {},
        }
        self._country: Dict[str, Any] = {}
        self._reddots: List[Dict[str, Any]] = []
        self._calls: List[Dict[str, Any]] = []

    def set_profile(self, profile: str) -> None:
        with self._lock:
            self._meta["profile"] = str(profile)

    def update_live_call(self, name: Optional[str], running_s: float = 0.0) -> None:
        with self._lock:
            self._meta["running_call"] = str(name) if name else None
            self._meta["running_s"] = round(max(0.0, float(running_s)), 1) if name else 0.0

    def update_transport(self, status: Dict[str, Any]) -> None:
        with self._lock:
            self._meta["transport"] = dict(status or {})

    def record_call(
        self,
        tool_name: str,
        *,
        ok: bool,
        elapsed_ms: float,
        result: Any = None,
        error: Optional[str] = None,
    ) -> Dict[str, Any]:
        entry = {
            "ts": round(time.time(), 2),
            "tool": str(tool_name),
            "ok": bool(ok),
            "elapsed_ms": round(max(0.0, float(elapsed_ms)), 1),
            "summary": str(error)[:140] if error else _summarize_tool_result(result),
            "error": str(error)[:140] if error else None,
        }
        with self._lock:
            self._calls.append(entry)
            if len(self._calls) > self._max_calls:
                del self._calls[: len(self._calls) - self._max_calls]
        return entry

    def update_world(
        self,
        *,
        status: str,
        date: str = "",
        date_raw: int = 0,
        paused: Optional[bool] = None,
        speed: Optional[int] = None,
        country: Optional[Dict[str, Any]] = None,
        reddots: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        with self._lock:
            self._meta["status"] = str(status)
            if date:
                self._meta["date"] = str(date)
            if date_raw:
                self._meta["date_raw"] = int(date_raw)
            if paused is not None:
                self._meta["paused"] = bool(paused)
            if speed is not None:
                self._meta["speed"] = int(speed)
            if country is not None:
                self._country = dict(country)
            if reddots is not None:
                self._reddots = list(reddots[:16])

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "source": "mcp",
                "mode": f"mcp:{self._meta.get('profile', 'full')}",
                "uptime_s": round(time.time() - self._started_at, 1),
                "meta": dict(self._meta),
                "country": dict(self._country),
                "reddots": list(self._reddots),
                "calls": list(self._calls[-30:]),
            }


def _read_pause_flag(game: Any) -> Optional[bool]:
    try:
        sc = load_scalars(game)
        p = game.p
        idler = int(p.u64(p.base + int(sc["G_IDLER"])))
        if not idler:
            return None
        return bool(p.u8(idler + int(sc["SESSION_IDLER_PAUSED"])))
    except (OSError, KeyError, AttributeError, TypeError, ValueError):
        return None


def _write_pause_flag(game: Any, paused: bool) -> bool:
    ensure_live_version(game, only_if_live=True)
    sc = load_scalars(game)
    p = game.p
    idler = int(p.u64(p.base + int(sc["G_IDLER"])))
    if not idler:
        raise RuntimeError("G_IDLER 为空（当前未进入游戏对局）")
    p.write(idler + int(sc["SESSION_IDLER_PAUSED"]), b"\x01" if paused else b"\x00")
    return bool(p.u8(idler + int(sc["SESSION_IDLER_PAUSED"])))


def _sample_game_once(game: Any) -> Tuple[Dict[str, Any], Dict[str, Any], List[Dict[str, Any]]]:
    """安全只读采集一次玩家国摘要与活跃红点（严格对齐真源字段名）。"""
    d_info = game.date() if callable(getattr(game, "date", None)) else {}
    date_str = str(d_info.get("text") or d_info.get("date") or "") if isinstance(d_info, dict) else ""
    date_raw = int(d_info.get("raw") or 0) if isinstance(d_info, dict) else 0
    paused = _read_pause_flag(game)
    meta = {"date": date_str, "date_raw": date_raw, "paused": paused}

    country: Dict[str, Any] = {}
    player_fn = getattr(game, "player", None)
    if callable(player_fn):
        c = player_fn()
        if c is not None:
            s = c.summary() if callable(getattr(c, "summary", None)) else {}
            if not isinstance(s, dict):
                s = {}
            civ = int(s.get("civilian_factories", getattr(c, "civilian_factories", 0)) or 0)
            mic = int(s.get("military_factories", getattr(c, "military_factories", 0)) or 0)
            dock = int(s.get("naval_dockyards", getattr(c, "naval_dockyards", 0)) or 0)
            mp_val = s.get("manpower")
            if mp_val is None:
                raw_mp = getattr(c, "manpower", None)
                mp_val = raw_mp() if callable(raw_mp) else raw_mp
            country = {
                "tag": str(getattr(c, "tag", s.get("tag", "")) or "").upper(),
                "civ": civ,
                "mic": mic,
                "dockyards": dock,
                "total_factories": civ + mic + dock,
                "pp": s.get("political_power", getattr(c, "political_power", None)),
                "stability": s.get("stability", getattr(c, "stability_base", None)),
                "war_support": s.get("war_support", getattr(c, "war_support_base", None)),
                "manpower": mp_val,
            }

    reddots: List[Dict[str, Any]] = []
    try:
        from autopilot.reddots import engine as rd_engine
        ev = rd_engine.evaluate(game, fast=True)
        for item in (ev.get("blocking") or []) + (ev.get("advisory") or []):
            if isinstance(item, dict):
                msg = item.get("title") or item.get("message") or item.get("summary") or ""
                reddots.append({
                    "code": str(item.get("code") or ""),
                    "severity": str(item.get("severity") or "advisory"),
                    "message": str(msg)[:120],
                })
    except (OSError, KeyError, AttributeError, TypeError, ValueError, RuntimeError):
        reddots = []
    return meta, country, reddots


def _make_mcp_handler(
    telemetry: McpTelemetry,
    action_handler: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]],
    call_info_getter: Optional[Callable[[], Tuple[Optional[str], float]]],
):
    class _McpTelemetryHandler(BaseHTTPRequestHandler):
        timeout = 5.0

        def log_message(self, format: str, *args: Any) -> None:
            return None

        def _send_json(self, code: int, obj: Dict[str, Any]) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            path = urlparse(self.path).path or "/"
            if callable(call_info_getter):
                cname, csec = call_info_getter()
                telemetry.update_live_call(cname, csec)
            if path == "/api/state":
                self._send_json(200, telemetry.snapshot())
                return
            if path == "/api/health":
                snap = telemetry.snapshot()
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "source": "mcp",
                        "mode": snap["mode"],
                        "status": snap["meta"].get("status"),
                        "date": snap["meta"].get("date"),
                        "interactive": action_handler is not None,
                    },
                )
                return
            self._send_json(404, {"error": "not_found"})

        def do_POST(self) -> None:
            if (urlparse(self.path).path or "/") != "/api/action":
                self._send_json(404, {"error": "not_found"})
                return
            if action_handler is None:
                self._send_json(501, {"ok": False, "error": "actions_not_enabled"})
                return
            origin = (self.headers.get("Origin") or "").strip()
            if origin and not _origin_is_loopback(origin):
                self._send_json(403, {"ok": False, "error": "forbidden_origin"})
                return
            ctype = (self.headers.get("Content-Type") or "").lower()
            if "application/json" not in ctype:
                self._send_json(415, {"ok": False, "error": "content_type_must_be_json"})
                return
            try:
                clen = int(self.headers.get("Content-Length", "0") or 0)
            except ValueError:
                self._send_json(400, {"ok": False, "error": "invalid_content_length"})
                return
            if clen <= 0 or clen > _MAX_POST_BYTES:
                self._send_json(400, {"ok": False, "error": "invalid_payload_size"})
                return
            try:
                payload = json.loads(self.rfile.read(clen).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                self._send_json(400, {"ok": False, "error": f"invalid_json: {exc}"})
                return
            if not isinstance(payload, dict):
                self._send_json(400, {"ok": False, "error": "payload_must_be_object"})
                return
            try:
                res = action_handler(payload)
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            except (OSError, RuntimeError) as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})
                return
            self._send_json(200 if res.get("ok", True) else 400, res)

    return _McpTelemetryHandler


class McpTelemetryServer:
    """托管 `McpTelemetry` 的后台本地 HTTP 遥测与控制服务（默认 127.0.0.1:18421）。"""

    def __init__(
        self,
        telemetry: McpTelemetry,
        *,
        game_getter: Optional[Callable[[], Any]] = None,
        busy_check: Optional[Callable[[], bool]] = None,
        call_info_getter: Optional[Callable[[], Tuple[Optional[str], float]]] = None,
        host: str = "127.0.0.1",
        port: int = DEFAULT_MCP_TELEMETRY_PORT,
        poll_interval_s: float = 2.0,
    ) -> None:
        self.telemetry = telemetry
        self._game_getter = game_getter
        self._busy_check = busy_check
        self._call_info_getter = call_info_getter
        self.host = str(host)
        self.requested_port = int(port)
        self._poll_interval_s = max(0.5, float(poll_interval_s))
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._poll_thread: Optional[threading.Thread] = None
        self._stop_ev = threading.Event()
        self._ctrl_lock = threading.Lock()

    @property
    def address(self) -> Tuple[str, int]:
        if self._httpd is None:
            return (self.host, self.requested_port)
        addr = self._httpd.server_address
        return (str(addr[0]), int(addr[1]))

    @property
    def url(self) -> str:
        h, p = self.address
        return f"http://{h}:{p}/"

    def refresh_once(self) -> Dict[str, Any]:
        self.telemetry.update_transport(describe_transport_status())
        if callable(self._busy_check) and self._busy_check():
            return {"ok": True, "skipped": "busy"}
        if not self._ctrl_lock.acquire(blocking=False):
            return {"ok": True, "skipped": "lock_busy"}
        try:
            if callable(self._busy_check) and self._busy_check():
                return {"ok": True, "skipped": "busy"}
            game = self._game_getter() if callable(self._game_getter) else None
            if game is None:
                self.telemetry.update_world(status="waiting_game")
                return {"ok": True, "status": "waiting_game"}
            try:
                meta, country, reddots = _sample_game_once(game)
            except (OSError, KeyError, AttributeError, TypeError, ValueError, RuntimeError) as exc:
                self.telemetry.update_world(status="disconnected")
                return {"ok": False, "error": str(exc)}
            self.telemetry.update_world(
                status="connected",
                date=meta["date"],
                date_raw=meta["date_raw"],
                paused=meta["paused"],
                country=country,
                reddots=reddots,
            )
            return {"ok": True, "status": "connected", "date": meta["date"]}
        finally:
            self._ctrl_lock.release()

    def _handle_pause_ctrl(self, game: Any, act: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        if act == "set_pause" and not isinstance(payload.get("paused"), bool):
            raise ValueError("paused 必须为布尔值")
        if callable(self._busy_check) and self._busy_check():
            return {"ok": False, "busy": True, "error": "mcp_tool_busy"}
        with self._ctrl_lock:
            if callable(self._busy_check) and self._busy_check():
                return {"ok": False, "busy": True, "error": "mcp_tool_busy"}
            if act == "toggle_pause":
                cur = _read_pause_flag(game)
                if cur is None:
                    return {"ok": False, "action": act, "error": "pause_flag_unreadable"}
                want = not cur
            else:
                want = bool(payload["paused"])
            now = _write_pause_flag(game, want)
            self.telemetry.update_world(status="connected", paused=now)
            return {"ok": True, "action": act, "paused": now}

    def _handle_speed_ctrl(self, game: Any, payload: Dict[str, Any]) -> Dict[str, Any]:
        raw_spd = payload.get("speed")
        if isinstance(raw_spd, bool) or not isinstance(raw_spd, int):
            raise ValueError("speed 必须为 1..5 的整数")
        if raw_spd < 1 or raw_spd > 5:
            raise ValueError("speed 必须在 1..5 之间")
        if callable(self._busy_check) and self._busy_check():
            return {"ok": False, "busy": True, "error": "mcp_tool_busy"}
        with self._ctrl_lock:
            if callable(self._busy_check) and self._busy_check():
                return {"ok": False, "busy": True, "error": "mcp_tool_busy"}
            fn = getattr(game, "set_game_speed", None)
            if not callable(fn):
                return {"ok": False, "error": "set_game_speed_unavailable"}
            res = fn(raw_spd - 1, measure_seconds=0)
            ok = bool(res.get("ok", True)) if isinstance(res, dict) else bool(res)
            eff_spd = int(res.get("ui_speed") or raw_spd) if isinstance(res, dict) else raw_spd
            if ok:
                self.telemetry.update_world(status="connected", speed=eff_spd)
            return {"ok": ok, "action": "set_speed", "speed": eff_spd, "result": res}

    def handle_action(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        act = str(payload.get("action") or "").strip().lower()
        if act == "refresh":
            return self.refresh_once()
        game = self._game_getter() if callable(self._game_getter) else None
        if game is None:
            return {"ok": False, "error": "game_not_connected"}
        if act in ("toggle_pause", "set_pause"):
            return self._handle_pause_ctrl(game, act, payload)
        if act == "set_speed":
            return self._handle_speed_ctrl(game, payload)
        raise ValueError(f"单人 MCP 遥测台不支持控制动作: {act!r}")

    def _poll_loop(self) -> None:
        while not self._stop_ev.wait(self._poll_interval_s):
            self.refresh_once()

    def start(self) -> str:
        if self._httpd is not None:
            return self.url
        self._stop_ev.clear()
        handler = _make_mcp_handler(self.telemetry, self.handle_action, self._call_info_getter)
        self._httpd = _ExclusiveThreadingHTTPServer((self.host, self.requested_port), handler)
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            kwargs={"poll_interval": 0.2},
            name="siliconokw-mcp-telemetry",
            daemon=True,
        )
        self._thread.start()
        self.telemetry.update_transport(describe_transport_status())
        if callable(self._game_getter):
            self._poll_thread = threading.Thread(
                target=self._poll_loop,
                name="siliconokw-mcp-poller",
                daemon=True,
            )
            self._poll_thread.start()
        return self.url

    def stop(self) -> None:
        self._stop_ev.set()
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None
        if self._poll_thread is not None:
            self._poll_thread.join(timeout=2.0)
            self._poll_thread = None
