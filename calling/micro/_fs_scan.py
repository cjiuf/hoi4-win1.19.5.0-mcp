# -*- coding: utf-8 -*-
"""战区全图态势构建层：实控图叠加、边境与本土连通、二线预备带与姐妹战线保护区。"""
from __future__ import annotations

from collections import Counter, deque

from ._fs_divisions import _scan_country_locked
from ._fs_meta import _capital_province, _fs_hook, _vp_provinces
from . import _path_graph as _pgraph
from .state_io import _load_front_state


def _split_our_divisions(ours):
    """将我方全量师拆分为保留师（伞兵/矛头/手动）与常规填线师，并记录己方实际站位省。"""
    all_ours = list(ours)
    friendly_occupied = {r["prov"] for r in all_ours if r.get("prov") is not None}
    reserved, para, spearhead, manual, line_ours = [], [], [], [], []
    for r in ours:
        if not r.get("reserved"):
            line_ours.append(r)
            continue
        reserved.append(r)
        reason = str(r.get("reserved_reason") or "")
        if reason.startswith(("template:", "order:")):
            para.append(r)
        elif r.get("army_role") == "spearhead":
            spearhead.append(r)
        elif r.get("army_role") == "manual":
            manual.append(r)
    return all_ours, friendly_occupied, reserved, para, spearhead, manual, line_ours


def _group_by_province(rows):
    """按非空当前省份 ID 将师列表聚合为字典。"""
    grouped = {}
    for r in rows:
        if r["prov"] is not None:
            grouped.setdefault(r["prov"], []).append(r)
    return grouped


def _resolve_live_ctrl_and_enemies(
    g, player_tag, target_tag, all_ours, theirs, theirs_by, friendly_occupied, ptype
):
    """结合全量我方师与敌师计算实时逐省控制权，并强锚定己军站住的无敌陆地省。"""
    import mapdata
    tagged = (
        [dict(r, tag=player_tag) for r in all_ours]
        + [dict(r, tag=target_tag) for r in theirs]
    )
    ctrl = mapdata.province_controller_map(g, divisions=tagged)
    for fp in friendly_occupied:
        if fp not in theirs_by and ptype.get(fp) == "land" and ctrl.get(fp) == target_tag:
            ctrl[fp] = player_tag
    enemy_provs = set()
    for p, t in ctrl.items():
        if t != target_tag or ptype.get(p) != "land":
            continue
        if p in friendly_occupied and p not in theirs_by:
            continue
        enemy_provs.add(p)
    return ctrl, enemy_provs


def _compute_border_provinces(ctrl, adj, ptype, player_tag, target_tag, ours_by, theirs_by):
    """计算本国对 target_tag 的实际陆地边境省，并纳入占领进行中的前伸省。"""
    border = []
    for p, t in ctrl.items():
        if ptype.get(p) != "land":
            continue
        if t != player_tag and p not in ours_by:
            continue
        if any(ctrl.get(q) == target_tag and ptype.get(q) == "land" for q in adj.get(p, ())):
            border.append(p)
    for p in list(ours_by):
        if p in border or ptype.get(p) != "land":
            continue
        if any(ctrl.get(q) == target_tag or q in theirs_by for q in adj.get(p, ())):
            border.append(p)
            ctrl[p] = player_tag
    return sorted(set(border))


def _compute_home_provinces(border, adj, ptype, ctrl, own):
    """从边境省出发做 BFS，计算与前线陆地连通的本土省份闭包。"""
    home = set(border)
    dq = deque(border)
    while dq:
        a = dq.popleft()
        for b in adj.get(a, ()):
            if b in home or ptype.get(b) != "land":
                continue
            if ctrl.get(b) not in own:
                continue
            home.add(b)
            dq.append(b)
    return home


def _collect_two_hop_vps(g, border_set, second_line, home, adj, ptype):
    """收集距边境两跳以内的己方本土 VP 省与首都省，作为战略预备枢纽优先候选。"""
    vp_set = _fs_hook("_vp_provinces", _vp_provinces)()
    two_hop_vps = set()
    for sl in sorted(second_line):
        if sl in vp_set:
            two_hop_vps.add(sl)
        for nb2 in adj.get(sl, ()):
            if nb2 in border_set or nb2 not in home:
                continue
            if ptype.get(nb2) == "land" and nb2 in vp_set:
                two_hop_vps.add(nb2)
    capital_prov = _fs_hook("_capital_province", _capital_province)(g)
    if capital_prov and capital_prov in home and capital_prov not in border_set:
        two_hop_vps.add(capital_prov)
    return two_hop_vps, capital_prov


def _compute_reserve_belt(g, border, home, adj, ptype):
    """计算二线战略预备带（second_line）、最多 7 个间隔预备枢纽与每枢纽 2 师配额。"""
    border_set = set(border)
    second_line = {
        nb
        for bp in border
        for nb in adj.get(bp, ())
        if nb not in border_set and nb in home and ptype.get(nb) == "land"
    }
    two_hop_vps, capital_prov = _collect_two_hop_vps(
        g, border_set, second_line, home, adj, ptype
    )
    ranked = sorted(
        second_line | two_hop_vps,
        key=lambda p: (
            0 if p in two_hop_vps else 1,
            -sum(1 for nb in adj.get(p, ()) if nb in border_set),
            p,
        ),
    )
    reserve_hubs = []
    for cand_p in ranked:
        if len(reserve_hubs) >= 7:
            break
        if cand_p not in two_hop_vps and any(cand_p in adj.get(h, ()) for h in reserve_hubs):
            continue
        reserve_hubs.append(cand_p)
    return second_line, reserve_hubs, {h: 2 for h in reserve_hubs}, capital_prov


