# -*- coding: utf-8 -*-
"""紧凑回合简报的数据采集、决议可见性过滤与快照对齐。"""
from __future__ import annotations

import time

from .brief_render import _render_brief_markdown
from .state_guards import (
    _estimate_tokens,
    _proc_start_ticks,
    _runner_attr,
    _safe_call,
    _window_guard,
    load_turn_state,
    reset_turn_state,
)


def _filter_visible_decisions(g, tag, rows):
    """统一过滤本国可见决议：剔除脚本 visible=False 及未运行的危机/被动计时任务模板。"""
    if not rows:
        return []
    running_keys = set()
    try:
        if hasattr(g, "decisions"):
            for rd in (g.decisions(tag, which="active", rich=False) or ()):
                if isinstance(rd, dict) and rd.get("key"):
                    running_keys.add(rd["key"])
    except Exception:
        running_keys = set()
    leg_d, leg_st_d = _safe_call(_make_legality_loader(g, tag), (None, None))
    return [d for d in rows if _decision_is_visible(d, running_keys, leg_d, leg_st_d)]


def _make_legality_loader(g, tag):
    def _load():
        import legality as _leg_dec
        return _leg_dec, _leg_dec._state(g, tag)
    return _load


def _decision_is_visible(d, running_keys, leg_d, leg_st_d):
    if not isinstance(d, dict):
        return False
    dk = d.get("key")
    if dk in running_keys:
        return True
    vis_txt = d.get("visible")
    if vis_txt and leg_d is not None and leg_st_d is not None:
        unk_d = []
        tri_d = leg_d._eval_tristate(vis_txt, leg_st_d, unk_d)
        if tri_d is False:
            return False
        if d.get("days_mission_timeout") and tri_d is None and any("has_country_flag" in str(u) for u in unk_d):
            return False
    if d.get("days_mission_timeout") and dk not in running_keys:
        avail_l = str(d.get("available") or "").lower()
        if (
            not avail_l
            or "always = no" in avail_l
            or "has_unsupported_economic_law" in avail_l
            or "has_naval_treaty_trigger" in avail_l
        ):
            return False
    return True


def _collect_events_compact(g, my_tag):
    """采集待处理事件（纯读 O(1)，附只读 applicable 评估）。"""
    events_compact = []
    events_total = 0
    try:
        import events_win
        ev_raw = events_win.open_events(g, with_db=True, lang="zh", deep=False)
        ev_list = ev_raw.get("events") if isinstance(ev_raw, dict) else (ev_raw or [])
        events_total = len(ev_list or [])
        for ev in (ev_list or [])[:5]:
            events_compact.append(_pack_event_item(g, events_win, ev, my_tag))
    except Exception:
        pass
    return events_compact, events_total


def _pack_event_item(g, events_win, ev, my_tag):
    eid = ev.get("event_id") or ev.get("id")
    app_by_idx = {}
    if eid:
        sel_ro = _safe_call(
            lambda _e=eid: events_win.select_option(
                g, event_id=_e, lang="zh", tag=my_tag or "GER", write=False
            ),
            None,
        )
        if isinstance(sel_ro, dict):
            for so in sel_ro.get("options") or []:
                if isinstance(so, dict) and so.get("index") is not None:
                    app_by_idx[so["index"]] = so.get("applicable")
    opts = []
    for o in (ev.get("options") or [])[:5]:
        idx = o.get("index")
        app = o.get("applicable") if "applicable" in o else app_by_idx.get(idx)
        opts.append({
            "index": idx,
            "name": o.get("name"),
            "label": o.get("text") or o.get("title") or o.get("name"),
            "applicable": app,
        })
    return {"id": eid, "title": ev.get("title") or ev.get("name"), "options": opts}


def _collect_war_info(g, my_tag):
    """采集战争状态与活跃地面战斗（纯读，绝不触发重扫描）。"""
    war_info = {"at_war": False, "enemies": [], "combats": []}
    try:
        import combat
        enemies = list(combat.enemy_tags(g, my_tag) or [])
        war_info["enemies"] = enemies
        war_info["at_war"] = bool(enemies)
        if enemies:
            recs = combat.combats(g, only_mine=True, me=my_tag) or []
            war_info["combats"] = [
                {
                    "province": r.get("province"),
                    "terrain": r.get("terrain"),
                    "us": r.get("us"),
                    "them": r.get("them"),
                    "bubble": r.get("bubble"),
                    "org_edge": r.get("org_edge"),
                    "stop_attack_hint": r.get("stop_attack_hint"),
                }
                for r in recs[:12]
            ]
    except Exception:
        pass
    return war_info


