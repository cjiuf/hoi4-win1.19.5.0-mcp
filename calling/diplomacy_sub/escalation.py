# -*- coding: utf-8 -*-
"""边境驻军检测与宣战前多级外交连锁推演（阵营、保独、宗主/附庸与空防体检）。"""
from __future__ import annotations

import sys

import offsets as O
from session_state import make_facade_hook as _mk_facade_hook
dip_hook = _mk_facade_hook(("diplomacy", "calling.diplomacy"))
from diplomacy_sub.factions_relations import all_factions, country_relations


def _quick_division_count(g, tag):
    """O(1) 读取某国当前陆军师数量（绝不走深扫，避免拖慢宣战预检）。"""
    tag = str(tag).upper()
    custom = getattr(g, "_mock_div_counts", None)
    if isinstance(custom, dict) and tag in custom:
        return int(custom[tag])
    try:
        from domains._shared import _count, CO_ARMIES
        return max(0, int(_count(g.p, g.country(tag).ptr, CO_ARMIES)))
    except Exception:
        try:
            return int((g.divisions(tag, limit=1, deep=False) or {}).get("count") or 0)
        except Exception:
            return 0


def _quick_majors(g):
    """O(1) 读取主要国家 TAG 集合（兼容仅提供 g.countries() 的离线桩）。"""
    custom = getattr(g, "_mock_majors", None)
    if custom is not None:
        return {str(x).upper() for x in custom}
    out = set()
    try:
        from domains._shared import _arr
        maj_ptrs = list(_arr(g.p, g.gamestate, O.GS_MAJORS) or ())
        if hasattr(g, "country_by_ptr"):
            for ptr in maj_ptrs:
                cc = g.country_by_ptr(ptr)
                if cc and getattr(cc, "tag", None):
                    out.add(str(cc.tag).upper())
        if not out and maj_ptrs and hasattr(g, "countries"):
            ptr_set = set(maj_ptrs)
            for cc in (g.countries() or ()):
                if getattr(cc, "ptr", None) in ptr_set and getattr(cc, "tag", None):
                    out.add(str(cc.tag).upper())
    except Exception as exc:
        import diag as _diag
        _diag.warn("diplomacy.escalation.quick_majors", exc)
    return out


def _load_border_map(g):
    """一次性读取全省控制者表、陆地邻接表与省份类型表。"""
    try:
        import mapdata
        owners = mapdata.province_controller_map(g) or {}
        if not owners:
            owners, _ = mapdata.province_owner_map(g)
        adj = mapdata.build_adjacency()
        _, ptype = mapdata.load_definitions()
        return owners, adj, ptype
    except Exception:
        return {}, {}, {}


def _find_border_provinces_by_tag(me_tag, tags, owners, adj, ptype):
    """按目标国家聚合所有与对方陆路接壤的我方控制省份集合。"""
    tset = set(tags)
    border_by_tag = {t: set() for t in tags}
    for prov, own in owners.items():
        if own != me_tag or (ptype and ptype.get(prov) != "land"):
            continue
        for nb in adj.get(prov) or ():
            if ptype and ptype.get(nb) != "land":
                continue
            nb_own = owners.get(nb)
            if nb_own in tset:
                border_by_tag[nb_own].add(prov)
    return border_by_tag


def _read_my_division_provinces(g, me_tag):
    """一次性读取我方所有陆军师当前所在省份 ID 列表。"""
    my_provs = []
    try:
        import divenum
        import unitorders
        for a in (divenum.armies(g, me_tag).get("armies") or []):
            try:
                pv = unitorders.province_of(g, a)
                if pv is not None:
                    my_provs.append(pv)
            except Exception:
                continue
    except Exception:
        return []
    return my_provs


def _read_armed_front_handles(g, me_tag, aw, ao):
    """收集我方所有已有分配兵力的 type-2 原生前线所指向的 front_handle 集合。"""
    co = g.country(me_tag)
    ogs = [og for og in ao.orders_groups(g, co) if not g.p.u8(og + aw.OG_IS_GROUP)]
    armed_handles = set()
    for og in ogs:
        try:
            for o in aw.orders(g, og):
                if o.get("type") == 2 and int(o.get("assigned_divisions") or 0) > 0:
                    rf = tuple(int(x) for x in (o.get("root_front") or ()))
                    if rf:
                        armed_handles.add(rf)
        except Exception:
            continue
    return armed_handles


