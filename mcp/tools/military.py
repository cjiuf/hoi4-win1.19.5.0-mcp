"""陆军师/编制/训练/模板编辑、将领管理、空降与战报工具。"""
from __future__ import annotations

from .common import OG, TAG, TAG_DEFAULT, _BOOL, _INT, _STR, _ptr, game, register_tools, tool, verified


def _desc(t: str, d: str) -> dict:
    return {"type": t, "description": d}


register_tools([
    ("hoi4_province_ptr", "DEBUG: CProvince* for a province id (calls the engine's GetProvince).",
     {"province": _INT}, ["province"],
     lambda a: {"province": a["province"], "ptr": hex(p) if (p := game().province_ptr(int(a["province"]))) else None}),
    ("hoi4_division_templates", "Division templates (Infanterie-Division and so on).",
     TAG, None, lambda a: game().division_templates(a.get("tag"))),
    ("hoi4_subunit_types", "Battalion types, used when creating or editing a division template.",
     dict(TAG, filter=_STR), None,
     lambda a: (lambda out: {"count": len(out), "subunits": out})(game().subunit_types(a.get("tag"), a.get("filter", "")))),
    ("hoi4_theatres", "Theatre objects.", TAG, None,
     lambda a: (lambda rows: {
         "count": len(rows), "theatres": rows,
         "note": ("only the object pointer and RTTI class are decoded on the "
                  "PE build: no name / owner / division list. Use hoi4_armies "
                  "and hoi4_divisions for the order of battle."),
     })(game().theatres(a.get("tag")))),
    ("hoi4_divisions", "The country's divisions (template + location).",
     dict(TAG, limit=_INT), None, lambda a: game().divisions(a.get("tag"), a.get("limit", 200))),
    ("hoi4_characters", "The country's characters: generals, admirals, advisors, political leaders.",
     dict(TAG, limit=_INT), None, lambda a: game().characters(a.get("tag"), a.get("limit", 5000))),
    ("hoi4_army_status",
     "Verified answer to 'how many divisions do I have'. Reads CCountry+0x290 "
     "through an identity-checked country pointer, falls back to an RTTI scan "
     "when that array is empty, and reports `countable:false` instead of a calm "
     "0 when the enumeration cannot be trusted (the 2026-11-16 failure).",
     {"tag": _desc("string", "Country tag (empty = the player)"),
      "deep": _desc("boolean", "Also run the RTTI fallback scan (~40 s the first time per game process)")},
     None, lambda a: game().army_status(a.get("tag"), a.get("deep", False))),
])


@tool("hoi4_division_selftest",
      "Compare the three independent readings of the division count "
      "(identity pointer / cached tag2index / RTTI deep scan). Run it at the "
      "start of a campaign and after every game restart.",
      {"tag": dict(_STR, description="Country tag (empty = the player)"),
       "deep": dict(_BOOL, description="Also run the RTTI fallback scan (~40 s the "
                                       "first time per game process)")})
def _division_selftest(a):
    import divenum
    return divenum.selftest(game(), a.get("tag"), deep=a.get("deep", True))


@tool("hoi4_train_divisions",
      "Open a division-training conveyor for a template and push its lines onto the map, "
      "or pass `conveyor` (ptr/handle from hoi4_conveyors) to add lines to an existing conveyor. "
      "lines=1..5 (the game silently caps some), state defaults to the capital.",
      dict(TAG, template=_STR, lines=_INT, state=_INT,
           conveyor={"type": "string",
                     "description": "Optional existing conveyor ptr/handle to add lines to instead of creating a new one"},
           series={"type": "integer",
                   "description": "Optional batch count per line (0=infinite, 1=train 1 batch then stop)"}))
def _train_divs(a):
    import verify as _v
    g = game()
    tag = a.get("tag")
    conv = a.get("conveyor")
    before = _v.conveyor_count(g, tag)
    kw = {"conveyor": conv}
    if a.get("series") is not None:
        kw["series"] = int(a.get("series"))
    r = g.train_divisions(a.get("template"), a.get("lines", 2), a.get("state"), tag, **kw)
    if isinstance(r, dict) and (r.get("ok") is False or r.get("mode") == "add_lines_to_existing"):
        return r
    return verified(r, lambda: _v.conveyor_count(g, tag) > before, a.get("template"))


@tool("hoi4_deploy_ready",
      "Push finished (or >= min_progress, default 0.995) conveyor lines onto the map.",
      dict(TAG, min_progress={"type": "number"}, **{}))
