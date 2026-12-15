# -*- coding: utf-8 -*-
"""受限逃生舱（hoi4_inspect）主题注册表与全部 28 个深查处理器。"""
from __future__ import annotations

from .brief_collect import _filter_visible_decisions
from .specs import ALLOWED_INSPECT_TOPICS, MAX_INSPECT_QUERIES
from .state_guards import _runner_attr, _safe_call

TOPIC_HANDLERS = {}


def register_topic(name):
    """装饰器：将深查主题处理器注册到 TOPIC_HANDLERS。"""
    def _wrap(fn):
        TOPIC_HANDLERS[name] = fn
        return fn
    return _wrap


def _compact_staff_report(ind, arm, foc):
    """将三大参谋建议压缩为高密度决策摘要（~1 KB，相比原始 8.5 KB 节省 ~85%）。"""
    out = {"compact": True}
    if isinstance(ind, dict):
        prod = ind.get("production") or {}
        cons = ind.get("construction") or {}
        out["industry"] = {
            "at_war": ind.get("at_war"),
            "problems": ind.get("problems") or [],
            "mil_idle": prod.get("mil_idle"),
            "production_proposal": (prod.get("proposal") or [])[:4],
            "construction": {
                "civ_gap": cons.get("civ_gap"),
                "mil_gap": cons.get("mil_gap"),
                "queue_len": cons.get("queue_len"),
                "want": cons.get("want"),
                "skip": cons.get("skip"),
                "top_items": [
                    {"state": x.get("state"), "building": x.get("building"), "slots_free": x.get("slots_free")}
                    for x in (cons.get("items") or [])[:4]
                ],
            },
        }
    else:
        out["industry"] = ind
    if isinstance(arm, dict):
        out["army"] = {
            "divisions": arm.get("divisions"),
            "in_training": arm.get("in_training"),
            "cap": arm.get("cap"),
            "binding": arm.get("binding"),
            "problems": arm.get("problems") or [],
            "actions_summary": [
                {"action": a.get("action"), "count": a.get("count")}
                for a in (arm.get("actions") or [])[:4]
                if isinstance(a, dict)
            ],
        }
    else:
        out["army"] = arm
    if isinstance(foc, dict):
        out["focus"] = {
            "running": foc.get("running"),
            "action": foc.get("action"),
            "problems": foc.get("problems") or [],
        }
    else:
        out["focus"] = foc
    return out


# ===================================================================== 28 主题处理器
@register_topic("country")
def _t_country(g, q, tag):
    cs = g.country_stats(tag)
    if isinstance(cs, dict) and hasattr(g, "active_grand_doctrines"):
        ad = _safe_call(lambda: g.active_grand_doctrines(tag), None)
        if isinstance(ad, dict) and ad.get("ok"):
            cs = dict(cs)
            cs["active_doctrines"] = ad.get("by_service")
    return cs


def _enrich_event_row(g, events_win, ev, lang, my_tag):
    ev_copy = dict(ev)
    eid = ev.get("event_id") or ev.get("id")
    if not eid:
        return ev_copy
    sel_ro = _safe_call(
        lambda _e=eid: events_win.select_option(g, event_id=_e, lang=lang, tag=my_tag, write=False),
        None,
    )
    if not isinstance(sel_ro, dict):
        return ev_copy
    for k in ("recommended", "recommendation_basis", "recommendation_blocked",
              "auto_resolve_option", "unresolved_scope"):
        ev_copy[k] = sel_ro.get(k)
    ev_copy["auto_option"] = sel_ro.get("auto_resolve_option")
    if sel_ro.get("options"):
        orig_by_idx = {
            o.get("index"): dict(o)
            for o in (ev_copy.get("options") or ())
            if isinstance(o, dict) and o.get("index") is not None
        }
        merged = []
        for so in sel_ro["options"]:
            base_o = orig_by_idx.get(so.get("index"), {})
            base_o.update(so)
            merged.append(base_o)
        ev_copy["options"] = merged
    return ev_copy


