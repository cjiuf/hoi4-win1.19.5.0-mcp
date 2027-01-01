# -*- coding: utf-8 -*-
"""战区多连通域切分、本土海岸锚点与兵力/泡泡归属汇总。"""
from __future__ import annotations

from collections import Counter, deque

from session_state import make_facade_hook as _mk_facade_hook
ft_hook = _mk_facade_hook(("front_topology", "calling.front_topology"))
from front_topology_sub.static_data import (
    _state_name,
    compute_progress_7d,
    load_static_ports,
)


def _read_faction_allies(g, me_tag, enemies=None):
    """纯只读获取同阵营盟友 tag 集合（不含自己和交战敌国）。"""
    me_u = str(me_tag or "").upper()
    en_set = {str(e).upper() for e in (enemies or ()) if e}
    allies = set()
    try:
        fac = g.faction(me_u) if hasattr(g, "faction") else None
        if isinstance(fac, dict):
            for t in (fac.get("members") or ()):
                tu = str(t or "").upper()
                if tu and tu != me_u and tu not in en_set:
                    allies.add(tu)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('front_topology_sub.theatres._read_faction_allies', _diag_e)
    return allies


def _read_major_tags(g):
    """纯只读读取当前全局 Major 国家 tag 集合（CGameState+GS_MAJORS）。"""
    majors = set()
    try:
        p = getattr(g, "p", None)
        gs = getattr(g, "gamestate", None)
        if p is not None and gs and hasattr(p, "u64"):
            import offsets as _O
            from domains._shared import _arr
            maj_ptrs = set(_arr(p, gs, _O.GS_MAJORS) or ())
            if maj_ptrs and hasattr(g, "countries"):
                for cobj in (g.countries() or ()):
                    if getattr(cobj, "ptr", None) in maj_ptrs:
                        t = str(getattr(cobj, "tag", "") or "").upper()
                        if t:
                            majors.add(t)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('front_topology_sub.theatres._read_major_tags', _diag_e)
    return majors


def _read_capital_state_id(g, me_u):
    """纯只读解析玩家首都州 ID，优先走内存指针，离线桩回退 capital_state 属性。"""
    cap_sid = None
    try:
        c = g._c(me_u) if hasattr(g, "_c") else None
        p = getattr(g, "p", None)
        if c is not None and p is not None and hasattr(p, "u64"):
            import offsets as _O
            cap_ptr = p.u64(c.ptr + _O.CO_CAPITAL_STATE)
            if cap_ptr and cap_ptr > 0x10000:
                cap_sid = int(p.i32(cap_ptr + _O.ST_ID))
        if cap_sid is None and c is not None:
            cs = getattr(c, "capital_state", None)
            if isinstance(cs, int) and cs > 0:
                cap_sid = cs
    except Exception:
        cap_sid = None
    return cap_sid


def _bfs_expand(seeds, allowed, adj):
    """在 allowed 省份集合内从 seeds 出发执行 BFS 返回连通集合。"""
    seen = set(seeds)
    dq = deque(seeds)
    while dq:
        cur = dq.popleft()
        for nb in adj.get(cur, ()):
            if nb in allowed and nb not in seen:
                seen.add(nb)
                dq.append(nb)
    return seen


def _capital_homeland_anchors(g, me_tag, ctrl_map, adj, ptype, st2p, static_ports=None):
    """获取玩家首都所在本土陆地连通域的沿海省锚点集合（纯只读）。

    隔海交战且无陆地前线时，避免用全球海外殖民地（如荷属东印度）充当距离锚点，
    优先锁定本土海岸港口/临海省。
    """
    import doctrine

    me_u = str(me_tag or "").upper()
    my_land = {q for q, t in (ctrl_map or {}).items() if t == me_u and ptype.get(q) == "land"}
    if not my_land:
        return set()

    cap_sid = _read_capital_state_id(g, me_u)
    homeland = set()
    if cap_sid is not None and st2p:
        seeds = [q for q in (st2p.get(cap_sid) or ()) if q in my_land]
        if seeds:
            homeland = _bfs_expand(seeds, my_land, adj)

    # 兜底（离线桩未设首都或首都暂失）：取我方最大陆地连通域
    if not homeland:
        comps = doctrine.components(my_land, adj)
        if comps:
            comps.sort(key=lambda cset: (-len(cset), min(cset)))
            homeland = set(comps[0])
        else:
            homeland = set(my_land)

    ports_fn = ft_hook("load_static_ports", load_static_ports)
    ports_map = static_ports if static_ports is not None else ports_fn()
    coastal = set()
    for q in homeland:
        if q in ports_map or any(ptype.get(nb) == "sea" for nb in adj.get(q, ())):
            coastal.add(q)
    return coastal if coastal else homeland


