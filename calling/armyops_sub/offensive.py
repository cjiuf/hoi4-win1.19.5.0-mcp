# -*- coding: utf-8 -*-
"""进攻线与完整战线计划创建（offensive_line / complete_plan / engine_offensive / manual_offensive）。"""
from __future__ import annotations

import struct
import time

import cmdwin
import offsets_win as _OW

from . import constants as C
from session_state import make_facade_hook as _mk_facade_hook
aw_hook = _mk_facade_hook(("armyops_win", "calling.armyops_win"))
from .fronts import (
    _stores_vtable,
    area_matches_front,
    filter_front_provinces,
    front_context,
    front_context_readonly,
    target_provinces,
)
from .groups import (
    _format_no_valid_divisions,
    _mkhandlearray,
    _mkintarray,
    _mkptrarray,
    _ptrs,
    divisions_of,
    validate_division_ptrs,
)
from .orders_read import (
    assign_to_order,
    assigned_of,
    order_children,
    orders,
    set_order_executing,
)


def _find_root_order_ptr(g, og, root_id, require_type2=True):
    for o in aw_hook("orders", orders)(g, og):
        if o["id"] == root_id and (not require_type2 or o["type"] == 2):
            return int(o["ptr"], 16)
    return None


def _poll_new_offensive_child(g, og, before, timeout=10.0, skip_inverted=False):
    deadline = time.time() + timeout
    _kids = aw_hook("order_children", order_children)
    while time.time() < deadline:
        fresh = [
            c for c in _kids(g, og)
            if c["id"] not in before and c["type"] == C.ORDER_TYPE_OFFENSIVE
            and (not skip_inverted or not c.get("inverted_parent_link"))
        ]
        if fresh:
            return fresh
        time.sleep(0.1)
    return []


def _prepare_offensive_line(g, og, parent_id, provinces, divisions):
    if not provinces:
        return None, None, None, "no target provinces"
    root = _find_root_order_ptr(g, og, parent_id, require_type2=True)
    if root is None:
        return None, None, None, "no type-2 order with id %s" % parent_id
    ctx = front_context(g, root)
    if ctx:
        kept = filter_front_provinces(g, provinces, ctx)
        if not kept:
            return None, None, None, (
                "none of the %d target provinces shares the front token of order %s (0x%X) -- Execute would discard the arrow"
                % (len(provinces or []), parent_id, ctx)
            )
        provinces = kept
    divs = [int(d) for d in (divisions if divisions is not None else aw_hook("divisions_of", divisions_of)(g, og)) or []]
    if not divs:
        return None, None, None, "refusing: 0 divisions -- an order with an empty army array is the hoi4.exe+0xB2E62E crash"
    if not _stores_vtable(g, C.FN_NEW_OFFENSIVE_CMD, C.VT_OFFENSIVE):
        return None, None, None, (
            "ctor 0x%X does not store the COrderNewFrontCommand vtable 0x%X on this build -- stale image offset, refusing"
            % (C.FN_NEW_OFFENSIVE_CMD, C.VT_OFFENSIVE)
        )
    return root, provinces, divs, ""


