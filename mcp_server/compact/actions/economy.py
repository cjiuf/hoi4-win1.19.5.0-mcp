# -*- coding: utf-8 -*-
"""建造、生产、装备设计、师编模板、贸易、训练与内政管家动作处理器（18 个）。"""
from __future__ import annotations

from . import register_action


@register_action("add_construction")
def _act_add_construction(g, args, t):
    return g.add_construction(
        int(args["state"]), str(args["building"]),
        level=int(args.get("level", 1)), province=int(args.get("province", 0)), tag=t,
    )


@register_action("remove_construction")
def _act_remove_construction(g, args, t):
    return g.remove_construction(int(args["index"]), t)


@register_action("set_production")
def _act_set_production(g, args, t):
    line_arg, eq_arg, amt = args.get("line"), args.get("equipment"), int(args["amount"])
    kw = {}
    if eq_arg is not None or not isinstance(line_arg, int):
        kw["equipment"] = eq_arg
    if "auto_reclaim" in args and args.get("auto_reclaim") is not None:
        kw["auto_reclaim"] = bool(args["auto_reclaim"])
    if args.get("reserve_overflow"):
        kw["reserve_overflow"] = True
    if kw:
        try:
            return g.set_production_amount(line_arg, amt, t, **kw)
        except TypeError:
            pass
    return g.set_production_amount(int(line_arg), amt, t)


@register_action("upgrade_production")
def _act_upgrade_production(g, args, t):
    import macros as _mc
    kw = {}
    if args.get("variant_name"):
        kw["variant_name"] = str(args["variant_name"])
    if args.get("variant_handle") is not None:
        kw["variant_handle"] = args["variant_handle"]
    return _mc.upgrade_production_line(
        g, int(args["line"]), str(args["equipment"]), tag=t,
        smooth_transition=bool(args.get("smooth_transition", True)),
        efficiency_threshold=float(args.get("efficiency_threshold", 0.50)),
        ramp_factories=args.get("ramp_factories"), dry_run=bool(args.get("dry_run", False)),
        **kw,
    )


@register_action("rebalance_production")
def _act_rebalance_production(g, args, t):
    import macros as _mc
    return _mc.rebalance_production(
        g, tag=t, dry_run=bool(args.get("dry_run", False)),
        min_factories_per_line=int(args.get("min_factories_per_line", 1)),
        smooth_transition=bool(args.get("smooth_transition", True)),
    )


@register_action("create_production_line")
def _act_create_production_line(g, args, t):
    kw_cpl = {}
    if "move_to_front" in args:
        kw_cpl["move_to_front"] = bool(args.get("move_to_front", False))
    if args.get("variant_name"):
        kw_cpl["variant_name"] = str(args["variant_name"])
    if args.get("variant_handle") is not None:
        kw_cpl["variant_handle"] = args["variant_handle"]
    dry = bool(args.get("dry_run", False))
    if kw_cpl:
        try:
            return g.create_production_line(str(args["equipment"]), tag=t, dry_run=dry, **kw_cpl)
        except TypeError:
            pass
    return g.create_production_line(str(args["equipment"]), tag=t, dry_run=dry)


@register_action("design_equipment_preset")
def _act_design_equipment_preset(g, args, t):
    return g.design_equipment_preset(
        preset=str(args["preset"]), name=args.get("name"),
        auto_produce=bool(args.get("auto_produce", False)),
        mark_old_obsolete=bool(args.get("mark_old_obsolete", False)),
        dry_run=bool(args.get("dry_run", False)), tag=t,
    )


@register_action("design_equipment")
def _act_design_equipment(g, args, t):
    return g.design_equipment(
        chassis=str(args["chassis"]), name=str(args["name"]), modules=dict(args["modules"]),
        upgrades=args.get("upgrades"),
        mark_old_obsolete=bool(args.get("mark_old_obsolete", False)),
        auto_produce=bool(args.get("auto_produce", False)),
        dry_run=bool(args.get("dry_run", False)), tag=t,
    )


