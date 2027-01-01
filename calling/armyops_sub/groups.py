# -*- coding: utf-8 -*-
"""战区、集团军、集团军群、师指针校验与领土省份只读查询。"""
from __future__ import annotations

import struct
import sys

import cmdwin
import fastmem as _fm
import offsets_win as _OW

from . import constants as C
from session_state import make_facade_hook as _mk_facade_hook
aw_hook = _mk_facade_hook(("armyops_win", "calling.armyops_win"))
from .validators import (
    _format_no_valid_divisions,
    _valid_division_ptrs,
    can_division_paradrop,
    validate_division_ptrs,
    validate_orders_group_ptr,
)

__all__ = [
    "can_division_paradrop", "validate_division_ptrs", "validate_orders_group_ptr", "theatre",
    "theatres", "create_army", "armies", "army_info", "create_army_group", "country_divisions",
    "divisions_of", "owned_provinces", "paratrooper_divisions", "orders_groups", "og_info",
    "leader_skills", "group_divisions",
]

# 私有重导出（不列入 __all__；保留 `from x import _name` 兼容，同时让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _valid_division_ptrs,
)


def _heap(x):
    return 0x10000000000 < x < 0x7F0000000000


def _ptrs(p, obj, off, limit=4096):
    """读取 CPdxArray<T*> 指针列表（头部非法返回空表，整块单次读取）。"""
    data = p.u64(obj + off)
    cap = p.i32(obj + off + 8)
    size = p.i32(obj + off + 12)
    if not data or not (0 <= size <= cap < limit):
        return []
    return _fm.read_u64_array(p, data, size)


def _prov_ids(p, obj, off):
    ptrs = _ptrs(p, obj, off)
    if not ptrs:
        return []
    out = []
    for blk in _fm.read_batch_or_py(p, [(pv + 0xA4, 4) for pv in ptrs]):
        if blk and len(blk) >= 4:
            out.append(struct.unpack("<i", blk[:4])[0])
    return out


def _mkhandlearray(g, divisions):
    """将 CArmy* 列表打包为 CPdxArray<handle>（读取每个师 +0x18 处的 8 字节句柄）。"""
    p = g.p
    n = len(divisions)
    data = cmdwin.alloc(g, 8 * n)
    p.write(data, b"".join(p.read(int(d) + C.CARMY_HANDLE, 8) for d in divisions))
    hdr = cmdwin.alloc(g, 0x18)
    p.write(hdr, struct.pack("<QiiQ", data, n, n, p.base + C.G_DEFAULT_ALLOC))
    return hdr


def _mkptrarray(g, objs):
    """构造 CPdxArray<T*> 原始指针数组头。"""
    p = g.p
    n = len(objs)
    data = cmdwin.alloc(g, 8 * n)
    p.write(data, b"".join(struct.pack("<Q", int(o)) for o in objs))
    hdr = cmdwin.alloc(g, 0x18)
    p.write(hdr, struct.pack("<QiiQ", data, n, n, p.base + C.G_DEFAULT_ALLOC))
    return hdr


def _mkintarray(g, values):
    """构造 CPdxArray<u32> 整型数组头（含默认分配器指针）。"""
    p = g.p
    vals = [int(v) for v in values]
    n = len(vals)
    data = cmdwin.alloc(g, 4 * max(n, 1))
    p.write(data, b"".join(struct.pack("<i", v) for v in vals))
    hdr = cmdwin.alloc(g, 0x18)
    p.write(hdr, struct.pack("<QiiQ", data if n else 0, n, n, p.base + C.G_DEFAULT_ALLOC))
    return hdr


def _tagbuf(g, handle_bytes):
    buf = cmdwin.alloc(g, 8)
    g.p.write(buf, handle_bytes)
    return buf


def theatre(g, country=None):
    """返回国家首个 CTheatre* 指针。"""
    p = g.p
    co = country if country is not None else g.player()
    if not isinstance(co, int):
        co = co.ptr
    arr = p.u64(co + C.CO_THEATRES)
    if not arr or p.i32(co + C.CO_THEATRES + 0xC) < 1:
        return 0
    return p.u64(arr)


def theatres(g, country=None):
    """返回国家全部 CTheatre* 指针列表。"""
    p = g.p
    co = country if country is not None else g.player()
    if not isinstance(co, int):
        co = co.ptr
    return _ptrs(p, co, C.CO_THEATRES)


