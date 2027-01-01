# -*- coding: utf-8 -*-
"""两栖登陆双命令通道与沿海目标省枚举（COrderSetInvasionSourceCommand / CAddNavalInvasionTargetCommand）。"""
from __future__ import annotations

import struct

import cmdwin

from . import constants as C
from session_state import make_facade_hook as _mk_facade_hook
aw_hook = _mk_facade_hook(("armyops_win", "calling.armyops_win"))
from .groups import (
    _format_no_valid_divisions,
    _mkhandlearray,
    divisions_of,
    validate_division_ptrs,
    validate_orders_group_ptr,
)
from .lifecycle import delete_order
from .orders_read import assigned_of, orders, set_order_executing
from .paradrop import (
    _find_duplicate_target_orders,
    _order_src_ready,
    _poll_typed_order,
    _post_with_done_fn,
)
from .paradrop_query import _paradrop_order_targets


def _is_coastal_land_province(pid, adj, ptype):
    """0 注入判断省 ID 是否为邻接海域的沿海陆地省。"""
    if ptype and ptype.get(int(pid)) != "land":
        return False
    if not adj:
        return True
    return any(ptype.get(int(nb)) == "sea" for nb in (adj.get(int(pid)) or ()))


def _build_invasion_source_cmd(g, og, src_prov, order_id=0, valid_divs=(), auto_assign=0):
    """构造 COrderSetInvasionSourceCommand (0x60 字节)。"""
    p = g.p
    og_handle = p.u64(int(og) + C.OG_HANDLE)
    if valid_divs:
        a_hdr = aw_hook("_mkhandlearray", _mkhandlearray)(g, valid_divs)
        arr_data, arr_cap, arr_sz, arr_alloc = struct.unpack("<QiiQ", p.read(a_hdr, 0x18))
    else:
        arr_data, arr_cap, arr_sz, arr_alloc = 0, 0, 0, p.base + C.G_DEFAULT_ALLOC
    return cmdwin.build_by_vt(g, C.VT_INVASION_SOURCE, C.SIZE_INVASION_SOURCE, [
        (0x28, "<Q", og_handle), (0x30, "<i", int(order_id)), (0x38, "<i", int(src_prov)),
        (0x40, "<Q", arr_data), (0x48, "<i", arr_cap), (0x4C, "<i", arr_sz),
        (0x50, "<Q", arr_alloc), (0x58, "<B", 1 if auto_assign else 0),
    ])


def _build_invasion_add_target_cmd(g, og, order_id, tgt_prov):
    """构造 CAddNavalInvasionTargetCommand (0x38 字节)。"""
    return cmdwin.build_by_vt(g, C.VT_INVASION_ADD_TARGET, C.SIZE_INVASION_ADD_TARGET, [
        (0x28, "<Q", g.p.u64(int(og) + C.OG_HANDLE)), (0x30, "<i", int(order_id)), (0x34, "<i", int(tgt_prov)),
    ])


def _build_invasion_remove_target_cmd(g, og, order_id, tgt_prov):
    """构造 CRemoveNavalInvasionTargetCommand (0x38 字节)。"""
    return cmdwin.build_by_vt(g, C.VT_INVASION_REMOVE_TARGET, C.SIZE_INVASION_REMOVE_TARGET, [
        (0x28, "<Q", g.p.u64(int(og) + C.OG_HANDLE)), (0x30, "<i", int(order_id)), (0x34, "<i", int(tgt_prov)),
    ])


def _load_sea_region_map():
    try:
        from mapdata_sub.strategic_regions import load_strategic_regions
        return (load_strategic_regions() or {}).get("prov_to_region") or {}
    except Exception:
        return {}


