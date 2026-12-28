# -*- coding: utf-8 -*-
"""建造队列子系统与选州排序策略。"""
from __future__ import annotations

from .predicates import eval_predicate


_DEFAULT_SLOT_BUILDINGS = frozenset({
    "industrial_complex", "arms_factory", "dockyard",
    "synthetic_refinery", "fuel_silo", "rocket_site", "nuclear_reactor",
})


def _load_slot_buildings():
    try:
        import statemeta as _sm
        return _sm._load_slot_buildings() or set(_DEFAULT_SLOT_BUILDINGS)
    except Exception:
        return set(_DEFAULT_SLOT_BUILDINGS)


def _select_states_for_building(g, tag, building, state_strategy, count=5, already_queued=None):
    """按选州策略排序并返回可建造目标州列表（纯只读）。"""
    strat = state_strategy["strategy"]
    params = state_strategy["params"]
    min_slots = int(params.get("min_slots") or 1)
    exclude = set(params.get("exclude_states") or ())
    core_only = bool(params.get("core_only", False))
    queued_map = dict(already_queued or {})
    needs_slot = building in _load_slot_buildings()

    if strat == "explicit":
        rows = []
        for order_i, sid in enumerate(params.get("states") or ()):
            row = _eval_state_candidate(g, tag, int(sid), exclude, False, needs_slot, min_slots, queued_map)
            if row is not None:
                row["_order"] = order_i
                rows.append(row)
        return rows[:count]

    try:
        owned = g.states(tag) or []
    except Exception:
        owned = []
    rows = []
    for s in owned:
        row = _eval_state_candidate(g, tag, int(s["id"]), exclude, core_only, needs_slot, min_slots, queued_map)
        if row is not None:
            row["slots_free"] = row["slots_free"] if row["slots_free"] is not None else 0
            rows.append(row)

    if strat == "max_free_slots":
        rows.sort(key=lambda r: (-int(r["slots_free"]), -int(r["infra"]), int(r["state"])))
    else:
        rows.sort(key=lambda r: (-int(r["infra"]), -int(r["slots_free"]), int(r["state"])))
    return rows[:count]


def _eval_state_candidate(g, tag, sid, exclude, core_only, needs_slot, min_slots, queued_map):
    if sid in exclude:
        return None
    try:
        sd = g.state_detail(sid, tag) or {}
    except Exception:
        return None
    if sd.get("ok") is False or (core_only and sd.get("is_core_of_owner") is False):
        return None
    sf = sd.get("slots_free")
    rem = None if sf is None else max(0, int(sf) - int(queued_map.get(sid, 0)))
    if needs_slot and rem is not None and rem < min_slots:
        return None
    return {
        "state": sid, "name": sd.get("name"),
        "infra": int((sd.get("buildings") or {}).get("infrastructure") or 0),
        "slots_free": rem,
    }


def _init_construction_queue_done(g, st_cfg, tag):
    """当 construction.count_existing_in_queue=True 时，用当前建造队列已有同建筑数抵扣显式 queue 初始额度。"""
    c_cfg = (st_cfg or {}).get("construction") or {}
    if not c_cfg.get("count_existing_in_queue") or not c_cfg.get("queue"):
        return {}
    try:
        q_now = g.construction_queue(tag) or []
    except Exception:
        q_now = []
    avail_by_bldg = {}
    for row in q_now:
        b = row.get("building")
        if b:
            avail_by_bldg[b] = avail_by_bldg.get(b, 0) + 1
    done_init = {}
    for qitem in c_cfg.get("queue") or ():
        b = qitem["building"]
        have = int(avail_by_bldg.get(b) or 0)
        if have > 0:
            used = min(have, int(qitem["count"]))
            done_init[qitem["id"]] = used
            avail_by_bldg[b] = have - used
    return done_init


def _purge_expired_failed_states(failed_states, now_raw):
    if now_raw is None or not failed_states:
        return
    for fk in list(failed_states.keys()):
        ts_h = failed_states.get(fk)
        if ts_h is None or (int(now_raw) - int(ts_h)) >= 30 * 24 or int(now_raw) < int(ts_h):
            failed_states.pop(fk, None)


def _try_add_building(
    g, ctx, strat, bname, explicit_sid, queued_by_state, queued_by_bldg,
    failed_states, failed_this_tick, now_raw, dry_run, out,
):
    if explicit_sid is not None:
        sid_e = int(explicit_sid)
        if (bname, sid_e) in failed_this_tick or ("%s:%d" % (bname, sid_e)) in failed_states:
            return False
        sids = [sid_e]
    else:
        ex_all = set((strat.get("params") or {}).get("exclude_states") or ())
        pref = "%s:" % bname
        for fk in failed_states:
            if fk.startswith(pref) and fk[len(pref):].isdigit():
                ex_all.add(int(fk[len(pref):]))
        for fb, fsid in failed_this_tick:
            if fb == bname:
                ex_all.add(int(fsid))
        eff_strat = {"strategy": strat["strategy"], "params": dict(strat.get("params") or {}, exclude_states=sorted(ex_all))}
        cands = _select_states_for_building(g, ctx["tag"], bname, eff_strat, count=8, already_queued=queued_by_state)
        sids = [c["state"] for c in cands]

    for sid in sids:
        if dry_run:
            queued_by_state[sid] = queued_by_state.get(sid, 0) + 1
            queued_by_bldg[bname] = queued_by_bldg.get(bname, 0) + 1
            out["actions"].append({"domain": "construction", "action": "add:%s@state%d" % (bname, sid), "ok": True, "dry_run": True})
            return True
        try:
            res = g.add_construction(sid, bname, tag=ctx["tag"])
            ok = bool(isinstance(res, dict) and res.get("ok"))
            out["actions"].append({"domain": "construction", "action": "add:%s@state%d" % (bname, sid), "ok": ok, "detail": res.get("error") if isinstance(res, dict) and not ok else None})
            if ok:
                queued_by_state[sid] = queued_by_state.get(sid, 0) + 1
                queued_by_bldg[bname] = queued_by_bldg.get(bname, 0) + 1
                return True
        except Exception as exc:
            out["actions"].append({"domain": "construction", "action": "add:%s@state%d" % (bname, sid), "ok": False, "detail": repr(exc)})
        failed_this_tick.add((bname, int(sid)))
        failed_states["%s:%d" % (bname, int(sid))] = int(now_raw) if now_raw is not None else 0
    return False


