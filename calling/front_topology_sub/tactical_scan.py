# -*- coding: utf-8 -*-
"""战机雷达子模块：空防敌方沿海港口枚举与高价值包围切口扫描。"""
from __future__ import annotations

from collections import Counter

from session_state import make_facade_hook as _mk_facade_hook
ft_hook = _mk_facade_hook(("front_topology", "calling.front_topology"))
from front_topology_sub.static_data import (
    _TERRAIN_PENALTY_RANK,
    _state_name,
    load_static_ports,
)


def _build_port_distance_fn(our_front_provs, centroids):
    """按经度均匀采样最多 16 个我方前沿/本土海岸锚点，返回到指定省的最小测距函数。"""
    if not our_front_provs:
        return None
    try:
        import mapdata
        cd = centroids if centroids is not None else mapdata.province_centroids()
        cents = (cd or {}).get("centroids") or {}
        if not cents:
            return None
        anchors_xy = []
        for q in our_front_provs:
            xy = cents.get(q) or cents.get(str(q))
            if xy:
                anchors_xy.append((q, float(xy[0])))
        if not anchors_xy:
            return None
        anchors_xy.sort(key=lambda it: it[1])
        step = max(1, len(anchors_xy) // 16)
        sample_provs = [q for q, _ in anchors_xy[::step]]
        if anchors_xy[-1][0] not in sample_provs:
            sample_provs.append(anchors_xy[-1][0])

        def _min_dist(q):
            vals = [mapdata.province_distance_km(sp, q, centroids_data=cd) for sp in sample_provs]
            vals = [v for v in vals if v is not None]
            return min(vals) if vals else None

        return _min_dist
    except Exception:
        return None


def _port_rank(r):
    """空防港口优先级排序键：近海分桶 -> Major 敌国优先 -> 港口等级/距离。"""
    d = r.get("distance_km")
    if d is None:
        bucket, d_val = 1, 99999.0
    else:
        d_val = float(d)
        bucket = 0 if d_val <= 1200.0 else (1 if d_val <= 2800.0 else 2)
    maj_prio = 0 if r.get("is_major") else 1
    # 近海/中海优先大港；超远洋(>2800km)优先距离较近者，避免太平洋港口压过地中海/红海港口
    if bucket >= 2:
        return (bucket, maj_prio, d_val, -int(r["naval_base_level"]), r["province"])
    return (bucket, maj_prio, -int(r["naval_base_level"]), d_val, r["province"])


def find_undefended_ports(
    enemies,
    ctrl_map,
    enemy_divs_by_prov,
    our_front_provs,
    *,
    major_enemies=None,
    static_ports=None,
    centroids=None,
    limit=3,
):
    """枚举交战敌国当前 0 师驻防的沿海港口（按近海分桶 -> Major 敌国优先 -> 港口等级降序 -> 距离升序）。"""
    ports_fn = ft_hook("load_static_ports", load_static_ports)
    state_name_fn = ft_hook("_state_name", _state_name)

    ports = static_ports if static_ports is not None else ports_fn()
    if not ports or not enemies:
        return []
    en_set = {str(e).upper() for e in enemies if e}
    maj_set = {str(e).upper() for e in (major_enemies or ()) if e}
    dist_fn = _build_port_distance_fn(our_front_provs, centroids)

    cands = []
    for pid, pinfo in ports.items():
        owner = ctrl_map.get(pid)
        if owner not in en_set:
            continue
        divs = enemy_divs_by_prov.get(pid)
        div_cnt = len(divs) if isinstance(divs, (list, tuple, set)) else int(divs or 0)
        if div_cnt > 0:
            continue
        dist_km = dist_fn(pid) if dist_fn else None
        sid = pinfo.get("state_id")
        cands.append({
            "enemy": owner,
            "is_major": bool(owner in maj_set),
            "province": int(pid),
            "state_id": sid,
            "state_name": state_name_fn(sid) if sid is not None else None,
            "naval_base_level": int(pinfo.get("naval_base") or 1),
            "distance_km": dist_km,
        })

    cands.sort(key=_port_rank)
    return cands[:max(1, int(limit or 3))]


def _worst_terrain(tiles, terrain_map):
    """返回一组切口省份中进攻地形惩罚最高的地形名。"""
    best_t = "plains"
    best_rank = -1
    for q in tiles:
        tn = terrain_map.get(q, "plains")
        rk = _TERRAIN_PENALTY_RANK.get(tn, 0)
        if rk > best_rank:
            best_rank = rk
            best_t = tn
    return best_t


def _format_cut_item(item, theatre_obj, theatres_meta, p2st, state_name_fn, worst_terrain_fn):
    """将 `doctrine.find_cuts()` 单条结果格式化为对外结构。"""
    tiles = sorted(int(q) for q in item["tiles"])
    if not tiles:
        return None
    # 归属敌国（按切口省控制器投票）
    en_cnt = Counter(theatre_obj.controllers.get(q) for q in tiles if theatre_obj.controllers.get(q))
    enemy = en_cnt.most_common(1)[0][0] if en_cnt else (
        theatres_meta[0]["enemy"] if theatres_meta else "?"
    )
    st_names = []
    seen_st = set()
    for q in tiles:
        sid = p2st.get(q)
        if sid is not None and sid not in seen_st:
            seen_st.add(sid)
            st_names.append(state_name_fn(sid))
    return {
        "enemy": enemy,
        "tiles": tiles,
        "state_names": st_names,
        "traps_enemy_divs": int(item["trapped"]),
        "defenders_on_cut": int(item["cost"]),
        "worst_terrain": worst_terrain_fn(tiles, theatre_obj.terrain),
    }


def find_encirclement_opportunities(
    theatre_obj,
    theatres_meta,
    p2st,
    *,
    min_trapped=2,
    max_results=3,
    time_budget_ms=120,
):
    """调用修好偏移的 `doctrine.find_cuts()` 搜索最多 3 条高价值包围切口（受总时间闸硬控）。"""
    import doctrine

    if theatre_obj is None or not getattr(theatre_obj, "enemy_land", None):
        return []
    already_pocketed = {
        d for pk in doctrine.find_pockets(theatre_obj) for d in pk.get("divisions", ())
    }
    raw_cuts = doctrine.find_cuts(
        theatre_obj,
        already_pocketed,
        max_results=max_results,
        min_trapped=min_trapped,
        max_tiles=doctrine.FIND_CUT_MAX_TILES,
        max_candidates=doctrine.FIND_CUT_MAX_CANDIDATES,
        depth=3,
        time_budget_ms=time_budget_ms,
    )
    state_name_fn = ft_hook("_state_name", _state_name)
    worst_fn = ft_hook("_worst_terrain", _worst_terrain)
    out = []
    for item in raw_cuts:
        rec = _format_cut_item(item, theatre_obj, theatres_meta, p2st, state_name_fn, worst_fn)
        if rec is not None:
            out.append(rec)
    return out[:max_results]
