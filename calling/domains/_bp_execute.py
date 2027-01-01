# -*- coding: utf-8 -*-
"""plan_front 的单军切片绘制/激活、孤儿空单清扫与无军单建回退执行子模块。"""
from __future__ import annotations

import time

import offsets_win as _OW


def _read_pause_idler(p):
    """读取 CInGameIdler 地址与当前暂停标志（零裸 RVA，走 offsets_win）。"""
    idler_rva = getattr(_OW, "G_IDLER", None)
    paused_off = getattr(_OW, "SESSION_IDLER_PAUSED", 0x6C1)
    idler = p.u64(p.base + idler_rva) if idler_rva else 0
    was_paused = bool(idler and p.u8(idler + paused_off))
    return idler, paused_off, was_paused


def wait_advance_gains(g, A, co, enemy_tag, tag, wait_seconds):
    """等待并统计推进期间占领的敌国省数。"""
    import mapdata
    enemy_provs = set(sum(A.owned_provinces(g, enemy_tag).values(), []))
    my_tag = co.tag if (co is not None and hasattr(co, "tag")) else (tag or g.player_tag())
    t0 = time.time()
    gains = 0
    while time.time() - t0 < float(wait_seconds):
        cm = mapdata.province_controller_map(g)
        gains = sum(1 for x in enemy_provs if cm.get(x) == my_tag)
        if gains:
            break
        time.sleep(5)
    return {"waited": round(time.time() - t0, 1), "enemy_provinces_taken": gains, "date": g.date()["text"]}


def _reuse_or_build_root(g, A, og, best, sub_from, sub_to, frm, to, targets, divs, out):
    """检查并复用切片重合度 >= 75% 的既有健康前线单，否则清理旧切片并调用 CompletePlan 重绘。"""
    def _on_section(ord_row):
        if ord_row.get("type") != 2 or int(ord_row.get("root_section") or -1) != int(best["section"]):
            return False
        of, ot = int(ord_row.get("from", 0) or 0), int(ord_row.get("to", A.FULL) or A.FULL)
        return True if ot <= of else max(0, min(ot, sub_to) - max(of, sub_from)) * 2 >= (ot - of)

    def _matches_slice(ord_row):
        if not _on_section(ord_row):
            return False
        of, ot = int(ord_row.get("from", 0) or 0), int(ord_row.get("to", A.FULL) or A.FULL)
        if ot <= of or to <= frm:
            return True
        ov = max(0, min(ot, to) - max(of, frm))
        return (ov * 4 >= 3 * (ot - of)) and (ov * 4 >= 3 * (to - frm))

    existing_ords = list(A.orders(g, og) or ())
    reused = [o for o in existing_ords if _matches_slice(o)]
    stale = [o for o in existing_ords if _on_section(o) and o not in reused]
    dropped, fresh, root_id, ok, err, info = None, [], 0, True, "", {}

    if not reused and stale:
        dropped_stale = []
        for so in stale:
            dr = g.delete_order(og, so["id"])
            dropped_stale.append({
                "army": hex(og), "order": so["id"],
                "old_slice": [so.get("from"), so.get("to")], "new_slice": [frm, to],
                "ok": dr.get("ok"), "error": dr.get("error"), "reason": "slice_reallocated",
            })
        dropped = dropped_stale[0] if len(dropped_stale) == 1 else dropped_stale
        out.setdefault("steps", {}).setdefault("reallocated_orders", []).extend(dropped_stale)

    if reused:
        rid = reused[0]["id"]
        kids0 = [
            c for c in A.order_children(g, og)
            if c["root"] == rid and c["type"] == A.ORDER_TYPE_OFFENSIVE and (c.get("assigned") or 0) > 0
        ]
        if kids0:
            root_id, fresh = rid, [reused[0]]
            out.setdefault("steps", {}).setdefault("reused_orders", []).append({"army": hex(og), "order": rid})
        else:
            dr = g.delete_order(og, rid)
            dropped = {
                "army": hex(og), "order": rid, "ok": dr.get("ok"), "error": dr.get("error"),
                "reason": "front order had no fed offensive child",
            }
    if not fresh:
        ok, err, info = A.complete_plan(
            g, og, best["front"], targets, section=best.get("section"), frm=frm, to=to, divisions=divs
        )
        oid = int((info or {}).get("order_id") or 0)
        fresh = [o for o in A.orders(g, og) if o["id"] == oid] if oid else []
        root_id = oid
    return fresh, root_id, ok, err, info, dropped


