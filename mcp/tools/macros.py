"""四大战略运营宏与参谋部每日例行结算工具。"""
from __future__ import annotations

from .common import TAG_DEFAULT, _BOOL, _STR, game, tool
_STAFF_APPLIED = {"date": None, "move_date": None, "log": []}

@tool("hoi4_rebalance_production",
      "VETERAN MACRO: Automatically rebalance military factories across all lines based on "
      "real equipment stockpiles, surplus lines (e.g. >20k rifles wasting 16 factories), "
      "shortfalls (e.g. 0 artillery), and playbook ratios. Shrinks surplus lines FIRST to "
      "free factories, then tops up deficit lines. Pass dry_run=true to preview.",
      dict(TAG_DEFAULT,
           dry_run={"type": "boolean", "description": "Preview rebalance plan without changing lines (default false)"},
           min_factories_per_line={"type": "integer", "description": "Minimum factories kept on active lines (default 1)"}))
def _rebalance_production(a):
    import macros as _mc
    return _mc.rebalance_production(
        game(),
        tag=a.get("tag"),
        dry_run=bool(a.get("dry_run", False)),
        min_factories_per_line=int(a.get("min_factories_per_line", 1)),
    )


@tool("hoi4_upgrade_template_preset",
      "VETERAN MACRO: One-step division template upgrade using validated veteran presets "
      "(inf_9_1, inf_9_3, inf_9_3_aa, inf_9_0_hold, armor_light_20w, armor_medium_30w). "
      "Auto-selects the main infantry/armor template if omitted, calculates army-wide equipment "
      "deficit, applies CUpdateDivisionTemplateCommand (with real XP check), and when "
      "auto_rebalance=true immediately shifts factories from surplus lines to cover artillery/support/armor deficits. "
      "Defaults to dry_run=true for safe preview; pass dry_run=false to execute.",
      dict(TAG_DEFAULT,
           preset={"type": "string",
                   "description": "Preset key: inf_9_1, inf_9_3 (recommended), inf_9_3_aa, inf_9_0_hold, armor_light_20w, armor_medium_30w"},
           template={"type": "string", "description": "Optional explicit template name (auto-detected if omitted)"},
           auto_rebalance={"type": "boolean", "description": "Auto-rebalance military factories after upgrade (default true)"},
           dry_run={"type": "boolean", "description": "Preview XP cost, equipment deficit & factory rebalance (default true)"}))
def _upgrade_template_preset(a):
    import macros as _mc
    return _mc.upgrade_template_preset(
        game(),
        preset=a.get("preset", "inf_9_3"),
        template=a.get("template"),
        tag=a.get("tag"),
        auto_rebalance=bool(a.get("auto_rebalance", True)),
        dry_run=bool(a.get("dry_run", True)),
    )


@tool("hoi4_plan_front_allocation",
      "VETERAN MACRO: Multi-front strategic force allocation before war. Calls war_escalation_forecast "
      "to detect all bordering co-belligerents (guarantors / faction allies), reserves >=12% homeland "
      "strategic reserve, caps every front at its calibrated real supply capacity (never starving 42 "
      "divisions on 4 provinces), and outputs a verdict (ready / risky / suicidal). Pass execute=true "
      "to deploy safely while protecting secondary co-belligerent borders.",
      dict(TAG_DEFAULT,
           target={"type": "string", "description": "Primary enemy tag (e.g. BEL, POL, FRA)"},
           reserve_ratio={"type": "number", "description": "Fraction of divisions held in homeland reserve (default 0.12)"},
           min_reserve={"type": "integer", "description": "Minimum homeland reserve divisions (default 4)"},
           execute={"type": "boolean", "description": "Execute deployment with secondary-border protection (default false: plan only)"},
           allow_understrength={"type": "boolean", "description": "Allow executing even when verdict is suicidal (default true; pass false to enforce understrength guard)"}),
      ["target"])
