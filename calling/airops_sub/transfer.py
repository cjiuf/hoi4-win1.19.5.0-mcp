# -*- coding: utf-8 -*-
"""空军联队转场编排：`transfer_wings` 及其校验、选机分流、容量预警、发令与回读辅助函数。"""
from __future__ import annotations

from . import airbases as AB
from . import commands as CMD
from . import constants as C
from . import wings_read as WR
from session_state import make_facade_hook as _mk_facade_hook
air_hook = _mk_facade_hook(("airops_win", "calling.airops_win"))
_AIRBASE_SUMMARY_KEYS = (
    "state_id",
    "state_name",
    "province",
    "level",
    "capacity",
    "current_planes",
    "free_capacity",
)


def _parse_transfer_mission(mission):
    """解析转场可选任务掩码参数，返回 `(mission_mask, error_dict)`。"""
    if not isinstance(mission, str):
        return int(mission or 0), None
    ml = mission.strip().lower()
    if ml in C._TRANSFER_MISSION_ALIASES:
        return C._TRANSFER_MISSION_ALIASES[ml], None
    try:
        return int(ml, 0), None
    except ValueError:
        return 0, {
            "ok": False,
            "blocked_by": "invalid_mission",
            "error": "unknown mission %r (expected 0/none or %s)"
            % (mission, ", ".join(sorted(C.MISSION_NAMES.values()))),
        }


def _summarize_available_airbases(g, tag):
    """查询本国受控可用机场并裁剪为最多 20 条精简摘要列表。"""
    avail = air_hook("all_airbases", AB.all_airbases)(g, tag, only_controlled=True)
    return [
        {k: x.get(k) for k in _AIRBASE_SUMMARY_KEYS if x.get(k) is not None}
        for x in avail[:20]
    ]


def _resolve_transfer_target(g, tag, target_state, target_province, to_reserve):
    """解析并校验目标 `CAirBase` 记录，返回 `(target_ab, error_dict)`。"""
    if to_reserve:
        return None, None
    if target_state is None and target_province is None:
        return None, {
            "ok": False,
            "blocked_by": "missing_target_airbase",
            "error": "air_transfer requires target_state or target_province (unless to_reserve=true)",
            "available_airbases": _summarize_available_airbases(g, tag),
        }
    target_ab = air_hook("find_airbase", AB.find_airbase)(
        g, state_id=target_state, province_id=target_province, tag=tag,
    )
    if target_ab is None:
        return None, {
            "ok": False,
            "blocked_by": "no_airbase_at_target",
            "target_state": target_state,
            "target_province": target_province,
            "error": (
                "no CAirBase found at target (state=%r, province=%r): build an air_base there first "
                "or pick one of available_airbases." % (target_state, target_province)
            ),
            "available_airbases": _summarize_available_airbases(g, tag),
        }
    return target_ab, None


def _partition_transfer_wings(picked, by_id, to_reserve, target_sid, target_h):
    """按目标状态将选中联队分流为待发令列表与幂等跳过列表，并统计转场飞机总数。"""
    to_send = []
    skipped = []
    moving_planes = 0
    target_hex = hex(target_h).lower()

    for wid, wh in picked:
        wrow = by_id.get(int(wid)) or {}
        cur_state = wrow.get("air_base_state")
        cur_tr = str(wrow.get("transfer_target_handle") or "").lower()
        planes_n = int(wrow.get("planes") or 0)
        if not to_reserve:
            if cur_state == target_sid and not cur_tr:
                skipped.append({
                    "id": wid,
                    "type": wrow.get("type"),
                    "planes": planes_n,
                    "status": "already_at_target",
                    "air_base_state": cur_state,
                })
                continue
            if cur_tr and cur_tr == target_hex:
                skipped.append({
                    "id": wid,
                    "type": wrow.get("type"),
                    "planes": planes_n,
                    "status": "already_transferring",
                    "transfer_target_handle": cur_tr,
                })
                continue
        moving_planes += planes_n
        to_send.append({
            "id": wid,
            "handle": wh,
            "ptr": int(wrow["ptr"], 16) if wrow.get("ptr") else 0,
            "type": wrow.get("type"),
            "planes": planes_n,
            "from_state": cur_state,
            "from_province": wrow.get("air_base_province"),
        })
    return to_send, skipped, moving_planes


def _estimate_airbase_capacity(target_ab, target_sid, moving_planes):
    """估算目标机场转场后的驻机总数与超容告警文本，返回 `(cap_after, cap_warn)`。"""
    if not (target_ab and target_ab.get("capacity")):
        return None, None
    cap_total = int(target_ab["capacity"])
    cur_p = int(target_ab.get("current_planes") or 0)
    est_p = cur_p + moving_planes
    cap_after = {
        "current_planes": cur_p,
        "incoming_planes": moving_planes,
        "estimated_total_planes": est_p,
        "capacity": cap_total,
        "overcrowded": est_p > cap_total,
    }
    cap_warn = None
    if est_p > cap_total:
        cap_warn = (
            "target airbase state %s (%s) capacity is %d planes (level %s), "
            "but transfer will bring estimated total to %d (+%d overcrowded; mission efficiency penalty applies)"
            % (
                target_sid,
                target_ab.get("state_name") or "?",
                cap_total,
                target_ab.get("level"),
                est_p,
                est_p - cap_total,
            )
        )
    return cap_after, cap_warn


