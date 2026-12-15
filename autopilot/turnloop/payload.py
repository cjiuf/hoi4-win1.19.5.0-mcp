# -*- coding: utf-8 -*-
"""TurnLoop 唤醒与超时/取消返回体构造器。"""
from __future__ import annotations

import time

from .snapshot import _public


def safe_date_text(g):
    try:
        d = g.date()
        return d.get("text") if isinstance(d, dict) else None
    except Exception:
        return None


def safe_game_speed(g):
    try:
        return g.game_speed() or {}
    except Exception:
        return {}


def safe_is_paused(g):
    try:
        import session as _sess
        return bool(_sess.is_paused(g))
    except Exception:
        return None


def build_ap_summary(g, st):
    if not (st.ap_on and st.ap_mod is not None):
        return None
    ap_st = st.ap_mod.status(g)
    return {
        "active": bool(ap_st.get("active")),
        "phase": ap_st.get("current_phase"),
        "ticks": st.ap_ticks,
        "actions_taken": st.ap_actions_total,
        "wake_triggers": st.ap_wake_triggers,
        "days_elapsed": ap_st.get("days_elapsed"),
        "journal_tail": ap_st.get("journal_tail", [])[-8:],
    }


def _classify_stall_and_wake(
    is_peace_open, clock_stalled, paused_before_force,
    coastal_woke, paradrop_woke, peace_woke, red_dot_blocking, wargoal_woke, cancelled, timed_out,
):
    if is_peace_open:
        stall_reason = "peace_conference_open"
    elif clock_stalled and paused_before_force:
        stall_reason = "game_paused"
    elif clock_stalled:
        stall_reason = "window_minimized_or_unresponsive"
    else:
        stall_reason = None

    for cond, label in (
        (coastal_woke, "coastal_assault"),
        (paradrop_woke, "paradrop_assault"),
        (peace_woke or is_peace_open, "peace_conference"),
        (bool(red_dot_blocking), "red_dot"),
        (wargoal_woke, "wargoal"),
        (cancelled, "cancelled"),
        (timed_out and clock_stalled, "timeout_stalled"),
        (timed_out, "timeout"),
    ):
        if cond:
            return stall_reason, label
    return stall_reason, "signal"


def build_wake_payload(
    g, prev, cur, reasons, st, *,
    t_start, timeout_seconds, timeout_meta, pause_fn, want_pause,
    wartime_micro, timed_out, cancelled, red_dot_blocking,
    ap_floor_woke, paradrop_woke, paradrop_event, coastal_woke, coastal_event, obsolete_unlocked,
):
    """统一组装正常唤醒与超时/取消退出的结构化返回体。"""
    paused_before = safe_is_paused(g)
    peace_woke = bool(cur.get("peace_open") and not (prev or {}).get("peace_open"))
    wargoal_woke = bool(
        prev and (
            ("wargoals" in prev and "wargoals" in cur and (cur["wargoals"] - prev["wargoals"]))
            or ("justifying" in prev and "justifying" in cur and (prev["justifying"] - cur["justifying"]))
        )
    )
    must_pause = (
        want_pause or timed_out or cancelled or bool(red_dot_blocking)
        or peace_woke or wargoal_woke or ap_floor_woke or paradrop_woke or coastal_woke
    )
    paused = pause_fn(g) if must_pause else paused_before
    sp_now = safe_game_speed(g)
    now_h = cur.get("date_raw")
    waited_days = round(((now_h or st.start_hours or 0) - (st.start_hours or 0)) / 24.0, 2)
    is_peace_open = bool(cur.get("peace_open"))
    clock_stalled = bool(((timed_out or cancelled) and waited_days == 0.0) or is_peace_open)
    stall_reason, wake_kind = _classify_stall_and_wake(
        is_peace_open, clock_stalled, paused_before,
        coastal_woke, paradrop_woke, peace_woke, red_dot_blocking, wargoal_woke, cancelled, timed_out,
    )
    ret = {
        "woke_because": reasons,
        "wake_kind": wake_kind,
        "clock_stalled": clock_stalled,
        "timed_out": bool(timed_out or cancelled),
        "effective_timeout_seconds": timeout_seconds,
        "waited_game_days": waited_days,
        "waited_real_seconds": round(time.time() - t_start, 1),
        "date": safe_date_text(g),
        "paused": paused,
        "game_speed": sp_now.get("speed"),
        "game_speed_ui": sp_now.get("ui_speed"),
        "auto_unpaused": st.auto_unpaused,
        "wartime": {"steps": st.war_steps, "changed_since_report": st.war_changed,
                    "last_tick": st.war_last} if wartime_micro else None,
        "state": _public(cur),
    }
    if stall_reason:
        ret["stall_reason"] = stall_reason
    if is_peace_open:
        ret["peace_open"] = True
    ap_summary = build_ap_summary(g, st)
    if ap_summary is not None:
        ret["autopilot"] = ap_summary
        if ap_floor_woke:
            ret["autopilot_woke"] = True
    if isinstance(timeout_meta, dict):
        ret["requested_timeout_seconds"] = timeout_meta.get("requested")
        ret["timeout_max_seconds"] = timeout_meta.get("max_s")
        ret["timeout_clamped"] = bool(timeout_meta.get("clamped"))
    if wargoal_woke:
        ret["wargoal_woke"] = True
        ret["wargoals"] = sorted(cur.get("wargoals") or ())
    if sp_now.get("speed") == 4:
        ret["speed_warning"] = (
            "game is currently at UI speed 5 (uncapped CPU); call "
            "hoi4_set_game_speed(speed=3) to cap at UI speed 4"
        )
    if red_dot_blocking:
        ret["red_dot_paused"] = True
        ret["red_dot_codes"] = [x["code"] for x in red_dot_blocking]
        ret["red_dots"] = red_dot_blocking
    if obsolete_unlocked:
        ret["obsolete_lines"] = obsolete_unlocked
    if paradrop_event is not None:
        ret["paradrop_assault"] = paradrop_event
    if coastal_event is not None:
        ret["coastal_assault"] = coastal_event
    return ret
