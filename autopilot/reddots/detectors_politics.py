# -*- coding: utf-8 -*-
"""政治 / 事件 / 决议 / 国策 / 科研 / PP 与经验溢流类红点检测器。"""
from __future__ import annotations
from autopilot._diag_util import warn_exc as _diag_warn

import time
from typing import Any, Dict, List, Set, Tuple

from .rules import (
    _LAST_FOCUS_CANDS,
    RedDotContext,
    _is_passive_unsolvable_mission,
    _make_item,
    _state_key,
    _tier_for,
)

_HEAVY_CONSCRIPTION = frozenset({
    "service_by_requirement",
    "all_adults_serve",
    "all_men_serve",
    "scraping_the_barrel",
})


def detect_peace_conference(ctx: RedDotContext) -> List[Dict[str, Any]]:
    import peacewin as _pw

    conf = _pw.live_conference_readonly(ctx.g)
    if not conf:
        return []
    return [_make_item(
        "PEACE_CONFERENCE",
        "检测到和平会议已开启（推钟已被引擎锁定）",
        {"conference_ptr": hex(int(conf)) if isinstance(conf, int) else str(conf)},
        [
            "hoi4_peace_status() 查看当前和会参与国、得分与出价状态",
            "hoi4_peace_options(loser='<战败国TAG>') 与 hoi4_peace_demands(loser='<战败国TAG>') 提交需求",
            "确认后调用 hoi4_peace_finish(action='done') 结束和会并恢复推钟",
        ],
        severity="strict",
        tier=1,
        signature="PEACE_CONFERENCE:open",
    )]