def naval_invasion_targets(g, source_province=None, target_tag=None, tag=None, limit=80):
    """纯只读 0 注入枚举己方沿海起航候选省与目标沿海登陆省。"""
    import mapdata
    my_tag = str(g._c(tag).tag or "").upper()
    want_tag = str(target_tag or "").strip().upper() or None
    _, ptype = mapdata.load_definitions()
    adj = mapdata.build_adjacency()
    _, p2st = mapdata.load_state_provinces()
    ctrl_raw = mapdata.province_controller_map(g)
    ctrl_map = ctrl_raw[0] if isinstance(ctrl_raw, tuple) else (ctrl_raw or {})
    cdata = mapdata.province_centroids() or {}

    my_coastal = sorted(int(pid) for pid, ct in ctrl_map.items() if str(ct or "").upper() == my_tag and _is_coastal_land_province(pid, adj, ptype))
    src_p = int(source_province) if source_province else (my_coastal[0] if my_coastal else 0)
    sr_p2r = _load_sea_region_map()

    hits = []
    for pid, ct in ctrl_map.items():
        pid_i, ct_u = int(pid), str(ct or "").upper()
        if pid_i == src_p or (want_tag and ct_u != want_tag) or (not want_tag and (not ct_u or ct_u == my_tag)):
            continue
        if not _is_coastal_land_province(pid_i, adj, ptype):
            continue
        dkm = mapdata.province_distance_km(src_p, pid_i, cdata) if src_p > 0 else None
        sea_nbs = sorted(int(nb) for nb in (adj.get(pid_i) or ()) if ptype.get(int(nb)) == "sea")
        hits.append({
            "province": pid_i, "controller": ct_u, "state": p2st.get(pid_i),
            "distance_km": round(float(dkm), 1) if isinstance(dkm, (int, float)) else None,
            "adjacent_sea_provinces": sea_nbs[:6],
            "adjacent_sea_regions": sorted({int(sr_p2r[s]) for s in sea_nbs if s in sr_p2r})[:4],
        })
    hits.sort(key=lambda r: (r["distance_km"] if r["distance_km"] is not None else 999999.0, r["province"]))
    cap = max(1, int(limit or 80))
    return {
        "ok": True, "tag": my_tag, "source_province": src_p or None,
        "own_coastal_count": len(my_coastal), "own_coastal_sample": my_coastal[:20],
        "target_tag_filter": want_tag, "count": min(len(hits), cap),
        "total_candidates": len(hits), "targets": hits[:cap],
    }


def remove_naval_invasion_target(g, orders_group, order_id, target_province, wait=5.0, dry_run=False):
    """从已有 type-3 两栖登陆单移除指定目标省。"""
    p = g.p
    og_ok, og_err, og_det = aw_hook("validate_orders_group_ptr", validate_orders_group_ptr)(p, orders_group)
    if not og_ok:
        return False, og_err, {"blocked_by": "invalid_orders_group", **og_det}
    og = int(orders_group, 16) if isinstance(orders_group, str) else int(orders_group)
    oid, tgt_prov = int(order_id or 0), int(target_province or 0)
    if oid <= 0 or tgt_prov <= 0:
        return False, "order_id 与 target_province 均须为正整数", {}
    info = {"orders_group": hex(og), "order_id": oid, "target_province": tgt_prov, "dry_run": bool(dry_run)}
    if dry_run:
        info["note"] = "dry_run=True：0 注入预检通过，未发送移除命令。"
        return True, "", info
    own = g._inj is None
    if own:
        g.attach()
    try:
        cmd = _build_invasion_remove_target_cmd(g, og, oid, tgt_prov)
        can_ok = bool(g.call(p.base + C.CANEXEC_INVASION_REMOVE_TARGET, (cmd, 0), absolute=True, force=True) & 0xFF)
        info.update(cmd=hex(cmd), can_execute=can_ok)
        if not can_ok:
            return False, "CRemoveNavalInvasionTargetCommand::CanExecute refused", info
        cmdwin.attach_fake_vtable(g, cmd, C.VT_INVASION_REMOVE_TARGET)
        posted = cmdwin.post_drained(g, cmd, seconds=min(2.5, float(wait or 5.0)))
        info["posted"] = posted
        return bool(posted.get("posted")), ("" if posted.get("posted") else "Post refused"), info
    finally:
        if own:
            g.detach()


