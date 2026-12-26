# -*- coding: utf-8 -*-
"""宣战门禁与多态外交动作发送辅助逻辑（拆自 diplomacy_war.py）。"""
from __future__ import annotations

import sys


def _diplo_summary(readiness):
    return {
        "target_faction": readiness.get("target_faction"),
        "guaranteed_by": readiness.get("guaranteed_by") or [],
        "overlord": readiness.get("overlord"),
        "subjects": readiness.get("subjects") or [],
        "co_belligerents": readiness.get("co_belligerents") or [],
        "new_co_belligerents": readiness.get("new_co_belligerents") or [],
        "co_belligerent_borders": readiness.get("co_belligerent_borders") or [],
        "total_enemy_divisions_est": readiness.get("total_enemy_divisions_est"),
    }


def _blocked_war_reply(target_tag, readiness, diplo_sum):
    strat_req = readiness.get("strategic_escalation_required_ack") or []
    strat_blks = readiness.get("strategic_blockers") or []
    is_strat = bool(strat_req and any("STRATEGIC ESCALATION GUARD" in str(x) for x in strat_blks))
    blk_code = "strategic_escalation_unconfirmed" if is_strat else "war_preflight"
    if is_strat:
        hint = (
            "Strategic escalation detected (%s): override_checks=true only bypasses "
            "tactical gates (border/front-line) and will NOT auto-approve major guarantors "
            "or undefended major borders. Pass confirm_escalation=true or "
            "ack_co_belligerents=%s to explicitly accept this coalition."
            % (", ".join(strat_req), strat_req)
        )
    else:
        hint = (
            "Check readiness.blockers: draw battle plan with "
            "hoi4_army_battleplans(enemy_tag=%s), verify casus belli, "
            "and guard borders of any co-belligerents (guarantors / "
            "faction allies) listed in co_belligerent_borders. "
            "override_checks=true bypasses tactical gates only; "
            "confirm_escalation=true (or ack_co_belligerents=[...]) confirms strategic escalation."
            % str(target_tag).upper()
        )
    return {
        "ok": False,
        "blocked_by": blk_code,
        "error": "; ".join(readiness["blockers"] or readiness["warnings"]),
        "readiness": readiness,
        "tactical_blockers": readiness.get("tactical_blockers") or [],
        "strategic_blockers": strat_blks,
        "strategic_escalation_required_ack": strat_req,
        **diplo_sum,
        "hint": hint,
    }


def declare_war(
    g,
    target_tag,
    dry_run=False,
    force=False,
    override_checks=False,
    ack_co_belligerents=False,
    confirm_escalation=False,
):
    """执行战术与战略分离门禁校验后发起宣战。"""
    try:
        readiness = g.war_readiness_check(
            target_tag,
            force=False if override_checks else force,
            hard=not override_checks,
            ack_co_belligerents=ack_co_belligerents,
            confirm_escalation=bool(confirm_escalation),
        )
    except TypeError:
        readiness = g.war_readiness_check(
            target_tag,
            force=force,
            hard=not override_checks,
            ack_co_belligerents=bool(ack_co_belligerents),
        )
    diplo_sum = _diplo_summary(readiness)
    if not readiness["ready"] and not dry_run:
        return _blocked_war_reply(target_tag, readiness, diplo_sum)
    if sys.platform != "win32":
        raise NotImplementedError("declare_war requires Windows PE 1.19.5.0")
    if dry_run:
        return {
            "ok": bool(readiness.get("ready")),
            "dry_run": True,
            "posted": 0,
            "target": target_tag,
            "readiness": readiness,
            **diplo_sum,
            "warnings": readiness.get("warnings") or [],
            "note": "dry_run: no command was built or posted",
        }
    import cmdwin
    import combat
    import time as _t

    c = g._c(target_tag)
    r = cmdwin.declare_war(g, c.tag_id)
    g._settle()
    verified = None
    if r.get("ok"):
        try:
            _t.sleep(2.0)
            verified = target_tag.upper() in combat.enemy_tags(g, g.player_tag(), refresh=True)
        except Exception:
            verified = None
    return {
        "ok": bool(r.get("ok")),
        "posted": r.get("posted"),
        "target": target_tag,
        "target_id": c.tag_id,
        "action": r.get("act"),
        "cmd": r.get("cmd"),
        "at_war_verified": verified,
        **diplo_sum,
        "warnings": readiness.get("warnings") or [],
    }


def diplomatic_action(g, action, target_tag, tag=None, dry_run=False, force=True, verify_can_execute=False):
    """发送通用多态外交动作。"""
    if sys.platform != "win32":
        return {"ok": False, "error": "diplomatic_action requires Windows PE 1.19.5.0"}
    import cmdwin

    src = g._c(tag)
    tgt_u = str(target_tag or "").strip().upper()
    if not tgt_u:
        return {"ok": False, "error": "target_tag is required"}
    try:
        tgt = g.country(tgt_u)
    except Exception as exc:
        return {"ok": False, "error": "invalid target_tag %r: %s" % (tgt_u, exc)}
    res = cmdwin.send_diplomatic_action(
        g,
        action,
        tgt.tag_id,
        from_id=src.tag_id,
        dry_run=bool(dry_run),
        force=bool(force),
        verify_can_execute=bool(verify_can_execute),
    )
    res["from_tag"] = src.tag
    res["target_tag"] = tgt.tag
    return res
