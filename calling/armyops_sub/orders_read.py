# -*- coding: utf-8 -*-
"""集团军订单读取、子命令遍历、分师指派与执行态切换。"""
from __future__ import annotations

import struct
import time

import cmdwin
import fastmem as _fm

from . import constants as C
from session_state import make_facade_hook as _mk_facade_hook
aw_hook = _mk_facade_hook(("armyops_win", "calling.armyops_win"))
from .groups import (
    _format_no_valid_divisions,
    _heap,
    _mkhandlearray,
    _ptrs,
    divisions_of,
    validate_division_ptrs,
)


def _read_orders_batch(p, optrs, *, include_fallback=False):
    """P3.4：批量读取 COrderInstance 固定块 [0x00..0x2A0)，不可用时回退逐字段读。"""
    optrs = list(optrs or ())
    if not optrs:
        return []
    blk_map = _try_batch_read_order_blocks(p, optrs)
    return [_decode_order_row(p, int(o), blk_map.get(int(o)), include_fallback) for o in optrs]


def _try_batch_read_order_blocks(p, optrs):
    try:
        blks = _fm.read_batch(p, [(int(o), 0x2A0) for o in optrs])
        if blks is not None and len(blks) == len(optrs):
            return {int(o): b for o, b in zip(optrs, blks) if b is not None and len(b) == 0x2A0}
    except (OSError, RuntimeError, TypeError, ValueError):
        return {}
    return {}


def _decode_order_row(p, oi, b, include_fallback):
    if b is not None:
        row = {
            "ptr": hex(oi), "id": int(struct.unpack_from("<i", b, 0x244)[0]),
            "type": int(struct.unpack_from("<i", b, 0x30)[0]),
            "root_front": list(struct.unpack_from("<ii", b, 0x258)),
            "root_section": int(struct.unpack_from("<i", b, 0x260)[0]),
            "from": int(struct.unpack_from("<q", b, 0x268)[0]),
            "to": int(struct.unpack_from("<q", b, 0x270)[0]),
            "assigned_divisions": int(struct.unpack_from("<i", b, 0x21C)[0]),
        }
        if include_fallback:
            row["fallback"] = bool(b[0x298])
        return row
    row = {
        "ptr": hex(oi), "id": p.i32(oi + 0x244), "type": p.i32(oi + 0x30),
        "root_front": list(struct.unpack("<ii", p.read(oi + 0x258, 8))),
        "root_section": p.i32(oi + 0x260), "from": p.i64(oi + 0x268),
        "to": p.i64(oi + 0x270), "assigned_divisions": p.i32(oi + 0x210 + 0xC),
    }
    if include_fallback:
        row["fallback"] = bool(p.u8(oi + 0x298))
    return row


def orders(g, og):
    """读取集团军当前挂载的 COrderInstance 列表。"""
    return _read_orders_batch(g.p, _ptrs(g.p, og, C.OG_ORDERS), include_fallback=False)


def orders_of(g, orders_group):
    """读取集团军 COrderInstance 列表（含 fallback 标志）。"""
    from domains._shared import _arr
    return _read_orders_batch(g.p, _arr(g.p, orders_group, C.OG_ORDERS), include_fallback=True)


def _child_array(p, root, off, count_off, limit=512):
    """按固定偏移读取前线根订单的一组子订单指针数组（单次整块读取）。"""
    n = p.i32(root + count_off)
    if not (0 <= n <= limit):
        return []
    data = p.u64(root + off)
    if not _heap(data):
        return []
    return [c for c in _fm.read_u64_array(p, data, n) if _heap(c) and not (c & 7)]


