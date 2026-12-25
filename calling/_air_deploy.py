# -*- coding: utf-8 -*-
"""PE 1.19.5.0 CDeployAirWingCommand 新建空军联队封装。

经 PE 反汇编、WriteMembers (0x11FC090 / 0x1098C60)、Clone (0x11D5430 / 0x31A9A0) 与
1941.06 USA 活档实写验真（NY 机场 wings 2->3, planes 70->170）：
  - `+0x00`: vtable (`AIR_VT_DEPLOY`)
  - `+0x28`: `tag_id` (`i32`)
  - `+0x2C`: `exile_tag_id` (`i32`，0 = 部署本国联队)
  - `+0x30`: `airbase_handle` (`u64` `{65, id}`)
  - `+0x38..+0x77`: 嵌入 `CEquipmentWingRequest`（`+0x38` 虚表 `AIR_VT_DEPLOY_EQ_REQ`、
    `+0x40` `CPdxArray<{CEquipmentVariant*, u64 0, i64 amount_fp}>` (stride 0x18)、
    `+0x58` `CPdxArray<{CEquipmentVariant*, i64 amount_fp}>` (stride 0x10)、
    `+0x70` `u8 include_zero`）
  - `+0x78`: `u8 has_request`（新建联队必须置 1；否则当 `+0x80 == 0` 时引擎 CanExecute 会在 `+0x5A8` 空指针崩溃）
  - `+0x80`: 源联队指针（新建时为 0）
  - `+0x88`: 可选源联队池句柄（0）
  - `+0x90`: 可选目标集团军句柄（0）
"""
from __future__ import annotations

import struct
from typing import Any, Dict, List, Optional, Tuple

import offsets_win as _OW

_FIXED_SCALE = 100000


def _parse_int_ptr(raw: Any) -> int:
    if raw is None:
        return 0
    if isinstance(raw, int):
        return raw
    s = str(raw).strip()
    return int(s, 16) if s.lower().startswith("0x") else int(s)


