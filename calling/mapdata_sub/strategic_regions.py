# -*- coding: utf-8 -*-
"""C-L1 静态地图数据：解析游戏目录 `map/strategicregions/*.txt` 战略空域/海域映射。

从 `front_topology_sub.static_data` 下沉至 `mapdata_sub/`，供 `armyops_sub`（C-L1）
与 `front_topology_sub`（C-L2）单向共享，彻底消除 C-L1 → C-L2 逆向依赖。
"""
from __future__ import annotations

import os
import re

import diag as _diag
from pdx_parser import (
    find_game_dir as _game_dir,
    iter_named_blocks as _iter_named_blocks,
    strip_comments as _strip_comments,
)
import session_state as _SS

_STRAT_REGIONS_CACHE = {}


def load_regions_disk_cache(disk_path, gd):
    """尝试从 safe_cache JSON 盘缓存反序列化战略空域映射。"""
    try:
        import safe_cache
        if not safe_cache.exists(disk_path):
            return None
        cached = safe_cache.load(disk_path)
        valid_schema = (
            isinstance(cached, dict)
            and cached.get("schema") == 1
            and cached.get("game_dir") == (gd or "")
            and isinstance(cached.get("regions"), dict)
        )
        if not valid_schema:
            return None
        p2r = {int(k): int(v) for k, v in (cached.get("prov_to_region") or {}).items()}
        regs = {}
        for k, v in cached["regions"].items():
            rid = int(k)
            rec = dict(v)
            rec["id"] = rid
            rec["provinces"] = [int(x) for x in (rec.get("provinces") or ())]
            regs[rid] = rec
        return {"prov_to_region": p2r, "regions": regs}
    except Exception as exc:
        _diag.warn("mapdata_sub.strategic_regions.load_cache", exc)
        return None


def save_regions_disk_cache(disk_path, gd, prov_to_region, regions):
    """将战略空域映射持久化到 safe_cache JSON 文件。"""
    try:
        import safe_cache
        _SS.ensure_parent(disk_path)
        safe_cache.save(
            disk_path,
            {
                "schema": 1,
                "game_dir": gd or "",
                "prov_to_region": {str(k): v for k, v in prov_to_region.items()},
                "regions": {str(k): v for k, v in regions.items()},
            },
            fmt="json",
        )
    except Exception as exc:
        _diag.warn("mapdata_sub.strategic_regions.save_cache", exc)


def load_region_loc_names(gd):
    """读取战略空域本地化显示名映射，失败返回空字典。"""
    try:
        import navalregions as _nr
        return _nr._parse_names(gd) or {}
    except Exception as exc:
        _diag.warn("mapdata_sub.strategic_regions.loc_names", exc)
        return {}


def parse_strategic_region_file(path, fn, names, regions, prov_to_region):
    """解析单个 `map/strategicregions/*.txt` 文件并回填 regions / prov_to_region。"""
    try:
        with open(path, encoding="utf-8", errors="replace") as _fh:
            raw = _fh.read()
    except OSError:
        return
    text = _strip_comments(raw)
    fallback_name = fn[:-4].split("-", 1)[-1].strip()
    for body in _iter_named_blocks(text, "strategic_region"):
        m_id = re.search(r"\bid\s*=\s*(\d+)", body)
        if not m_id:
            continue
        rid = int(m_id.group(1))
        m_nm = re.search(r'\bname\s*=\s*"([^"]+)"', body)
        m_nt = re.search(r"\bnaval_terrain\s*=\s*([A-Za-z_]+)", body)
        m_pr = re.search(r"\bprovinces\s*=\s*\{([^}]*)\}", body, re.S)
        provs = [int(x) for x in re.findall(r"\d+", m_pr.group(1))] if m_pr else []
        nkey = m_nm.group(1) if m_nm else ("STRATEGICREGION_%d" % rid)
        disp = names.get(nkey) or fallback_name or nkey
        regions[rid] = {
            "id": rid,
            "name_key": nkey,
            "name": disp,
            "is_naval": bool(m_nt),
            "naval_terrain": m_nt.group(1) if m_nt else None,
            "provinces": provs,
        }
        for pid in provs:
            prov_to_region[pid] = rid


def scan_strategic_regions_dir(gd):
    """遍历游戏目录的 `map/strategicregions` 生成完整战略空域索引。"""
    prov_to_region = {}
    regions = {}
    if not gd:
        return {"prov_to_region": prov_to_region, "regions": regions}
    sr_dir = os.path.join(gd, "map", "strategicregions")
    if not os.path.isdir(sr_dir):
        return {"prov_to_region": prov_to_region, "regions": regions}
    names = load_region_loc_names(gd)
    for fn in sorted(os.listdir(sr_dir)):
        if fn.lower().endswith(".txt"):
            parse_strategic_region_file(os.path.join(sr_dir, fn), fn, names, regions, prov_to_region)
    return {"prov_to_region": prov_to_region, "regions": regions}


def load_strategic_regions(game_dir=None, force=False, *, cache=None, game_dir_fn=None):
    """静态解析 `map/strategicregions/*.txt` -> `{"prov_to_region": {pid: rid}, "regions": {rid: {...}}}`。"""
    resolver = game_dir_fn or _game_dir
    gd = resolver(game_dir)
    store = _STRAT_REGIONS_CACHE if cache is None else cache
    cache_key = ("strat_regions", gd or "")
    if not force and cache_key in store:
        return store[cache_key]

    disk_path = _SS.state_path("strat_regions_map.json")
    if not force and not game_dir:
        cached = load_regions_disk_cache(disk_path, gd)
        if cached is not None:
            store[cache_key] = cached
            return cached

    out = scan_strategic_regions_dir(gd)
    store[cache_key] = out
    if not game_dir and out["regions"]:
        save_regions_disk_cache(disk_path, gd, out["prov_to_region"], out["regions"])
    return out
