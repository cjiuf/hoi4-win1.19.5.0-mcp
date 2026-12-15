# -*- coding: utf-8 -*-
"""前线驻防配额、留守保护、进攻发起省校验与可用机动预备池计算层。"""
from __future__ import annotations

from ._fs_meta import (
    MOVE_ORG_PCT,
    MOVE_STR_PCT,
    _fs_hook,
    _own_or_held,
)


def _province_pressure(st, p):
    """统计边境省 p 面对的邻接敌军总师数与正在向该省行军的敌师数。"""
    nbrs = st["enemy_neighbors"].get(p) or []
    adj_divs = sum(len(st["theirs_by"].get(q, [])) for q in nbrs)
    inc = 0
    for r in st["theirs"]:
        path = r.get("path")
        if path and path[-1] == p:
            inc += 1
    return adj_divs, inc


def _hold_stance_garrison(st):
    """防守/备战姿态的每省驻防配额：受压省 3 师、常规 2 师，再按总上限从低压省起削至最低 1 师。"""
    border = st["border"]
    # 总上限：至少每边境省 1 师，常规封顶 min(省数 * 3, 30)，避免防御线吸干全军预备池
    hold_cap = max(len(border), min(len(border) * 3, 30))
    req, pressure = {}, {}
    for p in border:
        adj_divs, inc = _province_pressure(st, p)
        pressure[p] = inc * 10 + adj_divs
        req[p] = 3 if (inc > 0 or adj_divs >= 6) else 2
    guard = 0
    max_iter = 4 * max(1, len(req))
    while sum(req.values()) > hold_cap and guard < max_iter:
        guard += 1
        cand = [p for p in req if req[p] > 1]
        if not cand:
            break
        cand.sort(key=lambda p: (pressure.get(p, 0), -req[p]))
        req[cand[0]] -= 1
    return req


def _offensive_stance_garrison(st):
    """进攻姿态的每省驻防配额：常规 1 师、受压省 2 师，整线封顶 60% 本土师并叠加密集二线枢纽配额。"""
    border = st["border"]
    req = {}
    for p in border:
        adj_divs, inc = _province_pressure(st, p)
        req[p] = 2 if (inc > 0 or adj_divs >= 4) else 1
    home_n = int(st.get("home_count") or len(st["ours"]))
    cap = max(max(1, len(border)), int(home_n * 0.60))
    while sum(req.values()) > cap:
        p = max(req, key=lambda x: req[x])
        if req[p] <= 2:
            break
        req[p] -= 1
    for h, n in (st.get("reserve_req") or {}).items():
        req[int(h)] = int(n)
    return req


def _required_garrison(st, directive=None):
    """按当前战区姿态计算各边境省与二线战略预备枢纽的动态驻防配额。"""
    directive = directive or {}
    stance = str(directive.get("stance") or st.get("stance") or "balanced_attack").lower()
    if stance in ("hold", "prepare", "defend", "defend_only"):
        return _hold_stance_garrison(st)
    return _offensive_stance_garrison(st)


def _needed(enemy_n):
    """返回对驻有 enemy_n 个敌师的目标省发起进攻所需的我方最少进攻师数。"""
    enemy_n = int(enemy_n or 0)
    if enemy_n <= 0:
        return 1
    if enemy_n == 1:
        return 2
    if enemy_n == 2:
        return 3
    return min(6, enemy_n + 2)


def _other_enemy_neighbors(st, p, target):
    """查找发起省 p 除主攻目标 target 以外的其他敌控或敌军驻守邻省。"""
    other = [q for q in (st["enemy_neighbors"].get(p) or []) if q != target]
    if other:
        return other
    target_tag = st["target_tag"]
    owners = st["owners"]
    theirs_by = st["theirs_by"]
    for q in st["adj"].get(p, ()):
        if q != target and (owners.get(q) == target_tag or theirs_by.get(q)):
            other.append(q)
    return other