@register_topic("events")
def _t_events(g, q, tag):
    import events_win
    lang = q.get("lang") or "zh"
    deep = bool(q.get("sweep") or q.get("deep"))
    res = events_win.open_events(g, with_db=True, lang=lang, deep=deep)
    if not isinstance(res, dict):
        return res
    my_tag = tag or _safe_call(lambda: g.player_tag(), None) or "GER"
    out_ev = dict(res)
    out_ev["events"] = [_enrich_event_row(g, events_win, ev, lang, my_tag) for ev in (res.get("events") or [])[:5]]
    return out_ev


@register_topic("selectable_focuses")
def _t_selectable_focuses(g, q, tag): return g.selectable_focuses(tag)


@register_topic("autopilot")
def _t_autopilot(g, q, tag): return __import__("autopilot").status(g, tag=tag, journal_limit=20)


@register_topic("strategy_catalog")
def _t_strategy_catalog(g, q, tag): return __import__("autopilot").strategy_catalog(domain=q.get("filter") or q.get("slot"))


@register_topic("health")
def _t_health(g, q, tag): return __import__("macros").strategic_health_board(g, tag=tag)


@register_topic("research_available")
def _t_research_available(g, q, tag):
    flt = str(q.get("filter") or "").lower()
    details = _safe_call(lambda: g.available_research_detailed(tag) or [], None) if hasattr(g, "available_research_detailed") else None
    if details is not None:
        if flt:
            details = [
                x for x in details
                if flt in str(x.get("key") or "").lower() or flt in str(x.get("category") or "").lower()
            ]
        return {"count": len(details), "technologies": [x["key"] for x in details][:40], "details": details[:40]}
    out = g.available_research(tag) or []
    if flt:
        out = [x for x in out if flt in str(x).lower()]
    return {"count": len(out), "technologies": out[:40]}


@register_topic("advisors")
def _t_advisors(g, q, tag):
    lim = max(1, min(300, int(q.get("limit") or 120)))
    if hasattr(g, "available_advisors"):
        rows = g.available_advisors(tag)
        return rows[:lim] if isinstance(rows, list) else rows
    if hasattr(g, "idea_catalog"):
        try:
            return g.idea_catalog(
                tag, slot=q.get("slot"), filter_text=q.get("filter") or "",
                include_advisors=True, limit=lim, advisors_first=True,
            )
        except TypeError:
            return g.idea_catalog(
                tag, slot=q.get("slot"), filter_text=q.get("filter") or "",
                include_advisors=True, limit=lim,
            )
    return g.politics(tag)


@register_topic("idea_catalog")
def _t_idea_catalog(g, q, tag):
    lim = max(1, min(300, int(q.get("limit") or 120)))
    if hasattr(g, "idea_catalog"):
        return g.idea_catalog(
            tag, slot=q.get("slot"), filter_text=q.get("filter") or "",
            include_advisors=True, limit=lim,
        )
    return g.politics(tag)


@register_topic("decisions")
def _t_decisions(g, q, tag):
    which = q.get("which") or "visible"
    rows = g.decisions(tag, which=which, rich=True) or []
    if q.get("mine_only", True):
        rows = [d for d in rows if isinstance(d, dict) and d.get("mine", True)]
    if which == "visible" and rows:
        rows = _filter_visible_decisions(g, tag, rows)
    return rows[:25]