def _detect_front_ok_tags(g, me_tag, touching):
    """在 Windows 上检测我方已对哪些接壤国画出了带兵力的原生前线。"""
    if sys.platform != "win32":
        return set()
    front_ok_tags = set()
    try:
        import armyops as _ao
        import armyops_win as _aw
        armed_handles = _read_armed_front_handles(g, me_tag, _aw, _ao)
        if not armed_handles:
            return front_ok_tags
        for t in touching:
            try:
                segs = _aw.fronts_towards(g, t, me_tag)
                facing = {tuple(int(x) for x in s["front_handle"]) for s in segs}
                if facing & armed_handles:
                    front_ok_tags.add(t)
            except Exception:
                continue
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('diplomacy_sub.escalation._detect_front_ok_tags', _diag_e)
    return front_ok_tags


def _border_exposure_for_tags(g, me_tag, tags):
    """一次性计算我方对多个国家的接壤省数、当前边境驻军数与是否存在原生前线。"""
    me_tag = str(me_tag).upper()
    tags = [str(t).upper() for t in tags if t]
    if not tags:
        return {}
    custom = getattr(g, "_mock_border_exposure", None)
    if callable(custom):
        return custom(me_tag, tags)

    owners, adj, ptype = _load_border_map(g)
    if not owners or not adj:
        return {}
    border_by_tag = _find_border_provinces_by_tag(me_tag, tags, owners, adj, ptype)
    touching = [t for t in tags if border_by_tag[t]]
    if not touching:
        return {}

    my_provs = _read_my_division_provinces(g, me_tag)
    front_ok_tags = _detect_front_ok_tags(g, me_tag, touching)
    return {
        t: {
            "tag": t,
            "border_provinces": len(border_by_tag[t]),
            "border_province_ids": sorted(border_by_tag[t]),
            "divisions_on_border": sum(1 for pv in my_provs if pv in border_by_tag[t]),
            "has_front_line": t in front_ok_tags,
        }
        for t in touching
    }


def divisions_on_border(g, target_tag, me_tag=None):
    """统一权威边境驻军查询（与 war_readiness / co_belligerent_borders / deploy_to_border 同口径）。"""
    me = str(me_tag or g.player_tag()).upper()
    tgt = str(target_tag).upper()
    row = dip_hook("_border_exposure_for_tags", _border_exposure_for_tags)(g, me, [tgt]).get(tgt)
    if not row:
        return {
            "own_tag": me, "enemy_tag": tgt, "border_provinces": 0,
            "border_sample": [], "divisions_on_border": 0, "has_front_line": False,
        }
    b_ids = row.get("border_province_ids") or []
    return {
        "own_tag": me,
        "enemy_tag": tgt,
        "border_provinces": int(row.get("border_provinces") or len(b_ids)),
        "border_sample": b_ids[:16],
        "divisions_on_border": int(row.get("divisions_on_border") or 0),
        "has_front_line": bool(row.get("has_front_line")),
    }


def _build_forecast_context(g):
    """构建宣战推演一次性上下文缓存，返回带缓存的 country_relations 查询器。"""
    factions_by_tag = {}
    for fac in dip_hook("all_factions", all_factions)(g):
        for m in fac.get("members") or []:
            factions_by_tag[str(m).upper()] = fac
    try:
        import combat
        id2tag = combat._country_id_map(g) if getattr(g, "p", None) is not None else {}
    except Exception:
        id2tag = {}

    rel_cache = {}
    rel_impl = dip_hook("country_relations", country_relations)

    def _rel(t):
        tu = str(t).upper()
        if tu not in rel_cache:
            rel_cache[tu] = rel_impl(g, tu, _id2tag=id2tag, _factions_by_tag=factions_by_tag)
        return rel_cache[tu]

    return _rel


