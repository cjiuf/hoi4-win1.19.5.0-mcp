# -*- coding: utf-8 -*-
"""战区空军掩护、机场容量占用、隔海活跃空域与后方闲置联队摘要模块。"""
from __future__ import annotations

from collections import Counter

from session_state import make_facade_hook as _mk_facade_hook
ft_hook = _mk_facade_hook(("front_topology", "calling.front_topology"))
from front_topology_sub.static_data import (
    _CAS_KEYS,
    _FIGHTER_KEYS,
    _TRANSPORT_KEYS,
    _state_name,
    load_strategic_regions,
)


def _classify_plane_role(wtype):
    """按装备类型键归类联队作战角色（transport / fighter / cas / other）。"""
    wt = str(wtype or "").lower()
    if any(k in wt for k in _TRANSPORT_KEYS):
        return "transport"
    if any(k in wt for k in _FIGHTER_KEYS):
        return "fighter"
    if any(k in wt for k in _CAS_KEYS):
        return "cas"
    return "other"


def _load_airbases_and_wings(g, me_tag, airbases, wings):
    """零注入快速读取空军基地与联队（优先走 O(states) 指针链 airbase_wings）。"""
    if wings is not None and airbases is not None:
        return airbases, wings
    try:
        import airops_win as _aw
        if wings is None:
            abw = _aw.airbase_wings(g, me_tag) or {}
            w_list = []
            for ab in (abw.get("airbases") or ()):
                w_list.extend(ab.get("wings") or ())
            if not w_list:
                cw = _aw.country_wings(g, me_tag) or {}
                w_list = list(cw.get("wings") or ())
            wings = w_list
        if airbases is None:
            airbases = list(_aw.all_airbases(g, me_tag, only_controlled=True) or ())
    except Exception:
        wings = wings or []
        airbases = airbases or []
    return airbases, wings


def _collect_land_active_regions(theatres, prov_to_reg, reg_meta):
    """建立每个活跃陆地战区对应的主要非海军战略空域（每战区取命中最多前 2 个空域）。"""
    active_region_theatres = {}
    for th in (theatres or ()):
        reg_cnt = Counter()
        front_provs = (th.get("_enemy_front_provs") or set()) | (th.get("_our_front_provs") or set())
        for q in front_provs:
            rid = prov_to_reg.get(q)
            if rid is not None and not (reg_meta.get(rid) or {}).get("is_naval"):
                reg_cnt[rid] += 1
        for rid, _ in reg_cnt.most_common(2):
            active_region_theatres.setdefault(rid, set()).add(th["theatre_id"])
    return active_region_theatres


