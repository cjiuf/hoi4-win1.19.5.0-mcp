# -*- coding: utf-8 -*-
"""安全删单（COrderDeleteCommand）与旧版倒挂孤儿子命令解绑（0x10B5D50）。"""
from __future__ import annotations

import time

import cmdwin

from . import constants as C
from session_state import make_facade_hook as _mk_facade_hook
aw_hook = _mk_facade_hook(("armyops_win", "calling.armyops_win"))
from .orders_read import _child_array, order_children, orders, set_order_executing


def _post_delete_order_cmd(g, og, order_id):
    """构造并安全提交一条 COrderDeleteCommand（alloc + CanExecute + fake_vtable + post_drained）。"""
    p, oid = g.p, int(order_id)
    own = g._inj is None
    if own:
        g.attach()
    try:
        cmd = cmdwin.alloc(g, C.SIZE_ORDER_DELETE)
        p.write(cmd, b"\0" * C.SIZE_ORDER_DELETE)
        g.call(p.base + C.FN_ORDER_DELETE_CTOR, (cmd, int(og), oid), absolute=True, force=True)
        vt = p.u64(cmd)
        if vt != p.base + C.VT_ORDER_DELETE:
            return False, "COrderDeleteCommand ctor wrote vptr %#x, expected %#x" % (vt, p.base + C.VT_ORDER_DELETE)
        got_oid = p.i32(cmd + 0x30)
        if got_oid != oid:
            return False, "COrderDeleteCommand order_id mismatch (+0x30=%d, want %d)" % (got_oid, oid)
        if not (g.call(p.base + C.CANEXEC_ORDER_DELETE, (cmd, 0), absolute=True, force=True) & 0xFF):
            return False, "COrderDeleteCommand::CanExecute refused (no such order %d)" % oid
        cmdwin.attach_fake_vtable(g, cmd, C.VT_ORDER_DELETE)
        pr = cmdwin.post_drained(g, cmd, seconds=2.0)
        return (True, "") if (pr.get("posted") if isinstance(pr, dict) else pr) else (False, "Post rejected COrderDeleteCommand")
    finally:
        if own:
            g.detach()


def _verify_inverted_orphan(p, cptr, rptr):
    """核验 child 是否满足 +0x1E0 倒挂 0 师 type-1 孤儿全部不变量。"""
    if p.u64(cptr) - p.base != C.VT_ORDER_INSTANCE:
        return "child vptr mismatch"
    if p.i32(cptr + C.OI_TYPE) != C.ORDER_TYPE_OFFENSIVE:
        return "child is not type-1 offensive order"
    if p.i32(cptr + C.OI_ASSIGNED + 0xC) != 0:
        return "refusing to detach non-empty inverted child (assigned > 0)"
    in_real = (
        cptr in _child_array(p, rptr, 0x1F8, 0x204)
        or cptr in _child_array(p, rptr, 0x2D0, 0x2DC)
    )
    if in_real or (cptr not in _child_array(p, rptr, 0x1E0, 0x1EC)):
        return "child is not an inverted +0x1E0 orphan"
    return ""


def _detach_inverted_orphan_child(g, og, child_row):
    """通过引擎原生 COrderInstance::DetachAll (0x10B5D50) 安全解绑倒挂孤儿子命令。"""
    p = g.p
    cptr = int(child_row.get("ptr") or 0)
    rptr = int(child_row.get("root_ptr") or 0)
    if not cptr or not rptr:
        return False, "missing child/root pointer for inverted orphan detach"
    try:
        err = _verify_inverted_orphan(p, cptr, rptr)
        if err:
            return False, err
    except Exception as e:
        return False, "failed to verify inverted orphan: %s" % e

    own = g._inj is None
    if own:
        g.attach()
    try:
        try:
            p.write(cptr + C.OI_EXECUTING, b"\x00")
        except Exception as _e:
            import diag as _diag
            _diag.warn("armyops_win.detach_orphan.clear_exec", _e, detail="cptr=%#x" % int(cptr))
        g.call(p.base + C.FN_ORDER_DETACH_ALL, (cptr,), absolute=True, force=True)
    finally:
        if own:
            g.detach()
    try:
        if cptr in _child_array(p, rptr, 0x1E0, 0x1EC):
            return False, "0x10B5D50 returned but child still linked in root+0x1E0"
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('armyops_sub.lifecycle._detach_inverted_orphan_child', _diag_e)
    return True, ""


def _to_ptr_int(v):
    return int(v, 16) if isinstance(v, str) else int(v)


def _stop_executing_safe(g, ptr_val, diag_tag):
    if not ptr_val:
        return
    try:
        aw_hook("set_order_executing", set_order_executing)(g, _to_ptr_int(ptr_val), False)
    except Exception as _e:
        import diag as _diag
        _diag.warn(diag_tag, _e, detail="ptr=%r" % ptr_val)