def _collect_root_children(p, root_ptr, root_id, og_int):
    """从精确子数组 +0x1F8 / +0x2D0 / +0x1E0 收集一条前线根订单的 type-1 进攻子订单。"""
    cands, seen = [], set()
    for src_off, cnt_off, tag_off in ((0x1F8, 0x204, "0x1f8"), (0x2D0, 0x2DC, "0x2d0"), (0x1E0, 0x1EC, "0x1e0")):
        for c in _child_array(p, root_ptr, src_off, cnt_off):
            if c not in seen:
                seen.add(c)
                cands.append((c, tag_off))
    rows = []
    for child, src_tag in cands:
        try:
            if p.u64(child) - p.base != C.VT_ORDER_INSTANCE:
                continue
        except Exception:
            continue
        if p.i32(child + C.OI_TYPE) != C.ORDER_TYPE_OFFENSIVE:
            continue
        try:
            child_og = int(p.u64(child + 0x38) or 0)
        except Exception:
            child_og = 0
        row = {
            "root": root_id, "root_ptr": root_ptr, "ptr": child,
            "id": p.i32(child + C.OI_ID), "type": p.i32(child + C.OI_TYPE),
            "assigned": p.i32(child + C.OI_ASSIGNED + 0xC),
            "executing": p.u8(child + C.OI_EXECUTING), "source_offset": src_tag,
        }
        if src_tag == "0x1e0":
            row["inverted_parent_link"] = True
        if _heap(child_og) and child_og != og_int:
            row["foreign_group"] = True
            row["owner_group"] = hex(child_og)
        rows.append(row)
    return rows


def order_children(g, og):
    """读取集团军每条 type-2 前线根订单下的全部 type-1 进攻子订单。"""
    p, og_int, out = g.p, int(og), []
    for o in aw_hook("orders", orders)(g, og):
        if o["type"] == 2:
            out.extend(_collect_root_children(p, int(o["ptr"], 16), o["id"], og_int))
    return out


def set_order_executing(g, child, on=True):
    """调用引擎原生 COrderInstance::SetExecuting 设置 +0x248 并回读。"""
    p = g.p
    child_addr = int(child, 16) if isinstance(child, str) else int(child)
    g.call(p.base + C.FN_ORDER_SET_EXECUTING, (child_addr, 1 if on else 0, 1), absolute=True, force=True)
    return p.u8(child_addr + C.OI_EXECUTING)


def start_offensives(g, og):
    """开启集团军下全部有师且尚未执行的 type-1 进攻子订单。"""
    out = []
    _set_exec = aw_hook("set_order_executing", set_order_executing)
    for c in aw_hook("order_children", order_children)(g, og):
        if c["type"] != C.ORDER_TYPE_OFFENSIVE or c["assigned"] <= 0 or c["executing"] == 1:
            continue
        out.append((c["id"], _set_exec(g, c["ptr"], True)))
    return out


def _read_og_divs_set(g, og):
    try:
        return {int(d) for d in (aw_hook("divisions_of", divisions_of)(g, og) or ())}
    except Exception:
        return set()


def _match_order_div_ptrs(ord_raw, og_divs):
    matched = set()
    for x in ord_raw:
        if not og_divs or x in og_divs:
            matched.add(x)
        elif (x - C.ORDER_DIV_SUBOBJ_OFF) in og_divs:
            matched.add(x - C.ORDER_DIV_SUBOBJ_OFF)
    return matched


def assigned_breakdown(g, og, order_id):
    """精确区分本集团军指派到该订单的师数与前线共享总师数（兼容 +0xB8 子对象偏移）。"""
    p, og_divs = g.p, _read_og_divs_set(g, og)
    for o in aw_hook("orders", orders)(g, og):
        if o["id"] != order_id:
            continue
        optr = int(o["ptr"], 16)
        total = int(p.i32(optr + 0x210 + 0xC))
        army_n = total
        if 0 < total <= 2000:
            try:
                data = p.u64(optr + 0x210)
                if 0x10000 < data < 0x7F0000000000:
                    ord_raw = struct.unpack("<%dQ" % total, p.read(data, 8 * total))
                    army_n = len(_match_order_div_ptrs(ord_raw, og_divs))
            except Exception:
                if og_divs:
                    army_n = min(total, len(og_divs))
        elif og_divs and total > len(og_divs):
            army_n = len(og_divs)
        return {"army_assigned": int(army_n), "front_total_assigned": int(total), "army_divisions": len(og_divs)}
    return None


