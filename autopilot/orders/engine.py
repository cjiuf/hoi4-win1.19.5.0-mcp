# -*- coding: utf-8 -*-
"""Standing Orders 主调度引擎与兼容门面导出（拆解自原 4,847 行 standing_orders.py）。"""
from __future__ import annotations

import copy
import os
import sys
import time

from .compiler import (
    _deep_merge,
    _extract_phases,
    _load_idea_and_advisor_lookup,
    _load_known_decisions,
    _load_static_focus_keys,
    _load_static_tech_defs,
    _run_subsystems_pass,
    _validate_kernel_floor_config,
    compile_profile,
    resolve_active_phase,
    set_standing_orders,
)
from .kernel import (
    _HIGH_IMPACT_EVENT_EFFECT_KEYWORDS,
    _brief_effects,
    _has_high_impact_effects,
    _norm_effects,
    check_kernel_floor,
    classify_pending_events,
)
from .predicates import (
    _PRED_ATOMIC_SPECS,
    _PRED_COMPOUND_KEYS,
    _check_date_tuple,
    _date_ymd,
    _extract_core_laws,
    _safe_date_default as _safe_date,
    collect_context,
    eval_predicate,
    validate_predicate,
)
from .registry import (
    CORE_LAW_SLOTS,
    DEFAULT_FOCUS_TIER_PREFERENCE,
    DEFAULT_HEARTBEAT_DAYS,
    DEFAULT_MAX_AUTOPILOT_DAYS,
    DEFAULT_NO_PROGRESS_LIMIT,
    IRREVERSIBLE_FOCUS_KEYWORDS,
    KERNEL_FLOOR_RULES,
    MAX_HEARTBEAT_DAYS,
    MAX_JOURNAL_ENTRIES,
    MAX_MAX_AUTOPILOT_DAYS,
    MAX_NO_PROGRESS_LIMIT,
    MIN_HEARTBEAT_DAYS,
    MIN_MAX_AUTOPILOT_DAYS,
    MIN_NO_PROGRESS_LIMIT,
    STRATEGY_REGISTRY,
    _DOCTRINE_SERVICE,
    _STAGE_PROFILE_KEYS,
    _TOP_LEVEL_KEYS,
    _VALID_FOCUS_TIERS,
    _check_unknown_keys,
    _expect_list,
    _is_irreversible_focus,
    strategy_catalog,
)
from .stage_compiler import _check_param, _compile_stage_profile, _normalize_strategy
from .state import (
    STATE_PATH,
    _LOCK,
    _MEM_STATES,
    _append_journal,
    _check_session_continuity,
    _clear_autopilot_caches,
    _load_persisted,
    _read_ack_baselines,
    _save_persisted,
    _state_key,
    acknowledge_wakeup,
    clear_standing_orders,
    format_briefing_section,
    get_active_state,
    is_active,
    status,
)
from .ticks_construction import _init_construction_queue_done, _select_states_for_building, _tick_construction
from .ticks_divisions import _division_template_name, _match_division_role, _parse_ptr, _tick_divisions
from .ticks_policy import _tick_pp_policy, _tick_xp_policy
from .ticks_politics import _tick_events, _tick_focus, _tick_research
from .ticks_production import _prod_group, _tick_production


def _state_fingerprint(ctx):
    """计算用于 no_progress 检测的轻量状态指纹。"""
    return (
        ctx.get("date_raw"), ctx.get("current_focus"), len(ctx.get("completed_focuses") or ()),
        tuple(s.get("researching") for s in (ctx.get("research_slots") or ())),
        ctx.get("construction_queue_len"), ctx.get("mil_idle"),
        round(float(ctx.get("political_power") or 0.0), 0),
        len(ctx.get("active_ideas") or ()), ctx.get("divisions"),
    )


def _can_write_live(g):
    """纯只读前置检查：仅拦截已最小化窗口（模拟时钟冻结）；默认放行失焦后台窗口。"""
    if sys.platform != "win32":
        return True, None
    proc = getattr(g, "p", None)
    pid = getattr(proc, "pid", None)
    if not pid or not isinstance(pid, int) or not getattr(proc, "h", None):
        return True, None
    try:
        import windowstate as _ws
        ws = _ws.state(pid)
    except Exception:
        return True, None
    if ws.get("minimized"):
        return False, "game window is minimized (pid %d); paused autopilot safely" % pid
    require_focus = os.environ.get("HOI4_REQUIRE_FOREGROUND_FOCUS", "0").strip().lower() in (
        "1", "true", "yes", "on"
    )
    if require_focus and ws.get("focused") is False:
        return False, "game window is not in foreground (pid %d) while HOI4_REQUIRE_FOREGROUND_FOCUS=1" % pid
    return True, None


