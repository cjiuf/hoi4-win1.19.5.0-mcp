"""核心时钟推进、暂停/恢复、回合等待与红点门禁工具（拆自 mcp/tools/core.py）。"""
from __future__ import annotations

import sys
import time as _t

from .common import (
    MAX_PAUSE_HOURS,
    PAUSE_COOLDOWN_S,
    _BOOL,
    _CALL,
    _INT,
    _PAUSE_LAST,
    _STR,
    _is_pid_alive,
    _looks_like_dead_read,
    _refuse_unpause_with_empty_orders,
    _srv,
    game,
    register_tools,
    tool,
)

_WALL_CAP = 45.0
_STALL_POLLS = 40  # 10 秒游戏时间零推进即视作弹窗或最小化阻塞


def _poll_hours_loop(g, start: int, deadline: int):
    """按 0.25s 间隔轮询时钟推进直到达成目标/卡死/墙钟上限，随后最多重试 3 次重新暂停。"""
    import session as _session

    t0 = _t.time()
    cur, prev, stalled, read_err = start, start, 0, None
    while _t.time() - t0 < _WALL_CAP:
        try:
            cur = int(g.date()["raw"])
        except Exception as exc:
            read_err = repr(exc)
            break
        if cur >= deadline:
            break
        stalled = stalled + 1 if cur == prev else 0
        prev = cur
        if stalled >= _STALL_POLLS:
            break
        _t.sleep(0.25)

    ok_p, msg_p = False, "not attempted"
    pid_now = getattr(getattr(g, "p", None), "pid", None)
    if _is_pid_alive(pid_now):
        for _ in range(3):
            try:
                ok_p, msg_p = _session.pause(g, True)
            except Exception as exc:
                ok_p, msg_p = False, repr(exc)
            if ok_p or not _is_pid_alive(pid_now):
                break
            _t.sleep(1.0)
    else:
        msg_p = read_err or ("process pid=%s has terminated" % pid_now)

    _PAUSE_LAST[0] = _t.time()
    return {
        "cur": cur,
        "stalled": stalled,
        "read_err": read_err,
        "ok_p": ok_p,
        "msg_p": msg_p,
        "pid_now": pid_now,
        "wall_cap_hit": (_t.time() - t0) >= _WALL_CAP,
    }


def _annotate_window_and_crash(out: dict, pid_now, read_err, msg_p, stalled: int) -> bool:
    """补充窗口状态、进程崩溃检测与卡死原因提示；进程已死时返回 True。"""
    try:
        import windowstate
        out["window"] = windowstate.state(pid_now)
    except Exception as exc:
        out["window"] = {"error": repr(exc)}

    win = out.get("window") or {}
    proc_dead = (not _is_pid_alive(pid_now)) or (
        (_looks_like_dead_read(read_err) or _looks_like_dead_read(msg_p))
        and win.get("hwnd") is None
    )
    if proc_dead:
        out["ok"] = False
        out["process_dead"] = True
        out["blocked_by"] = "process_dead"
        out["error"] = (
            "hoi4.exe (pid=%s) has terminated or crashed during hoi4_pause_in_hours"
            % pid_now
        )
        out["hint"] = (
            "HOI4 进程（pid=%s）已退出/崩溃（并非事件弹窗阻塞）。"
            "请检查 Documents/Paradox Interactive/Hearts of Iron IV/crashes 或 Windows 事件日志，"
            "重启游戏并加载最近存档。" % pid_now
        )
        return True

    if stalled >= _STALL_POLLS:
        if win.get("minimized") or win.get("visible") is False:
            out["blocked_by"] = (
                "window_minimized" if win.get("minimized") else "window_hidden"
            )
            out["hint"] = (
                "the HOI4 window is %s -- a minimised/hidden window freezes "
                "the simulation completely (measured: 5 h wall clock = 0 "
                "game days, 100 s after restoring = 47 game days). Restore "
                "the window and call again."
                % ("minimised" if win.get("minimized") else "hidden")
            )
        else:
            out["hint"] = (
                "the clock did not move for 10 s -- a World-News / event "
                "dialog is almost certainly open and is holding the clock "
                "(window focused=%s title=%r). Read `pending(g)` and "
                "answer it in game."
                % (win.get("focused"), win.get("title"))
            )
    return False


