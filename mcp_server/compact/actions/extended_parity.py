# -*- coding: utf-8 -*-
"""Compact Plan DSL 已有高价值写动作差集补齐（12 项，零复制业务逻辑，直连 Game / L1）。"""
from __future__ import annotations

from contextlib import nullcontext

from game_model._abi_offsets import is_live_cpp_ptr

from . import parse_ptr_list, register_action, resolve_og_ptr


@register_action("set_continuous_focus")
def _act_set_continuous_focus(g, args, t):
    return g.set_continuous_focus(str(args["key"]), t)


@register_action("drop_continuous_focus")
def _act_drop_continuous_focus(g, args, t):
    return g.drop_continuous_focus(t)


@register_action("remove_idea")
def _act_remove_idea(g, args, t):
    return g.remove_idea(str(args["key"]), t)


@register_action("remove_production_line")
def _act_remove_production_line(g, args, t):
    return g.remove_production_line(int(args["line"]), t)


@register_action("set_production_line_equipment")
def _act_set_production_line_equipment(g, args, t):
    kw = {}
    if args.get("variant_name") is not None:
        kw["variant_name"] = str(args["variant_name"])
    if args.get("variant_handle") is not None:
        kw["variant_handle"] = args["variant_handle"]
    return g.set_production_line_equipment(
        int(args["line"]),
        str(args["equipment"]),
        t,
        bool(args.get("dry_run", False)),
        **kw,
    )


@register_action("promote_general")
def _act_promote_general(g, args, t):
    return g.promote_general(str(args["character"]), t)


@register_action("recruit_unit_leader")
def _act_recruit_unit_leader(g, args, t):
    raw_type = args.get("type", 0)
    return g.recruit_unit_leader(raw_type, t, dry_run=bool(args.get("dry_run", False)))


@register_action("move_divisions")
def _act_move_divisions(g, args, t):
    og_ptr = None
    if args.get("orders_group") is not None:
        og_ptr, err = resolve_og_ptr(g, args["orders_group"], t)
        if err:
            return err
    return g.move_divisions(
        args.get("divisions"),
        int(args["province"]),
        og_ptr,
        t,
        str(args.get("mode", "move")),
        float(args.get("wait", 12.0)),
        int(args.get("limit", 60)),
        bool(args.get("force", False)),
        spread=bool(args.get("spread", False)),
        max_per_province=args.get("max_per_province"),
    )


@register_action("assign_divisions")
def _act_assign_divisions(g, args, t):
    og_ptr, err = resolve_og_ptr(g, args["orders_group"], t)
    if err:
        return err
    divs = parse_ptr_list(args.get("divisions"))
    return g.assign_divisions_to_front(
        og_ptr,
        args.get("enemy_tag"),
        str(args.get("mode", "proportional")),
        divs,
    )


@register_action("execute_plan")
def _act_execute_plan(g, args, t):
    og_ptr, err = resolve_og_ptr(g, args["orders_group"], t)
    if err:
        return err
    oid = int(args.get("order_id", 0) or 0)
    if args.get("executing") is not None:
        return g.execute_plan(og_ptr, oid, executing=bool(args["executing"]))
    if args.get("flag") is not None:
        return g.execute_plan(og_ptr, oid, flag=int(args["flag"]))
    return g.execute_plan(og_ptr, oid, flag=1)


def _resolve_fleet_handle_for_remove(g, fleet_raw, tag):
    """将舰队指针/句柄/编号解析为打包 64 位句柄，供 navalops_win.remove_regions 使用。"""
    import navalops_win as _nw

    if hasattr(_nw, "resolve_fleet_handle"):
        return _nw.resolve_fleet_handle(g, fleet_raw, tag=tag)
    if isinstance(fleet_raw, (list, tuple)) and len(fleet_raw) == 2:
        return (int(fleet_raw[0]) & 0xFFFFFFFF) | ((int(fleet_raw[1]) & 0xFFFFFFFF) << 32)
    raw_s = str(fleet_raw).strip()
    val = int(raw_s, 16) if raw_s.lower().startswith("0x") else int(raw_s)
    proc = getattr(g, "p", None)
    if is_live_cpp_ptr(proc, val):
        import offsets as _O
        # CFleet 句柄位于 +0x08（NAVAL_FLEET_HANDLE_OFF），仅活体指针才解引用，打包句柄原样返回
        h_off = int(getattr(_O, "NAVAL_FLEET_HANDLE_OFF", 0x08))
        return int(proc.u64(val + h_off))
    return val & 0xFFFFFFFFFFFFFFFF


