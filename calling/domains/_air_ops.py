"""空军联队查询、任务下发、附着陆军集团军与转场无状态辅助模块。"""
from __future__ import annotations

import struct
import sys

from ._shared import _arr, _count_by

_AIR_MISSION_ALIASES = {
    "none": 0, "off": 0, "stand_down": 0, "ground": 0, "clear": 0,
    "air_superiority": 1, "superiority": 1,
    "cas": 2, "close_air_support": 2,
    "interception": 4, "intercept": 4,
    "strategic_bombing": 8, "strat_bombing": 8,
    "naval_strike": 16,
    "naval_patrol": 32,
    "port_strike": 64,
    "logistics_strike": 128,
}

_UNATTACHABLE_WINGS = frozenset((
    "nav_bomber", "naval_bomber", "strat_bomber",
    "strategic_bomber", "maritime_patrol_plane", "transport_plane",
))


def _scan_raw_wings(g, refresh: bool):
    if refresh:
        g.oi.build(force=True)
    raw = sorted(set(g.oi.instances("CAirWing")))
    hs = set(raw)
    dedup = [w for w in raw if (w - 0x10) not in hs]
    good = []
    for w in dedup:
        try:
            _t, idx = struct.unpack("<ii", g.p.read(w + 0x18, 8))
        except Exception:
            continue
        if 0 < idx < 100000:
            good.append(w)
    return raw, good


def read_air_wings(g, tag=None, refresh=False, show_all=False, limit=0):
    """查询玩家或全球全部 CAirWing 实例及空军基地摘要。"""
    raw, good = _scan_raw_wings(g, refresh)
    if sys.platform != "win32":
        return {
            "count": len(good), "raw_hits": len(raw),
            "error": "Linux airops path removed; Windows PE only",
            "wings": [{"ptr": hex(w)} for w in good[:300]],
        }
    try:
        import airops_win as AW
        me = g._c(tag).tag
        wings = AW.all_wings(g, refresh=refresh)
        owned = AW.country_wings(g, me, wings=wings)
        types = {}
        for w in wings:
            types[w["type"]] = types.get(w["type"], 0) + 1
        if show_all:
            cap = int(limit or 80)
            rows = []
            for w in wings[:cap]:
                row = {
                    "ptr": hex(w["ptr"]), "id": w["handle"] >> 32,
                    "handle": hex(w["handle"]), "type": w["type"], "sa": hex(w["sa"]),
                }
                row.update(AW.wing_state(g, w["ptr"]))
                rows.append(row)
            return {
                "count": len(wings), "groups": len(AW.wing_groups(wings)),
                "types": types, "returned": len(rows),
                "truncated": len(wings) > len(rows),
                "ownership": "global census (all=true)", "wings": rows,
            }
        owned_rows = owned.get("wings") or []
        cap = int(limit or 0)
        ret_rows = owned_rows[:cap] if cap > 0 else owned_rows
        airbases_list = []
        try:
            for ab in (AW.all_airbases(g, me, only_controlled=True) or []):
                airbases_list.append({
                    k: ab.get(k)
                    for k in ("state_id", "state_name", "province", "level",
                              "capacity", "wing_count", "current_planes", "free_capacity")
                    if ab.get(k) is not None
                })
        except Exception:
            airbases_list = []
        return {
            "tag": me, "count": owned.get("count", 0),
            "returned": len(ret_rows), "truncated": len(owned_rows) > len(ret_rows),
            "total_in_world": len(wings), "groups_in_world": len(AW.wing_groups(wings)),
            "ownership": "CStrategicAir+0x90 = CCountryTag id (exact: CAirWing+0x38 -> pool+0x40 -> sa)",
            "scope": "%s air force only: %d wings owned through CStrategicAir+0x90; pass all=true for the world census"
                     % (me, owned.get("count", 0)),
            "types": _count_by(owned_rows, "type"),
            "airbases": airbases_list, "wings": ret_rows,
        }
    except Exception as e:
        return {
            "count": len(good), "raw_hits": len(raw),
            "scan_error": repr(e), "wings": [{"ptr": hex(w)} for w in good[:300]],
        }


