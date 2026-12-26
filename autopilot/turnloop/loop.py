# -*- coding: utf-8 -*-
"""TurnLoop 主等待循环门面（拆解自原 1,229 行 calling/turnloop.py）。"""
from __future__ import annotations
from autopilot._diag_util import warn_exc as _diag_warn

import time

from .snapshot import (
    ALL_SIGNALS,
    CO_DEPLOYMENT,
    CO_PRODUCTION,
    DEFAULT_WAIT_MAX_S,
    DEP_PROGRESS,
    DEP_QUEUE,
    DEP_TARGET,
    PROD_BLD_LINES,
    PROD_MIL_LINES,
    _fx,
    _public,
    deployment_status,
    factory_status,
    resolve_wait_timeout,
    snapshot,
    wait_max_seconds,
    wake_reasons,
)
from .watchers import (
    WaitState,
    _safe_game_speed,
    _safe_is_paused,
    apply_fast_forward,
    build_wake_payload,
    check_stuck_paused,
    poll_assault_machines,
    run_pre_wait_gates,
    step_autopilot,
    step_housekeep_and_wartime,
    step_red_dots_and_obsolete,
)


def _init_est_dps(g):
    est_dps = 3.5
    sp = _safe_game_speed(g)
    sph = sp.get("seconds_per_hour")
    if sph and sph > 0:
        return max(0.2, 1.0 / (sph * 24.0))
    return 4.0 if sp.get("speed") == 4 else est_dps


def _compute_sleep_step(poll, cur, war_ticks_target, deadline_hours, est_dps, rem_wall):
    step = poll
    cur_h = cur.get("date_raw")
    if war_ticks_target is None and deadline_hours is not None and cur_h is not None:
        rem_days = max(0.0, (deadline_hours - cur_h) / 24.0)
        step = 0.0 if rem_days <= 0 else min(step, max(0.2, (rem_days / max(est_dps, 1.5)) * 0.45))
    return min(step, max(0.05, rem_wall))


def _sleep_interruptible(step, stop_event):
    if step <= 0:
        return False
    if stop_event is not None:
        return bool(stop_event.wait(step))
    time.sleep(step)
    return False


def _format_timeout_reason(g, cur, start_hours, timeout_seconds, cancelled):
    if cancelled:
        return "cancelled by server watchdog, paused to prevent background drift"
    now_h = cur.get("date_raw")
    waited_d0 = round(((now_h or start_hours or 0) - (start_hours or 0)) / 24.0, 2)
    diag = []
    if waited_d0 == 0.0:
        if cur.get("peace_open"):
            diag.append("peace_open=True")
        if _safe_is_paused(g):
            diag.append("paused=True")
    diag_s = (" (clock did not advance: %s)" % ", ".join(diag)) if diag else ""
    return "real-time safety brake (%ds)%s, paused to prevent background drift" % (int(timeout_seconds), diag_s)


def _build_pre_wait_peace_block(g, base, pause_fn):
    sp_now = _safe_game_speed(g)
    return {
        "woke_because": ["peace conference already open"],
        "wake_kind": "peace_conference",
        "blocked_pre_wait": True,
        "peace_open": True,
        "clock_stalled": True,
        "stall_reason": "peace_conference_open",
        "timed_out": False,
        "waited_game_days": 0.0,
        "waited_real_seconds": 0.0,
        "date": base.get("date"),
        "paused": pause_fn(g),
        "game_speed": sp_now.get("speed"),
        "game_speed_ui": sp_now.get("ui_speed"),
        "state": _public(base),
    }


def _prepare_wait_window(g, base, signals, st, max_days, until_date, wartime_micro):
    """初始化等待窗口的基准时刻、截止时间与动态流速估计。"""
    import api
    start_hours = base.get("date_raw")
    st.start_hours = st.last_housekeep_date = st.last_ap_tick_h = st.last_war_tick = st.last_war_report = start_hours
    st.last_stamp, st.est_dps = base.get("date"), _init_est_dps(g)
    target_hours = api.parts_to_date(*until_date) if until_date else None
    deadline_hours = (start_hours + int(max_days) * 24) if start_hours is not None else None
    if target_hours is not None:
        deadline_hours = target_hours if deadline_hours is None else min(deadline_hours, target_hours)
    return start_hours, target_hours, deadline_hours, (int(max_days) if wartime_micro else None)


