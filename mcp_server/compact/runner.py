# -*- coding: utf-8 -*-
"""Compact 回合引擎门面：事务式 Plan 执行、等钟+简报合一与全量兼容导出。"""
from __future__ import annotations

import os
import time

from .actions import ACTION_HANDLERS, dispatch_action as _dispatch_action
from .brief_collect import (
    _build_turn_brief_body,
    _filter_visible_decisions,
    build_turn_brief,
)
from .brief_render import _render_brief_markdown
from .inspect_topics import (
    TOPIC_HANDLERS,
    _compact_staff_report,
    _run_inspect_one,
    inspect_topics,
)
from .specs import (
    ACTION_SPECS,
    ALLOWED_ACTIONS,
    ALLOWED_INSPECT_TOPICS,
    MAX_ACTIONS_PER_TURN,
    MAX_INSPECT_QUERIES,
    MAX_MEMO_CHARS,
    _NO_FOREGROUND_NEEDED,
    _check_arg_type,
    _normalize_action_args,
    validate_plan,
)
from .state_guards import (
    STATE_PATH,
    _empty_turn_state,
    _estimate_tokens,
    _fmt_num,
    _has_empty_orders,
    _proc_start_ticks,
    _process_alive,
    _quiesce_after_pause,
    _safe_call,
    _state_belongs_to_session,
    _version_guard,
    _window_guard,
    load_turn_state,
    reset_turn_state,
    save_turn_state,
)

HERE = os.path.dirname(os.path.abspath(__file__))

# 批处理后需要立刻复算红点的动作集合
_REDDOT_REFRESH_OPS = frozenset({
    "ack_red_dot",
    "unlock_doctrine", "design_equipment_preset", "design_equipment",
    "upgrade_template_preset", "edit_template", "duplicate_template",
    "set_production", "upgrade_production", "rebalance_production",
    "add_construction", "housekeep", "start_research", "fill_research",
    "set_focus", "select_event", "add_idea", "hire_advisor",
})


def _summarize_action_result(op, args, res):
    """把单条执行结果压缩成一行极简回执，节省下回合 token。"""
    if not isinstance(res, dict):
        return "[OK] %s -> %s" % (op, str(res)[:80])
    ok = res.get("ok")
    blocked = res.get("blocked_by")
    err = res.get("error") or (res.get("reason") if ok is not True else None)
    arg_brief = ",".join(
        "%s=%s" % (k, v)
        for k, v in (args or {}).items()
        if k not in ("tag", "on_error")
    )[:60]
    if ok is False or blocked or err:
        return "[FAIL] %s(%s): %s" % (op, arg_brief, str(blocked or err or "failed")[:100])
    prefix = "[DRY_RUN]" if (res.get("dry_run") is True or res.get("status") == "dry_run") else "[OK]"
    extra = _summarize_extra(op, res)
    return "%s %s(%s)%s" % (prefix, op, arg_brief, extra)


def _summarize_extra(op, res):
    """为高副作用动作附加顶层一行关键摘要。"""
    if op == "housekeep" and res.get("summary"):
        return " -> %s" % str(res["summary"])[:140]
    if op == "army_battleplan" and (res.get("supply_overloaded") or res.get("supply_warning")):
        sup = (res.get("steps") or {}).get("supply") if isinstance(res.get("steps"), dict) else {}
        if isinstance(sup, dict) and sup.get("committed_ratio") is not None:
            return " [WARN: supply_overload %sx (%s/%s divs)]" % (
                sup.get("committed_ratio"), sup.get("committed"), sup.get("capacity")
            )
        return " [WARN: %s]" % str(res.get("supply_warning") or "supply_overloaded")[:90]
    if op == "peace_finish" and res.get("net_states_gained_count") is not None:
        return " -> gained=%d states (at_war=%s)" % (
            int(res.get("net_states_gained_count") or 0), res.get("at_war_after")
        )
    if op == "declare_war" and (res.get("new_co_belligerents") or res.get("guaranteed_by")):
        return " -> co_belligerents=%d (est_enemy_divs=%s)" % (
            len(res.get("new_co_belligerents") or ()), res.get("total_enemy_divisions_est")
        )
    return ""


