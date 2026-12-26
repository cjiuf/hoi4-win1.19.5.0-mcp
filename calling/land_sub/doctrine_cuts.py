"""战区连通域、包围袋识别与多格包围切口（graph cut）搜索纯算法模块。"""
from __future__ import annotations

from itertools import combinations
import time

# common/defines/00_defines.lua
SUPPLY_GRACE_H = 72

# find_cut 规模与时间预算硬闸（防止苏德等超长战线卡顿简报）
FIND_CUT_MAX_CANDIDATES = 18
FIND_CUT_MAX_TILES = 3
FIND_CUT_TIME_BUDGET_MS = 120


def components(nodes, adj, exclude=()):
    """计算 `nodes` 剔除 `exclude` 后的全部无向连通分量。"""
    seen, out = set(exclude), []
    for start in nodes:
        if start in seen:
            continue
        comp, stack = set(), [start]
        seen.add(start)
        while stack:
            cur = stack.pop()
            comp.add(cur)
            for n in adj.get(cur, ()):
                if n in nodes and n not in seen:
                    seen.add(n)
                    stack.append(n)
        out.append(comp)
    return out


def find_pockets(th, exclude=()):
    """识别与敌方首都/本土主连通域切断联系的敌方包围袋。"""
    comps = components(th.enemy_land, th.adj, exclude)
    if not comps:
        return []
    # 若 exclude 恰好覆盖敌国全部首都省（模拟夺取首都），引擎会迁都至剩余最大连通域，
    # 不得把敌国剩余本土误判为全图包围袋。
    has_cap = any(comp & th.capitals for comp in comps)
    eff_caps = th.capitals if has_cap else max(comps, key=len)
    out = []
    for comp in comps:
        if comp & eff_caps:
            continue
        divs = [d for q in comp for d in th.enemy_divs.get(q, ())]
        if not divs:
            continue
        starving = [d for d in divs if th.oos.get(d, 0) > 0]
        ripe = [d for d in divs if th.oos.get(d, 0) >= SUPPLY_GRACE_H // 24]
        out.append({
            "provinces": comp,
            "divisions": divs,
            "count": len(divs),
            "starving": len(starving),
            "ripe": len(ripe),
            "max_oos_days": max((th.oos.get(d, 0) for d in divs), default=0),
            "min_supply": round(min((th.supply.get(d, 1.0) for d in divs), default=1.0), 2),
        })
    return out


def cut_gain(th, tile, already_pocketed):
    """夺取单个敌省 `tile` 能新增包围的敌师数与对应省集合。"""
    if tile not in th.enemy_land:
        return 0, set()
    return cut_gain_set(th, (tile,), already_pocketed)


def cut_gain_set(th, tiles, already_pocketed):
    """夺取整个 `tiles` 集合后能新增包围的敌师数与对应省集合。"""
    tiles = set(tiles)
    if not tiles <= th.enemy_land:
        return 0, set()
    trapped, provs = 0, set()
    for pk in find_pockets(th, exclude=tiles):
        new = [d for d in pk["divisions"] if d not in already_pocketed]
        if new:
            trapped += len(new)
            provs |= pk["provinces"]
    return trapped, provs


def cut_candidates(th, max_candidates, depth):
    """从与我方师接壤的敌省向外扩 `depth` 环，按前线优先与守军最少排序并截断。"""
    front = set()
    for q in th.my_divs:
        for n in th.adj.get(q, ()):
            if n in th.enemy_land:
                front.add(n)
    ring, frontier = set(), set(front)
    for _ in range(max(0, int(depth) - 1)):
        nxt = set()
        for q in frontier:
            for n in th.adj.get(q, ()):
                if n in th.enemy_land and n not in front and n not in ring:
                    nxt.add(n)
        ring |= nxt
        frontier = nxt
        if not frontier:
            break

    def rank(q):
        return (0 if q in front else 1, len(th.enemy_divs.get(q, ())), q)

    return sorted(front | ring, key=rank)[:max_candidates]


def find_cut(
    th,
    already_pocketed,
    terrain_table,
    default_terrain,
    max_tiles=FIND_CUT_MAX_TILES,
    max_candidates=FIND_CUT_MAX_CANDIDATES,
    depth=3,
    time_budget_ms=FIND_CUT_TIME_BUDGET_MS,
):
    """在规模与时间预算硬闸内搜索最优单/双/三格包围切口。"""
    eff_cands = max(1, min(int(max_candidates), FIND_CUT_MAX_CANDIDATES))
    eff_tiles = max(1, min(int(max_tiles), FIND_CUT_MAX_TILES))
    deadline = time.perf_counter() + max(0.001, float(time_budget_ms) / 1000.0)

    cands = cut_candidates(th, eff_cands, depth)
    if not cands:
        return None
    already = set(already_pocketed or ())
    for k in range(1, eff_tiles + 1):
        best = None
        for combo in combinations(cands, k):
            if time.perf_counter() >= deadline:
                break
            n, provs = cut_gain_set(th, combo, already)
            if n <= 0:
                continue
            cost = sum(len(th.enemy_divs.get(q, ())) for q in combo)
            terr = sum(-terrain_table.get(th.terrain_of(q), default_terrain)["attack"] for q in combo)
            key = (n, -cost, -terr)
            if best is None or key > best["key"]:
                best = {"key": key, "tiles": set(combo), "trapped": n, "pocket": provs, "cost": cost}
        if best:
            best.pop("key")
            best["size"] = k
            return best
        if time.perf_counter() >= deadline:
            break
    return None


def find_cuts(
    th,
    already_pocketed,
    terrain_table,
    default_terrain,
    *,
    max_results=3,
    min_trapped=1,
    max_tiles=FIND_CUT_MAX_TILES,
    max_candidates=FIND_CUT_MAX_CANDIDATES,
    depth=3,
    time_budget_ms=FIND_CUT_TIME_BUDGET_MS,
):
    """在统一时间与规模硬闸内搜索最多 `max_results` 条非冗余包围切口，供态势雷达消费。"""
    eff_cands = max(1, min(int(max_candidates), FIND_CUT_MAX_CANDIDATES))
    eff_tiles = max(1, min(int(max_tiles), FIND_CUT_MAX_TILES))
    deadline = time.perf_counter() + max(0.001, float(time_budget_ms) / 1000.0)

    cands = cut_candidates(th, eff_cands, depth)
    if not cands:
        return []
    already = set(already_pocketed or ())
    found, seen_small = [], []

    for k in range(1, eff_tiles + 1):
        for combo in combinations(cands, k):
            if time.perf_counter() >= deadline:
                break
            cset = set(combo)
            n, provs = cut_gain_set(th, combo, already)
            if n < min_trapped:
                continue
            if any(prev_t <= cset and n <= prev_n for prev_t, prev_n in seen_small):
                continue
            cost = sum(len(th.enemy_divs.get(q, ())) for q in combo)
            terr = sum(-terrain_table.get(th.terrain_of(q), default_terrain)["attack"] for q in combo)
            seen_small.append((cset, n))
            found.append({
                "key": (n, -k, -cost, -terr),
                "tiles": cset, "trapped": n, "pocket": provs, "cost": cost, "size": k,
            })
        if time.perf_counter() >= deadline:
            break

    found.sort(key=lambda r: r["key"], reverse=True)
    out, used_pockets = [], []
    for item in found:
        if len(out) >= int(max_results):
            break
        if any(item["pocket"] == up for up in used_pockets):
            continue
        used_pockets.append(item["pocket"])
        item.pop("key", None)
        out.append(item)
    return out
