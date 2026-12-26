# -*- coding: utf-8 -*-
"""Standing Orders 事件分级器与不可关闭的内核熔断地板检查器。"""
from __future__ import annotations
from autopilot._diag_util import warn_exc as _diag_warn

from .predicates import _extract_core_laws, collect_context, eval_predicate
from .registry import hook

_HIGH_IMPACT_EVENT_EFFECT_KEYWORDS = (
    "declare_war", "annex_country", "start_civil_war", "set_politics",
    "create_faction", "add_to_faction", "white_peace", "uncomplete_national_focus", "puppet =",
)

_SAFE_NEWS_BASES = frozenset({
    "applicable_positive_tag", "applicable_conditional",
    "applicable_unconditional", "unique_positive_tag_partial_trigger",
})


def _norm_effects(effects):
    return tuple(sorted(str(x).strip() for x in (effects or ()) if str(x).strip()))


def _brief_effects(effects, limit=4):
    return [" ".join(str(x).split())[:120] for x in (effects or ())[:limit] if " ".join(str(x).split())]


def _has_high_impact_effects(effects):
    joined = " ".join(str(x).lower() for x in (effects or ()))
    return any(kw in joined for kw in _HIGH_IMPACT_EVENT_EFFECT_KEYWORDS)


def _classify_single_event(ev, sel):
    """对单条待决事件做出确定性分类。"""
    eid = ev.get("event_id") or ev.get("id")
    ev_kind = str(ev.get("kind") or "country_event")
    base = {"event_id": eid, "kind": ev_kind, "title": ev.get("title")}
    if not isinstance(sel, dict):
        return {**base, "classification": "decisive", "reason": "uninspected"}
    if sel.get("unresolved_scope"):
        return {**base, "classification": "unresolved_scope", "reason": "unresolved_scope (never write; let 13-day timeout resolve)"}

    ev_opt_by_idx = {o["index"]: o for o in (ev.get("options") or ()) if isinstance(o, dict) and o.get("index") is not None}
    opts = sel.get("options") or []
    sel_by_idx = {o["index"]: o for o in opts if isinstance(o, dict) and o.get("index") is not None}
    app_true = [o for o in opts if o.get("applicable") is True]
    has_unknown = any(o.get("applicable") is None for o in opts)

    def _audit(idx_val):
        so, eo = sel_by_idx.get(idx_val) or {}, ev_opt_by_idx.get(idx_val) or {}
        oeffs = list(eo.get("effects") or ())
        return str(so.get("name") or eo.get("name") or "")[:80], _brief_effects(oeffs), oeffs

    rec_idx, rec_basis = sel.get("recommended"), sel.get("recommendation_basis")
    if ev_kind == "news_event" and not sel.get("recommendation_blocked") and rec_idx is not None and rec_basis in _SAFE_NEWS_BASES:
        rec_opt = sel_by_idx.get(rec_idx) or {}
        non_false_effs = [
            _norm_effects((ev_opt_by_idx.get(o["index"]) or {}).get("effects"))
            for o in opts if o.get("applicable") is not False and o.get("index") is not None
        ]
        if (rec_opt.get("applicable") is True or rec_basis == "unique_positive_tag_partial_trigger") and all(len(ef) == 0 for ef in non_false_effs):
            oname, obrief, _ = _audit(rec_idx)
            return {
                **base, "classification": "trivial_equivalent_news", "auto_index": rec_idx,
                "option_name": oname, "option_effects": obrief, "basis": rec_basis,
                "reason": "no-effect news_event (%s)" % rec_basis,
            }

    if sel.get("recommendation_blocked") or has_unknown:
        return {**base, "classification": "decisive", "reason": "options contain unevaluated triggers or blocked recommendation"}
    if len(app_true) == 1:
        idx_one = app_true[0]["index"]
        oname, obrief, oraw = _audit(idx_one)
        if ev_kind != "news_event" and _has_high_impact_effects(oraw):
            return {
                **base, "classification": "decisive", "applicable_count": 1,
                "option_name": oname, "option_effects": obrief,
                "reason": "single-option non-news event carries high-impact effects",
            }
        return {
            **base, "classification": "trivial_single_option", "auto_index": idx_one,
            "option_name": oname, "option_effects": obrief, "basis": "single_applicable",
            "reason": "only 1 applicable option",
        }
    if len(app_true) > 1 and ev_kind == "news_event":
        eff_map = {o["index"]: _norm_effects(o.get("effects")) for o in (ev.get("options") or ()) if o.get("index") is not None}
        if len({eff_map.get(o["index"], ()) for o in app_true}) <= 1:
            idx_pick = rec_idx if (rec_idx in {o["index"] for o in app_true}) else app_true[0]["index"]
            oname, obrief, _ = _audit(idx_pick)
            return {
                **base, "classification": "trivial_equivalent_news", "auto_index": idx_pick,
                "option_name": oname, "option_effects": obrief, "basis": "equivalent_news",
                "reason": "news_event with equivalent effects across all applicable options",
            }
    return {**base, "classification": "decisive", "applicable_count": len(app_true), "reason": "multiple distinct applicable options"}


