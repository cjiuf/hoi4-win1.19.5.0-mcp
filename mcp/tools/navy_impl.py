"""海军任务与海域增删执行实现（拆自 mcp/tools/air_navy.py）。"""
from __future__ import annotations

import sys

from .common import _ptr, game


def _resolve_req_regions(a: dict):
    """校验并合并数字海域 ID 与按名称查表解析的海域 ID。"""
    import navalregions as NR

    req_regions = []
    for r in (a.get("regions") or []):
        try:
            req_regions.append(int(r))
        except Exception:
            return None, {"ok": False, "error": "bad region id: %r" % (r,)}
    for nm in (a.get("region_names") or []):
        rid = NR.lookup(nm)
        if rid is None:
            return None, {
                "ok": False,
                "error": "unknown naval region %r -- call hoi4_naval_regions "
                         "to list the valid names" % (nm,),
            }
        if rid not in req_regions:
            req_regions.append(rid)
    return req_regions, None


def _as_naval_handle(p, NW, raw_val, kind: str):
    """将裸对象指针 / 打包句柄 / 数字 ID 统一转换为引擎打包句柄。"""
    s = str(raw_val)
    if s.startswith("0x") and len(s) > 10:
        off = NW.FLEET_HANDLE_OFF if kind == "fleet" else NW.TF_HANDLE_OFF
        return p.u64(_ptr(s) + off), "raw_ptr"
    v = int(s, 0) if s.startswith("0x") else int(s)
    if v > 0xFFFFFFFF:
        return v, "packed"
    typ = 0x3D if kind == "fleet" else 0x33
    return (v << 32) | typ, "id"


def _post_naval_regions(g, NW, fh: int, req_regions: list, dry: bool):
    """逐个校验并提交战略海域指派命令，返回明细及被拒列表。"""
    r_regs = []
    for reg in req_regions:
        ok, why = NW.region_is_valid(g, reg)
        if not ok:
            r_regs.append({
                "ok": False, "region": reg, "error": why,
                "note": "refused before CanExecute (crash #5 guard)",
            })
            continue
        cmd = NW.make_add_region(g, fh, reg)
        cr = NW.can_exec(g, cmd, NW.CANEXEC_ADD_REGION)
        if dry or not cr:
            r_regs.append({
                "ok": bool(cr) and dry, "region": reg, "can_execute": cr,
                "cmd": hex(cmd), "note": "not posted" if dry else "CanExecute refused",
            })
            continue
        posted = NW.post(g, cmd, seconds=2.5)
        r_regs.append({
            "ok": bool(posted.get("posted")), "region": reg,
            "can_execute": cr, "cmd": hex(cmd), "posted": posted,
        })
    return r_regs


def exec_naval_mission(a: dict):
    """为特混舰队下达海军任务并向所属舰队添加战略海域（Windows PE）。"""
    g = game()
    req_regions, err = _resolve_req_regions(a)
    if err is not None:
        return err
    if sys.platform != "win32":
        return {"ok": False, "error": "Linux navalops path removed; Windows PE only"}

    import navalops_win as NW

    p = g.p
    dry = bool(a.get("dry_run", False))
    try:
        tfh, tf_kind = _as_naval_handle(p, NW, a["tf_ptr"], "tf")
        fh, f_kind = _as_naval_handle(p, NW, a["fleet_ptr"], "fleet")
    except Exception as exc:
        return {"ok": False, "error": "bad fleet_ptr/tf_ptr: %s" % exc}

    tf_obj = NW.resolve_handle(g, tfh)
    f_obj = NW.resolve_handle(g, fh)
    if not tf_obj or tf_obj < 0x10000 or not f_obj or f_obj < 0x10000:
        return {
            "ok": False, "error": "fleet/tf handle does not resolve",
            "tf_handle": hex(tfh), "fleet_handle": hex(fh),
            "tf_obj": hex(tf_obj or 0), "fleet_obj": hex(f_obj or 0),
        }

    mission = int(a["mission"])
    cmd = NW.make_set_type(g, [tfh], mission)
    can = NW.can_exec(g, cmd, NW.CANEXEC_SET_TYPE)
    res = {
        "ok": False, "mode": "pe-player-command",
        "tf_handle": hex(tfh), "fleet_handle": hex(fh),
        "tf_input": tf_kind, "fleet_input": f_kind,
        "mission": mission, "mission_name": NW.MISSION_NAMES.get(mission),
        "can_execute": can, "dry_run": dry, "set_cmd": hex(cmd),
        "region_preview": [
            {"region": reg, "valid": ok, "detail": hex(why) if ok else why}
            for reg in req_regions
            for ok, why in (NW.region_is_valid(g, reg),)
        ],
    }
    if not can:
        res["error"] = "CNavalMissionSetTypeCommand::CanExecute refused"
        return res
    if dry:
        res["ok"] = True
        res["note"] = "validated only; no command posted"
        return res

    r_post = NW.post(g, cmd, seconds=2.5)
    try:
        mission_after = p.i32((tf_obj - 0x10) + NW.TF_MISSION_TYPE_OFF)
    except Exception:
        mission_after = None
    r_m = {
        "ok": bool(r_post.get("posted")) and mission_after == mission,
        "posted": r_post, "mission_after": mission_after,
        "mission": mission, "cmd": hex(cmd),
    }
    res["set_mission"] = r_m
    r_regs = _post_naval_regions(g, NW, fh, req_regions, dry)
    res["regions"] = r_regs
    guarded = [x for x in r_regs if "guard" in (x.get("note") or "")]
    refused = [x["region"] for x in r_regs if not x.get("ok") and x not in guarded]
    res["ok"] = bool(r_m.get("ok"))
    res["refused_regions"] = [x["region"] for x in guarded] + refused
    if refused:
        res["note"] = (
            "region(s) %s refused — most likely already assigned "
            "to this fleet (regions are per FLEET, not per task "
            "force); the mission itself is set" % refused
        )
    return res