@register_action("naval_remove_regions")
def _act_naval_remove_regions(g, args, t):
    import navalops_win as _nw

    fleet_raw = args["fleet_ptr"]
    regions = [int(r) for r in args["regions"]]
    clear_empty = bool(args.get("clear_mission_when_empty", True))
    dry_run = bool(args.get("dry_run", False))
    fh = _resolve_fleet_handle_for_remove(g, fleet_raw, t)
    if dry_run:
        invalid = [r for r in regions if hasattr(_nw, "region_is_valid") and not _nw.region_is_valid(g, r)]
        return {
            "ok": not invalid,
            "dry_run": True,
            "fleet_handle": hex(fh),
            "regions": regions,
            "invalid_regions": invalid,
            "clear_mission_when_empty": clear_empty,
        }
    return _nw.remove_regions(g, fh, regions, tag=t, clear_mission_when_empty=clear_empty)


def _parse_wing_handle(raw):
    """将联队句柄（[type, id] / 0x 十六进制 / 十进制整数）规范为 64 位打包句柄。"""
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        return (int(raw[0]) & 0xFFFFFFFF) | ((int(raw[1]) & 0xFFFFFFFF) << 32)
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return 0
        return int(s, 16) if s.lower().startswith("0x") else int(s)
    return int(raw)


@register_action("attach_air_wings")
def _act_attach_air_wings(g, args, t):
    import airops_win as _aw
    import cmdwin as _cw

    refresh = bool(args.get("refresh", False))
    wings = _aw.country_wings(g, t, refresh=refresh) if hasattr(_aw, "country_wings") else []
    og_raw = args.get("orders_group")
    ctx = g if hasattr(g, "__enter__") else nullcontext()
    if og_raw is not None:
        og_ptr, err = resolve_og_ptr(g, og_raw, t)
        if err:
            return err
        hd = g.handle_of(og_ptr) if hasattr(g, "handle_of") else None
        if not hd:
            return {"ok": False, "error": f"无法解析集团军 {og_raw!r} 句柄"}
        army_h = (int(hd["type"]) & 0xFFFFFFFF) | ((int(hd["id"]) & 0xFFFFFFFF) << 32)
        target_wings = args.get("wings") or [w.get("handle") for w in wings if w.get("handle")]
        handles = [h for h in (_parse_wing_handle(x) for x in target_wings if x) if h]
        if not handles:
            return {"ok": False, "error": "无可挂载的空军联队句柄"}
        with ctx:
            cmd = _aw.make_attach(g, handles, army_h)
            res = _cw.post_drained(g, cmd)
        return {"ok": bool(res.get("posted")), "attached_wings": len(handles), "orders_group": hex(og_ptr), **res}
    armies = g.armies(t) if hasattr(g, "armies") else []
    if not armies or not wings:
        return {"ok": False, "error": f"缺少可挂载对象: armies={len(armies)}, wings={len(wings)}"}
    army_ptr = int(armies[0]["ptr"], 16) if isinstance(armies[0]["ptr"], str) else int(armies[0]["ptr"])
    hd = g.handle_of(army_ptr)
    army_h = (int(hd["type"]) & 0xFFFFFFFF) | ((int(hd["id"]) & 0xFFFFFFFF) << 32)
    handles = [h for h in (_parse_wing_handle(w["handle"]) for w in wings if w.get("handle")) if h]
    if not handles:
        return {"ok": False, "error": "无可挂载的空军联队句柄"}
    with ctx:
        cmd = _aw.make_attach(g, handles, army_h)
        res = _cw.post_drained(g, cmd)
    return {"ok": bool(res.get("posted")), "attached_wings": len(handles), "army": armies[0].get("name"), **res}
