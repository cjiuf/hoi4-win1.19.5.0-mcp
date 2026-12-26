# -*- coding: utf-8 -*-
"""红点门禁常量、配置、上下文数据结构与底层通用工具。"""
from __future__ import annotations
from autopilot._diag_util import warn_exc as _diag_warn

import json
import os
import re
import sys
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import session_state as _SS

STRICT_CODES = frozenset({
    "PEACE_CONFERENCE",
    "PENDING_EVENT",
    "NO_FOCUS",
    "IDLE_RESEARCH",
    "CB_AVAILABLE",
    "JUSTIFY_LOST",
    "FRONT_COLLAPSE",
    "HOSTILE_LANDING",
})

NON_IGNORABLE_CODES = STRICT_CODES | frozenset({
    "SUPPLY_CRISIS",
    "FUEL_ZERO",
    "PEACE_OPEN",
})

AUTO_SOLVABLE_CODES = frozenset({
    "EMPTY_CONSTRUCTION",
    "IDLE_MIL",
    "UNASSIGNED_DIVS",
    "ARMY_NO_GENERAL",
    "OBSOLETE_LINE",
})

STREAK_LIMITED_CODES = frozenset(AUTO_SOLVABLE_CODES) | frozenset({
    "PP_CAP",
    "ARMY_XP_CAP",
    "NAVY_XP_CAP",
    "AIR_XP_CAP",
    "SURPLUS_NO_TRAINING",
    "DEFICIT_OVER_TRAINING",
})

_PASSIVE_MISSION_KEYWORDS = (
    "mefo_bills",
    "economy_of_conquest",
    "treaty_renew_mission",
)

_LOW_EFFORT_REASONS = frozenset({
    "ok", "skip", "later", "ignore", "none", "n/a", "na", "pass", "wait", "defer",
    "跳过", "稍后", "先放着", "暂不处理", "忽略", "无", "好的", "等会", "等一下",
})

DEFAULT_CONFIG: Dict[str, Any] = {
    "enabled": True,
    "guard_enabled": os.environ.get("HOI4_RED_DOT_GUARD", "1") != "0",
    "guard_poll_seconds": 1.5,
    "peace_air_navy_block": os.environ.get("HOI4_RED_DOT_PEACE_AIR_NAVY", "0") == "1",
    # 默认启用强 LLM 宽松信任档（关闭文案审查/单日上限/连签封死）；设 HOI4_RED_DOT_STRICT=1 恢复旧严苛模式
    "strict_anti_gaming": os.environ.get("HOI4_RED_DOT_STRICT", "0").strip().lower() in ("1", "true", "yes", "on"),
    "pp_tiers": (500, 800, 1200, 1600),
    "xp_tiers": (150, 280, 400, 480),
    "idle_mil_min": 1,
    "idle_dock_min": 1,
    "civ_full_line": 15,
    "surplus_no_train_rifles": 8000.0,
    "surplus_no_train_manpower": 50000,
    "deficit_over_train_lines": 3,
    "deficit_rifles_max": 1000.0,
    "deficit_equip_ratio_max": 0.85,
    "obsolete_payback_max_days": 45.0,
    "resource_shortage_min": 8.0,
    "resource_shortage_total_min": 12.0,
    "default_snooze_days": 30,
    "max_snooze_days": 120,
    "strict_max_snooze_days": 7,
    "max_acks_per_day": 4,
    "max_consecutive_acks": 2,
    "front_collapse_7d_loss": 10,
    "front_collapse_step_loss": 6,
    "hostile_landing_fast_interval_s": 15.0,
}

CONFIG: Dict[str, Any] = dict(DEFAULT_CONFIG)
_LOCK = threading.RLock()
_STATES: Dict[Tuple[int, str], Dict[str, Any]] = {}
_LAST_FOCUS_CANDS: Dict[Tuple[int, str], Tuple[float, List[Any]]] = {}
_PERSIST_STATE = {"loaded": False}