def _evaluate_diplomatic_blockers(me, tgt, me_rel):
    """检查基础外交硬拦条件与互不侵犯条约预警。"""
    blockers, warnings = [], []
    if tgt == me:
        blockers.append("cannot declare war on yourself (%s)" % me)
        return blockers, warnings
    me_fac = me_rel.get("faction")
    me_fac_members = set(me_fac.get("members") or []) if me_fac else set()
    if tgt in set(me_rel.get("at_war_with") or []):
        blockers.append("already at war with %s" % tgt)
    if me_fac and tgt in me_fac_members:
        blockers.append(
            "%s is in your own faction (%s) -- cannot declare war on a faction ally"
            % (tgt, me_fac.get("name") or me_fac.get("leader"))
        )
    if tgt in set(me_rel.get("subjects") or []):
        blockers.append("%s is your subject -- cannot declare war on your own puppet" % tgt)
    if me_rel.get("overlord") and tgt == me_rel.get("overlord"):
        blockers.append("%s is your overlord -- cannot declare war directly" % tgt)
    if tgt in set(me_rel.get("non_aggression_pacts") or []):
        warnings.append(
            "active non-aggression pact with %s -- engine usually refuses declaration until cancelled" % tgt
        )
    return blockers, warnings


def _register_cb(cb_map, friendly_side, ctag, reason, certainty="likely"):
    """登记单个潜在参战国及参战原因，自动过滤友方阵营并合并确定性等级。"""
    cu = str(ctag).upper()
    if not cu or cu in friendly_side:
        return
    row = cb_map.get(cu)
    if row is None:
        cb_map[cu] = {"tag": cu, "reasons": [reason], "certainty": certainty}
        return
    if reason not in row["reasons"]:
        row["reasons"].append(reason)
    if certainty == "certain":
        row["certainty"] = "certain"


def _expand_seed_allies(seed, role, tgt, rel_fn, add_cb):
    """展开单个保独国或宗主国背后的阵营成员、盟友附庸与直属附庸。"""
    s_rel = rel_fn(seed)
    s_fac = s_rel.get("faction")
    if s_fac:
        sf_name = s_fac.get("name") or s_fac.get("leader") or "faction"
        for m in s_fac.get("members") or []:
            if m == seed or m == tgt:
                continue
            add_cb(m, "faction_ally_of_%s(%s:%s)" % (role, seed, sf_name), certainty="likely")
            for msub in rel_fn(m).get("subjects") or []:
                add_cb(msub, "subject_of_ally(%s)" % m, certainty="likely")
    for ssub in s_rel.get("subjects") or []:
        add_cb(ssub, "subject_of_%s(%s)" % (role, seed), certainty="likely")


def _collect_guarantors(me, tgt, raw_guarantors, me_fac_members, me_subjects, me_overlord, warnings, add_cb):
    """区分自身保独、友方冲突保独与敌对激活保独国。"""
    active_guarantors, conflicting_guarantors = [], []
    for gr in raw_guarantors:
        if gr == me:
            warnings.append("you are currently guaranteeing %s yourself" % tgt)
            continue
        if gr in me_fac_members or gr in me_subjects or gr == me_overlord:
            conflicting_guarantors.append(gr)
            continue
        active_guarantors.append(gr)
        add_cb(gr, "guarantees(%s)" % tgt, certainty="likely")
    return active_guarantors, conflicting_guarantors


def _expand_target_direct_links(tgt, tgt_rel, friendly_side, rel_fn, add_cb):
    """展开目标国自身阵营成员、直属宗主/附庸以及同阵营盟友的附庸。"""
    tgt_fac = tgt_rel.get("faction")
    if tgt_fac:
        fname = tgt_fac.get("name") or tgt_fac.get("leader") or "faction"
        for m in tgt_fac.get("members") or []:
            if m != tgt:
                add_cb(m, "same_faction(%s)" % fname, certainty="certain")
                if m not in friendly_side:
                    for msub in rel_fn(m).get("subjects") or []:
                        add_cb(msub, "subject_of_faction_ally(%s)" % m, certainty="likely")
    tgt_overlord = tgt_rel.get("overlord")
    if tgt_overlord:
        add_cb(tgt_overlord, "overlord_of(%s)" % tgt, certainty="certain")
    for sub in tgt_rel.get("subjects") or []:
        add_cb(sub, "subject_of(%s)" % tgt, certainty="certain")


