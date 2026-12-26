# -*- coding: utf-8 -*-
"""军工与船坞生产线换代、闲置分配与超储受控再平衡子系统。"""
from __future__ import annotations
from autopilot._diag_util import warn_exc as _diag_warn


def _prod_group(equipment):
    eq = str(equipment or "").lower()
    if "infantry_equipment" in eq:
        return "inf"
    if "artillery" in eq or "support_equipment" in eq or "anti_air" in eq or "anti_tank" in eq:
        return "art"
    if any(k in eq for k in ("tank", "motorized", "mechanized", "armored_car")):
        return "armor"
    if any(k in eq for k in ("fighter", "cas", "bomber", "plane")):
        return "air"
    return "other"


def _read_stockpile_totals(g, tag):
    try:
        return (g.equipment_stockpile(tag) or {}).get("totals_by_equipment") or {}
    except Exception:
        return {}


def _run_payback_upgrades(g, mil, upg_cfg, ctx, dry_run, out):
    if upg_cfg["strategy"] != "payback" or not mil:
        return
    max_pb = float((upg_cfg.get("params") or {}).get("max_payback_days", 45.0))
    min_days = float((upg_cfg.get("params") or {}).get("min_stockpile_days", 30.0))
    stock_totals = _read_stockpile_totals(g, ctx["tag"])

    for ln in mil:
        if not ln.get("obsolete") or not ln.get("upgrade_to"):
            continue
        pb = ln.get("payback_days")
        if pb is None or float(pb) > max_pb:
            continue
        eq = str(ln.get("equipment") or "")
        out_day = float(ln.get("output_units_per_day") or 0.0)
        if min_days > 0 and out_day > 0 and float(stock_totals.get(eq) or 0.0) < out_day * min_days:
            continue
        act_str = "upgrade:#%s %s->%s" % (ln["index"], eq, ln["upgrade_to"])
        if dry_run:
            out["actions"].append({"domain": "production", "action": act_str, "ok": True, "dry_run": True})
            continue
        try:
            res = g.set_production_line_equipment(ln["index"], ln["upgrade_to"], tag=ctx["tag"])
            ok = bool(isinstance(res, dict) and res.get("ok"))
            out["actions"].append({"domain": "production", "action": act_str, "ok": ok, "detail": res.get("error") if isinstance(res, dict) and not ok else None})
        except Exception as exc:
            out["actions"].append({"domain": "production", "action": "upgrade:#%s" % ln["index"], "ok": False, "detail": repr(exc)})


def _min_floor(line, min_facs):
    eq = str(line.get("equipment") or "")
    return max(int(min_facs.get(eq, 0)), int(min_facs.get(_prod_group(eq), 0)))


def _allocate_idle_mil(g, alloc_mil, idle_mil, target, ratios, hyst, min_facs, cur_counts, ctx, dry_run, out):
    desired = dict(cur_counts)
    left = idle_mil
    for l in alloc_mil:
        if left <= 0:
            break
        fl = _min_floor(l, min_facs)
        if desired[l["index"]] < fl:
            add = min(left, fl - desired[l["index"]])
            desired[l["index"]] += add
            left -= add

    while left > 0:
        best = max(alloc_mil, key=lambda l: (float(target.get(l["index"], desired[l["index"]])) - desired[l["index"]], float(ratios.get(_prod_group(l.get("equipment")), 0.0))))
        if float(target.get(best["index"], desired[best["index"]])) - desired[best["index"]] <= -hyst:
            best = max(alloc_mil, key=lambda l: (float(ratios.get(_prod_group(l.get("equipment")), 0.0)), -desired[l["index"]]))
        desired[best["index"]] += 1
        left -= 1

    for l in alloc_mil:
        idx_l = l["index"]
        if desired[idx_l] <= cur_counts[idx_l]:
            continue
        act_str = "set_line:#%d %s %d->%d" % (idx_l, l.get("equipment"), cur_counts[idx_l], desired[idx_l])
        if dry_run:
            out["actions"].append({"domain": "production", "action": act_str, "ok": True, "dry_run": True})
            continue
        try:
            res = g.set_production_amount(idx_l, desired[idx_l], ctx["tag"])
            ok = bool(isinstance(res, dict) and res.get("ok"))
            out["actions"].append({"domain": "production", "action": act_str, "ok": ok, "detail": res.get("error") if isinstance(res, dict) and not ok else None})
        except Exception as exc:
            out["actions"].append({"domain": "production", "action": "set_line:#%d" % idx_l, "ok": False, "detail": repr(exc)})


