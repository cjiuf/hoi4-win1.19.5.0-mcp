# -*- coding: utf-8 -*-
"""陆军分散部署目标规划（_plan_spread_targets）与单省堆叠上限检查。"""
from __future__ import annotations

from collections import Counter, deque

from ._path_graph import _allowed_tags, _live_province_map, _path_hook


def _collect_friendly_occupancy(g, tag):
    """统计本国（或指定 tag）当前各省驻军师数。"""
    import unitorders as _uo
    from domains._shared import _arr as _arr2

    occ = Counter()
    try:
        co = g._c(tag).ptr if tag else g.player().ptr
        for d_ptr in _arr2(g.p, co, 0x290):
            pv = _uo.province_of(g, d_ptr)
            if pv is not None:
                occ[int(pv)] += 1
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('micro._path_spread._collect_friendly_occupancy', _diag_e)
    return occ


def _bfs_spread_candidates(center_prov, owners, allowed, adj, ptype, occ, max_hops):
    """从 center_prov 在己方/盟友陆地省上 BFS 扩散，返回按距离与驻军数排序的候选省列表。"""
    cand_order = []
    can_expand = (
        ptype.get(center_prov, "land") == "land"
        and (not owners or owners.get(center_prov) in allowed)
    )
    if can_expand:
        q = deque([(center_prov, 0)])
        seen = {center_prov: 0}
        while q:
            u, dist = q.popleft()
            cand_order.append((dist, u))
            if dist >= max_hops:
                continue
            for nb in adj.get(u, ()):
                if nb in seen:
                    continue
                if ptype and ptype.get(nb) != "land":
                    continue
                if owners and owners.get(nb) not in allowed:
                    continue
                seen[nb] = dist + 1
                q.append((nb, dist + 1))
    else:
        cand_order.append((0, center_prov))

    # 距离优先，同距离按当前驻军少优先
    cand_order.sort(key=lambda x: (x[0], occ.get(x[1], 0), x[1]))
    return [pv for _, pv in cand_order]


def _partition_spread_divisions(divs, div_cur, cand_set, occ, cap):
    """区分已在候选区且未超限的原地师与待分配师，并从模拟驻军数中先扣除移出师。"""
    sim_occ = Counter(occ)
    target_by_div = {}
    spread_plan = Counter()
    unassigned = []
    for d in divs:
        cur = div_cur.get(d)
        if cur is not None and cur in cand_set and sim_occ[cur] <= cap:
            target_by_div[d] = cur
            spread_plan[cur] += 1
        else:
            if cur is not None and sim_occ[cur] > 0:
                sim_occ[cur] -= 1
            unassigned.append(d)
    return sim_occ, target_by_div, spread_plan, unassigned


def _assign_unassigned_spread(
    unassigned, cand_provs, sim_occ, target_by_div, spread_plan,
    cap, force, center_prov, max_hops, total_divs,
):
    """将待分配师依次落位到未达上限的候选省；空间不足且未强行覆盖时返回错误字典。"""
    for d in unassigned:
        picked = next((pv for pv in cand_provs if sim_occ[pv] < cap), None)
        if picked is None:
            if not force:
                return {
                    "ok": False,
                    "blocked_by": "spread_capacity_exhausted",
                    "province": center_prov,
                    "max_per_province": cap,
                    "candidate_provinces": len(cand_provs),
                    "divisions": total_divs,
                    "error": (
                        "could not spread %d divisions within %d hops of province %d at "
                        "max_per_province=%d (%d friendly land provinces checked); raise "
                        "max_per_province or pass force=true"
                        % (total_divs, max_hops, center_prov, cap, len(cand_provs))
                    ),
                }
            picked = min(cand_provs, key=lambda pv: (sim_occ[pv], pv))
        sim_occ[picked] += 1
        target_by_div[d] = picked
        spread_plan[picked] += 1
    return None


def _plan_spread_targets(
    g, center_prov, divs, tag=None, max_per_province=None,
    force=False, max_hops=6,
):
    """以 center_prov 为中心在己方/盟友陆地省上 BFS 扩散，将师按每省上限均衡摊开（P2-2）。

    返回 `(target_by_div, spread_plan, cap, err_dict)`。
    """
    import mapdata
    import unitorders as _uo

    cap_raw = int(max_per_province) if max_per_province is not None else 8
    cap = max(1, cap_raw if force else min(12, cap_raw))

    owners = _path_hook("_live_province_map", _live_province_map)(g)
    adj = mapdata.build_adjacency()
    _, ptype = mapdata.load_definitions()
    allowed = _path_hook("_allowed_tags", _allowed_tags)(g)

    occ = _collect_friendly_occupancy(g, tag)
    div_cur = {}
    for d in divs:
        pv = _uo.province_of(g, d)
        div_cur[d] = int(pv) if pv is not None else None

    cand_provs = _bfs_spread_candidates(
        center_prov, owners, allowed, adj, ptype, occ, max_hops
    )
    sim_occ, target_by_div, spread_plan, unassigned = _partition_spread_divisions(
        divs, div_cur, set(cand_provs), occ, cap
    )
    err = _assign_unassigned_spread(
        unassigned, cand_provs, sim_occ, target_by_div, spread_plan,
        cap, force, center_prov, max_hops, len(divs),
    )
    if err is not None:
        return None, None, cap, err

    plan_dict = {str(pv): int(cnt) for pv, cnt in sorted(spread_plan.items())}
    return target_by_div, plan_dict, cap, None


def _check_stacking_limit(g, province, divs, tag):
    """检查非分散调兵是否会导致目标省堆叠超过 12 师导致补给崩溃，超限时返回拦截字典。"""
    try:
        from domains._shared import _arr as _arr2
        import unitorders as _uo2
        co = g._c(tag).ptr if tag else g.player().ptr
        here = sum(1 for d_ptr in _arr2(g.p, co, 0x290) if _uo2.province_of(g, d_ptr) == province)
        incoming = sum(1 for d_ptr in divs if _uo2.province_of(g, d_ptr) != province)
    except Exception:
        here, incoming = 0, 0
    if incoming and (here + incoming) > 12:
        return {
            "ok": False,
            "blocked_by": "stacking",
            "province": province,
            "already_there": here,
            "incoming": incoming,
            "error": (
                "province %d already holds %d of our divisions; %d more would "
                "collapse supply (round 3: 103 divisions -> 2.9%% supply, zero "
                "attacks). Pass spread=true (with optional max_per_province=6..8) "
                "to auto-distribute across neighbouring provinces, use "
                "hoi4_army_battleplans / hoi4_deploy_to_border, or pass force=true."
                % (province, here, incoming)
            ),
        }
    return None