def _expand_co_belligerents(me, tgt, me_rel, tgt_rel, rel_fn, warnings):
    """推演目标国阵营、宗主/附庸、保独及二级连锁参战国映射。"""
    me_fac = me_rel.get("faction")
    me_fac_members = set(me_fac.get("members") or []) if me_fac else set()
    me_subjects = set(me_rel.get("subjects") or [])
    me_overlord = me_rel.get("overlord")
    friendly_side = {me, tgt} | me_fac_members | me_subjects
    if me_overlord:
        friendly_side.add(me_overlord)

    cb_map = {}

    def _add_cb(ctag, reason, certainty="likely"):
        _register_cb(cb_map, friendly_side, ctag, reason, certainty=certainty)

    _expand_target_direct_links(tgt, tgt_rel, friendly_side, rel_fn, _add_cb)
    raw_guarantors = list(tgt_rel.get("guaranteed_by") or [])
    active_guarantors, conflicting_guarantors = _collect_guarantors(
        me, tgt, raw_guarantors, me_fac_members, me_subjects, me_overlord, warnings, _add_cb
    )
    tgt_overlord = tgt_rel.get("overlord")
    if tgt_overlord and tgt_overlord not in friendly_side:
        _expand_seed_allies(tgt_overlord, "overlord", tgt, rel_fn, _add_cb)
    for gr in active_guarantors:
        _expand_seed_allies(gr, "guarantor", tgt, rel_fn, _add_cb)
    return cb_map, active_guarantors, raw_guarantors, conflicting_guarantors


def _summarize_co_belligerent_forces(g, cb_map, me_enemies, majors):
    """统计潜在参战国的陆军师数、主要国家身份与已交战状态，并按威胁度排序。"""
    div_fn = dip_hook("_quick_division_count", _quick_division_count)
    co_details, new_cb_tags = [], []
    cb_total_divs, new_cb_divs = 0, 0
    for cu, info in sorted(cb_map.items()):
        divs = div_fn(g, cu)
        already = cu in me_enemies
        info["divisions"], info["is_major"], info["already_at_war"] = divs, (cu in majors), already
        cb_total_divs += divs
        if not already:
            new_cb_tags.append(cu)
            new_cb_divs += divs
        co_details.append(info)
    co_details.sort(key=lambda r: (bool(r["already_at_war"]), not r["is_major"], -r["divisions"], r["tag"]))
    return co_details, cb_total_divs, new_cb_divs, new_cb_tags


