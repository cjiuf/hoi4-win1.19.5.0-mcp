# -*- coding: utf-8 -*-
"""PE 1.19.5.0 集团军防御线（Fallback Line）与区域防卫（Area Defense）封装。

经磁盘 PE 静态反汇编实证：
  1. `COrderNewFallbackCommand`（size=0x60）: `+0x28` og_handle, `+0x30` CPdxArray<u64> div_handles, `+0x48` CPdxArray<i32> province_ids
  2. `CCreateAreaDefenseCommand`（size=0x50）: `+0x28` og_handle, `+0x30` CPdxArray<i32> state_ids (空列表会跳过 SetFlags), `+0x48` u32 flags
  3. `CEditAreaDefenseStateCommand`（size=0x58）: `+0x28` og_handle, `+0x30` i32 order_id, `+0x38` CPdxArray<i32> state_ids, `+0x50` u8 (1=整表替换, 0=逐州 Toggle 反选)
  4. `CSetAreaDefenseSettingCommand`（size=0x38）: `+0x28` og_handle, `+0x30` i32 order_id, `+0x34` u16 flag_mask, `+0x36` u8 enabled
"""
from __future__ import annotations

import struct
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import offsets_win as _OW

_ORDER_STATES_ARR_OFF = 0xE0
_ORDER_FLAGS_OFF = 0xF8


def _parse_int(raw: Any) -> int:
    if isinstance(raw, bool):
        raise ValueError("bool is not a valid integer/handle: %r" % (raw,))
    if isinstance(raw, int):
        return raw
    s = str(raw).strip()
    return int(s, 16) if s.lower().startswith("0x") else int(s)


def _pack_handle(raw: Any) -> int:
    if raw is None:
        return 0
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        return (_parse_int(raw[0]) & 0xFFFFFFFF) | ((_parse_int(raw[1]) & 0xFFFFFFFF) << 32)
    return _parse_int(raw) & 0xFFFFFFFFFFFFFFFF


def _parse_pos_ints(vals: Optional[Sequence[Any]], label: str, *, allow_empty: bool = False) -> Tuple[Optional[List[int]], Optional[str]]:
    try:
        out = [_parse_int(x) for x in (vals or ())]
    except (ValueError, TypeError) as exc:
        return None, "invalid %s: %s" % (label, exc)
    if not out and not allow_empty:
        return None, "%s must be a non-empty list of positive integers" % label
    if any(x <= 0 for x in out):
        return None, "all %s must be positive integers" % label
    return out, None


def _parse_handles(vals: Optional[Sequence[Any]], label: str) -> Tuple[Optional[List[int]], Optional[str]]:
    try:
        out = [_pack_handle(x) for x in (vals or ())]
    except (ValueError, TypeError) as exc:
        return None, "invalid %s: %s" % (label, exc)
    if any(h == 0 for h in out):
        return None, "all %s must be non-zero handles" % label
    return out, None


def _resolve_group(g: Any, tag: Optional[str], orders_group: Any) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    ogs = g.order_groups(tag) if hasattr(g, "order_groups") else {}
    rows = ogs.get("groups") if isinstance(ogs, dict) else (ogs or [])
    if not rows:
        return None, "no order_groups found for %s" % tag
    if isinstance(orders_group, (list, tuple)) and len(orders_group) == 2:
        try:
            want_h = _pack_handle(orders_group)
        except (ValueError, TypeError) as exc:
            return None, "invalid orders_group handle %r: %s" % (orders_group, exc)
        hit = next((r for r in rows if _pack_handle(r.get("handle")) == want_h), None)
        return (hit, None) if hit else (None, "order_group handle %r not found" % (orders_group,))
    if isinstance(orders_group, str):
        want = orders_group.strip()
        if want and not want.lower().startswith("0x") and not want.isdigit():
            hit = next((r for r in rows if str(r.get("name") or "") == want), None)
            if not hit:
                wl = want.lower()
                hit = next((r for r in rows if str(r.get("name") or "").strip().lower() == wl), None)
            return (hit, None) if hit else (None, "order_group %r not found" % (orders_group,))
    try:
        want_num = _pack_handle(orders_group)
    except (ValueError, TypeError) as exc:
        return None, "invalid orders_group %r: %s" % (orders_group, exc)
    hit = next((r for r in rows if _pack_handle(r.get("ptr")) == want_num or _pack_handle(r.get("handle")) == want_num), None)
    return (hit, None) if hit else (None, "order_group %r not found" % (orders_group,))