def set_air_missions(g, tag=None, fighter_mask=1, cas_mask=2):
    """按机型批量赋予玩家空军联队默认作战任务并同步持久化启用位。"""
    if sys.platform != "win32":
        return {"ok": False, "error": "set_air_missions is the Windows path"}
    import airops_win as AW
    try:
        rows = AW.german_wings(g).get("wings") or []
    except Exception as e:
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}

    groups = [
        ("fighter", int(fighter_mask)), ("cas", int(cas_mask)),
        ("tac_bomber", int(cas_mask)), ("nav_bomber", 16),
    ]
    wanted = {}
    for typ, mask in groups:
        for r in rows:
            if r.get("type") == typ:
                wanted[int(r["handle"], 16)] = mask
    by_mask = {}
    for h, m in wanted.items():
        by_mask.setdefault(m, []).append(h)

    out = []
    for mask, handles in sorted(by_mask.items()):
        try:
            cmd = AW.make_set_mission(g, handles, mask, 1, 1)
            if not AW.can_exec(g, cmd, AW.CANEXEC_SET_MISSION):
                out.append({"mask": mask, "ok": False, "wings": len(handles),
                            "error": "CStratAirSetMissionCommand::CanExecute refused"})
                continue
            AW.post(g, cmd)
            try:
                for wrow in (AW.german_wings(g).get("wings") or []):
                    if (wrow.get("mission") or 0) == mask and wrow.get("ptr"):
                        g.p.write(int(wrow["ptr"], 16) + 0xA4, struct.pack("<i", 1))
            except Exception as err8:
                out.append({"mask": mask, "enable_error": repr(err8)[:120]})
            out.append({"mask": mask, "ok": True, "wings": len(handles)})
        except Exception as e:
            out.append({"mask": mask, "ok": False, "error": "%s: %s" % (type(e).__name__, e)})

    try:
        after = AW.german_wings(g).get("wings") or []
        still = [
            {"wing": r["id"], "type": r.get("type"), "mask": r.get("mission")}
            for r in after
            if r.get("type") != "transport_plane" and not r.get("mission")
        ]
    except Exception:
        still = None
    return {"ok": any(x.get("ok") for x in out), "results": out, "still_grounded": still}


def _live_wing_army_map(p, og_list):
    """直读 COrdersGroup+0x70 获取当前空军联队 -> 集团军挂载映射。"""
    m = {}
    for og in og_list:
        try:
            for wp in _arr(p, og, 0x70):
                if wp:
                    m[int(wp)] = int(og)
        except Exception:
            continue
    return m


def _attach_one_wing(g, AW, row, og, done, attached, refused):
    w = int(row["ptr"], 16)
    try:
        hw = g.p.u64(w + 0x18)
        hog = g.p.u64(og + 0x08)
        if not hw or not hog:
            refused.append({"wing": row["id"], "reason": "stale_handle"})
            return
        cmd = AW.make_attach(g, [hw], hog)
        if not AW.can_exec(g, cmd, AW.CANEXEC_ATTACH):
            refused.append({"wing": row["id"], "type": row["type"], "army": hex(og), "reason": "can_execute_refused"})
            return
        res = AW.post(g, cmd)
        done.add((w, og))
        attached.append({"wing": row["id"], "type": row["type"], "army": hex(og), "posted": res.get("posted")})
    except Exception as e:
        refused.append({"wing": row["id"], "reason": "error", "error": "%s: %s" % (type(e).__name__, e)})


def _run_attach_pass(g, AW, tag_str, ogs, wings, do_refresh):
    ger = AW.country_wings(g, tag_str, refresh=bool(do_refresh))
    if not ger.get("ok"):
        return {
            "ok": False, "attached_count": 0, "scanned_wings": 0,
            "error": ger.get("error") or "no player air-wing block",
        }
    rows = ger["wings"]
    if wings:
        keep = {i for i, _h in AW.select_wings(g, wings)}
        rows = [r for r in rows if r["id"] in keep]
    live_map = _live_wing_army_map(g.p, ogs)
    attached, refused = [], []
    done = getattr(g, "_air_attached", None)
    if done is None:
        done = g._air_attached = set()
    unattached_idx = 0
    for r in rows:
        w = int(r["ptr"], 16)
        cur_og = live_map.get(w)
        if cur_og is not None:
            attached.append({
                "wing": r["id"], "type": r["type"], "army": hex(cur_og),
                "already_attached": True, "verified_from_memory": True,
            })
            done.add((w, cur_og))
            continue
        if r.get("type") in _UNATTACHABLE_WINGS:
            refused.append({"wing": r["id"], "type": r["type"], "reason": "wing_type_unsupported"})
            continue
        og = ogs[unattached_idx % len(ogs)]
        unattached_idx += 1
        _attach_one_wing(g, AW, r, og, done, attached, refused)
    return {
        "ok": bool(attached), "backend": "windows",
        "scanned_wings": len(rows), "attached_count": len(attached),
        "refused": len(refused), "attached": attached, "refused_detail": refused[:12],
    }


def attach_air_wings_to_armies(g, tag=None, refresh_oi=False, allow_unverified=False, wings=None):
    """将玩家空军联队轮询附着到陆军集团军，遇全拒绝时自动刷新索引重试一次。"""
    import armyops
    if getattr(g, "_air_attach_broken", False):
        return {"ok": False, "skipped": "circuit_breaker"}
    c = g._c(tag)
    ogs = [og for og in armyops.orders_groups(g, c) if not g.p.u8(og + armyops.OG_IS_GROUP)]
    if not ogs:
        return {"ok": False, "error": "no armies (COrdersGroup) to attach air wings to"}
    if sys.platform != "win32":
        raise NotImplementedError("attach_air_wings_to_armies requires Windows PE 1.19.5.0")

    import airops_win as AW
    res_out = _run_attach_pass(g, AW, c.tag, ogs, wings, refresh_oi)
    if not res_out.get("ok") and not refresh_oi and res_out.get("scanned_wings", 0) > 0:
        g._air_attached = set()
        res_retry = _run_attach_pass(g, AW, c.tag, ogs, wings, True)
        res_retry["retried_after_refresh"] = True
        return res_retry
    return res_out


