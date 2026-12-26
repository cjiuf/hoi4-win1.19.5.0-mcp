# -*- coding: utf-8 -*-
"""谍报机关、外交动作、宣战与和会动作处理器（12 个）。"""
from __future__ import annotations

from . import register_action


@register_action("create_intelligence_agency")
def _act_create_agency(g, args, t):
    return g.create_intelligence_agency(tag=t, dry_run=bool(args.get("dry_run", False)))


@register_action("upgrade_intelligence_agency")
def _act_upgrade_agency(g, args, t):
    return g.upgrade_intelligence_agency(
        args["upgrade"], tag=t, queue=bool(args.get("queue", False)),
        queue_index=int(args.get("queue_index") or 0),
        dry_run=bool(args.get("dry_run", False)),
    )


@register_action("recruit_operative")
def _act_recruit_operative(g, args, t):
    return g.recruit_operative(args["operative"], tag=t, dry_run=bool(args.get("dry_run", False)))


@register_action("become_spymaster")
def _act_become_spymaster(g, args, t):
    return g.become_spymaster(tag=t, dry_run=bool(args.get("dry_run", False)))


@register_action("create_operation")
def _act_create_operation(g, args, t):
    return g.create_operation(
        args["operation_id"], str(args["target"]).upper(),
        operative_handles=args.get("operatives"),
        auto_commence=bool(args.get("auto_commence", False)),
        auto_repeat=bool(args.get("auto_repeat", False)),
        tag=t, dry_run=bool(args.get("dry_run", False)),
    )


@register_action("launch_operation")
def _act_launch_operation(g, args, t):
    return g.launch_operation(args["operation_handle"], tag=t, dry_run=bool(args.get("dry_run", False)))


@register_action("set_operative_mission")
def _act_set_operative_mission(g, args, t):
    return g.set_operative_mission(
        args["operatives"], args["mission"],
        target_tag=args.get("target_tag"), target_state=args.get("target_state"),
        tag=t, dry_run=bool(args.get("dry_run", False)),
    )


@register_action("diplomatic_action")
def _act_diplomatic_action(g, args, t):
    return g.diplomatic_action(
        str(args["action"]).lower(), str(args["target"]).upper(),
        tag=t, dry_run=bool(args.get("dry_run", False)), force=bool(args.get("force", True)),
    )


@register_action("respond_incoming_diplomatic_action")
def _act_respond_incoming_diplo(g, args, t):
    return g.incoming_diplomatic_action(
        tag=t, handle=args["handle"], decision=args["decision"],
        process_ai_response=bool(args.get("process_ai_response", False)),
        dry_run=bool(args.get("dry_run", False)),
    )


@register_action("justify_wargoal")
def _act_justify_wargoal(g, args, t):
    return g.justify_wargoal(
        str(args["target"]).upper(), wargoal=args.get("wargoal", "take_state"),
        states=args.get("states"), force=bool(args.get("force", False)),
        dry_run=bool(args.get("dry_run", False)), tag=t,
    )


@register_action("declare_war")
def _act_declare_war(g, args, t):
    # 分离战术门禁与战略外交门禁：override_checks 仅跳过战术门禁，绝不静默覆盖高危战略升级确认
    oc = bool(args.get("override_checks", False))
    ack_cb = args.get("ack_co_belligerents", False)
    conf_esc = bool(args.get("confirm_escalation", False))
    try:
        return g.declare_war(
            str(args["target"]).upper(), dry_run=bool(args.get("dry_run", False)),
            force=oc, override_checks=oc, ack_co_belligerents=ack_cb,
            confirm_escalation=conf_esc,
        )
    except TypeError:
        return g.declare_war(
            str(args["target"]).upper(), dry_run=bool(args.get("dry_run", False)),
            force=oc, override_checks=oc, ack_co_belligerents=bool(ack_cb),
        )


