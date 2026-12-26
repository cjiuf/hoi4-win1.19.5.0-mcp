# -*- coding: utf-8 -*-
"""TurnLoop.wait() 的信号观察者、门禁检查与统一返回体构造器。"""
from __future__ import annotations
from autopilot._diag_util import warn_exc as _diag_warn

from dataclasses import dataclass, field
from typing import Any, List, Optional

from .payload import (
    build_wake_payload,
    safe_date_text as _safe_date_text,
    safe_game_speed as _safe_game_speed,
    safe_is_paused as _safe_is_paused,
)

__all__ = [
    "WaitState", "apply_fast_forward", "build_wake_payload", "check_stuck_paused",
    "poll_assault_machines", "run_pre_wait_gates", "step_autopilot", "step_housekeep_and_wartime",
    "step_red_dots_and_obsolete",
]

# 私有重导出（不列入 __all__；保留 `from x import _name` 兼容，同时让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _safe_game_speed,
)

_ROUTINE_PREFIXES = (
    "focus finished/changed:",
    "research finished:",
    "research slot freed",
    "idle military factories:",
    "idle naval dockyards:",
    "construction queue empty",
    "divisions ready to deploy:",
    "new event:",
)

_AP_SOLVABLE_RD = frozenset({
    "NO_FOCUS", "IDLE_RESEARCH", "IDLE_MIL", "IDLE_DOCK",
    "EMPTY_CONSTRUCTION", "UNASSIGNED_DIVS", "ARMY_NO_GENERAL",
    "PENDING_EVENT", "PP_CAP", "ARMY_XP_CAP", "NAVY_XP_CAP", "AIR_XP_CAP",
})


@dataclass
class WaitState:
    """单次 TurnLoop.wait() 生命周期的局部可变状态。"""

    ap_mod: Any = None
    ap_on: bool = False
    ap_ticks: int = 0
    ap_actions_total: int = 0
    ap_wake_triggers: List[Any] = field(default_factory=list)
    start_hours: Optional[int] = None
    last_housekeep_date: Optional[int] = None
    last_ap_tick_h: Optional[int] = None
    war_enemy: Optional[str] = None
    last_war_tick: Optional[int] = None
    last_war_report: Optional[int] = None
    war_changed: int = 0
    war_steps: int = 0
    war_last: Any = None
    war_baseline: bool = False
    stuck_paused: int = 0
    auto_unpaused: int = 0
    last_stamp: Any = None
    est_dps: float = 3.5


def _merge_ap_floor_reasons(reasons, wake_triggers):
    """合并自动驾驶 Kernel Floor 触发原因，并剔除同语义的底层重复字符串。"""
    ap_floors = {str(t.get("floor") or "") for t in wake_triggers}
    dup_prefixes = []
    if "war_or_peace" in ap_floors:
        dup_prefixes.extend(("WAR:", "war ended:", "peace conference opened"))
    if "wargoal_or_cb" in ap_floors:
        dup_prefixes.extend(("wargoal ready (CB available):", "justification completed -> CB ready:"))
    if dup_prefixes:
        dp = tuple(dup_prefixes)
        reasons = [r for r in reasons if not r.startswith(dp)]
    for t in wake_triggers[:5]:
        reasons.append("autopilot[%s]: %s" % (t.get("floor"), t.get("detail")))
    return reasons


