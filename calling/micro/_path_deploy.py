# -*- coding: utf-8 -*-
"""边境均衡部署执行模块（deploy_to_border）：预备枢纽填位、补给配额发令与主流程编排。"""
from __future__ import annotations

import math
from collections import Counter

from ._path_deploy_report import (
    _build_deploy_result,
    _build_other_front_keeps,
    _collect_deploy_warnings,
    _compute_other_fronts_risk,
    _detect_active_order_conflicts,
    _partition_deployable_divisions,
    _query_diplomatic_context,
    _scan_border_supply_stress,
    _summarize_held_reserves,
)
from ._path_graph import (
    FLAG_SETS,
    _alloc_errbuf,
    _allowed_tags,
    _border_distances,
    _border_provinces,
    _is_mobile_or_armor_division,
    _live_province_map,
    _other_neighbor_borders,
    _path_hook,
    _resolve,
)
from ._path_move import _run_move


def _load_deploy_divisions(g, target_tag, orders_group, include_unassigned, tag, me_tag):
    """整编未编组师、过滤豁免师并校验与目标国存在直接陆地边境省。"""
    if include_unassigned:
        try:
            g.housekeep_divisions(tag)
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('micro._path_deploy._load_deploy_divisions', _diag_e)
    groups = g.order_groups(tag)["groups"]
    divs = _path_hook("_resolve", _resolve)(g, None, orders_group, tag)
    import divreserve as _dr
    try:
        divs, exempt = _dr.filter_out(g, divs, tag=me_tag, include_army_roles=(orders_group is None))
    except TypeError:
        divs, exempt = _dr.filter_out(g, divs)
    if not divs:
        return None, None, None, None, {
            "ok": False, "error": "no divisions", "target_tag": target_tag,
            "exempt_paratroopers": len(exempt),
        }
    border = _path_hook("_border_provinces", _border_provinces)(g, target_tag)
    if not border:
        return None, None, None, None, {
            "ok": False, "target_tag": target_tag,
            "error": "当前与 %s 没有直接接壤的陆地边境省" % target_tag,
            "new_armies_created": sum(1 for grp in groups if grp.get("is_army_group")),
        }
    return groups, divs, exempt, border, None


def _load_reserve_hubs(g, target_tag, fill_reserve_hubs):
    """按需读取战区二线预备枢纽省列表。"""
    if not fill_reserve_hubs:
        return []
    from . import front_state as _fs_mod
    try:
        return [int(h) for h in (_fs_mod._front_state(g, target_tag).get("reserve_hubs") or ())]
    except Exception:
        return []


def _dispatch_reserve_hubs(
    g, movable, hub_list, fill_reserve_hubs, owners, allowed, errbuf, rows, after_provs,
):
    """优先用普通步兵师填满二线预备枢纽（每枢纽最多 2 师）；严禁抽调装甲/机动师蹲坑。"""
    is_mobile_fn = _path_hook("_is_mobile_or_armor_division", _is_mobile_or_armor_division)
    dists_fn = _path_hook("_border_distances", _border_distances)
    run_move_fn = _path_hook("_run_move", _run_move)
    hub_cov = Counter()
    rest = []
    for d, src in movable:
        if (not fill_reserve_hubs) or (not hub_list) or is_mobile_fn(g, d):
            rest.append((d, src))
            continue
        need_hub = [h for h in hub_list if hub_cov[h] < 2]
        if not need_hub:
            rest.append((d, src))
            continue
        dists_h = dists_fn(g, src, need_hub, owners, allowed)
        reach = [h for h in need_hub if h in dists_h]
        if not reach:
            rest.append((d, src))
            continue
        hp = min(reach, key=lambda h: (hub_cov[h], dists_h[h]))
        ok, cmd, _planned, err, _fb = run_move_fn(g, d, hp, FLAG_SETS["move"], errbuf)
        rows.append({
            "division": hex(d), "from": src, "to": hp, "role": "reserve_hub",
            "ok": ok, "command": hex(cmd) if cmd else None, "error": err,
        })
        if ok:
            hub_cov[hp] += 1
            after_provs[d] = hp
    return rest, hub_cov


def _load_border_supply_allotment(g, target_tag, tag):
    """查询目标边境各省补给承载配额，并按 floor 取整（至少 1 师）防浮点超载。"""
    allot = {}
    try:
        import staff_supply as _ss
        fb = _ss.front_budget(g, target_tag, tag)
        allot = {int(k): v for k, v in (fb.get("per_province") or {}).items()}
    except Exception:
        allot = {}
    allot_int = {
        bp: max(1, int(math.floor(float(v) + 1e-6)))
        for bp, v in allot.items()
        if v is not None and float(v) > 0
    }
    return allot, allot_int