def create_army(g, divisions, parent=None):
    """将指定师集合编组为新集团军，返回 (ok, err)。"""
    p = g.p
    divs, rejected = aw_hook("validate_division_ptrs", validate_division_ptrs)(p, divisions)
    g._last_division_rejected = rejected
    if not divs:
        return False, _format_no_valid_divisions(rejected, "create_army")
    own = g._inj is None
    if own:
        g.attach()
    try:
        th = aw_hook("theatre", theatre)(g)
        if not th:
            return False, "this country has no theatre"
        arr = _mkhandlearray(g, divs)
        thh = _tagbuf(g, p.read(th + C.OG_HANDLE, 8))
        out = _tagbuf(g, b"\0" * 8)
        og = g.call(p.base + C.FN_CREATE_ARMY, (out, thh, arr, 0), absolute=True, force=True)
        if not og:
            return False, "the game returned no army object"
        bad = [d for d in divs if p.u64(d + C.CARMY_OG) != og]
        if bad:
            return False, (
                "%d of %d divisions were not attached (first %#x -> %#x)"
                % (len(bad), len(divs), bad[0], p.u64(bad[0] + C.CARMY_OG))
            )
        g._last_army = og
        return True, ""
    finally:
        if own:
            g.detach()


def _batch_u64_field(p, ptrs, off):
    """对指针列表批量读取同一偏移的 uint64 字段（自动兼容无 read 的测试替身）。"""
    blks = _fm.read_batch_or_py(p, [(int(x) + off, 8) for x in ptrs])
    out = []
    for x, blk in zip(ptrs, blks):
        if blk and len(blk) >= 8:
            out.append(struct.unpack("<Q", blk[:8])[0])
        else:
            out.append(int(p.u64(int(x) + off)))
    return out


def armies(g, country=None):
    """从国家师列表遍历返回全部可达 COrdersGroup*（含集团军与上级集团军群）。"""
    from domains._shared import _arr
    p = g.p
    co = country if country is not None else g.player()
    if not isinstance(co, int):
        co = co.ptr
    divs = _arr(p, co, 0x290)
    seen, out = set(), []
    for og in _batch_u64_field(p, divs, C.CARMY_OG):
        if og and og not in seen:
            seen.add(og)
            out.append(og)
            parent = p.u64(og + C.OG_PARENT)
            while parent and parent not in seen:
                seen.add(parent)
                out.append(parent)
                parent = p.u64(parent + C.OG_PARENT)
    return out


def _children_of(g, og):
    """返回 OG_PARENT == og 的下属集团军列表。"""
    p = g.p
    cands = [x for x in aw_hook("armies", armies)(g) if x != og]
    if not cands:
        return []
    parents = _batch_u64_field(p, cands, C.OG_PARENT)
    return [x for x, par in zip(cands, parents) if par == og]


def army_info(g, og):
    """读取单个 COrdersGroup 摘要字典。"""
    p = g.p
    parent = p.u64(og + C.OG_PARENT)
    is_group = bool(p.u8(og + C.OG_IS_GROUP))
    kids = _children_of(g, og) if is_group else []
    divs = sum(p.i32(k + C.OG_DIVISIONS + 0xC) for k in kids) if is_group else p.i32(og + C.OG_DIVISIONS + 0xC)
    th = p.u64(og + C.OG_THEATRE)
    return {
        "ptr": hex(og), "handle": list(struct.unpack("<ii", p.read(og + C.OG_HANDLE, 8))),
        "is_army_group": is_group, "theatre": hex(th) if th else None,
        "divisions": divs, "orders": p.i32(og + C.OG_ORDERS + 0xC),
        "parent": hex(parent) if parent else None,
        "members": len(kids) if is_group else None,
        "member_ptrs": [hex(k) for k in kids] if is_group else None,
    }


def _validate_army_group_inputs(p, g, army_list, theatre_ptr):
    if not army_list:
        return 0, "no armies to group"
    if sys.platform != "win32":
        return 0, "create_army_group/PE called on a non-Windows build"
    th = int(theatre_ptr) if theatre_ptr else aw_hook("theatre", theatre)(g)
    if not th:
        return 0, "this country has no theatre"
    for og in army_list:
        if p.u8(og + C.OG_IS_GROUP):
            return 0, "%#x is already an army group" % og
        if p.u64(og + C.OG_PARENT):
            return 0, "%#x is already inside an army group" % og
    return th, ""