def _make_transfer_done_fn(p, wptr, target_h, to_reserve):
    """生成用于 `cmdwin.post_drained` 的单联队转场生效轮询回调。"""
    def _transfer_done():
        if not C._heap_ptr(wptr):
            return False
        try:
            if to_reserve:
                return bool(p.u8(wptr + C.WING_BUSY_0x79))
            return int(p.u64(wptr + C.WING_TRANSFER_TARGET)) == target_h
        except Exception:
            return False
    return _transfer_done


def _post_transfer_cmd(g, cmd, done_fn):
    """投递转场命令并兼容不接受 `done_fn` 参数的旧桩函数签名。"""
    import cmdwin
    try:
        return cmdwin.post_drained(g, cmd, seconds=2.0, done_fn=done_fn)
    except TypeError:
        return cmdwin.post_drained(g, cmd, seconds=2.0)


def _verify_transfer_readback(g, tag, wptr, target_h, target_sid, to_reserve):
    """发令后立即回读 `wing + 0x48`（或解散态 `+0x79`）并在瞬移直达时复查机场归属。"""
    read_tr = None
    verified = False
    arrived = False
    if not C._heap_ptr(wptr):
        return read_tr, verified, arrived
    p = g.p
    try:
        if to_reserve:
            verified = bool(p.u8(wptr + C.WING_BUSY_0x79))
            arrived = verified
        else:
            read_tr = int(p.u64(wptr + C.WING_TRANSFER_TARGET))
            verified = read_tr == target_h
            if not verified:
                # 极快完成或瞬移场景：复查是否已直接落入目标机场
                ab_after = air_hook("airbase_wings", AB.airbase_wings)(g, tag) or {}
                meta = (ab_after.get("by_wing_ptr") or {}).get(wptr) or {}
                if meta.get("air_base_state") == target_sid:
                    verified = True
                    arrived = True
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('airops_sub.transfer._verify_transfer_readback', _diag_e)
    return read_tr, verified, arrived


def _execute_single_transfer(g, tag, item, target_h, target_sid,
                             to_reserve, keep_army, region_id, m_mask):
    """执行单支联队的转场命令构造、CanExecute 预检、投递与内存回读校验。"""
    wid = item["id"]
    wptr = item["ptr"]
    make_fn = air_hook("make_transfer", CMD.make_transfer)
    can_fn = air_hook("can_exec", CMD.can_exec)
    can_rva = air_hook("CANEXEC_TRANSFER", C.CANEXEC_TRANSFER)
    try:
        cmd = make_fn(
            g, item["handle"], target_h,
            to_reserve=bool(to_reserve),
            keep_army=bool(keep_army),
            region_id=int(region_id or 0),
            mission_mask=m_mask,
        )
        if not can_fn(g, cmd, can_rva):
            return False, {
                "id": wid,
                "type": item["type"],
                "ok": False,
                "can_execute": False,
                "posted": 0,
                "from_state": item["from_state"],
                "error": (
                    "CStratAirTransferCommand::CanExecute refused "
                    "(check carrier/land mismatch, wing readiness +0x64/+0x60, or airbase ownership)"
                ),
            }
        done_fn = _make_transfer_done_fn(g.p, wptr, target_h, bool(to_reserve))
        pr = _post_transfer_cmd(g, cmd, done_fn)
        read_tr, verified, arrived = _verify_transfer_readback(
            g, tag, wptr, target_h, target_sid, to_reserve,
        )
        row_ok = bool(pr.get("posted")) and (verified or not C._heap_ptr(wptr))
        in_transit = bool(row_ok and (not to_reserve) and (not arrived))
        return row_ok, {
            "id": wid,
            "type": item["type"],
            "planes": item["planes"],
            "from_state": item["from_state"],
            "to_state": target_sid,
            "ok": row_ok,
            "can_execute": True,
            "verified": verified,
            "order_verified": verified,
            "arrived": arrived,
            "in_transit": in_transit,
            "transfer_target_readback": hex(read_tr) if read_tr else None,
            "posted": pr.get("posted"),
            "drained": pr.get("drained"),
        }
    except Exception as exc:
        return False, {
            "id": wid,
            "type": item["type"],
            "ok": False,
            "error": "%s: %s" % (type(exc).__name__, exc),
        }


