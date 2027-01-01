# -*- coding: utf-8 -*-
"""伞降双命令通道（COrderSetParadropSourceCommand + COrderSetParadropTargetCommand）与共用轮询工具。"""
from __future__ import annotations

import struct
import sys
import time

import cmdwin

from . import constants as C
from session_state import make_facade_hook as _mk_facade_hook
aw_hook = _mk_facade_hook(("armyops_win", "calling.armyops_win"))
from .groups import (
    _format_no_valid_divisions,
    _mkhandlearray,
    can_division_paradrop,
    divisions_of,
    paratrooper_divisions,
    validate_division_ptrs,
    validate_orders_group_ptr,
)
from .lifecycle import delete_order
from .orders_read import assigned_of, orders, set_order_executing
from .paradrop_query import (
    _paradrop_order_targets,
    _transport_tier_name,
    paradrop_sources,
    paradrop_targets,
)


def _find_duplicate_target_orders(g, og, order_type, tgt_prov):
    """查找同集团军中已指向同一目标省的同类型（伞降/登陆）订单列表。"""
    p, dups = g.p, []
    try:
        for o in (aw_hook("orders", orders)(g, og) or ()):
            if o.get("type") != order_type:
                continue
            optr = int(o["ptr"], 16) if isinstance(o.get("ptr"), str) else int(o.get("ptr") or 0)
            if not optr:
                continue
            tgts = _paradrop_order_targets(p, optr)
            if tgt_prov in tgts:
                dups.append({
                    "order_id": int(o["id"]), "source_province": int(p.i32(optr + 0xB8)),
                    "targets": tgts, "assigned": o.get("assigned_divisions"),
                })
    except Exception:
        return []
    return dups


def _post_with_done_fn(g, cmd, vt_rva, wait_s, done_fn):
    cmdwin.attach_fake_vtable(g, cmd, vt_rva)
    sec = min(2.5, float(wait_s or 8.0))
    try:
        return cmdwin.post_drained(g, cmd, seconds=sec, done_fn=done_fn)
    except TypeError:
        return cmdwin.post_drained(g, cmd, seconds=sec)


def _poll_typed_order(g, og, order_type, oid_req, before_ids, wait_s):
    """轮询新建或更新后的 type-3 / type-4 订单，返回 (oid, optr)。"""
    oid, optr, deadline = oid_req, 0, time.time() + min(5.0, float(wait_s or 8.0))
    _orders = aw_hook("orders", orders)
    while time.time() < deadline:
        cur = _orders(g, og) or []
        if oid_req == 0:
            fresh = [o for o in cur if o["id"] not in before_ids and o.get("type") == order_type]
            if fresh:
                oid = int(fresh[-1]["id"])
                optr = int(fresh[-1]["ptr"], 16) if isinstance(fresh[-1]["ptr"], str) else int(fresh[-1]["ptr"])
                break
        else:
            hit = [o for o in cur if o["id"] == oid_req and o.get("type") == order_type]
            if hit:
                optr = int(hit[0]["ptr"], 16) if isinstance(hit[0]["ptr"], str) else int(hit[0]["ptr"])
                break
        time.sleep(0.05)
    return oid, optr


def _build_paradrop_source_cmd(g, og, src_prov, order_id=0, valid_divs=()):
    """按 PE 1.19.5.0 布局构造 COrderSetParadropSourceCommand (0x50 字节)。"""
    p = g.p
    og_handle = p.u64(int(og) + C.OG_HANDLE)
    if valid_divs:
        a_hdr = aw_hook("_mkhandlearray", _mkhandlearray)(g, valid_divs)
        arr_data, arr_cap, arr_sz, arr_alloc = struct.unpack("<QiiQ", p.read(a_hdr, 0x18))
    else:
        arr_data, arr_cap, arr_sz, arr_alloc = 0, 0, 0, p.base + C.G_DEFAULT_ALLOC
    return cmdwin.build_by_vt(g, C.VT_PARADROP_SOURCE, C.SIZE_PARADROP_SOURCE, [
        (0x28, "<Q", og_handle), (0x30, "<i", int(order_id)), (0x34, "<i", int(src_prov)),
        (0x38, "<Q", arr_data), (0x40, "<i", arr_cap), (0x44, "<i", arr_sz), (0x48, "<Q", arr_alloc),
    ])