def exec_naval_remove_regions(a: dict):
    """通过 CNavalMissionRemoveRegionCommand 从舰队移除指定战略海域（Windows PE）。"""
    if sys.platform != "win32":
        return {"ok": False, "error": "only implemented on the PE 1.19.5.0 backend"}
    import navalops_win as NW

    g = game()
    p = g.p
    if "fleet_ptr" not in a or a["fleet_ptr"] is None:
        return {"ok": False, "error": "missing required parameter: fleet_ptr"}
    try:
        fh, kind = _as_naval_handle(p, NW, a["fleet_ptr"], "fleet")
    except Exception as exc:
        return {"ok": False, "error": "invalid fleet_ptr %r: %s" % (a.get("fleet_ptr"), exc)}

    obj = NW.resolve_handle(g, fh)
    if not obj or obj < 0x10000:
        return {"ok": False, "error": "fleet handle does not resolve", "handle": hex(fh)}

    ids = [int(x) for x in (a.get("regions") or [])]
    checked, refused = [], []
    for rid in ids:
        ok, why = NW.region_is_valid(g, rid)
        (checked if ok else refused).append(rid if ok else {"region": rid, "error": why})

    assigned = []
    n = p.i32(obj + NW.FLEET_REGION_COUNT_OFF)
    d = p.u64(obj + NW.FLEET_REGION_DATA_OFF)
    if d > 0x10000 and n > 0:
        assigned = [p.u64(d + 8 * k) for k in range(n)]
    _cnt, arr, _ = NW.region_table(g)
    missing = [r for r in checked if p.u64(arr + 8 * r) not in assigned]
    cmd = NW.make_remove_regions(g, fh, checked) if checked else 0
    can = NW.can_exec(g, cmd, NW.CANEXEC_REMOVE_REGION) if cmd else None
    res = {
        "ok": False, "mode": "pe-player-command",
        "fleet_handle": hex(fh), "fleet_input": kind,
        "fleet_ptr": hex(obj), "regions_requested": ids,
        "regions_valid": checked, "refused": refused,
        "assigned_region_objects": [hex(x) for x in assigned],
        "not_assigned": missing, "can_execute": can,
        "cmd": hex(cmd) if cmd else None,
        "dry_run": bool(a.get("dry_run", False)),
    }
    if not can:
        res["error"] = (
            "CNavalMissionRemoveRegionCommand::CanExecute refused "
            "(every id must already be assigned to this fleet)"
        )
        return res
    if a.get("dry_run", False):
        res["ok"] = True
        res["note"] = "validated only; no command posted"
        return res

    posted = NW.post(g, cmd, seconds=2.5)
    res["posted"] = posted
    try:
        res["regions_after"] = p.i32(obj + NW.FLEET_REGION_COUNT_OFF)
    except Exception as exc:
        import diag as _diag
        _diag.warn("mcp.navy_impl.regions_after", exc)
    res["ok"] = bool(posted.get("posted"))
    if res["ok"] and bool(a.get("clear_mission_when_empty", True)) and res.get("regions_after") == 0:
        mc = NW.clear_fleet_missions(g, obj)
        res["mission_cleared"] = bool(mc.get("ok") and mc.get("cleared", 0) > 0)
        res["mission_clear_detail"] = mc
    return res