def order_assigned_divisions(g, og, order_id):
    """纯只读返回本集团军已挂载到指定 order_id 的 CArmy* 指针集合。"""
    p, og_divs = g.p, _read_og_divs_set(g, og)
    for o in (aw_hook("orders", orders)(g, og) or ()):
        if o.get("id") != order_id:
            continue
        optr = int(o["ptr"], 16) if isinstance(o.get("ptr"), str) else int(o.get("ptr") or 0)
        if not optr:
            return set()
        try:
            total = int(p.i32(optr + 0x210 + 0xC))
            data = p.u64(optr + 0x210) if 0 < total <= 2000 else 0
            if not (0x10000 < data < 0x7F0000000000):
                return set()
            ord_raw = struct.unpack("<%dQ" % total, p.read(data, 8 * total))
        except Exception:
            return set()
        return _match_order_div_ptrs(ord_raw, og_divs)
    return set()


def assigned_of(g, og, order_id):
    """返回本集团军分派至指定订单的师数。"""
    br = aw_hook("assigned_breakdown", assigned_breakdown)(g, og, order_id)
    return None if br is None else br["army_assigned"]


def assign_to_order(g, orders_group, order_id, divisions):
    """通过 COrderAssignCommand 将师指派到订单（order_id=0 表示纯并入集团军）。"""
    p = g.p
    divs, rejected = aw_hook("validate_division_ptrs", validate_division_ptrs)(p, divisions)
    g._last_division_rejected = rejected
    if not divs:
        return False, _format_no_valid_divisions(rejected, "assign_to_order")
    own = g._inj is None
    if own:
        g.attach()
    try:
        handle = p.read(int(orders_group) + C.OG_HANDLE, 8)
        if handle == b"\0" * 8:
            return False, "orders group has an empty handle"
        arr = _mkhandlearray(g, divs)
        cmd = cmdwin.build_by_vt(g, C.VT_ORDER_ASSIGN, C.SIZE_ORDER_ASSIGN, [
            (0x28, "<Q", p.u64(arr)), (0x30, "<i", p.i32(arr + 0x08)),
            (0x34, "<i", p.i32(arr + 0x0C)), (0x38, "<Q", p.u64(arr + 0x10)),
            (0x40, "<8s", handle), (0x48, "<i", int(order_id)),
        ])
        if not cmdwin.can_exec(g, cmd, C.CANEXEC_ORDER_ASSIGN):
            return False, "COrderAssignCommand::CanExecute refused"
        r = cmdwin.post_drained(g, cmd)
        return (True, "") if r.get("posted") else (False, "Post rejected")
    finally:
        if own:
            g.detach()


def _resolve_target_order_id(g, og, order_id):
    if order_id is not None:
        return int(order_id)
    try:
        roots = [o for o in aw_hook("orders", orders)(g, og) if o.get("type") == 2]
        return int(roots[0]["id"]) if roots else 0
    except Exception:
        return 0


