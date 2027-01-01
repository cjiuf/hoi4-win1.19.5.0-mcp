# -*- coding: utf-8 -*-
"""战区态势全量汇总入口（inspect_front_topology）与战时紧凑简报渲染。"""
from __future__ import annotations

import time

from session_state import make_facade_hook as _mk_facade_hook
ft_hook = _mk_facade_hook(("front_topology", "calling.front_topology"))
from front_topology_sub.air_theatres import summarize_air_theatres
from front_topology_sub.static_data import (
    BRIEF_FRONT_MAX_TOKENS,
    _estimate_tokens,
    record_control_snapshot,
)
from front_topology_sub.supply import (
    _fast_our_supply_load,
    diagnose_supply_bottlenecks,
)
from front_topology_sub.tactical_scan import (
    find_encirclement_opportunities,
    find_undefended_ports,
)
from front_topology_sub.theatres import (
    _capital_homeland_anchors,
    _read_faction_allies,
    _read_major_tags,
    build_theatres,
)


def _empty_topology_result(me, enemies, t0):
    """构造和平期或筛选后无交战敌国时的标准空态势返回。"""
    return {
        "ok": True,
        "tag": me,
        "at_war": bool(enemies),
        "enemies": enemies,
        "theatres": [],
        "supply_bottlenecks": [],
        "air_theatre_summary": {
            "front_regions": [],
            "idle_rear_wings": {
                "count": 0,
                "total_planes": 0,
                "by_state": [],
                "suggested_target_state": None,
                "suggested_target_state_name": None,
            },
        },
        "opportunities": {"encirclement_cuts": [], "undefended_ports": []},
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _read_map_theatre_and_combats(g, me, target_enemies, timings):
    """在读作用域内一次性加载地图拓扑、控制图、Theatre 与活跃战斗列表。"""
    import combat
    import doctrine
    import mapdata

    _t = time.perf_counter()
    ctrl_map = mapdata.province_controller_map(g) or {}
    adj = mapdata.build_adjacency()
    _, ptype = mapdata.load_definitions()
    terrain = mapdata.load_terrain()
    rivers = mapdata.build_rivers()
    st2p, p2st = mapdata.load_state_provinces()
    timings["map_ctrl"] = round((time.perf_counter() - _t) * 1000.0, 2)

    _t = time.perf_counter()
    th_obj = doctrine.Theatre(
        g,
        target_enemies,
        controllers=ctrl_map,
        adj=adj,
        ptype=ptype,
        terrain=terrain,
        rivers=rivers,
        st2p=st2p,
    )
    timings["theatre_read"] = round((time.perf_counter() - _t) * 1000.0, 2)

    _t = time.perf_counter()
    try:
        combats_list = combat.combats(g, only_mine=True, me=me) or []
    except Exception:
        combats_list = []
    timings["combats"] = round((time.perf_counter() - _t) * 1000.0, 2)

    return ctrl_map, adj, ptype, st2p, p2st, th_obj, combats_list


def _collect_opportunities(
    th_obj,
    theatres_raw,
    target_enemies,
    ctrl_map,
    p2st,
    port_anchors,
    major_enemies,
    include_cuts,
    include_ports,
    cut_time_budget_ms,
    timings,
):
    """执行包围切口与空防沿海港口两项战机雷达扫描并记录分项耗时。"""
    cuts_fn = ft_hook("find_encirclement_opportunities", find_encirclement_opportunities)
    ports_fn = ft_hook("find_undefended_ports", find_undefended_ports)

    _t = time.perf_counter()
    cuts = (
        cuts_fn(
            th_obj,
            theatres_raw,
            p2st,
            min_trapped=2,
            max_results=3,
            time_budget_ms=cut_time_budget_ms,
        )
        if include_cuts
        else []
    )
    timings["cuts"] = round((time.perf_counter() - _t) * 1000.0, 2)

    _t = time.perf_counter()
    ports = (
        ports_fn(
            target_enemies,
            ctrl_map,
            th_obj.enemy_divs,
            port_anchors,
            major_enemies=major_enemies,
            limit=3,
        )
        if include_ports
        else []
    )
    timings["ports"] = round((time.perf_counter() - _t) * 1000.0, 2)
    return cuts, ports


def _analyze_theatres_supply_and_air(
    g, me, enemies, target_enemies, enemy_tag, max_theatres, ctrl_map, adj, ptype, st2p, p2st, th_obj, combats_list, ring, timings
):
    """执行战区切分、补给瓶颈诊断、海岸锚点计算与空军战区摘要，记录分项耗时。"""
    _t = time.perf_counter()
    ally_tags = ft_hook("_read_faction_allies", _read_faction_allies)(g, me, enemies=enemies)
    major_tags = ft_hook("_read_major_tags", _read_major_tags)(g)
    major_enemies = {e for e in target_enemies if e in major_tags}
    theatres_raw = ft_hook("build_theatres", build_theatres)(
        me, target_enemies, ctrl_map, adj, ptype, p2st,
        th_obj.my_divs, th_obj.enemy_divs, combats_list, ring,
        ally_tags=ally_tags, enemy_filter=enemy_tag, max_theatres=max_theatres,
    )
    timings["build_theatres"] = round((time.perf_counter() - _t) * 1000.0, 2)

    _t = time.perf_counter()
    my_ptrs_flat = [d for lst in th_obj.my_divs.values() for d in lst]
    our_load = ft_hook("_fast_our_supply_load", _fast_our_supply_load)(g, me, my_div_ptrs=my_ptrs_flat)
    bottlenecks = ft_hook("diagnose_supply_bottlenecks", diagnose_supply_bottlenecks)(
        g, me, ctrl_map, p2st, adj, load_by_prov=our_load, limit=5
    )
    timings["supply"] = round((time.perf_counter() - _t) * 1000.0, 2)

    # 预计算无陆地前线时的本土海岸锚点（同时供空军隔海摘要与空防港口测距复用）
    all_our_front = set()
    for rt in theatres_raw:
        all_our_front |= rt.get("_our_front_provs") or set()
    homeland_anchors = (
        ft_hook("_capital_homeland_anchors", _capital_homeland_anchors)(g, me, ctrl_map, adj, ptype, st2p)
        if not all_our_front
        else set()
    )

    _t = time.perf_counter()
    air_summary = ft_hook("summarize_air_theatres", summarize_air_theatres)(
        g, me, theatres_raw, p2st=p2st, ctrl_map=ctrl_map,
        enemies=target_enemies, major_enemies=major_enemies, homeland_anchors=homeland_anchors,
    )
    timings["air"] = round((time.perf_counter() - _t) * 1000.0, 2)
    return theatres_raw, bottlenecks, air_summary, major_enemies, all_our_front, homeland_anchors


def inspect_front_topology(
    g,
    *,
    tag=None,
    enemy_tag=None,
    include_cuts=True,
    include_ports=True,
    max_theatres=6,
    cut_time_budget_ms=120,
):
    """纯只读全量战区态势详查（供 `hoi4_inspect(topic="front_topology")` 调用）。"""
    from read_scope import enter_read_scope
    import combat

    t0 = time.perf_counter()
    timings = {}

    with enter_read_scope(g):
        me = str(tag or g.player_tag()).upper()
        enemies = [str(e).upper() for e in (combat.enemy_tags(g, me) or ()) if e]
        target_enemies = [e for e in enemies if e == str(enemy_tag).upper()] if enemy_tag else list(enemies)
        d_raw = combat._current_date_raw(g)
        pid = getattr(getattr(g, "p", None), "pid", None)

        if not target_enemies:
            return _empty_topology_result(me, enemies, t0)

        ctrl_map, adj, ptype, st2p, p2st, th_obj, combats_list = _read_map_theatre_and_combats(
            g, me, target_enemies, timings
        )
        ring = ft_hook("record_control_snapshot", record_control_snapshot)(
            pid, me, d_raw, ctrl_map, target_enemies
        )
        theatres_raw, bottlenecks, air_summary, major_enemies, all_our_front, homeland_anchors = (
            _analyze_theatres_supply_and_air(
                g, me, enemies, target_enemies, enemy_tag, max_theatres,
                ctrl_map, adj, ptype, st2p, p2st, th_obj, combats_list, ring, timings,
            )
        )
        port_anchors = all_our_front or homeland_anchors or set(th_obj.my_divs.keys())
        cuts, ports = _collect_opportunities(
            th_obj, theatres_raw, target_enemies, ctrl_map, p2st, port_anchors,
            major_enemies, include_cuts, include_ports, cut_time_budget_ms, timings,
        )
        # 剥离内部临时集合键，保持 JSON 输出整洁
        clean_theatres = [{k: v for k, v in rt.items() if not k.startswith("_")} for rt in theatres_raw]
        return {
            "ok": True,
            "tag": me,
            "at_war": True,
            "enemies": target_enemies,
            "theatres": clean_theatres,
            "supply_bottlenecks": bottlenecks,
            "air_theatre_summary": air_summary,
            "opportunities": {"encirclement_cuts": cuts, "undefended_ports": ports},
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "timings_ms": timings,
        }


def build_brief_front_summary(g, *, tag=None, enemies=None):
    """为 `hoi4_turn_brief` 构造战时紧凑战区摘要（和平期返回 None，0 成本 0 token）。"""
    if enemies is not None and not enemies:
        return None
    topo = ft_hook("inspect_front_topology", inspect_front_topology)(
        g,
        tag=tag,
        include_cuts=True,
        include_ports=False,
        max_theatres=8,
        cut_time_budget_ms=80,
    )
    if not topo.get("at_war"):
        return None

    top_cut = None
    for c in (topo.get("opportunities") or {}).get("encirclement_cuts") or ():
        if int(c.get("traps_enemy_divs") or 0) >= 3:
            top_cut = c
            break

    top_bot = (topo.get("supply_bottlenecks") or [None])[0]
    idle_air = (topo.get("air_theatre_summary") or {}).get("idle_rear_wings") or {}
    if int(idle_air.get("count") or 0) <= 0:
        idle_air = None

    return {
        "theatres": topo.get("theatres") or [],
        "top_supply_bottleneck": top_bot,
        "idle_rear_wings": idle_air,
        "top_encirclement_cut": top_cut,
    }


def _format_theatre_line(th):
    """将单个战区摘要渲染为单行紧凑 Markdown 文本。"""
    hint = "/".join((th.get("region_hint") or [])[:1])
    hint_s = ("(%s)" % hint) if hint else ""
    ratio = th.get("force_ratio")
    ratio_s = ("%.2fx" % ratio) if isinstance(ratio, (int, float)) else "-"
    bb = th.get("bubbles") or {}
    bb_s = "G%d/Y%d/R%d" % (bb.get("green", 0), bb.get("yellow", 0), bb.get("red", 0))
    if bb.get("init"):
        bb_s += "/I%d" % bb["init"]
    p7 = th.get("progress_7d") or {}
    net = int(p7.get("net") or 0)
    p7_s = "7d:%+d" % net if p7.get("window_days") else "7d:init"
    line = "- %s%s: %d省 我%dv敌%d(%s) 泡%s %s" % (
        th.get("theatre_id"),
        hint_s,
        int(th.get("front_provinces") or 0),
        int(th.get("our_divs") or 0),
        int(th.get("enemy_divs_visible") or 0),
        ratio_s,
        bb_s,
        p7_s,
    )
    if th.get("red_alerts"):
        r0 = th["red_alerts"][0]
        if r0.get("stop_attack_hint"):
            line += " [红泡停攻:省%s]" % r0.get("province")
    if th.get("pocket_stalled"):
        p_ids = ",".join(str(x) for x in (th.get("pocket_provinces") or [])[:4])
        line += " [孤立口袋待清剿:省%s]" % p_ids
    return line


def _format_bot_line(top_bot):
    """格式化单条最严重补给瓶颈摘要行。"""
    return "- 补给瓶颈: 州%s(%s) 断补%d师(%dd,%s,铁Lv%s)" % (
        top_bot.get("state_id"),
        top_bot.get("state_name") or "?",
        int(top_bot.get("oos_divs") or 0),
        int(top_bot.get("max_oos_days") or 0),
        top_bot.get("cause") or "?",
        top_bot.get("rail_min_level"),
    )


def _format_cut_line(top_cut):
    """格式化单条高价值包围切口摘要行。"""
    tiles_s = ",".join(str(x) for x in (top_cut.get("tiles") or [])[:3])
    return "- 包围切口: %s 省[%s] 围%d师(守%d,%s)" % (
        top_cut.get("enemy") or "?",
        tiles_s,
        int(top_cut.get("traps_enemy_divs") or 0),
        int(top_cut.get("defenders_on_cut") or 0),
        top_cut.get("worst_terrain") or "?",
    )


def _build_brief_extra_lines(top_bot, idle_air, top_cut):
    """构造补给瓶颈、后方闲置空军与高价值包围切口的附加简报行。"""
    extra_lines = []
    if isinstance(top_bot, dict):
        extra_lines.append(_format_bot_line(top_bot))
    if isinstance(idle_air, dict) and int(idle_air.get("count") or 0) > 0:
        tgt_st = idle_air.get("suggested_target_state")
        tgt_s = ("->州%s" % tgt_st) if tgt_st is not None else ""
        extra_lines.append(
            "- 闲置空军: 后方%d队(%d架)%s"
            % (int(idle_air["count"]), int(idle_air.get("total_planes") or 0), tgt_s)
        )
    if isinstance(top_cut, dict) and int(top_cut.get("traps_enemy_divs") or 0) >= 3:
        extra_lines.append(_format_cut_line(top_cut))
    return extra_lines


def _format_omitted_theatres_line(omitted_theatres):
    """将超出预算的溢出战区压缩为单行汇总，避免静默遗漏。"""
    parts_om = [
        "%s(%d省,我%dv敌%d)"
        % (
            omt.get("theatre_id"),
            int(omt.get("front_provinces") or 0),
            int(omt.get("our_divs") or 0),
            int(omt.get("enemy_divs_visible") or 0),
        )
        for omt in omitted_theatres[:5]
    ]
    return "- 其余战区(+%d): %s" % (len(omitted_theatres), ", ".join(parts_om))


def format_brief_section(front_summary, *, max_tokens=BRIEF_FRONT_MAX_TOKENS):
    """将战时 `front_summary` 渲染为紧凑 Markdown 行列表，硬控 <= 150 tokens。"""
    if not isinstance(front_summary, dict):
        return []
    theatres = front_summary.get("theatres") or []
    top_bot = front_summary.get("top_supply_bottleneck")
    idle_air = front_summary.get("idle_rear_wings")
    top_cut = front_summary.get("top_encirclement_cut")
    if not theatres and not top_bot and not idle_air and not top_cut:
        return []

    est_fn = ft_hook("_estimate_tokens", _estimate_tokens)
    header = "## 战区态势 (Front)"
    footer = "- 详查: `hoi4_inspect(topic='front_topology')`"

    # 逐战区 1 行（最多生成 8 条；超预算的战区自动并入紧凑溢出汇总行）
    th_entries = [(th, _format_theatre_line(th)) for th in theatres[:8]]
    extra_lines = _build_brief_extra_lines(top_bot, idle_air, top_cut)

    out = [header]
    cur_cost = est_fn(header + "\n" + footer)
    omitted_theatres = list(theatres[8:])
    for idx_th, (_th_obj, ln) in enumerate(th_entries):
        add_cost = est_fn("\n" + ln)
        # 若后续还有战区，需为末尾溢出汇总行预留少量预算（约 16 tokens）
        has_more = (idx_th + 1 < len(th_entries)) or bool(omitted_theatres)
        reserve = 16 if has_more else 0
        if cur_cost + add_cost + reserve <= max_tokens:
            out.append(ln)
            cur_cost += add_cost
        else:
            omitted_theatres = [x[0] for x in th_entries[idx_th:]] + omitted_theatres
            break

    if omitted_theatres:
        om_line = _format_omitted_theatres_line(omitted_theatres)
        om_cost = est_fn("\n" + om_line)
        if cur_cost + om_cost <= max_tokens:
            out.append(om_line)
            cur_cost += om_cost

    for ln in extra_lines:
        add_cost = est_fn("\n" + ln)
        if cur_cost + add_cost <= max_tokens:
            out.append(ln)
            cur_cost += add_cost
    out.append(footer)

    # 最终二次校验：如极端情况下超标，按末尾优先裁剪直至严格满足预算
    while len(out) > 2 and est_fn("\n".join(out)) > max_tokens:
        out.pop(-2)
    return out