def _preflight_execute(g, plan, dry_run):
    """执行前置门禁：Plan 静态校验、版本守卫、干跑预览、进程存活与前台窗口守卫。"""
    ok, errs = validate_plan(plan)
    if not ok:
        return None, {"ok": False, "blocked_by": "invalid_plan", "errors": errs}

    actions = []
    for a in (plan.get("actions") or []):
        norm_args, _ = _normalize_action_args(a["op"], a.get("args"))
        actions.append({"op": a["op"], "args": norm_args, "on_error": a.get("on_error", "continue")})

    v_ok, v_err = _version_guard(g)
    if not v_ok:
        return None, {"ok": False, "blocked_by": "version_mismatch", "error": v_err}

    if dry_run:
        preview = [
            "[DRY] %s(%s)" % (a["op"], ",".join("%s=%s" % (k, v) for k, v in (a.get("args") or {}).items()))
            for a in actions
        ]
        return None, {
            "ok": True,
            "dry_run": True,
            "planned_count": len(actions),
            "receipt_text": "\n".join(preview) if preview else "(无动作)",
            "memo": plan.get("memo"),
        }

    if not _process_alive(g):
        return None, {"ok": False, "blocked_by": "process_dead", "error": "游戏进程已不可读"}

    need_fg = any(
        (a["op"] not in _NO_FOREGROUND_NEEDED)
        and not (
            a["op"] == "autopilot_tick"
            and (bool((a.get("args") or {}).get("dry_run")) or bool((a.get("args") or {}).get("ack")))
        )
        for a in actions
    )
    if need_fg:
        fg_ok, fg_reason, ws = _window_guard(g)
        if not fg_ok:
            return None, {
                "ok": False,
                "blocked_by": fg_reason,
                "window": ws,
                "error": "写命令前游戏窗口必须位于前台且非最小化（请手动切回游戏窗口后重试）",
            }
    return actions, None


def _run_action_steps(g, actions, tag):
    """串行执行动作列表，每步结束后立即验活并按 on_error 策略决定是否中止。"""
    results, receipt_lines = [], []
    aborted, abort_reason = False, None
    for idx, act in enumerate(actions):
        op, args = act["op"], dict(act.get("args") or {})
        on_err = act.get("on_error", "continue")
        t0 = time.perf_counter()
        try:
            res = _dispatch_action(g, op, args, tag)
        except Exception as e:
            res = {"ok": False, "error": repr(e)}
        dt = round(time.perf_counter() - t0, 3)

        alive = _process_alive(g)
        line = _summarize_action_result(op, args, res) + ("" if alive else " [PROCESS_DEAD!]")
        receipt_lines.append(line)
        step_ok = bool(alive and (not isinstance(res, dict) or (res.get("ok", True) is not False and not res.get("blocked_by"))))
        results.append({
            "index": idx, "op": op, "ok": step_ok, "alive": alive,
            "elapsed_s": dt, "summary": line, "raw": res,
        })
        if not alive:
            aborted, abort_reason = True, "process_dead_after_%s" % op
            break
        if not step_ok and on_err == "abort":
            aborted, abort_reason = True, "action_failed_%s" % op
            break
    return results, receipt_lines, aborted, abort_reason


def _persist_turn_and_heartbeat(g, tag, date_raw, memo, receipt_text, results, aborted, persist_state):
    """覆写持久化回合状态并在有效执行后刷新自动驾驶心跳。"""
    if persist_state:
        cur_pid = getattr(getattr(g, "p", None), "pid", None)
        cur_start = _proc_start_ticks(cur_pid)
        cur_tag = tag or _safe_call(lambda: g.player_tag(), None)
        st = load_turn_state(pid=cur_pid, proc_start=cur_start, tag=cur_tag, date_raw=date_raw)
        st["turn"] = int(st.get("turn") or 0) + 1
        st.update({"pid": cur_pid, "proc_start": cur_start, "tag": cur_tag, "date_raw": date_raw})
        if memo is not None:
            st["memo"] = memo
        st["last_receipt"] = receipt_text
        st["updated_at"] = time.time()
        save_turn_state(st)

    if results and not aborted and any(r["op"] != "ack_autopilot" for r in results):
        try:
            import autopilot as _ap
            if _ap.is_active(g, tag=tag):
                _ap.acknowledge_wakeup(g, tag=tag)
        except Exception as exc:
            import diag as _diag
            _diag.warn("compact.runner.ack_wakeup", exc)