def offensive_line(g, og, parent_id, provinces, divisions=None, can_execute=True, unsafe=None, front=None):
    """通过原始 COrderNewFrontCommand ctor 创建进攻线（默认拒绝，除非 unsafe=True）。"""
    if unsafe is None:
        unsafe = aw_hook("RAW_OFFENSIVE_CTOR_ALLOWED", C.RAW_OFFENSIVE_CTOR_ALLOWED)
    if not unsafe:
        return (
            False,
            "COrderNewFrontCommand::Execute bails in its split computation (0x10B8620 -> 0x10BB5A0 returns NULL), "
            "so the queue path cannot make an arrow. Use armyops_win.manual_offensive() -- Game.offensive_line() already falls back to it.",
            0,
        )
    root, provinces, divs, err = _prepare_offensive_line(g, og, parent_id, provinces, divisions)
    if err:
        return False, err, 0
    p, own = g.p, (g._inj is None)
    if own:
        g.attach()
    try:
        pa = aw_hook("_mkintarray", _mkintarray)(g, provinces)
        cmd = cmdwin.alloc(g, 0x70)
        p.write(cmd, b"\0" * 0x70)
        darr = aw_hook("_mkptrarray", _mkptrarray)(g, divs)
        g.call(p.base + C.FN_NEW_OFFENSIVE_CMD, (cmd, og, pa, root, darr, 0, 0, 0, (int(front) if front else 0)), absolute=True, force=True)
        if p.u64(cmd) != p.base + C.VT_OFFENSIVE:
            return False, "ctor wrote vptr %#x, expected 0x%X" % (p.u64(cmd), p.base + C.VT_OFFENSIVE), cmd
        got_pid = p.i32(cmd + 0x68)
        if not got_pid:
            return False, "the ctor left cmd+0x68 (parent order id) at 0 -- arg4 was not accepted as the parent order", cmd
        g._last_offensive_parent = {"command": got_pid, "expected": p.i32(root + 0x244)}
        if can_execute and not (g.call(p.base + C.FN_CANEXE_OFFENSIVE, (cmd, 0), absolute=True, force=True) & 0xFF):
            return False, "CanExecute false", cmd
        cmdwin.attach_fake_vtable(g, cmd, C.VT_OFFENSIVE)
        before = {c["id"] for c in aw_hook("order_children", order_children)(g, og)}
        pr = cmdwin.post_drained(g, cmd, seconds=2.0)
        if not (pr.get("posted") if isinstance(pr, dict) else pr):
            return False, "Post rejected", cmd
        fresh = _poll_new_offensive_child(g, og, before, timeout=10.0)
        if fresh:
            oid = fresh[-1]["id"]
            aok, aerr = aw_hook("assign_to_order", assign_to_order)(g, og, oid, divs)
            g._last_offensive_assign = {"order_id": oid, "ok": bool(aok), "error": aerr}
            return True, "", cmd
        return False, (
            "engine accepted the command but created no offensive line "
            "(COrderNewFrontCommand::Execute found no matching front section; use manual_offensive instead)"
        ), cmd
    finally:
        if own:
            g.detach()


def _wait_new_root_order(g, og, before, timeout=5.0):
    deadline = time.time() + timeout
    _orders = aw_hook("orders", orders)
    while time.time() < deadline:
        fresh = [o for o in _orders(g, og) if o["id"] not in before]
        if fresh:
            return fresh[-1]["id"]
        time.sleep(0.15)
    return 0


def complete_plan(g, og, front, provinces, section=None, frm=0, to=C.FULL, divisions=None, assign=True):
    """通过单条 COrderAddNewCompletePlanCommand 一步同时建前线与进攻箭头。"""
    p = g.p
    front = front["ptr"] if isinstance(front, dict) else front
    if not front:
        return False, "no CFront", {}
    provs = [int(x) for x in (provinces or [])]
    if not provs:
        return False, "no provinces -- the offensive branch bails on an empty array", {}
    if section is None:
        secs = _ptrs(p, front, C.FRONT_SECTIONS)
        if not secs:
            return False, "the front has no sections", {}
        section = p.i32(secs[0] + C.SEC_ID)
    raw_divs = divisions if divisions is not None else aw_hook("divisions_of", divisions_of)(g, og)
    valid_divs, rejected = aw_hook("validate_division_ptrs", validate_division_ptrs)(p, raw_divs)
    if not valid_divs:
        return False, _format_no_valid_divisions(rejected, "CompletePlan (+0x30)"), {"rejected": rejected[:10]}

    own = g._inj is None
    if own:
        g.attach()
    try:
        cmd = g.call(p.base + C.FN_PLAN_FACTORY, (), absolute=True, force=True)
        if not cmd or p.u64(cmd) != p.base + C.VT_COMPLETE_PLAN:
            return False, "factory returned %r (vptr %r), expected vtable %#x" % (cmd, p.u64(cmd) if cmd else None, p.base + C.VT_COMPLETE_PLAN), {}
        a1 = aw_hook("_mkhandlearray", _mkhandlearray)(g, valid_divs)
        a2 = aw_hook("_mkintarray", _mkintarray)(g, provs)
        p.write(cmd + C.PLAN_ARMY, p.read(og + C.OG_HANDLE, 8))
        p.write(cmd + C.PLAN_UNITS, p.read(a1, 0x18))
        p.write(cmd + C.PLAN_PROVS, p.read(a2, 0x18))
        p.write(cmd + 0x60, b"\x00")
        p.write(cmd + C.PLAN_FRONT, p.read(front + C.FRONT_HANDLE, 8))
        p.write(cmd + C.PLAN_SECT, struct.pack("<i", int(section)))
        p.write(cmd + C.PLAN_FROM, struct.pack("<q", int(frm)))
        p.write(cmd + C.PLAN_TO, struct.pack("<q", int(to)))
        if not (g.call(p.base + C.FN_PLAN_CANEXE, (cmd, 0), absolute=True, force=True) & 0xFF):
            return False, "CanExecute false", {"command": cmd}
        before = {o["id"] for o in aw_hook("orders", orders)(g, og)}
        cmdwin.attach_fake_vtable(g, cmd, C.VT_COMPLETE_PLAN)
        posted = cmdwin.post_drained(g, cmd, seconds=2.0)
        oid = _wait_new_root_order(g, og, before)
        info = {"command": cmd, "posted": posted, "order_id": oid, "section": int(section), "provinces": len(provs), "units_passed": len(valid_divs)}
        if not oid:
            info["note"] = "the command was accepted but produced no order -- the split computation found nothing on that front"
            return False, "no order appeared", info
        if assign and valid_divs:
            _asg = aw_hook("assigned_of", assigned_of)
            if (_asg(g, og, oid) or 0) <= 0:
                ok_a, err_a = aw_hook("assign_to_order", assign_to_order)(g, og, oid, valid_divs)
                info.update(assign_ok=bool(ok_a), assign_error=err_a)
            else:
                info.update(assign_ok=True, assign_error="")
            info["assigned"] = _asg(g, og, oid)
        kids = [c for c in aw_hook("order_children", order_children)(g, og) if c["root"] == oid]
        info["children"] = kids
        info["offensive"] = [c["id"] for c in kids if c["type"] == C.ORDER_TYPE_OFFENSIVE]
        return True, "", info
    finally:
        if own:
            g.detach()