def _deploy_ready(a):
    mp = 0.995 if a.get("min_progress") is None else float(a.get("min_progress"))
    return game().deploy_ready_conveyors(a.get("tag"), mp)


@tool("hoi4_conveyors",
      "Division-training conveyors: pointer, handle, deployment state and its lines.",
      TAG)
def _conveyors(a):
    g = game()
    tag = a.get("tag")
    convs = g.conveyors(tag)
    st = g._homeland_state_id(tag)
    return {"count": len(convs), "conveyors": convs,
            "homeland_state": st,
            "deploy_province": g.deployment_province(st, tag=tag)}


register_tools([
    ("hoi4_promote_general",
     "Promote a corps commander to field marshal. Refuses with a reason if the rank is "
     "wrong, and reports whether the promotion actually took.",
     dict(TAG, character=_STR), ["character"],
     lambda a: game().promote_general(a["character"], a.get("tag"))),
    ("hoi4_recruit_unit_leader",
     "Recruit a new military leader (costs COMMAND POWER, verified via engine CanExecute "
     "and character/CP read-back). type: 0 or 'general'/'corps_commander' (army general, default), "
     "1 or 'field_marshal', 2 or 'admiral'.",
     dict(TAG, type={"description": "0/'general' (default), 1/'field_marshal', or 2/'admiral'"}, dry_run=_BOOL),
     None, lambda a: game().recruit_unit_leader(a.get("type", 0), a.get("tag"), dry_run=bool(a.get("dry_run", False)))),
    ("hoi4_armies",
     "The country's ARMIES and ARMY GROUPS: name, commander, division count, parent group, "
     "active order count. Get pointers here before creating armies or issuing orders.",
     TAG_DEFAULT, None, lambda a: game().order_groups(a.get("tag"))),
    ("hoi4_unassigned_divisions", "Divisions not attached to any army (count and pointers).",
     TAG_DEFAULT, None, lambda a: (lambda d: {"count": len(d), "divisions": [hex(x) for x in d]})(game().unassigned_divisions(a.get("tag")))),
    ("hoi4_create_army",
     "Collect divisions into a new ARMY, exactly like selecting them and pressing the '+' "
     "button. With count, that many unassigned divisions are taken (e.g. 24 then 6 to split 24/6).",
     {"count": _desc("integer", "How many divisions to take (default: all)"),
      "divisions": {"type": "array", "items": _STR, "description": "CArmy isaretcileri (opsiyonel)"}, **TAG_DEFAULT},
     None, lambda a: game().create_army([_ptr(x) for x in a["divisions"]] if a.get("divisions") else None, a.get("count"), a.get("tag"))),
    ("hoi4_create_army_group",
     "Collect armies into an ARMY GROUP (field marshal command). Without armies, every army not already in a group is taken.",
     {"armies": {"type": "array", "items": _STR, "description": "COrdersGroup isaretcileri (opsiyonel)"}, **TAG_DEFAULT},
     None, lambda a: game().create_army_group([_ptr(x) for x in a["armies"]] if a.get("armies") else None, a.get("tag"))),
    ("hoi4_assign_commander",
     "Assign a commander to an army or army group. general: character key or name (from "
     "hoi4_generals). Army groups take field marshals, armies take corps commanders; the "
     "game's own rules are enforced.",
     {**OG, "general": _desc("string", "Character key or name"),
      "allow_unverified": _desc("boolean", "Ignore visibility conditions that cannot be evaluated")},
     ["orders_group", "general"],
     lambda a: game().assign_commander(_ptr(a["orders_group"]), a["general"], allow_unverified=a.get("allow_unverified", False))),
    ("hoi4_generals",
     "The country's generals and field marshals with their EFFECTIVE skills "
     "(attack/defense/planning/logistics, trait bonuses included).",
     TAG_DEFAULT, None, lambda a: game().generals(a.get("tag"))),
    ("hoi4_available_generals",
     "Commanders the player can actually assign right now (visible under the current "
     "government), sorted by skill. Filter with rank: field_marshal / corps_commander / navy_leader.",
     {"rank": _STR, **TAG_DEFAULT}, None, lambda a: game().available_generals(a.get("tag"), a.get("rank"))),
])


