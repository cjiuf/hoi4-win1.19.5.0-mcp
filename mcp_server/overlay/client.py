# -*- coding: utf-8 -*-
"""悬浮窗统一数据源客户端与双模式（Arena / 单人 MCP）视图模型规整器。"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

DEFAULT_ARENA_URL = "http://127.0.0.1:18420"
DEFAULT_MCP_URL = "http://127.0.0.1:18421"

HttpGetFn = Callable[[str, float], Dict[str, Any]]
HttpPostFn = Callable[[str, Dict[str, Any], float], Dict[str, Any]]

_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _assert_http_url(url: str) -> None:
    scheme = (urllib.parse.urlparse(url).scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"非法 URL 协议: {scheme!r}")


def _default_get_json(url: str, timeout_s: float) -> Dict[str, Any]:
    _assert_http_url(url)
    req = urllib.request.Request(url, method="GET")
    with _NO_PROXY_OPENER.open(req, timeout=max(0.2, float(timeout_s))) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _default_post_json(url: str, payload: Dict[str, Any], timeout_s: float) -> Dict[str, Any]:
    _assert_http_url(url)
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with _NO_PROXY_OPENER.open(req, timeout=max(0.3, float(timeout_s))) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            return {"ok": False, "error": f"HTTP {exc.code}: {raw[:120]}"}
        return {"ok": False, "error": f"HTTP {exc.code}: {raw[:120]}"}


def _norm_base(url: str) -> str:
    return str(url or "").strip().rstrip("/")


def _normalize_arena_view(
    raw: Dict[str, Any], meta: Dict[str, Any], *, mcp_online: bool
) -> Dict[str, Any]:
    roster = raw.get("roster") if isinstance(raw.get("roster"), dict) else {}
    latest = raw.get("latest_countries") if isinstance(raw.get("latest_countries"), dict) else {}
    rows: List[Dict[str, Any]] = []
    targets: List[str] = []
    default_sender = "HUMAN"
    ordered_tags = list(dict.fromkeys(list(roster.keys()) + list(latest.keys())))
    for tag in ordered_tags:
        rinfo = roster.get(tag) or {}
        cinfo = latest.get(tag) or {}
        role = str(rinfo.get("role") or "ai")
        if role == "human" and default_sender == "HUMAN":
            default_sender = tag
        if role != "human":
            targets.append(tag)
        rows.append({
            "tag": tag,
            "label": str(rinfo.get("model_label") or tag),
            "role": role,
            "color": str(rinfo.get("color") or "#38bdf8"),
            "civ": int(cinfo.get("civ") or 0),
            "mic": int(cinfo.get("mic") or 0),
            "dockyards": int(cinfo.get("dockyards") or 0),
            "divisions": int(cinfo.get("divisions") or 0),
            "states": int(cinfo.get("states") or 0),
            "at_war": bool(cinfo.get("at_war")),
        })
    if targets:
        targets.append("ALL")
    mode_raw = str(raw.get("mode") or "lockstep")
    turn_no = meta.get("turn") if mode_raw == "lockstep" else meta.get("tick")
    return {
        "connected": True,
        "source": "arena",
        "mode_label": f"ARENA·{mode_raw} #{turn_no or 0}",
        "date": str(meta.get("date") or "--"),
        "paused": meta.get("paused"),
        "status": str(meta.get("status") or "ready"),
        "arena_online": True,
        "mcp_online": mcp_online,
        "countries": rows,
        "thoughts": list(raw.get("thoughts") or [])[-16:],
        "diplomacy": list(raw.get("diplomacy") or [])[-20:],
        "executions": list(raw.get("executions") or [])[-16:],
        "cable_targets": targets or ["ALL"],
        "default_sender": default_sender,
        "mcp_country": {},
        "mcp_reddots": [],
        "mcp_calls": [],
        "transport_label": "hoi4_bridge",
        "running_call": None,
    }


def _normalize_mcp_view(
    raw: Dict[str, Any], meta: Dict[str, Any], *, arena_online: bool
) -> Dict[str, Any]:
    tr = meta.get("transport") if isinstance(meta.get("transport"), dict) else {}
    t_mode = str(tr.get("mode") or "winject")
    dll_up = bool(tr.get("dll_connected"))
    return {
        "connected": True,
        "source": "mcp",
        "mode_label": f"MCP·{meta.get('profile', 'full')}",
        "date": str(meta.get("date") or "--"),
        "paused": meta.get("paused"),
        "status": str(meta.get("status") or "waiting_game"),
        "arena_online": arena_online,
        "mcp_online": True,
        "countries": [],
        "thoughts": [],
        "diplomacy": [],
        "executions": [],
        "cable_targets": [],
        "default_sender": "HUMAN",
        "mcp_country": dict(raw.get("country") or {}),
        "mcp_reddots": list(raw.get("reddots") or [])[:12],
        "mcp_calls": list(raw.get("calls") or [])[-18:],
        "transport_label": f"{t_mode} ({'DLL已连' if dll_up else 'winject'})",
        "running_call": meta.get("running_call"),
        "running_s": meta.get("running_s", 0.0),
    }


def normalize_overlay_view(
    raw: Optional[Dict[str, Any]],
    *,
    source: str,
    arena_online: bool = False,
    mcp_online: bool = False,
) -> Dict[str, Any]:
    """把 Arena 或单人 MCP 的原始 `/api/state` 规整为 HUD 统一渲染模型。"""
    if not isinstance(raw, dict):
        return {
            "connected": False,
            "source": "offline",
            "mode_label": "待机等待",
            "date": "--",
            "paused": None,
            "status": "offline",
            "arena_online": arena_online,
            "mcp_online": mcp_online,
            "countries": [],
            "thoughts": [],
            "diplomacy": [],
            "executions": [],
            "cable_targets": [],
            "default_sender": "HUMAN",
            "mcp_country": {},
            "mcp_reddots": [],
            "mcp_calls": [],
            "transport_label": "--",
            "running_call": None,
        }
    meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
    if source == "arena":
        return _normalize_arena_view(raw, meta, mcp_online=mcp_online)
    return _normalize_mcp_view(raw, meta, arena_online=arena_online)


class OverlayDataClient:
    """统一轮询 Arena 与单人 MCP 本地遥测端，并转发交互控制指令。"""

    def __init__(
        self,
        *,
        mode: str = "auto",
        arena_url: str = DEFAULT_ARENA_URL,
        mcp_url: str = DEFAULT_MCP_URL,
        timeout_s: float = 0.8,
        get_json: Optional[HttpGetFn] = None,
        post_json: Optional[HttpPostFn] = None,
    ) -> None:
        self.mode = str(mode or "auto").strip().lower()
        self.arena_url = _norm_base(arena_url)
        self.mcp_url = _norm_base(mcp_url)
        self.timeout_s = max(0.2, float(timeout_s))
        self._get = get_json or _default_get_json
        self._post = post_json or _default_post_json
        self.active_source: str = "offline"
        self.preferred_source: Optional[str] = None if self.mode == "auto" else self.mode
        self._miss_skip: Dict[str, int] = {"arena": 0, "mcp": 0}

    def set_preferred_source(self, source: Optional[str]) -> None:
        if source in ("arena", "mcp"):
            self.preferred_source = source
            self._miss_skip[source] = 0
        else:
            self.preferred_source = None

    def _try_fetch(self, base_url: str) -> Optional[Dict[str, Any]]:
        if not base_url:
            return None
        try:
            data = self._get(f"{base_url}/api/state", self.timeout_s)
            return data if isinstance(data, dict) else None
        except (OSError, ValueError, urllib.error.URLError, RuntimeError):
            return None

    def _fetch_with_backoff(self, src: str, base_url: str, *, allow_skip: bool) -> Optional[Dict[str, Any]]:
        if allow_skip and self._miss_skip.get(src, 0) > 0:
            self._miss_skip[src] -= 1
            return None
        data = self._try_fetch(base_url)
        self._miss_skip[src] = 0 if data is not None else (3 if allow_skip else 0)
        return data

    def poll(self) -> Dict[str, Any]:
        arena_data: Optional[Dict[str, Any]] = None
        mcp_data: Optional[Dict[str, Any]] = None
        order: Tuple[str, ...]
        if self.preferred_source == "mcp":
            order = ("mcp", "arena") if self.mode == "auto" else ("mcp",)
        elif self.preferred_source == "arena":
            order = ("arena", "mcp") if self.mode == "auto" else ("arena",)
        else:
            order = ("arena", "mcp")

        any_online = self.active_source in ("arena", "mcp")
        for src in order:
            skip_ok = any_online and src != self.active_source
            if src == "arena":
                arena_data = self._fetch_with_backoff("arena", self.arena_url, allow_skip=skip_ok)
            elif src == "mcp":
                mcp_data = self._fetch_with_backoff("mcp", self.mcp_url, allow_skip=skip_ok)

        chosen_src = "offline"
        chosen_raw: Optional[Dict[str, Any]] = None
        for src in order:
            cand = arena_data if src == "arena" else mcp_data
            if cand is not None:
                chosen_src = src
                chosen_raw = cand
                break

        self.active_source = chosen_src
        return normalize_overlay_view(
            chosen_raw,
            source=chosen_src,
            arena_online=(arena_data is not None),
            mcp_online=(mcp_data is not None),
        )

    def send_action(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        base = self.arena_url if self.active_source == "arena" else (
            self.mcp_url if self.active_source == "mcp" else ""
        )
        if not base:
            return {"ok": False, "error": "overlay_not_connected"}
        try:
            return self._post(f"{base}/api/action", payload, max(1.5, self.timeout_s * 2))
        except (OSError, ValueError, urllib.error.URLError, RuntimeError) as exc:
            return {"ok": False, "error": str(exc)}