def classify_pending_events(g, tag=None):
    """对当前所有待决事件进行纯只读分级：trivial_single / trivial_news / decisive / unresolved_scope。"""
    try:
        import events_win as _ew
        raw = _ew.open_events(g, with_db=True, lang="zh", deep=False)
        ev_list = raw.get("events") if isinstance(raw, dict) else (raw or [])
    except Exception:
        return []
    my_tag = str(tag or "GER").upper()
    out = []
    for ev in ev_list or ():
        eid = ev.get("event_id") or ev.get("id")
        if not eid:
            continue
        try:
            import events_win as _ew
            sel = _ew.select_option(g, event_id=eid, lang="zh", tag=my_tag, write=False)
        except Exception:
            sel = None
        out.append(_classify_single_event(ev, sel))
    return out


# ===================================================================== 内核熔断地板检查
def _check_war_cb_floors(g, st, ctx, prev_snap, cur_snap, triggers):
    if prev_snap and cur_snap:
        if "wargoals" in prev_snap and "wargoals" in cur_snap:
            fresh_wg = cur_snap["wargoals"] - prev_snap["wargoals"]
            if fresh_wg:
                triggers.append({"floor": "wargoal_or_cb", "detail": "CB ready: %s" % ", ".join("%s(%s)" % x for x in sorted(fresh_wg))})
        if "justifying" in prev_snap and "justifying" in cur_snap:
            cur_wg_t = {x[0] for x in (cur_snap.get("wargoals") or ())}
            cur_en = cur_snap.get("enemies") or frozenset()
            for tgt in sorted(prev_snap["justifying"] - cur_snap["justifying"]):
                if tgt not in cur_wg_t and tgt not in cur_en:
                    triggers.append({"floor": "wargoal_or_cb", "detail": "JUSTIFY_LOST against %s" % tgt})
                elif tgt in cur_wg_t:
                    triggers.append({"floor": "wargoal_or_cb", "detail": "justification completed -> CB ready: %s" % tgt})
        if "enemies" in prev_snap and "enemies" in cur_snap:
            new_war, end_war = cur_snap["enemies"] - prev_snap["enemies"], prev_snap["enemies"] - cur_snap["enemies"]
            if new_war:
                triggers.append({"floor": "war_or_peace", "detail": "WAR declared: %s" % ", ".join(sorted(new_war))})
            if end_war:
                triggers.append({"floor": "war_or_peace", "detail": "WAR ended: %s" % ", ".join(sorted(end_war))})
        if cur_snap.get("peace_open") and not prev_snap.get("peace_open"):
            triggers.append({"floor": "war_or_peace", "detail": "peace conference opened"})

    if ctx.get("at_war") and ctx.get("date_raw") is not None:
        try:
            from autopilot.reddots import engine as _rd_fc
            fc = _rd_fc._check_territory_loss(g, tag=ctx["tag"], date_raw=ctx.get("date_raw"), ring=st.setdefault("territory_ring", []))
            if fc and fc.get("triggered"):
                triggers.append({
                    "floor": "war_or_peace",
                    "detail": (
                        "FRONT_COLLAPSE: lost %d prov(s) in %dd (step -%d, now %d controlled provs) "
                        "-- inspect front_topology immediately before resuming"
                        % (int(fc["loss_7d"]), int(fc["window_days"]), int(fc["step_loss"]), int(fc["current_provs"]))
                    ),
                })
        except Exception as _exc:
            _diag_warn('autopilot\\orders\\kernel._check_war_cb_floors', _exc)
    elif not ctx.get("at_war"):
        st.setdefault("territory_ring", []).clear()