@register_topic("armies")
def _t_armies(g, q, tag):
    arm = g.armies(tag)
    ogs = _safe_call(lambda: g.order_groups(tag), None)
    para = _safe_call(lambda: __import__("armyops_win").paratrooper_divisions(g, tag=tag), None)
    if isinstance(para, dict):
        by_og = {x["orders_group"].lower(): x for x in (para.get("by_army") or ())}
        og_rows = (
            ogs if isinstance(ogs, list)
            else (ogs.get("groups") or ogs.get("order_groups") or []) if isinstance(ogs, dict) else []
        )
        for row in og_rows:
            pm = by_og.get(str(row["ptr"]).lower()) if (isinstance(row, dict) and row.get("ptr")) else None
            if pm:
                row["paratrooper_count"] = pm["paratrooper_count"]
                row["paratroopers"] = pm["paratroopers"]
    out_arm = {"armies": arm, "order_groups": ogs}
    if isinstance(para, dict):
        out_arm["paratrooper_count"] = para.get("paratrooper_count", 0)
        out_arm["paratroopers"] = para.get("paratroopers") or []
    ar = _safe_call(lambda: __import__("divreserve").get_army_roles(g, tag=tag), None)
    if isinstance(ar, dict):
        out_arm["army_roles"] = ar.get("roles") or {}
        out_arm["spearhead_tasks"] = ar.get("spearhead_tasks") or []
    return out_arm


@register_topic("war_readiness")
def _t_war_readiness(g, q, tag):
    target = q.get("target")
    if not target:
        raise ValueError("war_readiness 需要参数 target（目标国家 tag）")
    return g.war_readiness_check(str(target).upper(), tag)


@register_topic("combat")
def _t_combat(g, q, tag):
    import combat
    recs = combat.combats(g, only_mine=not bool(q.get("all"))) or []
    return {"count": len(recs), "combats": recs[:20]}


@register_topic("front_topology")
def _t_front_topology(g, q, tag):
    import front_topology as _ft
    en_arg = q.get("enemy_tag") or q.get("target")
    return _ft.inspect_front_topology(
        g, tag=tag, enemy_tag=str(en_arg).upper() if en_arg else None,
        include_cuts=bool(q.get("include_cuts", True)),
        include_ports=bool(q.get("include_ports", True)),
        max_theatres=int(q.get("max_theatres") or 6),
    )


@register_topic("equipment_designer")
def _t_equipment_designer(g, q, tag):
    import variant_win as _vw
    return _vw.inspect_equipment_designer(
        g, tag=tag, category=q.get("category") or q.get("filter") or None,
        chassis=q.get("chassis") or None,
        include_obsolete=bool(q.get("include_obsolete", False)),
        include_modules=bool(q.get("include_modules", False)),
    )


@register_topic("intelligence")
def _t_intelligence(g, q, tag):
    import intel_win as _iw
    out_in = _iw.agency_status(g, tag=tag)
    if isinstance(out_in, dict):
        out_in["mission_types"] = sorted(_iw.OPERATIVE_MISSION_TYPES)
        out_in["known_operations"] = sorted(_iw.KNOWN_OPERATIONS)
        if bool(q.get("all") or q.get("full")):
            out_in["upgrade_catalog"] = _iw.agency_upgrade_catalog(g, tag=tag)
    return out_in


@register_topic("special_projects")
def _t_special_projects(g, q, tag):
    import projects_win as _pw
    return _pw.special_projects_status(
        g, tag=tag, project_limit=int(q.get("limit") or (128 if q.get("full") else 48))
    )


@register_topic("diplomatic_actions")
def _t_diplomatic_actions(g, q, tag):
    import cmdwin as _cw
    cat = _cw.diplomatic_actions_catalog()
    return {
        "ok": True, "count": len(cat), "actions": cat,
        "high_impact_actions": ["call_ally", "join_ally", "guarantee"],
        "note": "全部 19 项通用多态外交动作；对 call_ally/join_ally/guarantee 等高战略影响动作建议先传 dry_run=true 预检。",
    }


@register_topic("stockpile")
def _t_stockpile(g, q, tag): return g.equipment_stockpile(tag, limit=40)


@register_topic("resources")
def _t_resources(g, q, tag): return g.resources(tag)


@register_topic("state")
def _t_state(g, q, tag):
    sid = q.get("state") if q.get("state") is not None else q.get("state_id")
    if sid is None:
        raise ValueError("state 需要参数 state（或 state_id）")
    return g.state_detail(int(sid), tag)