def _validate_invasion_inputs(g, orders_group, source_province, target_province, divisions, order_id, replace_existing, allow_duplicate):
    """全部 0 注入纯只读前置校验（集团军、师、沿海起止省、重复冲突）。"""
    p = g.p
    og_ok, og_err, og_det = aw_hook("validate_orders_group_ptr", validate_orders_group_ptr)(p, orders_group)
    if not og_ok:
        return None, (False, og_err, {"blocked_by": "invalid_orders_group", **og_det})
    og = int(orders_group, 16) if isinstance(orders_group, str) else int(orders_group)
    try:
        src_prov, tgt_prov, oid_req = int(source_province), int(target_province), int(order_id or 0)
    except Exception:
        return None, (False, "source_province / target_province / order_id 必须为整数", {})
    if src_prov <= 0 or tgt_prov <= 0:
        return None, (False, "source_province 与 target_province 必须为正整数", {})
    if src_prov == tgt_prov:
        return None, (False, "source_province 与 target_province 不能相同 (%d)" % src_prov, {"blocked_by": "same_province"})

    raw_divs = divisions if divisions is not None else aw_hook("divisions_of", divisions_of)(g, og)
    valid_divs, rejected = aw_hook("validate_division_ptrs", validate_division_ptrs)(p, raw_divs)
    if not valid_divs:
        return None, (False, _format_no_valid_divisions(rejected, "naval_invasion"), {"blocked_by": "no_valid_divisions", "orders_group": hex(og), "rejected": rejected[:10]})

    src_ok, tgt_ok, dist_km = _check_coastal_pair(src_prov, tgt_prov)
    if not src_ok:
        return None, (False, "起航省 %d 不是邻接海域的沿海港口省，无法发起两栖登陆；命令未提交。" % src_prov, {"blocked_by": "non_coastal_source", "orders_group": hex(og), "source_province": src_prov})
    if not tgt_ok:
        return None, (False, "目标省 %d 不是邻接海域的沿海陆地省，无法作为两栖登陆滩头；命令未提交。" % tgt_prov, {"blocked_by": "non_coastal_target", "orders_group": hex(og), "target_province": tgt_prov})

    dups = _find_duplicate_target_orders(g, og, C.ORDER_TYPE_NAVAL_INVASION, tgt_prov) if (oid_req == 0 and not allow_duplicate) else []
    if dups and not replace_existing:
        return None, (False, (
            "集团军 %s 已存在指向目标省 %d 的两栖登陆单（order_id=%s）；如需更新请传 order_id=%d，如需替换请传 replace_existing=True，或传 allow_duplicate=True。"
            % (hex(og), tgt_prov, [x["order_id"] for x in dups], dups[0]["order_id"])
        ), {"blocked_by": "duplicate_invasion_target", "orders_group": hex(og), "existing_orders": dups})
    return (og, src_prov, tgt_prov, oid_req, valid_divs, dist_km, dups), None


def _check_coastal_pair(src_prov, tgt_prov):
    src_ok, tgt_ok, dist_km = True, True, None
    try:
        import mapdata
        _, ptype = mapdata.load_definitions()
        adj = mapdata.build_adjacency()
        if ptype:
            src_ok = (ptype.get(src_prov) == "land" and _is_coastal_land_province(src_prov, adj, ptype))
            tgt_ok = (ptype.get(tgt_prov) == "land" and _is_coastal_land_province(tgt_prov, adj, ptype))
        dist_km = mapdata.province_distance_km(src_prov, tgt_prov)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('armyops_sub.invasion._check_coastal_pair', _diag_e)
    return src_ok, tgt_ok, dist_km


def _submit_invasion_target(g, og, oid, optr, oid_req, src_prov, tgt_prov, wait, confirm, info):
    """Step 2：提交 CAddNavalInvasionTargetCommand 并验证落地。"""
    p = g.p
    cmd_tgt = _build_invasion_add_target_cmd(g, og, oid, tgt_prov)
    can_tgt = bool(g.call(p.base + C.CANEXEC_INVASION_ADD_TARGET, (cmd_tgt, 0), absolute=True, force=True) & 0xFF)
    info.update(target_cmd=hex(cmd_tgt), target_can_execute=can_tgt)
    if not can_tgt:
        if oid_req == 0:
            try:
                info["rollback_delete"] = aw_hook("delete_order", delete_order)(g, og, oid)
            except Exception as _re:
                info["rollback_delete_error"] = repr(_re)
        return False, (
            "CAddNavalInvasionTargetCommand::CanExecute refused (order_id=%d, source=%d -> target=%d; 检查航线是否被敌方封闭海峡阻断或超出登陆规划限制)"
            % (oid, src_prov, tgt_prov)
        ), info
    posted_tgt = _post_with_done_fn(g, cmd_tgt, C.VT_INVASION_ADD_TARGET, wait, lambda: tgt_prov in _paradrop_order_targets(p, optr))
    tgts_after = _paradrop_order_targets(p, optr)
    info.update(target_posted=posted_tgt, target_provinces_after=tgts_after, assigned_divisions=aw_hook("assigned_of", assigned_of)(g, og, oid))
    if confirm:
        try:
            info["executing_set"] = bool(aw_hook("set_order_executing", set_order_executing)(g, optr, True))
            info["executing_after"] = int(p.u8(optr + C.OI_EXECUTING))
        except Exception as _ce:
            info["executing_error"] = repr(_ce)
    ok_final = bool(posted_tgt.get("posted")) and (tgt_prov in tgts_after or not tgts_after)
    return ok_final, ("" if ok_final else "invasion target command posted but target province not verified"), info