@dataclass
class RedDotContext:
    """单帧红点扫描共享上下文，供各独立 Detector 共享基础采集数据。"""

    g: Any
    tag: str
    country: Any
    date_text: Optional[str]
    date_raw: Optional[int]
    state: Dict[str, Any]
    at_war: bool
    fast: bool
    config: Dict[str, Any] = field(default_factory=lambda: CONFIG)
    lines: List[Dict[str, Any]] = field(default_factory=list)


def _clear_reddots_caches() -> None:
    _STATES.clear()
    _LAST_FOCUS_CANDS.clear()
    _PERSIST_STATE["loaded"] = False


_SS.register_cache("reddots._STATES", _clear_reddots_caches)


def _is_passive_unsolvable_mission(d: Any) -> bool:
    """判断限时任务是否为不可手动完成的被动周期计时器（如德国 MEFO 账单）。"""
    if not isinstance(d, dict):
        return False
    key = str(d.get("key") or "").lower()
    if any(kw in key for kw in _PASSIVE_MISSION_KEYWORDS):
        return True
    avail = str(d.get("available") or "").lower()
    if re.search(r"\balways\s*=\s*no\b", avail) and d.get("is_good") is not False:
        return True
    return False


def _state_key(g: Any) -> Tuple[int, str]:
    pid = getattr(getattr(g, "p", None), "pid", None)
    try:
        tag = g.player_tag()
    except Exception:
        tag = None
    return (int(pid) if pid is not None else 0, str(tag or "?").upper())


def _empty_state() -> Dict[str, Any]:
    return {
        "acks": {},
        "seen_decisions": set(),
        "seen_decisions_init": False,
        "seen_news_events": set(),
        "braked_sigs": {},
        "ack_streaks": {},
        "daily_ack_log": {},
        "active_justifying": set(),
        "lost_justifying": set(),
        "last_date_raw": None,
        "territory_ring": [],
    }


def load_persisted(state_path: str) -> None:
    if _PERSIST_STATE["loaded"]:
        return
    _PERSIST_STATE["loaded"] = True
    if not state_path or not os.path.isfile(state_path):
        return
    try:
        with open(state_path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        if not isinstance(raw, dict):
            return
        for k_str, st in (raw.get("states") or {}).items():
            if not isinstance(st, dict) or ":" not in k_str:
                continue
            pid_s, tag = k_str.split(":", 1)
            try:
                key = (int(pid_s), tag)
            except ValueError:
                continue
            row = _empty_state()
            row["acks"] = dict(st.get("acks") or {})
            row["seen_decisions"] = set(st.get("seen_decisions") or ())
            row["seen_decisions_init"] = bool(st.get("seen_decisions_init", False))
            row["seen_news_events"] = set(st.get("seen_news_events") or ())
            row["braked_sigs"] = dict(st.get("braked_sigs") or {})
            row["ack_streaks"] = dict(st.get("ack_streaks") or {})
            row["daily_ack_log"] = dict(st.get("daily_ack_log") or {})
            row["active_justifying"] = set(st.get("active_justifying") or ())
            row["lost_justifying"] = set(st.get("lost_justifying") or ())
            row["last_date_raw"] = st.get("last_date_raw")
            row["territory_ring"] = list(st.get("territory_ring") or ())
            _STATES[key] = row
    except Exception as _exc:
        _diag_warn('autopilot.reddots.rules.load_persisted', _exc)


def save_persisted(state_path: str) -> None:
    try:
        payload: Dict[str, Any] = {"version": 1, "states": {}}
        for (pid, tag), st in _STATES.items():
            payload["states"]["%d:%s" % (pid, tag)] = {
                "acks": st.get("acks") or {},
                "seen_decisions": sorted(st.get("seen_decisions") or ()),
                "seen_decisions_init": bool(st.get("seen_decisions_init", False)),
                "seen_news_events": sorted(st.get("seen_news_events") or ()),
                "braked_sigs": st.get("braked_sigs") or {},
                "ack_streaks": st.get("ack_streaks") or {},
                "daily_ack_log": st.get("daily_ack_log") or {},
                "active_justifying": sorted(st.get("active_justifying") or ()),
                "lost_justifying": sorted(st.get("lost_justifying") or ()),
                "last_date_raw": st.get("last_date_raw"),
                "territory_ring": list(st.get("territory_ring") or ())[-16:],
            }
        _SS.ensure_parent(state_path)
        tmp = state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, state_path)
    except Exception as _exc:
        _diag_warn('autopilot.reddots.rules.save_persisted', _exc)


