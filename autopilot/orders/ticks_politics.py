# -*- coding: utf-8 -*-
"""事件、国策与科研三项子系统确定性执行官。"""
from __future__ import annotations
from autopilot._diag_util import warn_exc as _diag_warn

from .kernel import classify_pending_events
from .registry import _is_irreversible_focus, hook
from .state import _append_journal

_ENV_FAIL_CODES = frozenset({"foreground", "process_gone", "timeout", "injector_error"})


def _tick_events(g, st, st_cfg, ctx, dry_run=False):
    """按事件策略自动处理无分歧单选项/等价新闻事件；有分歧事件返回 wake 信号。"""
    out = {"actions": [], "wake": []}
    strat = ((st_cfg.get("events") or {}).get("strategy") or {}).get("strategy", "auto_trivial")
    for ev in hook("classify_pending_events", classify_pending_events)(g, tag=ctx["tag"]):
        cls = ev["classification"]
        if cls in ("trivial_single_option", "trivial_equivalent_news") and strat == "auto_trivial":
            idx = ev["auto_index"]
            audit = {
                "kind": ev.get("kind"), "title": ev.get("title"),
                "option_name": ev.get("option_name"), "effects": ev.get("option_effects") or [],
                "basis": ev.get("basis") or cls,
            }
            act_name = "auto_select:%s#%d" % (ev["event_id"], idx)
            if dry_run:
                out["actions"].append({"domain": "events", "action": act_name, "ok": True, "dry_run": True, "detail": audit})
                continue
            try:
                import events_win as _ew
                res = _ew.select_option(g, index=idx, event_id=ev["event_id"], lang="zh", tag=ctx["tag"], write=True)
                ok = bool(isinstance(res, dict) and res.get("ok"))
                det = dict(audit, **({"error": res.get("error")} if (not ok and isinstance(res, dict) and res.get("error")) else {}))
                out["actions"].append({"domain": "events", "action": act_name, "ok": ok, "detail": det})
            except Exception as exc:
                out["actions"].append({"domain": "events", "action": act_name, "ok": False, "detail": {**audit, "error": repr(exc)}})
        elif cls == "decisive":
            out["wake"].append({"floor": "decisive_event", "event_id": ev["event_id"], "detail": "decisive event %s (%s)" % (ev["event_id"], ev.get("reason"))})
        elif strat == "wake_all" and cls != "unresolved_scope":
            out["wake"].append({"floor": "decisive_event", "event_id": ev["event_id"], "detail": "event %s (events.strategy=wake_all)" % ev["event_id"]})
    return out


def _focus_block_why(g, fk, tag, blocked_list):
    for b in blocked_list:
        if str(b).startswith(fk):
            return str(b)
    if hasattr(g, "focus_block_reason"):
        try:
            r = g.focus_block_reason(fk, tag)
            if r:
                return r
        except Exception as _exc:
            _diag_warn('autopilot\\orders\\ticks_politics._focus_block_why', _exc)
    return "not selectable right now"


def _pick_planned_focus(g, st, f_cfg, ctx, ordered, sel_rows, sel_by_key, blocked_list, dry_run, out):
    allow_excl = bool(f_cfg.get("allow_exclusive_focus", False))
    on_blocked = f_cfg.get("on_blocked", "wake")
    blocked_reasons = st.setdefault("focus_blocked_reasons", {})
    deferred = st.setdefault("focus_deferred", [])
    started = st.setdefault("focus_started_counts", {})

    for fk in ordered:
        if _is_irreversible_focus(fk) and not (fk in (f_cfg.get("must") or ()) and allow_excl):
            out["wake"].append({"floor": "irreversible_guard", "detail": "refused irreversible focus %s" % fk})
            return None, True
        if int(started.get(fk) or 0) >= 2:
            out["wake"].append({
                "floor": "interrupt_extra:focus_repeated_guard",
                "detail": "focus %s was already started %d times yet remains uncompleted (likely reset by event); pausing for review" % (fk, int(started[fk])),
            })
            return None, True
        if fk in sel_by_key or (not sel_rows and hasattr(g, "set_focus")):
            if fk in deferred and not dry_run:
                deferred[:] = [x for x in deferred if x != fk]
                blocked_reasons.pop(fk, None)
                _append_journal(st, ctx.get("date"), st.get("current_phase"), "focus", "recovered_deferred:%s" % fk, ok=True, detail="previously deferred focus is now selectable and prioritized")
            return fk, False
        why = _focus_block_why(g, fk, ctx["tag"], blocked_list)
        if blocked_reasons.get(fk) != why:
            blocked_reasons[fk] = why
            _append_journal(st, ctx.get("date"), st.get("current_phase"), "focus", "blocked:%s" % fk, ok=True, detail=why)
        if on_blocked == "wake":
            out["wake"].append({"floor": "interrupt_extra:focus_blocked", "detail": "focus %s blocked: %s" % (fk, why)})
            return None, True
        if on_blocked == "wait" or ctx.get("pending_events"):
            return None, True
        if not dry_run and fk not in deferred:
            deferred.append(fk)
        _append_journal(st, ctx.get("date"), st.get("current_phase"), "focus", "skipped_blocked:%s" % fk, ok=True, detail="temporarily deferred (will retry on next free focus slot): %s" % why)
    return None, False