def _attack_keep(st, p, target):
    """计算从发起省 p 进攻 target 时，p 为防御侧翼必须留守的最少驻军数。"""
    staying = int(st["staying"].get(p, 0))
    if staying <= 0:
        return 0
    other_nbrs = _other_enemy_neighbors(st, p, target)
    if not other_nbrs:
        enemy_n = len(st["theirs_by"].get(target, []))
        recent = st.get("recent_captured") or set()
        keep = 1 if (p in recent or enemy_n > 0) else 0
    else:
        flank_divs = sum(len(st["theirs_by"].get(q, [])) for q in other_nbrs)
        keep = 2 if flank_divs >= 5 else 1
    return max(0, min(keep, staying))


def _lock_valid(st, q):
    """判断已锁定的集结突破目标省 q 是否仍然有效且值得继续集结。"""
    if q is None:
        return False
    q = int(q)
    if st["owners"].get(q) != st["target_tag"]:
        return False
    if q not in st["enemy_provs"]:
        return False
    own_or_held = _fs_hook("_own_or_held", _own_or_held)
    if not any(own_or_held(st, p) for p in st["adj"].get(q, ())):
        return False
    return len(st["theirs_by"].get(q, [])) < 5


def _launch_provs(st, q):
    """返回能够直接跨界进攻敌省 q 的全部己控/己占陆地邻省（升序）。"""
    own_or_held = _fs_hook("_own_or_held", _own_or_held)
    return sorted(p for p in st["adj"].get(q, ()) if own_or_held(st, p))


def _div_quality(r):
    """按组织度 60% + 编制 40% 计算单师综合战斗力降序键。"""
    return -(r["org_pct"] * 0.6 + r["str_pct"] * 0.4)


def _border_surplus_candidates(st, p, rows, req, other_front):
    """提取边境省 p 超过驻防配额且满足机动作战底线的富余静止师。"""
    surplus = st["staying"].get(p, 0) - max(req.get(p, 1), other_front.get(p, 0))
    if surplus <= 0:
        return []
    cand = [
        r for r in rows
        if not r["moving"]
        and r["org_pct"] >= MOVE_ORG_PCT
        and r["str_pct"] >= MOVE_STR_PCT
    ]
    cand.sort(key=_div_quality)
    return [(p, r) for r in cand[:surplus]]


def _rear_surplus_candidates(st, p, rows, req, other_front, need_pool):
    """提取非边境己控/己占省 p 的可调动预备师（保留预备枢纽与姐妹战线配额）。"""
    if not _fs_hook("_own_or_held", _own_or_held)(st, p):
        return []
    cand = [r for r in rows if not r["moving"]]
    if not cand:
        return []
    keep_n = max(int(req.get(p, 0) or 0), int(other_front.get(p, 0) or 0))
    if keep_n:
        cand.sort(key=_div_quality)
        cand = cand[keep_n:]
        if not cand:
            return []
    if need_pool and st.get("home_provs") and p not in st["home_provs"]:
        return []
    over_stacked = 0 if st["staying"].get(p, 0) > 6 else 1
    cand.sort(
        key=lambda r: (
            over_stacked,
            0 if r.get("role") == "spearhead" else 1,
            _div_quality(r),
        )
    )
    return [(p, r) for r in cand]


def _free_pool(g, st, req, need_pool=True, locked=None):
    """收集全战区可在不造成新缺口的前提下抽调的机动预备师列表 `[(prov, row), ...]`。"""
    pool = []
    border = set(st["border"])
    locked_set = {int(x) for x in (locked or ())}
    locked_set |= {int(x) for x in (st.get("recent_captured") or ())}
    other_front = {int(p): 1 for p in (st.get("other_front") or ())}
    for p, rows in st["ours_by"].items():
        if st["ptype"].get(p) != "land" or p in locked_set:
            continue
        if p in border:
            pool.extend(_border_surplus_candidates(st, p, rows, req, other_front))
        else:
            pool.extend(_rear_surplus_candidates(st, p, rows, req, other_front, need_pool))
    return pool