def _build_dry_run_response(out_base, to_send, skipped, target_sid, target_prov):
    """构造 `dry_run=True` 0 注入预览响应体。"""
    return {
        **out_base,
        "ok": True,
        "planned_transfers": [
            {
                "id": x["id"],
                "type": x["type"],
                "planes": x["planes"],
                "from_state": x["from_state"],
                "from_province": x["from_province"],
                "to_state": target_sid,
                "to_province": target_prov,
                "handle": hex(x["handle"]),
            }
            for x in to_send
        ],
        "skipped": skipped,
    }


def _build_transfer_out_base(dry_run, to_reserve, target_ab, target_sid,
                             target_prov, target_h, picked, to_send, skipped,
                             cap_after, cap_warn):
    """构造 `transfer_wings` 各返回分支共用的基础元数据字段。"""
    return {
        "dry_run": bool(dry_run),
        "to_reserve": bool(to_reserve),
        "target_state": target_sid,
        "target_state_name": target_ab.get("state_name") if target_ab else None,
        "target_province": target_prov,
        "target_airbase_handle": target_ab.get("handle") if target_ab else None,
        "target_airbase_handle_hex": hex(target_h) if target_h else None,
        "wings_selected": len(picked),
        "to_transfer_count": len(to_send),
        "already_at_target_count": len(skipped),
        "capacity_estimate": cap_after,
        "capacity_warning": cap_warn,
    }


def _finalize_transfer_result(out_base, skipped, results, ok_cnt, fail_cnt,
                              target_sid, target_prov):
    """汇总全部单联队转场执行结果并按需附带在途提醒 `arrival_note`。"""
    in_transit_n = sum(1 for r in results if r.get("in_transit"))
    res_out = {
        **out_base,
        "ok": ok_cnt > 0 and fail_cnt == 0,
        "transferred_count": ok_cnt,
        "failed_count": fail_cnt,
        "in_transit_count": in_transit_n,
        "arrived": bool(ok_cnt > 0 and in_transit_n == 0),
        "skipped": skipped,
        "results": results,
    }
    if in_transit_n > 0:
        res_out["arrival_note"] = (
            "%d wing(s) accepted transfer order and are IN TRANSIT to state %s (province %s); "
            "air_base_state will stay at the origin airport until game time advances and the wings land. "
            "Check inspect(topic='air') until transferring is cleared before launching paradrops from the destination."
            % (in_transit_n, target_sid, target_prov)
        )
    return res_out


def transfer_wings(g, wings, target_state=None, target_province=None,
                   to_reserve=False, keep_army=False, region_id=0, mission=0,
                   tag=None, dry_run=False):
    """将一支或多支空军联队转场至指定州/省空军基地（或解散回后备机库）。

    支持 0 注入前置校验、幂等跳过、容量预警、`dry_run` 预览以及实写 `CanExecute` + 回读确认。
    """
    c = g._c(tag)
    m_mask, m_err = _parse_transfer_mission(mission)
    if m_err is not None:
        return m_err
    target_ab, t_err = _resolve_transfer_target(
        g, c.tag, target_state, target_province, to_reserve,
    )
    if t_err is not None:
        return t_err

    try:
        picked = air_hook("select_wings", CMD.select_wings)(g, wings, tag=c.tag)
    except Exception as e:
        return {"ok": False, "blocked_by": "invalid_wings", "error": str(e)}
    if not picked:
        return {
            "ok": False,
            "blocked_by": "no_matching_wings",
            "error": "selector %r matched no player air wings" % (wings,),
        }

    cw = air_hook("country_wings", WR.country_wings)(g, c.tag) or {}
    by_id = {int(w["id"]): w for w in (cw.get("wings") or []) if w.get("id") is not None}
    target_h = int(target_ab["packed_handle"]) if target_ab else 0
    target_sid = target_ab.get("state_id") if target_ab else None
    target_prov = target_ab.get("province") if target_ab else None

    to_send, skipped, moving_planes = _partition_transfer_wings(
        picked, by_id, to_reserve, target_sid, target_h,
    )
    cap_after, cap_warn = _estimate_airbase_capacity(target_ab, target_sid, moving_planes)
    out_base = _build_transfer_out_base(
        dry_run, to_reserve, target_ab, target_sid, target_prov, target_h,
        picked, to_send, skipped, cap_after, cap_warn,
    )
    if not to_send:
        return {
            **out_base,
            "ok": True,
            "transferred_count": 0,
            "failed_count": 0,
            "skipped": skipped,
            "results": [],
            "note": "all selected wing(s) are already at or transferring to the target airbase",
        }
    if dry_run:
        return _build_dry_run_response(out_base, to_send, skipped, target_sid, target_prov)

    results = []
    ok_cnt = 0
    fail_cnt = 0
    for item in to_send:
        row_ok, row_res = _execute_single_transfer(
            g, c.tag, item, target_h, target_sid, to_reserve, keep_army, region_id, m_mask,
        )
        ok_cnt += 1 if row_ok else 0
        fail_cnt += 0 if row_ok else 1
        results.append(row_res)

    return _finalize_transfer_result(
        out_base, skipped, results, ok_cnt, fail_cnt, target_sid, target_prov,
    )