def _pause(a):
    """无控制台纯内存轮询推进 N 小时并重新暂停。"""
    import session as _session

    g = game()
    hours = int(a["hours"])
    if hours <= 0:
        return {"result": {"ok": False, "posted": 0, "hours_requested": hours,
                           "error": "hours must be > 0"}, "date": g.date()}
    if hours > MAX_PAUSE_HOURS:
        return {"result": {"ok": False, "posted": 0, "hours_requested": hours,
                           "max_hours": MAX_PAUSE_HOURS,
                           "error": ("hours=%d is over the hard cap of %d per call. "
                                     "Split it into several calls; the cap and the "
                                     "20 s cooldown exist because repeated "
                                     "pause_in_hours calls crashed the game twice on "
                                     "2026-11-17." % (hours, MAX_PAUSE_HOURS))},
                "date": g.date()}

    waited = 0.0
    gap = _t.time() - _PAUSE_LAST[0]
    if gap < PAUSE_COOLDOWN_S:
        waited = round(PAUSE_COOLDOWN_S - gap, 1)
        _t.sleep(waited)

    start = int(g.date()["raw"])
    bad = _refuse_unpause_with_empty_orders(g)
    if bad:
        return {"result": dict(bad, hours_requested=hours, posted=0), "date": g.date()}
    try:
        from mcp_server.runtime import get_reddots
        _rd = get_reddots()
        rd_gate = _rd.check_unpause_gate(g, ensure_paused=True)
        if rd_gate:
            return {"result": dict(rd_gate, hours_requested=hours, posted=0), "date": g.date()}
    except Exception as exc:
        import diag as _diag
        _diag.warn("mcp.core_clock.unpause_gate", exc)

    ok_un, msg_un = _session.pause(g, False)
    if not ok_un:
        return {"result": {"ok": False, "posted": 0, "hours_requested": hours,
                           "unpause": msg_un,
                           "error": "could not resume the game: %s" % (msg_un or "unknown reason")},
                "date": g.date()}

    st = _poll_hours_loop(g, start, start + hours)
    dt = st["cur"] - start
    out = {
        "ok": bool(st["ok_p"]),
        "hours_requested": hours,
        "hours_run": dt,
        "days_run": round(dt / 24.0, 2),
        "unpause": msg_un,
        "pause": st["msg_p"],
        "waited_for_cooldown_s": waited,
        "wall_cap_hit": st["wall_cap_hit"],
        "stalled": st["stalled"] >= _STALL_POLLS,
    }
    if st["read_err"]:
        out["read_error"] = st["read_err"]
    if dt < 0 or (hours and dt > hours * 8):
        out["clock_unreliable"] = True
        out["hours_run"] = None
        out["days_run"] = None
        out["hint"] = (
            "the in-game clock JUMPED during this call (%d -> %d, "
            "delta %s h on a %d h request): the date address drifted. "
            "Treat this call as 'advanced an unknown amount' and read "
            "hoi4_date.source / log_raw before trusting any date."
            % (start, st["cur"], dt, hours)
        )
    if out["hours_run"] is not None and out["hours_run"] < hours and not out["stalled"]:
        out.setdefault(
            "hint",
            "only %d of %d hours elapsed (wall cap %.0f s). The clock is "
            "fine -- call again for the rest; the 20 s cooldown is "
            "automatic." % (out["hours_run"], hours, _WALL_CAP),
        )
    if _annotate_window_and_crash(out, st["pid_now"], st["read_err"], st["msg_p"], st["stalled"]):
        return {"result": out, "date": None}
    if not st["ok_p"]:
        out["hint"] = out.get("hint", "") + " WARNING: the game may still be RUNNING unpaused."
    try:
        date_now = g.date()
    except Exception:
        date_now = None
    return {"result": out, "date": date_now}


def _annotate_win_pause_blocked(g, out: dict):
    """解冻失败（标志位为 0 但时钟不动）时，探测事件弹窗或模态窗口并填充提示。"""
    out["blocked_by"] = "modal_window"
    try:
        import events_win
        pend = events_win.pending(g)
    except Exception:
        pend = []
    if pend:
        out["blocked_by"] = "event_popup"
        out["pending_events"] = [r.get("event_id") for r in pend][:8]
        out["hint"] = (
            "有 %d 个事件弹窗待回答，游戏被它们自己暂停了（不是玩家暂停）。"
            "用 hoi4_events 查看，再用 hoi4_select_event_option(write=true) 回答。"
            % len(pend)
        )
    else:
        out["hint"] = (
            "暂停字节已经是 0，但时钟仍不动：屏幕上有一个模态窗口（新闻/"
            "事件弹窗或菜单）压着游戏。它不在 CGameState 的待回答事件数组里，"
            "工具无法代答——请关掉这个窗口，然后重新调用 hoi4_pause(false)。"
        )


