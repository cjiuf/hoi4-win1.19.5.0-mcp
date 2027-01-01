# -*- coding: utf-8 -*-
"""陆地寻路基础层：常量、错误缓冲管理、实时图拓扑 BFS、安全中继与师/集团军解析。"""
from __future__ import annotations

import struct
import sys
from collections import deque
from typing import Any

# 命令标志位组合（与引擎右键移动/进攻调用点一致）
FLAG_SETS = {
    "move": (1, 2, 0, 0, 0, 0, 0),    # 右键移动调用点标志
    "attack": (1, 1, 0, 0, 0, 0, 1),  # 进攻调用点标志
}

# 师对象常用字段偏移（供 front_state 等复用）
A_ORG, A_STR, A_OOS, A_TMPL = 0x428, 0x420, 0x498, 0x3B8
DEFAULT_GARRISON = 1

# 装甲/机动模板关键字（防止被抽去后方枢纽死蹲坑）
_MOBILE_ARMOR_KEYS = (
    "panzer", "armor", "tank", "motor", "mechan", "mech", "schnelle",
    "坦克", "装甲", "反坦克", "自行", "摩步", "摩托", "机械",
)


def _path_hook(name: str, default: Any) -> Any:
    """优先从同包 pathing 门面读取符号，兼容双路径导入并确保 monkey-patch 自动透传。"""
    for mod_name in (
        f"{__package__}.pathing",
        "micro.pathing",
        "calling.micro.pathing",
    ):
        mod = sys.modules.get(mod_name)
        val = getattr(mod, name, default) if mod is not None else default
        if val is not default:
            return val
    return default


def _reset_errbuf(p, errbuf: int):
    """将错误缓冲重置为合法的空 libstdc++ SSO std::string，避免引擎拒收命令时写空指针崩溃。"""
    if sys.platform == "win32":
        return
    if errbuf:
        p.write(errbuf, struct.pack("<QQ", errbuf + 0x10, 0) + b"\0" * 16)


def _alloc_errbuf(g) -> int:
    """为单批移动命令分配独立的 32 字节 SSO std::string 缓冲；Windows 端直接返回 0。"""
    if sys.platform == "win32":
        return 0
    p = g.p
    buf = g.malloc(0x20)
    _path_hook("_reset_errbuf", _reset_errbuf)(p, buf)
    return buf


def _fx(p, a):
    """将引擎 1e5 定点数转换为浮点数。"""
    return p.i64(a) / 1e5


def _allowed_tags(g):
    """返回陆地寻路允许通行的国家标签集合（本国与同阵营盟友）。"""
    tags = set()
    try:
        tags.add(g.player().tag)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('micro._path_graph._allowed_tags', _diag_e)
    try:
        for t in (g.faction_members() or {}).get("members") or []:
            if isinstance(t, str) and len(t) == 3:
                tags.add(t)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('micro._path_graph._allowed_tags', _diag_e)
    return tags


def _live_province_map(g):
    """返回实时逐省控制图（统一复用 mapdata.live_province_map）。"""
    import mapdata
    return mapdata.live_province_map(g)


def mapdata_owner(g):
    """返回省份归属映射（透传 mapdata.province_owner_map）。"""
    import mapdata
    return mapdata.province_owner_map(g)


def _reconstruct_bfs_path(prev, src, dst):
    """沿 BFS 前驱字典回溯 src -> dst 的省份路径（不含起点 src）。"""
    out = []
    cur = dst
    while cur != src:
        out.append(cur)
        cur = prev[cur]
    out.reverse()
    return out