def _classify_event_row(ew: Any, g: Any, tag: str, row: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    eid = row["event_id"]
    try:
        inf = ew.info(eid, lang="zh", g=g, tag=tag) or {}
    except TypeError:
        inf = ew.info(eid, lang="zh") or {}
    if inf.get("ok"):
        try:
            opts = ew.applicable_options(eid, tag, lang="zh", g=g)
        except TypeError:
            opts = ew.applicable_options(eid, tag, lang="zh")
    else:
        opts = []
    kind = inf.get("kind") or "country_event"
    unresolved = bool(opts) and all(o.get("applicable") is None for o in opts)
    inf_opts = inf.get("options") or []
    is_flavor_news = kind == "news_event" and (
        len(opts) <= 1 or (bool(inf_opts) and all(not (io.get("effects") or io.get("effect")) for io in inf_opts))
    )
    entry = {
        "event_id": eid,
        "slot": row.get("slot"),
        "kind": kind,
        "title": inf.get("title") or eid,
        "options": [
            {"index": o["index"], "name": (o.get("name") or "")[:60], "applicable": o.get("applicable")}
            for o in opts[:6]
        ],
    }
    bucket = "news" if is_flavor_news else ("unresolved" if unresolved else "decisive")
    return bucket, entry


def detect_pending_events(ctx: RedDotContext) -> List[Dict[str, Any]]:
    import events_win as _ew

    try:
        pend = _ew.pending(ctx.g, only_player=True) or []
    except TypeError:
        pend = _ew.pending(ctx.g) or []
    buckets: Dict[str, List[Dict[str, Any]]] = {"decisive": [], "news": [], "unresolved": []}
    for row in pend:
        if row.get("event_id"):
            b, ent = _classify_event_row(_ew, ctx.g, ctx.tag, row)
            buckets[b].append(ent)

    items: List[Dict[str, Any]] = []
    if buckets["decisive"]:
        dec = buckets["decisive"]
        first = dec[0]
        items.append(_make_item(
            "PENDING_EVENT",
            "待决事件弹窗 (%d): %s" % (len(dec), first["title"]),
            {"count": len(dec), "events": dec[:5]},
            [
                "hoi4_event_info(event_id='%s') 查看详情与选项效果" % first["event_id"],
                "hoi4_select_event_option(event_id='%s', index=<选项序号>, write=True) 做出选择" % first["event_id"],
            ],
            severity="strict",
            tier=len(dec),
            signature="PENDING_EVENT:" + ",".join(sorted(x["event_id"] for x in dec)),
        ))
    fresh_news = [x for x in buckets["news"] if x["event_id"] not in ctx.state["seen_news_events"]]
    if fresh_news:
        ctx.state["seen_news_events"].update(x["event_id"] for x in fresh_news)
        items.append(_make_item(
            "NEWS_EVENT",
            "单按钮新闻事件 (%d): %s（可自然结算，不阻塞开表）" % (len(fresh_news), fresh_news[0]["title"]),
            {"count": len(fresh_news), "events": fresh_news[:3]},
            ["无需阻塞，13 天自动结算；也可调用 hoi4_select_event_option(write=True) 立即关闭"],
            severity="advisory",
            tier=len(fresh_news),
            signature="NEWS_EVENT:" + ",".join(sorted(x["event_id"] for x in fresh_news)),
        ))
    if buckets["unresolved"]:
        unr = buckets["unresolved"]
        items.append(_make_item(
            "EVENT_UNRESOLVED_SCOPE",
            "不可安全写回事件 (%d): %s（须等待 13 天自然超时，不阻塞）" % (len(unr), unr[0]["event_id"]),
            {"count": len(unr), "events": unr[:3]},
            ["切勿写入 unresolved_scope 事件，放行由引擎 13 天自动结算"],
            severity="advisory",
            tier=len(unr),
            signature="EVENT_UNRESOLVED:" + ",".join(sorted(x["event_id"] for x in unr)),
        ))
    return items


def detect_new_decisions(ctx: RedDotContext) -> List[Dict[str, Any]]:
    vis = ctx.g.decisions(ctx.tag, which="visible", rich=True) or []
    mine_vis = [d for d in vis if d.get("mine", True) and d.get("key")]
    cur_keys = {d["key"] for d in mine_vis}
    if not ctx.state["seen_decisions_init"]:
        ctx.state["seen_decisions"].update(cur_keys)
        ctx.state["seen_decisions_init"] = True
        return []
    fresh_keys = sorted(cur_keys - ctx.state["seen_decisions"])
    if not fresh_keys:
        return []
    by_k = {d["key"]: d for d in mine_vis}
    rows = [
        {
            "key": k,
            "title": by_k[k].get("title") or k,
            "category": by_k[k].get("category"),
            "cost_pp": by_k[k].get("cost_pp"),
            "days_mission_timeout": by_k[k].get("days_mission_timeout"),
        }
        for k in fresh_keys[:8]
    ]
    return [_make_item(
        "NEW_DECISION",
        "新出现本国可见决议 (%d): %s" % (len(fresh_keys), ", ".join(r["title"] for r in rows[:3])),
        {"count": len(fresh_keys), "decisions": rows},
        [
            "hoi4_select_decision(key='%s') 执行决议" % fresh_keys[0],
            "如暂不需要，调用 hoi4_ack_red_dot(code='NEW_DECISION', reason='...') 签收放行",
        ],
        severity="block",
        tier=len(fresh_keys),
        signature="NEW_DECISION:" + ",".join(fresh_keys),
    )]


def detect_active_missions(ctx: RedDotContext) -> List[Dict[str, Any]]:
    act = ctx.g.decisions(ctx.tag, which="active", rich=True) or []
    actionable, passive = [], []
    for d in act:
        if not (d.get("mine", True) and d.get("key") and d.get("days_mission_timeout")):
            continue
        row_m = {
            "key": d["key"],
            "title": d.get("title") or d["key"],
            "days_mission_timeout": d.get("days_mission_timeout"),
            "cost_pp": d.get("cost_pp"),
            "is_good": d.get("is_good"),
        }
        (passive if _is_passive_unsolvable_mission(d) else actionable).append(row_m)

    items: List[Dict[str, Any]] = []
    if actionable:
        max_to = max(int(m.get("days_mission_timeout") or 30) for m in actionable)
        items.append(_make_item(
            "ACTIVE_MISSION",
            "存在倒计时限时任务 (%d): %s" % (len(actionable), ", ".join(m["title"] for m in actionable[:3])),
            {"count": len(actionable), "max_timeout_days": max_to, "missions": actionable[:6]},
            [
                "hoi4_decisions(which='active') 核对限时任务要求并提前处理",
                "如已安排对策等待倒计时，调用 hoi4_ack_red_dot(code='ACTIVE_MISSION', reason='...') 签收（默认覆盖完整周期 %d 天）"
                % min(365, max(int(ctx.config["default_snooze_days"]), max_to)),
            ],
            severity="block",
            tier=len(actionable),
            signature="ACTIVE_MISSION:" + ",".join(sorted(m["key"] for m in actionable)),
        ))
    if passive:
        items.append(_make_item(
            "PASSIVE_MISSION",
            "常驻周期计时器 (%d): %s（不可手动完成，仅提醒不阻塞）" % (len(passive), ", ".join(m["title"] for m in passive[:3])),
            {"count": len(passive), "missions": passive[:6]},
            ["此类任务为周期自动结算机制（如 MEFO 账单），无需 ack，也不会阻塞推进"],
            severity="advisory",
            tier=len(passive),
            signature="PASSIVE_MISSION:" + ",".join(sorted(m["key"] for m in passive)),
        ))
    return items


def detect_focus(ctx: RedDotContext) -> List[Dict[str, Any]]:
    if ctx.g.current_focus():
        return []
    cands: List[Any] = []
    source = "none"
    has_selectable = True
    fk_key = _state_key(ctx.g)
    cached_sel = getattr(ctx.g, "_sel_cache", None)
    if cached_sel and isinstance(cached_sel, tuple) and len(cached_sel) >= 2 and isinstance(cached_sel[1], dict):
        sel_data = cached_sel[1]
        cands, source = list(sel_data.get("focuses") or [])[:8], "game_sel_cache"
        has_selectable = sel_data.get("count") != 0
    elif not ctx.fast and hasattr(ctx.g, "selectable_focuses"):
        try:
            sel_data = ctx.g.selectable_focuses(ctx.tag) or {}
            cands, source = list(sel_data.get("focuses") or [])[:8], "live_selectable_focuses"
            has_selectable = sel_data.get("count") != 0
        except Exception as _exc:
            _diag_warn('autopilot\\reddots\\detectors_politics.detect_focus', _exc)
    if cands:
        _LAST_FOCUS_CANDS[fk_key] = (time.time(), list(cands))
    elif fk_key in _LAST_FOCUS_CANDS and (time.time() - _LAST_FOCUS_CANDS[fk_key][0]) <= 60.0:
        cands, source = list(_LAST_FOCUS_CANDS[fk_key][1]), "recent_cache"
    if not has_selectable:
        return []
    return [_make_item(
        "NO_FOCUS",
        "当前无进行中国策（白白浪费每日国策进度）",
        {"candidates": cands, "candidates_source": source},
        ["hoi4_selectable_focuses() 查看可选国策", "hoi4_set_focus(key='<国策key>') 启动国策"],
        severity="strict",
        tier=1,
        signature="NO_FOCUS:1",
    )]


def detect_research(ctx: RedDotContext) -> List[Dict[str, Any]]:
    slots = ctx.g.research_slots() or []
    free_slots = [s.get("slot") for s in slots if not s.get("slot_busy")]
    if not free_slots:
        return []
    has_avail, cands = True, []
    if not ctx.fast and hasattr(ctx.g, "available_research"):
        try:
            ar = ctx.g.available_research(ctx.tag) or {}
            recs = ar.get("available") or ar.get("recommended") or []
            if isinstance(recs, list):
                has_avail = not (len(recs) == 0 and ar.get("count") == 0)
                cands = [
                    (x.get("id") or x.get("key") or x.get("name")) if isinstance(x, dict) else str(x)
                    for x in recs[:8]
                ]
        except Exception as _exc:
            _diag_warn('autopilot\\reddots\\detectors_politics.detect_research', _exc)
    if not has_avail:
        return []
    return [_make_item(
        "IDLE_RESEARCH",
        "存在 %d/%d 个空闲科研槽（槽位 %s）" % (len(free_slots), len(slots), free_slots),
        {"free_slots": free_slots, "total_slots": len(slots), "candidates": cands},
        ["hoi4_research_available() 查看可研科技", "hoi4_start_research(technology='<科技id>') 或 hoi4_housekeep() 自动补槽"],
        severity="strict",
        tier=len(free_slots),
        signature="IDLE_RESEARCH:%d" % len(free_slots),
        housekeepable=True,
    )]


def _count_pp_spends(ctx: RedDotContext) -> Tuple[Any, Any, bool]:
    if not hasattr(ctx.g, "idea_catalog"):
        return None, None, False
    cat = ctx.g.idea_catalog(ctx.tag, include_advisors=True, limit=300)
    if not isinstance(cat, dict) or not (cat.get("advisor_slots") or cat.get("items")):
        return None, None, False
    itms = cat.get("items") or ()
    adv_cnt = sum(
        1 for x in itms
        if x.get("kind") == "advisor" and not x.get("active") and x.get("available")
        and not x.get("slot_full") and not x.get("trigger_unverified") and not x.get("engine_rejected_today")
    )
    law_rank = getattr(ctx.g, "_LAW_RANK", None) or {}
    cur_rank: Dict[str, int] = {}
    for x in itms:
        if x.get("kind") == "law" and x.get("active") and law_rank.get(x.get("key")) is not None:
            sl = x.get("slot") or ""
            cur_rank[sl] = max(cur_rank.get(sl, -1), int(law_rank[x["key"]]))
    mp_attr = getattr(ctx.country, "manpower", None)
    try:
        mp_now = mp_attr() if callable(mp_attr) else mp_attr
    except Exception:
        mp_now = None
    if mp_now is None and hasattr(ctx.country, "summary"):
        mp_now = (ctx.country.summary() or {}).get("manpower")
    law_cnt = 0
    for x in itms:
        if x.get("kind") != "law" or x.get("active") or not x.get("available") or x.get("engine_rejected_today"):
            continue
        rk, sl = law_rank.get(x.get("key")), x.get("slot") or ""
        if rk is not None and sl in cur_rank and int(rk) <= cur_rank[sl]:
            continue
        if x.get("key") in _HEAVY_CONSCRIPTION and mp_now is not None and float(mp_now) >= 300000.0:
            continue
        law_cnt += 1
    return adv_cnt, law_cnt, (adv_cnt == 0 and law_cnt == 0)


def detect_pp_cap(ctx: RedDotContext) -> List[Dict[str, Any]]:
    pp = float(getattr(ctx.country, "political_power", 0.0) or 0.0)
    pp_tier = _tier_for(pp, ctx.config["pp_tiers"])
    if pp_tier is None:
        return []
    adv_cnt, law_cnt, no_spend = None, None, False
    try:
        adv_cnt, law_cnt, no_spend = _count_pp_spends(ctx)
    except Exception as _exc:
        _diag_warn('autopilot\\reddots\\detectors_politics.detect_pp_cap', _exc)
    detail: Dict[str, Any] = {"political_power": round(pp, 1), "tier": pp_tier}
    if adv_cnt is not None:
        detail.update(actionable_advisors=adv_cnt, actionable_laws=law_cnt, no_clear_spend=no_spend)
    acts = (
        [
            "当前已无可用可雇顾问且无可升级法案：可直接调用 ack_red_dot(code='PP_CAP', reason='说明暂无高收益PP消费项', snooze_days=30) 放行（不触发连续签收死锁）",
            "如需零星消费，可查看 hoi4_decisions() 确认是否有高价值决议",
        ]
        if no_spend
        else [
            "hoi4_ideas_available() 检查是否应切经济法案/征兵法/贸易法",
            "hoi4_advisors() 雇佣内阁顾问或总参谋部",
            "hoi4_decisions() 查看高价值决议",
        ]
    )
    return [_make_item(
        "PP_CAP",
        "政治点数达 %.0f（触发阈值 >= %d，避免堆积浪费）" % (pp, pp_tier),
        detail,
        acts,
        severity="block",
        tier=pp_tier,
        signature="PP_CAP:%d" % pp_tier,
    )]


def _locked_doctrine_services(g: Any, tag: str) -> Tuple[Set[str], Dict[str, Any]]:
    pid = getattr(getattr(g, "p", None), "pid", None)
    tag_u = str(tag or "").upper()
    locked: Set[str] = set()
    active_map: Dict[str, Any] = {}
    if hasattr(g, "active_grand_doctrines"):
        try:
            active_map = (g.active_grand_doctrines(tag) or {}).get("by_service") or {}
            locked.update(s for s, d in active_map.items() if d)
        except Exception:
            active_map = {}
    for lk in getattr(g, "_doctrine_service_locked", None) or ():
        if isinstance(lk, tuple) and len(lk) == 3 and lk[0] == pid and lk[1] == tag_u:
            locked.add(lk[2])
    for dk in getattr(g, "_doctrine_done", None) or ():
        if isinstance(dk, tuple) and len(dk) == 3 and dk[0] == pid and str(dk[1]).upper() == tag_u:
            dn = str(dk[2] or "").lower()
            if any(k in dn for k in ("fleet", "base_strike", "convoy", "trade_interdiction", "naval")):
                locked.add("navy")
            elif any(k in dn for k in ("battlefield_support", "operational_integrity", "strategic_destruction", "air")):
                locked.add("air")
            else:
                locked.add("army")
    return locked, active_map


def _main_infantry_upgraded(g: Any, tag: str) -> bool:
    try:
        import macros as _mc

        tpl, _ = _mc._pick_template_for_role(g, tag, "infantry")
        if not tpl:
            return False
        il = (_mc._read_template_comp(g, tpl, tag) or {}).get("line") or {}
        return int(il.get("infantry") or 0) >= 9 and int(il.get("artillery_brigade") or 0) >= 3
    except Exception:
        return False


def _xp_actions(svc: str, code: str, main_inf_ok: bool, doc_locked: Set[str]) -> List[str]:
    if svc == "army":
        acts = [
            "主力步兵已达 9步3炮：推荐用 design_equipment_preset(preset='med_tank_1940', dry_run=true) 设计/迭代坦克变体，或用 edit_template 微调装甲/防空连"
            if main_inf_ok
            else "推荐 1 步高收益方案：upgrade_template_preset(preset='inf_9_3', auto_rebalance=true, dry_run=true) 一键把主力步兵升为 9步3炮+工兵+炮支并自动从超储线挪厂！"
        ]
        if "army" not in doc_locked:
            acts.append("当前尚未解锁陆军大宗派，可用 unlock_doctrine(doctrine='<陆军学说>')（如 mobile_warfare / superior_firepower / grand_battleplan / mass_assault）")
        return acts
    preset = "dd_cheap_screen' / 'sub_raider_1940" if svc == "navy" else "fighter_1940_meta' / 'cas_1938"
    noun = "舰船" if svc == "navy" else "战机"
    doc_ex = "fleet_in_being / base_strike / convoy_raiding" if svc == "navy" else "battlefield_support / operational_integrity / strategic_destruction"
    acts = [f"推荐优先用 design_equipment_preset(preset='{preset}', dry_run=true) 或 design_equipment(...) 迭代{noun}变体消耗{'海军' if svc == 'navy' else '空军'}经验"]
    if svc not in doc_locked:
        acts.append(f"当前尚未解锁{'海军' if svc == 'navy' else '空军'}大宗派，可用 unlock_doctrine(doctrine='<{'海军' if svc == 'navy' else '空军'}学说>')（如 {doc_ex}）")
    acts.append("如确需蓄力设计，调用 ack_red_dot(code='%s', reason='说明具体目标', snooze_days=30)" % code)
    return acts


def detect_xp_caps(ctx: RedDotContext) -> List[Dict[str, Any]]:
    xp = getattr(ctx.country, "experience", None)
    if not isinstance(xp, dict):
        s = ctx.country.summary() if hasattr(ctx.country, "summary") else {}
        xp = s.get("experience") if isinstance(s, dict) else {}
    xp = xp or {}
    main_inf_ok = _main_infantry_upgraded(ctx.g, ctx.tag)
    doc_locked, active_docs = _locked_doctrine_services(ctx.g, ctx.tag)
    tiers_str = "/".join(str(int(t)) for t in ctx.config["xp_tiers"])
    items: List[Dict[str, Any]] = []
    for svc, code, label in (("army", "ARMY_XP_CAP", "陆军经验"), ("navy", "NAVY_XP_CAP", "海军经验"), ("air", "AIR_XP_CAP", "空军经验")):
        val = xp.get(svc)
        xt = _tier_for(val, ctx.config["xp_tiers"])
        if xt is None:
            continue
        det: Dict[str, Any] = {"service": svc, "xp": round(float(val), 1), "tier": xt, "tiers": list(ctx.config["xp_tiers"])}
        if active_docs.get(svc):
            det["active_doctrine"] = active_docs[svc]
        items.append(_make_item(
            code,
            "%s达 %.1f（>= %d，分档 %s，上限 500，建议及时消耗）" % (label, float(val), xt, tiers_str),
            det,
            _xp_actions(svc, code, main_inf_ok, doc_locked),
            severity="block",
            tier=xt,
            signature="%s:%d" % (code, xt),
        ))
    return items
