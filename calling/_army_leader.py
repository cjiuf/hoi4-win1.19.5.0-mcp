# -*- coding: utf-8 -*-
"""PE 1.19.5.0 CSetArmyLeaderCommand 安全封装（绕开 ctor 解引用指针崩溃）。

经磁盘 PE 静态反汇编实证（ctor 0x18CB9C0, dtor 0xE22190,
CanExecute 0x18E0540, Execute 0x18DB330）：
  - `vt_rva = ARMY_VT_SET_LEADER`, `size = ARMY_SIZE_SET_LEADER` (0x40)
  - `+0x28`: `u64 leader_handle`（0 = 卸任将领）
  - `+0x30`: `u64 orders_group_handle`
  - `+0x38`: `u8 flag`（默认 0）
原版 `ctor` 期待 `(CArmyLeader*, COrdersGroup*, u8)` 并直接读 `[rdx+8]` / `[rdi+8]`，
传入 packed handle 会崩在 `0x18CB9DD`。本模块改用 `build_by_vt` 直接写入句柄并先走 `CanExecute`。
"""
from __future__ import annotations

import struct
from typing import Any, Dict, List, Optional, Tuple

import offsets_win as _OW


def _parse_ptr(raw: Any) -> int:
    if raw is None:
        return 0
    if isinstance(raw, int):
        return raw
    s = str(raw).strip()
    return int(s, 16) if s.lower().startswith("0x") else int(s)


def _pack_handle(raw: Any) -> int:
    if raw is None:
        return 0
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        return (int(raw[0]) & 0xFFFFFFFF) | ((int(raw[1]) & 0xFFFFFFFF) << 32)
    return _parse_ptr(raw) & 0xFFFFFFFFFFFFFFFF


def build_set_leader_fields(
    *,
    leader_handle: int,
    orders_group_handle: int,
    flag: int = 0,
) -> List[Tuple[int, str, Any]]:
    """装配 CSetArmyLeaderCommand（size=0x40）字段表；严格要求集团军句柄非零。"""
    og_h = int(orders_group_handle) & 0xFFFFFFFFFFFFFFFF
    ld_h = int(leader_handle) & 0xFFFFFFFFFFFFFFFF
    if og_h == 0:
        raise ValueError("orders_group_handle must be non-zero")
    return [
        (0x28, "<Q", ld_h),
        (0x30, "<Q", og_h),
        (0x38, "<B", 1 if flag else 0),
    ]


def _resolve_group(g: Any, tag: Optional[str], orders_group: Any) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    ogs = g.order_groups(tag) if hasattr(g, "order_groups") else {}
    rows = ogs.get("groups") if isinstance(ogs, dict) else (ogs or [])
    if not rows:
        return None, "no order_groups found for %s" % tag
    if isinstance(orders_group, (list, tuple)) and len(orders_group) == 2:
        want_h = _pack_handle(orders_group)
        hit = next((r for r in rows if _pack_handle(r.get("handle")) == want_h), None)
        return (hit, None) if hit else (None, "order_group handle %r not found" % (orders_group,))
    if isinstance(orders_group, str) and not orders_group.strip().lower().startswith("0x") and not orders_group.strip().isdigit():
        q = orders_group.strip()
        hit = next((r for r in rows if str(r.get("name") or "") == q), None)
        if not hit:
            ql = q.lower()
            hit = next((r for r in rows if str(r.get("name") or "").strip().lower() == ql), None)
        return (hit, None) if hit else (None, "order_group %r not found" % (orders_group,))
    want_ptr = _parse_ptr(orders_group)
    hit = next((r for r in rows if _parse_ptr(r.get("ptr")) == want_ptr or _pack_handle(r.get("handle")) == want_ptr), None)
    return (hit, None) if hit else (None, "order_group %r not found" % (orders_group,))


def _resolve_leader(g: Any, tag: Optional[str], leader: Any) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if leader is None or leader == 0 or str(leader).strip() == "":
        return {"name": None, "leader_ptr": None, "leader_handle": 0}, None
    gens = g.generals(tag) if hasattr(g, "generals") else []
    rows = gens.get("generals") if isinstance(gens, dict) else (gens or [])
    if isinstance(leader, str) and not leader.strip().lower().startswith("0x"):
        q = leader.strip()
        hit = next((r for r in rows if r.get("key") == q or r.get("name") == q), None)
        if not hit:
            return None, "leader %r not found" % (leader,)
    else:
        want = _parse_ptr(leader)
        hit = next((r for r in rows if _parse_ptr(r.get("leader_ptr")) == want), None)
        if not hit:
            return None, "leader ptr %#x not found" % want
    lp = _parse_ptr(hit.get("leader_ptr"))
    if not lp:
        return None, "leader %r has empty leader_ptr" % (hit.get("name"),)
    lh = int(hit["leader_handle"]) if hit.get("leader_handle") is not None else struct.unpack("<Q", g.p.read(lp + 0x08, 8))[0]
    return {"name": hit.get("name"), "key": hit.get("key"), "leader_ptr": hex(lp), "leader_handle": int(lh)}, None


