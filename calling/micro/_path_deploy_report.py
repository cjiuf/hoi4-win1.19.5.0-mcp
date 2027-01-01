# -*- coding: utf-8 -*-
"""边境部署前置风控（外交/多线保底/分流）与后置诊断报告及告警组装。"""
from __future__ import annotations

import sys
from collections import Counter

from ._path_graph import _border_provinces, _path_hook


def _query_diplomatic_context(g, me_tag, target_tag):
    """识别我方盟友/附庸、已交战敌国及宣战 target_tag 可能拉入的潜在参战国。"""
    ally_ignore = set()
    active_enemies = set()
    co_belligerents = set()
    try:
        import diplomacy as _dip
        my_rel = _dip.country_relations(g, me_tag)
        if my_rel.get("faction"):
            ally_ignore.update(my_rel["faction"].get("members") or [])
        ally_ignore.update(my_rel.get("subjects") or [])
        if my_rel.get("overlord"):
            ally_ignore.add(my_rel["overlord"])
        active_enemies.update(my_rel.get("at_war_with") or [])
        fc = _dip.war_escalation_forecast(g, target_tag, me_tag=me_tag)
        co_belligerents.update(fc.get("co_belligerents") or [])
    except Exception:
        try:
            import combat as _cb
            active_enemies.update(_cb.enemy_tags(g, me_tag))
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('micro._path_deploy_report._query_diplomatic_context', _diag_e)
    return ally_ignore, active_enemies, co_belligerents


def _apply_directive_keeps(g, target_tag, other_keep):
    """读取其他战区指令（directives），将对应边境省保底驻军写入 other_keep。"""
    from .state_io import _load_front_state
    border_fn = _path_hook("_border_provinces", _border_provinces)
    try:
        fstate = _load_front_state()
        for otag, odir in (fstate.get("directives") or {}).items():
            otag_u = str(otag).upper()
            if otag_u == target_tag:
                continue
            odir = odir or {}
            stance = str(odir.get("stance") or "").lower()
            mg = 99 if stance in ("balanced_attack", "blitzkrieg") else max(1, int(odir.get("min_garrison") or 1))
            for bp in border_fn(g, otag_u):
                other_keep[bp] = max(other_keep.get(bp, 0), mg)
    except Exception:
        other_keep.clear()


def _build_other_front_keeps(
    g, target_tag, active_enemies, other_borders, protected_tags, min_other_garrison,
):
    """综合其他战区指令、正在交战的敌国前线与显式保护邻国，生成各省最低留守师数表。"""
    other_keep = {}
    _apply_directive_keeps(g, target_tag, other_keep)
    for etag in active_enemies:
        if etag == target_tag:
            continue
        for bp in other_borders.get(etag, ()):
            other_keep[bp] = max(other_keep.get(bp, 0), 1)
    if protected_tags:
        mg_p = max(1, int(min_other_garrison or 1))
        for ptag in protected_tags:
            for bp in other_borders.get(ptag, ()):
                other_keep[bp] = max(other_keep.get(bp, 0), mg_p)
    elif int(min_other_garrison or 0) > 0:
        mg_all = int(min_other_garrison)
        for bprovs in other_borders.values():
            for bp in bprovs:
                other_keep[bp] = max(other_keep.get(bp, 0), mg_all)
    return other_keep


def _partition_deployable_divisions(divs, all_before_provs, border_set, other_keep):
    """将待调度师分为：已在目标边境（保留）、受保护其他战线（留守）、可调动三类。"""
    cov = Counter()
    kept = Counter()
    movable = []
    rows = []
    for d in divs:
        prov = all_before_provs.get(d)
        if prov is None:
            continue
        if prov in border_set and cov[prov] < 4:
            cov[prov] += 1
            rows.append({
                "division": hex(d), "from": prov, "to": prov,
                "ok": True, "note": "already on the border",
            })
            continue
        if prov in other_keep and kept[prov] < other_keep[prov]:
            kept[prov] += 1
            continue
        movable.append((d, prov))
    return cov, movable, rows