def _refresh_post_plan_reddots(g, results, plan_out):
    """若本批含红点签收或清红点动作，落地后实时复算红点并回写 ack_red_dot 回执。"""
    ops_in_plan = {r.get("op") for r in results}
    if not (ops_in_plan & _REDDOT_REFRESH_OPS):
        return
    try:
        from autopilot.reddots import engine as _rd_post
        ev_post = _rd_post.evaluate(g, fast=True)
        if isinstance(ev_post, dict) and ev_post.get("ok"):
            rem_after = [x["code"] for x in (ev_post.get("blocking") or [])]
            plan_out["remaining_blocking"] = rem_after
            for r_item in results:
                if r_item.get("op") == "ack_red_dot" and isinstance(r_item.get("raw"), dict):
                    r_item["raw"]["remaining_blocking_after_plan"] = list(rem_after)
                    r_item["raw"]["remaining_blocking"] = list(rem_after)
    except Exception as exc:
        import diag as _diag
        _diag.warn("compact.runner.reddots_refresh", exc)


def execute_plan(g, plan, dry_run=False, tag=None, persist_state=True):
    """事务式串行执行 Plan DSL，内置前台守卫、版本守卫、写后进程验活与紧凑回执。"""
    actions, early_out = _preflight_execute(g, plan, dry_run)
    if early_out is not None:
        return early_out

    d_before = _safe_call(lambda: g.date(), {}) or {}
    paused_before = _safe_call(lambda: bool(__import__("session").is_paused(g)), None)
    results, receipt_lines, aborted, abort_reason = _run_action_steps(g, actions, tag)

    receipt_text = "\n".join(receipt_lines) if receipt_lines else "(本回合无写动作)"
    d_after = _safe_call(lambda: g.date(), {}) or {}
    h0, h1 = d_before.get("raw"), d_after.get("raw")
    adv_hours = max(0, int(h1) - int(h0)) if (h0 is not None and h1 is not None) else 0

    _persist_turn_and_heartbeat(
        g, tag, h1, plan.get("memo"), receipt_text, results, aborted, persist_state
    )

    ok_count = sum(1 for r in results if r["ok"])
    paused_after = _safe_call(lambda: bool(__import__("session").is_paused(g)), None)
    all_ok = ok_count == len(results)
    plan_out = {
        "ok": not aborted,
        "all_succeeded": all_ok,
        "aborted": aborted,
        "abort_reason": abort_reason,
        "executed": len(results),
        "succeeded": ok_count,
        "failed": len(results) - ok_count,
        "date_before": d_before.get("text"),
        "date_after": d_after.get("text"),
        "clock_advanced_hours": adv_hours,
        "days_elapsed": round(adv_hours / 24.0, 2),
        "paused_before": paused_before,
        "paused_after": paused_after,
        "unpaused_for_drain": bool(paused_before is True and (paused_after is False or adv_hours > 0)),
        "receipt_text": receipt_text,
        "results": results,
    }
    if results and not aborted:
        _refresh_post_plan_reddots(g, results, plan_out)
    if adv_hours > 0:
        plan_out["clock_note"] = (
            "game clock advanced by %d hour(s) during post_drained command execution "
            "(HOI4 requires unpaused ticks to consume CCommandQueue)" % adv_hours
        )
    return plan_out