def _pause_game(a):
    import session

    g = game()
    want_paused = a.get("paused", True)
    if not want_paused:
        bad = _refuse_unpause_with_empty_orders(g)
        if bad:
            return bad
        try:
            from mcp_server.runtime import get_reddots
            _rd = get_reddots()
            gate = _rd.check_unpause_gate(
                g, ack_red_dots=a.get("ack_red_dots"), ensure_paused=True,
            )
            if gate:
                return gate
        except Exception as exc:
            import diag as _diag
            _diag.warn("mcp.core_clock.pause_gate", exc)
    ok, msg = session.pause(g, want_paused, a.get("who"))
    m_str = str(msg or "")
    out = {
        "ok": bool(ok),
        "changed": bool(ok and not m_str.startswith("already")),
        "requested": bool(want_paused),
    }
    if msg:
        if m_str.startswith("already "):
            out["note"] = m_str
        elif m_str.startswith("unverified"):
            out["note"] = m_str
            out["clock_verified"] = False
        else:
            out["warning"] = m_str
    if ok and not msg:
        out["clock_verified"] = True
    out["method"] = (
        "idler+0x6C1 (the byte the SPACE key toggles)"
        if sys.platform == "win32" else "CPauseGame"
    )
    if sys.platform == "win32":
        out["multiplayer_note"] = (
            "Windows PE: pause and resume are the single byte "
            "idler+0x6C1, written exactly the way the game's own "
            "SPACE handler writes it (hoi4.exe+0xE48C36: "
            "'cmp [rbx+0x6C1],0 / sete al / mov [rbx+0x6C1],al'). "
            "Both directions verified on 1.19.5.0 PE (current pid %s): "
            "1 freezes the clock, 0 lets it run. Success is judged by the "
            "clock, not the flag, so a frozen clock with the flag "
            "already 0 is reported as a second pause source (event "
            "popup / menu) instead of a fake success; when the "
            "process's date reader is itself stuck on game.log the "
            "reply carries clock_verified:false rather than inventing "
            "either verdict. In a real multiplayer session the host "
            "owns this state." % getattr(getattr(g, "p", None), "pid", "?")
        )
        if (not ok) and (not want_paused):
            _annotate_win_pause_blocked(g, out)
    return out


def _world_snapshot(a):
    from mcp_server.runtime import get_turnloop
    turnloop = get_turnloop()
    return turnloop._public(turnloop.snapshot(game()))


def _wait_for(a):
    from mcp_server.runtime import get_turnloop
    turnloop = get_turnloop()
    tl = turnloop.TurnLoop(game(), poll=a.get("poll_seconds", 1.5))
    until = a.get("until_date")
    tm = turnloop.resolve_wait_timeout(requested=a.get("timeout_seconds"))
    _raw_sigs = a.get("signals")
    signals = turnloop.ALL_SIGNALS if _raw_sigs is None else tuple(_raw_sigs)
    return tl.wait(
        max_days=a.get("max_days", 7),
        until_date=tuple(until) if until else None,
        signals=signals,
        pp_threshold=a.get("political_power"),
        timeout_seconds=tm["effective"],
        pause_on_wake=a.get("pause_on_wake", False),
        wartime_micro=a.get("wartime_micro", False),
        wartime_enemy=a.get("wartime_enemy"),
        wartime_interval_days=a.get("wartime_interval_days", 3),
        wartime_report_days=a.get("wartime_report_days", 15),
        stop_event=_CALL.get("cancel"),
        respect_red_dots=bool(a.get("respect_red_dots", True)),
        wake_on_battle=bool(a.get("wake_on_battle", False)),
        timeout_meta=tm,
        autopilot=a.get("autopilot"),
        fast_forward=bool(a.get("fast_forward", False)),
    )


def _red_dots(a):
    from mcp_server.runtime import get_reddots
    _rd = get_reddots()
    return _rd.evaluate(game(), fast=bool(a.get("fast", False)))