def add_divisions_to_army(g, orders_group, divisions, order_id=None):
    """将指定师原生并入已有集团军（并自动挂上其首个前线订单），逐师回读验证。"""
    p = g.p
    og = int(orders_group, 16) if isinstance(orders_group, str) else int(orders_group or 0)
    if not og:
        return {"ok": False, "error": "invalid orders_group pointer"}
    try:
        if p.u8(og + C.OG_IS_GROUP):
            return {"ok": False, "error": "target orders_group is an army group (field marshal), not an army"}
    except Exception as e:
        return {"ok": False, "error": "cannot read target orders_group: %s" % e}

    valid, rejected = aw_hook("validate_division_ptrs", validate_division_ptrs)(p, divisions)
    if not valid:
        return {"ok": False, "error": _format_no_valid_divisions(rejected, "add_divisions_to_army"), "rejected": rejected[:10]}

    already = [d for d in valid if p.u64(d + C.CARMY_OG) == og]
    todo = [d for d in valid if p.u64(d + C.CARMY_OG) != og]
    before_n = len(aw_hook("divisions_of", divisions_of)(g, og))
    if not todo:
        return {
            "ok": True, "orders_group": hex(og), "requested": len(valid), "added": 0,
            "already_in_army": len(already), "divisions_before": before_n, "divisions_after": before_n,
            "order_id": order_id, "positions_moved": False,
            "position_note": (
                "division ownership unchanged and map positions were NOT moved; "
                "pass move_to_province (or call hoi4_move_divisions with spread=true) to relocate"
            ),
            "transferred_divisions": [hex(d) for d in already],
        }

    eff_oid = _resolve_target_order_id(g, og, order_id)
    ok, err = aw_hook("assign_to_order", assign_to_order)(g, og, eff_oid, todo)
    deadline = time.time() + 2.0
    while True:
        landed = [d for d in todo if p.u64(d + C.CARMY_OG) == og]
        still_out = [d for d in todo if p.u64(d + C.CARMY_OG) != og]
        if len(landed) == len(todo) or not ok or time.time() >= deadline:
            break
        time.sleep(0.1)
    after_n = len(aw_hook("divisions_of", divisions_of)(g, og))
    pos_note = (
        "attached to target army's front order %d (engine will walk them to that front line when unpaused); "
        "map positions were NOT moved immediately by this call" % eff_oid
        if eff_oid else
        "only army ownership changed (order_id=0); divisions stay in their current provinces and still draw "
        "local supply -- pass move_to_province (or call hoi4_move_divisions with spread=true) to relocate them"
    )
    return {
        "ok": bool(ok and len(landed) > 0),
        "error": err if not ok else ("" if not still_out else "%d of %d division(s) did not attach" % (len(still_out), len(todo))),
        "orders_group": hex(og), "order_id": eff_oid, "requested": len(valid),
        "added": len(landed), "already_in_army": len(already), "failed": len(still_out),
        "divisions_before": before_n, "divisions_after": after_n,
        "positions_moved": False, "position_note": pos_note,
        "transferred_divisions": [hex(d) for d in landed],
    }


def execute_plan(g, og, order_id=0, flag=0):
    """通过 COrderExecuteCommand 切换单条订单或整军计划的执行状态。"""
    p = g.p
    own = g._inj is None
    if own:
        g.attach()
    try:
        cmd = cmdwin.alloc(g, C.OE_SIZE)
        p.write(cmd, b"\0" * C.OE_SIZE)
        g.call(p.base + C.OE_CTOR, (cmd, og, int(order_id), int(flag), 0), absolute=True, force=True)
        if p.u64(cmd) != p.base + C.OE_VT:
            return False, "ctor wrote no vtable", 0
        cmdwin.attach_fake_vtable(g, cmd, C.OE_VT)
        pr = cmdwin.post_drained(g, cmd, seconds=2.0)
        if not (pr.get("posted") if isinstance(pr, dict) else pr):
            return False, "Post rejected", cmd
        return True, "", cmd
    finally:
        if own:
            g.detach()


def _resolve_plan_scope(og_int, oid, roots_before, kids_before):
    kid_by_id = {int(k["id"]): k for k in kids_before}
    root_by_id = {int(r["id"]): r for r in roots_before}
    if oid == 0:
        return "army", [k["ptr"] for k in kids_before], None
    if oid in kid_by_id:
        return "child", [kid_by_id[oid]["ptr"]], None
    if oid in root_by_id:
        ptrs = [int(root_by_id[oid]["ptr"], 16)] + [k["ptr"] for k in kids_before if int(k.get("root") or 0) == oid]
        return "root", ptrs, None
    return None, [], {
        "ok": False, "error": "order %d not found on orders_group %s" % (oid, hex(og_int)),
        "order_id": oid, "orders_group": hex(og_int),
        "known_roots": sorted(root_by_id), "known_children": sorted(kid_by_id),
    }