def _collect_wargoals_and_justifying(g, my_tag, enemies):
    """毫秒级只读采集 CB 与正当化进度。"""
    wargoals_brief, justifying_brief = [], []
    try:
        import diplomacy as _dip
        enemies_set = {str(x).upper() for x in (enemies or ())}
        non_decl = {str(my_tag or "").upper()}
        non_decl |= set(_safe_call(lambda: _dip.non_declarable_friendly_tags(g, tag=my_tag), ()) or ())
        wg_rows, wg_ok = _dip.country_wargoals_fast(g, tag=my_tag, valid_only=True)
        if wg_ok:
            for r in (wg_rows or []):
                tgt_t = str(r.get("target_tag") or "").upper()
                if tgt_t and tgt_t not in non_decl and tgt_t not in enemies_set:
                    wargoals_brief.append({
                        "target": tgt_t,
                        "wargoal": r.get("wargoal") or "wargoal",
                        "ptr": r.get("ptr"),
                    })
        for j in (_dip.justifying_fast(g, tag=my_tag) or []):
            jt = str(j.get("target") or "").upper()
            if not (jt and jt in non_decl):
                justifying_brief.append({
                    "target": j.get("target"),
                    "days_left": j.get("days_left"),
                    "eta_date": j.get("eta_date"),
                })
    except Exception:
        pass
    return wargoals_brief, justifying_brief


def _collect_candidates(g, my_tag, focus_info, research_slots, inc_focus, inc_res, timings):
    """条件展开可选国策与可选科技列表（仅当槽位空闲时采集）。"""
    _t = time.perf_counter()
    selectable_focuses = []
    if inc_focus and not focus_info.get("current"):
        sf = _safe_call(lambda: g.selectable_focuses(my_tag), None)
        if isinstance(sf, dict):
            selectable_focuses = sf.get("selectable") or sf.get("focuses") or []
        elif isinstance(sf, list):
            selectable_focuses = sf
    timings["selectable_focuses"] = round((time.perf_counter() - _t) * 1000.0, 2)

    _t = time.perf_counter()
    free_research = sum(1 for s in research_slots if not s.get("slot_busy"))
    research_candidates = []
    if inc_res and free_research > 0:
        def _fetch():
            if getattr(g, "_tech_by_name", None):
                return g.available_research(my_tag)
            try:
                return g.available_research(my_tag, wait_s=0)
            except TypeError:
                return g.available_research(my_tag)
        research_candidates = list((_safe_call(_fetch, None) or [])[:25])
    timings["research_candidates"] = round((time.perf_counter() - _t) * 1000.0, 2)
    return selectable_focuses, research_candidates


def _slim_country(g, my_tag, c_raw):
    """裁剪 country 冗余字段并补读纯内存 command_power（0 注入）。"""
    keep = (
        "tag", "name", "political_power", "political_power_daily",
        "command_power", "command_power_daily", "stability", "war_support",
        "world_tension", "manpower", "fuel", "experience",
    )
    slim = {k: c_raw.get(k) for k in keep if k in c_raw}
    if "command_power" not in slim:
        def _read_cp():
            import offsets_win as _ow
            off = getattr(_ow, "CO_COMMAND_POWER", 0x1F0)
            return g.p.i64(g._c(my_tag).ptr + off) / 1e5
        cp = _safe_call(_read_cp, None)
        if cp is not None and 0.0 <= cp <= 1000.0:
            slim["command_power"] = round(cp, 2)
    return slim