def _infer_root_neighbors(g, p, root, og, ctx):
    import mapdata
    data, cnt = p.u64(int(root) + 0x70), p.i32(int(root) + 0x7C)
    if not (0x10000 < data < 0x7F0000000000 and 0 < cnt < 512):
        return []
    root_provs = [p.i32(data + 4 * i) for i in range(cnt)]
    adj, owners, me = mapdata.build_adjacency(), mapdata.live_province_map(g), str(g.player_tag() or "").upper()
    nbs, seen = [], set()
    for rpid in root_provs:
        for nb in adj.get(rpid, ()):
            if nb in seen or not owners.get(nb) or owners.get(nb) == me:
                continue
            seen.add(nb)
            if ctx:
                try:
                    if not area_matches_front(p, ctx, p.u64(g.province_ptr(int(nb)) + 0xD0), og=og):
                        continue
                except Exception:
                    continue
            nbs.append(int(nb))
    return nbs[:64]


def _scan_ctx_matching_provs(p, og, ctx):
    gs = p.u64(p.va(C.G_GAMESTATE))
    tbl, n = p.u64(gs + 0x2B0), p.i32(gs + 0x2BC)
    if not (tbl and 0 < n <= 20000):
        return []
    out = []
    for pid in range(n):
        ptr = p.u64(tbl + 8 * pid)
        if ptr > 0x10000 and area_matches_front(p, ctx, p.u64(ptr + 0xD0), og=og):
            out.append(pid)
            if len(out) >= 64:
                break
    return out


def _infer_root_target_provinces(g, root, og, ctx=0, enemy_tag=None, depth=1):
    """为前线根订单推导可被 0xD57D90 接受的敌方目标省列表。"""
    if enemy_tag:
        try:
            cand = aw_hook("target_provinces", target_provinces)(g, str(enemy_tag).upper(), depth=max(1, int(depth or 1)))
            kept = filter_front_provinces(g, cand, ctx, og=og) if ctx else cand
            if kept or cand:
                return (kept or cand)[:64]
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('armyops_sub.offensive._infer_root_target_provinces', _diag_e)
    try:
        nbs = _infer_root_neighbors(g, g.p, root, og, ctx)
        if nbs:
            return nbs
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('armyops_sub.offensive._infer_root_target_provinces', _diag_e)
    if ctx:
        try:
            return _scan_ctx_matching_provs(g.p, og, ctx)
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('armyops_sub.offensive._infer_root_target_provinces', _diag_e)
    return []