def _pick_tier_fallback_focus(st, f_cfg, ctx, sel_rows, avoid, dry_run):
    tier_pref = list(f_cfg.get("tier_preference") or ())
    started = st.setdefault("focus_started_counts", {})
    cands, skipped_repeated = [], []
    for r in sel_rows:
        rk = r.get("key") or r.get("id")
        if not rk or rk in avoid or _is_irreversible_focus(rk):
            continue
        if int(started.get(rk) or 0) >= 1:
            skipped_repeated.append(rk)
            continue
        cands.append(r)
    if skipped_repeated and not dry_run:
        _append_journal(st, ctx.get("date"), st.get("current_phase"), "focus", "skip_repeated:%s" % ",".join(skipped_repeated[:4]), ok=True, detail="skipped previously started yet uncompleted focus(es) in tier_score fallback")
    if not cands:
        return None, skipped_repeated
    cands.sort(key=lambda r: (tier_pref.index(r.get("tier") or "") if (r.get("tier") or "") in tier_pref else len(tier_pref), -int(r.get("score") or 0), str(r.get("key") or r.get("id"))))
    return cands[0].get("key") or cands[0].get("id"), skipped_repeated


def _tick_focus(g, st, st_cfg, ctx, dry_run=False):
    """按 must -> queue -> fallback 顺序推进国策；默认不静默跳过被阻塞的关键国策。"""
    out = {"actions": [], "wake": []}
    f_cfg = st_cfg.get("focus") or {}
    if not f_cfg.get("enabled") or ctx.get("current_focus"):
        return out

    completed, avoid = ctx.get("completed_focuses") or set(), set(f_cfg.get("avoid") or ())
    try:
        sf = g.selectable_focuses(ctx["tag"]) or {}
    except Exception:
        sf = {}
    sel_rows = sf.get("selectable") or []
    sel_by_key = {(r.get("key") or r.get("id")): r for r in sel_rows if isinstance(r, dict)}
    ordered = [k for k in (f_cfg.get("must") or ()) if k not in completed and k not in avoid]
    ordered += [k for k in (f_cfg.get("queue") or ()) if k not in completed and k not in avoid and k not in ordered]

    picked, stopped = _pick_planned_focus(g, st, f_cfg, ctx, ordered, sel_rows, sel_by_key, sf.get("blocked") or [], dry_run, out)
    if stopped:
        return out
    skipped_repeated = []
    if picked is None and f_cfg.get("fallback") == "tier_score":
        picked, skipped_repeated = _pick_tier_fallback_focus(st, f_cfg, ctx, sel_rows, avoid, dry_run)

    if picked is None:
        if skipped_repeated:
            out["wake"].append({"floor": "interrupt_extra:focus_repeated_guard", "detail": "only previously-started uncompleted focus(es) remain selectable: %s" % ", ".join(skipped_repeated[:5])})
        elif (st_cfg.get("interrupts_extra") or {}).get("on_focus_queue_empty", True):
            hint = (" (%d selectable focuses available; focus.fallback='none' -- set fallback='tier_score' to auto-pick)" % len(sel_rows)) if ((f_cfg.get("fallback") or "none") == "none" and sel_rows) else ""
            out["wake"].append({"floor": "interrupt_extra:focus_queue_empty", "detail": "no planned focus selectable" + hint})
        return out

    if dry_run:
        out["actions"].append({"domain": "focus", "action": "set_focus:%s" % picked, "ok": True, "dry_run": True})
        return out
    try:
        res = g.set_focus(picked, ctx["tag"])
        ok = bool(isinstance(res, dict) and res.get("ok"))
        if ok:
            started = st.setdefault("focus_started_counts", {})
            started[picked] = int(started.get(picked) or 0) + 1
        out["actions"].append({
            "domain": "focus", "action": "set_focus:%s" % picked, "ok": ok,
            "detail": (res.get("reason") or res.get("error")) if isinstance(res, dict) and not ok else None,
        })
    except Exception as exc:
        out["actions"].append({"domain": "focus", "action": "set_focus:%s" % picked, "ok": False, "detail": repr(exc)})
    return out