def create_army_group(g, armies, theatre_ptr=None):
    """将多个集团军（COrdersGroup*）合并为一个元帅集团军群，返回 (ok, err, info)。"""
    army_list = [int(a) for a in (armies or [])]
    if not army_list:
        return False, "no armies to group", {}
    if sys.platform != "win32":
        return False, "create_army_group/PE called on a non-Windows build", {}
    p = g.p
    th, err = _validate_army_group_inputs(p, g, army_list, theatre_ptr)
    if err:
        return False, err, {}
    own = g._inj is None
    if own:
        g.attach()
    cmd = 0
    try:
        arr = _mkptrarray(g, army_list)
        cmd = cmdwin.alloc(g, C.ARMY_GROUP_SIZE)
        p.write(cmd, b"\0" * C.ARMY_GROUP_SIZE)
        g.call(p.base + C.FN_ARMY_GROUP_CTOR, (cmd, arr, th), absolute=True, force=True)
        vt = p.u64(cmd)
    finally:
        if own:
            g.detach()
    if vt != p.base + C.ARMY_GROUP_VT:
        return False, (
            "ctor did not produce a CArmyGroupCommand (vptr %#x, want %#x)" % (vt, p.base + C.ARMY_GROUP_VT)
        ), {"cmd": hex(cmd) if cmd else None}
    cmdwin.attach_fake_vtable(g, cmd, C.ARMY_GROUP_VT)
    posted = cmdwin.post_drained(g, cmd, seconds=2.5)
    info = {"cmd": hex(cmd), "posted": posted, "ctor": hex(C.FN_ARMY_GROUP_CTOR), "vt_ok": True}
    parents = {hex(og): p.u64(og + C.OG_PARENT) for og in army_list}
    info["parent_after"] = {k: ("0x%x" % v if v else None) for k, v in parents.items()}
    groups = [v for v in parents.values() if v]
    if not groups:
        return False, "the game did not create an army group (no parent was set)", info
    if len(set(groups)) != 1:
        return False, "armies ended up under %d different parents" % len(set(groups)), info
    grp = groups[0]
    kids = _children_of(g, grp)
    info.update(
        group_ptr=hex(grp), group_is_group=bool(p.u8(grp + C.OG_IS_GROUP)),
        group_members=len(kids), group_member_ptrs=[hex(k) for k in kids],
    )
    ok = info["group_is_group"] and len(kids) == len(army_list)
    return ok, ("" if ok else "parent object is not an army group"), info


def country_divisions(g, country=None):
    """返回国家全部 CArmy* 指针（CCountry+0x290）。"""
    p = g.p
    co = country if country is not None else g.player()
    co = int(getattr(co, "ptr", co))
    data = p.u64(co + C.COUNTRY_ARMIES)
    size = max(0, min(int(p.i32(co + C.COUNTRY_ARMIES + 0xC)), 4000))
    return [d for d in _fm.read_u64_array(p, data, size) if _heap(d)]


def divisions_of(g, og):
    """返回指定集团军管辖的全部 CArmy* 主指针（自动扣减 +0xB8 次基类偏移）。"""
    p = g.p
    cands = [raw - C.CARMY_SECONDARY for raw in _ptrs(p, og, C.OG_DIVISIONS)]
    cands = [d for d in cands if _heap(d)]
    if cands:
        ogs = _batch_u64_field(p, cands, C.CARMY_GROUP)
        out = [d for d, d_og in zip(cands, ogs) if d_og == og]
        if out:
            return out
    all_divs = country_divisions(g)
    if not all_divs:
        return []
    ogs = _batch_u64_field(p, all_divs, C.CARMY_GROUP)
    return [d for d, d_og in zip(all_divs, ogs) if d_og == og]


def owned_provinces(g, tag):
    """返回国家所有州 ID -> [省 ID 列表] 映射（直读 GS_STATES，仅展开目标国州避免回落读放大）。"""
    p = g.p
    idx = g.country(tag).tag_id
    arr = p.u64(g.gamestate + _OW.GS_STATES)
    n = max(0, min(int(p.i32(g.gamestate + _OW.GS_STATES + _OW.PDXARRAY_SIZE)), 4096))
    if not arr or n <= 0:
        return {}
    states = [st for st in _fm.read_u64_array(p, arr, n) if _heap(st)]
    if not states:
        return {}
    owner_blks = _fm.read_batch_or_py(p, [(st + _OW.CS_OWNER, 4) for st in states])
    owned_st = []
    for st, blk in zip(states, owner_blks):
        owner = struct.unpack("<i", blk[:4])[0] if (blk and len(blk) >= 4) else p.i32(st + _OW.CS_OWNER)
        if owner == idx:
            owned_st.append(st)
    out = {}
    for st in owned_st:
        sid = p.i32(st + _OW.ST_ID)
        parr = p.u64(st + _OW.ST_PROVINCES)
        pn = max(0, min(int(p.i32(st + _OW.ST_PROVINCES + 0xC)), 512))
        provs = [pr for pr in _fm.read_u64_array(p, parr, pn) if _heap(pr)] if (parr and pn > 0) else []
        id_blks = _fm.read_batch_or_py(p, [(pr + C.ST_PROV_ID, 4) for pr in provs])
        out[sid] = [
            struct.unpack("<i", blk[:4])[0] if (blk and len(blk) >= 4) else p.i32(pr + C.ST_PROV_ID)
            for pr, blk in zip(provs, id_blks)
        ]
    return out


