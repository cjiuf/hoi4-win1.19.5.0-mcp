# -*- coding: utf-8 -*-
"""集团军指针、师指针与伞兵师资格的 0 注入底层校验器（无其他子模块依赖）。"""
from __future__ import annotations

import struct

from . import constants as C
from session_state import make_facade_hook as _mk_facade_hook
aw_hook = _mk_facade_hook(("armyops_win", "calling.armyops_win"))
def _check_division_vptr(p, d, base):
    """核验 CArmy 主虚表（同时识别误传 +0xB8 子对象指针）。"""
    try:
        vp = int(p.u64(d) or 0)
    except Exception as e:
        return {"ptr": hex(d), "stale_pointer": True, "reason": "unreadable memory (stale pointer): %s" % e}
    if not (base < vp < base + 0x20000000):
        return None
    rva = vp - base
    if rva == C.CARMY_VT:
        return None
    hint, is_subobj = "", False
    try:
        if int(p.u64(d - C.ORDER_DIV_SUBOBJ_OFF) or 0) == base + C.CARMY_VT:
            hint, is_subobj = " (looks like CArmy+0xB8 subobject pointer)", True
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('armyops_sub.validators._check_division_vptr', _diag_e)
    return {
        "ptr": hex(d), "vptr_rva": hex(rva), "stale_pointer": not is_subobj,
        "reason": "vptr 0x%X != CArmy 0x%X%s" % (rva, C.CARMY_VT, hint),
    }


def _check_one_division_ptr(p, raw, base):
    """校验单个 CArmy* 指针，成功返回 (ptr_int, None)，失败返回 (None, reject_dict)。"""
    try:
        d = int(raw, 16) if isinstance(raw, str) else int(raw)
    except Exception:
        return None, {"ptr": str(raw), "reason": "invalid pointer format", "stale_pointer": False}
    if not d:
        return None, {"ptr": "0x0", "reason": "null pointer", "stale_pointer": False}
    if base > 0:
        err = _check_division_vptr(p, d, base)
        if err is not None:
            return None, err
    try:
        htype, hid = struct.unpack("<II", p.read(d + C.CARMY_HANDLE, 8))
    except Exception as e:
        return None, {"ptr": hex(d), "stale_pointer": True, "reason": "cannot read CArmy handle (+0x18, stale pointer): %s" % e}
    if htype <= 0 or hid <= 0:
        return None, {
            "ptr": hex(d), "handle": {"type": int(htype), "id": int(hid)},
            "stale_pointer": True, "reason": "empty CArmy handle {type=%d, id=%d}" % (htype, hid),
        }
    return d, None


def validate_division_ptrs(p, divs):
    """校验并返回合法 CArmy* 指针列表与被拒详情 (valid, rejected)。"""
    out, rejected, seen = [], [], set()
    base = int(getattr(p, "base", 0) or 0)
    for raw in (divs or ()):
        d, err = _check_one_division_ptr(p, raw, base)
        if err is not None:
            rejected.append(err)
        elif d not in seen:
            seen.add(d)
            out.append(d)
    return out, rejected


def _format_no_valid_divisions(rejected, context=""):
    """统一拼接无可用师的诊断错误信息。"""
    prefix = "no usable divisions" + ((" for %s" % context) if context else "")
    if not rejected:
        return prefix + " (empty input)"
    first = rejected[0]
    msg = "%s (%d rejected; first %s: %s)" % (prefix, len(rejected), first.get("ptr"), first.get("reason"))
    if any(r.get("stale_pointer") for r in rejected):
        msg += (
            " -- pointer(s) look stale/unreadable (e.g. after game restart, save reload, "
            "or peace conference); re-query hoi4_inspect(topic='armies') for fresh pointers"
        )
    return msg


def _valid_division_ptrs(p, divs):
    """兼容包装：仅返回合法 CArmy* 指针列表。"""
    valid, _ = aw_hook("validate_division_ptrs", validate_division_ptrs)(p, divs)
    return valid


def _check_og_vptr(p, og_i, base):
    try:
        vp = int(p.u64(og_i) or 0)
    except Exception as e:
        return False, (
            "orders_group %s is unreadable (%s); pointer is stale (likely after game restart, "
            "save reload, or peace conference). Re-query hoi4_inspect(topic='armies') for fresh pointers."
            % (hex(og_i), e)
        ), {"ptr": hex(og_i), "stale_pointer": True, "reason": "unreadable memory: %s" % e}
    if base < vp < base + 0x20000000:
        rva = vp - base
        if rva not in (C.OG_VT, C.OG_VT_SECONDARY):
            return False, (
                "orders_group %s vptr 0x%X != COrdersGroup (0x%X); pointer is stale "
                "(likely after game restart, save reload, or peace conference). "
                "Re-query hoi4_inspect(topic='armies') for fresh pointers." % (hex(og_i), rva, C.OG_VT)
            ), {"ptr": hex(og_i), "vptr_rva": hex(rva), "stale_pointer": True}
    return None


def validate_orders_group_ptr(p, og):
    """0 注入校验 COrdersGroup* 指针有效性，区分过期/跨重启指针与正常集团军。"""
    try:
        og_i = int(og, 16) if isinstance(og, str) else int(og)
    except Exception:
        return False, "invalid orders_group pointer format: %r" % (og,), {"stale_pointer": False}
    if og_i <= 0:
        return False, "null orders_group pointer", {"stale_pointer": False}
    base = int(getattr(p, "base", 0) or 0)
    if base > 0:
        err = _check_og_vptr(p, og_i, base)
        if err is not None:
            return err
    try:
        htype, hid = struct.unpack("<II", p.read(og_i + C.OG_HANDLE, 8))
    except Exception as e:
        return False, (
            "orders_group %s handle (+0x08) unreadable (%s); pointer is stale. "
            "Re-query hoi4_inspect(topic='armies') for fresh pointers." % (hex(og_i), e)
        ), {"ptr": hex(og_i), "stale_pointer": True}
    if htype <= 0 or hid <= 0 or htype != C.HANDLE_ORDER_GROUP:
        return False, (
            "orders_group %s has invalid handle {type=%d, id=%d} (expected type=%d); pointer is stale or destroyed. "
            "Re-query hoi4_inspect(topic='armies') for fresh pointers."
            % (hex(og_i), htype, hid, C.HANDLE_ORDER_GROUP)
        ), {"ptr": hex(og_i), "handle": {"type": int(htype), "id": int(hid)}, "stale_pointer": True}
    return True, "", {"ptr": hex(og_i), "handle": [int(htype), int(hid)], "stale_pointer": False}


def can_division_paradrop(p, div_ptr):
    """纯只读 0 注入判定单个 CArmy* 师是否为伞兵师（CArmy+0x138 -> CSubUnitDefinition+0x5B5）。"""
    try:
        d = int(div_ptr, 16) if isinstance(div_ptr, str) else int(div_ptr)
        if d <= 0:
            return False
        sub_def = int(p.u64(d + C.CARMY_TEMPLATE) or 0)
        if not (0x10000 < sub_def < 0x7F0000000000):
            return None
        v = int(p.u8(sub_def + C.DT_CAN_PARADROP))
        if v == 1:
            return True
        if v == 0:
            return False
        return None
    except Exception:
        return None