def _read_root_assigned(g, A, og, root_id):
    abr = A.assigned_breakdown(g, og, root_id) if hasattr(A, "assigned_breakdown") else None
    if isinstance(abr, dict):
        return abr["army_assigned"], abr["front_total_assigned"]
    val = A.assigned_of(g, og, root_id)
    return val, val


def _wait_and_activate_children(g, A, og, root_id):
    kids = [c for c in A.order_children(g, og) if c["root"] == root_id and c["type"] == A.ORDER_TYPE_OFFENSIVE]
    if not any((c.get("assigned") or 0) > 0 for c in kids):
        deadline = time.time() + 4.0
        while time.time() < deadline:
            time.sleep(0.25)
            kids = [c for c in A.order_children(g, og) if c["root"] == root_id and c["type"] == A.ORDER_TYPE_OFFENSIVE]
            if any((c.get("assigned") or 0) > 0 for c in kids):
                break
    time.sleep(0.3)
    flags = A.start_offensives(g, og)
    kids = [c for c in A.order_children(g, og) if c["root"] == root_id and c["type"] == A.ORDER_TYPE_OFFENSIVE]
    return kids, flags


def arm_single_army_front(g, A, og, best, sub_from, sub_to, frm, to, targets, special_reserved, enemy_tag, out):
    """为单支集团军完成切片绘制、师指派补齐、箭头激活与空单防护回读。"""
    divs = list(A.divisions_of(g, og) or ())
    if og in special_reserved:
        divs = [d for d in divs if d not in special_reserved[og]]

    fresh, root_id, ok, err, info, dropped = _reuse_or_build_root(
        g, A, og, best, sub_from, sub_to, frm, to, targets, divs, out
    )
    if not fresh:
        return {
            "army": hex(og), "from": frm, "to": to, "divisions": len(divs),
            "ok": False, "method": "complete_plan", "error": err or "no front order appeared",
        }

    assign_fix = None
    assigned, root_total = _read_root_assigned(g, A, og, root_id)
    if (assigned or 0) == 0:
        try:
            assign_fix = g.assign_divisions_to_front(
                og, enemy_tag, mode="all", order_ids=[root_id],
                divisions=(divs if og in special_reserved else None),
            )
        except Exception as e:
            assign_fix = {"ok": False, "error": repr(e)}
        g._settle(0.5)
        assigned, root_total = _read_root_assigned(g, A, og, root_id)

    kids, flags = _wait_and_activate_children(g, A, og, root_id)
    kids_fed = [c for c in kids if (c.get("assigned") or 0) > 0]
    if (assigned or 0) == 0:
        purged = []
        for c in kids:
            if (c.get("assigned") or 0) == 0:
                dr = g.delete_order(og, c["id"])
                purged.append({"child": c["id"], "ok": dr.get("ok"), "error": dr.get("error")})
        if purged:
            out.setdefault("steps", {}).setdefault("purged_empty_children", []).extend(
                [dict(x, army=hex(og), root=root_id) for x in purged]
            )
            kids = [c for c in kids if (c.get("assigned") or 0) > 0]
        dr = g.delete_order(og, root_id)
        dropped = {"army": hex(og), "order": root_id, "ok": dr.get("ok"), "error": dr.get("error")}
        out.setdefault("steps", {}).setdefault("dropped_empty_orders", []).append(dropped)

    offensive_ok = bool(kids_fed)
    offensive_error = (
        "" if offensive_ok else (
            ("offensive child %s has 0 assigned divisions" % ([k["id"] for k in kids],)) if kids
            else (err or (info or {}).get("note") or ("CompletePlan produced root order %d but no type-1 offensive child" % root_id))
        )
    )
    execute_ok = bool(kids_fed and any(k.get("executing") == 1 for k in kids_fed))
    execute_error = (
        "" if execute_ok else ("no fed offensive child to execute" if not kids_fed else "offensive child exists but executing flag remained 0")
    )
    return {
        "army": hex(og), "from": frm, "to": to, "divisions": len(divs),
        "front_order": root_id, "front_ok": bool(ok), "front_error": err,
        "offensive_ok": offensive_ok, "offensive_error": offensive_error,
        "children": [k["id"] for k in kids], "children_fed": [k["id"] for k in kids_fed],
        "children_executing": [k["id"] for k in kids if k.get("executing") == 1],
        "execute_ok": execute_ok, "execute_error": execute_error,
        "root_assigned": assigned, "root_total_assigned": root_total,
        "offensive_assigned": min(len(divs), sum(k.get("assigned") or 0 for k in kids_fed)),
        "offensive_total_assigned": sum(k.get("assigned") or 0 for k in kids_fed),
        "assign_fix": assign_fix, "dropped_order": dropped, "flags": flags,
        "method": "complete_plan",
        "ok": bool(fresh) and offensive_ok and (assigned or 0) > 0 and execute_ok,
    }