# ===================================================================== 科研子系统
def _collect_free_slots(slots, slot_done_skip):
    free_objs = []
    for s in slots:
        sid, sid_k = s.get("slot"), str(s.get("slot"))
        busy, done = bool(s.get("slot_busy")), bool(s.get("slot_done"))
        done_sig = str(s.get("tech_ptr") or s.get("researching") or "done")
        if not busy:
            slot_done_skip.pop(sid_k, None)
            free_objs.append({"slot": sid, "is_slot_done": False, "done_sig": None})
        elif done:
            if slot_done_skip.get(sid_k) != done_sig:
                free_objs.append({"slot": sid, "is_slot_done": True, "done_sig": done_sig})
        else:
            slot_done_skip.pop(sid_k, None)
    return free_objs


def _load_avail_research(g, ctx, max_ahead):
    if hasattr(g, "available_research_detailed"):
        try:
            rows = g.available_research_detailed(ctx["tag"], max_ahead_years=max_ahead) or []
            if rows:
                return rows
        except Exception as _exc:
            _diag_warn('autopilot\\orders\\ticks_politics._load_avail_research', _exc)
    out = []
    try:
        import techdata as _td
        defs = _td.load() or {}
        yr_now, mo_now = int(ctx.get("year") or 1936), int(ctx.get("month") or 1)
        cur_frac = yr_now + (max(1, mo_now) - 1) / 12.0
        for nm in g.available_research(ctx["tag"]) or ():
            ti = _td.tech_info(nm, defs=defs) or {"start_year": yr_now, "category": "other", "xor": []}
            if ti.get("special_project_gated"):
                continue
            ahead = max(0.0, float(ti["start_year"]) - cur_frac)
            if ahead <= max_ahead + 1e-6:
                out.append({"key": nm, "start_year": ti["start_year"], "ahead_years": round(ahead, 2), "category": ti["category"], "xor": ti["xor"], "score": 0})
    except Exception as _exc:
        _diag_warn('autopilot\\orders\\ticks_politics._load_avail_research', _exc)
    return out


def _pick_research_candidate(r_cfg, avail_detailed, avail_map, researched, active, never, tried):
    taken = researched | active
    def _ok(tk):
        return tk not in taken and tk not in never and tk not in tried and not (set((avail_map.get(tk) or {}).get("xor") or ()) & taken)

    for tk in r_cfg.get("queue") or ():
        if tk in avail_map and _ok(tk):
            return tk
    fb = r_cfg.get("fallback_strategy") or {"strategy": "none", "params": {}}
    if fb["strategy"] == "none":
        return None
    cands = [r for r in avail_detailed if _ok(r["key"])]
    if not cands:
        return None
    if fb["strategy"] == "industry_first":
        cat_ord = {"industry": 0, "computing": 1, "infantry": 2, "artillery": 3, "support": 4, "armor": 5, "air": 6, "naval": 7}
        cands.sort(key=lambda r: (cat_ord.get(r.get("category"), 9), float(r.get("ahead_years") or 0.0), -int(r.get("score") or 0), r["key"]))
    else:
        pref = set((fb.get("params") or {}).get("prefer_categories") or ())
        cands.sort(key=lambda r: (0 if (pref and r.get("category") in pref) else 1, -int(r.get("score") or 0), float(r.get("ahead_years") or 0.0), r["key"]))
    return cands[0]["key"]


