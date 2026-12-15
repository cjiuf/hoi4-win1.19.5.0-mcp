# -*- coding: utf-8 -*-
"""战区态势静态数据解析、通用常量/缓存与 14 天控制省环形快照。"""
from __future__ import annotations

import os
import re

from pdx_parser import (
    find_game_dir as _game_dir,
    iter_named_blocks as _iter_named_blocks,
    strip_comments as _strip_comments,
)
import session_state as _SS

from front_topology_sub._facade import ft_hook

# ------------------------------------------------------------------ 进程内缓存与会话状态
_STATIC_CACHE = {}

# 14 天环形控制省快照：key=(pid, me_tag) -> [{"day": int, "date_raw": int, "our": frozenset, "by_enemy": {tag: frozenset}}]
_CTRL_SNAPSHOT_RING = {}
_SS.register_cache("front_topology._CTRL_SNAPSHOT_RING", container=_CTRL_SNAPSHOT_RING)

MAX_SNAPSHOT_DAYS = 14
BRIEF_FRONT_MAX_TOKENS = 150

_TERRAIN_PENALTY_RANK = {
    "mountain": 5,
    "marsh": 4,
    "urban": 3,
    "jungle": 3,
    "hills": 2,
    "forest": 1,
    "desert": 0,
    "plains": 0,
}

_FIGHTER_KEYS = ("fighter", "heavy_fighter", "cv_fighter", "jet_fighter")
_CAS_KEYS = ("cas", "cv_cas", "tac_bomber")
_TRANSPORT_KEYS = ("transport", "transport_plane")


def _estimate_tokens(text):
    """与 turnengine._estimate_tokens 同口径估算 BPE token 数。"""
    if not text:
        return 0
    ascii_n = sum(1 for ch in text if ord(ch) < 128)
    non_ascii_n = len(text) - ascii_n
    return max(1, int(round(ascii_n / 4.0 + non_ascii_n * 0.7)))


def _state_name(sid):
    """按州 ID 查静态元数据中的州名，失败时回退为 STATE_<id>。"""
    if sid is None:
        return "?"
    try:
        import statemeta
        meta = statemeta.state_meta(int(sid)) or {}
        nm = meta.get("name")
        if nm:
            return str(nm)
    except Exception:
        pass
    return "STATE_%s" % sid


# ------------------------------------------------------------------ 静态解析：战略空域
def _load_regions_disk_cache(disk_path, gd):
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
    except Exception:
        return None


def _save_regions_disk_cache(disk_path, gd, prov_to_region, regions):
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
    except Exception:
        pass


def _load_region_loc_names(gd):
    """读取战略空域本地化显示名映射，失败返回空字典。"""
    try:
        import navalregions as _nr
        return _nr._parse_names(gd) or {}
    except Exception:
        return {}


def _parse_strategic_region_file(path, fn, names, regions, prov_to_region):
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


def _scan_strategic_regions_dir(gd):
    """遍历游戏目录的 `map/strategicregions` 生成完整战略空域索引。"""
    prov_to_region = {}
    regions = {}
    if not gd:
        return {"prov_to_region": prov_to_region, "regions": regions}
    sr_dir = os.path.join(gd, "map", "strategicregions")
    if not os.path.isdir(sr_dir):
        return {"prov_to_region": prov_to_region, "regions": regions}
    names = _load_region_loc_names(gd)
    for fn in sorted(os.listdir(sr_dir)):
        if fn.lower().endswith(".txt"):
            _parse_strategic_region_file(os.path.join(sr_dir, fn), fn, names, regions, prov_to_region)
    return {"prov_to_region": prov_to_region, "regions": regions}