def paratrooper_divisions(g, orders_group=None, tag=None):
    """纯只读 0 注入列出指定集团军或本国全部伞兵师指针摘要。"""
    p = g.p
    if orders_group is not None:
        og = int(orders_group, 16) if isinstance(orders_group, str) else int(orders_group)
        raw = aw_hook("divisions_of", divisions_of)(g, og) or []
        para, non_para, unknown = [], [], []
        _can_pd = aw_hook("can_division_paradrop", can_division_paradrop)
        for d in raw:
            flag = _can_pd(p, d)
            (para if flag is True else non_para if flag is False else unknown).append(hex(int(d)))
        return {
            "orders_group": hex(og), "paratroopers": para, "paratrooper_count": len(para),
            "non_paratrooper_count": len(non_para), "unknown_count": len(unknown),
        }
    co = g._c(tag)
    by_army, all_para = [], []
    try:
        ogs = [og for og in aw_hook("orders_groups", orders_groups)(g, co) if not p.u8(og + C.OG_IS_GROUP)]
    except Exception:
        ogs = []
    for og in ogs:
        sub = paratrooper_divisions(g, orders_group=og, tag=tag)
        if sub["paratrooper_count"] > 0:
            by_army.append({
                "orders_group": sub["orders_group"],
                "paratrooper_count": sub["paratrooper_count"],
                "paratroopers": sub["paratroopers"],
            })
            all_para.extend(sub["paratroopers"])
    return {"tag": co.tag, "paratrooper_count": len(all_para), "paratroopers": all_para, "by_army": by_army}


def orders_groups(g, country=None):
    """通过国家师列表收集所属集团军/集团军群（COrdersGroup*）。"""
    from domains._shared import _arr
    p = g.p
    co = country.ptr if country is not None else g.player().ptr
    divs = _arr(p, co, 0x290)
    seen, out = set(), []
    for og in _batch_u64_field(p, divs, C.CARMY_OG):
        if og and og not in seen:
            seen.add(og)
            out.append(og)
    return out


def og_info(g, og):
    """读取单个 COrdersGroup 的基础只读摘要。"""
    from domains._shared import item_name as _item_name
    p = g.p
    ldr = p.u64(og + C.OG_LEADER)
    name = ""
    try:
        name = p.stdstring(og + C.OG_NAME)
    except (OSError, AttributeError, TypeError, ValueError):
        name = ""
    ldr_name = None
    if ldr:
        try:
            ldr_name = _item_name(p, ldr + C.AL_NAME) or _item_name(p, ldr + 0x20)
        except Exception:
            ldr_name = None
        if not ldr_name:
            try:
                ldr_name = p.cstr(p.u64(ldr + C.AL_NAME))
            except Exception:
                ldr_name = None
    parent = p.u64(og + C.OG_PARENT)
    return {
        "ptr": hex(og), "handle": list(struct.unpack("<ii", p.read(og + C.OG_HANDLE, 8))),
        "name": name, "is_army_group": bool(p.u8(og + C.OG_IS_GROUP)),
        "divisions": p.i32(og + C.OG_DIVISIONS + 0xC), "leader_ptr": hex(ldr) if ldr else None,
        "leader": ldr_name, "parent_group": hex(parent) if parent else None,
        "member_armies": (p.i32(og + C.OG_MEMBERS + 0xC) if p.u8(og + C.OG_IS_GROUP) else None),
        "orders": p.i32(og + C.OG_ORDERS + 0xC),
    }


def leader_skills(g, army_leader):
    """读取 CArmyLeader 的有效四维属性（含特质加成）。"""
    p = g.p
    return {
        "attack": p.i32(army_leader + C.AL_ATTACK),
        "defense": p.i32(army_leader + C.AL_DEFENSE),
        "planning": p.i32(army_leader + C.AL_PLANNING),
        "logistics": p.i32(army_leader + C.AL_LOGISTICS),
    }


def group_divisions(g, orders_group, tag=None):
    """返回指定集团军（或集团军群下属全部集团军）的 CArmy* 指针列表。"""
    from domains._shared import _arr
    p = g.p
    members = {orders_group}
    if p.u8(orders_group + C.OG_IS_GROUP):
        members |= set(_arr(p, orders_group, C.OG_MEMBERS))
    co = (g.country(tag) if tag else g.player()).ptr
    divs = _arr(p, co, 0x290)
    if not divs:
        return []
    div_ogs = _batch_u64_field(p, divs, C.CARMY_OG)
    uniq_other = list({og for og in div_ogs if og and og not in members})
    parent_map = dict(zip(uniq_other, _batch_u64_field(p, uniq_other, C.OG_PARENT))) if uniq_other else {}
    return [d for d, og in zip(divs, div_ogs) if og in members or parent_map.get(og) in members]