def _check_politics_and_time_floors(st, st_cfg, kf, ctx, triggers):
    reserve_pp = float((st_cfg.get("pp_policy") or {}).get("reserve_pp") or 0.0)
    cur_pp = float(ctx.get("political_power") or 0.0)
    prev_pp = st.get("last_pp")
    if reserve_pp > 0 and prev_pp is not None and float(prev_pp) >= reserve_pp and cur_pp < reserve_pp:
        triggers.append({"floor": "pp_reserve_breach", "detail": "PP dropped below reserve_pp (%.1f -> %.1f < %.1f)" % (float(prev_pp), cur_pp, reserve_pp)})

    known_ideo, cur_ideo = st.get("known_ruling_ideology"), ctx.get("ruling_ideology")
    if known_ideo and cur_ideo and cur_ideo != known_ideo:
        triggers.append({"floor": "external_law_or_regime_change", "detail": "ruling ideology changed externally: %s -> %s" % (known_ideo, cur_ideo)})
    cur_laws = _extract_core_laws(ctx.get("active_ideas"))
    for sl, old_k in (st.get("known_core_laws") or {}).items():
        new_k = cur_laws.get(sl)
        if new_k and new_k != old_k:
            triggers.append({"floor": "external_law_or_regime_change", "detail": "core law [%s] changed externally: %s -> %s" % (sl, old_k, new_k)})

    now_raw, start_raw = ctx.get("date_raw"), st.get("started_date_raw")
    hb_raw = st.get("last_heartbeat_date_raw") or start_raw
    if now_raw is not None and start_raw is not None:
        total_days = max(0.0, (int(now_raw) - int(start_raw)) / 24.0)
        if total_days >= float(kf["max_autopilot_days"]):
            triggers.append({
                "floor": "max_autopilot_days",
                "detail": "reached max_autopilot_days ceiling (%.1f / %d days) -- inspect state then call ack_autopilot(extend_max_days=true, reason=...) or set_standing_orders" % (total_days, kf["max_autopilot_days"]),
            })
    if now_raw is not None and hb_raw is not None:
        since_hb = max(0.0, (int(now_raw) - int(hb_raw)) / 24.0)
        if since_hb >= float(kf["heartbeat_days"]):
            triggers.append({
                "floor": "heartbeat_days",
                "detail": "mandatory heartbeat check-in (%.1f / %d days) -- if no changes needed, call ack_autopilot(reason=...) to resume" % (since_hb, kf["heartbeat_days"]),
            })
    if int(st.get("no_progress_streak") or 0) >= int(kf["no_progress_limit"]):
        triggers.append({
            "floor": "no_progress",
            "detail": "no progress for %d consecutive active ticks -- resolve blockage or call ack_autopilot(reason=...)" % int(st["no_progress_streak"]),
        })