def _compute_other_fronts_risk(
    other_borders, all_before_provs, after_provs, active_enemies, co_belligerents,
):
    """统计其他非盟友邻国边境在部署前后的驻军变化并按风险优先级排序。"""
    risk_rows = []
    for otag, bset in other_borders.items():
        before_n = sum(1 for pv in all_before_provs.values() if pv in bset)
        after_n = sum(1 for pv in after_provs.values() if pv in bset)
        risk_rows.append({
            "tag": otag,
            "border_provinces": len(bset),
            "divisions_before": before_n,
            "divisions_on_border": after_n,
            "divisions_pulled_away": max(0, before_n - after_n),
            "is_at_war": otag in active_enemies,
            "is_co_belligerent": otag in co_belligerents,
        })
    risk_rows.sort(
        key=lambda r: (
            not r["is_co_belligerent"],
            not r["is_at_war"],
            -r["divisions_pulled_away"],
            -r["border_provinces"],
            r["tag"],
        )
    )
    return risk_rows


def _summarize_held_reserves(held_provs, held_back, other_borders, border_set, target_tag):
    """汇总未移动/因补给或预算上限留驻原地的师所在省及面向邻国分布。"""
    by_border_country = Counter()
    for pv, cnt in held_provs.items():
        matched = [ot for ot, bs in other_borders.items() if pv in bs]
        if matched:
            for ot in matched:
                by_border_country[ot] += cnt
        elif pv in border_set:
            by_border_country[target_tag] += cnt
        else:
            by_border_country["interior"] += cnt
    return {
        "total_not_moved": int(sum(held_provs.values())),
        "held_by_supply_cap": held_back,
        "by_border_country": dict(by_border_country),
        "top_provinces": [
            {"province": int(pv), "divisions": int(cnt)}
            for pv, cnt in held_provs.most_common(12)
        ],
    }


def _scan_border_supply_stress(g, tag, border):
    """只读扫描目标边境省现有部队的断补与低补给（<50%）师数。"""
    oos_on_border = 0
    low_supply_on_border = 0
    try:
        import staff_supply as _ss_chk
        ld_chk = _ss_chk.load(g, tag) or {}
        for bp in border:
            lr = ld_chk.get(bp)
            if not lr:
                continue
            if (lr.get("oos_days") or 0) > 0:
                oos_on_border += int(lr.get("n") or 0)
            elif lr.get("pct") is not None and float(lr["pct"]) < 0.50:
                low_supply_on_border += int(lr.get("n") or 0)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('micro._path_deploy_report._scan_border_supply_stress', _diag_e)
    return oos_on_border, low_supply_on_border


def _count_moved_armies(g, rows, carmy_og):
    """统计本次成功派出的师分别隶属于哪些集团军指针。"""
    moved_og_cnt = Counter()
    for r in rows:
        if not r.get("ok") or not r.get("division"):
            continue
        try:
            dptr = int(r["division"], 16)
            ogp = int(g.p.u64(dptr + carmy_og) or 0)
            if ogp:
                moved_og_cnt[ogp] += 1
        except Exception:
            continue
    return moved_og_cnt


def _detect_active_order_conflicts(g, rows):
    """检测被逐师搬运的师是否仍隶属挂有前线订单的集团军（避免被引擎拉回原前线）。"""
    if sys.platform != "win32" or getattr(g, "p", None) is None:
        return []
    conflicts = []
    try:
        import armyops_win as _aw_mm
        moved_og_cnt = _count_moved_armies(g, rows, _aw_mm.CARMY_OG)
        for ogp, cnt in moved_og_cnt.items():
            try:
                ords = _aw_mm.orders(g, ogp) or []
            except Exception:
                ords = []
            if ords:
                conflicts.append({
                    "army": hex(ogp),
                    "moved_divisions": int(cnt),
                    "order_ids": [o.get("id") for o in ords],
                })
    except Exception:
        return []
    return conflicts


