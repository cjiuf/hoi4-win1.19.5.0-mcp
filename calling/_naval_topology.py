# -*- coding: utf-8 -*-
"""PE 1.19.5.0 轻量海军局势拓扑图（纯只读 0 注入）。

读取实证的 `CStrategicRegion + 0xE8 -> CNavalRegionDominance` 与 `navalops_win` 舰队/TF 实时状态，
生成覆盖「海区红绿制海权（对齐引擎 GetControlStatus 0x01089de0 门槛与敌我对抗公式）、
舰队战备与维修/改装/预备区分、大洋闲置主力告警、跨档隔离掉船快照趋势」的紧凑拓扑视图。
"""
from __future__ import annotations

import struct
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import offsets_win as _OW
import session_state as _SS

_FP_SCALE = 100000.0
_DOMINANCE_CONTROL_RATIO = 0.60
_MIN_CONTROL_FACTOR = _DOMINANCE_CONTROL_RATIO / (1.0 - _DOMINANCE_CONTROL_RATIO)  # 1.5x threshold
_MAX_DOM_ENTRIES = 64
_MAX_SCAN_REGIONS = 2048
_IDLE_MAJOR_SHIPS_THRESHOLD = 10
_MISSION_RESERVE = 8
_LAST_SNAPSHOT: Dict[Tuple[int, str], Dict[str, Any]] = {}
_SS.register_cache("_naval_topology._LAST_SNAPSHOT", container=_LAST_SNAPSHOT)


def _load_tag_table(g: Any) -> Tuple[Sequence[Optional[str]], bool]:
    """优先读取 0-based 权威 `g._tags`（避免 `g.tags()` 过滤空槽后导致 tag_id 错位）。"""
    if hasattr(g, "_load_tags"):
        try:
            g._load_tags()
        except Exception:
            return _fallback_tags(g)
    raw_tags = getattr(g, "_tags", None)
    if isinstance(raw_tags, (list, tuple)) and raw_tags:
        return raw_tags, True
    return _fallback_tags(g)


def _fallback_tags(g: Any) -> Tuple[Sequence[Optional[str]], bool]:
    if hasattr(g, "tags"):
        try:
            return list(g.tags() or ()), False
        except Exception:
            return (), False
    return (), False


def _tag_of(tags: Sequence[Optional[str]], tag_id: int, zero_based: bool = True) -> str:
    if zero_based:
        if 0 <= tag_id < len(tags):
            val = tags[tag_id]
            if val and val != "---":
                return str(val)
        return "#%d" % tag_id
    if 1 <= tag_id <= len(tags):
        val = tags[tag_id - 1]
        if val and val != "---":
            return str(val)
    return "#%d" % tag_id


def _extract_region_names(sr: Optional[Dict[str, Any]]) -> Dict[int, str]:
    regs = (sr or {}).get("regions") or {}
    out: Dict[int, str] = {}
    for k, v in regs.items():
        if isinstance(v, dict) and v.get("name"):
            out[int(k)] = str(v["name"])
    return out


def _read_dom_array_header(p: Any, dptr: int) -> Tuple[int, int, int]:
    """读取 `CNavalRegionDominance` 的 `CPdxArray` 头部（data=+0x40, cap=+0x48, cnt=+0x4C）。"""
    e_ptr = struct.unpack("<Q", p.read(dptr + int(_OW.NAVAL_DOM_ENTRIES_PTR), 8))[0]
    e_cap = struct.unpack("<i", p.read(dptr + int(_OW.NAVAL_DOM_ENTRIES_CAP), 4))[0]
    e_cnt = struct.unpack("<i", p.read(dptr + int(_OW.NAVAL_DOM_ENTRIES_CNT), 4))[0]
    if e_ptr <= 0x10000 or e_cnt <= 0:
        return 0, 0, 0
    if e_cap > 0 and e_cnt > e_cap:
        return 0, 0, 0
    return e_ptr, e_cap, e_cnt