def _build_paradrop_target_cmd(g, og, order_id, tgt_prov):
    """按 PE 1.19.5.0 布局构造 COrderSetParadropTargetCommand (0x38 字节)。"""
    return cmdwin.build_by_vt(g, C.VT_PARADROP_TARGET, C.SIZE_PARADROP_TARGET, [
        (0x28, "<Q", g.p.u64(int(og) + C.OG_HANDLE)), (0x30, "<i", int(order_id)), (0x34, "<i", int(tgt_prov)),
    ])


def _check_paradrop_divisions_and_land(g, og, tgt_prov, divisions):
    """Guard 1-4：集团军指针、师指针、伞兵资格与目标陆地校验。"""
    p = g.p
    og_ok, og_err, og_det = aw_hook("validate_orders_group_ptr", validate_orders_group_ptr)(p, og)
    if not og_ok:
        blk = "stale_orders_group_pointer" if og_det.get("stale_pointer") else "invalid_orders_group"
        return None, None, (False, og_err, {"blocked_by": blk, "orders_group": hex(og), **og_det})
    raw_divs = divisions if divisions is not None else aw_hook("divisions_of", divisions_of)(g, og)
    valid_divs, rejected = aw_hook("validate_division_ptrs", validate_division_ptrs)(p, raw_divs)
    if not valid_divs:
        stale = any(r.get("stale_pointer") for r in rejected)
        return None, None, (False, _format_no_valid_divisions(rejected, "paradrop"), {
            "blocked_by": "stale_division_pointer" if stale else "invalid_divisions",
            "stale_pointer": stale, "orders_group": hex(og), "rejected": rejected[:10],
        })
    _can_pd = aw_hook("can_division_paradrop", can_division_paradrop)
    para_divs, skipped = [], []
    for d in valid_divs:
        (skipped.append(hex(int(d))) if _can_pd(p, d) is False else para_divs.append(d))
    if not para_divs:
        try:
            avail = aw_hook("paratrooper_divisions", paratrooper_divisions)(g)
        except Exception:
            avail = {}
        return None, None, (False, (
            "所传 %d 个师全为非伞兵师（CDivisionTemplate+0x5B5 == 0），无法执行伞降。"
            "本国当前可用伞兵师共 %d 个（见 available_paratroopers）。"
            % (len(skipped), int(avail.get("paratrooper_count") or 0))
        ), {"blocked_by": "no_paratrooper_divisions", "orders_group": hex(og), "non_paratroopers": skipped[:24], "available_paratroopers": avail})
    try:
        import mapdata
        _, ptype = mapdata.load_definitions()
        if ptype and ptype.get(tgt_prov) != "land":
            return None, None, (False, (
                "目标省 %d 类型为 %r（非陆地省），无法伞降；命令未提交。" % (tgt_prov, ptype.get(tgt_prov))
            ), {"blocked_by": "non_land_target", "orders_group": hex(og), "target_province": tgt_prov, "target_province_type": ptype.get(tgt_prov)})
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('armyops_sub.paradrop._check_paradrop_divisions_and_land', _diag_e)
    return para_divs, skipped, None


