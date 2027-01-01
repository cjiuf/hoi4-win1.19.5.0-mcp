# -*- coding: utf-8 -*-
"""plan_front 的前线目标过滤、参战集团军筛选与补给容量裁剪子模块。"""
from __future__ import annotations

from collections import Counter


def filter_front_targets(g, A, co, enemy_tag, best):
    """按所选 CFront+0x70 敌方控制区语义预过滤进攻目标省，并按需三级回退。"""
    import armyops
    p = g.p
    front_ctx = 0
    try:
        fp = int(best.get("front") or 0)
        if fp > 0x10000:
            front_ctx = int(p.u64(fp + 0x70))
    except Exception:
        front_ctx = 0

    targets = A.target_provinces(g, enemy_tag, depth=1, own_tag=co.tag)
    if not (front_ctx > 0x10000 and targets):
        return targets

    og_hint = None
    try:
        ogs_h = armyops.orders_groups(g, co)
        if ogs_h:
            og_hint = ogs_h[0]
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('domains._bp_select.filter_front_targets', _diag_e)
    filtered = A.filter_front_provinces(g, targets, front_ctx, og=og_hint)
    if not filtered:
        t0 = A.target_provinces(g, enemy_tag, depth=0, own_tag=co.tag)
        filtered = A.filter_front_provinces(g, t0, front_ctx, og=og_hint)
    if not filtered and hasattr(A, "_live_side_provinces"):
        try:
            _m_live, e_live, _ = A._live_side_provinces(g, co.tag, enemy_tag)
            filtered = A.filter_front_provinces(g, sorted(e_live), front_ctx, og=og_hint)
        except Exception:
            filtered = []
    return filtered or targets


def collect_special_reserved(g, A, og_ptr):
    """收集指定集团军上 type in (3, 4) 特种订单及其占用的师指针集合。"""
    res_set, spec_ords = set(), []
    try:
        ords = A.orders(g, og_ptr) or []
    except Exception:
        ords = []
    for o in ords:
        if o.get("type") in (3, 4):
            spec_ords.append(o)
            if hasattr(A, "order_assigned_divisions"):
                try:
                    res_set |= set(A.order_assigned_divisions(g, og_ptr, o["id"]) or ())
                except Exception as _diag_e:
                    import diag as _diag; _diag.warn('domains._bp_select.collect_special_reserved', _diag_e)
    return ords, spec_ords, res_set


def resolve_explicit_armies(g, A, all_og, armies, tag):
    """解析调用方显式传入的 armies 参数（支持中英文军名/十六进制/十进制指针）。"""
    want, want_order, unresolved, avail_cands = set(), [], [], []
    for a in armies:
        if hasattr(g, "_resolve_orders_group"):
            og_val, og_err, og_cands = g._resolve_orders_group(a, tag=tag)
            if og_val:
                if og_val not in want:
                    want.add(og_val)
                    want_order.append(og_val)
            else:
                unresolved.append({"input": a, "error": og_err})
                if og_cands and not avail_cands:
                    avail_cands = og_cands
        else:
            try:
                og_val = int(a, 16) if isinstance(a, str) else int(a)
                if og_val not in want:
                    want.add(og_val)
                    want_order.append(og_val)
            except (TypeError, ValueError) as exc:
                unresolved.append({"input": a, "error": str(exc)})
    if unresolved:
        err_out = {
            "ok": False, "blocked_by": "invalid_orders_group",
            "error": "could not resolve armies: %s" % "; ".join(
                "%r (%s)" % (x["input"], x["error"]) for x in unresolved
            ),
            "unresolved_armies": unresolved,
        }
        if avail_cands:
            err_out["available_order_groups"] = avail_cands[:20]
        return None, {}, [], err_out

    all_og_set = set(all_og)
    picked = [og for og in want_order if og in all_og_set]
    special_reserved, special_summary = {}, []
    for og in picked:
        _, spec_ords, res_set = collect_special_reserved(g, A, og)
        if spec_ords and res_set:
            special_reserved[og] = res_set
            special_summary.append({
                "army": hex(og),
                "special_orders": [{"id": x.get("id"), "type": x.get("type")} for x in spec_ords],
                "reserved_special_divisions": len(res_set),
            })
    return picked, special_reserved, special_summary, None


def _load_border_env(g, co):
    try:
        import mapdata as _md
        import unitorders as _uo
        owners = _md.live_province_map(g)
        adj = _md.build_adjacency()
        _, ptype = _md.load_definitions()
        return _uo, owners, adj, ptype, str(co.tag).upper()
    except Exception:
        return None, {}, {}, {}, str(co.tag).upper()


