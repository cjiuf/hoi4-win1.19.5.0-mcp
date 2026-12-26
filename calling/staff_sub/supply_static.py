# -*- coding: utf-8 -*-
"""补给模型静态地图数据解析与活体基础设施/容量计算辅助（拆自 staff_supply.py）。"""
from __future__ import annotations

import os
import re
import struct


def load_hubs(game_dir: str) -> set:
    """读取 map/supply_nodes.txt 中的补给枢纽省 ID 集合。"""
    out = set()
    try:
        path = os.path.join(game_dir, "map", "supply_nodes.txt")
        with open(path, encoding="latin-1") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 2:
                    try:
                        out.add(int(parts[1]))
                    except ValueError:
                        continue
    except OSError:
        return out
    return out


def load_rail_levels(game_dir: str) -> dict:
    """读取 map/railways.txt 返回 province_id -> 最高铁路等级。"""
    out = {}
    try:
        path = os.path.join(game_dir, "map", "railways.txt")
        with open(path, encoding="latin-1") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 3:
                    continue
                try:
                    lvl = int(parts[0])
                except ValueError:
                    continue
                for tok in parts[2:]:
                    try:
                        q = int(tok)
                    except ValueError:
                        continue
                    if lvl > out.get(q, 0):
                        out[q] = lvl
    except OSError:
        return out
    return out


def load_state_infra_static(game_dir: str) -> dict:
    """读取 history/states/*.txt 返回 state_id -> 开局基础基建等级。"""
    out = {}
    d = os.path.join(game_dir, "history", "states")
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return out
    for fn in names:
        if not fn.endswith(".txt"):
            continue
        try:
            with open(os.path.join(d, fn), encoding="utf-8", errors="replace") as fh:
                txt = fh.read()
        except OSError:
            continue
        m = re.search(r"\bid\s*=\s*(\d+)", txt)
        if not m:
            continue
        bm = re.search(r"infrastructure\s*=\s*(\d+)", txt)
        out[int(m.group(1))] = int(bm.group(1)) if bm else 0
    return out


def load_vp_levels(game_dir: str) -> dict:
    """读取 history/states/*.txt 返回 province_id -> 胜利点等级。"""
    out = {}
    d = os.path.join(game_dir, "history", "states")
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return out
    for fn in names:
        if not fn.endswith(".txt"):
            continue
        try:
            with open(os.path.join(d, fn), encoding="utf-8", errors="replace") as fh:
                txt = fh.read()
        except OSError:
            continue
        for block in re.findall(r"victory_points\s*=\s*\{([^}]*)\}", txt):
            nums = re.findall(r"\d+", block)
            if len(nums) >= 2:
                try:
                    q, lvl = int(nums[0]), int(nums[1])
                except ValueError:
                    continue
                if lvl > out.get(q, 0):
                    out[q] = lvl
    return out


def compute_land_reachable(me: str, ctrl: dict, caps: dict, adj: dict, max_depth: int = 400) -> set:
    """从首都出发沿己方实控陆地 BFS，返回陆路连通省份集合。"""
    starts = [q for q, t in caps.items() if t == me] or [q for q, t in ctrl.items() if t == me][:40]
    seen = set(starts)
    frontier = list(starts)
    depth = 0
    while frontier and depth < max_depth:
        depth += 1
        nxt = []
        for q in frontier:
            for r in adj.get(q, ()):
                if r not in seen and ctrl.get(r) == me:
                    seen.add(r)
                    nxt.append(r)
        frontier = nxt
    return seen


def compute_hub_distance(hubs_set: set, adj: dict, max_depth: int = 12) -> dict:
    """多源 BFS 计算每个省份到最近补给枢纽的陆地步数。"""
    dist = {q: 0 for q in hubs_set}
    frontier = list(hubs_set)
    depth = 0
    while frontier and depth < max_depth:
        depth += 1
        nxt = []
        for q in frontier:
            for r in adj.get(q, ()):
                if r not in dist:
                    dist[r] = depth
                    nxt.append(r)
        frontier = nxt
    return dist


def read_state_infrastructure(g, tag=None) -> dict:
    """读取本国拥有州在活内存中的基础设施与建筑等级。"""
    from domains._shared import BG_LEVEL, BG_TYPE_ID, CO_STATES, ST_BUILDINGS, ST_ID, _arr

    p = g.p
    g._load_buildings()
    byid = getattr(g, "_bld_by_id", {}) or {}
    out = {}
    for s in _arr(p, g._c(tag).ptr, CO_STATES):
        try:
            sid = p.i32(s + ST_ID)
        except OSError:
            continue
        blds = {}
        for b in _arr(p, s, ST_BUILDINGS):
            try:
                nm = byid.get(p.i32(b + BG_TYPE_ID))
                if nm:
                    blds[nm] = struct.unpack("<h", p.read(b + BG_LEVEL, 2))[0]
            except OSError:
                continue
        out[sid] = {"infra": blds.get("infrastructure", 0), "buildings": blds}
    return out


def compute_capacity(c, st_infra, static_infra, p2st, rails, vps, hubs_set, hdist, want, reachable):
    """按补给模型系数计算指定州集合内每个省的理论补给容量（单位：标准师）。"""
    out = {}
    for prov, sid in p2st.items():
        if sid not in want:
            continue
        st = st_infra.get(sid)
        foreign = st is None
        infra = static_infra.get(sid, 0) if foreign else st["infra"]
        rail = min(rails.get(prov, 0), 5)
        vp = vps.get(prov, 0)
        d = hdist.get(prov, 99)
        reach = max(c["reach_floor"], 1.0 - c["reach_falloff_per_province"] * d)
        cap = (c["base_divs"] + c["divs_per_infra"] * infra) * reach
        cap += min(c["rail_cap"], c["divs_per_rail"] * rail)
        cap += min(c["vp_cap_divs"], c["divs_per_vp"] * vp)
        if prov in hubs_set:
            cap += c["hub_divs"]
        isolated = False
        if reachable is not None and prov not in reachable:
            isolated = True
            cap *= c["isolated_factor"]
        if foreign:
            cap *= c["foreign_factor"]
        out[prov] = {
            "prov": prov, "state": sid, "infra": infra,
            "rail": rails.get(prov, 0), "vp": vp,
            "hub": prov in hubs_set, "dist": d, "foreign": foreign,
            "isolated": isolated, "cap_divs": round(cap, 2),
        }
    return out


def read_division_load(g, tag=None, limit=400) -> dict:
    """按省份聚合在场师数量、补给率与断补天数。"""
    rows = g.division_detail(tag, limit=limit)["divisions"]
    by = {}
    for r in rows:
        prov = r.get("province")
        if prov is None:
            continue
        d = by.setdefault(prov, {"prov": prov, "n": 0, "pcts": [], "ptrs": [], "oos": [], "moving": 0})
        d["n"] += 1
        mx, cur = r.get("max_supply"), r.get("army_current_supply_ratio")
        if mx and cur is not None:
            d["pcts"].append(max(0.0, min(2.0, cur / mx)))
        if r.get("out_of_supply_days") is not None:
            d["oos"].append(r["out_of_supply_days"])
        if r.get("moving"):
            d["moving"] += 1
        if r.get("ptr"):
            d["ptrs"].append(r["ptr"])
    for d in by.values():
        pcts, oos = d.pop("pcts"), d.pop("oos")
        d["pct"] = round(sum(pcts) / len(pcts), 3) if pcts else None
        d["pct_min"] = round(min(pcts), 3) if pcts else None
        d["oos_days"] = round(sum(oos) / len(oos), 1) if oos else None
    return by