def _align_army_and_red_dots(g, my_tag, ov):
    """复核真实总师数、评估红点并对齐未编师口径，防快照撕裂。"""
    army_sum_live = dict(ov.get("army_summary") or {})
    try:
        _p_br = getattr(g, "p", None)
        if _p_br is not None and hasattr(_p_br, "u64") and hasattr(g, "_c"):
            from game import CO_ARMIES as _CO_ARMIES_BR, _count as _cnt_br
            _live_div_n = int(_cnt_br(_p_br, g._c(my_tag).ptr, _CO_ARMIES_BR))
            _ov_div_n = army_sum_live.get("total_divisions")
            if _ov_div_n is not None and _live_div_n != int(_ov_div_n):
                rs = getattr(g, "_read_scope", None)
                if isinstance(rs, dict):
                    for rk in list(rs.keys()):
                        if isinstance(rk, tuple) and rk and rk[0] in ("unassigned_divisions", "divisions"):
                            rs.pop(rk, None)
                army_sum_live["total_divisions"] = _live_div_n
                if hasattr(g, "unassigned_divisions"):
                    army_sum_live["unassigned_divisions"] = len(g.unassigned_divisions(my_tag) or ())
    except Exception:
        pass

    rd_eval = _safe_call(lambda: __import__("reddots").evaluate(g, fast=True), None)
    if isinstance(rd_eval, dict):
        for _it in (rd_eval.get("blocking") or []) + (rd_eval.get("acked") or []):
            if _it.get("code") == "UNASSIGNED_DIVS":
                _rd_un = (_it.get("detail") or {}).get("count")
                if _rd_un is not None and army_sum_live.get("unassigned_divisions") != int(_rd_un):
                    army_sum_live["unassigned_divisions"] = int(_rd_un)
                break
    return army_sum_live, rd_eval


def _collect_overlays(g, my_tag, ov, d_info, war_info, country_slim, wargoals_brief, justifying_brief, timings):
    """采集战略体检看板、自动驾驶状态、战区摘要与备战里程碑提醒。"""
    _t = time.perf_counter()
    health_board = None
    _cached_hb = getattr(g, "_last_overview_hb", None)
    if (
        isinstance(_cached_hb, tuple)
        and len(_cached_hb) == 3
        and _cached_hb[0] == my_tag
        and _cached_hb[2]
        and (time.monotonic() - float(_cached_hb[1])) < 2.0
    ):
        health_board = _cached_hb[2]
    else:
        health_board = _safe_call(lambda: __import__("macros").strategic_health_board(g, tag=my_tag), None)
    timings["health_board"] = round((time.perf_counter() - _t) * 1000.0, 2)

    _t = time.perf_counter()
    ap_raw = _safe_call(lambda: __import__("autopilot").status(g, tag=my_tag, journal_limit=6), None)
    ap_status = ap_raw if (isinstance(ap_raw, dict) and ap_raw.get("active")) else None
    timings["autopilot"] = round((time.perf_counter() - _t) * 1000.0, 2)

    _t = time.perf_counter()
    front_summary = None
    if war_info.get("at_war"):
        front_summary = _safe_call(
            lambda: __import__("front_topology").build_brief_front_summary(
                g, tag=my_tag, enemies=war_info.get("enemies")
            ),
            None,
        )
    timings["front_summary"] = round((time.perf_counter() - _t) * 1000.0, 2)

    _t = time.perf_counter()
    _brief_ctx = {
        "tag": my_tag,
        "date_raw": d_info.get("raw"),
        "date_ymd": (
            int(d_info.get("year") or 1936),
            int(d_info.get("month") or 1),
            int(d_info.get("day") or 1),
        ),
        "at_war": bool(war_info.get("at_war")),
        "enemies": war_info.get("enemies") or [],
        "divisions": (ov.get("army_summary") or {}).get("total_divisions"),
        "fuel": country_slim.get("fuel"),
    }
    advisories = _safe_call(
        lambda: __import__("milestones").evaluate_milestones(
            g, tag=my_tag, brief_ctx=_brief_ctx, wargoals=wargoals_brief, justifying=justifying_brief
        ),
        [],
    ) or []
    timings["milestones"] = round((time.perf_counter() - _t) * 1000.0, 2)
    return health_board, ap_status, front_summary, advisories