def _delete_owned_children(g, og, oid, owned_kids):
    """逐个停止并删除本军自有子命令，并轮询确认清空。"""
    deleted, detached, errs = [], [], []
    _kids_fn = aw_hook("order_children", order_children)
    _post_del = aw_hook("_post_delete_order_cmd", _post_delete_order_cmd)
    _detach = aw_hook("_detach_inverted_orphan_child", _detach_inverted_orphan_child)

    for k in owned_kids:
        kid_id = int(k["id"])
        try:
            present = any(int(x["id"]) == kid_id and not x.get("foreign_group") for x in (_kids_fn(g, og) or []))
        except Exception:
            present = True
        if not present:
            deleted.append(kid_id)
            continue
        if k.get("inverted_parent_link"):
            ok_d, err_d = _detach(g, og, k)
            if ok_d:
                deleted.append(kid_id)
                detached.append(kid_id)
            else:
                errs.append({
                    "order_id": kid_id, "source_offset": k.get("source_offset"),
                    "inverted_parent_link": True, "assigned": k.get("assigned"), "error": err_d,
                })
            continue
        ok_k, err_k = _post_del(g, og, kid_id)
        if ok_k:
            deleted.append(kid_id)
            continue
        err_d = ""
        if "no such order" in str(err_k or "").lower():
            ok_d, err_d = _detach(g, og, k)
            if ok_d:
                deleted.append(kid_id)
                detached.append(kid_id)
                continue
        ce = {"order_id": kid_id, "source_offset": k.get("source_offset"), "assigned": k.get("assigned"), "error": err_k}
        if err_d:
            ce["detach_error"] = err_d
        errs.append(ce)

    left = _wait_children_gone(g, og, oid, _kids_fn)
    return deleted, detached, errs, left


def _wait_children_gone(g, og, oid, kids_fn):
    deadline = time.time() + 2.0
    left = []
    while True:
        try:
            left = [int(x["id"]) for x in (kids_fn(g, og) or []) if int(x.get("root") or 0) == oid and not x.get("foreign_group")]
        except Exception:
            left = []
        if not left or time.time() >= deadline:
            return left
        time.sleep(0.1)


def _wait_order_gone(g, og, oid):
    deadline = time.time() + 2.0
    _orders = aw_hook("orders", orders)
    _kids = aw_hook("order_children", order_children)
    rem_orders, rem_kids = [], []
    while True:
        try:
            rem_orders = _orders(g, og) or []
            rem_kids = _kids(g, og) or []
        except Exception:
            rem_orders, rem_kids = [], []
        if not any(int(x.get("id") or -1) == oid for x in rem_orders) and not any(int(x.get("id") or -1) == oid for x in rem_kids):
            return True, rem_orders, rem_kids
        if time.time() >= deadline:
            return False, rem_orders, rem_kids
        time.sleep(0.1)


def delete_order(g, orders_group, order_id, allow_child=False):
    """安全删除集团军的一条战斗计划订单（先停后删子命令，杜绝孤儿与崩堆）。"""
    og = int(orders_group, 16) if isinstance(orders_group, str) else int(orders_group or 0)
    oid = int(order_id)
    if not og:
        return {"ok": False, "error": "invalid orders_group pointer", "order_id": oid}

    _orders = aw_hook("orders", orders)
    _kids = aw_hook("order_children", order_children)
    try:
        cur_orders = _orders(g, og) or []
    except Exception:
        cur_orders = []
    try:
        cur_kids = _kids(g, og) or []
    except Exception:
        cur_kids = []

    kid_by_id = {int(k["id"]): k for k in cur_kids if k.get("id") is not None}
    if oid in kid_by_id and not allow_child:
        return {
            "ok": False, "order_id": oid, "blocked_by": "child_delete_unsafe",
            "error": (
                "deleting a type-1 child on the PE build wipes the parent order's "
                "ENTIRE child array (measured 2026-11-19: 3 arrows -> 0). Delete "
                "the parent front order instead (which safely cleans its children "
                "first), or call hoi4_reset_battleplans."
            ),
        }

    if oid in kid_by_id and allow_child:
        k_self = kid_by_id[oid]
        _stop_executing_safe(g, k_self.get("ptr"), "armyops_win.delete_order.stop_self_child")
        if k_self.get("inverted_parent_link"):
            ok_d, err_d = aw_hook("_detach_inverted_orphan_child", _detach_inverted_orphan_child)(g, og, k_self)
            return {
                "ok": bool(ok_d), "error": err_d, "order_id": oid, "orders_group": hex(og),
                "detached_inverted_orphan": bool(ok_d), "deleted_children": [oid] if ok_d else [],
                "remaining_orders": len(_orders(g, og) or []), "remaining_children": len(_kids(g, og) or []),
            }

    owned_kids = [k for k in cur_kids if int(k.get("root") or 0) == oid and not k.get("foreign_group")]
    for k in owned_kids:
        _stop_executing_safe(g, k.get("ptr"), "armyops_win.delete_order.stop_child")
    for o in cur_orders:
        if int(o.get("id") or -1) == oid:
            _stop_executing_safe(g, o.get("ptr"), "armyops_win.delete_order.stop_root")

    deleted_children, detached_orphans, child_errors, left_owned = (
        _delete_owned_children(g, og, oid, owned_kids) if owned_kids else ([], [], [], [])
    )
    if left_owned:
        return {
            "ok": False, "order_id": oid, "blocked_by": "child_delete_failed",
            "deleted_children": deleted_children, "detached_orphans": detached_orphans,
            "remaining_owned_children": left_owned, "child_errors": child_errors,
            "error": (
                "refusing to delete parent order %d: child order(s) %s could not "
                "be removed first (would leave orphan type-1 children and risk crash)" % (oid, left_owned)
            ),
        }

    ok_p, err_p = aw_hook("_post_delete_order_cmd", _post_delete_order_cmd)(g, og, oid)
    if not ok_p:
        return {
            "ok": False, "order_id": oid, "error": err_p,
            "deleted_children": deleted_children, "detached_orphans": detached_orphans,
        }

    gone, rem_orders, rem_kids = _wait_order_gone(g, og, oid)
    res = {
        "ok": bool(gone), "error": "" if gone else ("COrderDeleteCommand posted but order %d still present" % oid),
        "order_id": oid, "orders_group": hex(og), "deleted_children": deleted_children,
        "remaining_orders": len(rem_orders), "remaining_children": len(rem_kids),
    }
    if detached_orphans:
        res["detached_orphans"] = detached_orphans
    return res