@tool(
    "hoi4_duplicate_division_template",
    "Duplicate an existing division template into a brand-new one. Army XP cost is "
    "computed dynamically by the engine from the source template's CURRENT battalions "
    "and support companies (e.g. a small cavalry/mountain template costs ~30 XP, "
    "a stock 9-inf template ~65-80 XP, and an upgraded 9inf+3art+support template "
    "costs ~100+ XP). Pass dry_run=true first to quote the exact xp_cost without "
    "spending XP. To also estimate follow-up edit cost before duplicating, call "
    "hoi4_template_edit(template=source_name, ..., dry_run=true) first.",
    {"source_name": _desc("string", "Name of the template to copy"),
     "new_name": _desc("string", "Name for the new template (default '<source> Copy')"),
     "dry_run": _BOOL, **TAG_DEFAULT},
)
def _dup_template(a):
    return game().duplicate_division_template(
        a["source_name"], a.get("tag"), a.get("new_name"), dry_run=bool(a.get("dry_run", False))
    )


@tool("hoi4_template_edit",
      "Edit a division template through CUpdateDivisionTemplateCommand (engine deep-copy). "
      "IMPORTANT: DEFAULT `dry_run=true` (preview only, returns applied=false and does NOT send "
      "the edit); pass `dry_run=false` to actually apply the change and spend army XP! "
      "line counts are per battalion name: line artillery is \"artillery_brigade\" "
      "(\"artillery\" is the support company), e.g. {\"infantry\":9,\"artillery_brigade\":3}. "
      "Invalid/unknown battalion or support names now fail with ok=false instead of silently posting.",
      {"template": _STR, "line": {"type": "object"}, "support": {"type": "object"},
       "regimental_support": {"type": "object", "description": "Regimental support companies (max 5), e.g. {\"field_guns\": 3}"},
       "dry_run": {"type": "boolean", "description": "Preview only (DEFAULT true); pass false to apply"},
       "tag": _STR})
def _tmpl_edit(a):
    import templedit
    g = game()
    name = a.get("template")
    tmpls = g.division_templates(a.get("tag"))
    pick = None
    for t in tmpls:
        if str(t.get("index")) == str(name) or t.get("name") == name:
            pick = t; break
    if not pick:
        raise KeyError("no such template: %s" % name)
    return templedit.edit_template(g, int(pick["ptr"], 16), a.get("line"),
                                   a.get("dry_run", True), a.get("support"),
                                   tag=a.get("tag"),
                                   regimental_counts=a.get("regimental_support"))


register_tools([
    (
        "hoi4_template_composition",
        "Division template makeup: how many battalions of each type (infantry, artillery, "
        "light_armor, motorized...) plus support companies. Pass name/index to filter.",
        {"name": {"type": "string", "description": "Template name or index (optional)"}, **TAG_DEFAULT}, None,
        lambda a: game().template_composition(a.get("tag"), a.get("name")),
    ),
    (
        "hoi4_division_detail",
        "Divisions ONE BY ONE, using the game's own field names: organisation, strength (HP), "
        "experience, entrenchment, fuel, supply ratio, days out of supply, damage taken, parent "
        "army, template. With order_group, only that army's divisions.",
        {"order_group": {"type": "string", "description": "COrdersGroup ptr (opsiyonel)"},
         "limit": {"type": "integer"}, **TAG_DEFAULT}, None,
        lambda a: game().division_detail(a.get("tag"), a.get("limit", 200), _ptr(a.get("order_group"))),
    ),
])


@tool("hoi4_add_to_army",
      "Add unassigned divisions (or divisions from another army via from_army) into an EXISTING "
      "army (orders_group) without creating a new army. NOTE: by default this only changes army "
      "ownership and does NOT move divisions off their current provinces (`positions_moved: false`); "
      "pass `move_to_province` (with default `spread=true`) to transfer AND relocate them away "
      "from an overloaded front in one step. When orders_group already has a front order and "
      "order_id is omitted, divisions attach to that front order via COrderAssignCommand.",
      {**OG,
       "divisions": {"type": "array", "items": {"type": "string"},
                     "description": "CArmy pointers (optional; default = unassigned non-paradrop divisions)"},
       "from_army": {"type": "string",
                     "description": "Optional source COrdersGroup ptr to merge/transfer divisions from"},
       "count": {"type": "integer",
                 "description": "Optional max number of divisions to move (default: fill up to 24)"},
       "order_id": {"type": "integer",
                    "description": "Optional target order id inside orders_group (0 = army only)"},
       "move_to_province": {"type": "integer",
                            "description": "Optional province id to relocate the transferred divisions to right away"},
       "spread": {"type": "boolean",
                  "description": "When move_to_province is set, spread across nearby friendly provinces (default true)"},
       "max_per_province": {"type": "integer",
                            "description": "Max divisions per province when moving with spread=true (default 8)"},
       **TAG_DEFAULT},
      ["orders_group"])
