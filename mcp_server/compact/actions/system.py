# -*- coding: utf-8 -*-
"""时钟速度、暂停/恢复、红点签收与自动驾驶系统控制动作处理器（8 个）。"""
from __future__ import annotations

from ..state_guards import _has_empty_orders, _runner_attr
from . import register_action


@register_action("set_game_speed")
def _act_set_game_speed(g, args, t):
    kw = {}
    if "allow_max_speed" in args and args.get("allow_max_speed") is not None:
        kw["allow_max_speed"] = bool(args["allow_max_speed"])
    return g.set_game_speed(int(args["speed"]), measure_seconds=args.get("measure_seconds"), **kw)


@register_action("pause")
def _act_pause(g, args, t):
    import session
    return session.pause(g, paused=True)


@register_action("ack_red_dot")
def _act_ack_red_dot(g, args, t):
    from autopilot.reddots import engine as _rd
    return _rd.ack(
        g, code=args["code"], reason=args["reason"],
        snooze_days=args.get("snooze_days"), force=bool(args.get("force", False)),
    )


@register_action("set_standing_orders")
def _act_set_standing_orders(g, args, t):
    import autopilot as _ap
    return _ap.set_standing_orders(
        g, profile=args["profile"], dry_run=bool(args.get("dry_run", False)),
        replace=bool(args.get("replace", True)), tag=t,
    )


@register_action("clear_standing_orders")
def _act_clear_standing_orders(g, args, t):
    import autopilot as _ap
    return _ap.clear_standing_orders(g, reason=args.get("reason") or "", tag=t)


@register_action("autopilot_tick")
def _act_autopilot_tick(g, args, t):
    import autopilot as _ap
    if bool(args.get("ack", False)):
        ack_res = _ap.acknowledge_wakeup(
            g, tag=t, reason=args.get("reason") or "autopilot_tick(ack=true)",
            extend_max_days=bool(args.get("extend_max_days", False)),
        )
        if bool(args.get("dry_run", False)):
            tick_res = _ap.run_tick(g, tag=t, dry_run=True)
            tick_res["ack"] = ack_res
            return tick_res
        return ack_res
    return _ap.run_tick(g, tag=t, dry_run=bool(args.get("dry_run", False)))


@register_action("ack_autopilot")
def _act_ack_autopilot(g, args, t):
    import autopilot as _ap
    return _ap.acknowledge_wakeup(
        g, tag=t, reason=args.get("reason") or "manual_checkin_ok",
        extend_max_days=bool(args.get("extend_max_days", False)),
    )


@register_action("resume")
def _act_resume(g, args, t):
    empty = _runner_attr("_has_empty_orders", _has_empty_orders)(g, t)
    if empty:
        return {
            "ok": False,
            "blocked_by": "empty_orders",
            "empty_order_ids": empty,
            "error": "存在 0 师订单，拒绝解除暂停（请先执行 purge_orders）",
        }
    try:
        from autopilot.reddots import engine as _rd
        gate = _rd.check_unpause_gate(g, ensure_paused=True)
        if gate:
            return gate
    except Exception as _e:
        import diag as _diag
        _diag.warn("turnengine.resume.unpause_gate", _e)
    import session
    return session.pause(g, paused=False)