def _check_paradrop_airbase_and_range(g, og, src_prov, tgt_prov, oid_req, valid_divs, explicit_divisions, skipped, dry_run, replace_existing, allow_duplicate):
    """Guard 5-7：起飞机场运力、航程与重复目标冲突校验，并组装 info 基础字典。"""
    src_meta = aw_hook("paradrop_sources", paradrop_sources)(g)
    if src_prov <= 0:
        pt = aw_hook("paradrop_targets", paradrop_targets)(g, orders_group=og, source_province=None, limit=5)
        if not pt.get("ok") or not pt.get("source_province"):
            return 0, {}, [], (False, pt.get("error") or "无法自动确定伞降起飞机场省，请显式传入 source", {"probe": pt})
        src_prov = int(pt["source_province"])
    if src_prov == tgt_prov:
        return 0, {}, [], (False, "source_province 与 target_province 不能相同 (%d)" % src_prov, {})

    matched = next((s for s in (src_meta.get("sources") or ()) if int(s["province"]) == src_prov or src_prov in (s.get("all_provinces") or ())), None)
    src_t = int((matched or {}).get("transport_planes") or 0)
    src_avail = int((matched or {}).get("available_paradrop_planes") or 0)
    eff_rng = float(matched["max_transport_range_km"]) if (matched and matched.get("max_transport_range_km")) else float(src_meta.get("range_km") or 1000.0)
    info = {
        "orders_group": hex(og), "source_province": src_prov, "source_state": (matched or {}).get("state_id"),
        "target_province": tgt_prov, "divisions_passed": len(valid_divs), "divisions_to_assign": len(valid_divs),
        "divisions_source": "explicit" if explicit_divisions else "army_all_paratroopers",
        "division_ptrs_to_assign": [hex(int(d)) for d in valid_divs],
        "range_km": eff_rng, "transport_tier": _transport_tier_name(eff_rng),
        "source_transport_planes": src_t, "source_available_paradrop_planes": src_avail,
        "total_transport_planes": src_meta.get("total_transport_planes"), "min_planes_required": C.MIN_PARADROP_PLANES,
        "ready_sources": [
            {"state_id": x["state_id"], "province": x["province"], "available_paradrop_planes": x["available_paradrop_planes"], "max_transport_range_km": x.get("max_transport_range_km")}
            for x in (src_meta.get("ready_sources") or ())
        ],
        "dry_run": bool(dry_run),
    }
    if skipped:
        info["skipped_non_paratroopers"] = skipped
    try:
        import mapdata
        info["distance_km"] = mapdata.province_distance_km(src_prov, tgt_prov)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('armyops_sub.paradrop._check_paradrop_airbase_and_range', _diag_e)

    if src_meta.get("airbase_scan_ok") and src_avail < C.MIN_PARADROP_PLANES:
        return src_prov, info, [], _build_insufficient_transports_err(src_meta, matched, src_prov, src_avail, src_t, info)
    dkm = info.get("distance_km")
    if eff_rng and dkm is not None and float(dkm) > float(eff_rng) + 1e-6:
        info["blocked_by"] = "out_of_range"
        return src_prov, info, [], (False, (
            "目标省 %d 超出运输机航程：%.1f km > %.0f km（%s）。命令未提交、0 时钟推进。%s"
            % (tgt_prov, float(dkm), float(eff_rng), _transport_tier_name(eff_rng), C.PARADROP_RANGE_HINT)
        ), info)

    dups = _find_duplicate_target_orders(g, og, C.ORDER_TYPE_PARADROP, tgt_prov) if (oid_req == 0 and not allow_duplicate) else []
    if dups and not replace_existing:
        info["blocked_by"] = "duplicate_paradrop_target"
        info["existing_orders"] = dups
        return src_prov, info, dups, (False, (
            "集团军 %s 已存在指向目标省 %d 的伞降订单（order_id=%s）；为避免重复挂单拆分伞兵，已拦截。"
            "如需更新请传 order_id=%d，如需替换请传 replace_existing=True，或传 allow_duplicate=True 强制新建。"
            % (hex(og), tgt_prov, [x["order_id"] for x in dups], dups[0]["order_id"])
        ), info)
    return src_prov, info, dups, None


def _build_insufficient_transports_err(src_meta, matched, src_prov, src_avail, src_t, info):
    info["blocked_by"] = "insufficient_transports_at_source"
    tw_all = src_meta.get("transport_wings") or []
    info["transport_wings"] = tw_all
    src_sid = (matched or {}).get("state_id")
    in_transit = [
        tw for tw in tw_all
        if tw.get("transferring") and ((src_sid is not None and tw.get("transferring_to_state") == src_sid) or tw.get("transferring_to_province") == src_prov)
    ]
    transit_msg = ""
    if in_transit:
        info["in_transit_to_source"] = in_transit
        desc = ", ".join("联队#%s(%d架, 从州%s飞往州%s)" % (x.get("id"), int(x.get("planes") or 0), x.get("air_base_state"), x.get("transferring_to_state")) for x in in_transit[:4])
        transit_msg = " 检测到运输机正在向该机场转场途中：%s，请推进游戏时间待其落地后再建单。" % desc
    ready_desc = ", ".join("省%d(州%d, %d架)" % (x["province"], x["state_id"], x["available_paradrop_planes"]) for x in (src_meta.get("ready_sources") or ())[:6]) or "无（请先将至少 50 架空闲运输机转场到起飞机场）"
    return False, (
        "起飞机场省 %d 当前停驻空闲运输机仅 %d 架（总计 %d 架），不足引擎门槛 %d 架（按机场空闲运输机总数计，不按师数倍乘）；"
        "命令未提交、0 时钟推进。%s当前可直接起飞的机场：%s。"
        % (src_prov, src_avail, src_t, C.MIN_PARADROP_PLANES, transit_msg, ready_desc)
    ), info