def _resolve_airbase(
    g: Any,
    tag: str,
    state_id: Optional[int],
    airbase_handle: Optional[int],
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    bs = g.airbases(tag) if hasattr(g, "airbases") else []
    rows = bs.get("airbases") if isinstance(bs, dict) else bs
    if not rows:
        return None, "no airbases found for %s" % tag
    if airbase_handle is not None:
        want = int(airbase_handle)
        hit = next((b for b in rows if int(b.get("packed_handle") or 0) == want), None)
        return (hit, None) if hit else (None, "airbase handle %#x not found" % want)
    if state_id is not None:
        hit = next((b for b in rows if int(b.get("state_id") or -1) == int(state_id)), None)
        return (hit, None) if hit else (None, "no airbase in state %s for %s" % (state_id, tag))
    return max(rows, key=lambda b: int(b.get("free_capacity") or 0)), None


def _resolve_variant(
    g: Any,
    tag: str,
    equipment: Optional[str],
    variant_ptr: Any,
    amount: int,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    sp = g.equipment_stockpile(tag) if hasattr(g, "equipment_stockpile") else {}
    rows = sp.get("stockpile") if isinstance(sp, dict) else []
    if variant_ptr is not None:
        want = _parse_int_ptr(variant_ptr)
        hit = next((r for r in rows if _parse_int_ptr(r.get("variant_ptr")) == want), None)
        return (hit, None) if hit is not None else ({"equipment": equipment or "custom", "variant_ptr": hex(want)}, None)
    if not equipment:
        return None, "equipment or variant_ptr is required"
    cands = [r for r in rows if str(r.get("equipment") or "") == str(equipment) and float(r.get("count") or 0) >= amount]
    if not cands:
        avail = [(r.get("equipment"), r.get("count")) for r in rows if str(r.get("equipment") or "") == str(equipment)]
        return None, "insufficient stock for %s (need %d, have %s)" % (equipment, amount, avail)
    return max(cands, key=lambda r: float(r.get("count") or 0)), None


def build_deploy_fields(
    base_addr: int,
    *,
    tag_id: int,
    exile_tag_id: int = 0,
    airbase_handle: int,
    req_totals_ptr: int,
    req_variants_ptr: int,
    req_vt_rva: int,
    alloc_rva: int,
) -> List[Tuple[int, str, Any]]:
    """装配 CDeployAirWingCommand（size=0xA8）字段表；强制 +0x78=1 防空指针崩溃。"""
    if not req_totals_ptr or not req_variants_ptr:
        raise ValueError("request arrays must be non-zero to avoid engine NULL deref / empty sum")
    alloc_ptr = int(base_addr) + int(alloc_rva)
    return [
        (0x28, "<i", int(tag_id)),
        (0x2C, "<i", int(exile_tag_id)),
        (0x30, "<Q", int(airbase_handle) & 0xFFFFFFFFFFFFFFFF),
        (0x38, "<Q", int(base_addr) + int(req_vt_rva)),
        (0x40, "<Q", int(req_totals_ptr)),
        (0x48, "<i", 1),
        (0x4C, "<i", 1),
        (0x50, "<Q", alloc_ptr),
        (0x58, "<Q", int(req_variants_ptr)),
        (0x60, "<i", 1),
        (0x64, "<i", 1),
        (0x68, "<Q", alloc_ptr),
        (0x70, "<B", 0),
        (0x78, "<B", 1),
        (0x80, "<Q", 0),
        (0x88, "<Q", 0),
        (0x90, "<Q", 0),
        (0x98, "<Q", 0),
        (0xA0, "<B", 0),
    ]


def _read_std_err(p: Any, err_buf: int) -> str:
    try:
        ln = int(p.u64(err_buf + 0x10))
        cap = int(p.u64(err_buf + 0x18))
        if 0 < ln < 512:
            sptr = int(p.u64(err_buf)) if cap > 15 else err_buf
            return p.read(sptr, ln).decode("utf-8", errors="replace")
    except (OSError, ValueError, TypeError):
        return ""
    return ""


def _precheck(
    g: Any,
    tag: Optional[str],
    state_id: Optional[int],
    airbase_handle: Optional[int],
    equipment: Optional[str],
    variant_ptr: Any,
    amount: int,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    if amount <= 0:
        return None, {"ok": False, "error": "invalid amount=%s" % amount}
    co = g._c(tag)
    my_tag = str(co.tag)
    base_row, b_err = _resolve_airbase(g, my_tag, state_id, airbase_handle)
    if b_err or base_row is None:
        return None, {"ok": False, "blocked_by": "invalid_airbase", "error": b_err}
    free_cap = int(base_row.get("free_capacity") or 0)
    if free_cap < amount:
        return None, {"ok": False, "blocked_by": "airbase_full", "error": "state %s free capacity %d < %d" % (base_row.get("state_id"), free_cap, amount)}
    var_row, v_err = _resolve_variant(g, my_tag, equipment, variant_ptr, amount)
    if v_err or var_row is None:
        return None, {"ok": False, "blocked_by": "invalid_variant", "error": v_err}
    return {
        "tag": my_tag,
        "tag_id": int(co.tag_id),
        "base_row": base_row,
        "ab_h": int(base_row["packed_handle"]),
        "var_row": var_row,
        "vp": _parse_int_ptr(var_row.get("variant_ptr")),
    }, None


def deploy_air_wing(
    g: Any,
    tag: Optional[str] = None,
    *,
    state_id: Optional[int] = None,
    airbase_handle: Optional[int] = None,
    equipment: Optional[str] = None,
    variant_ptr: Any = None,
    amount: int = 100,
    exile_tag_id: int = 0,
    dry_run: bool = False,
    wait: float = 4.0,
    cmdwin_mod: Any = None,
) -> Dict[str, Any]:
    """从库存新建空军联队并部署至指定机场（CDeployAirWingCommand）。"""
    amt = int(amount)
    ctx, err = _precheck(g, tag, state_id, airbase_handle, equipment, variant_ptr, amt)
    if err or ctx is None:
        return err or {"ok": False, "error": "precheck failed"}
    info: Dict[str, Any] = {
        "ok": True,
        "tag": ctx["tag"],
        "state_id": ctx["base_row"].get("state_id"),
        "airbase_handle": hex(ctx["ab_h"]),
        "equipment": ctx["var_row"].get("equipment"),
        "variant_ptr": hex(ctx["vp"]),
        "amount": amt,
        "dry_run": bool(dry_run),
        "command": "CDeployAirWingCommand",
    }
    if dry_run:
        return info
    if cmdwin_mod is None:
        raise RuntimeError("cmdwin_mod is required for live CDeployAirWingCommand execution")

    own = getattr(g, "_inj", None) is None
    if own:
        g.attach()
    totals_buf = 0
    variants_buf = 0
    cmd = 0
    err_buf = 0
    enqueued = False
    try:
        amt_fp = amt * _FIXED_SCALE
        totals_buf = cmdwin_mod.alloc(g, 0x18)
        g.p.write(totals_buf, struct.pack("<QQq", ctx["vp"], 0, amt_fp))
        variants_buf = cmdwin_mod.alloc(g, 0x10)
        g.p.write(variants_buf, struct.pack("<Qq", ctx["vp"], amt_fp))
        fields = build_deploy_fields(
            g.p.base,
            tag_id=ctx["tag_id"],
            exile_tag_id=exile_tag_id,
            airbase_handle=ctx["ab_h"],
            req_totals_ptr=totals_buf,
            req_variants_ptr=variants_buf,
            req_vt_rva=int(_OW.AIR_VT_DEPLOY_EQ_REQ),
            alloc_rva=int(_OW.G_DEFAULT_ALLOC),
        )
        cmd = cmdwin_mod.build_by_vt(g, int(_OW.AIR_VT_DEPLOY), int(_OW.AIR_SIZE_DEPLOY), fields)
        err_buf = cmdwin_mod.alloc(g, 0x20)
        g.p.write(err_buf, b"\x00" * 16 + struct.pack("<QQ", 0, 15))
        can_ok = bool(g.call(g.p.base + int(_OW.AIR_CANEXEC_DEPLOY), (cmd, err_buf), absolute=True, force=True) & 0xFF)
        info["cmd_ptr"] = hex(cmd)
        info["can_execute"] = can_ok
        if not can_ok:
            info["ok"] = False
            info["error"] = _read_std_err(g.p, err_buf) or "CDeployAirWingCommand::CanExecute refused"
            return info
        before_cnt = int(ctx["base_row"].get("wing_count") or 0)
        before_planes = int(ctx["base_row"].get("current_planes") or 0)
        posted = cmdwin_mod.post_drained(g, cmd, seconds=min(2.5, float(wait)))
        info["posted"] = posted
        ok_post = bool(posted.get("posted") if isinstance(posted, dict) else posted)
        enqueued = ok_post
        after_row, _ = _resolve_airbase(g, ctx["tag"], None, ctx["ab_h"])
        after_cnt = int(after_row.get("wing_count") or 0) if after_row else before_cnt
        after_planes = int(after_row.get("current_planes") or 0) if after_row else before_planes
        info["wing_count_before"] = before_cnt
        info["wing_count_after"] = after_cnt
        info["planes_before"] = before_planes
        info["planes_after"] = after_planes
        info["ok"] = ok_post and after_cnt > before_cnt
        return info
    finally:
        _free_fn = getattr(cmdwin_mod, "free", None)
        if callable(_free_fn):
            to_free = [err_buf]
            if not enqueued:
                to_free.extend([cmd, variants_buf, totals_buf])
            for _ptr in to_free:
                if _ptr:
                    try:
                        _free_fn(g, _ptr)
                    except Exception:
                        continue
        if own:
            g.detach()