def _expand_signals(signals, wartime_micro, ap_on):
    if not (wartime_micro or ap_on):
        return tuple(signals)
    sig_set = set(signals)
    if wartime_micro:
        sig_set.add("war")
    if ap_on:
        sig_set |= {"wargoal", "war", "peace", "events", "focus", "research", "production", "construction", "deployment"}
    return tuple(sorted(sig_set))


class TurnLoop:
    """事件/日期/红点/自动驾驶综合睡眠-唤醒循环（所有路径均为纯读或合规暂停）。"""

    def __init__(self, game, poll=1.5, pause_on_wake=False):
        self.g = game
        self.poll = float(poll)
        self.pause_on_wake = bool(pause_on_wake)
        self.last = None

    def snapshot(self, signals=ALL_SIGNALS):
        return snapshot(self.g, signals)

    @staticmethod
    def _force_pause_safe(g):
        """超时或被看门狗取消时无条件安全停表（优先 session.pause，失败兜底直写 1 字节）。"""
        try:
            import session as _sess
            ok, _after = _sess.pause(g, True)
            if ok:
                return True
        except Exception as _exc:
            _diag_warn('autopilot\\turnloop\\loop._force_pause_safe', _exc)
        try:
            import session as _sess
            p = getattr(g, "p", None)
            if p is not None:
                idler = p.u64(p.base + _sess.G_IDLER)
                if idler:
                    p.write(idler + _sess.IDLER_PAUSED, b"\x01")
                    return bool(p.u8(idler + _sess.IDLER_PAUSED))
        except Exception as _exc:
            _diag_warn('autopilot\\turnloop\\loop._force_pause_safe', _exc)
        return None

    def wait(
        self, max_days=7, until_date=None, signals=ALL_SIGNALS,
        pp_threshold=None, poll=None, timeout_seconds=900,
        pause_on_wake=None, wartime_micro=False, wartime_enemy=None,
        wartime_interval_days=3, wartime_report_days=15,
        stop_event=None, respect_red_dots=True, wake_on_battle=False,
        housekeep_interval_days=10, timeout_meta=None,
        autopilot=None, autopilot_interval_days=1,
        fast_forward=False, fast_forward_speed=3, ignore_red_dots=None,
    ):
        """等待任一监视信号变化、到达指定日期或耗时耗尽；任何路径均保证可返回。"""
        g = self.g
        st = WaitState(war_enemy=(wartime_enemy or "").upper() or None)
        early = run_pre_wait_gates(g, self._force_pause_safe, signals, respect_red_dots, ignore_red_dots, autopilot, st)
        if early is not None:
            return early
        apply_fast_forward(g, fast_forward, fast_forward_speed)

        poll = float(poll if poll is not None else self.poll)
        signals = _expand_signals(signals, wartime_micro, st.ap_on)
        base = snapshot(g, signals)
        if base.get("peace_open"):
            self.last = base
            return _build_pre_wait_peace_block(g, base, self._force_pause_safe)

        start_hours, target_hours, deadline_hours, war_ticks_target = _prepare_wait_window(
            g, base, signals, st, max_days, until_date, wartime_micro
        )
        want_pause = self.pause_on_wake if pause_on_wake is None else pause_on_wake
        t_start = time.time()
        prev = cur = base
        while True:
            rem_wall = float(timeout_seconds) - (time.time() - t_start)
            if rem_wall <= 0 or (stop_event is not None and stop_event.is_set()):
                break
            step = _compute_sleep_step(poll, cur, war_ticks_target, deadline_hours, st.est_dps, rem_wall)
            if _sleep_interruptible(step, stop_event) or (stop_event is not None and stop_event.is_set()):
                break

            cur = snapshot(g, signals)
            if cur.get("date_raw") is not None and start_hours is not None:
                prog_days = (cur["date_raw"] - start_hours) / 24.0
                if prog_days >= 0.5:
                    st.est_dps = max(0.2, prog_days / max(time.time() - t_start, 0.1))

            check_stuck_paused(g, cur, st, respect_red_dots, ignore_red_dots)
            reasons = wake_reasons(prev, cur, pp_threshold, wake_on_battle=bool(wake_on_battle or ("battles" in signals)))
            cur, reasons, ap_floor_woke, ap_ran = step_autopilot(
                g, prev, cur, reasons, signals, st, autopilot_interval_days, snapshot
            )
            p_woke, p_ev, c_woke, c_ev = poll_assault_machines(g, cur, reasons)
            cur, rd_block, obs_unlocked, ap_floor_woke = step_red_dots_and_obsolete(
                g, prev, cur, reasons, signals, st, respect_red_dots, ignore_red_dots, ap_ran, ap_floor_woke, snapshot
            )
            step_housekeep_and_wartime(
                g, cur, reasons, signals, st,
                housekeep_interval_days, wartime_micro, wartime_interval_days, wartime_report_days, war_ticks_target,
            )
            now_h = cur.get("date_raw")
            if war_ticks_target is not None and st.war_steps >= war_ticks_target:
                reasons.append("wartime window done (%d micro ticks)" % st.war_steps)
            elif war_ticks_target is None and now_h is not None and deadline_hours is not None and now_h >= deadline_hours:
                lbl = "target date" if (target_hours is not None and now_h >= target_hours) else "%d days" % max_days
                reasons.append("time is up (%s)" % lbl)

            timed_out = (time.time() - t_start >= timeout_seconds)
            cancelled = bool(stop_event is not None and stop_event.is_set())
            if timed_out:
                reasons.append(_format_timeout_reason(g, cur, start_hours, timeout_seconds, False))
            if cancelled:
                reasons.append(_format_timeout_reason(g, cur, start_hours, timeout_seconds, True))
            if reasons:
                self.last = cur
                return build_wake_payload(
                    g, prev, cur, reasons, st,
                    t_start=t_start, timeout_seconds=timeout_seconds, timeout_meta=timeout_meta,
                    pause_fn=self._force_pause_safe, want_pause=want_pause, wartime_micro=wartime_micro,
                    timed_out=timed_out, cancelled=cancelled, red_dot_blocking=rd_block,
                    ap_floor_woke=ap_floor_woke, paradrop_woke=p_woke, paradrop_event=p_ev,
                    coastal_woke=c_woke, coastal_event=c_ev, obsolete_unlocked=obs_unlocked,
                )
            prev = cur

        self.last = cur
        cancelled = bool(stop_event is not None and stop_event.is_set())
        return build_wake_payload(
            g, None, cur, [_format_timeout_reason(g, cur, start_hours, timeout_seconds, cancelled)], st,
            t_start=t_start, timeout_seconds=timeout_seconds, timeout_meta=timeout_meta,
            pause_fn=self._force_pause_safe, want_pause=True, wartime_micro=wartime_micro,
            timed_out=True, cancelled=cancelled, red_dot_blocking=[],
            ap_floor_woke=False, paradrop_woke=False, paradrop_event=None,
            coastal_woke=False, coastal_event=None, obsolete_unlocked=[],
        )


__all__ = [
    "ALL_SIGNALS", "CO_DEPLOYMENT", "CO_PRODUCTION", "DEFAULT_WAIT_MAX_S", "DEP_PROGRESS",
    "DEP_QUEUE", "DEP_TARGET", "PROD_BLD_LINES", "PROD_MIL_LINES", "TurnLoop", "deployment_status",
    "factory_status", "resolve_wait_timeout", "snapshot", "wait_max_seconds", "wake_reasons",
]

# 私有重导出（不列入 __all__；保留 `from x import _name` 兼容，同时让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _fx,
)