def _submit_paradrop_target(g, og, oid, optr, oid_req, src_prov, tgt_prov, wait, confirm, info):
    """Step 2：提交 COrderSetParadropTargetCommand，拒绝时自动回滚新单并按需启攻。"""
    p = g.p
    cmd_tgt = _build_paradrop_target_cmd(g, og, oid, tgt_prov)
    can_tgt = bool(g.call(p.base + C.CANEXEC_PARADROP_TARGET, (cmd_tgt, 0), absolute=True, force=True) & 0xFF)
    info.update(target_cmd=hex(cmd_tgt), target_can_execute=can_tgt)
    if not can_tgt:
        if oid_req == 0:
            try:
                info["rollback_delete"] = aw_hook("delete_order", delete_order)(g, og, oid)
            except Exception as _re:
                info["rollback_delete_error"] = repr(_re)
        why = (
            "（可能原因：1) 起飞机场省 %d 停驻空闲运输机不足 %d 架 [当前该机场可用=%d 架 / 全军=%s 架，按机场总数计]；"
            "2) 目标省 %d 超出运输机航程 [估算距离=%s km / 航程=%s km]；3) 目标省为海洋或不可通行州）"
            % (src_prov, C.MIN_PARADROP_PLANES, info["source_available_paradrop_planes"],
               info.get("total_transport_planes"), tgt_prov, info.get("distance_km"), info.get("range_km"))
        )
        return False, "COrderSetParadropTargetCommand::CanExecute refused %s" % why, info

    posted_tgt = _post_with_done_fn(g, cmd_tgt, C.VT_PARADROP_TARGET, wait, lambda: tgt_prov in _paradrop_order_targets(p, optr))
    tgts_after = _paradrop_order_targets(p, optr)
    info.update(target_posted=posted_tgt, target_provinces_after=tgts_after, assigned_divisions=aw_hook("assigned_of", assigned_of)(g, og, oid))
    if confirm:
        try:
            info["executing_set"] = bool(aw_hook("set_order_executing", set_order_executing)(g, optr, True))
            info["executing_after"] = int(p.u8(optr + C.OI_EXECUTING))
        except Exception as _ce:
            info["executing_error"] = repr(_ce)
    ok_final = bool(posted_tgt.get("posted")) and (tgt_prov in tgts_after or not tgts_after)
    return ok_final, ("" if ok_final else "target command posted but target province not verified"), info