def _div_count(dv):
    """统一读取列表/集合/整型的师数量。"""
    return len(dv) if isinstance(dv, (list, tuple, set)) else int(dv or 0)


def _has_expedition_near_ally_front(ally_front, my_div_provs, friendly_land, adj):
    """判断我方是否在纯盟友借道前沿 2 跳范围内有远征师。"""
    if not my_div_provs:
        return False
    seen_2 = set(ally_front)
    dq_2 = deque((p0, 0) for p0 in ally_front)
    while dq_2:
        p0, d0 = dq_2.popleft()
        if p0 in my_div_provs:
            return True
        if d0 >= 2:
            continue
        for nb in adj.get(p0, ()):
            if nb in friendly_land and nb not in seen_2:
                seen_2.add(nb)
                dq_2.append((nb, d0 + 1))
    return False


def _collect_comp_fronts(comp, adj, my_land, friendly_land):
    """提取敌方单个连通域与友方接壤的前沿省集合。"""
    enemy_front = set()
    our_front = set()
    direct_front = set()
    ally_front = set()
    for q in comp:
        for n in adj.get(q, ()):
            if n not in friendly_land:
                continue
            enemy_front.add(q)
            our_front.add(n)
            if n in my_land:
                direct_front.add(n)
            else:
                ally_front.add(n)
    return enemy_front, our_front, direct_front, ally_front


def _extract_enemy_raw_theatres(
    enemy_tag, ctrl_map, adj, ptype, my_land, friendly_land, connected_friendly, my_div_provs
):
    """为单个交战敌国切分与我方（或可借道同阵营盟友）有陆地接触的连通域。"""
    import doctrine

    e_land = {q for q, t in ctrl_map.items() if t == enemy_tag and ptype.get(q) == "land"}
    if not e_land:
        return []
    comps = doctrine.components(e_land, adj)
    # 按面积降序固定编号，避免集合遍历顺序导致 theatre_id 抖动
    comps.sort(key=lambda c: (-len(c), min(c)))
    out = []
    comp_idx = 0
    for comp in comps:
        enemy_front, our_front, direct_front, ally_front = _collect_comp_fronts(
            comp, adj, my_land, friendly_land
        )
        if not our_front:
            continue
        # 纯盟友借道前线：要求与我方领土陆地连通，或我方在前沿 2 跳内有远征师，避免远洋盟友战线污染
        if not direct_front:
            linked = bool(ally_front & connected_friendly) or _has_expedition_near_ally_front(
                ally_front, my_div_provs, friendly_land, adj
            )
            if not linked:
                continue
        comp_idx += 1
        out.append({
            "theatre_id": "%s#%d" % (enemy_tag, comp_idx),
            "enemy": enemy_tag,
            "enemy_comp": comp,
            "enemy_front": enemy_front,
            "our_front": our_front,
            "direct_front": direct_front,
            "ally_front": ally_front,
        })
    return out


def _assign_friendly_provinces(raw_theatres, friendly_land, adj):
    """多源 BFS（在 friendly_land 内最多 2 跳），将每个友方省唯一归属到最近战区。"""
    prov_owner_tid = {}
    prov_dist = {}
    # 若某前沿省同时邻接多个敌国战区，按该省直接接触敌省数最多者优先，确保零重复计数
    for pid in friendly_land:
        touching = []
        for rt in raw_theatres:
            if pid in rt["our_front"]:
                adj_cnt = sum(1 for n in adj.get(pid, ()) if n in rt["enemy_comp"])
                touching.append((adj_cnt, len(rt["our_front"]), rt["theatre_id"]))
        if touching:
            touching.sort(key=lambda x: (-x[0], -x[1], x[2]))
            prov_owner_tid[pid] = touching[0][2]
            prov_dist[pid] = 0

    q_bfs = deque(sorted(prov_owner_tid.keys()))
    while q_bfs:
        cur = q_bfs.popleft()
        d_cur = prov_dist[cur]
        if d_cur >= 2:
            continue
        tid = prov_owner_tid[cur]
        for nb in adj.get(cur, ()):
            if nb in friendly_land and nb not in prov_dist:
                prov_dist[nb] = d_cur + 1
                prov_owner_tid[nb] = tid
                q_bfs.append(nb)
    return prov_owner_tid, prov_dist