def _has_unsafe_shortcut(src, dst, max_len, owners, allowed, adj, ptype):
    """检查全陆地邻接图中是否存在长度 <= max_len 且途经非己方/盟友省的穿敌捷径。"""
    if not owners or not allowed or src == dst or max_len <= 1:
        return False
    q = deque([(src, False, 0)])
    best_clean = {src: 0}
    best_dirty = {}
    while q:
        u, dirty, d = q.popleft()
        if d >= max_len:
            continue
        nd = d + 1
        for nb in adj.get(u, ()):
            if ptype and ptype.get(nb) != "land":
                continue
            nb_unsafe = (nb != dst) and (owners.get(nb) not in allowed)
            ndirty = dirty or nb_unsafe
            if nb == dst:
                if ndirty:
                    return True
                continue
            best = best_dirty if ndirty else best_clean
            if best.get(nb, 999999) <= nd:
                continue
            best[nb] = nd
            q.append((nb, ndirty, nd))
    return False


def _pick_safe_relay(src, planned, owners, allowed, adj, ptype):
    """多跳安全路存在穿敌捷径风险时，选取最远的无穿敌捷径安全中继点。

    返回 `(effective_dst, relay_used, remaining_hops)`。
    """
    if not planned or len(planned) <= 1 or not owners or not allowed:
        return (planned[-1] if planned else src), False, 0
    has_shortcut = _path_hook("_has_unsafe_shortcut", _has_unsafe_shortcut)
    dst = planned[-1]
    if not has_shortcut(src, dst, len(planned), owners, allowed, adj, ptype):
        return dst, False, 0
    for k in range(len(planned) - 2, 0, -1):
        cand = planned[k]
        if not has_shortcut(src, cand, k + 1, owners, allowed, adj, ptype):
            return cand, True, (len(planned) - 1 - k)
    return planned[0], True, (len(planned) - 1)


def _land_path(g, src, dst, owners=None, allowed=None):
    """求 src -> dst 的最短合法陆地路径（不含 src）；中间省须归己方或盟友，终点可为敌省。"""
    import mapdata
    adj = mapdata.build_adjacency()
    _, ptype = mapdata.load_definitions()
    if owners is None:
        owners = _path_hook("_live_province_map", _live_province_map)(g)
    if allowed is None:
        allowed = _path_hook("_allowed_tags", _allowed_tags)(g)
    q = deque([src])
    prev = {src: None}
    while q:
        a = q.popleft()
        if a == dst:
            break
        for b in adj.get(a, ()):
            if b in prev or ptype.get(b) != "land":
                continue
            if b != dst and owners.get(b) not in allowed:
                continue
            prev[b] = a
            q.append(b)
    if dst not in prev:
        return None
    return _reconstruct_bfs_path(prev, src, dst)


def _border_provinces(g, target_tag):
    """返回本国控制、且与目标国陆地省直接接壤的边境省列表（不含盟友边境）。"""
    import mapdata
    target_tag = str(target_tag).upper()
    owners = _path_hook("_live_province_map", _live_province_map)(g)
    adj = mapdata.build_adjacency()
    _, ptype = mapdata.load_definitions()
    own = {g.player().tag}
    out = []
    for pid, tag in owners.items():
        if tag not in own or ptype.get(pid) != "land":
            continue
        for nb in adj.get(pid, ()):
            if owners.get(nb) == target_tag and ptype.get(nb) == "land":
                out.append(pid)
                break
    return sorted(out)


def _nearest_border_path(g, src, targets, owners=None, allowed=None):
    """求 src 到 targets 集合中任意省份的最短合法陆地路径。"""
    import mapdata
    adj = mapdata.build_adjacency()
    _, ptype = mapdata.load_definitions()
    if owners is None:
        owners = _path_hook("_live_province_map", _live_province_map)(g)
    if allowed is None:
        allowed = _path_hook("_allowed_tags", _allowed_tags)(g)
    target_set = set(targets)
    q = deque([src])
    prev = {src: None}
    hit = None
    while q:
        a = q.popleft()
        if a in target_set:
            hit = a
            break
        for b in adj.get(a, ()):
            if b in prev or ptype.get(b) != "land":
                continue
            if b not in target_set and owners.get(b) not in allowed:
                continue
            prev[b] = a
            q.append(b)
    if hit is None:
        return None
    return _reconstruct_bfs_path(prev, src, hit)