def _filter_free_guarding_other(g, A, co, enemy_tag, free, special_reserved, out):
    """过滤掉物理驻守在其他邻国边境（如马奇诺）的空闲集团军。"""
    if not free:
        return list(free), []
    uo, owners, adj, ptype, me_u = _load_border_env(g, co)
    if not (uo and owners and adj):
        return list(free), []

    keep_free, guarded_other, incidental = [], [], []
    for og in free:
        touch_target, other_div_n, elig_div_n, touch_other = _scan_army_border_touch(
            g, A, uo, owners, adj, ptype, me_u, enemy_tag, og, special_reserved.get(og) or set()
        )
        guard_min = max(1, (elig_div_n + 1) // 2) if elig_div_n <= 4 else max(3, (elig_div_n * 2 + 4) // 5)
        if touch_target == 0 and elig_div_n > 0 and other_div_n >= guard_min:
            guarded_other.append({
                "army": hex(og), "bordering": sorted(touch_other),
                "border_divisions": other_div_n, "eligible_divisions": elig_div_n,
            })
        else:
            if touch_target == 0 and other_div_n > 0:
                incidental.append({
                    "army": hex(og), "bordering": sorted(touch_other),
                    "border_divisions": other_div_n, "eligible_divisions": elig_div_n,
                    "threshold": guard_min,
                })
            keep_free.append(og)
    if incidental:
        out["steps"]["incidental_other_border_armies"] = incidental
    if guarded_other:
        out["steps"]["free_armies_guarding_other_borders"] = guarded_other
    return keep_free, guarded_other


def _scan_army_border_touch(g, A, uo, owners, adj, ptype, me_u, enemy_tag, og, res_set):
    touch_target, other_div_n, elig_div_n, touch_other = 0, 0, 0, set()
    try:
        for dp in A.divisions_of(g, og):
            if dp in res_set:
                continue
            elig_div_n += 1
            pv = uo.province_of(g, dp)
            if pv is None:
                continue
            nbs = {
                str(owners[nb]).upper() for nb in adj.get(int(pv), ())
                if (not ptype or ptype.get(nb) == "land") and owners.get(nb) and owners[nb] != me_u
            }
            if enemy_tag in nbs:
                touch_target += 1
            elif nbs:
                other_div_n += 1
                touch_other.update(nbs)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('domains._bp_select._scan_army_border_touch', _diag_e)
    return touch_target, other_div_n, elig_div_n, touch_other


def _order_matches_enemy_front(p, ord_row, border_set, best_fh, best_sec, sub_from, sub_to, full_span):
    if ord_row.get("type") != 2:
        return False
    op = int(ord_row["ptr"], 16) if isinstance(ord_row.get("ptr"), str) else int(ord_row.get("ptr") or 0)
    oprovs = []
    if op > 0x10000:
        try:
            d0, n0 = p.u64(op + 0x70), p.i32(op + 0x7C)
            if 0x10000 < d0 < 0x7F0000000000 and 0 < n0 < 512:
                oprovs = [p.i32(d0 + 4 * k) for k in range(n0)]
        except Exception:
            oprovs = []
    if oprovs and border_set:
        hit_n = sum(1 for pv in oprovs if pv in border_set)
        return hit_n >= 2 or (hit_n > 0 and hit_n * 2 >= len(oprovs))
    if tuple(ord_row.get("root_front") or ()) == best_fh and int(ord_row.get("root_section") or -1) == best_sec:
        of, ot = int(ord_row.get("from", 0) or 0), int(ord_row.get("to", full_span) or full_span)
        ov = max(0, min(ot, sub_to) - max(of, sub_from))
        return ov * 2 >= max(1, ot - of)
    return False


def _pick_busy_facing_enemy(g, A, enemy_tag, busy, best, sub_from, sub_to, out):
    border_set = set(best.get("border_provinces") or [])
    best_fh, best_sec = tuple(best.get("front_handle") or ()), int(best.get("section") or -1)
    facing_enemy, busy_summary = [], []
    for og in busy:
        try:
            og_ords = A.orders(g, og) or []
        except Exception:
            og_ords = []
        matches = any(
            _order_matches_enemy_front(g.p, o, border_set, best_fh, best_sec, sub_from, sub_to, A.FULL)
            for o in og_ords
        )
        busy_summary.append({"army": hex(og), "faces_enemy": matches, "orders": [o.get("id") for o in og_ords]})
        if matches:
            facing_enemy.append(og)
    out["steps"]["busy_armies_enemy_check"] = busy_summary
    if facing_enemy:
        out["steps"]["armies_note"] = (
            "re-planning %d army(s) already facing %s (isolated from %d army(s) on other fronts)"
            % (len(facing_enemy), enemy_tag, len(busy) - len(facing_enemy))
        )
        return facing_enemy, None
    return None, {
        "ok": False, "enemy_tag": enemy_tag, "blocked_by": "no_armies_facing_enemy",
        "error": (
            "all %d army(s) already hold front orders on other borders and none faces %s; "
            "refusing to strip other fronts (e.g. Maginot/FRA). Pass explicit armies=[...] "
            "to redeploy specific armies." % (len(busy), enemy_tag)
        ),
        "front": out["steps"]["front"], "busy_armies": busy_summary,
    }


def select_auto_armies(g, A, co, enemy_tag, all_og, best, sub_from, sub_to, out):
    """自动挑选不干扰其他战线/特种订单/矛头角色的可用集团军。"""
    import divreserve as _dr_bp
    protected_armies, busy, special_reserved, special_summary = [], [], {}, []
    for og in list(all_og):
        is_prot, prot_why = _dr_bp.is_protected_army(g, og, co.tag)
        if is_prot and str(prot_why or "").startswith("role:"):
            busy.append(og)
            protected_armies.append({"army": hex(og), "reason": prot_why})
            continue
        ords, spec_ords, res_set = collect_special_reserved(g, A, og)
        if not ords:
            continue
        if any(x.get("type") == 2 for x in ords):
            busy.append(og)
            continue
        if spec_ords:
            try:
                og_divs = list(A.divisions_of(g, og) or ())
            except Exception:
                og_divs = []
            free_divs = [d for d in og_divs if d not in res_set]
            if free_divs:
                special_reserved[og] = res_set
                special_summary.append({
                    "army": hex(og),
                    "special_orders": [{"id": x.get("id"), "type": x.get("type")} for x in spec_ords],
                    "reserved_special_divisions": len(res_set),
                    "available_front_divisions": len(free_divs),
                })
                continue
        busy.append(og)

    free = [og for og in all_og if og not in busy]
    out["steps"]["armies_with_existing_orders"] = [hex(o) for o in busy]
    if protected_armies:
        out["steps"]["protected_armies"] = protected_armies
    if special_summary:
        out["steps"]["armies_with_special_orders"] = special_summary

    eligible_free, guarded_other = _filter_free_guarding_other(g, A, co, enemy_tag, free, special_reserved, out)
    if eligible_free:
        return eligible_free, special_reserved, special_summary, None
    if busy:
        picked, err = _pick_busy_facing_enemy(g, A, enemy_tag, busy, best, sub_from, sub_to, out)
        return picked, special_reserved, special_summary, err
    if guarded_other:
        tags_s = ", ".join(sorted({t for x in guarded_other for t in x.get("bordering", [])})) or "other"
        return None, special_reserved, special_summary, {
            "ok": False, "enemy_tag": enemy_tag, "blocked_by": "free_armies_guarding_other_borders",
            "error": (
                "all %d free army(s) are physically stationed on other borders (%s) and none "
                "borders %s; refusing to strip other borders (e.g. Maginot/FRA). Pass explicit "
                "armies=[...] to commit specific armies." % (len(guarded_other), tags_s, enemy_tag)
            ),
            "front": out["steps"]["front"], "free_armies_guarding_other_borders": guarded_other,
        }
    return all_og, special_reserved, special_summary, None


def _army_loc_info(g, A, uo, owners, adj, ptype, me_u, og_ptr, sizes):
    provs, bordering = [], set()
    try:
        for dptr in A.divisions_of(g, og_ptr):
            pv = uo.province_of(g, dptr) if uo else None
            if pv is None:
                continue
            provs.append(int(pv))
            if owners and adj:
                for nb in adj.get(pv, ()):
                    if (not ptype or ptype.get(nb) == "land") and owners.get(nb) and owners[nb] != me_u:
                        bordering.add(owners[nb])
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('domains._bp_select._army_loc_info', _diag_e)
    ord_rows = []
    try:
        ord_rows = [
            {"id": o.get("id"), "type": o.get("type"),
             "assigned": o.get("assigned_divisions"), "root_front": o.get("root_front")}
            for o in (A.orders(g, og_ptr) or [])
        ]
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('domains._bp_select._army_loc_info', _diag_e)
    return {
        "army": hex(og_ptr), "divisions": int(sizes.get(og_ptr, 0)),
        "has_orders": bool(ord_rows), "orders": ord_rows,
        "provinces_sample": [pv for pv, _ in Counter(provs).most_common(6)],
        "bordering": sorted(bordering),
    }


def apply_supply_trim_and_cap(g, A, co, enemy_tag, all_og, sizes, guard, force, out):
    """按前线补给容量裁剪参战集团军，并对严重超载（>1.5x）执行安全拒绝或告警。"""
    cap = guard.get("capacity") or 0
    if cap and not force:
        total = sum(sizes[og] for og in all_og)
        if total > cap:
            keep, running = [], 0
            for og in sorted(all_og, key=lambda o: -sizes[o]):
                if running + sizes[og] <= cap:
                    keep.append(og)
                    running += sizes[og]
            if not keep:
                keep = [min(all_og, key=lambda o: sizes[o])]
            held_list = [o for o in all_og if o not in keep]
            uo, owners, adj, ptype, me_u = _load_border_env(g, co)
            held_detail = [_army_loc_info(g, A, uo, owners, adj, ptype, me_u, o, sizes) for o in held_list]
            kept_detail = [_army_loc_info(g, A, uo, owners, adj, ptype, me_u, o, sizes) for o in keep]
            held_keep_orders = [
                {k: hd[k] for k in ("army", "divisions", "orders", "bordering")}
                for hd in held_detail if hd.get("has_orders")
            ]
            trim_obj = {
                "capacity": cap, "would_commit": total,
                "committed": sum(sizes[o] for o in keep),
                "held_back_divisions": sum(sizes[o] for o in held_list),
                "armies_kept": [hex(o) for o in keep], "armies_kept_detail": kept_detail,
                "armies_held_back": [hex(o) for o in held_list], "armies_held_back_detail": held_detail,
                "held_back_armies_keep_orders": held_keep_orders,
                "note": "the rest stay in reserve instead of stacking a front that cannot supply them",
            }
            if held_keep_orders:
                desc = ", ".join(
                    "%s(%d师, orders=%s)" % (x["army"], x["divisions"], [o["id"] for o in x["orders"]])
                    for x in held_keep_orders[:4]
                )
                trim_obj["warning"] = (
                    "有 %d 支被留作预备队的集团军仍保留原有前线订单（未做改动）：%s。"
                    "若对它们的师执行 hoi4_deploy_to_border 逐师搬运，引擎会按旧前线把部队拉回原边境；"
                    "如需真换防，请先用 hoi4_delete_order 撤掉旧前线订单或显式传 armies=[...] 指定上线集团军。"
                    % (len(held_keep_orders), desc)
                )
            out["steps"]["supply_trim"] = trim_obj
            all_og = keep

    committed = sum(sizes[og] for og in all_og)
    sup = out["steps"].get("supply")
    if isinstance(sup, dict):
        sup["total_country_divisions"] = sup.get("needed")
        sup["committed"] = committed
        if cap:
            c_ratio = round(committed / float(cap), 2)
            c_ok = committed <= float(cap) * 1.25
            sup["committed_ratio"], sup["committed_ok"] = c_ratio, c_ok
            if c_ok and sup.get("ok") is False:
                sup["ok"] = True
                sup["note"] = (
                    "country total (%s) exceeds front capacity (%.1f), "
                    "but actual committed divisions (%d) fit within supply budget"
                    % (sup.get("total_country_divisions"), float(cap), committed)
                )
            elif not c_ok:
                if not force and committed > float(cap) * 1.5:
                    return None, {
                        "ok": False, "enemy_tag": enemy_tag, "blocked_by": "supply_over_capacity",
                        "error": (
                            "front towards %s can only supply %.1f divisions, but even the smallest "
                            "candidate army would commit %d divisions (ratio %.2fx > 1.5x). "
                            "Split a smaller army (<= %d divs), upgrade supply hubs, or pass force=true to override."
                            % (enemy_tag, float(cap), committed, c_ratio, max(1, int(float(cap))))
                        ),
                        "steps": out["steps"],
                    }
                out["supply_overloaded"] = True
                out["recommended_max_divisions"] = max(1, int(float(cap)))
                if force and committed > float(cap) * 1.5:
                    out["supply_warning"] = (
                        "SEVERE SUPPLY OVERLOAD (overridden by force=true): committed %d divisions "
                        "onto a front with capacity %.1f (ratio %.2fx; recommended <= %d divs). "
                        "Expect SUPPLY_CRISIS attrition unless surplus divisions are moved to rear reserve."
                        % (committed, float(cap), c_ratio, max(1, int(float(cap))))
                    )
                else:
                    out["supply_warning"] = (
                        "committed %d divisions onto a front with capacity %.1f (ratio %.2fx; "
                        "recommended <= %d divs); watch supply attrition or split into smaller armies"
                        % (committed, float(cap), c_ratio, max(1, int(float(cap))))
                    )
    return all_og, None