def _count_our_divs_by_theatre(raw_theatres, my_divs_by_prov, prov_owner_tid, prov_dist):
    """按战区归属汇总我方总师数与距离 0 的直接前沿师数。"""
    our_divs_total = {rt["theatre_id"]: 0 for rt in raw_theatres}
    our_divs_front = {rt["theatre_id"]: 0 for rt in raw_theatres}
    for pid, divs in (my_divs_by_prov or {}).items():
        cnt = _div_count(divs)
        if cnt <= 0:
            continue
        tid = prov_owner_tid.get(pid)
        if tid:
            our_divs_total[tid] += cnt
            if prov_dist.get(pid) == 0:
                our_divs_front[tid] += cnt
    return our_divs_total, our_divs_front


def _count_enemy_divs_in_comp(comp, enemy_front, enemy_divs_by_prov):
    """统计落在该敌方连通域内的全部交战敌国可见师数及前沿敌师数。"""
    enemy_vis = 0
    enemy_front_cnt = 0
    for q in comp:
        dv = enemy_divs_by_prov.get(q)
        if dv:
            n_q = _div_count(dv)
            enemy_vis += n_q
            if q in enemy_front:
                enemy_front_cnt += n_q
    return enemy_vis, enemy_front_cnt


def _top_region_hints(front_provs, p2st, state_name_fn):
    """提取前沿关联频次最高的 1~2 个州名作为区域提示。"""
    st_counter = Counter()
    for q in front_provs:
        sid = p2st.get(q)
        if sid is not None:
            st_counter[sid] += 1
    return [state_name_fn(sid) for sid, _ in st_counter.most_common(2)]


def _collect_theatre_bubbles(comp, our_front, combats_list, p2st, state_name_fn):
    """聚合本战区内的战斗泡泡统计，并按危急程度排序输出红泡告警列表。"""
    bubbles = {"green": 0, "yellow": 0, "red": 0, "init": 0}
    red_rows = []
    battle_scope = comp | our_front
    for cb in (combats_list or ()):
        cprov = cb.get("province")
        if cprov not in battle_scope:
            continue
        b = str(cb.get("bubble") or "init").lower()
        if b not in bubbles:
            b = "init"
        bubbles[b] += 1
        if b == "red":
            tr = cb.get("trend") or {}
            us_blk = cb.get("us") or cb.get("side_a") or {}
            th_blk = cb.get("them") or cb.get("side_b") or {}
            sid = p2st.get(cprov)
            red_rows.append({
                "province": cprov,
                "state_name": state_name_fn(sid) if sid is not None else None,
                "terrain": cb.get("terrain"),
                "we_attack": cb.get("we_attack"),
                "stop_attack_hint": bool(cb.get("stop_attack_hint")),
                "org_edge": tr.get("org_edge") if tr.get("org_edge") is not None else cb.get("org_edge"),
                "est_days_we_break": tr.get("est_days_we_break"),
                "our_front": us_blk.get("front"),
                "their_front": th_blk.get("front"),
            })
    red_rows.sort(
        key=lambda r: (
            0 if r.get("stop_attack_hint") else 1,
            float(r["org_edge"]) if r.get("org_edge") is not None else 99.0,
            float(r["est_days_we_break"]) if r.get("est_days_we_break") is not None else 999.0,
        )
    )
    return bubbles, red_rows


def _build_theatre_record(
    rt, en_set, my_land, adj, p2st, enemy_divs_by_prov, combats_list, snapshot_ring, our_n, our_front_n
):
    """组装单个战区的完整指标字典（含兵力比、泡泡、7 日进展与孤立口袋停滞告警）。"""
    state_name_fn = ft_hook("_state_name", _state_name)
    prog_fn = ft_hook("compute_progress_7d", compute_progress_7d)

    tid = rt["theatre_id"]
    e = rt["enemy"]
    comp = rt["enemy_comp"]
    our_front = rt["our_front"]
    enemy_front = rt["enemy_front"]

    enemy_vis, enemy_front_cnt = _count_enemy_divs_in_comp(comp, enemy_front, enemy_divs_by_prov)
    region_hint = _top_region_hints(enemy_front | our_front, p2st, state_name_fn)
    bubbles, red_rows = _collect_theatre_bubbles(comp, our_front, combats_list, p2st, state_name_fn)

    # 7 日战线推进（限定在本战区邻域内，避免同敌国多连通域互串）
    scope_provs = set(comp) | set(our_front)
    for q in our_front:
        for nb in adj.get(q, ()):
            if nb in my_land:
                scope_provs.add(nb)
    prog_7d = prog_fn(snapshot_ring, e, scope_provs)

    if enemy_vis > 0:
        ratio = round(our_n / float(enemy_vis), 2)
    else:
        ratio = None if our_n == 0 else float(our_n)

    ally_front = rt.get("ally_front") or set()
    direct_front = rt.get("direct_front") or set()
    active_c = sum(bubbles.values())
    # 识别 <=6 省的敌方孤立小连通域（后方饺子），若内部有敌军且周边有我军但未开打则标出 pocket_stalled
    is_isolated_pocket = bool(len(comp) <= 6 and enemy_vis >= 1)
    pocket_stalled = bool(is_isolated_pocket and active_c == 0 and our_n >= 1)
    th_rec = {
        "theatre_id": tid,
        "enemy": e,
        "region_hint": region_hint,
        "front_provinces": len(our_front),
        "enemy_provinces": len(comp),
        "via_ally": bool(ally_front and not direct_front),
        "via_ally_provinces": len(ally_front),
        "our_divs": our_n,
        "our_front_divs": our_front_n,
        "enemy_divs_visible": enemy_vis,
        "enemy_front_divs": enemy_front_cnt,
        "force_ratio": ratio,
        "bubbles": bubbles,
        "active_combats": active_c,
        "red_alerts": red_rows[:3],
        "progress_7d": prog_7d,
        "_our_front_provs": our_front,
        "_enemy_comp": comp,
        "_enemy_front_provs": enemy_front,
        "_enemies_all": en_set,
    }
    if is_isolated_pocket:
        th_rec["is_isolated_pocket"] = True
        th_rec["pocket_stalled"] = pocket_stalled
        th_rec["pocket_provinces"] = sorted(int(x) for x in comp)[:8]
    return th_rec


