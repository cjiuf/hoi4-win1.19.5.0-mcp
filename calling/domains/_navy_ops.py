"""海军舰队只读查询与特遣舰队任务/海区控制无状态辅助模块。"""
from __future__ import annotations

import sys

from ._shared import CO_FLEETS, FL_NAME, _arr, item_name

_NAVAL_ALIASES = {
    "none": 0, "off": 0, "stand_down": 0, "clear": 0, "port": 0,
    "patrol": 1, "strike_force": 2, "strike": 2,
    "convoy_raiding": 3, "raiding": 3,
    "convoy_escort": 4, "escort": 4,
    "minelaying": 7, "naval_invasion_support": 9, "invasion_support": 9,
}


def read_fleets(g, tag=None):
    """枚举指定国家的 CFleet 列表及特遣舰队数量。"""
    p, out = g.p, []
    c = g._c(tag)
    for i, f in enumerate(_arr(p, c.ptr, CO_FLEETS)):
        row = {"index": i, "ptr": hex(f), "name": None}
        if sys.platform == "win32":
            try:
                np = p.u64(f + 0xE0)
                row["name"] = p.cstr(np) if np else None
            except Exception:
                row["name"] = None
            try:
                row["country"] = hex(p.u64(f + 0xA8) or 0)
                row["navy_group"] = hex(p.u64(f + 0xD0) or 0)
                row["home_port"] = hex(p.u64(f + 0xD8) or 0)
                row["task_force_count"] = p.i32(f + 0xB8 + 0x0C)
            except Exception:
                row["task_force_count"] = row.get("task_force_count")
        else:
            row["name"] = item_name(p, f + FL_NAME)
        out.append(row)
    return out


def _parse_naval_mission(mission, fleet, task_force, stand_down):
    if isinstance(mission, str):
        ml = mission.strip().lower()
        if ml in _NAVAL_ALIASES:
            m_int = _NAVAL_ALIASES[ml]
            if ml in ("stand_down", "port") and fleet is None and task_force is None:
                stand_down = True
            return m_int, stand_down, None
        try:
            return int(ml, 0), stand_down, None
        except ValueError:
            return None, stand_down, {"ok": False, "error": "unknown naval mission %r" % (mission,)}
    return int(mission or 0), stand_down, None


def _parse_ptr(v):
    if v is None:
        return None
    if isinstance(v, int):
        return v
    s = str(v).strip()
    return int(s, 16) if s.lower().startswith("0x") else int(s)


def _stand_down_all_fleets(g, NW, fleets, remove_regions, tag):
    cleared_fleets, skipped_reserve = [], []
    for f in fleets:
        if f.get("is_reserve"):
            skipped_reserve.append(f.get("fleet_name") or f.get("fleet_ptr"))
            continue
        fp = int(f["fleet_ptr"], 16)
        fh = int(f["packed_handle"], 16)
        rec = {"fleet": f.get("fleet_name"), "fleet_ptr": f.get("fleet_ptr")}
        if remove_regions:
            rec["remove_regions"] = NW.remove_regions(
                g, fh, [int(r) for r in remove_regions],
                tag=tag, clear_mission_when_empty=True,
            )
        mc = NW.clear_fleet_missions(g, fp)
        rec["clear_missions"] = mc
        rec["ok"] = bool(mc.get("ok"))
        cleared_fleets.append(rec)
    return {
        "ok": all(x.get("ok") for x in cleared_fleets) if cleared_fleets else True,
        "stand_down": True,
        "fleets_processed": len(cleared_fleets),
        "reserve_fleets_skipped": skipped_reserve,
        "results": cleared_fleets,
    }


def _match_target_fleets(fleets, want_f, want_tf):
    matched = []
    for f in fleets:
        if f.get("is_reserve"):
            continue
        fp = int(f["fleet_ptr"], 16)
        if want_f is not None:
            if fp == want_f or f.get("fleet_index") == want_f:
                matched.append(f)
        elif want_tf is not None:
            if any(
                int(tf["ptr"], 16) == want_tf or int(tf["packed_handle"], 16) == want_tf
                for tf in (f.get("task_forces") or [])
            ):
                matched.append(f)
        else:
            matched.append(f)
    return matched


def naval_mission(g, fleet=None, task_force=None, mission=0, regions=None,
                  remove_regions=None, stand_down=False, tag=None):
    """设置或撤销海军特遣舰队任务与海区（严格跳过预备舰队，支持一键停泊省油）。"""
    if sys.platform != "win32":
        return {"ok": False, "error": "naval_mission is Windows-only"}
    import navalops_win as NW

    m_int, stand_down, err = _parse_naval_mission(mission, fleet, task_force, stand_down)
    if err is not None:
        return err

    fleets = NW.naval_fleets(g, tag) or []
    if not fleets:
        return {"ok": True, "fleets": [], "note": "country has no fleets"}
    if stand_down or (m_int == 0 and fleet is None and task_force is None and not regions):
        return _stand_down_all_fleets(g, NW, fleets, remove_regions, tag)

    want_f = _parse_ptr(fleet) if fleet is not None else None
    want_tf = _parse_ptr(task_force) if task_force is not None else None
    matched_fleets = _match_target_fleets(fleets, want_f, want_tf)
    if not matched_fleets:
        return {
            "ok": False,
            "error": "no non-reserve fleet/task_force matched (fleet=%r, task_force=%r)" % (fleet, task_force),
        }

    out = {
        "ok": False, "mission": m_int, "mission_name": NW.MISSION_NAMES.get(m_int),
        "regions_added": [], "regions_removed": [], "task_forces": [],
    }
    for f in matched_fleets:
        fh = int(f["packed_handle"], 16)
        for rid in (regions or ()):
            out["regions_added"].append(NW.add_region(g, fh, int(rid), tag=tag))
        if remove_regions:
            out["regions_removed"].append(
                NW.remove_regions(
                    g, fh, [int(r) for r in remove_regions],
                    tag=tag, clear_mission_when_empty=(m_int == 0),
                )
            )
        for tf in (f.get("task_forces") or []):
            if tf.get("is_reserve") or int(tf.get("mission") or 0) == NW.MISSION_RESERVE:
                continue
            tf_ptr, tf_h = int(tf["ptr"], 16), int(tf["packed_handle"], 16)
            if want_tf is not None and tf_ptr != want_tf and tf_h != want_tf:
                continue
            out["task_forces"].append(NW.set_mission(g, tf_h, m_int, tag=tag))

    out["ok"] = bool(
        any(x.get("ok") for x in out["task_forces"])
        or any(x.get("ok") for x in out["regions_added"])
        or any(x.get("ok") for x in out["regions_removed"])
    )
    return out