def _border_distances(g, src, targets, owners=None, allowed=None):
    """单次 BFS 计算 src 到 targets 内所有可达省的最短陆地跳数映射。"""
    import mapdata
    adj = mapdata.build_adjacency()
    _, ptype = mapdata.load_definitions()
    if owners is None:
        owners = _path_hook("_live_province_map", _live_province_map)(g)
    if allowed is None:
        allowed = _path_hook("_allowed_tags", _allowed_tags)(g)
    target_set = set(targets)
    q = deque([src])
    dist = {src: 0}
    out = {}
    while q and len(out) < len(target_set):
        a = q.popleft()
        for b in adj.get(a, ()):
            if b in dist or ptype.get(b) != "land":
                continue
            if b not in target_set and owners.get(b) not in allowed:
                continue
            dist[b] = dist[a] + 1
            if b in target_set:
                out[b] = dist[b]
            q.append(b)
    return out


def _other_neighbor_borders(owners, adj, ptype, me_tag, target_tag, ignore_tags=None):
    """计算我方除 target_tag 与忽略列表（如盟友/附庸）外，所有其他陆地邻国的边境省集合。"""
    me_u = str(me_tag).upper()
    tgt_u = str(target_tag).upper()
    ign = {me_u, tgt_u} | {str(x).upper() for x in (ignore_tags or ())}
    out = {}
    for prov, own in (owners or {}).items():
        if own != me_u:
            continue
        if ptype and ptype.get(prov) != "land":
            continue
        for nb in (adj or {}).get(prov, ()):
            if ptype and ptype.get(nb) != "land":
                continue
            nb_own = owners.get(nb)
            if not nb_own or nb_own in ign:
                continue
            out.setdefault(nb_own, set()).add(prov)
    return out


def _resolve_orders_group_ptr(g, orders_group, tag=None):
    """将集团军指针/十六进制串/中英文集团军名统一解析为 int 指针。"""
    if isinstance(orders_group, int):
        return orders_group
    if isinstance(orders_group, str):
        s = orders_group.strip()
        if hasattr(g, "_resolve_orders_group"):
            og_ptr, og_err, _cands = g._resolve_orders_group(s, tag=tag)
            if og_ptr:
                return int(og_ptr)
            raise ValueError(og_err or ("could not resolve orders_group %r" % (orders_group,)))
        if s.lower().startswith("0x"):
            return int(s, 16)
        if s.isdigit():
            return int(s)
        raise ValueError("orders_group %r could not be resolved to a pointer" % (orders_group,))
    return int(orders_group)


def _resolve(g, divisions=None, orders_group=None, tag=None):
    """解析目标师指针列表（显式师列表 > 集团军 > 全国全部陆军师）。"""
    import armyops
    if divisions:
        return [int(x, 16) if isinstance(x, str) else int(x) for x in divisions]
    if orders_group is not None:
        resolve_og = _path_hook("_resolve_orders_group_ptr", _resolve_orders_group_ptr)
        og_ptr = resolve_og(g, orders_group, tag=tag)
        return list(armyops.group_divisions(g, og_ptr))
    from domains._shared import CO_ARMIES, _arr
    c = g._c(tag)
    return list(_arr(g.p, c.ptr, CO_ARMIES))


def _is_mobile_or_armor_division(g, d):
    """纯只读判断单个师是否属于装甲/摩步/机步机动模板，防止被抽去后方枢纽死蹲坑。"""
    try:
        import divreserve as _dr
        tmpl = g.p.u64(int(d) + _dr.CDIV_TEMPLATE)
        tname = str(_dr.template_name(g, tmpl) or "").lower()
        return any(k in tname for k in _MOBILE_ARMOR_KEYS)
    except Exception:
        return False