def _classify_region_status(
    entries: Sequence[Dict[str, Any]],
    ally_dom: float,
    enemy_dom: float,
    threshold: float,
) -> Tuple[str, bool]:
    """对齐 PE `CNavalRegionDominance::GetControlStatus (0x01089de0)` 判定海区制海权状态。"""
    if not entries:
        return "uncontested", False
    if ally_dom <= 0.0 and enemy_dom <= 0.0:
        return "neutral_only", False
    min_ctrl = threshold * _MIN_CONTROL_FACTOR if threshold > 0.0 else 0.0
    if ally_dom <= 0.0:
        return "red", False
    if enemy_dom <= 0.0:
        if min_ctrl <= 0.0 or ally_dom >= min_ctrl:
            return "green", False
        return "insufficient", True
    vs_share = ally_dom / (ally_dom + enemy_dom)
    if vs_share < 0.50:
        return "red", False
    if vs_share >= _DOMINANCE_CONTROL_RATIO and (min_ctrl <= 0.0 or ally_dom >= min_ctrl):
        return "green", False
    return "contested", (min_ctrl > 0.0 and ally_dom < min_ctrl)


def _parse_dom_entries(
    p: Any,
    base: int,
    e_ptr: int,
    e_cnt: int,
    tags: Sequence[Optional[str]],
    zero_based: bool,
) -> List[Dict[str, Any]]:
    read_n = min(e_cnt, _MAX_DOM_ENTRIES)
    stride = int(_OW.NAVAL_DOM_ENTRY_STRIDE)
    vt_want = base + int(_OW.NAVAL_DOM_ENTRY_VT)
    raw = p.read(e_ptr, read_n * stride)
    entries: List[Dict[str, Any]] = []
    for i in range(read_n):
        row_off = i * stride
        vt_off = row_off + int(_OW.NAVAL_DOM_ENTRY_BASE_OFF)
        if vt_off + 0x38 > len(raw):
            break
        if struct.unpack_from("<Q", raw, vt_off)[0] != vt_want:
            continue
        tid = struct.unpack_from("<i", raw, row_off + int(_OW.NAVAL_DOM_ENTRY_TAG_OFF))[0]
        eff_dom = struct.unpack_from("<q", raw, row_off + int(_OW.NAVAL_DOM_ENTRY_RAW_POWER))[0] / _FP_SCALE
        tgt_dom = struct.unpack_from("<q", raw, row_off + int(_OW.NAVAL_DOM_ENTRY_DOM_VALUE))[0] / _FP_SCALE
        max_dom = struct.unpack_from("<q", raw, row_off + int(_OW.NAVAL_DOM_ENTRY_MAX_DOM))[0] / _FP_SCALE
        share = struct.unpack_from("<q", raw, row_off + int(_OW.NAVAL_DOM_ENTRY_SHARE))[0] / _FP_SCALE
        eff_r = round(eff_dom, 2)
        entries.append({
            "tag": _tag_of(tags, tid, zero_based=zero_based),
            "dominance": eff_r,
            "raw_power": eff_r,
            "target_dominance": round(tgt_dom, 2),
            "max_dominance": round(max_dom, 2),
            "share": round(share, 3),
        })
    return entries


def _read_region_dominance(
    p: Any,
    base: int,
    arr_ptr: int,
    region_id: int,
    tags: Sequence[Optional[str]],
    zero_based: bool,
    allies: Set[str],
    enemies: Set[str],
    region_names: Dict[int, str],
) -> Optional[Dict[str, Any]]:
    try:
        rptr = struct.unpack("<Q", p.read(arr_ptr + int(region_id) * 8, 8))[0]
        if rptr <= 0x10000:
            return None
        dptr = struct.unpack("<Q", p.read(rptr + int(_OW.NAVAL_SR_DOMINANCE_OFF), 8))[0]
        if dptr <= 0x10000:
            return None
        thresh = struct.unpack("<q", p.read(dptr + int(_OW.NAVAL_DOM_THRESHOLD_OFF), 8))[0] / _FP_SCALE
        e_ptr, _e_cap, e_cnt = _read_dom_array_header(p, dptr)
        entries = _parse_dom_entries(p, base, e_ptr, e_cnt, tags, zero_based) if e_ptr else []
    except (OSError, struct.error, ValueError, TypeError):
        return None
    ally_dom = round(sum(e["dominance"] for e in entries if e["tag"] in allies), 2)
    enemy_dom = round(sum(e["dominance"] for e in entries if e["tag"] in enemies), 2)
    neutral_dom = round(sum(e["dominance"] for e in entries if e["tag"] not in allies and e["tag"] not in enemies), 2)
    ally_share = round(sum(e["share"] for e in entries if e["tag"] in allies), 3)
    enemy_share = round(sum(e["share"] for e in entries if e["tag"] in enemies), 3)
    combat_sum = ally_dom + enemy_dom
    vs_share = round(ally_dom / combat_sum, 3) if combat_sum > 0.0 else 0.0
    dom_tag = max(entries, key=lambda e: e["dominance"])["tag"] if entries else None
    status, below_thresh = _classify_region_status(entries, ally_dom, enemy_dom, thresh)
    return {
        "region_id": int(region_id),
        "name": region_names.get(int(region_id), "region_%d" % int(region_id)),
        "threshold": round(thresh, 1),
        "min_control_dominance": round(thresh * _MIN_CONTROL_FACTOR, 1),
        "status": status,
        "below_threshold": below_thresh,
        "dominant_tag": dom_tag,
        "ally_power": ally_dom,
        "ally_share": ally_share,
        "ally_vs_enemy_share": vs_share,
        "enemy_power": enemy_dom,
        "enemy_share": enemy_share,
        "neutral_power": neutral_dom,
        "entries_truncated": bool(e_cnt > _MAX_DOM_ENTRIES),
        "entries": entries,
    }


