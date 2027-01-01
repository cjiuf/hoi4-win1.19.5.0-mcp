# -*- coding: utf-8 -*-
"""空军联队扫描与国家归属读取：`wing_allowed_missions`、`wing_state`、`all_wings`、`country_wings` 与 `german_wings`。"""
from __future__ import annotations

import collections
import time as _time

from . import airbases as AB
from . import constants as C
from session_state import make_facade_hook as _mk_facade_hook
air_hook = _mk_facade_hook(("airops_win", "calling.airops_win"))
def wing_allowed_missions(p, wing_ptr):
    """纯只读获取单支 CAirWing 允许执行的任务位掩码（`CAirWing + 0x30`，0x19CD6BB 实证）。"""
    try:
        raw = int(p.u32(int(wing_ptr) + C.WING_ALLOWED_MISSIONS))
        return raw, C.decode_mission_mask(raw)
    except Exception:
        return None, []


def wing_state(g, w):
    """读取单支 CAirWing 的实时飞机数、任务掩码、启用态、航程与转场目标。"""
    p = g.p
    mname_fn = air_hook("mission_name", C.mission_name)
    try:
        m = p.u32(w + C.WING_MISSION)
        out = {
            "planes": p.u32(w + C.WING_PLANES),
            "mission": m,
            "mission_name": mname_fn(m),
            "mission_on": p.u32(w + C.WING_MISSION_ON) != 0,
            "target_region": C._read_wing_target_region(p, w),
        }
        rng = C._read_wing_range_km(p, w)
        if rng is not None:
            out["range_km"] = rng
        try:
            tr_h = int(p.u64(w + C.WING_TRANSFER_TARGET))
            if tr_h:
                out["transferring"] = True
                out["transfer_target_handle"] = hex(tr_h)
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('airops_sub.wings_read.wing_state', _diag_e)
        return out
    except Exception:
        return {
            "planes": None,
            "mission": None,
            "mission_name": None,
            "mission_on": None,
        }


def _pack_raw_wings(p, main_vt, raw_ptrs):
    """过滤去重原始指针集合，仅保留主虚表 CAirWing 并附带 pool/sa/type。"""
    wt_fn = air_hook("wing_type", C.wing_type)
    res = []
    for w in sorted(set(raw_ptrs)):
        try:
            if p.u64(w) != main_vt:
                continue
            handle = p.u64(w + 0x18)
            pool = p.u64(w + 0x38)
            if not handle or not pool:
                continue
            sa = p.u64(pool + 0x40)
            res.append({
                "ptr": w,
                "handle": handle,
                "pool": pool,
                "sa": sa,
                "type": wt_fn(p, pool),
            })
        except Exception:
            continue
    return res


def _collect_oi_wings(g, p, main_vt):
    """从 `g.oi` 对象索引收集全部有效 CAirWing 记录。"""
    try:
        raw = g.oi.instances("CAirWing")
    except Exception:
        raw = []
    return _pack_raw_wings(p, main_vt, raw)


def _auto_refresh_wings(g, p, main_vt, out, pid, auto_key):
    """冷启动或读新档联队数 < 30 时的单类直扫与全量 OI 重建自愈。"""
    # 优先单类虚表直扫，避免冷启动重建全量 ObjectIndex 耗时过长
    if hasattr(g, "win_scan_class"):
        try:
            scanned = g.win_scan_class("CAirWing", use_cache=False) or []
            out_vt = _pack_raw_wings(p, main_vt, scanned)
            if len(out_vt) > len(out):
                out = out_vt
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('airops_sub.wings_read._auto_refresh_wings', _diag_e)
    if len(out) < 30:
        try:
            g.oi.build(force=True)
            out2 = _collect_oi_wings(g, p, main_vt)
            if len(out2) > len(out):
                out = out2
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('airops_sub.wings_read._auto_refresh_wings', _diag_e)
    if len(out) >= 30:
        C._AUTO_REFRESH_DONE[auto_key] = True
        C._AUTO_REFRESH_EMPTY_AT.pop(pid, None)
    else:
        C._AUTO_REFRESH_EMPTY_AT[pid] = _time.monotonic()
    return out