def _resolve_group_and_handle(g: Any, tag: Optional[str], orders_group: Any) -> Tuple[Optional[str], Optional[Dict[str, Any]], int, Optional[Dict[str, Any]]]:
    co = g._c(tag)
    my_tag = str(co.tag)
    grp, err = _resolve_group(g, my_tag, orders_group)
    if err or grp is None:
        return None, None, 0, {"ok": False, "blocked_by": "invalid_orders_group", "error": err}
    og_h = _pack_handle(grp.get("handle"))
    if og_h == 0:
        return None, None, 0, {"ok": False, "blocked_by": "invalid_orders_group", "error": "order_group %r has empty handle" % (grp.get("name"),)}
    return my_tag, grp, og_h, None


def _alloc_arr(g: Any, cmdwin_mod: Any, vals: Sequence[int], elem_fmt: str) -> Tuple[int, int, int]:
    """在游戏原生堆分配定长数组并返回 (buf_ptr, count, allocator_ptr)。"""
    alloc_ptr = g.p.base + int(_OW.G_DEFAULT_ALLOC)
    arr = [int(v) & 0xFFFFFFFFFFFFFFFF for v in vals] if elem_fmt == "Q" else [int(v) for v in vals]
    if not arr:
        return 0, 0, alloc_ptr
    esz = 8 if elem_fmt == "Q" else 4
    buf = cmdwin_mod.alloc(g, esz * len(arr))
    g.p.write(buf, struct.pack("<%d%s" % (len(arr), elem_fmt), *arr))
    return buf, len(arr), alloc_ptr


def _safe_free(cmdwin_mod: Any, g: Any, ptrs: Sequence[int]) -> None:
    """仅在命令未入队时安全释放游戏堆指针（防堆泄漏且绝不触发 UAF）。"""
    free_fn = getattr(cmdwin_mod, "free", None)
    if not callable(free_fn):
        return
    for ptr in ptrs:
        if ptr:
            try:
                free_fn(g, ptr)
            except Exception:
                continue


def _read_area_def_order_state(g: Any, grp_ptr: Any, order_id: int) -> Optional[Dict[str, Any]]:
    """只读回读区域防卫订单的州列表 (+0xE0) 与开关位掩码 (+0xF8)。"""
    if not grp_ptr or order_id <= 0 or not hasattr(g, "orders") or not hasattr(g, "p"):
        return None
    try:
        rows = g.orders(_pack_handle(grp_ptr)) or []
        hit = next((r for r in rows if isinstance(r, dict) and int(r.get("id") or 0) == int(order_id)), None)
        if not hit or not hit.get("ptr"):
            return None
        optr = _pack_handle(hit["ptr"])
        data_ptr, cap, cnt = struct.unpack("<Qii", g.p.read(optr + _ORDER_STATES_ARR_OFF, 16))
        states: List[int] = []
        if data_ptr > 0x10000 and 0 < cnt <= 1024 and (cap == 0 or cnt <= cap):
            states = list(struct.unpack("<%di" % cnt, g.p.read(data_ptr, 4 * cnt)))
        flags_val = struct.unpack("<I", g.p.read(optr + _ORDER_FLAGS_OFF, 4))[0]
        return {"order_ptr": hex(optr), "states": states, "flags": int(flags_val)}
    except (OSError, struct.error, ValueError, TypeError, AttributeError):
        return None


def _verify_order_created(g: Any, my_tag: str, grp: Dict[str, Any], before_cnt: Any, res: Dict[str, Any]) -> None:
    if not (res.get("ok") and isinstance(before_cnt, int)):
        return
    after_grp, _ = _resolve_group(g, my_tag, grp.get("ptr") or grp.get("handle"))
    after_cnt = after_grp.get("orders") if after_grp else None
    if isinstance(after_cnt, int):
        res["verified"] = {"orders_before": before_cnt, "orders_after": after_cnt, "created": after_cnt > before_cnt}