def _ack_red_dot(a):
    from mcp_server.runtime import get_reddots
    _rd = get_reddots()
    return _rd.ack(
        game(),
        code=a["code"],
        reason=a["reason"],
        snooze_days=a.get("snooze_days"),
        force=bool(a.get("force", False)),
    )


def _red_dot_guard(a):
    from mcp_server.runtime import get_reddots
    _rd = get_reddots()
    cfg_updates = {
        k: a[k] for k in ("enabled", "guard_enabled", "peace_air_navy_block", "guard_poll_seconds")
        if k in a and a[k] is not None
    }
    if cfg_updates:
        _rd.configure(**cfg_updates)
    if a.get("guard_enabled") is False:
        _rd.stop_guard()
    elif a.get("guard_enabled") is True:
        _rd.start_guard(lambda: _srv()._g, busy_check=lambda: bool(_CALL.get("name")))
    return {"ok": True, "guard": _rd.guard_status()}


def register_pause_in_hours():
    tool(
        "hoi4_pause_in_hours",
        "Run for N in-game hours, then pause. For turn-based play. Hard cap 300 hours "
        "per call, and a 20 s cooldown is enforced after every call (both limits exist "
        "because repeated use crashed the game on 2026-11-17).",
        {"hours": _INT},
        ["hours"],
    )(_pause)