def _dedupe_wakes(wake_triggers, floor_hits):
    deduped, seen = [], set()
    for tr in list(wake_triggers) + list(floor_hits):
        fl = tr.get("floor")
        sig = (fl, "event_id:" + str(tr.get("event_id"))) if (fl == "decisive_event" and tr.get("event_id")) else (fl, tr.get("detail"))
        if sig not in seen:
            seen.add(sig)
            deduped.append(tr)
    return deduped


def _update_tick_progress_state(st, ctx_after, all_actions, fp_before, fp_after):
    st["ticks"] = int(st.get("ticks") or 0) + 1
    if ctx_after.get("date_raw") is not None:
        st["last_tick_date_raw"] = ctx_after["date_raw"]
        if st.get("started_date_raw") is not None:
            st["days_elapsed"] = round(max(0.0, (int(ctx_after["date_raw"]) - int(st["started_date_raw"])) / 24.0), 2)
    hard_attempts = [a for a in all_actions if not (isinstance(a.get("detail"), dict) and a["detail"].get("slot_done_transient"))]
    if hard_attempts:
        hard_ok = sum(1 for a in hard_attempts if a.get("ok"))
        st["no_progress_streak"] = int(st.get("no_progress_streak") or 0) + 1 if (hard_ok == 0 and fp_after == fp_before) else 0
    elif st.get("last_state_fingerprint") is not None and fp_after != st.get("last_state_fingerprint"):
        st["no_progress_streak"] = 0
    st["last_state_fingerprint"] = fp_after


def run_tick(g, tag=None, dry_run=False, prev_snap=None, cur_snap=None):
    """执行一次确定性 Standing Orders tick，返回结构化回执与是否需要熔断唤醒。"""
    st = get_active_state(g, tag=tag)
    if not st:
        return {"ok": True, "active": False, "actions": [], "wake_triggers": []}
    compiled = st["profile"]
    my_tag = tag or compiled.get("tag")
    ctx = collect_context(g, tag=my_tag)

    if not dry_run:
        fg_ok, fg_err = _can_write_live(g)
        if not fg_ok:
            trig = {"floor": "window_not_foreground", "detail": fg_err}
            st["last_wake_trigger"] = trig
            _append_journal(st, ctx.get("date"), st.get("current_phase"), "kernel_floor", "wake:window_not_foreground", ok=False, detail=fg_err)
            _save_persisted()
            return {
                "ok": False, "active": True, "blocked_by": "window_not_foreground", "error": fg_err,
                "phase": st.get("current_phase"), "actions": [], "wake_triggers": [trig], "should_wake": True,
            }

    old_idx, old_name = int(st.get("current_phase_index") or 0), st.get("current_phase")
    new_idx, active_ph, new_floor = resolve_active_phase(compiled, ctx, prev_idx=old_idx, sticky_floor=int(st.get("sticky_floor_index", -1)))
    phase_changed, st_cfg, wake_triggers = (new_idx != old_idx), active_ph["profile"], []
    if not dry_run:
        st["current_phase_index"], st["current_phase"], st["sticky_floor_index"] = new_idx, active_ph["name"], new_floor
        if phase_changed:
            _append_journal(st, ctx.get("date"), active_ph["name"], "phase", "transition:%s->%s" % (old_name, active_ph["name"]), ok=True, detail={"sticky": active_ph.get("sticky")})
            if (st_cfg.get("interrupts_extra") or {}).get("on_phase_change"):
                wake_triggers.append({"floor": "interrupt_extra:phase_changed", "detail": "phase transitioned: %s -> %s" % (old_name, active_ph["name"])})

    work_st = copy.deepcopy(st) if dry_run else st
    fp_before = _state_fingerprint(ctx)
    all_actions, sub_wakes, _ = _run_subsystems_pass(g, work_st, st_cfg, ctx, dry_run=dry_run)
    if not dry_run:
        for act in all_actions:
            _append_journal(st, ctx.get("date"), active_ph["name"], act["domain"], act["action"], ok=act.get("ok", True), detail=act.get("detail"))
    wake_triggers.extend(sub_wakes)

    ctx_after = collect_context(g, tag=my_tag) if (not dry_run and all_actions) else ctx
    fp_after = _state_fingerprint(ctx_after)
    if not dry_run:
        _update_tick_progress_state(st, ctx_after, all_actions, fp_before, fp_after)

    floor_hits = check_kernel_floor(g, st, ctx=ctx_after, prev_snap=prev_snap, cur_snap=cur_snap)
    wake_triggers = _dedupe_wakes(wake_triggers, floor_hits)
    if not dry_run:
        st["last_pp"], st["updated_at"] = ctx_after.get("political_power"), time.time()
        if wake_triggers:
            st["last_wake_trigger"] = wake_triggers[0]
            _append_journal(st, ctx_after.get("date"), active_ph["name"], "kernel_floor", "wake:%s" % wake_triggers[0]["floor"], ok=True, detail=wake_triggers[0]["detail"])
        _save_persisted()

    days_elapsed_now = st.get("days_elapsed", 0.0)
    if ctx_after.get("date_raw") is not None and st.get("started_date_raw") is not None:
        days_elapsed_now = round(max(0.0, (int(ctx_after["date_raw"]) - int(st["started_date_raw"])) / 24.0), 2)
    h0, h1 = ctx.get("date_raw"), ctx_after.get("date_raw")
    adv_h = max(0, int(h1) - int(h0)) if (h0 is not None and h1 is not None) else 0
    ret = {
        "ok": True, "active": True, "dry_run": bool(dry_run), "phase": active_ph["name"],
        "phase_changed": phase_changed, "days_elapsed": days_elapsed_now, "ticks": st.get("ticks", 0),
        "attempted": len(all_actions), "succeeded": sum(1 for a in all_actions if a.get("ok")),
        "date_before": ctx.get("date"), "date_after": ctx_after.get("date"),
        "clock_advanced_hours": adv_h, "actions": all_actions,
        "wake_triggers": wake_triggers, "should_wake": bool(wake_triggers),
    }
    if adv_h > 0:
        ret["clock_note"] = "game clock advanced by %d hour(s) during post_drained command execution (HOI4 requires unpaused ticks to consume CCommandQueue)" % adv_h
    return ret