def _sweep_orphan_children(g, A, all_og):
    """清扫无主或所属父前线为 0 师的孤儿进攻子命令。"""
    swept = []
    for og in all_og:
        try:
            kids_all = A.order_children(g, og)
        except Exception:
            continue
        for c in kids_all:
            if c["type"] != A.ORDER_TYPE_OFFENSIVE or (c.get("assigned") or 0) != 0:
                continue
            try:
                if (A.assigned_of(g, og, c.get("root")) or 0) > 0:
                    continue
            except Exception as _diag_e:
                import diag as _diag; _diag.warn('domains._bp_execute._sweep_orphan_children', _diag_e)
            dr = g.delete_order(og, c["id"])
            swept.append({
                "army": hex(og), "child": c["id"], "root": c.get("root"),
                "ok": dr.get("ok"), "error": dr.get("error"),
            })
    return swept


def _sweep_empty_fronts(g, A, co):
    """巡检全国集团军的 0 师前线单：无子命令直接安全删除，带子命令留报 warning。"""
    import armyops
    empty_fronts, dropped_fronts = [], []
    for og in [o for o in armyops.orders_groups(g, co) if not g.p.u8(o + A.OG_IS_GROUP)]:
        try:
            rows = A.orders(g, og)
        except Exception:
            continue
        for o in rows:
            if o.get("type") != 2 or int(o.get("assigned_divisions") or o.get("assigned") or 0) > 0:
                continue
            try:
                kids = [c for c in A.order_children(g, og) if c.get("root") == o["id"]]
            except Exception:
                kids = []
            rec = {"army": hex(og), "order": o["id"], "children": len(kids)}
            if not kids:
                dr = g.delete_order(og, o["id"])
                rec["deleted"], rec["error"] = bool(dr.get("ok")), dr.get("error")
                dropped_fronts.append(rec)
            else:
                empty_fronts.append(rec)
    return empty_fronts, dropped_fronts


def sweep_orphan_children_and_empty_fronts(g, A, co, all_og, out):
    """清扫孤儿空子命令与无师空前线单，杜绝 0xB2E62E 崩溃与解暂停卡死。"""
    out["steps"]["swept_empty_children"] = _sweep_orphan_children(g, A, all_og)
    try:
        empty_fronts, dropped_fronts = _sweep_empty_fronts(g, A, co)
    except Exception as e:
        out["steps"]["empty_front_sweep_error"] = repr(e)
        return
    if dropped_fronts:
        out["steps"]["dropped_empty_fronts"] = dropped_fronts
    if empty_fronts:
        out["steps"]["empty_front_orders"] = empty_fronts
        out["warning"] = (
            "%d 条前线订单 assigned=0 且带子命令，解暂停会被安全阀拦下"
            "（hoi4.exe+0xB2E62E 崩溃点）——先跑 hoi4_purge_orders。" % len(empty_fronts)
        )


def _poll_until(fn, seconds=6.0):
    t0 = time.time()
    while time.time() - t0 < seconds:
        v = fn()
        if v:
            return v
        time.sleep(0.25)
    return None


def _ensure_fallback_army(g, A, tag, out):
    divs = [int(d["ptr"], 16) for d in (g.divisions(tag) or {}).get("divisions", [])]
    if not divs:
        return 0, [], {"ok": False, "error": "no divisions"}
    ogs = {g.p.u64(d + A.CARMY_OG) for d in divs}
    og = next(iter(ogs)) if len(ogs) == 1 and 0 not in ogs else 0
    if not og:
        ok, err = A.create_army(g, divs)
        out["steps"]["create_army"] = {"ok": ok, "error": err}
        if not ok:
            return 0, divs, {"ok": False, "error": err}
        og = g.p.u64(divs[0] + A.CARMY_OG)
    out["steps"]["orders_group"] = hex(og)
    out["steps"]["divisions"] = len(A.divisions_of(g, og))
    return og, divs, None


