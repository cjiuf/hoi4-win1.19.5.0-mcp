# -*- coding: utf-8 -*-
"""进程外轻量本地 Web / OBS 观战台服务器（纯标准库 `ThreadingHTTPServer`，仅监听本机回环）。"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional, Tuple
from urllib.parse import urlparse

from arena.spectator_ui import SPECTATOR_HTML
from arena.telemetry import ArenaTelemetry


def _make_handler(telemetry: ArenaTelemetry):
    class _SpectatorHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return None

        def _send_bytes(self, code: int, content_type: str, payload: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path or "/"
            if path in ("/", "/index.html"):
                self._send_bytes(200, "text/html; charset=utf-8", SPECTATOR_HTML.encode("utf-8"))
                return
            if path == "/api/state":
                body = json.dumps(telemetry.snapshot(), ensure_ascii=False).encode("utf-8")
                self._send_bytes(200, "application/json; charset=utf-8", body)
                return
            if path == "/api/health":
                snap = telemetry.snapshot()
                body = json.dumps(
                    {
                        "ok": True,
                        "match_id": snap["match_id"],
                        "mode": snap["mode"],
                        "status": snap["meta"].get("status"),
                        "date": snap["meta"].get("date"),
                    },
                    ensure_ascii=False,
                ).encode("utf-8")
                self._send_bytes(200, "application/json; charset=utf-8", body)
                return
            self._send_bytes(404, "application/json; charset=utf-8", b'{"error":"not_found"}')

    return _SpectatorHandler


class SpectatorWebServer:
    """托管 `ArenaTelemetry` 的后台本地 HTTP 观战台（默认 127.0.0.1:18420，不触碰游戏渲染线程）。"""

    def __init__(
        self,
        telemetry: ArenaTelemetry,
        *,
        host: str = "127.0.0.1",
        port: int = 18420,
    ) -> None:
        self.telemetry = telemetry
        self.host = str(host)
        self.requested_port = int(port)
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
        handler = _make_handler(self.telemetry)
        self._httpd = ThreadingHTTPServer((self.host, self.requested_port), handler)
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