def _classify_border_status(on_b, bprovs, has_fl, edivs):
    """判定单条潜在参战国边境的布防等级（undefended / thin / defended）。"""
    if on_b == 0:
        return "undefended"
    if (not has_fl and edivs >= 10) or on_b < max(1, bprovs // 2):
        return "thin"
    return "defended"


def _evaluate_co_belligerent_borders(g, me, co_details):
    """一次性体检所有接壤潜在参战国的边境布防并筛选高危空防/薄弱防线。"""
    exposure = dip_hook("_border_exposure_for_tags", _border_exposure_for_tags)(
        g, me, [r["tag"] for r in co_details]
    )
    border_rows, undefended_new_major, thin_new_borders = [], [], []
    for row in co_details:
        ex = exposure.get(row["tag"])
        if not ex:
            continue
        bprovs = int(ex.get("border_provinces") or 0)
        on_b = int(ex.get("divisions_on_border") or 0)
        has_fl = bool(ex.get("has_front_line"))
        edivs = int(row.get("divisions") or 0)
        status = _classify_border_status(on_b, bprovs, has_fl, edivs)
        entry = {
            "tag": row["tag"], "border_provinces": bprovs, "divisions_on_border": on_b,
            "enemy_divisions": edivs, "is_major": bool(row.get("is_major")),
            "has_front_line": has_fl, "already_at_war": bool(row.get("already_at_war")),
            "reasons": list(row.get("reasons") or []), "status": status,
        }
        border_rows.append(entry)
        if entry["already_at_war"]:
            continue
        is_threat = edivs >= 5 or entry["is_major"]
        if on_b == 0 and bprovs >= 3 and is_threat:
            undefended_new_major.append(entry)
        elif status in ("undefended", "thin") and (is_threat or bprovs >= 3):
            thin_new_borders.append(entry)
    return exposure, border_rows, undefended_new_major, thin_new_borders


def _append_escalation_warnings(warnings, me, tgt, tgt_divs, cb_total_divs,
                                co_details, new_cb_tags, conflicting_guarantors,
                                thin_new_borders):
    """生成面向决策层的可读外交连锁与边境空防预警文本。"""
    if conflicting_guarantors:
        warnings.append(
            "your ally/subject %s also guarantees %s" % (", ".join(sorted(conflicting_guarantors)), tgt)
        )
    if new_cb_tags:
        top_names = [
            "%s(%d divs)" % (r["tag"], r["divisions"]) if r["divisions"] else r["tag"]
            for r in co_details if not r["already_at_war"]
        ][:6]
        more = " (+%d more)" % (len(new_cb_tags) - len(top_names)) if len(new_cb_tags) > len(top_names) else ""
        warnings.append(
            "diplomatic escalation: declaring on %s (%d divs) may pull in %d co-belligerents: %s%s "
            "(est. %d total enemy divisions)"
            % (tgt, tgt_divs, len(new_cb_tags), ", ".join(top_names), more, tgt_divs + cb_total_divs)
        )
    elif co_details:
        top_names = [r["tag"] for r in co_details[:6]]
        more = " (+%d more)" % (len(co_details) - len(top_names)) if len(co_details) > len(top_names) else ""
        warnings.append(
            "diplomatic links: %s is backed by %d country/countries (%s%s), all already at war with %s"
            % (tgt, len(co_details), ", ".join(top_names), more, me)
        )
    for b in thin_new_borders:
        fl_txt = "has front line" if b["has_front_line"] else "NO front line"
        warnings.append(
            "co-belligerent border risk: %s (%s, %d enemy divs) shares %d border provinces with %s, "
            "only %d divisions on border (%s)"
            % (b["tag"], ", ".join(b["reasons"][:2]), b["enemy_divisions"],
               b["border_provinces"], me, b["divisions_on_border"], fl_txt)
        )


def war_escalation_forecast(g, target_tag, me_tag=None):
    """宣战前外交连锁推演：阵营、保独、宗主/附庸、互不侵犯与接壤强敌空防体检。"""
    me = str(me_tag or g.player_tag()).upper()
    tgt = str(target_tag).upper()

    rel_fn = _build_forecast_context(g)
    me_rel, tgt_rel = rel_fn(me), rel_fn(tgt)
    majors = dip_hook("_quick_majors", _quick_majors)(g)

    blockers, warnings = _evaluate_diplomatic_blockers(me, tgt, me_rel)
    cb_map, active_guarantors, raw_guarantors, conflicting_guarantors = _expand_co_belligerents(
        me, tgt, me_rel, tgt_rel, rel_fn, warnings
    )
    tgt_divs = dip_hook("_quick_division_count", _quick_division_count)(g, tgt)
    co_details, cb_total_divs, new_cb_divs, new_cb_tags = _summarize_co_belligerent_forces(
        g, cb_map, set(me_rel.get("at_war_with") or []), majors
    )
    exposure, border_rows, undefended_new_major, thin_new_borders = _evaluate_co_belligerent_borders(
        g, me, co_details
    )
    _append_escalation_warnings(
        warnings, me, tgt, tgt_divs, cb_total_divs,
        co_details, new_cb_tags, conflicting_guarantors, thin_new_borders,
    )

    land_border_cb_divs = sum(int(b.get("enemy_divisions") or 0) for b in border_rows)
    already_war_overseas_divs = sum(
        int(r.get("divisions") or 0)
        for r in co_details if r.get("already_at_war") and r["tag"] not in exposure
    )
    return {
        "me": me,
        "target": tgt,
        "target_faction": tgt_rel.get("faction"),
        "guaranteed_by": active_guarantors,
        "all_guarantors": raw_guarantors,
        "overlord": tgt_rel.get("overlord"),
        "subjects": list(tgt_rel.get("subjects") or []),
        "non_aggression_pact": tgt in set(me_rel.get("non_aggression_pacts") or []),
        "co_belligerents": [r["tag"] for r in co_details],
        "new_co_belligerents": [r["tag"] for r in co_details if not r["already_at_war"]],
        "co_belligerent_details": co_details,
        "co_belligerent_borders": border_rows,
        "undefended_new_co_belligerents": undefended_new_major,
        "target_divisions": tgt_divs,
        "co_belligerent_divisions": cb_total_divs,
        "new_co_belligerent_divisions": new_cb_divs,
        "land_border_co_belligerent_divisions": land_border_cb_divs,
        "already_at_war_overseas_divisions": already_war_overseas_divs,
        "effective_enemy_divisions_est": max(0, (tgt_divs + cb_total_divs) - already_war_overseas_divs),
        "total_enemy_divisions_est": tgt_divs + cb_total_divs,
        "diplomatic_blockers": blockers,
        "diplomatic_warnings": warnings,
    }