def wait_and_brief(
    g, max_days=14, until_date=None, signals=None,
    timeout_seconds=None, pause_on_wake=True,
    respect_red_dots=True, tag=None, include_data=False,
    autopilot=None, fast_forward=False, ignore_red_dots=None,
):
    """睡到下一个唤醒信号（并自动暂停），醒来后立即附带新一回合紧凑简报。"""
    from autopilot.turnloop import loop as turnloop
    tl = turnloop.TurnLoop(g, poll=1.5)
    tm = turnloop.resolve_wait_timeout(requested=timeout_seconds)
    eff_total = int(tm["effective"])
    brief_headroom_s = 6 if eff_total >= 45 else 0
    wait_budget_s = max(5, eff_total - brief_headroom_s)
    wait_kw = dict(
        max_days=int(max_days or 14),
        until_date=tuple(until_date) if until_date else None,
        signals=turnloop.ALL_SIGNALS if signals is None else tuple(signals),
        timeout_seconds=wait_budget_s,
        pause_on_wake=bool(pause_on_wake),
        respect_red_dots=bool(respect_red_dots),
        timeout_meta=tm,
        autopilot=autopilot,
        fast_forward=bool(fast_forward),
    )
    if ignore_red_dots:
        wait_kw["ignore_red_dots"] = list(ignore_red_dots)
    try:
        wait_res = tl.wait(**wait_kw)
    except TypeError:
        wait_kw.pop("ignore_red_dots", None)
        wait_res = tl.wait(**wait_kw)
    if wait_res.get("paused") and (
        float(wait_res.get("waited_game_days", wait_res.get("days_elapsed") or 0) or 0) > 0
        or wait_res.get("auto_unpaused")
    ):
        _quiesce_after_pause(g, tag=tag)

    brief_res = build_turn_brief(g, tag=tag, include_data=include_data)
    wait_block = {
        "woke_because": wait_res.get("woke_because"),
        "days_elapsed": wait_res.get("waited_game_days", wait_res.get("days_elapsed")),
        "waited_s": wait_res.get("waited_real_seconds", wait_res.get("waited_s")),
        "timeout_seconds": eff_total,
        "wait_budget_seconds": wait_budget_s,
        "brief_headroom_seconds": brief_headroom_s,
        "requested_timeout_seconds": tm["requested"],
        "timeout_max_seconds": tm["max_s"],
        "timeout_clamped": tm["clamped"],
        "paused": wait_res.get("paused"),
        "blocked_by": wait_res.get("blocked_by"),
        "red_dot_paused": wait_res.get("red_dot_paused"),
        "red_dot_codes": wait_res.get("red_dot_codes") or wait_res.get("blocking_codes"),
    }
    if eff_total > 50:
        wait_block["timeout_warning"] = (
            "effective timeout_seconds=%d exceeds common 60s MCP client RPC timeout; "
            "keep timeout_seconds<=50 (or set HOI4_WAIT_MAX_S<=50) to avoid -32001 disconnects"
            % eff_total
        )
    if wait_res.get("wargoal_woke"):
        wait_block["wargoal_woke"] = True
        wait_block["wargoals"] = wait_res.get("wargoals")
    for wk in ("wake_kind", "clock_stalled", "stall_reason", "peace_open", "blocked_pre_wait"):
        if wk in wait_res and wait_res.get(wk) is not None:
            wait_block[wk] = wait_res.get(wk)
    if wait_res.get("autopilot") is not None:
        wait_block["autopilot"] = wait_res.get("autopilot")
        if wait_res.get("autopilot_woke"):
            wait_block["autopilot_woke"] = True

    out = {
        "ok": wait_res.get("ok", True),
        "wait": wait_block,
        "markdown": brief_res["markdown"],
        "approx_tokens": brief_res["approx_tokens"],
    }
    if wait_res.get("blocked_by"):
        out["blocked_by"] = wait_res["blocked_by"]
    if include_data and "brief" in brief_res:
        out["brief"] = brief_res["brief"]
    return out


__all__ = [
    "ACTION_HANDLERS", "ACTION_SPECS", "ALLOWED_ACTIONS", "ALLOWED_INSPECT_TOPICS", "HERE",
    "MAX_ACTIONS_PER_TURN", "MAX_INSPECT_QUERIES", "MAX_MEMO_CHARS", "STATE_PATH", "TOPIC_HANDLERS",
    "build_turn_brief", "execute_plan", "inspect_topics", "load_turn_state", "reset_turn_state",
    "save_turn_state", "validate_plan", "wait_and_brief",
]

# 私有重导出（不列入 __all__；保留 `from x import _name` 兼容，同时让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _build_turn_brief_body, _check_arg_type, _compact_staff_report, _empty_turn_state,
    _estimate_tokens, _filter_visible_decisions, _fmt_num, _has_empty_orders,
    _render_brief_markdown, _run_inspect_one, _state_belongs_to_session,
)