def paradrop(g, orders_group, source_province, target_province, divisions=None, order_id=0, confirm=False, wait=8.0, dry_run=False, replace_existing=False, allow_duplicate=False):
    """PE 1.19.5.0 原生伞降双命令通道（7 重 0 注入预检 + Step1 源命令 + Step2 目标命令）。"""
    if sys.platform != "win32":
        return False, "paradrop/PE 仅支持 Windows 1.19.5.0", {}
    try:
        og = int(orders_group, 16) if isinstance(orders_group, str) else int(orders_group)
    except Exception:
        return False, "invalid orders_group pointer format: %r" % (orders_group,), {"blocked_by": "invalid_orders_group"}
    tgt_prov, oid_req = int(target_province), int(order_id or 0)
    if tgt_prov <= 0:
        return False, "invalid target_province %r" % (target_province,), {}

    valid_divs, skipped, err_res = _check_paradrop_divisions_and_land(g, og, tgt_prov, divisions)
    if err_res is not None:
        return err_res
    src_prov = int(source_province) if source_province is not None else 0
    src_prov, info, dups, err_res = _check_paradrop_airbase_and_range(
        g, og, src_prov, tgt_prov, oid_req, valid_divs, divisions is not None, skipped, dry_run, replace_existing, allow_duplicate
    )
    if err_res is not None:
        return err_res

    p, own = g.p, (g._inj is None)
    if own:
        g.attach()
    try:
        if dups and replace_existing and not dry_run:
            info["replaced_orders"] = [{"order_id": d["order_id"], "deleted": bool(dr.get("ok")), "detail": dr} for d in dups for dr in (aw_hook("delete_order", delete_order)(g, og, d["order_id"]),)]
        cmd_src = _build_paradrop_source_cmd(g, og, src_prov, order_id=oid_req, valid_divs=valid_divs)
        can_src = bool(g.call(p.base + C.CANEXEC_PARADROP_SOURCE, (cmd_src, 0), absolute=True, force=True) & 0xFF)
        info.update(source_cmd=hex(cmd_src), source_can_execute=can_src)
        if not can_src:
            return False, (
                "COrderSetParadropSourceCommand::CanExecute refused (order_id=%d, source=%d; 检查该机场是否有己方控制权且停驻空闲运输机总数 >= %d 架)"
                % (oid_req, src_prov, C.MIN_PARADROP_PLANES)
            ), info
        if dry_run:
            return _finish_paradrop_dry_run(g, og, oid_req, tgt_prov, valid_divs, divisions is not None, info)
        before_ids = {o["id"] for o in (aw_hook("orders", orders)(g, og) or [])}
        info["source_posted"] = _post_with_done_fn(g, cmd_src, C.VT_PARADROP_SOURCE, wait, lambda: _order_src_ready(g, og, C.ORDER_TYPE_PARADROP, oid_req, before_ids, src_prov))
        oid, optr = _poll_typed_order(g, og, C.ORDER_TYPE_PARADROP, oid_req, before_ids, wait)
        info.update(order_id=oid, order_ptr=hex(optr) if optr else None)
        if not oid or not optr:
            return False, "COrderSetParadropSourceCommand 已入队但未出现 type-4 伞降订单", info
        try:
            info.update(source_province_after=int(p.i32(optr + 0xB8)), assigned_after_source=aw_hook("assigned_of", assigned_of)(g, og, oid))
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('armyops_sub.paradrop.paradrop', _diag_e)
        return _submit_paradrop_target(g, og, oid, optr, oid_req, src_prov, tgt_prov, wait, confirm, info)
    finally:
        if own:
            g.detach()


def _order_src_ready(g, og, order_type, oid_req, before_ids, src_prov):
    try:
        cur = aw_hook("orders", orders)(g, og) or []
        if oid_req == 0:
            return any(o["id"] not in before_ids and o.get("type") == order_type for o in cur)
        for o in cur:
            if o["id"] == oid_req and o.get("type") == order_type:
                op_c = int(o["ptr"], 16) if isinstance(o["ptr"], str) else int(o["ptr"])
                return int(g.p.i32(op_c + 0xB8)) == src_prov
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('armyops_sub.paradrop._order_src_ready', _diag_e)
    return False


def _finish_paradrop_dry_run(g, og, oid_req, tgt_prov, valid_divs, explicit_divisions, info):
    if oid_req > 0:
        cmd_tgt = _build_paradrop_target_cmd(g, og, oid_req, tgt_prov)
        can_tgt = bool(g.call(g.p.base + C.CANEXEC_PARADROP_TARGET, (cmd_tgt, 0), absolute=True, force=True) & 0xFF)
        info.update(target_cmd=hex(cmd_tgt), target_can_execute=can_tgt)
        return bool(can_tgt), ("" if can_tgt else "COrderSetParadropTargetCommand::CanExecute refused"), info
    info["note"] = (
        "dry_run=True：已通过全部 0 注入预检（将指派 %d 个伞兵师 [来源=%s]、陆地目标、起飞机场停驻空闲运输机 %d >= %d 架、航程 %.1f <= %.0f km）及源命令 CanExecute。%s"
        % (
            len(valid_divs), info["divisions_source"], info["source_available_paradrop_planes"],
            C.MIN_PARADROP_PLANES, float(info.get("distance_km") or 0.0), float(info["range_km"]),
            "" if explicit_divisions else "未传 divisions 时默认指派整军全部伞兵师；如需分投多个目标，请显式传 divisions=[...]。",
        )
    )
    return True, "", info