def _try_fill_research_slot(
    g, st, st_cfg, r_cfg, ctx, slot_meta, avail_detailed, avail_map,
    researched, active, never, tried, fail_counts, temp_bl, temp_bl_list, slot_done_skip, dry_run, out,
):
    slot_id, is_done = slot_meta["slot"], slot_meta["is_slot_done"]
    for _ in range(1 if is_done else 3):
        pick = _pick_research_candidate(r_cfg, avail_detailed, avail_map, researched, active, never, tried)
        if pick is None:
            if not is_done and (st_cfg.get("interrupts_extra") or {}).get("on_research_queue_empty", True):
                out["wake"].append({"floor": "interrupt_extra:research_queue_empty", "detail": "research slot %s idle and no eligible tech in queue" % slot_id})
            return True  # env/exhausted abort
        if dry_run:
            active.add(pick)
            out["actions"].append({"domain": "research", "action": "start_research:%s@slot%s" % (pick, slot_id), "ok": True, "dry_run": True})
            return False
        tried.add(pick)
        try:
            res = g.start_research(pick, slot=slot_id, tag=ctx["tag"])
        except Exception as exc:
            res = {"ok": False, "blocked_by": "exception", "error": repr(exc)}
        ok = bool(isinstance(res, dict) and res.get("ok"))
        blocked_by = res.get("blocked_by") if isinstance(res, dict) else None
        fail_cls = res.get("failure_class") if isinstance(res, dict) else None
        err_msg = res.get("error") if isinstance(res, dict) else None
        detail = None if ok else {"blocked_by": blocked_by or "rejected", "failure_class": fail_cls or "content", "error": err_msg or "start_research refused", "slot_done_transient": bool(is_done)}
        out["actions"].append({"domain": "research", "action": "start_research:%s@slot%s" % (pick, slot_id), "ok": ok, "detail": detail})
        if ok:
            active.add(pick)
            fail_counts.pop(pick, None)
            slot_done_skip.pop(str(slot_id), None)
            return False
        if fail_cls == "environment" or blocked_by in _ENV_FAIL_CODES:
            return True
        if is_done:
            slot_done_skip[str(slot_id)] = slot_meta["done_sig"]
            _append_journal(st, ctx.get("date"), st.get("current_phase"), "research", "defer_slot_done:slot%s" % slot_id, ok=True, detail="slot %s still holding finished tech (%s); waiting for engine clear" % (slot_id, slot_meta["done_sig"]))
            return False
        cnt = int(fail_counts.get(pick) or 0) + 1
        fail_counts[pick] = cnt
        if cnt >= 2 or blocked_by in ("already_researched", "mutually_exclusive", "unknown_tech", "inactive_dlc_folder"):
            if pick not in temp_bl:
                temp_bl.add(pick)
                temp_bl_list.append(pick)
                never.add(pick)
                _append_journal(st, ctx.get("date"), st.get("current_phase"), "research", "temp_blacklist:%s" % pick, ok=True, detail={"blocked_by": blocked_by or "rejected", "fails": cnt, "error": err_msg})
    return False


def _tick_research(g, st, st_cfg, ctx, dry_run=False):
    """按 queue -> fallback_strategy 填补空闲科研槽，严格校验 max_ahead_years、never、XOR 与失败退避。"""
    out = {"actions": [], "wake": []}
    r_cfg = st_cfg.get("research") or {}
    if not r_cfg.get("enabled"):
        return out
    slots = ctx.get("research_slots") or []
    slot_done_skip = st.setdefault("research_slot_done_skip", {})
    free_objs = _collect_free_slots(slots, slot_done_skip)
    if not free_objs:
        return out

    fail_counts = st.setdefault("research_fail_counts", {})
    temp_bl_list = st.setdefault("research_temp_blacklist", [])
    temp_bl = set(temp_bl_list)
    researched = set(ctx.get("researched") or ())
    active = {s.get("researching") for s in slots if s.get("researching")}
    never = set(r_cfg.get("never") or ()) | temp_bl
    avail_detailed = _load_avail_research(g, ctx, float(r_cfg.get("max_ahead_years", 0.5)))
    avail_map = {r["key"]: r for r in avail_detailed if r.get("key")}
    tried = set()
    for slot_meta in free_objs:
        if _try_fill_research_slot(
            g, st, st_cfg, r_cfg, ctx, slot_meta, avail_detailed, avail_map,
            researched, active, never, tried, fail_counts, temp_bl, temp_bl_list, slot_done_skip, dry_run, out,
        ):
            break
    return out