def _collect_deploy_warnings(
    target_tag, border, cov, rows, max_border_divs, supply_total, held_back,
    oos_on_border, low_supply_on_border, other_fronts_at_risk, armies_with_active_orders,
):
    """汇总边境断补、补给超载、潜在参战国/他线抽空与前线订单冲突等告警列表。"""
    warnings = []
    if oos_on_border > 0 or low_supply_on_border > 0:
        warnings.append(
            "border already supply-stressed: %d divisions out of supply, %d below 50%% supply "
            "on %s border -- thin out divisions or upgrade template quality (9inf+3art) instead of stacking more"
            % (oos_on_border, low_supply_on_border, target_tag)
        )
    deployed_on_border = int(sum(cov.values()))
    effective_target_n = deployed_on_border if max_border_divs is not None else len(rows)
    if supply_total > 0 and effective_target_n > 1.5 * supply_total:
        warnings.append(
            "supply overload: %d divisions targeted at %s's %d border provinces whose total "
            "supply allotment is only %.1f (%d held in reserve at origin)"
            % (effective_target_n, target_tag, len(border), supply_total, held_back)
        )
    for fr in other_fronts_at_risk:
        if fr["is_co_belligerent"] and fr["divisions_on_border"] < max(1, fr["border_provinces"] // 2):
            warnings.append(
                "co-belligerent border exposed: %s (%d border provinces) has only %d divisions "
                "(was %d, pulled away %d) -- declaring on %s will pull %s into the war"
                % (
                    fr["tag"], fr["border_provinces"], fr["divisions_on_border"],
                    fr["divisions_before"], fr["divisions_pulled_away"], target_tag, fr["tag"],
                )
            )
        elif fr["divisions_pulled_away"] > 0 and fr["divisions_on_border"] == 0 and fr["border_provinces"] >= 3:
            warnings.append(
                "border stripped empty: pulled %d divisions away from %s (%d border provinces now at 0)"
                % (fr["divisions_pulled_away"], fr["tag"], fr["border_provinces"])
            )
    if armies_with_active_orders:
        brief = ", ".join(
            "%s(%d师, orders=%s)" % (x["army"], x["moved_divisions"], x["order_ids"])
            for x in armies_with_active_orders[:4]
        )
        warnings.append(
            "active_orders_conflict: 被搬运的师中有 %d 支集团军仍挂着现有前线订单（%s）。"
            "hoi4_deploy_to_border 仅下逐师移动命令而不修改前线订单，引擎会自动将这些师拉回原前线；"
            "如需真换防，请先用 hoi4_delete_order 撤掉旧前线订单后再用 hoi4_army_battleplans 重画。"
            % (len(armies_with_active_orders), brief)
        )
    return warnings


def _build_deploy_result(
    target_tag, border, cov, hub_list, hub_cov, fill_reserve_hubs, rows,
    exempt_count, held_back, held_in_reserve_summary, allot, supply_total,
    oos_on_border, low_supply_on_border, other_fronts_at_risk,
    armies_with_active_orders, warnings, groups,
):
    """组装 deploy_to_border 返回结果字典（区分已在边境/在途赴边境/在途赴枢纽口径）。"""
    deployed = sum(1 for r in rows if r["ok"])
    already_on_border = sum(1 for r in rows if r["ok"] and r.get("note") == "already on the border")
    dispatched_hubs = sum(1 for r in rows if r["ok"] and r.get("role") == "reserve_hub")
    dispatched_border = max(0, deployed - already_on_border - dispatched_hubs)
    if dispatched_border > 0 or dispatched_hubs > 0:
        status_note = (
            "already_on_border=%d, in_transit_to_border=%d, in_transit_to_hubs=%d -- "
            "divisions_deployed includes newly issued move orders still marching in transit; "
            "front-line headcount will not thicken until divisions physically arrive"
            % (already_on_border, dispatched_border, dispatched_hubs)
        )
    else:
        status_note = "all %d divisions are already physically on the %s border" % (already_on_border, target_tag)
    out = {
        "ok": deployed > 0,
        "target_tag": target_tag,
        "border_province_count": len(border),
        "border_provinces": border,
        "per_province": dict(cov),
        "reserve_hubs": hub_list,
        "reserve_hub_garrison": dict(hub_cov),
        "fill_reserve_hubs": bool(fill_reserve_hubs),
        "divisions_ordered": len(rows),
        "divisions_deployed": deployed,
        "divisions_already_on_border": already_on_border,
        "divisions_dispatched_to_border": dispatched_border,
        "divisions_dispatched_to_hubs": dispatched_hubs,
        "deployment_status_note": status_note,
        "divisions_refused": len(rows) - deployed,
        "exempt_protected_divisions": exempt_count,
        "held_in_reserve": held_back,
        "held_in_reserve_summary": held_in_reserve_summary,
        "supply_allotment": allot,
        "supply_capacity_total": supply_total,
        "out_of_supply_on_border": oos_on_border,
        "low_supply_on_border": low_supply_on_border,
        "other_fronts_at_risk": other_fronts_at_risk,
        "armies_with_active_orders": armies_with_active_orders,
        "warnings": warnings,
        "new_armies_created": sum(1 for grp in groups if grp.get("is_army_group")),
        "divisions": rows,
    }
    if warnings:
        out["warning"] = "; ".join(warnings)
    return out