def run_pre_wait_gates(g, pause_fn, signals, respect_red_dots, ignore_red_dots, autopilot, st: WaitState):
    """进入主循环前的三道门禁：自动驾驶预消费、和会已开启直检、红点阻塞硬拦截。"""
    if autopilot is not False:
        try:
            import autopilot as _ap
            if _ap.is_active(g):
                st.ap_mod, st.ap_on = _ap, True
        except Exception:
            st.ap_mod, st.ap_on = None, False

    if st.ap_on and st.ap_mod is not None:
        pre_ap = st.ap_mod.run_tick(g)
        st.ap_ticks += 1
        st.ap_actions_total += len(pre_ap.get("actions") or ())
        if pre_ap.get("wake_triggers"):
            st.ap_wake_triggers = list(pre_ap["wake_triggers"])
            paused_pre = pause_fn(g)
            ap_st_now = st.ap_mod.status(g)
            return {
                "ok": bool(pre_ap.get("ok", True)),
                "woke_because": [
                    "autopilot[%s]: %s" % (t.get("floor"), t.get("detail"))
                    for t in st.ap_wake_triggers[:5]
                ],
                "waited_game_days": 0.0, "waited_real_seconds": 0.0,
                "timed_out": False, "paused": paused_pre, "autopilot_woke": True,
                "autopilot": {
                    "active": True, "phase": ap_st_now.get("current_phase"),
                    "ticks": st.ap_ticks, "actions_taken": st.ap_actions_total,
                    "wake_triggers": st.ap_wake_triggers,
                    "days_elapsed": ap_st_now.get("days_elapsed"),
                    "journal_tail": ap_st_now.get("journal_tail", [])[-8:],
                },
            }

    if "peace" in signals or "war" in signals:
        try:
            import peacewin as _pw0
            if bool(_pw0.live_conference_readonly(g)):
                return {
                    "ok": True,
                    "woke_because": [
                        "peace conference already open (game clock locked until peace conference is resolved)"
                    ],
                    "waited_game_days": 0.0, "waited_real_seconds": 0.0,
                    "timed_out": False, "paused": pause_fn(g),
                    "peace_open": True, "date": _safe_date_text(g),
                }
        except Exception as _exc:
            _diag_warn('autopilot\\turnloop\\watchers.run_pre_wait_gates', _exc)

    if respect_red_dots:
        try:
            from autopilot.reddots import engine as _rd
            try:
                gate = _rd.check_unpause_gate(g, ensure_paused=True, ignore_red_dots=ignore_red_dots)
            except TypeError:
                gate = _rd.check_unpause_gate(g, ensure_paused=True)
            if gate:
                gate["woke_because"] = ["red_dot_gate: " + ", ".join(gate.get("blocking_codes") or [])]
                gate["waited_game_days"] = 0.0
                gate["waited_real_seconds"] = 0.0
                gate["timed_out"] = False
                return gate
        except Exception as _exc:
            _diag_warn('autopilot\\turnloop\\watchers.run_pre_wait_gates', _exc)
    return None


def apply_fast_forward(g, fast_forward, fast_forward_speed):
    """过闸门后安全提速（上限 speed=3 即 UI 4 速）并自动解除暂停。"""
    if not fast_forward:
        return
    try:
        if hasattr(g, "set_game_speed"):
            g.set_game_speed(min(3, max(0, int(fast_forward_speed or 3))), measure_seconds=0)
    except Exception as _exc:
        _diag_warn('autopilot\\turnloop\\watchers.apply_fast_forward', _exc)
    try:
        import session as _sess_ff
        if _sess_ff.is_paused(g):
            _sess_ff.pause(g, False)
    except Exception as _exc:
        _diag_warn('autopilot\\turnloop\\watchers.apply_fast_forward', _exc)


def check_stuck_paused(g, cur, st: WaitState, respect_red_dots, ignore_red_dots):
    """检测弹窗导致的假死暂停并自动清理（若存在阻塞红点绝不擅自解暂停）。"""
    paused_now = _safe_is_paused(g)
    if paused_now is None:
        return
    if not paused_now:
        st.stuck_paused = 0
        st.last_stamp = cur.get("date")
        return
    st.stuck_paused = st.stuck_paused + 1 if cur.get("date") == st.last_stamp else 0
    st.last_stamp = cur.get("date")
    if st.stuck_paused < 3:
        return
    has_rd = False
    if respect_red_dots:
        try:
            from autopilot.reddots import engine as _rd
            if _rd.CONFIG.get("enabled", True):
                try:
                    has_rd = bool(_rd.evaluate(g, fast=True, ignore_codes=ignore_red_dots).get("has_blocking"))
                except TypeError:
                    has_rd = bool(_rd.evaluate(g, fast=True).get("has_blocking"))
        except Exception:
            has_rd = False
    if not has_rd:
        try:
            g.dismiss_popups_and_unpause()
            st.auto_unpaused += 1
        except Exception as _exc:
            _diag_warn('autopilot\\turnloop\\watchers.check_stuck_paused', _exc)
    st.stuck_paused = 0