def _parse_air_mission_mask(mission, AW):
    if isinstance(mission, str):
        ml = mission.strip().lower()
        if ml in _AIR_MISSION_ALIASES:
            mask = _AIR_MISSION_ALIASES[ml]
        else:
            try:
                mask = int(ml, 0)
            except ValueError:
                return None, {
                    "ok": False,
                    "error": "unknown air mission %r (expected 0/none or %s)"
                             % (mission, ", ".join(sorted(AW.MISSION_NAMES.values()))),
                }
    else:
        mask = int(mission or 0)
    if mask < 0:
        return None, {
            "ok": False, "blocked_by": "invalid_mission",
            "error": "air mission mask must be >= 0, got %d" % mask,
        }
    return mask, None


def _diagnose_air_refusal(g, AW, ids, mask, tag):
    incompatible = []
    try:
        tag_str = g._c(tag).tag
    except Exception:
        tag_str = tag
    try:
        cw = AW.country_wings(g, tag_str) or {}
        by_id = {int(w["id"]): w for w in (cw.get("wings") or []) if w.get("id") is not None}
        for wid in ids:
            row = by_id.get(int(wid)) or {}
            wptr_s = row.get("ptr")
            if not wptr_s:
                continue
            allowed_raw, allowed_names = AW.wing_allowed_missions(g.p, int(wptr_s, 16))
            if allowed_raw is not None and mask > 0 and not (allowed_raw & mask):
                incompatible.append({
                    "id": wid, "type": row.get("type"),
                    "requested_mission": AW.mission_name(mask) or mask,
                    "allowed_mask": hex(allowed_raw), "allowed_missions": allowed_names,
                })
    except Exception:
        incompatible = []
    err_msg = "CStratAirSetMissionCommand::CanExecute refused"
    if incompatible:
        sample = incompatible[0]
        err_msg = (
            "CStratAirSetMissionCommand::CanExecute refused: wing #%s (%s) cannot perform %r (allowed: %s)"
            % (sample["id"], sample.get("type") or "?", sample["requested_mission"],
               ", ".join(sample["allowed_missions"]) or sample["allowed_mask"])
        )
    return {
        "ok": False,
        "blocked_by": "mission_not_allowed" if incompatible else "can_execute_refused",
        "wings": ids, "mission": mask, "mission_name": AW.mission_name(mask) or "none",
        "can_execute": False, "incompatible_wings": incompatible, "error": err_msg,
    }


def _sync_air_mission_on_and_readback(g, AW, ids, enable_bit, tag):
    id_set = set(ids)
    try:
        tag_str = g._c(tag).tag
        for wrow in (AW.country_wings(g, tag_str).get("wings") or []):
            if wrow.get("id") in id_set and wrow.get("ptr"):
                g.p.write(int(wrow["ptr"], 16) + AW.WING_MISSION_ON, struct.pack("<i", enable_bit))
    except Exception:
        tag_str = None
    after = []
    if tag_str is not None:
        try:
            for wrow in (AW.country_wings(g, tag_str).get("wings") or []):
                if wrow.get("id") in id_set:
                    after.append({
                        "id": wrow.get("id"), "type": wrow.get("type"),
                        "mission": wrow.get("mission"), "mission_on": wrow.get("mission_on"),
                    })
        except Exception:
            return []
    return after


def air_mission(g, wings="all", mission=0, flag1=None, flag2=None, tag=None):
    """对指定空军联队设置或清除作战任务（mission=0/'none'/'stand_down' 一键停飞省油）。"""
    if sys.platform != "win32":
        return {"ok": False, "error": "air_mission is Windows-only"}
    import airops_win as AW

    mask, mask_err = _parse_air_mission_mask(mission, AW)
    if mask_err is not None:
        return mask_err
    try:
        try:
            picked = AW.select_wings(g, wings or "all", tag=tag)
        except TypeError:
            picked = AW.select_wings(g, wings or "all")
    except Exception as e:
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
    if not picked:
        return {"ok": False, "error": "no player air wings matched selector %r" % (wings,)}

    handles = [h for _wid, h in picked]
    ids = [wid for wid, _h in picked]
    enable_bit = 1 if mask != 0 else 0
    f1 = enable_bit if flag1 is None else int(bool(flag1))
    f2 = 1 if flag2 is None else int(bool(flag2))
    cmd = AW.make_set_mission(g, handles, mask, f1, f2)
    if not AW.can_exec(g, cmd, AW.CANEXEC_SET_MISSION):
        return _diagnose_air_refusal(g, AW, ids, mask, tag)

    posted = AW.post(g, cmd)
    after = _sync_air_mission_on_and_readback(g, AW, ids, enable_bit, tag)
    return {
        "ok": bool((posted or {}).get("posted", True)),
        "wings_count": len(ids), "wing_ids": ids,
        "mission": mask, "mission_name": AW.mission_name(mask) or "none",
        "mission_on": bool(enable_bit), "posted": posted, "after": after,
    }