def load_strategic_regions(game_dir=None, force=False):
    """静态解析 `map/strategicregions/*.txt` -> `{"prov_to_region": {pid: rid}, "regions": {rid: {...}}}`。

    结果带进程内缓存与 `safe_cache` JSON 持久化（存 `%LOCALAPPDATA%\\SiliconOKW`，绝不落盘 `.pkl`）。
    """
    gd = ft_hook("_game_dir", _game_dir)(game_dir)
    cache = ft_hook("_STATIC_CACHE", _STATIC_CACHE)
    cache_key = ("strat_regions", gd or "")
    if not force and cache_key in cache:
        return cache[cache_key]

    disk_path = _SS.state_path("strat_regions_map.json")
    if not force and not game_dir:
        cached = _load_regions_disk_cache(disk_path, gd)
        if cached is not None:
            cache[cache_key] = cached
            return cached

    out = _scan_strategic_regions_dir(gd)
    cache[cache_key] = out
    if not game_dir and out["regions"]:
        _save_regions_disk_cache(disk_path, gd, out["prov_to_region"], out["regions"])
    return out


# ------------------------------------------------------------------ 静态解析：沿海港口
def _load_ports_disk_cache(disk_path, gd):
    """尝试从 safe_cache JSON 盘缓存反序列化静态港口表。"""
    try:
        import safe_cache
        if not safe_cache.exists(disk_path):
            return None
        cached = safe_cache.load(disk_path)
        valid_schema = (
            isinstance(cached, dict)
            and cached.get("schema") == 1
            and cached.get("game_dir") == (gd or "")
            and isinstance(cached.get("ports"), dict)
        )
        if not valid_schema:
            return None
        return {int(k): dict(v) for k, v in cached["ports"].items()}
    except Exception:
        return None


def _save_ports_disk_cache(disk_path, gd, ports):
    """将静态港口表持久化到 safe_cache JSON 文件。"""
    try:
        import safe_cache
        _SS.ensure_parent(disk_path)
        safe_cache.save(
            disk_path,
            {
                "schema": 1,
                "game_dir": gd or "",
                "ports": {str(k): v for k, v in ports.items()},
            },
            fmt="json",
        )
    except Exception:
        pass


def _parse_state_ports_file(path, prov_port_re, nb_re, ports):
    """解析单个 `history/states/*.txt` 文件中的沿海海军基地等级。"""
    try:
        with open(path, encoding="utf-8", errors="replace") as _fh:
            raw = _fh.read()
    except OSError:
        return
    text = _strip_comments(raw)
    m_sid = re.search(r"\bid\s*=\s*(\d+)", text)
    if not m_sid:
        return
    sid = int(m_sid.group(1))
    for m_pb in prov_port_re.finditer(text):
        m_nb = nb_re.search(m_pb.group(2))
        if not m_nb:
            continue
        pid = int(m_pb.group(1))
        lvl = int(m_nb.group(1))
        if lvl <= 0:
            continue
        prev = ports.get(pid)
        if prev is None or lvl > prev["naval_base"]:
            ports[pid] = {
                "province": pid,
                "state_id": sid,
                "naval_base": lvl,
            }


def _scan_static_ports_dir(gd):
    """遍历 `history/states/*.txt` 收集全部沿海港口省及海军基地等级。"""
    ports = {}
    if not gd:
        return ports
    st_dir = os.path.join(gd, "history", "states")
    if not os.path.isdir(st_dir):
        return ports
    prov_port_re = re.compile(r"\b(\d+)\s*=\s*\{([^{}]*)\}", re.S)
    nb_re = re.compile(r"\bnaval_base\s*=\s*(\d+)")
    for fn in sorted(os.listdir(st_dir)):
        if fn.endswith(".txt"):
            _parse_state_ports_file(os.path.join(st_dir, fn), prov_port_re, nb_re, ports)
    return ports


def load_static_ports(game_dir=None, force=False):
    """静态解析 `history/states/*.txt` 中的沿海港口省 -> `{prov_id: {"province", "state_id", "naval_base"}}`。"""
    gd = ft_hook("_game_dir", _game_dir)(game_dir)
    cache = ft_hook("_STATIC_CACHE", _STATIC_CACHE)
    cache_key = ("static_ports", gd or "")
    if not force and cache_key in cache:
        return cache[cache_key]

    disk_path = _SS.state_path("static_ports_map.json")
    if not force and not game_dir:
        cached = _load_ports_disk_cache(disk_path, gd)
        if cached is not None:
            cache[cache_key] = cached
            return cached

    ports = _scan_static_ports_dir(gd)
    cache[cache_key] = ports
    if not game_dir and ports:
        _save_ports_disk_cache(disk_path, gd, ports)
    return ports