_TAIL_CLOCK_SPECS = [
    (
        "hoi4_pause",
        "Pause or resume -- the same state change the player's SPACE key makes. On the "
        "Windows build this is the engine's own pause byte (idler+0x6C1), written the way "
        "the game's SPACE handler writes it; on Linux it goes through CPauseGame. The "
        "clock is sampled before and after (a paused game must show two identical "
        "date_raw() reads), so success is never judged from the flag alone. "
        "When resuming (paused=false), the red-dot gate blocks unpause if unresolved "
        "events/focus/research/PP>=500/XP>=100/idle factories/new decisions exist; "
        "resolve them first or pass ack_red_dots=[{code, reason, snooze_days, force}].",
        {"paused": _BOOL, "who": _STR,
         "ack_red_dots": {"type": "array",
                          "description": "Optional red-dot acknowledgements to apply before resuming",
                          "items": {"type": "object"}}},
        None, _pause_game,
    ),
    (
        "hoi4_world_snapshot",
        "Current value of every watched signal: focus, research slots, available decisions, "
        "idle military factories, construction queue, divisions ready to deploy, wars and "
        "battles, political power. PURE READS. Never stops the game, no desync risk in "
        "multiplayer. hoi4_wait_for compares these snapshots to work out why it woke up.",
        None, None, _world_snapshot,
    ),
    (
        "hoi4_wait_for",
        "SLEEP AND WAKE AT THE RIGHT MOMENT. Say 'do not disturb me until X' and this watches "
        "the game and returns when something happens, instead of burning tokens checking every "
        "second. Wakes on: focus completed, research finished or a slot freed, a new decision "
        "became available, military factories went idle, construction queue emptied, a division "
        "is ready to deploy, WAR was declared, a new battle started, political power threshold. "
        "Even if none of that happens it ALWAYS returns when max_days runs out, there is no "
        "path that waits forever. If the game is paused, timeout_seconds is the real-time "
        "safety brake. The reply says what woke it and the current state.",
        {"max_days": {"type": "integer",
                      "description": "Wake after at most this many IN-GAME days (default 7)"},
         "until_date": {"type": "array", "items": {"type": "integer"},
                        "description": "[year, month, day]. Sleep until this date"},
         "signals": {"type": "array", "items": {"type": "string"},
                     "description": "Signals to watch: focus, research, decisions, events, production, "
                                    "construction, deployment, war (war declared/ended), peace (peace conference opened), "
                                    "wargoal (new CB available or justification ended/lost; always force-pauses), "
                                    "battles, political_power, housekeep. Pass [] to wait purely until max_days / until_date "
                                    "(no signal wakes except red dots if respect_red_dots=true)."},
         "wake_on_battle": {"type": "boolean",
                            "description": "Wake on every new individual land battle (default false; "
                                           "war declaration/end still wakes under 'war')"},
         "political_power": {"type": "integer",
                             "description": "Wake when political power reaches this value"},
         "poll_seconds": {"type": "number", "description": "Poll interval in seconds (default 1.5; auto-tightened near max_days to avoid overshoot)"},
         "timeout_seconds": {"type": "integer",
                             "description": "Real-time safety brake in seconds, clamped to min(requested, HOI4_WAIT_MAX_S) "
                                            "(default 26s, shared with hoi4_wait_and_brief; set HOI4_WAIT_MAX_S=38..90 for longer clients). "
                                            "Actual effective value is echoed in effective_timeout_seconds."},
         "pause_on_wake": {"type": "boolean",
                           "description": "Pause on wake (timeout, red dots, peace conference, and wargoal/CB always pause unconditionally)"},
         "wartime_micro": {"type": "boolean",
                           "description": "While at war, run one local wartime_step every 3 game "
                                          "days without waking the model; only report after >=4 "
                                          "province changes or 15 days"},
         "wartime_enemy": {"type": "string",
                           "description": "Enemy tag for wartime_micro (empty = auto-detect)"},
         "wartime_interval_days": {"type": "integer",
                                   "description": "Game days between wartime micro ticks (default 3)"},
         "wartime_report_days": {"type": "integer",
                                 "description": "Force a report after this many war days (default 15)"},
         "respect_red_dots": {"type": "boolean",
                              "description": "Enforce red-dot gate & auto-pause during this wait (default true; also bypassed globally when hoi4_red_dot_guard enabled=false)"},
         "autopilot": {"type": "boolean",
                       "description": "Enable Standing Orders autopilot during wait (omit = auto when active; false = bypass)"},
         "fast_forward": {"type": "boolean",
                          "description": "Safely set speed <= 3 (UI 4-bar cap) and unpause after pre-run checks"}},
        None, _wait_for,
    ),
    (
        "hoi4_red_dots",
        "Inspect all active red-dot gate blockers (pending events, new decisions/missions, "
        "empty focus/research, idle civ/mil/dockyard, PP>=500, Army/Navy/Air XP>=100, "
        "armies without general, unassigned divisions, surplus-no-training / deficit-over-training, "
        "wartime idle air/navy, fuel zero, high-payback obsolete production lines), "
        "currently snoozed acknowledgements, advisories, and background brake guard status.",
        {"fast": _BOOL}, None, _red_dots,
    ),
    (
        "hoi4_ack_red_dot",
        "Explicitly acknowledge/snooze a red-dot gate blocker with a concrete strategic reason "
        "so the clock can resume. Strict items (PENDING_EVENT, NO_FOCUS, IDLE_RESEARCH) refuse "
        "normal ack and require force=true (max 7 game days). Other items snooze for 30 days by "
        "default and automatically re-arm if values escalate to the next tier or new objects appear.",
        {"code": {"type": "string", "description": "Red-dot code, e.g. PP_CAP / ARMY_XP_CAP / NEW_DECISION"},
         "reason": {"type": "string", "description": "Required strategic reason for deferring this red dot"},
         "snooze_days": {"type": "integer", "description": "Game days to snooze (default 30; strict items capped at 7)"},
         "force": {"type": "boolean", "description": "Required true to force-snooze strict items (PENDING_EVENT/NO_FOCUS/IDLE_RESEARCH)"}},
        ["code", "reason"], _ack_red_dot,
    ),
    (
        "hoi4_red_dot_guard",
        "Inspect or configure the red-dot gatekeeper and background read-only brake guard. "
        "`enabled` is the master switch for ALL blocking gates (unpause gate, wait_for/wait_and_brief "
        "polling gate, and background brake thread) without affecting read-only hoi4_red_dots inspection; "
        "`guard_enabled` toggles only the background brake thread; per-call `respect_red_dots=false` on "
        "hoi4_wait_for/hoi4_wait_and_brief overrides only that wait.",
        {"enabled": {"type": "boolean", "description": "Master switch for all red-dot unpause/wait/background blocking (hoi4_red_dots read-only scan remains active)"},
         "guard_enabled": {"type": "boolean", "description": "Enable/disable only the background auto-pause thread"},
         "peace_air_navy_block": {"type": "boolean", "description": "Also block peacetime idle air/navy (default false: wartime only)"},
         "guard_poll_seconds": {"type": "number", "description": "Background guard poll interval in seconds (default 1.5)"}},
        None, _red_dot_guard,
    ),
]


def register_tail_clock_tools():
    register_tools(_TAIL_CLOCK_SPECS)