def _check_extra_interrupts(st, st_cfg, ctx, triggers):
    fl_cfg = st_cfg.get("fuel") or {}
    if fl_cfg.get("wake_on_critical") and ctx.get("fuel") is not None:
        thresh = float(fl_cfg.get("critical_threshold") or 50.0)
        if float(ctx["fuel"]) <= thresh:
            triggers.append({"floor": "interrupt_extra:fuel_critical", "detail": "fuel critical (%.1f <= %.1f)" % (float(ctx["fuel"]), thresh)})

    ie = st_cfg.get("interrupts_extra") or {}
    cur_pp = float(ctx.get("political_power") or 0.0)
    raw_pp_cap = ie.get("on_pp_near_cap", 1500.0)
    if raw_pp_cap is not False:
        base_cap = 1500.0 if (raw_pp_cap is True or raw_pp_cap is None) else float(raw_pp_cap)
        if cur_pp < base_cap:
            st["pp_cap_warned_tier"] = 0.0
        else:
            tiers = sorted({t for t in (base_cap, 1800.0, 1950.0) if t >= base_cap - 1e-6})
            hit_tier = max((t for t in tiers if cur_pp >= t), default=0.0)
            if hit_tier > float(st.get("pp_cap_warned_tier") or 0.0):
                done_s, act_i = set(st.get("pp_agenda_done") or ()), set(ctx.get("active_ideas") or ())
                rem_ag = [x for x in ((st_cfg.get("pp_policy") or {}).get("agenda") or ()) if x.get("key") not in done_s and x.get("key") not in act_i]
                if (not rem_ag) or cur_pp >= 1800.0:
                    st["pp_cap_warned_tier"] = hit_tier
                    triggers.append({
                        "floor": "interrupt_extra:pp_near_cap",
                        "detail": "PP reached %.0f (>= %.0f / 2000 cap, pending_agenda=%d) -- inspect idea_catalog & decisions for advisors/companies/decisions or call ack_autopilot" % (cur_pp, hit_tier, len(rem_ag)),
                    })

    if ie.get("on_manpower_below") is not None and float(ctx.get("manpower") or 0.0) < float(ie["on_manpower_below"]):
        triggers.append({"floor": "interrupt_extra:manpower_low", "detail": "manpower %.0f < %s" % (float(ctx.get("manpower") or 0.0), ie["on_manpower_below"])})
    if ie.get("custom_when") is not None and eval_predicate(ie["custom_when"], ctx):
        triggers.append({"floor": "interrupt_extra:custom_when", "detail": "custom_when predicate became true"})


def check_kernel_floor(g, st, ctx=None, prev_snap=None, cur_snap=None):
    """检查不可关闭的 Kernel Floor 与 interrupts_extra；返回触发列表（非空即必须立即停表唤醒）。"""
    if not st or not st.get("active"):
        return []
    compiled = st["profile"]
    kf = compiled["kernel_floor"]
    ctx = ctx or collect_context(g, tag=compiled.get("tag"))
    ph_idx = int(st.get("current_phase_index") or 0)
    phases = compiled.get("phases") or []
    st_cfg = phases[ph_idx]["profile"] if 0 <= ph_idx < len(phases) else {}

    triggers = []
    _check_war_cb_floors(g, st, ctx, prev_snap, cur_snap, triggers)
    ev_strat = ((st_cfg.get("events") or {}).get("strategy") or {}).get("strategy", "auto_trivial")
    for ev in hook("classify_pending_events", classify_pending_events)(g, tag=ctx["tag"]):
        cls = ev["classification"]
        if cls == "decisive":
            triggers.append({"floor": "decisive_event", "event_id": ev["event_id"], "detail": "decisive event %s (%s)" % (ev["event_id"], ev.get("reason"))})
        elif ev_strat == "wake_all" and cls in ("trivial_single_option", "trivial_equivalent_news"):
            triggers.append({"floor": "decisive_event", "event_id": ev["event_id"], "detail": "event %s (events.strategy=wake_all)" % ev["event_id"]})
    _check_politics_and_time_floors(st, st_cfg, kf, ctx, triggers)
    _check_extra_interrupts(st, st_cfg, ctx, triggers)
    return triggers