def step_autopilot(g, prev, cur, reasons, signals, st: WaitState, autopilot_interval_days, snap_fn):
    """执行循环内自动驾驶 tick 与高速 Kernel Floor 检查。"""
    if not (st.ap_on and st.ap_mod is not None):
        return cur, reasons, False, False

    routine_hits = [r for r in reasons if r.startswith(_ROUTINE_PREFIXES)]
    hard_reasons = [r for r in reasons if not r.startswith(_ROUTINE_PREFIXES)]
    now_h = cur.get("date_raw")
    interval_h = max(24, int(autopilot_interval_days or 1) * 24)
    ap_due = bool(routine_hits) or (
        now_h is not None and st.last_ap_tick_h is not None and (now_h - st.last_ap_tick_h) >= interval_h
    )
    if ap_due:
        ap_res = st.ap_mod.run_tick(g, prev_snap=prev, cur_snap=cur)
        st.ap_ticks += 1
        st.ap_actions_total += len(ap_res.get("actions") or ())
        if now_h is not None:
            st.last_ap_tick_h = now_h
        if ap_res.get("actions"):
            cur = snap_fn(g, signals)
        if ap_res.get("wake_triggers"):
            st.ap_wake_triggers = list(ap_res["wake_triggers"])
            hard_reasons = _merge_ap_floor_reasons(hard_reasons, st.ap_wake_triggers)
            return cur, hard_reasons, True, True
        return cur, hard_reasons, False, True

    ap_st_cur = st.ap_mod.get_active_state(g)
    fl_hits = st.ap_mod.check_kernel_floor(g, ap_st_cur, prev_snap=prev, cur_snap=cur)
    if fl_hits:
        st.ap_wake_triggers = list(fl_hits)
        reasons = _merge_ap_floor_reasons(reasons, st.ap_wake_triggers)
        return cur, reasons, True, False
    return cur, reasons, False, False


def poll_assault_machines(g, cur, reasons):
    """空降突袭与海狮联合突击状态机 Kernel Floor 轻扫。"""
    paradrop_woke, paradrop_event = False, None
    coastal_woke, coastal_event = False, None
    try:
        import paradrop_sm as _psm
        p_res = _psm.poll_paradrop_assault(g, cur_enemies=cur.get("enemies"))
        if p_res.get("should_wake"):
            paradrop_woke, paradrop_event = True, p_res
            reasons.append(p_res.get("wake_reason") or "paradrop_assault_triggered")
        c_res = _psm.poll_coastal_assault(g, cur_enemies=cur.get("enemies"))
        if c_res.get("should_wake"):
            coastal_woke, coastal_event = True, c_res
            reasons.append(c_res.get("wake_reason") or "coastal_assault_triggered")
    except Exception as _exc:
        _diag_warn('autopilot\\turnloop\\watchers.poll_assault_machines', _exc)
    return paradrop_woke, paradrop_event, coastal_woke, coastal_event


def step_red_dots_and_obsolete(
    g, prev, cur, reasons, signals, st: WaitState,
    respect_red_dots, ignore_red_dots, ap_ran, ap_floor_woke, snap_fn,
):
    """闸门 A 跑表期红点巡检（支持自动驾驶先手消解）+ 新科技导致过时产线检测。"""
    red_dot_blocking = []
    obs_acked = False
    if respect_red_dots:
        try:
            from autopilot.reddots import engine as _rd
            if _rd.CONFIG.get("enabled", True):
                def _eval_once():
                    try:
                        return _rd.evaluate(g, fast=True, ignore_codes=ignore_red_dots)
                    except TypeError:
                        return _rd.evaluate(g, fast=True)

                rd_ev = _eval_once()
                if rd_ev.get("has_blocking") and st.ap_on and st.ap_mod is not None and not ap_ran:
                    hit_codes = {x.get("code") for x in (rd_ev.get("blocking") or ()) if isinstance(x, dict)}
                    if hit_codes & _AP_SOLVABLE_RD:
                        ap_res = st.ap_mod.run_tick(g, prev_snap=prev, cur_snap=cur)
                        st.ap_ticks += 1
                        st.ap_actions_total += len(ap_res.get("actions") or ())
                        if cur.get("date_raw") is not None:
                            st.last_ap_tick_h = cur.get("date_raw")
                        if ap_res.get("actions"):
                            cur = snap_fn(g, signals)
                        if ap_res.get("wake_triggers"):
                            ap_floor_woke = True
                            st.ap_wake_triggers = list(ap_res["wake_triggers"])
                            for t in st.ap_wake_triggers[:5]:
                                reasons.append("autopilot[%s]: %s" % (t.get("floor"), t.get("detail")))
                        rd_ev = _eval_once()

                obs_acked = any(
                    isinstance(x, dict) and x.get("code") == "OBSOLETE_LINE"
                    for x in (rd_ev.get("acked") or ())
                )
                if rd_ev.get("has_blocking"):
                    red_dot_blocking = rd_ev.get("blocking") or []
                    for it in red_dot_blocking[:5]:
                        reasons.append("red_dot[%s]: %s" % (it["code"], it["title"]))
        except Exception as _exc:
            _diag_warn('autopilot\\turnloop\\watchers.step_red_dots_and_obsolete', _exc)

    obsolete_unlocked = _detect_obsolete_on_tech_done(g, prev, cur, obs_acked, reasons)
    return cur, red_dot_blocking, obsolete_unlocked, ap_floor_woke