@register_action("set_variant_obsolete")
def _act_set_variant_obsolete(g, args, t):
    return g.set_variant_obsolete(
        variant=args["variant"], obsolete=bool(args.get("obsolete", True)),
        tag=t, dry_run=bool(args.get("dry_run", False)),
    )


@register_action("rename_equipment_variant")
def _act_rename_equipment_variant(g, args, t):
    return g.rename_equipment_variant(
        variant=args["variant"], new_name=str(args["new_name"]),
        tag=t, dry_run=bool(args.get("dry_run", False)),
    )


@register_action("upgrade_template_preset")
def _act_upgrade_template_preset(g, args, t):
    import macros as _mc
    return _mc.upgrade_template_preset(
        g, preset=args.get("preset", "inf_9_3"), template=args.get("template"), tag=t,
        auto_rebalance=bool(args.get("auto_rebalance", True)),
        dry_run=bool(args.get("dry_run", False)),
    )


@register_action("duplicate_template")
def _act_duplicate_template(g, args, t):
    return g.duplicate_division_template(
        str(args["source"]), tag=t, new_name=args.get("new_name"),
        dry_run=bool(args.get("dry_run", False)),
    )


@register_action("edit_template")
def _act_edit_template(g, args, t):
    import templedit as _te
    name = str(args["template"])
    templates = g.division_templates(t) or []
    pick = next((x for x in templates if str(x.get("index")) == name or x.get("name") == name), None)
    if not pick:
        return {"ok": False, "error": "no such template: %s" % name, "have": [x.get("name") for x in templates]}
    ptr = int(pick["ptr"], 16)
    dry = bool(args.get("dry_run", False))
    kw = {"tag": t}
    if args.get("regimental_support") is not None:
        kw["regimental_counts"] = args.get("regimental_support")
    try:
        return _te.edit_template(g, ptr, args.get("line"), dry, args.get("support"), **kw)
    except TypeError:
        return _te.edit_template(g, ptr, args.get("line"), dry, args.get("support"))


@register_action("housekeep")
def _act_housekeep(g, args, t):
    kw_hk = {}
    if args.get("budget_s") is not None:
        kw_hk["budget_s"] = max(5.0, min(120.0, float(args["budget_s"])))
    if kw_hk:
        try:
            return g.housekeep(t, args.get("target_construction"), args.get("technologies") or [], **kw_hk)
        except TypeError:
            pass
    return g.housekeep(t, args.get("target_construction"), args.get("technologies") or [])


@register_action("trade")
def _act_trade(g, args, t):
    return g.create_trade(
        partner=str(args["partner"]).upper(), resource=str(args["resource"]).lower(),
        amount=args.get("amount"), factories=args.get("factories"),
        tag=t, dry_run=bool(args.get("dry_run", False)),
    )


@register_action("train_divisions")
def _act_train_divisions(g, args, t):
    if args.get("series") is not None:
        try:
            return g.train_divisions(
                template_name=args.get("template"), lines=int(args.get("lines", 2)),
                state_id=args.get("state"), tag=t, series=int(args["series"]),
            )
        except TypeError:
            pass
    return g.train_divisions(
        template_name=args.get("template"), lines=int(args.get("lines", 2)),
        state_id=args.get("state"), tag=t,
    )


@register_action("cancel_training")
def _act_cancel_training(g, args, t):
    return g.cancel_training(
        lines=args.get("lines"), conveyor=args.get("conveyor"), template=args.get("template"),
        cancel_all=bool(args.get("cancel_all", False)), tag=t, dry_run=bool(args.get("dry_run", False)),
    )


@register_action("deploy_ready")
def _act_deploy_ready(g, args, t):
    min_p = 0.995 if args.get("min_progress") is None else float(args.get("min_progress"))
    return g.deploy_ready_conveyors(t, min_p)