def _dispatch_border_divisions(
    g, movable, border, cov, allot_int, max_divisions, reserve_divisions,
    owners, allowed, errbuf, rows, after_provs,
):
    """将剩余可调动师按补给上限与预算/预备队底线均衡派往最薄弱可达边境省。"""
    dists_fn = _path_hook("_border_distances", _border_distances)
    run_move_fn = _path_hook("_run_move", _run_move)
    cap_per = max(2, int(len(movable) / max(1, len(border))) + 1)
    max_border_divs = int(max_divisions) if max_divisions is not None else None
    reserve_floor = max(0, int(reserve_divisions or 0))
    held_back = 0
    held_provs = Counter()

    for idx_m, (d, src) in enumerate(movable):
        remaining_movable = len(movable) - idx_m
        cur_border_total = sum(cov.values())
        budget_hit = max_border_divs is not None and cur_border_total >= max_border_divs
        reserve_hit = reserve_floor > 0 and remaining_movable <= reserve_floor
        if budget_hit or reserve_hit:
            held_provs[src] += 1
            held_back += 1
            rows.append({
                "division": hex(d), "from": src, "to": None,
                "ok": False, "held_in_reserve": True,
                "error": "held in strategic reserve (budget=%s, reserve=%d)"
                         % (max_border_divs, reserve_floor),
            })
            continue
        dists = dists_fn(g, src, border, owners, allowed)
        cands = [
            bp for bp in border
            if bp in dists and cov[bp] < min(cap_per, allot_int.get(bp, cap_per))
        ]
        if not cands:
            held_provs[src] += 1
            if any(bp in dists for bp in border):
                held_back += 1
                rows.append({
                    "division": hex(d), "from": src, "to": None,
                    "ok": False, "held_in_reserve": True,
                    "error": "all reachable border provinces are at their supply allotment",
                })
            else:
                rows.append({
                    "division": hex(d), "from": src, "to": None,
                    "ok": False, "error": "no legal land path to any border province",
                })
            continue
        bp = min(cands, key=lambda x: (cov[x], dists[x]))
        ok, cmd, planned2, err, fb = run_move_fn(g, d, bp, FLAG_SETS["move"], errbuf)
        rows.append({
            "division": hex(d), "from": src, "to": bp,
            "ok": ok, "command": hex(cmd) if cmd else None,
            "planned_path": planned2, "error": err, "fallback": fb,
        })
        if ok:
            cov[bp] += 1
            after_provs[d] = bp
        else:
            held_provs[src] += 1
    return held_back, held_provs, max_border_divs


def _collect_before_provinces(g, divs):
    """记录本批受控师在部署前的所在省份映射。"""
    import unitorders
    out = {}
    for d in divs:
        p0 = unitorders.province_of(g, d)
        if p0 is not None:
            out[d] = p0
    return out


def deploy_to_border(
    g, target_tag, orders_group=None, include_unassigned=True, tag=None,
    protect_borders=None, min_other_garrison=0,
    max_divisions=None, reserve_divisions=0,
    fill_reserve_hubs=True,
):
    """一键整编并将陆军师按补给上限均衡部署至目标国边境线，同时保护他线与战时前线。

    自动规避其他战区指令与交战敌国防线抽空，支持 `max_divisions` / `reserve_divisions`
    硬预算控制与 `fill_reserve_hubs` 二线枢纽填位（严禁抽调装甲师蹲坑），并返回
    邻国边境风险、留驻汇总、断补与前线订单冲突告警。
    """
    target_tag = str(target_tag).upper()
    me_tag = str(tag or g.player_tag()).upper()
    groups, divs, exempt, border, err = _load_deploy_divisions(
        g, target_tag, orders_group, include_unassigned, tag, me_tag
    )
    if err is not None:
        return err

    own = g._inj is None
    if own:
        g.attach()
    try:
        import mapdata
        owners = _path_hook("_live_province_map", _live_province_map)(g)
        adj = mapdata.build_adjacency()
        _, ptype = mapdata.load_definitions()
        allowed = _path_hook("_allowed_tags", _allowed_tags)(g)
        ally_ignore, active_enemies, co_belligerents = _query_diplomatic_context(g, me_tag, target_tag)
        other_borders = _path_hook("_other_neighbor_borders", _other_neighbor_borders)(
            owners, adj, ptype, me_tag, target_tag, ignore_tags=ally_ignore
        )
        all_before_provs = _collect_before_provinces(g, divs)
        protected_tags = {str(x).upper() for x in (protect_borders or ()) if x}

        other_keep = _build_other_front_keeps(
            g, target_tag, active_enemies, other_borders, protected_tags, min_other_garrison
        )
        border_set = set(border)
        cov, movable, rows = _partition_deployable_divisions(divs, all_before_provs, border_set, other_keep)
        after_provs = dict(all_before_provs)

        errbuf = _path_hook("_alloc_errbuf", _alloc_errbuf)(g)
        hub_list = _load_reserve_hubs(g, target_tag, fill_reserve_hubs)
        movable, hub_cov = _dispatch_reserve_hubs(
            g, movable, hub_list, fill_reserve_hubs, owners, allowed, errbuf, rows, after_provs
        )
        allot, allot_int = _load_border_supply_allotment(g, target_tag, tag)
        held_back, held_provs, max_border_divs = _dispatch_border_divisions(
            g, movable, border, cov, allot_int, max_divisions, reserve_divisions,
            owners, allowed, errbuf, rows, after_provs,
        )
    finally:
        if own:
            g.detach()

    other_fronts_at_risk = _compute_other_fronts_risk(
        other_borders, all_before_provs, after_provs, active_enemies, co_belligerents
    )
    held_summary = _summarize_held_reserves(held_provs, held_back, other_borders, border_set, target_tag)
    supply_total = round(sum(float(v or 0.0) for v in allot.values()), 2)
    oos_on_border, low_supply_on_border = _scan_border_supply_stress(g, tag, border)
    armies_with_active_orders = _detect_active_order_conflicts(g, rows)
    warnings = _collect_deploy_warnings(
        target_tag, border, cov, rows, max_border_divs, supply_total, held_back,
        oos_on_border, low_supply_on_border, other_fronts_at_risk, armies_with_active_orders,
    )
    return _build_deploy_result(
        target_tag, border, cov, hub_list, hub_cov, fill_reserve_hubs, rows,
        len(exempt), held_back, held_summary, allot, supply_total,
        oos_on_border, low_supply_on_border, other_fronts_at_risk,
        armies_with_active_orders, warnings, groups,
    )