def _tier_for(value: Any, tiers: Any) -> Optional[int]:
    if value is None:
        return None
    hit = None
    for t in tiers:
        if float(value) >= float(t):
            hit = int(t)
    return hit


def _date_info(g: Any) -> Tuple[Optional[str], Optional[int]]:
    date_text, date_raw = None, None
    try:
        d = g.date()
        if isinstance(d, dict):
            date_text = d.get("text")
            date_raw = d.get("raw")
    except Exception as _exc:
        _diag_warn('autopilot.reddots.rules._date_info', _exc)
    if date_raw is None:
        try:
            date_raw = g.date_raw()
        except Exception as _exc:
            _diag_warn('autopilot.reddots.rules._date_info', _exc)
    return date_text, date_raw


def _force_pause_safe(g: Any) -> Optional[bool]:
    """零注入急刹：优先直写 1 字节 idler 暂停标志，兜底走 session.pause。"""
    try:
        import session as _sess

        p = getattr(g, "p", None)
        if p is not None and sys.platform == "win32":
            idler = p.u64(p.base + _sess.G_IDLER)
            if idler:
                p.write(idler + _sess.IDLER_PAUSED, b"\x01")
                return bool(p.u8(idler + _sess.IDLER_PAUSED))
        ok, _ = _sess.pause(g, True)
        if ok:
            return True
    except Exception as _exc:
        _diag_warn('autopilot.reddots.rules._force_pause_safe', _exc)
    try:
        import session as _sess

        ok, _ = _sess.pause(g, True)
        return bool(ok)
    except Exception:
        return None


def _is_paused_fast(g: Any) -> Optional[bool]:
    try:
        import session as _sess

        p = getattr(g, "p", None)
        if p is not None and sys.platform == "win32":
            idler = p.u64(p.base + _sess.G_IDLER)
            if idler:
                return bool(p.u8(idler + _sess.IDLER_PAUSED))
        return bool(_sess.is_paused(g))
    except Exception:
        return None


def _is_at_war(g: Any) -> bool:
    try:
        import combat

        return bool(combat.enemy_tags(g))
    except Exception:
        return False


def _oi_ready(g: Any, fast: bool = False) -> bool:
    if getattr(g, "_oi", None) is not None:
        return True
    if fast:
        return False
    try:
        import fastmem as _fm

        if getattr(_fm, "AVAILABLE", False):
            _ = g.oi
            return getattr(g, "_oi", None) is not None
    except Exception as _exc:
        _diag_warn('autopilot.reddots.rules._oi_ready', _exc)
    return False


def _make_item(
    code: str,
    title: str,
    detail: Dict[str, Any],
    suggested_actions: List[str],
    *,
    severity: str = "block",
    tier: int = 1,
    signature: Optional[str] = None,
    housekeepable: bool = False,
) -> Dict[str, Any]:
    is_strict = code in STRICT_CODES and severity != "advisory"
    eff_sev = "strict" if is_strict else severity
    return {
        "code": code,
        "severity": eff_sev,
        "tier": tier,
        "signature": str(signature if signature is not None else "%s:%s" % (code, tier)),
        "title": title,
        "detail": detail,
        "can_ack": eff_sev != "advisory",
        "force_ack_only": is_strict,
        "housekeepable": bool(housekeepable),
        "suggested_actions": list(suggested_actions),
    }
