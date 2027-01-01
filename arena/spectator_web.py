# -*- coding: utf-8 -*-
"""进程外轻量本地 Web / OBS 观战台服务器（纯标准库 `ThreadingHTTPServer`，仅监听本机回环）。"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import urlparse

from arena.spectator_ui import SPECTATOR_HTML
from arena.telemetry import ArenaTelemetry

ActionHandler = Callable[[Dict[str, Any]], Dict[str, Any]]
_MAX_POST_BYTES = 16384
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class _ExclusiveThreadingHTTPServer(ThreadingHTTPServer):
    """禁用 Windows SO_REUSEADDR 双绑，避免多进程静默抢占同一回环端口。"""

    allow_reuse_address = False


def _origin_is_loopback(origin: str) -> bool:
    if not origin:
        return True
    parsed = urlparse(origin)
    return parsed.scheme in ("http", "https") and (parsed.hostname or "").lower() in _LOOPBACK_HOSTS


def _make_handler(
    telemetry: ArenaTelemetry,
    action_handler: Optional[ActionHandler] = None,
):
    class _SpectatorHandler(BaseHTTPRequestHandler):
        timeout = 5.0

        def log_message(self, format: str, *args: Any) -> None:
            return None

        def _send_bytes(self, code: int, content_type: str, payload: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

        def _send_json(self, code: int, obj: Dict[str, Any]) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self._send_bytes(code, "application/json; charset=utf-8", body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path or "/"
            if path in ("/", "/index.html"):
                self._send_bytes(200, "text/html; charset=utf-8", SPECTATOR_HTML.encode("utf-8"))
                return
            if path == "/api/state":
                self._send_json(200, telemetry.snapshot())
                return
            if path == "/api/health":
                snap = telemetry.snapshot()
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "source": "arena",
                        "match_id": snap["match_id"],
                        "mode": snap["mode"],
                        "status": snap["meta"].get("status"),
                        "date": snap["meta"].get("date"),
                        "interactive": action_handler is not None,
                    },
                )
                return
            self._send_json(404, {"error": "not_found"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if (parsed.path or "/") != "/api/action":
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
            raw = self.rfile.read(clen)
            try:
                payload = json.loads(raw.decode("utf-8"))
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
            code = 200 if res.get("ok", True) else 400
            self._send_json(code, res)

    return _SpectatorHandler


class SpectatorWebServer:
    """托管 `ArenaTelemetry` 的后台本地 HTTP 观战台（默认 127.0.0.1:18420，不触碰游戏渲染线程）。"""

    def __init__(
        self,
        telemetry: ArenaTelemetry,
        *,
        host: str = "127.0.0.1",
        port: int = 18420,
        action_handler: Optional[ActionHandler] = None,
    ) -> None:
        self.telemetry = telemetry
        self.host = str(host)
        self.requested_port = int(port)
        self._action_handler = action_handler
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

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

    @property
    def obs_url(self) -> str:
        return f"{self.url}?obs=1"

    def start(self) -> str:
        if self._httpd is not None:
            return self.url
        handler = _make_handler(self.telemetry, action_handler=self._action_handler)
        self._httpd = _ExclusiveThreadingHTTPServer((self.host, self.requested_port), handler)
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            kwargs={"poll_interval": 0.2},
            name="siliconokw-spectator-web",
            daemon=True,
        )
        self._thread.start()
        return self.url

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None