def _plan_front_allocation(a):
    import macros as _mc
    return _mc.plan_front_allocation(
        game(),
        target_tag=a["target"],
        tag=a.get("tag"),
        reserve_ratio=float(a.get("reserve_ratio", 0.12)),
        min_reserve=int(a.get("min_reserve", 4)),
        execute=bool(a.get("execute", False)),
        allow_understrength=bool(a.get("allow_understrength", True)),
    )


@tool("hoi4_strategic_health",
      "Pure read-only veteran strategic health board: checks division count vs year curve, "
      "main infantry template quality vs idle army XP, production imbalance (rifle surplus vs artillery zero), "
      "and live out-of-supply divisions.",
      TAG_DEFAULT)
def _strategic_health(a):
    import macros as _mc
    return _mc.strategic_health_board(game(), tag=a.get("tag"))


@tool("hoi4_staff_tick",
      "Staff policy layer, one entry point. SUPPLY: how many divisions each province "
      "can actually feed (infrastructure, supply hub, railway, victory points - all "
      "from the game's own map and history files), which provinces are over capacity "
      "and where the surplus should go. detail=full returns the per-province table; "
      "every tick is appended to calling/staff_shadow.jsonl so the coefficients can "
      "be fitted against the engine's own supply ratios. "
      "READ-ONLY BY DEFAULT: without apply=true this only reports plans "
      "(live:false, applied_this_tick:false) and changes NOTHING - not supply, not "
      "industry, not the army, not the focus. apply=true performs all four, at most "
      "once per game day, and never while paused.",
      dict(TAG_DEFAULT, detail=_STR, apply=_BOOL), [])
def _run_staff_policy(mod_name: str, g, tag, due: bool, *, focus_order: bool = False):
    try:
        mod = __import__(mod_name)
        plan_res = mod.plan(g, tag)
        if due:
            plan_res["applied"] = mod.apply(g, plan_res, tag) if focus_order else mod.apply(g, tag, plan_res)
        return plan_res
    except Exception as e:
        return {"ok": False, "error": repr(e)}


def _staff_tick(a):
    """一次调用串联补给、工业、陆军与国策参谋（默认纯只读，显式 apply=true 且未暂停时每日至多写一次）。"""
    import staff_supply as ss
    g = game()
    try:
        date = g.date().get("text")
    except Exception:
        date = None
    shadow = bool(ss.cfg().get("shadow", True))
    want_apply = a.get("apply")
    live = False if want_apply is None else bool(want_apply)
    if want_apply is not None:
        shadow = not live
    try:
        import session as _sess
        paused = bool(_sess.is_paused(g))
    except Exception:
        paused = True

    due_moves = bool(live and not shadow and date and date != _STAFF_APPLIED.get("move_date") and not paused)
    due = bool(live and date and date != _STAFF_APPLIED["date"] and not paused)
    _tag = a.get("tag")
    rep = ss.plan(g, _tag, apply_moves=due_moves)
    try:
        rep["logged"] = ss.shadow_log(rep, date)
    except Exception as e:
        rep["logged"] = "error: %r" % (e,)
    if (a.get("detail") or "summary") != "full":
        rep.pop("provinces", None)
        rep["overloaded"] = rep.get("overloaded", [])[:8]
        rep["moves"] = rep.get("moves", [])[:12]
    rep.update(
        date=date, live=live, applied_this_tick=due, applied_moves_this_tick=due_moves,
        supply_shadow=shadow, paused=bool(paused),
    )
    if due:
        _STAFF_APPLIED["date"] = date
    if due_moves:
        _STAFF_APPLIED["move_date"] = date
    rep["industry"] = _run_staff_policy("staff_industry", g, _tag, due)
    rep["army"] = _run_staff_policy("staff_army", g, _tag, due)
    rep["focus"] = _run_staff_policy("staff_focus", g, _tag, due, focus_order=True)
    if not live:
        rep["blocked_by"] = "read_only"
        rep["hint"] = "report only; pass apply=true to let the staff queue construction, regroup armies and set the focus"
    elif paused:
        rep["blocked_by"] = "paused"
        rep["hint"] = "the game is paused; apply runs on the first tick with the clock running"
    return rep