@register_topic("peace")
def _t_peace(g, q, tag):
    import peacewin
    out = peacewin.summary(g)
    loser = q.get("loser")
    if loser and out.get("open"):
        lose_idx = g.country(str(loser).upper()).tag_id
        win_tag = q.get("winner")
        win_idx = g.country(str(win_tag).upper()).tag_id if win_tag else int(g.player_tag_id())
        with g:
            opts = peacewin.options(g, lose_idx, winner_idx=win_idx)
        if opts.get("ok"):
            opts["loser"] = str(loser).upper()
        out["options"] = opts
    return out


@register_topic("air")
def _t_air(g, q, tag): return g.air_wings(tag, limit=30)


@register_topic("navy")
def _t_navy(g, q, tag):
    import navalops_win
    fleets = navalops_win.naval_fleets(g, tag)
    out_nav = {"count": len(fleets), "fleets": fleets[:20]}
    tgt_inv = q.get("target") or q.get("enemy_tag")
    if tgt_inv and hasattr(g, "naval_invasion_targets"):
        inv = _safe_call(lambda: g.naval_invasion_targets(target_tag=str(tgt_inv).upper(), tag=tag, limit=30), None)
        if inv is not None:
            out_nav["naval_invasion_targets"] = inv
    return out_nav


@register_topic("paradrop_targets")
def _t_paradrop_targets(g, q, tag):
    og = q.get("orders_group") or q.get("army")
    if isinstance(og, str) and og.strip():
        og = int(og, 16) if og.strip().lower().startswith("0x") else int(og)
    src = q.get("source") if q.get("source") is not None else q.get("source_province")
    res_pt = g.paradrop_targets(
        orders_group=og, source_province=None if src is None else int(src),
        limit=int(q.get("limit") or 2000),
        target_tag=(q.get("target") or q.get("enemy_tag") or None), tag=tag,
    )
    if isinstance(res_pt, dict):
        try:
            import paradrop_sm as _psm_pt
            res_pt["paradrop_assault"] = _psm_pt.paradrop_assault_status(g, tag=tag)
            res_pt["coastal_assault"] = _psm_pt.coastal_assault_status(g, tag=tag)
        except Exception:
            pass
    return res_pt


@register_topic("garrison")
def _t_garrison(g, q, tag):
    import unitorders as _uo
    tgt = str(q.get("target") or q.get("tag") or tag).upper()
    pres = _uo.enemy_presence(g, [tgt]) or {}
    want = q.get("filter")
    pids = None
    if want:
        pids = {
            int(tok.strip())
            for tok in str(want).replace(";", ",").replace(" ", ",").split(",")
            if tok.strip().isdigit()
        }
    if pids:
        pres = {k: v for k, v in pres.items() if int(k) in pids}
    rows = sorted(pres.items(), key=lambda kv: (-int(kv[1].get("divisions") or 0), int(kv[0])))
    return {
        "ok": True,
        "tag": tgt,
        "provinces_with_divisions": len(rows),
        "total_divisions_counted": sum(int(v.get("divisions") or 0) for _, v in rows),
        "filter_provinces": sorted(pids) if pids else None,
        "presence": [
            {
                "province": int(k),
                "divisions": int(v.get("divisions") or 0),
                "org": round(float(v.get("org") or 0.0), 1),
                "hp": round(float(v.get("hp") or 0.0), 1),
            }
            for k, v in rows[:240]
        ],
        "note": "只读：CArmy+prov 指针 + fastmem 批量读；divisions=该省当前驻留师数，org/hp 为合计。",
    }


@register_topic("staff")
def _t_staff(g, q, tag):
    import staff_army, staff_focus, staff_industry
    ind = _safe_call(lambda: staff_industry.plan(g, tag))
    arm = _safe_call(lambda: staff_army.plan(g, tag))
    foc = _safe_call(lambda: staff_focus.plan(g, tag))
    if not (bool(q.get("compact", True)) and not bool(q.get("full", False))):
        return {"industry": ind, "army": arm, "focus": foc}
    return _compact_staff_report(ind, arm, foc)