def _sample_homeland_anchors(homeland_anchors, cents):
    """按经度均匀采样最多约 12 个本土海岸锚点用于近海测距。"""
    if not homeland_anchors or not cents:
        return []
    axy = []
    for q in homeland_anchors:
        xy = cents.get(q) or cents.get(str(q))
        if xy:
            axy.append((int(q), float(xy[0])))
    if not axy:
        return []
    axy.sort(key=lambda it: it[1])
    step = max(1, len(axy) // 12)
    return [q for q, _ in axy[::step]]


def _score_maritime_enemy_regions(
    focus_enemies, maj_set, ctrl_map, sample_anchors, cd, prov_to_reg, reg_meta
):
    """扫描本土海岸锚点 <=1200km 范围内的敌国非海军省并按战略空域打分。"""
    import mapdata

    reg_scores = {}  # rid -> [is_major_hit, prov_hits, min_dist_km, enemy_tag]
    maritime_target_provs = []
    for q, owner in ctrl_map.items():
        if owner not in focus_enemies:
            continue
        rid = prov_to_reg.get(q)
        if rid is None or (reg_meta.get(rid) or {}).get("is_naval"):
            continue
        dists = [mapdata.province_distance_km(sp, q, centroids_data=cd) for sp in sample_anchors]
        dists = [d for d in dists if d is not None]
        if not dists:
            continue
        md = min(dists)
        if md > 1200.0:
            continue
        maritime_target_provs.append(int(q))
        is_m = 1 if owner in maj_set else 0
        rec = reg_scores.get(rid)
        if rec is None:
            reg_scores[rid] = [is_m, 1, md, owner]
        else:
            rec[0] = max(rec[0], is_m)
            rec[1] += 1
            if md < rec[2]:
                rec[2] = md
                rec[3] = owner
    return reg_scores, maritime_target_provs


def _add_active_mission_regions(active_region_theatres, reg_meta, wings):
    """同步纳入我方当前正执行作战任务（非空闲）的目标空域（上限 4 个活跃空域）。"""
    for w in (wings or ()):
        if int(w.get("mission") or 0) == 0 or int(w.get("planes") or 0) <= 0:
            continue
        trid = w.get("target_region")
        is_new_valid = isinstance(trid, int) and trid > 0 and trid in reg_meta and trid not in active_region_theatres
        if is_new_valid and len(active_region_theatres) < 4:
            active_region_theatres.setdefault(trid, set()).add("MARITIME:ACTIVE")


def _discover_maritime_regions(
    en_set, maj_set, ctrl_map, homeland_anchors, centroids, prov_to_reg, reg_meta, wings
):
    """隔海交战模式下发现近海主要敌国空域与我方已投入作战的海空域。"""
    active_region_theatres = {}
    focus_enemies = (en_set & maj_set) or en_set
    try:
        import mapdata
        cd = centroids if centroids is not None else mapdata.province_centroids()
        cents = (cd or {}).get("centroids") or {}
    except Exception:
        cd = None
        cents = {}

    sample_anchors = _sample_homeland_anchors(homeland_anchors, cents)
    reg_scores = {}
    maritime_target_provs = []
    if ctrl_map and sample_anchors and cd is not None:
        reg_scores, maritime_target_provs = _score_maritime_enemy_regions(
            focus_enemies, maj_set, ctrl_map, sample_anchors, cd, prov_to_reg, reg_meta
        )

    ranked_m = sorted(
        reg_scores.items(),
        key=lambda kv: (-kv[1][0], kv[1][2] > 700.0, -kv[1][1], kv[1][2], kv[0]),
    )
    for rid, info in ranked_m[:2]:
        active_region_theatres.setdefault(rid, set()).add("MARITIME:%s" % info[3])

    _add_active_mission_regions(active_region_theatres, reg_meta, wings)
    return active_region_theatres, maritime_target_provs


def _map_airbases_to_regions(airbases, prov_to_reg, p2st):
    """将己方已控机场按 state_id 建索引，并映射至所在战略空域 ID。"""
    ab_by_state = {}
    ab_region = {}
    for ab in (airbases or ()):
        sid = ab.get("state_id")
        if sid is None:
            continue
        sid_i = int(sid)
        ab_by_state[sid_i] = ab
        prov = ab.get("province")
        if prov is None and ab.get("provinces"):
            prov = ab["provinces"][0]
        rid = prov_to_reg.get(int(prov)) if prov is not None else None
        if rid is None and p2st:
            # 兜底：从该州任意一省反查空域
            for q, st_q in p2st.items():
                if st_q == sid_i and q in prov_to_reg:
                    rid = prov_to_reg[q]
                    break
        if rid is not None:
            ab_region[sid_i] = rid
    return ab_by_state, ab_region


def _init_region_stats_and_airbases(active_region_theatres, reg_meta, ab_by_state, ab_region, state_name_fn):
    """初始化各活跃空域指标字典，并归属己方前沿机场容量与空余席位。"""
    region_stats = {}
    for rid, tids in active_region_theatres.items():
        rm = reg_meta.get(rid) or {}
        region_stats[rid] = {
            "region_id": rid,
            "region_name": rm.get("name") or ("STRATEGICREGION_%d" % rid),
            "theatres": sorted(tids),
            "our_fighters": 0,
            "our_cas": 0,
            "our_other_planes": 0,
            "active_wings": 0,
            "total_wings": 0,
            "airbase_planes": 0,
            "airbase_capacity": 0,
            "airbase_states": [],
        }

    front_airbases = []
    for sid, ab in ab_by_state.items():
        rid = ab_region.get(sid)
        if rid in region_stats:
            rs = region_stats[rid]
            cap = int(ab.get("capacity") or (int(ab.get("level") or 0) * 200))
            cur_p = int(ab.get("current_planes") or 0)
            rs["airbase_planes"] += cur_p
            rs["airbase_capacity"] += cap
            rs["airbase_states"].append(sid)
            front_airbases.append((max(0, cap - cur_p), cap, sid, ab.get("state_name") or state_name_fn(sid)))
    return region_stats, front_airbases


def _resolve_wing_effective_region(w, prov_to_reg, ab_region):
    """解析单个联队的有效归属空域：优先任务目标空域 target_region，其次驻地机场空域。"""
    target_rid = w.get("target_region")
    if isinstance(target_rid, int) and target_rid > 0:
        return int(target_rid)
    prov = w.get("air_base_province")
    base_rid = prov_to_reg.get(int(prov)) if prov is not None else None
    sid = w.get("air_base_state")
    if base_rid is None and sid is not None:
        base_rid = ab_region.get(int(sid))
    return base_rid


def _record_active_wing(rs, role, mission, planes):
    """将归属活跃空域的联队累加到对应角色与活跃计数。"""
    rs["total_wings"] += 1
    if mission != 0:
        rs["active_wings"] += 1
    if role == "fighter":
        rs["our_fighters"] += planes
    elif role == "cas":
        rs["our_cas"] += planes
    else:
        rs["our_other_planes"] += planes


def _classify_wings_into_regions(wings, prov_to_reg, ab_region, region_stats, role_fn, state_name_fn):
    """按 target_region 优先原则把联队归入活跃空域统计或后方闲置待命池。"""
    idle_rear_by_state = {}
    idle_rear_wings_count = 0
    idle_rear_planes = 0

    for w in (wings or ()):
        planes = int(w.get("planes") or 0)
        if planes <= 0:
            continue
        role = role_fn(w.get("type"))
        mission = int(w.get("mission") or 0)
        eff_rid = _resolve_wing_effective_region(w, prov_to_reg, ab_region)

        if eff_rid in region_stats:
            _record_active_wing(region_stats[eff_rid], role, mission, planes)
        elif mission == 0 and role != "transport":
            # 停在非交战后方且未挂任务的作战联队（跳过纯运输机以免误建议转场作战）
            sid = w.get("air_base_state")
            idle_rear_wings_count += 1
            idle_rear_planes += planes
            st_key = int(sid) if sid is not None else -1
            entry = idle_rear_by_state.setdefault(st_key, {
                "state_id": sid,
                "state_name": state_name_fn(sid) if sid is not None else "?",
                "wing_count": 0,
                "planes": 0,
                "types": Counter(),
            })
            entry["wing_count"] += 1
            entry["planes"] += planes
            entry["types"][str(w.get("type") or role)] += 1
    return idle_rear_by_state, idle_rear_wings_count, idle_rear_planes


def _airbase_min_dist_km(ab_prov, ref_provs, cd_m, homeland_anchors):
    """估算候补前沿机场距近海敌目标省的最小距离（公里）。"""
    if ab_prov is not None and ref_provs and cd_m is not None:
        try:
            import mapdata
            ds = [mapdata.province_distance_km(int(ab_prov), rp, centroids_data=cd_m) for rp in ref_provs]
            ds = [d for d in ds if d is not None]
            if ds:
                return min(ds)
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('front_topology_sub.air_theatres._airbase_min_dist_km', _diag_e)
    if homeland_anchors and ab_prov in homeland_anchors:
        return 500.0
    return 9999.0


def _pick_maritime_fallback_airbase(ab_by_state, maritime_target_provs, centroids, homeland_anchors, state_name_fn):
    """隔海交战且活跃空域内无己方机场时，选距敌近海目标 <=1000km 且有空余容量的本土前沿机场。"""
    ref_provs = maritime_target_provs[:12]
    try:
        import mapdata
        cd_m = centroids if centroids is not None else mapdata.province_centroids()
    except Exception:
        cd_m = None

    cand_coastal_ab = []
    for sid, ab in ab_by_state.items():
        cap = int(ab.get("capacity") or (int(ab.get("level") or 0) * 200))
        cur_p = int(ab.get("current_planes") or 0)
        free_c = max(0, cap - cur_p)
        if free_c <= 0 or cap <= 0:
            continue
        ab_prov = ab.get("province")
        if ab_prov is None and ab.get("provinces"):
            ab_prov = ab["provinces"][0]
        min_d = _airbase_min_dist_km(ab_prov, ref_provs, cd_m, homeland_anchors)
        if min_d <= 1000.0:
            cand_coastal_ab.append((min_d > 500.0, -free_c, min_d, sid, ab.get("state_name") or state_name_fn(sid)))
    if not cand_coastal_ab:
        return None
    cand_coastal_ab.sort()
    return (0, 0, cand_coastal_ab[0][3], cand_coastal_ab[0][4])


def _format_air_summary_result(region_stats, idle_rear_by_state, idle_count, idle_planes, front_airbases):
    """格式化活跃战区空域掩护列表与后方闲置联队汇总结构。"""
    front_regions = []
    for _rid, rs in sorted(region_stats.items(), key=lambda kv: (kv[1]["our_fighters"], kv[0])):
        cap = rs["airbase_capacity"]
        util = round(100.0 * rs["airbase_planes"] / cap, 1) if cap > 0 else None
        no_cover = (rs["our_fighters"] == 0) or (rs["active_wings"] == 0)
        front_regions.append({
            "region_id": rs["region_id"],
            "region_name": rs["region_name"],
            "theatres": rs["theatres"],
            "our_fighters": rs["our_fighters"],
            "our_cas": rs["our_cas"],
            "active_wings": rs["active_wings"],
            "total_wings": rs["total_wings"],
            "airbase_planes": rs["airbase_planes"],
            "airbase_capacity": cap,
            "airbase_utilization_pct": util,
            "no_cover_alert": no_cover,
        })

    suggested_sid = front_airbases[0][2] if front_airbases else None
    suggested_sname = front_airbases[0][3] if front_airbases else None
    idle_states = [
        {
            "state_id": item["state_id"],
            "state_name": item["state_name"],
            "wing_count": item["wing_count"],
            "planes": item["planes"],
            "types": dict(item["types"]),
        }
        for item in sorted(idle_rear_by_state.values(), key=lambda x: (-x["planes"], x["state_id"] or 0))[:5]
    ]
    return {
        "front_regions": front_regions,
        "idle_rear_wings": {
            "count": idle_count,
            "total_planes": idle_planes,
            "by_state": idle_states,
            "suggested_target_state": suggested_sid,
            "suggested_target_state_name": suggested_sname,
        },
    }


def summarize_air_theatres(
    g,
    me_tag,
    theatres,
    *,
    regions_data=None,
    airbases=None,
    wings=None,
    p2st=None,
    ctrl_map=None,
    enemies=None,
    major_enemies=None,
    homeland_anchors=None,
    centroids=None,
):
    """汇总各活跃战区对应战略空域的掩护/机场容量与后方闲置联队。

    P2 升级：
    1. 联队归属优先读取其任务目标空域 `target_region`（CAirWing+0xC0 -> CStrategicRegion+0x58），
       仅未指派空域时才回落驻地机场所在空域，消除跨空域起飞误报 `no_cover_alert`；
    2. 隔海交战无陆地前线时，基于本土海岸锚点向近海主要敌国空域（≤1200km）及活跃海空战区生成
       `front_regions`，并推荐近海本土空闲容量最大的可转场前线机场州。
    """
    load_sr_fn = ft_hook("load_strategic_regions", load_strategic_regions)
    state_name_fn = ft_hook("_state_name", _state_name)
    role_fn = ft_hook("_classify_plane_role", _classify_plane_role)

    sr = regions_data if regions_data is not None else load_sr_fn()
    prov_to_reg = sr.get("prov_to_region") or {}
    reg_meta = sr.get("regions") or {}

    airbases, wings = _load_airbases_and_wings(g, me_tag, airbases, wings)
    active_region_theatres = _collect_land_active_regions(theatres, prov_to_reg, reg_meta)

    maritime_mode = False
    maritime_target_provs = []
    en_set = {str(e).upper() for e in (enemies or ()) if e}
    maj_set = {str(e).upper() for e in (major_enemies or ()) if e}
    if not active_region_theatres and en_set:
        maritime_mode = True
        active_region_theatres, maritime_target_provs = _discover_maritime_regions(
            en_set, maj_set, ctrl_map, homeland_anchors, centroids, prov_to_reg, reg_meta, wings
        )

    ab_by_state, ab_region = _map_airbases_to_regions(airbases, prov_to_reg, p2st)
    region_stats, front_airbases = _init_region_stats_and_airbases(
        active_region_theatres, reg_meta, ab_by_state, ab_region, state_name_fn
    )
    idle_rear_by_state, idle_count, idle_planes = _classify_wings_into_regions(
        wings, prov_to_reg, ab_region, region_stats, role_fn, state_name_fn
    )

    front_airbases.sort(key=lambda x: (-x[0], -x[1], x[2]))
    if not front_airbases and maritime_mode and ab_by_state:
        picked = _pick_maritime_fallback_airbase(
            ab_by_state, maritime_target_provs, centroids, homeland_anchors, state_name_fn
        )
        if picked is not None:
            front_airbases.append(picked)

    return _format_air_summary_result(
        region_stats, idle_rear_by_state, idle_count, idle_planes, front_airbases
    )