@register_action("peace_demands")
def _act_peace_demands(g, args, t):
    import peacewin
    lose_idx = g.country(str(args["loser"]).upper()).tag_id
    win_tag = args.get("winner")
    win_idx = g.country(str(win_tag).upper()).tag_id if win_tag else int(g.player_tag_id())
    kinds = args.get("kinds") or ["state"]
    states = args.get("states")
    replace = bool(args.get("replace", False))
    replace_all = bool(args.get("replace_all", False))
    append = bool(args.get("append", not (replace or replace_all))) and (not replace) and (not replace_all)
    with g:
        conf = peacewin.live_conference(g)
        if not conf:
            return {"ok": False, "error": "no peace conference is open"}
        finfo = {}
        try:
            try:
                turn, acts = peacewin.submit_demands(
                    g, conf, win_idx, lose_idx, kinds, states=states, filter_info=finfo,
                    append=append, replace=replace, replace_all=replace_all,
                )
            except TypeError:
                turn, acts = peacewin.submit_demands(
                    g, conf, win_idx, lose_idx, kinds, states=states, filter_info=finfo,
                    append=append, replace=replace or replace_all,
                )
        except ValueError as e:
            return {"ok": False, "error": str(e), **finfo}
        out = {
            "ok": True, "turn": turn, "actions": len(acts),
            "mode": finfo.get("mode"), "replace_scope": finfo.get("replace_scope"),
            "added_actions": finfo.get("added_actions"),
            "replaced_actions_count": finfo.get("replaced_actions_count"),
            "total_queued_actions": finfo.get("total_queued_actions"),
            "queued_states_by_loser": finfo.get("queued_states_by_loser"),
            "estimated_added_cost": finfo.get("estimated_added_cost"),
            "estimated_total_cost": finfo.get("estimated_total_cost"),
            "score_now": finfo.get("score_now"), "over_budget": finfo.get("over_budget"),
            "loser": str(args["loser"]).upper(), "status": peacewin.summary(g),
        }
        for fk in ("preserved_other_losers", "dropped_states_by_loser", "warning", "budget_warning"):
            if finfo.get(fk):
                out[fk] = finfo[fk]
        if states is not None:
            out["matched_states"] = finfo.get("matched_states")
            if finfo.get("ignored_states"):
                out["ignored_states"] = finfo["ignored_states"]
        return out


@register_action("peace_finish")
def _act_peace_finish(g, args, t):
    import peacewin
    act = str(args.get("action") or "done")
    cidx = int(g.player_tag_id())
    allow_empty = bool(args.get("allow_empty", False))
    with g:
        if act == "done":
            try:
                return peacewin.finish(g, cidx, allow_empty=allow_empty)
            except TypeError:
                return peacewin.finish(g, cidx)
        return peacewin.execute(g, act, cidx)


@register_action("send_state_control_action")
def _act_send_state_control(g, args, t):
    import _diplo_extended as _de
    import cmdwin
    return _de.send_state_control_action(
        g, str(args["kind"]).lower(), str(args["target"]).upper(),
        args["state_ids"], tag=t,
        force=bool(args.get("force", True)),
        dry_run=bool(args.get("dry_run", False)),
        cmdwin_mod=cmdwin,
    )


@register_action("send_volunteer_action")
def _act_send_volunteer(g, args, t):
    import _diplo_extended as _de
    import cmdwin
    return _de.send_volunteer_action(
        g, str(args["target"]).upper(), args["division_handles"], tag=t,
        send_air_volunteers=bool(args.get("send_air_volunteers", False)),
        force=bool(args.get("force", True)),
        dry_run=bool(args.get("dry_run", False)),
        cmdwin_mod=cmdwin,
    )


@register_action("set_decryption")
def _act_set_decryption(g, args, t):
    import cmdwin
    from game_model import cryptology as _cr
    return _cr.set_decryption(
        g, str(args["target"]).upper(),
        start=bool(args.get("start", True)), tag=t,
        dry_run=bool(args.get("dry_run", False)), backend=cmdwin,
    )


@register_action("activate_decryption_bonus")
def _act_activate_decryption_bonus(g, args, t):
    import cmdwin
    from game_model import cryptology as _cr
    return _cr.activate_decryption_bonus(
        g, str(args["target"]).upper(), tag=t,
        dry_run=bool(args.get("dry_run", False)), backend=cmdwin,
    )


@register_action("hide_decryption")
def _act_hide_decryption(g, args, t):
    import cmdwin
    from game_model import cryptology as _cr
    return _cr.hide_decryption(
        g, str(args["target"]).upper(), tag=t,
        dry_run=bool(args.get("dry_run", False)), backend=cmdwin,
    )