# ------------------------------------------------------------------ 14 天环形控制省快照
def record_control_snapshot(pid, me_tag, date_raw, ctrl_map, enemy_tags, *, store=None):
    """记录当日控制省快照（最多保留最近 14 个游戏日），返回更新后的环列表。"""
    ring_store = ft_hook("_CTRL_SNAPSHOT_RING", _CTRL_SNAPSHOT_RING) if store is None else store
    max_days = ft_hook("MAX_SNAPSHOT_DAYS", MAX_SNAPSHOT_DAYS)
    me_u = str(me_tag or "").upper()
    key = (pid, me_u)
    enemies_set = {str(e).upper() for e in (enemy_tags or ()) if e}

    our_provs = frozenset(q for q, t in (ctrl_map or {}).items() if t == me_u)
    by_enemy = {
        e: frozenset(q for q, t in (ctrl_map or {}).items() if t == e)
        for e in enemies_set
    }

    if date_raw is None:
        return list(ring_store.get(key) or ())

    day_idx = int(date_raw) // 24
    snap = {
        "day": day_idx,
        "date_raw": int(date_raw),
        "our": our_provs,
        "by_enemy": by_enemy,
    }
    ring = list(ring_store.get(key) or ())
    if ring:
        last_day = int(ring[-1]["day"])
        if day_idx < last_day:
            ring = [snap]
        elif day_idx == last_day:
            ring[-1] = snap
        else:
            ring.append(snap)
            ring = [s for s in ring if (day_idx - int(s["day"])) <= max_days][-max_days:]
    else:
        ring = [snap]
    ring_store[key] = ring
    return ring


def _scope_intersect(provs, scope):
    """按可选战区省份范围做集合交集。"""
    return (provs & scope) if scope is not None else provs


def _count_stalled_days(ring, enemy_u, scope):
    """统计从最近一天起连续无领土变化的停滞天数。"""
    stalled = 0
    for idx in range(len(ring) - 1, 0, -1):
        s_now = ring[idx]
        s_prev = ring[idx - 1]
        p_our = _scope_intersect(s_prev.get("our") or frozenset(), scope)
        p_en = _scope_intersect((s_prev.get("by_enemy") or {}).get(enemy_u) or frozenset(), scope)
        n_our = _scope_intersect(s_now.get("our") or frozenset(), scope)
        n_en = _scope_intersect((s_now.get("by_enemy") or {}).get(enemy_u) or frozenset(), scope)
        if (p_en & n_our) or (p_our & n_en):
            break
        stalled += max(0, int(s_now["day"]) - int(s_prev["day"]))
    return stalled


def compute_progress_7d(ring, enemy_tag, scope_provs):
    """基于 14 天控制省快照环计算指定战区近 7 日得失省数与停滞天数。"""
    if not ring or len(ring) < 2:
        return {"window_days": 0, "gained": 0, "lost": 0, "net": 0, "stalled_days": 0}
    cur = ring[-1]
    cur_day = int(cur["day"])
    # 选取最接近 7 天前的基准（若满 7 天取 <= cur_day - 7 中最新的一条，否则取最早一条）
    base = ring[0]
    for s in ring[:-1]:
        if cur_day - int(s["day"]) >= 7:
            base = s
    win_days = max(0, cur_day - int(base["day"]))
    scope = set(scope_provs) if scope_provs else None

    e = str(enemy_tag).upper()
    base_our = _scope_intersect(base.get("our") or frozenset(), scope)
    base_en = _scope_intersect((base.get("by_enemy") or {}).get(e) or frozenset(), scope)
    cur_our = _scope_intersect(cur.get("our") or frozenset(), scope)
    cur_en = _scope_intersect((cur.get("by_enemy") or {}).get(e) or frozenset(), scope)

    gained = len(base_en & cur_our)
    lost = len(base_our & cur_en)
    stalled = _count_stalled_days(ring, e, scope)
    return {
        "window_days": win_days,
        "gained": gained,
        "lost": lost,
        "net": gained - lost,
        "stalled_days": stalled,
    }