def _count_template_divisions(g, tag):
    """纯只读统计每个模板的在场师数与引擎权威可伞降师数。"""
    using_cnt, para_cnt = {}, {}
    try:
        import armyops_win as _aw_t
        import divreserve as _dr_t
        from game import CO_ARMIES as _CO_ARMIES, _arr as _arr_t
        co_t = g._c(tag) if hasattr(g, "_c") else g.country(tag)
        p_t = getattr(g, "p", None)
        if co_t is not None and p_t is not None:
            for d_ptr in (_arr_t(p_t, co_t.ptr, _CO_ARMIES) or ()):
                ref_ptr = _safe_call(lambda _dp=d_ptr: int(p_t.u64(int(_dp) + _dr_t.CDIV_TEMPLATE) or 0), 0)
                if not ref_ptr:
                    continue
                k_hex = hex(ref_ptr).lower()
                using_cnt[k_hex] = using_cnt.get(k_hex, 0) + 1
                if _aw_t.can_division_paradrop(p_t, int(d_ptr)) is True:
                    para_cnt[k_hex] = para_cnt.get(k_hex, 0) + 1
    except Exception:
        pass
    return using_cnt, para_cnt


@register_topic("templates")
def _t_templates(g, q, tag):
    only_arg = q.get("template") if q.get("template") is not None else q.get("name")
    flt = str(q.get("filter") or "").strip().lower()
    rows = list(g.template_composition(tag, only_arg) or [])
    if flt:
        rows = [r for r in rows if isinstance(r, dict) and flt in str(r.get("name") or "").lower()]
    using_cnt, para_cnt = _count_template_divisions(g, tag)
    enriched = []
    for r in rows:
        item = dict(r) if isinstance(r, dict) else {"raw": r}
        if isinstance(r, dict):
            line_map = dict(item.get("line") or {}) if isinstance(item.get("line"), dict) else {}
            item["line"] = line_map
            if not item.get("battalions"):
                item["battalions"] = dict(line_map)
            item["battalion_count"] = sum(int(v or 0) for v in line_map.values())
            if r.get("ptr") and using_cnt:
                kp = str(r["ptr"]).lower()
                item["divisions_using"] = using_cnt.get(kp, 0)
                item["paradrop_capable_divisions"] = para_cnt.get(kp, 0)
        enriched.append(item)
    return {"ok": True, "tag": tag, "count": len(enriched), "templates": enriched}


def _run_inspect_one(g, topic, q, tag):
    """按注册表分发单条深查主题。"""
    fn = TOPIC_HANDLERS.get(topic)
    if fn is None:
        raise ValueError("unknown topic: %s" % topic)
    return fn(g, q, tag)


def inspect_topics(g, queries, max_queries=MAX_INSPECT_QUERIES, tag=None):
    """按需只读深查（每回合最多 1 次调用，单次最多 3 条声明式查询）。"""
    if not isinstance(queries, list) or not queries:
        return {"ok": False, "error": "queries 必须是非空列表，每项含 topic"}
    truncated = len(queries) > max_queries
    results = []
    run_one = _runner_attr("_run_inspect_one", _run_inspect_one)
    for q in queries[:max_queries]:
        if not isinstance(q, dict) or not q.get("topic"):
            results.append({"ok": False, "error": "查询项缺少 topic", "query": q})
            continue
        topic = str(q["topic"]).strip().lower()
        if topic not in ALLOWED_INSPECT_TOPICS:
            results.append({
                "ok": False, "topic": topic,
                "error": "不支持的 topic；允许值: " + ", ".join(sorted(ALLOWED_INSPECT_TOPICS)),
            })
            continue
        try:
            res = run_one(g, topic, q, q.get("tag") or tag)
            results.append({"ok": True, "topic": topic, "data": res})
        except Exception as e:
            results.append({"ok": False, "topic": topic, "error": repr(e)})
    return {"ok": True, "truncated": truncated, "count": len(results), "results": results}