def _fill_construction_rules(
    g, ctx, c_cfg, cur_len, target_len, queued_by_state, queued_by_bldg,
    failed_states, failed_this_tick, now_raw, dry_run, out,
):
    rules = c_cfg.get("rules") or []
    strat = c_cfg["state_strategy"]
    gated, capped, steps = 0, 0, 0
    while cur_len < target_len and rules and steps < target_len:
        steps += 1
        chosen, g_round, c_round = None, 0, 0
        for rl in rules:
            w_ok = True if rl.get("when") is None else eval_predicate(rl["when"], ctx)
            u_ok = False if rl.get("until") is None else eval_predicate(rl["until"], ctx)
            if not (w_ok and not u_ok):
                g_round += 1
                continue
            cap = rl.get("max_in_queue")
            if cap is not None and queued_by_bldg.get(rl["building"], 0) >= int(cap):
                c_round += 1
                continue
            chosen = rl["building"]
            break
        if not chosen:
            gated, capped = g_round, c_round
            break
        if _try_add_building(g, ctx, strat, chosen, None, queued_by_state, queued_by_bldg, failed_states, failed_this_tick, now_raw, dry_run, out):
            cur_len += 1
        else:
            break
    return cur_len, gated, capped


def _tick_construction(g, st, st_cfg, ctx, dry_run=False):
    """先消化显式 construction.queue，再按显式谓词树 rules 与 state_strategy 补齐建造队列。"""
    out = {"actions": [], "wake": []}
    c_cfg = st_cfg.get("construction") or {}
    if not c_cfg.get("enabled"):
        return out
    target_len = int(c_cfg.get("target_queue_len") or 6)
    try:
        q_now = g.construction_queue(ctx["tag"]) or []
    except Exception:
        q_now = []
    cur_len = sum(max(1, int(row.get("levels") or 1)) for row in q_now)
    if cur_len >= target_len:
        return out

    queued_by_state, queued_by_bldg = {}, {}
    for row in q_now:
        lv = max(1, int(row.get("levels") or 1))
        if row.get("state") is not None:
            queued_by_state[int(row["state"])] = queued_by_state.get(int(row["state"]), 0) + lv
        if row.get("building"):
            queued_by_bldg[row["building"]] = queued_by_bldg.get(row["building"], 0) + lv

    now_raw = ctx.get("date_raw")
    failed_states = st.setdefault("construction_failed_states", {})
    _purge_expired_failed_states(failed_states, now_raw)
    failed_this_tick = set()
    q_done = st.setdefault("construction_queue_done", {})
    strat = c_cfg["state_strategy"]

    for qitem in c_cfg.get("queue") or ():
        if cur_len >= target_len:
            break
        w_ok = True if qitem.get("when") is None else eval_predicate(qitem["when"], ctx)
        u_ok = False if qitem.get("until") is None else eval_predicate(qitem["until"], ctx)
        if not (w_ok and not u_ok):
            continue
        qid, done_n, want_n = qitem["id"], int(q_done.get(qitem["id"]) or 0), int(qitem["count"])
        while done_n < want_n and cur_len < target_len:
            if _try_add_building(g, ctx, strat, qitem["building"], qitem.get("state"), queued_by_state, queued_by_bldg, failed_states, failed_this_tick, now_raw, dry_run, out):
                cur_len += 1
                done_n += 1
                if not dry_run:
                    q_done[qid] = done_n
            else:
                break

    cur_len, gated, capped = _fill_construction_rules(
        g, ctx, c_cfg, cur_len, target_len, queued_by_state, queued_by_bldg,
        failed_states, failed_this_tick, now_raw, dry_run, out,
    )
    if cur_len < target_len:
        ie = st_cfg.get("interrupts_extra") or {}
        why_parts = (
            (["%d rule(s) gated by when/until predicate" % gated] if gated else [])
            + (["%d rule(s) at max_in_queue" % capped] if capped else [])
        )
        why_sfx = (" (%s)" % "; ".join(why_parts)) if why_parts else ""
        below_n = ie.get("on_construction_queue_below")
        if ie.get("on_construction_queue_empty", True) and cur_len == 0:
            out["wake"].append({"floor": "interrupt_extra:construction_queue_empty", "detail": "construction queue is empty and no eligible queue/rules/state left to add" + why_sfx})
        elif below_n is not None and cur_len < int(below_n):
            out["wake"].append({"floor": "interrupt_extra:construction_queue_empty", "detail": "construction queue len %d < %d and no eligible queue/rules/state left to add%s" % (cur_len, int(below_n), why_sfx)})
    return out