def _dispatch_order_cmd(
    g: Any,
    cmdwin_mod: Any,
    *,
    vt_rva: int,
    size: int,
    canexec_rva: int,
    info: Dict[str, Any],
    seconds: float,
    prepare: Callable[[List[int]], List[Tuple[int, str, Any]]],
    after_ok: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """统一执行 attach -> 分配参数数组 -> build_by_vt -> CanExecute -> post_drained -> 失败释放 -> 回读验真。"""
    if cmdwin_mod is None:
        raise RuntimeError("cmdwin_mod is required for live %s" % info.get("command"))
    own = getattr(g, "_inj", None) is None
    if own:
        g.attach()
    aux_ptrs: List[int] = []
    cmd = 0
    enqueued = False
    try:
        fields = prepare(aux_ptrs)
        cmd = cmdwin_mod.build_by_vt(g, vt_rva, size, fields)
        can_ok = bool(g.call(g.p.base + canexec_rva, (cmd, 0), absolute=True, force=True) & 0xFF)
        info["cmd_ptr"] = hex(cmd)
        info["can_execute"] = can_ok
        if not can_ok:
            info["ok"] = False
            info["error"] = "%s::CanExecute refused" % info.get("command")
            return info
        posted = cmdwin_mod.post_drained(g, cmd, seconds=min(2.5, float(seconds)))
        info["posted"] = posted
        enqueued = bool(posted.get("posted") if isinstance(posted, dict) else posted)
        info["ok"] = enqueued
        if enqueued and callable(after_ok):
            after_ok(info)
        return info
    finally:
        if not enqueued:
            _safe_free(cmdwin_mod, g, [cmd, *aux_ptrs])
        if own:
            g.detach()


def _pdx_arr_fields(base_off: int, ptr: int, cnt: int, alloc_ptr: int) -> List[Tuple[int, str, Any]]:
    return [
        (base_off, "<Q", int(ptr)),
        (base_off + 0x08, "<i", int(cnt)),
        (base_off + 0x0C, "<i", int(cnt)),
        (base_off + 0x10, "<Q", int(alloc_ptr)),
    ]


def build_fallback_fields(
    *, orders_group_handle: int, div_ptr: int, div_cnt: int, prov_ptr: int, prov_cnt: int, alloc_ptr: int,
) -> List[Tuple[int, str, Any]]:
    """装配 COrderNewFallbackCommand（size=0x60）字段表。"""
    og_h = int(orders_group_handle) & 0xFFFFFFFFFFFFFFFF
    if og_h == 0 or int(prov_cnt) <= 0 or not prov_ptr:
        raise ValueError("orders_group_handle and non-empty province_ids are required")
    return [(0x28, "<Q", og_h)] + _pdx_arr_fields(0x30, div_ptr, div_cnt, alloc_ptr) + _pdx_arr_fields(0x48, prov_ptr, prov_cnt, alloc_ptr)


def build_create_area_defense_fields(
    *, orders_group_handle: int, state_ptr: int, state_cnt: int, alloc_ptr: int, flags: int,
) -> List[Tuple[int, str, Any]]:
    """装配 CCreateAreaDefenseCommand（size=0x50）字段表。"""
    og_h = int(orders_group_handle) & 0xFFFFFFFFFFFFFFFF
    if og_h == 0 or int(state_cnt) <= 0 or not state_ptr:
        raise ValueError("orders_group_handle and non-empty state_ids are required")
    return [(0x28, "<Q", og_h)] + _pdx_arr_fields(0x30, state_ptr, state_cnt, alloc_ptr) + [(0x48, "<I", int(flags) & 0xFFFFFFFF)]


def create_fallback_line(
    g: Any, orders_group: Any, province_ids: Sequence[int], *,
    division_handles: Optional[Sequence[Any]] = None, tag: Optional[str] = None,
    dry_run: bool = False, seconds: float = 2.0, cmdwin_mod: Any = None,
) -> Dict[str, Any]:
    """为集团军创建原生防御线（COrderNewFallbackCommand）。"""
    provs, p_err = _parse_pos_ints(province_ids, "province_ids")
    if p_err or provs is None:
        return {"ok": False, "error": p_err}
    divs, d_err = _parse_handles(division_handles, "division_handles")
    if d_err or divs is None:
        return {"ok": False, "error": d_err}
    my_tag, grp, og_h, g_err = _resolve_group_and_handle(g, tag, orders_group)
    if g_err or grp is None or my_tag is None:
        return g_err or {"ok": False, "error": "orders_group not found"}
    before_cnt = grp.get("orders")
    info: Dict[str, Any] = {
        "ok": True, "command": "COrderNewFallbackCommand", "tag": my_tag,
        "group": grp.get("name"), "orders_group_handle": hex(og_h),
        "province_ids": provs, "division_count": len(divs), "dry_run": bool(dry_run),
    }
    if dry_run:
        return info

    def _prepare(aux: List[int]) -> List[Tuple[int, str, Any]]:
        dp, dc, alloc_ptr = _alloc_arr(g, cmdwin_mod, divs, "Q")
        if dp:
            aux.append(dp)
        pp, pc, _ = _alloc_arr(g, cmdwin_mod, provs, "i")
        if pp:
            aux.append(pp)
        return build_fallback_fields(
            orders_group_handle=og_h, div_ptr=dp, div_cnt=dc, prov_ptr=pp, prov_cnt=pc, alloc_ptr=alloc_ptr,
        )

    return _dispatch_order_cmd(
        g, cmdwin_mod, vt_rva=int(_OW.ORDER_VT_NEW_FALLBACK), size=int(_OW.ORDER_SIZE_NEW_FALLBACK),
        canexec_rva=int(_OW.ORDER_CANEXEC_NEW_FALLBACK), info=info, seconds=seconds,
        prepare=_prepare, after_ok=lambda res: _verify_order_created(g, my_tag, grp, before_cnt, res),
    )


def create_area_defense(
    g: Any, orders_group: Any, state_ids: Sequence[int], *,
    flags: int = 0x1F, tag: Optional[str] = None,
    dry_run: bool = False, seconds: float = 2.0, cmdwin_mod: Any = None,
) -> Dict[str, Any]:
    """为集团军创建原生区域防卫订单（CCreateAreaDefenseCommand，state_ids 必填非空以防跳过 SetFlags）。"""
    sids, s_err = _parse_pos_ints(state_ids, "state_ids", allow_empty=False)
    if s_err or sids is None:
        return {"ok": False, "error": s_err}
    try:
        flags_u32 = _parse_int(flags) & 0xFFFFFFFF
    except (ValueError, TypeError) as exc:
        return {"ok": False, "error": "invalid flags: %s" % exc}
    my_tag, grp, og_h, g_err = _resolve_group_and_handle(g, tag, orders_group)
    if g_err or grp is None or my_tag is None:
        return g_err or {"ok": False, "error": "orders_group not found"}
    before_cnt = grp.get("orders")
    info: Dict[str, Any] = {
        "ok": True, "command": "CCreateAreaDefenseCommand", "tag": my_tag,
        "group": grp.get("name"), "orders_group_handle": hex(og_h),
        "state_ids": sids, "flags": hex(flags_u32), "dry_run": bool(dry_run),
    }
    if dry_run:
        return info

    def _prepare(aux: List[int]) -> List[Tuple[int, str, Any]]:
        sp, sc, alloc_ptr = _alloc_arr(g, cmdwin_mod, sids, "i")
        if sp:
            aux.append(sp)
        return build_create_area_defense_fields(
            orders_group_handle=og_h, state_ptr=sp, state_cnt=sc, alloc_ptr=alloc_ptr, flags=flags_u32,
        )

    return _dispatch_order_cmd(
        g, cmdwin_mod, vt_rva=int(_OW.ORDER_VT_CREATE_AREA_DEF), size=int(_OW.ORDER_SIZE_CREATE_AREA_DEF),
        canexec_rva=int(_OW.ORDER_CANEXEC_CREATE_AREA_DEF), info=info, seconds=seconds,
        prepare=_prepare, after_ok=lambda res: _verify_order_created(g, my_tag, grp, before_cnt, res),
    )


def edit_area_defense_states(
    g: Any, orders_group: Any, order_id: int, state_ids: Sequence[int], *,
    replace: bool = True, mode: Optional[str] = None, tag: Optional[str] = None,
    dry_run: bool = False, seconds: float = 2.0, cmdwin_mod: Any = None,
) -> Dict[str, Any]:
    """整表替换或逐州反选（toggle）区域防卫订单的州列表（CEditAreaDefenseStateCommand）。

    PE 0x018D344F..0x018D34DC 实证：
      - `mode="replace"`（等价 `replace=True`, `+0x50=1`）：整表替换州列表（要求 `order_id > 0`）；
      - `mode="toggle"`（等价 `replace=False`, `+0x50=0`）：逐州反选开关（不在列表中则添加、已在列表中则移除；
        `order_id=0` 时引擎将自动创建新区域防卫订单）。
    """
    eff_mode = str(mode).strip().lower() if mode is not None else ("replace" if replace else "toggle")
    if eff_mode not in ("replace", "toggle"):
        return {"ok": False, "error": "mode must be 'replace' or 'toggle', got %r" % (mode,)}
    is_replace = eff_mode == "replace"
    try:
        oid = _parse_int(order_id)
    except (ValueError, TypeError) as exc:
        return {"ok": False, "error": "invalid order_id: %s" % exc}
    if (is_replace and oid <= 0) or (not is_replace and oid < 0):
        return {"ok": False, "error": "order_id must be > 0 for 'replace' or >= 0 for 'toggle'"}
    sids, s_err = _parse_pos_ints(state_ids, "state_ids", allow_empty=is_replace)
    if s_err or sids is None:
        return {"ok": False, "error": s_err}
    my_tag, grp, og_h, g_err = _resolve_group_and_handle(g, tag, orders_group)
    if g_err or grp is None or my_tag is None:
        return g_err or {"ok": False, "error": "orders_group not found"}
    info: Dict[str, Any] = {
        "ok": True, "command": "CEditAreaDefenseStateCommand", "tag": my_tag,
        "group": grp.get("name"), "orders_group_handle": hex(og_h), "order_id": oid,
        "state_ids": sids, "replace": is_replace, "mode": eff_mode, "dry_run": bool(dry_run),
    }
    if dry_run:
        return info

    def _prepare(aux: List[int]) -> List[Tuple[int, str, Any]]:
        sp, sc, alloc_ptr = _alloc_arr(g, cmdwin_mod, sids, "i")
        if sp:
            aux.append(sp)
        return [(0x28, "<Q", og_h), (0x30, "<i", oid)] + _pdx_arr_fields(0x38, sp, sc, alloc_ptr) + [(0x50, "<B", 1 if is_replace else 0)]

    def _verify(res: Dict[str, Any]) -> None:
        if oid <= 0:
            return
        st_after = _read_area_def_order_state(g, grp.get("ptr"), oid)
        if st_after is not None:
            res["verified"] = {
                "states_after": st_after["states"],
                "matched": (set(st_after["states"]) == set(sids)) if is_replace else None,
            }

    return _dispatch_order_cmd(
        g, cmdwin_mod, vt_rva=int(_OW.ORDER_VT_EDIT_AREA_DEF), size=int(_OW.ORDER_SIZE_EDIT_AREA_DEF),
        canexec_rva=int(_OW.ORDER_CANEXEC_EDIT_AREA_DEF), info=info, seconds=seconds,
        prepare=_prepare, after_ok=_verify,
    )


def set_area_defense_setting(
    g: Any, orders_group: Any, order_id: int, flag_mask: int, enabled: bool, *,
    tag: Optional[str] = None, dry_run: bool = False, seconds: float = 2.0, cmdwin_mod: Any = None,
) -> Dict[str, Any]:
    """切换区域防卫订单单项设置开关位（CSetAreaDefenseSettingCommand）。"""
    try:
        oid = _parse_int(order_id)
        mask = _parse_int(flag_mask) & 0xFFFF
    except (ValueError, TypeError) as exc:
        return {"ok": False, "error": "invalid order_id/flag_mask: %s" % exc}
    if oid <= 0 or mask == 0:
        return {"ok": False, "error": "order_id must be > 0 and flag_mask must be a non-zero 16-bit bitmask"}
    my_tag, grp, og_h, g_err = _resolve_group_and_handle(g, tag, orders_group)
    if g_err or grp is None or my_tag is None:
        return g_err or {"ok": False, "error": "orders_group not found"}
    info: Dict[str, Any] = {
        "ok": True, "command": "CSetAreaDefenseSettingCommand", "tag": my_tag,
        "group": grp.get("name"), "orders_group_handle": hex(og_h), "order_id": oid,
        "flag_mask": hex(mask), "enabled": bool(enabled), "dry_run": bool(dry_run),
    }
    if dry_run:
        return info

    def _verify(res: Dict[str, Any]) -> None:
        st_after = _read_area_def_order_state(g, grp.get("ptr"), oid)
        if st_after is not None:
            f_after = st_after["flags"]
            matched = bool((f_after & mask) == mask) if enabled else bool((f_after & mask) == 0)
            res["verified"] = {"flags_after": hex(f_after), "matched": matched}

    return _dispatch_order_cmd(
        g, cmdwin_mod, vt_rva=int(_OW.ORDER_VT_SET_AREA_DEF_FLAG), size=int(_OW.ORDER_SIZE_SET_AREA_DEF_FLAG),
        canexec_rva=int(_OW.ORDER_CANEXEC_SET_AREA_DEF_FLAG), info=info, seconds=seconds,
        prepare=lambda _aux: [(0x28, "<Q", og_h), (0x30, "<i", oid), (0x34, "<H", mask), (0x36, "<B", 1 if enabled else 0)],
        after_ok=_verify,
    )