def _compute_other_front_zone(g, target_tag, border_set, home, adj, ptype):
    """读取其余已配置姐妹战线的边境省及其一跳后方保护带。"""
    other_front, other_front_zone = set(), set()
    try:
        dirs = (_load_front_state() or {}).get("directives") or {}
        for ot in dirs:
            if str(ot).upper() == target_tag:
                continue
            ob = set(_pgraph._border_provinces(g, ot))
            if not ob:
                continue
            other_front |= ob
            other_front_zone |= ob
            for op in ob:
                for nb in adj.get(op, ()):
                    if nb in home and ptype.get(nb) == "land" and nb not in border_set:
                        other_front_zone.add(nb)
    except Exception:
        return set(), set()
    return other_front, other_front_zone


def _count_attack_moves(ours, enemy_provs):
    """统计我方各省发起进攻（attacking_from）与目标敌省受攻（attacking_into）计数。"""
    atk_from, atk_into = Counter(), Counter()
    for r in ours:
        path = r.get("path") or []
        if not r["moving"] or not path or path[-1] not in enemy_provs:
            continue
        if r["prov"] is not None:
            atk_from[r["prov"]] += 1
        atk_into[path[-1]] += 1
    return atk_from, atk_into


def _build_front_counters(ours, theirs, border, adj, ctrl, ptype, enemy_provs, target_tag):
    """统计敌军行军威胁省、己军驻守/在途/进攻计数与每边境省邻接敌陆省列表。"""
    threatened = set()
    for r in theirs:
        path = r.get("path")
        if path and ptype.get(path[-1]) == "land":
            threatened.add(path[-1])
    staying = Counter(r["prov"] for r in ours if not r["moving"])
    incoming = Counter(r["path"][-1] for r in ours if r["path"])
    atk_from, atk_into = _count_attack_moves(ours, enemy_provs)
    enemy_neighbors = {
        p: [q for q in adj.get(p, ()) if ctrl.get(q) == target_tag and ptype.get(q) == "land"]
        for p in border
    }
    return threatened, staying, incoming, atk_from, atk_into, enemy_neighbors


def _scan_both_sides(g, target_tag):
    """在单次 attach 会话内连续扫描我方与目标敌国的全部师列表。"""
    scan_fn = _fs_hook("_scan_country_locked", _scan_country_locked)
    own_attach = g._inj is None
    if own_attach:
        g.attach()
    try:
        return scan_fn(g, None), scan_fn(g, target_tag)
    finally:
        if own_attach:
            g.detach()


def _front_state(g, target_tag):
    """单次 attach 会话收集实时地图控制权、我敌双方师态势、二线预备带与姐妹战线保护区。"""
    import mapdata

    target_tag = str(target_tag).upper()
    state_owners, _ = mapdata.province_owner_map(g)
    adj = mapdata.build_adjacency()
    _, ptype = mapdata.load_definitions()
    terrain = mapdata.load_terrain()
    own = _pgraph._allowed_tags(g)

    ours_raw, theirs = _scan_both_sides(g, target_tag)
    (
        all_ours, friendly_occupied, reserved_rows,
        para_rows, spearhead_rows, manual_rows, ours,
    ) = _split_our_divisions(ours_raw)
    ours_by = _group_by_province(ours)
    theirs_by = _group_by_province(theirs)

    try:
        player_tag = g.player_tag()
    except Exception:
        player_tag = next(iter(own), "ENG")

    ctrl, enemy_provs = _resolve_live_ctrl_and_enemies(
        g, player_tag, target_tag, all_ours, theirs, theirs_by, friendly_occupied, ptype
    )
    border = _compute_border_provinces(
        ctrl, adj, ptype, player_tag, target_tag, ours_by, theirs_by
    )
    home = _compute_home_provinces(border, adj, ptype, ctrl, own)
    home_count = sum(1 for r in ours if r["prov"] in home)
    second_line, reserve_hubs, reserve_req, capital_prov = _compute_reserve_belt(
        g, border, home, adj, ptype
    )
    other_front, other_front_zone = _compute_other_front_zone(
        g, target_tag, set(border), home, adj, ptype
    )
    threatened, staying, incoming, atk_from, atk_into, enemy_neighbors = _build_front_counters(
        ours, theirs, border, adj, ctrl, ptype, enemy_provs, target_tag
    )
    return {
        "target_tag": target_tag,
        "owners": ctrl, "state_owners": state_owners,
        "adj": adj, "ptype": ptype, "terrain": terrain,
        "own_tags": own, "enemy_provs": enemy_provs, "border": border,
        "friendly_occupied_provs": friendly_occupied,
        "other_front": other_front, "other_front_zone": other_front_zone,
        "threatened": threatened,
        "home_provs": home, "home_count": home_count,
        "second_line": second_line, "reserve_hubs": reserve_hubs,
        "reserve_req": reserve_req, "capital_prov": capital_prov,
        "ours": ours, "theirs": theirs,
        "reserved": reserved_rows, "reserved_count": len(reserved_rows),
        "para_rows": para_rows, "para_count": len(para_rows),
        "spearhead_rows": spearhead_rows, "manual_rows": manual_rows,
        "ours_by": ours_by, "theirs_by": theirs_by,
        "staying": staying, "incoming": incoming,
        "attacking_from": atk_from, "attacking_into": atk_into,
        "enemy_neighbors": enemy_neighbors,
    }