def _add_to_army(a):
    divs = [_ptr(x) for x in a["divisions"]] if a.get("divisions") else None
    return game().add_divisions_to_army(
        _ptr(a["orders_group"]),
        divisions=divs,
        count=a.get("count"),
        from_army=_ptr(a["from_army"]) if a.get("from_army") else None,
        order_id=a.get("order_id"),
        tag=a.get("tag"),
        move_to_province=a.get("move_to_province"),
        spread=bool(a.get("spread", True)),
        max_per_province=a.get("max_per_province"),
    )


@tool("hoi4_paradrop",
      "Create or reuse a PARADROP order (battle-plan kind 4) on an orders group. order_id=0 "
      "(default) makes the engine allocate the type-4 order and store the source province; "
      "order_id=<id> reuses that order. The target is attached afterwards and the engine only "
      "accepts a land province that is not the source and lies inside paradrop range of a "
      "transport wing.",
      {**OG, "order_id": {"type": "integer",
                          "description": "0 = create a new type-4 order, else reuse this id"},
       "source": {"type": "integer",
                  "description": "source province id; omit to auto-pick the province whose air "
                                 "base holds this country's transport wing (required by the "
                                 "engine: 0x22EEFE0 computes range from that air base)"},
       "target": {"type": "integer", "description": "target province id"},
       "divisions": {"type": "array", "items": _INT,
                     "description": "division pointers (from hoi4_divisions) to assign"},
       "confirm": {"type": "boolean"},
       "dry_run": {"type": "boolean"}},
      ["orders_group", "target"])
def _paradrop(a):
    src = a.get("source")
    divs = [_ptr(x) for x in (a.get("divisions") or [])] or None
    return game().paradrop(
        _ptr(a["orders_group"]),
        source_province=None if src is None else int(src),
        target_province=int(a["target"]),
        divisions=divs,
        order_id=int(a.get("order_id") or 0),
        confirm=bool(a.get("confirm")),
        dry_run=bool(a.get("dry_run")),
    )


@tool("hoi4_paradrop_reserved",
      "List the divisions every automatic land dispatcher refuses to touch: paratrooper "
      "templates, divisions currently executing a type-4 order, and every division of an army "
      "that owns a paradrop order. This is the exemption set used by the front laws, "
      "activate_army_battleplans, housekeep_divisions and deploy_to_border.",
      {"tag": {"type": "string", "description": "country tag, default player"}})
def _paradrop_reserved(a):
    import divreserve
    return divreserve.reserved(game(), (a.get("tag") or None))


@tool("hoi4_paradrop_targets",
      "List the province ids the ENGINE accepts as a paradrop target for this army: land, not "
      "the source, and inside the range of the transport wing stationed in the source air "
      "base. Uses COrderInstance::CanSetProvinceTarget (0x22EEFE0), i.e. exactly the check "
      "COrderSetParadropTargetCommand::CanExecute uses.",
      {**OG, "source": {"type": "integer",
                        "description": "source province id; omit to auto-pick the transport "
                                       "air base province"},
       "limit": {"type": "integer", "description": "highest province id to scan (default 2000)"},
       "tag": {"type": "string", "description": "optional: only provinces this country controls"}},
      ["orders_group"])
def _paradrop_targets(a):
    src = a.get("source")
    og = _ptr(a["orders_group"]) if a.get("orders_group") is not None else None
    tag = (a.get("tag") or "").upper() or None
    out = game().paradrop_targets(
        orders_group=og,
        source_province=None if src is None else int(src),
        limit=int(a.get("limit") or 2000),
        target_tag=tag,
    )
    if isinstance(out, dict):
        return out
    provs = list(out or [])
    if tag:
        try:
            import mapdata
            ctrl = mapdata.province_controller_map(game())
            provs = [p for p in provs if ctrl.get(p) == tag]
        except Exception as exc:
            import diag as _diag
            _diag.warn("mcp.military.state_provinces_filter", exc)
    return {"ok": True, "count": len(provs), "provinces": provs}