def _collect_resource_shortages(g, my_tag):
    """O(1) 读取引擎实时战略资源缺额（仅采信 engine_resource_manager 权威口径）。"""
    if not hasattr(g, "resources"):
        return {}
    try:
        res = g.resources(my_tag, include_trade=False, include_ledger=True)
    except TypeError:
        try:
            res = g.resources(my_tag, include_trade=False)
        except TypeError:
            res = _safe_call(lambda: g.resources(my_tag), None)
        except Exception:
            return {}
    except Exception:
        return {}
    if not isinstance(res, dict) or res.get("balance_source") != "engine_resource_manager":
        return {}
    raw = res.get("shortages")
    if not isinstance(raw, dict) or not raw:
        return {}
    ordered = sorted(
        ((str(k), round(float(v), 2)) for k, v in raw.items() if isinstance(v, (int, float)) and float(v) < 0.0),
        key=lambda kv: kv[1],
    )
    return dict(ordered)


def _assemble_brief_data(
    ov, d_info, my_tag, cur_pid, paused, win, t0, timings,
    rd_eval, health_board, ap_status, country_slim, army_sum_live,
    focus_info, selectable_focuses, research_slots, research_candidates,
    dec_mine, events_compact, events_total, war_info, front_summary,
    advisories, wargoals_brief, justifying_brief, memo, last_receipt, extra_inspect,
    resource_shortages=None,
):
    """组装结构化简报数据字典。"""
    cons_all = ov.get("construction") or []
    prod_all = ov.get("production") or []
    return {
        "meta": {
            "date": ov.get("date") or d_info.get("text"),
            "date_raw": d_info.get("raw"),
            "date_source": d_info.get("source"),
            "tag": my_tag,
            "pid": cur_pid,
            "paused": paused,
            "window": {
                "focused": win.get("focused"),
                "minimized": win.get("minimized"),
                "visible": win.get("visible"),
            } if isinstance(win, dict) else {},
            "elapsed_s": round(time.perf_counter() - t0, 3),
            "timings_ms": timings,
        },
        "red_dots": rd_eval, "health_board": health_board, "autopilot": ap_status,
        "alerts": list(ov.get("alerts") or []), "country": country_slim,
        "factories": ov.get("factories") or {}, "states_count": ov.get("states"),
        "resource_shortages": dict(resource_shortages or {}),
        "army": army_sum_live, "focus": focus_info,
        "selectable_focuses": selectable_focuses[:25],
        "selectable_focuses_total": len(selectable_focuses),
        "research": research_slots, "research_candidates": research_candidates,
        "construction": cons_all[:12], "construction_total": len(cons_all),
        "production": [
            {"index": p.get("index"), "equipment": p.get("equipment"),
             "factories": p.get("factories"), "class": p.get("class")}
            for p in prod_all[:16]
        ],
        "production_total": len(prod_all),
        "decisions_mine": dec_mine[:12], "decisions_mine_total": len(dec_mine),
        "events": events_compact, "events_total": events_total,
        "war": war_info, "front_summary": front_summary, "advisories": advisories,
        "wargoals": wargoals_brief, "justifying": justifying_brief,
        "memo": memo, "last_receipt": last_receipt, "extra_inspect": extra_inspect,
    }


def _resolve_focus_info(g, raw_focus, my_tag):
    """展开国策名称中的动态本地化宏（如 `[Root.GetRoyalTankRegimentName]` -> `皇家坦克团`）。"""
    focus_info = dict(raw_focus or {})
    nm = focus_info.get("name")
    if isinstance(nm, str) and "[" in nm and "]" in nm:
        try:
            from events_sub.loc_resolve import resolve_loc_text
            resolved = resolve_loc_text(nm, "zh", g=g, root_tag=my_tag)
            if resolved:
                focus_info["name"] = resolved
        except Exception as _e:
            import diag as _diag
            _diag.warn("compact.brief.resolve_focus_name", _e)
    return focus_info