def _compute_surplus_ratios(lines, mil, stock_t, total_mil, divs_n, thresh):
    ratios = {}
    try:
        import equipmeta as _em
        for srow in _em.compute_surplus_lines(lines, stock_t, total_mil, divs_n) or ():
            val = srow.get("ratio") if srow.get("ratio") is not None else srow.get("surplus_ratio")
            if "line" in srow and val is not None:
                ratios[int(srow["line"])] = float(val)
    except Exception as _exc:
        _diag_warn('autopilot\\orders\\ticks_production._compute_surplus_ratios', _exc)
    inf_safe = max(12000.0, max(divs_n, 24) * 150.0)
    inf_stock = sum(float(v or 0.0) for k, v in stock_t.items() if _prod_group(k) == "inf")
    if inf_stock >= inf_safe * thresh:
        inf_ratio = round(inf_stock / inf_safe, 2)
        for l in mil:
            if _prod_group(l.get("equipment")) == "inf":
                ratios[int(l["index"])] = max(ratios.get(int(l["index"]), 0.0), inf_ratio)
    return ratios


def _rebalance_surplus_mil(g, st, lines, mil, total_mil, target, hyst, min_facs, cur_counts, params, ctx, dry_run, out):
    now_raw, last_reb = ctx.get("date_raw"), st.get("last_prod_rebalance_date_raw")
    cd_h = int(params.get("rebalance_cooldown_days", 60)) * 24
    if last_reb is not None and now_raw is not None and (int(now_raw) - int(last_reb)) < cd_h:
        return
    thresh = float(params.get("surplus_ratio_threshold", 2.5))
    surplus_ratios = _compute_surplus_ratios(lines, mil, _read_stockpile_totals(g, ctx["tag"]), total_mil, int(ctx.get("divisions") or 0), thresh)

    donors, receivers = [], []
    for l in mil:
        idx_l, cur_f = int(l["index"]), cur_counts[int(l["index"])]
        sr = float(surplus_ratios.get(idx_l) or 0.0)
        room = cur_f - max(1, _min_floor(l, min_facs))
        if sr >= thresh and room >= 1:
            donors.append((sr, idx_l, l, cur_f, max(1, room // 2)))
        elif sr < 1.8:
            gap = float(target.get(idx_l, cur_f)) - cur_f
            if gap >= max(1.0, hyst):
                receivers.append((gap, idx_l, l, cur_f, int(round(gap))))
    if not (donors and receivers):
        return
    donors.sort(key=lambda x: (-x[0], -x[4]))
    receivers.sort(key=lambda x: (-x[0], x[3]))
    budget = min(sum(d[4] for d in donors), sum(r[4] for r in receivers))
    if budget <= 0:
        return

    reclaimed = _apply_rebalance_shrink(g, donors, budget, ctx, dry_run, out)
    grew = _apply_rebalance_grow(g, receivers, reclaimed, ctx, dry_run, out)
    if not dry_run and (reclaimed > 0 or grew) and now_raw is not None:
        st["last_prod_rebalance_date_raw"] = int(now_raw)


def _apply_rebalance_shrink(g, donors, budget, ctx, dry_run, out):
    reclaimed, rem = 0, budget
    for sr, idx_l, l, bf, max_cut in donors:
        if rem <= 0:
            break
        cut = min(max_cut, rem)
        af = bf - cut
        rem -= cut
        act_str = "rebalance_shrink:#%d %s %d->%d" % (idx_l, l.get("equipment"), bf, af)
        if dry_run:
            reclaimed += cut
            out["actions"].append({"domain": "production", "action": act_str, "ok": True, "dry_run": True, "detail": {"surplus_ratio": round(sr, 2)}})
            continue
        try:
            res = g.set_production_amount(idx_l, af, ctx["tag"])
            ok = bool(isinstance(res, dict) and res.get("ok"))
            if ok:
                reclaimed += cut
            det = {"surplus_ratio": round(sr, 2), **({"error": res.get("error")} if isinstance(res, dict) and not ok else {})}
            out["actions"].append({"domain": "production", "action": act_str, "ok": ok, "detail": det})
        except Exception as exc:
            out["actions"].append({"domain": "production", "action": act_str, "ok": False, "detail": repr(exc)})
    return reclaimed


def _apply_rebalance_grow(g, receivers, reclaimed, ctx, dry_run, out):
    to_give, grew_any = reclaimed, False
    for gap, idx_l, l, bf, need_n in receivers:
        if to_give <= 0:
            break
        add = min(need_n, to_give)
        tgt_f = bf + add
        act_str = "rebalance_grow:#%d %s %d->%d" % (idx_l, l.get("equipment"), bf, tgt_f)
        if dry_run:
            to_give -= add
            grew_any = True
            out["actions"].append({"domain": "production", "action": act_str, "ok": True, "dry_run": True, "detail": {"target_gap": round(gap, 1)}})
            continue
        try:
            res = g.set_production_amount(idx_l, tgt_f, ctx["tag"])
            ok = bool(isinstance(res, dict) and res.get("ok"))
            if ok:
                to_give -= add
                grew_any = True
            det = {"target_gap": round(gap, 1), **({"error": res.get("error")} if isinstance(res, dict) and not ok else {})}
            out["actions"].append({"domain": "production", "action": act_str, "ok": ok, "detail": det})
        except Exception as exc:
            out["actions"].append({"domain": "production", "action": act_str, "ok": False, "detail": repr(exc)})
    return grew_any


def _allocate_dockyards(g, lines, ctx, dry_run, out):
    nav_lines = [l for l in (lines or ()) if l.get("class") == "CNavalProductionLine"]
    allocatable = sum(
        max(0, (5 if any(k in str(l.get("equipment") or "").lower() for k in ("heavy", "carrier", "battleship", "battlecruiser", "cruiser")) else 10) - int(l.get("factories") or 0))
        for l in nav_lines
    )
    plan_dock = min(int(ctx["dock_idle"]), allocatable)
    if plan_dock <= 0:
        return
    if dry_run:
        out["actions"].append({"domain": "production", "action": "allocate_dockyards:%d" % plan_dock, "ok": True, "dry_run": True})
    elif hasattr(g, "_housekeep_dockyards"):
        try:
            for ch in (g._housekeep_dockyards(ctx["tag"]) or []):
                out["actions"].append({"domain": "production", "action": "dockyard:#%s +%s" % (ch.get("line"), ch.get("granted")), "ok": bool(ch.get("ok"))})
        except Exception as exc:
            out["actions"].append({"domain": "production", "action": "allocate_dockyards", "ok": False, "detail": repr(exc)})


def _tick_production(g, st, st_cfg, ctx, dry_run=False):
    """按 upgrade_strategy（payback）换代，再按 ratio_hysteresis 分配空闲军工、再平衡超储并分配船坞。"""
    out = {"actions": [], "wake": []}
    p_cfg = st_cfg.get("production") or {}
    if not p_cfg.get("enabled"):
        return out
    try:
        lines = g.production_lines(ctx["tag"]) or []
    except Exception:
        lines = []
    mil = [l for l in lines if l.get("class") == "CMilitaryProductionLine"]

    _run_payback_upgrades(g, mil, p_cfg.get("upgrade_strategy") or {"strategy": "never", "params": {}}, ctx, dry_run, out)

    alloc_cfg = p_cfg.get("strategy") or {"strategy": "keep_current", "params": {}}
    params = alloc_cfg.get("params") or {}
    if alloc_cfg["strategy"] == "ratio_hysteresis" and mil:
        total_mil = int(ctx.get("mil_total") or sum(int(l.get("factories") or 0) for l in mil))
        idle_mil = max(0, total_mil - sum(int(l.get("factories") or 0) for l in mil))
        ratios = params.get("ratios") or {"inf": 0.34, "art": 0.21, "armor": 0.20, "air": 0.25}
        hyst, min_facs = float(params.get("hysteresis_factories", 1)), params.get("min_factories") or {}
        active_mil = [l for l in mil if int(l.get("factories") or 0) > 0]
        alloc_mil = active_mil if active_mil else mil
        target = {}
        for grp, ratio in ratios.items():
            glines = [l for l in alloc_mil if _prod_group(l.get("equipment")) == grp]
            if not glines:
                continue
            cur_sum = sum(int(l.get("factories") or 0) for l in glines)
            for l in glines:
                share = (int(l.get("factories") or 0) / cur_sum) if cur_sum > 0 else (1.0 / len(glines))
                target[l["index"]] = total_mil * float(ratio) * share
        cur_counts = {l["index"]: int(l.get("factories") or 0) for l in alloc_mil}
        if idle_mil > 0:
            _allocate_idle_mil(g, alloc_mil, idle_mil, target, ratios, hyst, min_facs, cur_counts, ctx, dry_run, out)
        elif params.get("rebalance_surplus", True) and len(mil) >= 2:
            all_counts = {int(l["index"]): int(l.get("factories") or 0) for l in mil}
            _rebalance_surplus_mil(g, st, lines, mil, total_mil, target, hyst, min_facs, all_counts, params, ctx, dry_run, out)

    if params.get("allocate_dockyards", True) and int(ctx.get("dock_idle") or 0) > 0:
        _allocate_dockyards(g, lines, ctx, dry_run, out)
    return out