def _summarize_one_fleet(fl: Dict[str, Any], tfs: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    f_ships = sum(int(t.get("ships") or 0) for t in tfs)
    f_rep = sum(int(t.get("ships") or 0) for t in tfs if int(t.get("activity") or 0) == 1)
    f_refit = sum(int(t.get("ships") or 0) for t in tfs if int(t.get("activity") or 0) == 2)
    f_reinf = sum(int(t.get("ships") or 0) for t in tfs if int(t.get("activity") or 0) == 4)
    f_regs = max((int(t.get("regions") or 0) for t in tfs), default=0)
    is_reserve = bool(tfs and all(bool(t.get("is_reserve")) or int(t.get("mission") or 0) == _MISSION_RESERVE for t in tfs))
    missions: Set[str] = set()
    active_missions: Set[str] = set()
    for t in tfs:
        if int(t.get("ships") or 0) <= 0:
            continue
        m_name = str(t.get("mission_name") or "none")
        q_name = str(t.get("queued_mission_name") or "")
        missions.add(m_name)
        if m_name not in ("none", "reserve"):
            active_missions.add(m_name)
        if q_name and q_name not in ("none", "reserve"):
            active_missions.add(q_name)
    busy_non_mission = f_rep + f_refit + f_reinf
    idle_major = (not is_reserve) and (f_ships >= _IDLE_MAJOR_SHIPS_THRESHOLD) and (not active_missions) and (busy_non_mission == 0)
    return {
        "name": str(fl.get("name") or "Fleet"),
        "ptr": str(fl.get("ptr") or ""),
        "ships": f_ships,
        "in_repair": f_rep,
        "in_refit": f_refit,
        "reinforcing": f_reinf,
        "is_reserve": is_reserve,
        "task_forces": len(tfs),
        "regions_count": f_regs,
        "missions": sorted(missions),
        "idle_major": idle_major,
    }


def _collect_fleets(g: Any, tag: str, nw_mod: Any) -> Tuple[List[Dict[str, Any]], int, int, int, List[str]]:
    fleets_out: List[Dict[str, Any]] = []
    active_ships = 0
    reserve_ships = 0
    repair_ships = 0
    idle_majors: List[str] = []
    for fl in (g.fleets(tag) or []):
        fp = int(str(fl["ptr"]), 16) if isinstance(fl.get("ptr"), str) else int(fl.get("ptr") or 0)
        if not fp:
            continue
        try:
            tfs = nw_mod.fleet_task_forces(g, fp) or []
        except (OSError, ValueError, TypeError, struct.error):
            continue
        row = _summarize_one_fleet(fl, tfs)
        if row["idle_major"]:
            idle_majors.append(row["name"])
        if row["is_reserve"]:
            reserve_ships += row["ships"]
        else:
            active_ships += row["ships"]
            repair_ships += row["in_repair"]
        fleets_out.append(row)
    return fleets_out, active_ships, reserve_ships, repair_ships, idle_majors


def _read_date_raw_safe(g: Any) -> Optional[int]:
    if not hasattr(g, "date"):
        return None
    try:
        d = g.date()
        if isinstance(d, dict) and isinstance(d.get("raw"), int):
            return int(d["raw"])
    except Exception:
        return None
    return None


def _compute_delta(g: Any, tag: str, fleets_out: List[Dict[str, Any]], update_snapshot: bool) -> Dict[str, Any]:
    pid = int(getattr(getattr(g, "p", None), "pid", 0) or 0)
    date_raw = _read_date_raw_safe(g)
    snap_key = (pid, tag)
    cur_map = {
        (f["ptr"] or f["name"]): {"name": f["name"], "ships": int(f["ships"])}
        for f in fleets_out
    }
    prev_rec = _LAST_SNAPSHOT.get(snap_key)
    if prev_rec is not None and date_raw is not None:
        prev_date = prev_rec.get("date_raw")
        if isinstance(prev_date, int) and date_raw < prev_date:
            prev_rec = None
    if update_snapshot:
        _LAST_SNAPSHOT[snap_key] = {"date_raw": date_raw, "fleets": dict(cur_map)}
    if prev_rec is None:
        return {"has_baseline": False, "total_delta": 0, "losses": []}
    prev_fleets = prev_rec.get("fleets") or {}
    cur_total = sum(v["ships"] for v in cur_map.values())
    prev_total = sum(v["ships"] for v in prev_fleets.values())
    total_delta = cur_total - prev_total
    losses: List[Dict[str, Any]] = []
    for fkey, prev_info in prev_fleets.items():
        after_n = cur_map.get(fkey, {}).get("ships", 0)
        diff = after_n - int(prev_info["ships"])
        if diff < 0:
            losses.append({"fleet": prev_info["name"], "before": int(prev_info["ships"]), "after": after_n, "delta": diff})
    return {
        "has_baseline": True,
        "total_delta": total_delta,
        "losses": losses if total_delta < 0 else [],
        "reorganized": bool(losses and total_delta >= 0),
    }


def _candidate_region_ids(g: Any, max_cnt: int, nw_mod: Any) -> List[int]:
    if hasattr(nw_mod, "valid_regions"):
        try:
            vals = [int(r) for r in (nw_mod.valid_regions(g) or ()) if 0 < int(r) < int(max_cnt)]
            if vals:
                return vals
        except Exception:
            return list(range(1, min(int(max_cnt), _MAX_SCAN_REGIONS)))
    return list(range(1, min(int(max_cnt), _MAX_SCAN_REGIONS)))


def _default_focus_regions(
    g: Any,
    arr_ptr: int,
    max_cnt: int,
    base: int,
    tags: Sequence[Optional[str]],
    zero_based: bool,
    allies: Set[str],
    enemies: Set[str],
    nw_mod: Any,
) -> List[int]:
    """自动扫描全部合法海区中含敌我海军存在的活跃海区（不再截断 260，不再漏扫己方绿海）。"""
    p = g.p
    stride = int(_OW.NAVAL_DOM_ENTRY_STRIDE)
    vt_want = base + int(_OW.NAVAL_DOM_ENTRY_VT)
    watch_tags = (allies | enemies) if enemies else set()
    out: List[int] = []
    for rid in _candidate_region_ids(g, max_cnt, nw_mod):
        try:
            rptr = struct.unpack("<Q", p.read(arr_ptr + rid * 8, 8))[0]
            if rptr <= 0x10000:
                continue
            dptr = struct.unpack("<Q", p.read(rptr + int(_OW.NAVAL_SR_DOMINANCE_OFF), 8))[0]
            if dptr <= 0x10000:
                continue
            e_ptr, _e_cap, e_cnt = _read_dom_array_header(p, dptr)
            if not e_ptr:
                continue
            if not watch_tags:
                out.append(rid)
                continue
            read_n = min(e_cnt, _MAX_DOM_ENTRIES)
            raw = p.read(e_ptr, read_n * stride)
            has_relevant = any(
                _tag_of(tags, struct.unpack_from("<i", raw, i * stride + int(_OW.NAVAL_DOM_ENTRY_TAG_OFF))[0], zero_based=zero_based) in watch_tags
                for i in range(read_n)
                if struct.unpack_from("<Q", raw, i * stride + int(_OW.NAVAL_DOM_ENTRY_BASE_OFF))[0] == vt_want
            )
            if has_relevant:
                out.append(rid)
        except (OSError, struct.error, ValueError, TypeError):
            continue
    return out


def _build_alerts(
    red_regions: List[int],
    insufficient_regions: List[int],
    idle_majors: List[str],
    repair_ships: int,
    active_ships: int,
    delta: Dict[str, Any],
) -> List[str]:
    alerts: List[str] = []
    if red_regions:
        alerts.append("红海告警：%d 个活跃敌对海区制海权不足 50%% (%s)" % (len(red_regions), red_regions[:10]))
    if insufficient_regions:
        alerts.append("门槛不足告警：%d 个我方活动海区未达 60%% 掌控门槛 (%s)" % (len(insufficient_regions), insufficient_regions[:10]))
    if idle_majors:
        alerts.append("闲置主力舰队告警：%s 未分配任务且无维修/改装" % ", ".join(idle_majors))
    if repair_ships > 0 and active_ships > 0 and (repair_ships / active_ships) >= 0.25:
        alerts.append("高维修率告警：%d/%d 艘作战舰船处于进港维修状态 (%.0f%%)" % (repair_ships, active_ships, 100.0 * repair_ships / active_ships))
    if delta["losses"]:
        alerts.append("舰队掉船告警：%s" % ", ".join("%s(%d)" % (x["fleet"], x["delta"]) for x in delta["losses"]))
    return alerts


def build_naval_topology(
    g: Any,
    tag: Optional[str] = None,
    *,
    regions: Optional[Sequence[int]] = None,
    update_snapshot: bool = True,
    nw_mod: Any = None,
    region_names: Optional[Dict[int, str]] = None,
    strategic_regions: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """纯只读 0 注入生成海军局势拓扑图（无循环依赖）。"""
    if nw_mod is None:
        raise ValueError("nw_mod (navalops_win) is required")
    co = g._c(tag)
    my_tag = str(co.tag)
    fac = g.faction(my_tag) if hasattr(g, "faction") else None
    allies = set((fac or {}).get("members") or [my_tag])
    allies.add(my_tag)
    enemies = set((g.wars(my_tag) or {}).get("enemies") or []) if hasattr(g, "wars") else set()
    tags, zero_based = _load_tag_table(g)
    cnt, arr_ptr, _ = nw_mod.region_table(g)
    target_rids = [int(r) for r in regions] if regions else _default_focus_regions(
        g, arr_ptr, cnt, int(g.p.base), tags, zero_based, allies, enemies, nw_mod
    )
    names_map = dict(region_names) if region_names is not None else _extract_region_names(strategic_regions)
    reg_rows: List[Dict[str, Any]] = []
    for rid in target_rids:
        if 0 < rid < int(cnt):
            row = _read_region_dominance(g.p, int(g.p.base), arr_ptr, rid, tags, zero_based, allies, enemies, names_map)
            if row is not None:
                reg_rows.append(row)
    fleets_out, active_ships, reserve_ships, repair_ships, idle_majors = _collect_fleets(g, my_tag, nw_mod)
    delta = _compute_delta(g, my_tag, fleets_out, update_snapshot)
    green_regions = [r["region_id"] for r in reg_rows if r["status"] == "green"]
    red_regions = [r["region_id"] for r in reg_rows if r["status"] == "red"]
    contested_regions = [r["region_id"] for r in reg_rows if r["status"] == "contested"]
    insufficient_regions = [r["region_id"] for r in reg_rows if r["status"] == "insufficient"]
    alerts = _build_alerts(red_regions, insufficient_regions, idle_majors, repair_ships, active_ships, delta)
    return {
        "ok": True,
        "tag": my_tag,
        "allies_count": len(allies),
        "enemies": sorted(enemies),
        "summary": {
            "total_ships": active_ships + reserve_ships,
            "active_ships": active_ships,
            "reserve_ships": reserve_ships,
            "in_repair": repair_ships,
            "idle_major_fleets": idle_majors,
            "green_regions": green_regions,
            "red_regions": red_regions,
            "contested_regions": contested_regions,
            "insufficient_regions": insufficient_regions,
            "alerts": alerts,
        },
        "delta": delta,
        "fleets": fleets_out,
        "regions": reg_rows,
    }