def fallback_single_army_plan(g, A, enemy_tag, tag, wait_seconds, out):
    """当国家仅有散师、尚未建立任何集团军时的单军自动建军与进攻线回退路径。"""
    p = g.p
    try:
        out["at_war"] = enemy_tag in ((g.wars(tag) or {}).get("enemies") or [])
    except Exception:
        out["at_war"] = None

    idler, paused_off, was_paused = _read_pause_idler(p)
    out["resumed_for_plan"] = was_paused
    if was_paused:
        p.write(idler + paused_off, b"\x00")
    try:
        segs = A.fronts_towards(g, enemy_tag, tag)
        out["steps"]["fronts"] = [
            {"handle": s["front_handle"], "section": s["section"], "border": len(s["border_provinces"])}
            for s in segs
        ]
        if not segs:
            return {**out, "ok": False, "error": "no front section faces %s" % enemy_tag}
        try:
            cand_divs = [int(d["ptr"], 16) for d in (g.divisions(tag) or {}).get("divisions", [])]
        except Exception:
            cand_divs = []
        best = g._best_front_segment(segs, cand_divs)
        targets = A.target_provinces(g, enemy_tag, depth=1, own_tag=tag)
        out["steps"]["targets"] = targets[:20]
        if not targets:
            return {**out, "ok": False, "error": "no enemy province two steps in"}

        og, divs, err_army = _ensure_fallback_army(g, A, tag, out)
        if err_army is not None:
            return {**out, **err_army}

        root_id, err_root = _ensure_fallback_root_and_kids(g, A, og, best, targets, divs, out)
        if err_root is not None:
            return {**out, **err_root}

        ok, err, _cmd = A.execute_plan(g, og, root_id, 1)
        time.sleep(0.5)
        out["steps"]["execute"] = {"ok": ok, "error": err, "order": root_id, "assigned": A.assigned_of(g, og, root_id)}
        arrows = [c for c in A.order_children(g, og) if c["root"] == root_id and c["type"] == 2]
        if arrows:
            byte = A.set_order_executing(g, arrows[-1]["ptr"], True)
            out["steps"]["activate"] = {"ok": byte == 1, "order": arrows[-1]["id"]}
        out["steps"]["flags"] = A.start_offensives(g, og)
        out["steps"]["children"] = [(c["id"], c["assigned"], c["executing"]) for c in A.order_children(g, og)]
        out["ok"] = all(c[2] == 1 for c in out["steps"]["children"] if c[1] > 0) and bool(out["steps"]["children"])
        if wait_seconds:
            out["steps"]["advance"] = wait_advance_gains(g, A, None, enemy_tag, tag, wait_seconds)
        return out
    finally:
        if was_paused and idler:
            p.write(idler + paused_off, b"\x01")


def _ensure_fallback_root_and_kids(g, A, og, best, targets, divs, out):
    handle = tuple(best["front_handle"])
    roots = [o for o in A.orders(g, og) if o["type"] == 2 and tuple(o.get("root_front") or ()) == handle]
    if roots:
        root_id = roots[-1]["id"]
        out["steps"]["front_line"] = {"ok": True, "reused": root_id}
    else:
        before = {o["id"] for o in A.orders(g, og)}
        ok, err, info = A.complete_plan(g, og, best["front"], targets, section=best.get("section"), divisions=divs)
        oid = int((info or {}).get("order_id") or 0)
        fresh = (
            [o for o in A.orders(g, og) if o["id"] == oid] if oid
            else _poll_until(lambda: [o for o in A.orders(g, og) if o["id"] not in before and o["type"] == 2])
        )
        out["steps"]["front_line"] = {
            "ok": bool(ok and fresh), "error": err,
            "new_orders": [o["id"] for o in (fresh or [])], "method": "complete_plan",
        }
        if not fresh:
            return 0, {"ok": False, "error": err or "no front order appeared"}
        root_id = fresh[-1]["id"]
        a_ok, a_err = A.assign_to_order(g, og, root_id, [int(d) for d in divs])
        out["steps"]["front_assign"] = {"ok": bool(a_ok), "error": a_err, "assigned": A.assigned_of(g, og, root_id)}

    kids = [c for c in A.order_children(g, og) if c["root"] == root_id and c["type"] == A.ORDER_TYPE_OFFENSIVE]
    if kids:
        out["steps"]["offensive_line"] = {"ok": True, "reused": [k["id"] for k in kids]}
    else:
        m_ok, m_err, _optr = A.manual_offensive(g, og, root_id, targets)
        kids = _poll_until(
            lambda: [c for c in A.order_children(g, og) if c["root"] == root_id and c["type"] == A.ORDER_TYPE_OFFENSIVE]
        )
        out["steps"]["offensive_line"] = {
            "ok": bool(m_ok and kids), "error": m_err, "children": [k["id"] for k in (kids or [])],
        }
        if not kids:
            return 0, {"ok": False, "error": m_err or "no offensive child appeared"}
    return root_id, None