@tool("hoi4_combat_report",
      "ACTIVE BATTLES: every live CLandCombat with its province, terrain, both sides' "
      "countries, division counts and organisation/HP pools. `count` is the real battle "
      "count (CGameState+0x260 CCombatManager -> +0x08 CPdxArray<CLandCombat*>), and "
      "all=true returns every battle in the world, not just ours. Defaults to compact=true "
      "(top-10 low_org_divisions, top-15 activity divisions, deprecated alias omitted) so the "
      "output stays well under 3k tokens; pass compact=false or low_org_limit=N for full detail. "
      "Nothing here is a cheat: pure reads.",
      {"all": _BOOL,
       "compact": {"type": "boolean", "description": "Compact output (default true, <3k tokens)"},
       "low_org_limit": {"type": "integer", "description": "Max low_org_divisions rows (default 10 in compact mode)"}})
def _combat_report(a):
    import combat
    g = game()
    compact = bool(a.get("compact", True))
    low_lim = int(a.get("low_org_limit") or (10 if compact else 80))
    low_lim = max(0, min(low_lim, 200))
    act_lim = 15 if compact else 40
    recs = combat.combats(g, only_mine=not a.get("all", False))
    out = {"count": len(recs),
           "compact": compact,
           "source": "CGameState+0x260 CCombatManager +0x08 -> CPdxArray<CLandCombat*>",
           "damage_rates_available": bool(combat.DAMAGE_RATES),
           "combats": [{k: v for k, v in r.items() if not k.startswith("_")} for r in recs]}
    try:
        out["activity"] = combat.activity(g, limit=act_lim)
    except Exception as e:
        out["activity_error"] = repr(e)
    _adc_raw = {}
    try:
        _adc_raw = combat.active_division_combats(g, limit=low_lim) or {}
        if compact:
            _divs = list(_adc_raw.get("divisions") or [])[:low_lim]
            out["low_org_divisions"] = {
                "count": int(_adc_raw.get("count") or len(_divs)),
                "showing": len(_divs),
                "truncated": int(_adc_raw.get("count") or 0) > len(_divs),
                "basis": _adc_raw.get("basis"),
                "tags": _adc_raw.get("tags"),
                "divisions": _divs,
            }
        else:
            out["low_org_divisions"] = _adc_raw
    except Exception as e:
        out["fallback_error"] = str(e)
    _act = out.get("activity") or {}
    if _act.get("first_sample") or _adc_raw.get("basis") != "delta":
        out["fighting_now"] = None
        _act["hint"] = ("first sample for this process -- call hoi4_combat_report "
                        "again after the clock runs to get kill/damage deltas")
    else:
        _kills = [r for r in (_act.get("divisions") or [])
                  if (r.get("killed_delta") or 0) > 0]
        out["fighting_now"] = bool(_kills)
        out["killing_now"] = {"divisions": len(_kills),
                              "killed_delta": sum(r["killed_delta"] for r in _kills)}
        out["taking_damage"] = {"divisions": _act.get("engaged") or 0,
                                "note": ("org/str fell -- out-of-supply attrition "
                                         "looks identical here, so only killed_delta>0 "
                                         "counts as fighting")}
    if not recs:
        out["note"] = ("no battle involves %s right now -- check `all: true` to see "
                       "every battle in the world" % g.player_tag())
    elif not combat.DAMAGE_RATES:
        out["note"] = ("the battle list is real, but the damage-rate fields are not "
                       "recovered on the Windows build: verdicts stay `unknown` and "
                       "`activity[].killed_delta` is the live fighting signal. The "
                       "micro engine refuses to act on a battle it cannot score.")
    return out


@tool(
    "hoi4_army_training",
    "Read or toggle army/army-group exercise training via COrderSetTrainingCommand "
    "(default stop_at_regular=true for Shift-exercise). Omit orders_group to read status.",
    {"orders_group": {"type": "string", "description": "COrdersGroup ptr, index, or omit to query"},
     "enabled": {"type": "boolean", "description": "true=start exercise, false=stop"},
     "stop_at_regular": {"type": "boolean", "description": "Shift-exercise (stop at Regular level, default true)"},
     "dry_run": {"type": "boolean"},
     "tag": _STR},
)
def _army_training(a):
    from game_model import army_training as _at
    from .common import ensure_cmd_backend
    g = game()
    if a.get("orders_group") is None:
        return _at.get_training_status(g, tag=a.get("tag"))
    return _at.set_army_training(
        g, a["orders_group"],
        enabled=bool(a.get("enabled", True)),
        stop_at_regular=bool(a.get("stop_at_regular", True)),
        tag=a.get("tag"), dry_run=bool(a.get("dry_run", False)),
        backend=ensure_cmd_backend(),
    )