def _detect_obsolete_on_tech_done(g, prev, cur, obs_acked, reasons):
    if not ("research" in prev and "research" in cur and not obs_acked):
        return []
    done_techs = [t for t in prev["research"] if t and t not in cur["research"]]
    if done_techs and hasattr(g, "researched"):
        try:
            rset = set(g.researched() or ())
            if rset:
                done_techs = [t for t in done_techs if t in rset]
        except Exception as _exc:
            _diag_warn('autopilot\\turnloop\\watchers._detect_obsolete_on_tech_done', _exc)
    if not done_techs:
        return []
    try:
        import equipmeta as _em
        obsolete = _em.check_tech_unlocks_obsolete(
            done_techs, g.production_lines(include_obsolete=False),
            g._active_variant_names(), require_active_variant=True,
        )
        for it in obsolete[:3]:
            reasons.append(_em.format_obsolete_alert(it))
        return obsolete
    except Exception:
        return []


def step_housekeep_and_wartime(
    g, cur, reasons, signals, st: WaitState,
    housekeep_interval_days, wartime_micro, wartime_interval_days, wartime_report_days, war_ticks_target,
):
    """处理非自动驾驶时的周期性内政管家提醒与战时微操周期 tick。"""
    if (not st.ap_on) and "housekeep" in signals and cur.get("housekeep"):
        h = cur["housekeep"]
        hk_hours = max(24, int(housekeep_interval_days or 10) * 24)
        due = st.last_housekeep_date is None or (
            cur.get("date_raw") is not None and cur["date_raw"] - st.last_housekeep_date >= hk_hours
        )
        hot = (
            h.get("empty_research", 0) > 0 or not h.get("focus")
            or h.get("pp", 0) >= 180 or h.get("military_idle", 0) >= 2
            or h.get("construction_queue", 0) <= 1 or h.get("unassigned", 0) >= 3
        )
        if hot and due:
            reasons.append(
                "housekeep: empty_research=%s focus=%s pp=%s mil_idle=%s construction=%s unassigned=%s"
                % (h.get("empty_research"), h.get("focus"), h.get("pp"),
                   h.get("military_idle"), h.get("construction_queue"), h.get("unassigned"))
            )
            st.last_housekeep_date = cur.get("date_raw")

    now_h = cur.get("date_raw")
    if not (wartime_micro and now_h is not None):
        return
    enemies = sorted(cur.get("enemies") or [])
    enemy = st.war_enemy or (enemies[0] if enemies else None)
    if not enemy:
        return
    if not st.war_baseline:
        try:
            g.front_changes(enemy, reset=False)
        except Exception as _exc:
            _diag_warn('autopilot\\turnloop\\watchers.step_housekeep_and_wartime', _exc)
        st.war_baseline = True
    if st.last_war_tick is None or (now_h - st.last_war_tick) >= int(wartime_interval_days) * 24:
        try:
            st.war_changed += int((g.front_changes(enemy, reset=False) or {}).get("changed_count") or 0)
        except Exception as _exc:
            _diag_warn('autopilot\\turnloop\\watchers.step_housekeep_and_wartime', _exc)
        try:
            st.war_last = g.wartime_step(enemy, max_attacks=2)
            st.war_steps += 1
        except Exception as e:
            st.war_last = {"ok": False, "error": str(e)}
        st.last_war_tick = now_h
        if st.war_changed >= 4:
            reasons.append("wartime front changed: %d provinces (step %s)" % (st.war_changed, st.war_steps))

    if war_ticks_target is not None:
        if st.war_steps and st.war_steps % max(1, int(wartime_report_days)) == 0:
            reasons.append("wartime report: %d ticks, %d province changes" % (st.war_steps, st.war_changed))
            st.last_war_report, st.war_changed = now_h, 0
    elif st.last_war_report is not None and st.war_steps and (now_h - st.last_war_report) >= int(wartime_report_days) * 24:
        reasons.append(
            "wartime report: %d days, %d steps, %d province changes"
            % (int((now_h - st.last_war_report) / 24), st.war_steps, st.war_changed)
        )
        st.last_war_report, st.war_changed = now_h, 0