def _plan_exec_matches(scope, oid, want, ok, kids_now):
    by_id = {int(k["id"]): k for k in kids_now}
    if scope == "child":
        row = by_id.get(oid)
        return bool(row is not None and int(row.get("executing") or 0) == want)
    if scope == "root":
        mine = [k for k in kids_now if int(k.get("root") or 0) == oid]
        return all(int(k.get("executing") or 0) == want for k in mine) if mine else bool(ok)
    if not kids_now:
        return bool(ok)
    if want == 0:
        return all(int(k.get("executing") or 0) == 0 for k in kids_now)
    return any(int(k.get("executing") or 0) == 1 for k in kids_now)


def _direct_sync_executing(g, target_ptrs, want):
    synced = False
    own = g._inj is None
    if own:
        g.attach()
    try:
        _set_exec = aw_hook("set_order_executing", set_order_executing)
        for ptr in target_ptrs:
            try:
                _set_exec(g, int(ptr), bool(want))
                synced = True
            except Exception as _e:
                import diag as _diag
                _diag.warn("armyops_win.direct_sync_executing", _e, detail="ptr=%#x" % int(ptr))
    finally:
        if own:
            g.detach()
    return synced


def set_plan_executing(g, og, order_id=0, executing=True):
    """精准开启或关闭单条进攻线、单条前线子树或整军全部进攻线，并强制回读核验。"""
    og_int = int(og, 16) if isinstance(og, str) else int(og or 0)
    if not og_int:
        return {"ok": False, "error": "invalid orders_group pointer"}
    oid, want = int(order_id or 0), (1 if executing else 0)
    _orders = aw_hook("orders", orders)
    _kids = aw_hook("order_children", order_children)

    roots_before = _orders(g, og_int) or []
    kids_before = [k for k in (_kids(g, og_int) or []) if not k.get("foreign_group")]
    scope, target_ptrs, err_dict = _resolve_plan_scope(og_int, oid, roots_before, kids_before)
    if err_dict is not None:
        return err_dict

    cmd_oid = oid
    if cmd_oid == 0 and want == 1:
        type2 = [r for r in roots_before if r.get("type") == 2]
        if type2:
            cmd_oid = int(type2[-1]["id"])
    ok, err, _cmd = aw_hook("execute_plan", execute_plan)(g, og_int, cmd_oid, want)

    roots_after = _orders(g, og_int) or []
    kids_after = [k for k in (_kids(g, og_int) or []) if not k.get("foreign_group")]
    direct_sync = False
    if ok and not _plan_exec_matches(scope, oid, want, ok, kids_after) and target_ptrs:
        direct_sync = _direct_sync_executing(g, target_ptrs, want)
        roots_after = _orders(g, og_int) or []
        kids_after = [k for k in (_kids(g, og_int) or []) if not k.get("foreign_group")]

    verified = _plan_exec_matches(scope, oid, want, ok, kids_after)
    assigned_val = None
    if scope == "child":
        cur_k = next((k for k in kids_after if int(k["id"]) == oid), None)
        assigned_val = cur_k.get("assigned") if cur_k else None
    elif cmd_oid:
        assigned_val = aw_hook("assigned_of", assigned_of)(g, og_int, cmd_oid)

    out = {
        "ok": bool(ok and verified),
        "error": err if not ok else ("" if verified else "executing byte did not reach target=%d" % want),
        "orders_group": hex(og_int), "order_id": cmd_oid if scope == "army" and want == 1 else oid,
        "scope": scope, "executing": bool(want), "flag": want, "assigned": assigned_val,
        "root_count_before": len(roots_before), "root_count_after": len(roots_after),
        "root_intact": len(roots_after) >= len(roots_before),
        "children_after": [(k["id"], k["assigned"], k["executing"]) for k in kids_after],
        "children_executing": [k["id"] for k in kids_after if k.get("executing") == 1],
    }
    if direct_sync:
        out["direct_sync"] = True
    return out