def _build_turn_brief_body(
    g, tag=None, memo=None, last_receipt=None, extra_inspect=None,
    include_focus_candidates=True, include_research_candidates=True,
    include_data=False, reset_state=False,
):
    t0 = time.perf_counter()
    _timings = {}
    if reset_state:
        _runner_attr("reset_turn_state", reset_turn_state)()
    _t = time.perf_counter()
    ov = g.overview(tag)
    _timings["overview"] = round((time.perf_counter() - _t) * 1000.0, 2)
    d_info = _safe_call(lambda: g.date(), {}) or {}
    my_tag = tag or _safe_call(lambda: g.player_tag(), None) or (ov.get("country") or {}).get("tag")
    cur_pid = getattr(getattr(g, "p", None), "pid", None)
    paused = _safe_call(lambda: bool(__import__("session").is_paused(g)), None)
    _, _, win = _runner_attr("_window_guard", _window_guard)(g)

    persisted = _runner_attr("load_turn_state", load_turn_state)(
        pid=cur_pid, proc_start=_proc_start_ticks(cur_pid), tag=my_tag, date_raw=d_info.get("raw")
    )
    memo = persisted.get("memo") or "" if memo is None else memo
    last_receipt = persisted.get("last_receipt") or "" if last_receipt is None else last_receipt

    _t = time.perf_counter()
    events_compact, events_total = _collect_events_compact(g, my_tag)
    _timings["events"] = round((time.perf_counter() - _t) * 1000.0, 2)

    _t = time.perf_counter()
    war_info = _collect_war_info(g, my_tag)
    _timings["combat"] = round((time.perf_counter() - _t) * 1000.0, 2)

    _t = time.perf_counter()
    wargoals_brief, justifying_brief = _collect_wargoals_and_justifying(g, my_tag, war_info.get("enemies"))
    _timings["wargoals"] = round((time.perf_counter() - _t) * 1000.0, 2)

    focus_info = _resolve_focus_info(g, ov.get("focus"), my_tag)
    research_slots = ov.get("research") or []
    selectable_focuses, research_candidates = _collect_candidates(
        g, my_tag, focus_info, research_slots, include_focus_candidates, include_research_candidates, _timings
    )
    dec_mine = _filter_visible_decisions(
        g, my_tag,
        [d for d in ((ov.get("candidates") or {}).get("available_decisions") or [])
         if isinstance(d, dict) and d.get("mine", True)],
    )
    country_slim = _slim_country(g, my_tag, ov.get("country") or {})

    _t = time.perf_counter()
    army_sum_live, rd_eval = _align_army_and_red_dots(g, my_tag, ov)
    _timings["red_dots"] = round((time.perf_counter() - _t) * 1000.0, 2)

    health_board, ap_status, front_summary, advisories = _collect_overlays(
        g, my_tag, ov, d_info, war_info, country_slim, wargoals_brief, justifying_brief, _timings
    )
    resource_shortages = _collect_resource_shortages(g, my_tag)
    data = _assemble_brief_data(
        ov, d_info, my_tag, cur_pid, paused, win, t0, _timings,
        rd_eval, health_board, ap_status, country_slim, army_sum_live,
        focus_info, selectable_focuses, research_slots, research_candidates,
        dec_mine, events_compact, events_total, war_info, front_summary,
        advisories, wargoals_brief, justifying_brief, memo, last_receipt, extra_inspect,
        resource_shortages=resource_shortages,
    )
    _t = time.perf_counter()
    md = _render_brief_markdown(data)
    _timings["render"] = round((time.perf_counter() - _t) * 1000.0, 2)
    _timings["total"] = round((time.perf_counter() - t0) * 1000.0, 2)
    data["meta"]["elapsed_s"] = round(_timings["total"] / 1000.0, 3)
    out = {
        "ok": True, "markdown": md, "approx_tokens": _estimate_tokens(md),
        "elapsed_s": data["meta"]["elapsed_s"], "timings_ms": _timings,
    }
    if include_data:
        out["brief"] = data
    return out


def build_turn_brief(
    g, tag=None, memo=None, last_receipt=None, extra_inspect=None,
    include_focus_candidates=True, include_research_candidates=True,
    include_data=False, reset_state=False,
):
    """纯只读构建本回合紧凑简报（复用 enter_read_scope 共享单次只读缓存）。"""
    from api import enter_read_scope
    with enter_read_scope(g):
        return _build_turn_brief_body(
            g, tag=tag, memo=memo, last_receipt=last_receipt, extra_inspect=extra_inspect,
            include_focus_candidates=include_focus_candidates,
            include_research_candidates=include_research_candidates,
            include_data=include_data, reset_state=reset_state,
        )