def _resolve_offensive_targets(g, root, og, root_id, raw_provs, a_ptr, enemy_tag, depth):
    """过滤并推导可被 0xD57D90 接受的敌方目标省，返回 (provs, note, err_msg, err_info)。"""
    provs, note = list(raw_provs), None
    if provs and a_ptr:
        kept = filter_front_provinces(g, provs, a_ptr, og=og)
        if kept:
            return kept, None, "", {}
        if enemy_tag:
            inferred = _infer_root_target_provinces(g, root, og, ctx=a_ptr, enemy_tag=enemy_tag, depth=depth)
            if inferred:
                note = (
                    "caller passed %d non-enemy/own-border province(s) rejected by 0xD57D90; "
                    "auto-replaced with %d enemy target province(s) of %s" % (len(provs), len(inferred), str(enemy_tag).upper())
                )
                return inferred, note, "", {}
            return [], None, (
                "none of the %d passed provinces is in the enemy controller area of front order %s (0x%X), "
                "and no target provinces found for %s -- pass ENEMY target provinces (not our own border provinces)"
                % (len(provs), root_id, a_ptr, enemy_tag)
            ), {"passed_provinces": raw_provs[:12], "front_area": hex(a_ptr)}
        return [], None, (
            "none of the %d passed provinces is in the enemy controller area of front order %s (0x%X) -- "
            "`provinces` must be ENEMY target provinces (not our own border provinces from hoi4_border_fronts); "
            "pass enemy_tag='HOL' or enemy province ids" % (len(provs), root_id, a_ptr)
        ), {"passed_provinces": raw_provs[:12], "front_area": hex(a_ptr)}
    if not provs:
        provs = _infer_root_target_provinces(g, root, og, ctx=a_ptr, enemy_tag=enemy_tag, depth=depth)[:64]
    return provs, note, "", {}


def _finalize_engine_offensive(g, og, root_id, cmd, provs, divisions, before, auto_replaced_note, write_executing):
    """轮询新生成的 type-1 箭头、按需补分师并设置 executing=1。"""
    fresh = _poll_new_offensive_child(g, og, before, timeout=4.0, skip_inverted=True)
    info = {
        "command": hex(cmd), "children": fresh, "target_provinces": provs[:20],
        "children_ids": [c["id"] for c in fresh],
        "children_executing": [c["id"] for c in fresh if c.get("executing") == 1],
    }
    if auto_replaced_note:
        info["auto_replaced_provinces"] = auto_replaced_note
    if not fresh:
        info["note"] = "Execute ran but produced no type-1 child; verify the target provinces are reachable from this front order"
        return False, "Execute produced no offensive child", info
    if not any((c.get("assigned") or 0) > 0 for c in fresh) and divisions:
        kid_id = int(fresh[-1]["id"])
        a_ok, a_err = aw_hook("assign_to_order", assign_to_order)(g, og, kid_id, divisions)
        info["child_assign"] = {"order_id": kid_id, "ok": bool(a_ok), "error": a_err}
        f_ids, t_asg = {x["id"] for x in fresh}, time.time() + 2.0
        while time.time() < t_asg:
            fresh = [c for c in aw_hook("order_children", order_children)(g, og) if c["id"] in f_ids]
            if any((c.get("assigned") or 0) > 0 for c in fresh):
                break
            time.sleep(0.1)
    if write_executing:
        _set_exec = aw_hook("set_order_executing", set_order_executing)
        for c in fresh:
            if c.get("executing") != 1:
                _set_exec(g, c["ptr"], True)
    all_kids = aw_hook("order_children", order_children)(g, og)
    info.update(
        children=all_kids, children_ids=[c["id"] for c in all_kids],
        children_fed=[c["id"] for c in all_kids if c.get("root") == root_id and (c.get("assigned") or 0) > 0],
        children_executing=[c["id"] for c in all_kids if c.get("executing") == 1],
    )
    return True, "", info