def _prepare_theatre_inputs(me_tag, enemies, enemy_filter, ally_tags, ctrl_map, adj, ptype, my_divs_by_prov):
    """预处理交战敌国清单、我方/同盟陆地连通域与我军驻地省集合。"""
    me_u = str(me_tag).upper()
    en_set = {str(t).upper() for t in (enemies or ()) if t}
    en_list = sorted(en_set)
    if enemy_filter:
        ef = str(enemy_filter).upper()
        en_list = [e for e in en_list if e == ef]

    my_land = {q for q, t in ctrl_map.items() if t == me_u and ptype.get(q) == "land"}
    ally_set = {str(t).upper() for t in (ally_tags or ()) if t} - {me_u} - en_set
    ally_land = {q for q, t in ctrl_map.items() if t in ally_set and ptype.get(q) == "land"}
    friendly_land = my_land | ally_land
    # 计算与我方直控领土陆地连通的盟友省（例如德国-斯洛伐克借道前线），排除跨洲无关盟友战线
    connected_friendly = _bfs_expand(sorted(my_land), ally_land, adj) if (ally_land and my_land) else set(my_land)
    my_div_provs = {pid for pid, dv in (my_divs_by_prov or {}).items() if _div_count(dv) > 0}
    return en_list, en_set, my_land, friendly_land, connected_friendly, my_div_provs


def build_theatres(
    me_tag,
    enemies,
    ctrl_map,
    adj,
    ptype,
    p2st,
    my_divs_by_prov,
    enemy_divs_by_prov,
    combats_list,
    snapshot_ring,
    *,
    ally_tags=None,
    enemy_filter=None,
    max_theatres=6,
):
    """按 `(enemy_tag, 陆地连通域)` 聚合活跃地面战区，精确统计我军归属、可见敌军、泡泡与 7 日进展。"""
    en_list, en_set, my_land, friendly_land, connected_friendly, my_div_provs = _prepare_theatre_inputs(
        me_tag, enemies, enemy_filter, ally_tags, ctrl_map, adj, ptype, my_divs_by_prov
    )

    raw_theatres = []
    for e in en_list:
        raw_theatres.extend(
            _extract_enemy_raw_theatres(
                e, ctrl_map, adj, ptype, my_land, friendly_land, connected_friendly, my_div_provs
            )
        )
    if not raw_theatres:
        return []

    prov_owner_tid, prov_dist = _assign_friendly_provinces(raw_theatres, friendly_land, adj)
    our_divs_total, our_divs_front = _count_our_divs_by_theatre(
        raw_theatres, my_divs_by_prov, prov_owner_tid, prov_dist
    )

    out = [
        _build_theatre_record(
            rt,
            en_set,
            my_land,
            adj,
            p2st,
            enemy_divs_by_prov,
            combats_list,
            snapshot_ring,
            our_divs_total[rt["theatre_id"]],
            our_divs_front[rt["theatre_id"]],
        )
        for rt in raw_theatres
    ]
    # 优先级排序：活跃战斗数 > 双方投入总师数 > 前线省数
    out.sort(
        key=lambda r: (
            -int(r["active_combats"]),
            -(int(r["our_divs"]) + int(r["enemy_divs_visible"])),
            -int(r["front_provinces"]),
            r["theatre_id"],
        )
    )
    limit = max(1, int(max_theatres or 6))
    return out[:limit]