def all_wings(g, refresh=False):
    """扫描 PE 活进程全部真实 CAirWing（含 pool / type / CStrategicAir 分组）。

    纯只读（RTTI 对象索引），自动剔除 +0x10 次虚表孪生指针；
    当未显式刷新但总翼数 < 30 时执行单类虚表直扫与 5 秒防抖兜底刷新。
    """
    p = g.p
    if refresh:
        g.oi.build(force=True)

    main_vt = p.base + air_hook("VT_AIRWING_MAIN", C.VT_AIRWING_MAIN)
    out = _collect_oi_wings(g, p, main_vt)
    pid = getattr(p, "pid", None)
    try:
        date_raw = g.date_raw()
    except Exception:
        date_raw = None
    auto_key = (pid, int(date_raw) // (24 * 7) if date_raw is not None else 0)
    now_m = _time.monotonic()
    last_empty = C._AUTO_REFRESH_EMPTY_AT.get(pid, 0.0)
    need_auto = (
        (not refresh)
        and len(out) < 30
        and not C._AUTO_REFRESH_DONE.get(auto_key)
        and (now_m - last_empty) >= 5.0
    )
    if need_auto:
        out = _auto_refresh_wings(g, p, main_vt, out, pid, auto_key)
    return out


def wing_groups(wings):
    """按所属 `CStrategicAir*` 分组联队列表（每个国家空军一组）。"""
    gs = {}
    for w in wings:
        gs.setdefault(w["sa"], []).append(w)
    return gs


def air_force_report(g, refresh=False):
    """只读输出按战略空军所属国分组的全图空军汇总报告。"""
    wings = air_hook("all_wings", all_wings)(g, refresh=refresh)
    gs = air_hook("wing_groups", wing_groups)(wings)
    groups = []
    for sa, lst in sorted(gs.items(), key=lambda kv: -len(kv[1])):
        hist = collections.Counter(w["type"] for w in lst)
        ids = [w["handle"] >> 32 for w in lst]
        groups.append({
            "sa": hex(sa),
            "n": len(lst),
            "types": dict(hist),
            "id_min": min(ids),
            "id_max": max(ids),
            "first_wing": hex(lst[0]["ptr"]),
            "first_handle": hex(lst[0]["handle"]),
        })
    return {"count": len(wings), "groups": len(gs), "air_forces": groups}


def _merge_airbase_meta(row, meta):
    """将 `airbase_wings` 扫描到的驻地州/省与伞降就绪元数据并入联队行。"""
    if not meta:
        return
    row["air_base_state"] = meta.get("air_base_state")
    row["air_base_province"] = meta.get("air_base_province")
    if meta.get("air_base_provinces"):
        row["air_base_provinces"] = meta["air_base_provinces"]
    if meta.get("range_km") is not None:
        row["range_km"] = meta["range_km"]
    row["can_paradrop"] = bool(meta.get("can_paradrop"))
    row["paradrop_ready"] = bool(meta.get("paradrop_ready"))


def _attach_transfer_destinations(g, tag, rows):
    """为正在转场的联队反查目标机场句柄对应的州 ID 与省 ID（纯只读）。"""
    if not any(r.get("transfer_target_handle") for r in rows):
        return
    ab_by_handle = {}
    try:
        all_ab_fn = air_hook("all_airbases", AB.all_airbases)
        for ab in (all_ab_fn(g, tag, only_controlled=False) or ()):
            if ab.get("handle_hex"):
                ab_by_handle[ab["handle_hex"].lower()] = ab
    except Exception:
        ab_by_handle = {}
    for row in rows:
        th = row.get("transfer_target_handle")
        if th and th.lower() in ab_by_handle:
            tab = ab_by_handle[th.lower()]
            row["transferring_to_state"] = tab.get("state_id")
            if tab.get("province") is not None:
                row["transferring_to_province"] = tab.get("province")


def country_wings(g, tag, refresh=False, wings=None):
    """通过 `CStrategicAir + 0x90` 精确归属读取指定国家全部 CAirWing。"""
    p = g.p
    c = g._c(tag)
    tid = c.tag_id
    allw = air_hook("all_wings", all_wings)(g, refresh=refresh) if wings is None else wings
    try:
        ab_info = air_hook("airbase_wings", AB.airbase_wings)(g, c.tag) or {}
    except Exception:
        ab_info = {}
    by_ptr = ab_info.get("by_wing_ptr") or {}
    ws_fn = air_hook("wing_state", wing_state)

    rows = []
    seen_sa = set()
    for w in allw:
        sa = w.get("sa")
        if not sa:
            continue
        try:
            owner = p.u32(sa + C.SA_OWNER)
        except Exception:
            continue
        if owner != tid:
            continue
        seen_sa.add(sa)
        row = {
            "ptr": hex(w["ptr"]),
            "handle": hex(w["handle"]),
            "id": w["handle"] >> 32,
            "type": w["type"],
        }
        row.update(ws_fn(g, w["ptr"]))
        _merge_airbase_meta(row, by_ptr.get(int(w["ptr"])))
        rows.append(row)

    rows.sort(key=lambda r: r["id"])
    _attach_transfer_destinations(g, c.tag, rows)
    return {
        "ok": bool(rows),
        "count": len(rows),
        "tag": c.tag,
        "owner_tag_id": tid,
        "sa": hex(next(iter(seen_sa))) if seen_sa else None,
        "ownership": "CStrategicAir+0x90 (exact, not a heuristic)",
        "initial_run": len(rows),
        "wings": rows,
    }


def german_wings(g, refresh=False, tag=None):
    """获取玩家国家全部空军联队（基于 `CStrategicAir + 0x90` 精确归属）。"""
    if tag is None:
        try:
            tag = g._c(None).tag
        except Exception:
            tag = "GER"
    return air_hook("country_wings", country_wings)(g, tag, refresh=refresh)