def engine_offensive(g, og, root_id, provinces, divisions=None, write_executing=True, enemy_tag=None, depth=1):
    """构造并直接执行真实 COrderNewFrontCommand（mode-3 UI 复现路径）生成原生 type-1 进攻线。"""
    raw_provs, p = [int(x) for x in (provinces or [])], g.p
    tag = p.i32(og + 0x3C)
    gs = p.u64(p.va(C.G_GAMESTATE))
    ctable = p.u64(gs + C.GS_COUNTRIES)
    cc = p.u64(ctable + 8 * tag) if ctable and 0 <= tag < 440 else 0
    if (p.i32(cc + 0x174) if cc else 0) <= 0:
        return False, (
            "front-context layer empty (COUNTRIES[tag=%d]+0x168 count=0): the engine treats the group as having no "
            "drawn line (§108.4); draw the front via the UI on this group, or run the 0xF711E0 refresh experiment first" % tag
        ), {}
    root = _find_root_order_ptr(g, og, root_id, require_type2=True)
    if root is None:
        return False, "no type-2 order with id %s" % root_id, {}
    a_ptr = front_context_readonly(g, root) or (int(g.call(p.base + _OW.ORDER_FN_FRONT_CTX, (root,), absolute=True, force=True) or 0) & 0xFFFFFFFFFFFFFFFF)
    provs, auto_note, err_m, err_i = _resolve_offensive_targets(g, root, og, root_id, raw_provs, a_ptr, enemy_tag, depth)
    if err_m:
        return False, err_m, err_i
    if not provs:
        return False, ("no enemy target province matches the root front's controller area (0x%x); pass enemy_tag or enemy target province ids" % a_ptr), {}
    if not _stores_vtable(g, C.FN_NEW_OFFENSIVE_CMD, C.VT_OFFENSIVE):
        return False, ("ctor 0x%X does not store the COrderNewFrontCommand vtable 0x%X on this build -- stale image offset, refusing" % (C.FN_NEW_OFFENSIVE_CMD, C.VT_OFFENSIVE)), {}

    own = g._inj is None
    if own:
        g.attach()
    try:
        pa = aw_hook("_mkintarray", _mkintarray)(g, provs)
        raw_divs = aw_hook("divisions_of", divisions_of)(g, og) if divisions is None else divisions
        divisions, rejected = aw_hook("validate_division_ptrs", validate_division_ptrs)(p, raw_divs)
        if not divisions:
            return False, _format_no_valid_divisions(rejected, "engine_offensive"), {"rejected": rejected[:10]}
        darr = aw_hook("_mkptrarray", _mkptrarray)(g, divisions)
        before = {c["id"] for c in aw_hook("order_children", order_children)(g, og)}
        cmd = cmdwin.alloc(g, 0x70)
        p.write(cmd, b"\0" * 0x70)
        g.call(p.base + C.FN_NEW_OFFENSIVE_CMD, (cmd, og, pa, root, darr, 0, 1, 0, 0), absolute=True, force=True)
        if p.u64(cmd) != p.base + C.VT_OFFENSIVE:
            return False, "ctor wrote vptr %#x, expected 0x%X" % (p.u64(cmd), p.base + C.VT_OFFENSIVE), {}
        if not p.i32(cmd + 0x68):
            return False, "the ctor left cmd+0x68 (parent order id) at 0 -- arg4 was not accepted as the parent order", {}
        if p.u8(cmd + 0x6d) != 1 or p.u8(cmd + 0x6e) != 0:
            return False, "cmd+0x6d=%d cmd+0x6e=%d, expected 1/0 -- the mode-3 bytes were not stored" % (p.u8(cmd + 0x6d), p.u8(cmd + 0x6e)), {}
        if not g.call(p.base + C.FN_OFFENSIVE_CANEXE, (cmd, 0), absolute=True, force=True) & 0xFF:
            return False, "CanExecute false", {}
        g.call(p.base + C.FN_OFFENSIVE_EXECUTE, (cmd,), absolute=True, force=True)
        cmdwin.attach_fake_vtable(g, cmd, C.VT_OFFENSIVE)
        return _finalize_engine_offensive(g, og, root_id, cmd, provs, divisions, before, auto_note, write_executing)
    finally:
        if own:
            g.detach()


def manual_offensive(g, og, root_id, provinces, executing=True):
    """通过引擎原生订单工厂创建 type-1 进攻线（兼容兜底路径）。"""
    p = g.p
    root = _find_root_order_ptr(g, og, root_id, require_type2=False)
    if root is None:
        return False, "no order with id %s" % root_id, 0
    provs = [int(x) for x in (provinces or [])]
    if not provs:
        return False, "no provinces", 0
    own = g._inj is None
    if own:
        g.attach()
    try:
        o = g.call(p.base + C.FN_ORDER_FACTORY, (og, 1), absolute=True, force=True)
        if not o or p.u64(o) != p.base + C.VT_ORDER_INSTANCE:
            return False, "order factory returned %r (vptr %r)" % (o, p.u64(o) if o else None), 0
        g.call(p.base + C.FN_ORDER_SETPARENT, (root, o), absolute=True, force=True)
        g.call(p.base + C.FN_ORDER_SETPATH, (o, aw_hook("_mkintarray", _mkintarray)(g, provs), 1), absolute=True, force=True)
        if executing:
            p.write(o + C.OI_EXECUTING, b"\x01")
        return True, "", o
    finally:
        if own:
            g.detach()