def _verify_leader_applied(after_grp: Optional[Dict[str, Any]], expected_ld: Dict[str, Any]) -> bool:
    """优先按 leader_ptr 权威比对任命/卸任结果，缺失 leader_ptr 字段时再回退姓名比对。"""
    if not isinstance(after_grp, dict):
        return False
    want_ptr = expected_ld.get("leader_ptr")
    if "leader_ptr" in after_grp:
        after_ptr = after_grp.get("leader_ptr")
        if want_ptr is None:
            return not after_ptr
        return _parse_ptr(after_ptr) == _parse_ptr(want_ptr)
    return after_grp.get("leader") == expected_ld.get("name")


def set_army_leader(
    g: Any,
    tag: Optional[str] = None,
    *,
    orders_group: Any = None,
    leader: Any = None,
    flag: int = 0,
    dry_run: bool = False,
    seconds: float = 2.0,
    cmdwin_mod: Any = None,
) -> Dict[str, Any]:
    """安全给指定集团军任命或卸任将领（绕开 ctor 指针解引用崩溃）。"""
    co = g._c(tag)
    my_tag = str(co.tag)
    grp, g_err = _resolve_group(g, my_tag, orders_group)
    if g_err or grp is None:
        return {"ok": False, "blocked_by": "invalid_orders_group", "error": g_err or "orders_group not found"}
    og_h = _pack_handle(grp.get("handle"))
    if not og_h:
        return {"ok": False, "blocked_by": "invalid_orders_group", "error": "group %r has empty handle" % grp.get("name")}
    ld, l_err = _resolve_leader(g, my_tag, leader)
    if l_err or ld is None:
        return {"ok": False, "blocked_by": "invalid_leader", "error": l_err or "leader not found"}
    ld_h = int(ld["leader_handle"])
    info: Dict[str, Any] = {
        "ok": True,
        "tag": my_tag,
        "group": grp.get("name"),
        "orders_group_handle": hex(og_h),
        "leader": ld.get("name"),
        "leader_ptr": ld.get("leader_ptr"),
        "leader_handle": hex(ld_h),
        "dry_run": bool(dry_run),
        "command": "CSetArmyLeaderCommand",
    }
    if dry_run:
        return info
    if cmdwin_mod is None:
        raise RuntimeError("cmdwin_mod is required for live CSetArmyLeaderCommand execution")
    own = getattr(g, "_inj", None) is None
    if own:
        g.attach()
    cmd = 0
    enqueued = False
    try:
        fields = build_set_leader_fields(leader_handle=ld_h, orders_group_handle=og_h, flag=flag)
        cmd = cmdwin_mod.build_by_vt(g, int(_OW.ARMY_VT_SET_LEADER), int(_OW.ARMY_SIZE_SET_LEADER), fields)
        can_ok = bool(g.call(g.p.base + int(_OW.ARMY_CANEXEC_SET_LEADER), (cmd, 0), absolute=True, force=True) & 0xFF)
        info["cmd_ptr"] = hex(cmd)
        info["can_execute"] = can_ok
        if not can_ok:
            info["ok"] = False
            info["error"] = "CSetArmyLeaderCommand::CanExecute refused"
            return info
        posted = cmdwin_mod.post_drained(g, cmd, seconds=min(2.5, float(seconds)))
        info["posted"] = posted
        ok_post = bool(posted.get("posted") if isinstance(posted, dict) else posted)
        enqueued = ok_post
        after_grp, _ = _resolve_group(g, my_tag, grp.get("ptr") or grp.get("handle"))
        info["leader_after"] = after_grp.get("leader") if after_grp else None
        info["leader_ptr_after"] = after_grp.get("leader_ptr") if after_grp else None
        info["ok"] = ok_post and _verify_leader_applied(after_grp, ld)
        return info
    finally:
        _free_fn = getattr(cmdwin_mod, "free", None)
        if cmd and not enqueued and callable(_free_fn):
            try:
                _free_fn(g, cmd)
            except Exception:
                info.setdefault("free_warning", "failed to free rejected cmd")
        if own:
            g.detach()