def naval_invasion(g, orders_group, source_province, target_province, divisions=None, order_id=0, confirm=False, wait=8.0, dry_run=False, replace_existing=False, allow_duplicate=False, verify_can_execute=False):
    """PE 1.19.5.0 原生两栖登陆双命令通道（0 注入预检 + Source + AddTarget）。"""
    parsed, err_res = _validate_invasion_inputs(g, orders_group, source_province, target_province, divisions, order_id, replace_existing, allow_duplicate)
    if err_res is not None:
        return err_res
    og, src_prov, tgt_prov, oid_req, valid_divs, dist_km, dups = parsed
    info = {
        "orders_group": hex(og), "order_type": C.ORDER_TYPE_NAVAL_INVASION,
        "source_province": src_prov, "target_province": tgt_prov,
        "divisions_passed": len(valid_divs), "divisions_to_assign": len(valid_divs),
        "divisions_source": "explicit" if divisions is not None else "army_all_divisions",
        "division_ptrs_to_assign": [hex(int(d)) for d in valid_divs],
        "distance_km": round(float(dist_km), 1) if isinstance(dist_km, (int, float)) else None,
        "dry_run": bool(dry_run), "confirm": bool(confirm),
    }
    if dry_run and not verify_can_execute:
        info["note"] = "dry_run=True（0 注入模式）：已通过全部纯只读预检（集团军有效、%d 师有效、起航省 %d 与目标省 %d 均为沿海陆地省、无重复冲突）。" % (len(valid_divs), src_prov, tgt_prov)
        return True, "", info

    p, own = g.p, (g._inj is None)
    if own:
        g.attach()
    try:
        if dups and replace_existing and not dry_run:
            info["replaced_orders"] = [{"order_id": d["order_id"], "deleted": bool(dr.get("ok")), "detail": dr} for d in dups for dr in (aw_hook("delete_order", delete_order)(g, og, d["order_id"]),)]
        cmd_src = _build_invasion_source_cmd(g, og, src_prov, order_id=oid_req, valid_divs=valid_divs)
        can_src = bool(g.call(p.base + C.CANEXEC_INVASION_SOURCE, (cmd_src, 0), absolute=True, force=True) & 0xFF)
        info.update(source_cmd=hex(cmd_src), source_can_execute=can_src)
        if not can_src:
            return False, (
                "COrderSetInvasionSourceCommand::CanExecute refused (order_id=%d, source=%d; 检查该港口是否有海军基地、是否已研发两栖登陆科技及未超登陆师上限)"
                % (oid_req, src_prov)
            ), info
        if dry_run:
            if oid_req > 0:
                cmd_tgt = _build_invasion_add_target_cmd(g, og, oid_req, tgt_prov)
                can_tgt = bool(g.call(p.base + C.CANEXEC_INVASION_ADD_TARGET, (cmd_tgt, 0), absolute=True, force=True) & 0xFF)
                info.update(target_cmd=hex(cmd_tgt), target_can_execute=can_tgt)
                return bool(can_tgt), ("" if can_tgt else "CAddNavalInvasionTargetCommand::CanExecute refused"), info
            info["note"] = "dry_run=True：已通过 0 注入预检及源命令 CanExecute 校验。"
            return True, "", info

        before_ids = {o["id"] for o in (aw_hook("orders", orders)(g, og) or [])}
        info["source_posted"] = _post_with_done_fn(g, cmd_src, C.VT_INVASION_SOURCE, wait, lambda: _order_src_ready(g, og, C.ORDER_TYPE_NAVAL_INVASION, oid_req, before_ids, src_prov))
        oid, optr = _poll_typed_order(g, og, C.ORDER_TYPE_NAVAL_INVASION, oid_req, before_ids, wait)
        info.update(order_id=oid, order_ptr=hex(optr) if optr else None)
        if not oid or not optr:
            return False, "COrderSetInvasionSourceCommand 已入队但未出现 type-3 两栖登陆订单", info
        return _submit_invasion_target(g, og, oid, optr, oid_req, src_prov, tgt_prov, wait, confirm, info)
    finally:
        if own:
            g.detach()