__all__ = [
    "CORE_LAW_SLOTS", "DEFAULT_FOCUS_TIER_PREFERENCE", "DEFAULT_HEARTBEAT_DAYS",
    "DEFAULT_MAX_AUTOPILOT_DAYS", "DEFAULT_NO_PROGRESS_LIMIT", "IRREVERSIBLE_FOCUS_KEYWORDS",
    "KERNEL_FLOOR_RULES", "MAX_HEARTBEAT_DAYS", "MAX_JOURNAL_ENTRIES", "MAX_MAX_AUTOPILOT_DAYS",
    "MAX_NO_PROGRESS_LIMIT", "MIN_HEARTBEAT_DAYS", "MIN_MAX_AUTOPILOT_DAYS",
    "MIN_NO_PROGRESS_LIMIT", "STATE_PATH", "STRATEGY_REGISTRY", "acknowledge_wakeup",
    "check_kernel_floor", "classify_pending_events", "clear_standing_orders", "collect_context",
    "compile_profile", "eval_predicate", "format_briefing_section", "get_active_state", "is_active",
    "resolve_active_phase", "run_tick", "set_standing_orders", "status", "strategy_catalog",
    "validate_predicate",
]

# 私有重导出（不列入 __all__；保留 `from x import _name` 兼容，同时让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _DOCTRINE_SERVICE, _HIGH_IMPACT_EVENT_EFFECT_KEYWORDS, _LOCK, _MEM_STATES, _PRED_ATOMIC_SPECS,
    _PRED_COMPOUND_KEYS, _STAGE_PROFILE_KEYS, _TOP_LEVEL_KEYS, _VALID_FOCUS_TIERS, _brief_effects,
    _check_date_tuple, _check_param, _check_session_continuity, _check_unknown_keys,
    _clear_autopilot_caches, _compile_stage_profile, _date_ymd, _deep_merge,
    _division_template_name, _expect_list, _extract_core_laws, _extract_phases,
    _has_high_impact_effects, _init_construction_queue_done, _is_irreversible_focus,
    _load_idea_and_advisor_lookup, _load_known_decisions, _load_persisted, _load_static_focus_keys,
    _load_static_tech_defs, _match_division_role, _norm_effects, _normalize_strategy, _parse_ptr,
    _prod_group, _read_ack_baselines, _safe_date, _select_states_for_building, _state_key,
    _tick_construction, _tick_divisions, _tick_events, _tick_focus, _tick_pp_policy,
    _tick_production, _tick_research, _tick_xp_policy, _validate_kernel_floor_config,
)
