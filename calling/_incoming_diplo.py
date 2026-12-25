# -*- coding: utf-8 -*-
"""PE 1.19.5.0 待决外交提议读取与 CIncomingDiplomaticActionActingCommand 封装。

经 PE 反汇编（CanExecute 0x11F08A0、Execute 0x11E1530 -> 0x15AF6C0 ->
CDiplomaticAction::Execute 0x1189420）与活档（1941.11 USA）实证：
  - `CCountry + CO_INCOMING_DIPLO_QUEUE` -> `CIncomingDiplomacyQueue*`
  - 队列内嵌 `CPdxArray<CIncomingDiplomaticAction*>`（data=+0x08, cap=+0x10, count=+0x14）
  - 项布局：handle=`+0x08 (u64)`，action=`+0x18 (CDiplomaticAction*)`
  - 动作布局：vtable=`+0x00`，token=`+0x08 (i32)`，sender=`+0x18 (i32)`，recipient=`+0x1C (i32)`
  - 命令布局（size=0x40）：`+0x28 tag_id (i32)`、`+0x2C handle (u64)`、
    `+0x34 decision (i32)`、`+0x38 process_ai_response (u8)`
  - 决策枚举铁证（0x1189A78）：
    * `1` = `DECLINE`（bHasResponse=1, bAccepted=0）
    * `2` = `ACCEPT`（bHasResponse=1, bAccepted=1）
"""
from __future__ import annotations

import struct
from typing import Any, Dict, List, Optional, Tuple

import offsets_win as _OW

_VT_TO_CLASS = {
    int(_OW.DIPLO_INCOMING_VT_MIL_ACCESS): "CMilitaryAccessAction",
    int(_OW.DIPLO_INCOMING_VT_NON_AGGRESSION): "CNonAggressionPactAction",
    int(_OW.DIPLO_INCOMING_VT_LEND_LEASE): "CLendLeaseAction",
    int(_OW.DIPLO_INCOMING_VT_OFFER_JOIN_FACTION): "COfferJoinFactionAction",
    int(_OW.DIPLO_INCOMING_VT_DOCKING_RIGHTS): "CDockingRightsAction",
}

_MAX_QUEUE_ITEMS = 256


def parse_handle(raw: Any) -> int:
    """将十六进制字符串或整数规范化为 64 位无符号句柄。"""
    if isinstance(raw, int):
        return raw & 0xFFFFFFFFFFFFFFFF
    s = str(raw).strip()
    if not s:
        raise ValueError("incoming diplomatic action handle is empty")
    return (int(s, 16) if s.lower().startswith("0x") else int(s)) & 0xFFFFFFFFFFFFFFFF


def parse_decision(decision: Any) -> Tuple[int, str]:
    """解析决策枚举，严格区分 1=decline / 2=accept。"""
    decline_val = int(_OW.DIPLO_DECISION_DECLINE)
    accept_val = int(_OW.DIPLO_DECISION_ACCEPT)
    if isinstance(decision, bool):
        raise ValueError("bool is ambiguous for diplomatic decision; pass 'accept'/'decline' or 2/1")
    if isinstance(decision, int):
        if decision == decline_val:
            return decline_val, "decline"
        if decision == accept_val:
            return accept_val, "accept"
        raise ValueError("invalid decision=%r (expected %d=decline or %d=accept)" % (decision, decline_val, accept_val))
    key = str(decision or "").strip().lower()
    if key in ("decline", "reject", "refuse", "no", "deny"):
        return decline_val, "decline"
    if key in ("accept", "approve", "yes", "agree", "ok"):
        return accept_val, "accept"
    raise ValueError("invalid decision=%r (expected 'accept'/'decline' or 2/1)" % (decision,))


def _load_tag_table(g: Any) -> Tuple[List[Optional[str]], bool]:
    """优先读取 0-based `g._tags`（防 `g.tags()` 过滤空槽导致 tag_id 错位）。"""
    if hasattr(g, "_load_tags"):
        try:
            g._load_tags()
        except Exception:
            return _fallback_tags(g)
    raw_tags = getattr(g, "_tags", None)
    if isinstance(raw_tags, (list, tuple)) and raw_tags:
        return list(raw_tags), True
    return _fallback_tags(g)


def _fallback_tags(g: Any) -> Tuple[List[Optional[str]], bool]:
    if hasattr(g, "tags"):
        try:
            return list(g.tags() or ()), False
        except Exception:
            return [], False
    return [], False


def _tag_of(tags: List[Optional[str]], tag_id: int, zero_based: bool = True) -> str:
    if zero_based:
        if 0 <= tag_id < len(tags):
            val = tags[tag_id]
            if val and val != "---":
                return str(val)
        return "#%d" % tag_id
    if 1 <= tag_id <= len(tags):
        val = tags[tag_id - 1]
        if val and val != "---":
            return str(val)
    return "#%d" % tag_id


def _read_rtti_name(p: Any, base: int, vt_rva: int) -> str:
    known = _VT_TO_CLASS.get(vt_rva)
    if known:
        return known
    try:
        col = struct.unpack("<Q", p.read(base + vt_rva - 8, 8))[0]
        if not col:
            return "UnknownAction_%x" % vt_rva
        td_rva = struct.unpack("<i", p.read(col + 12, 4))[0]
        raw = p.read(base + td_rva + 16, 64).split(b"\x00")[0]
        name = raw.decode("ascii", "ignore")
        if name.startswith(".?AV") and "@@" in name:
            return name[4:].split("@@")[0].split("@")[0]
        return name or ("UnknownAction_%x" % vt_rva)
    except (OSError, struct.error, ValueError, TypeError):
        return "UnknownAction_%x" % vt_rva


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


def build_incoming_action_fields(
    *,
    tag_id: int,
    handle: int,
    decision: int,
    process_ai_response: bool = False,
) -> List[Tuple[int, str, Any]]:
    """装配 CIncomingDiplomaticActionActingCommand（size=0x40）字段表。"""
    dec_code, _ = parse_decision(decision)
    h = parse_handle(handle)
    if int(tag_id) <= 0:
        raise ValueError("invalid tag_id=%r" % (tag_id,))
    if h == 0:
        raise ValueError("incoming diplomatic action handle must be non-zero")
    return [
        (0x28, "<i", int(tag_id)),
        (0x2C, "<Q", h),
        (0x34, "<i", dec_code),
        (0x38, "<B", 1 if process_ai_response else 0),
    ]


def list_incoming_diplomatic_actions(g: Any, tag: Optional[str] = None) -> Dict[str, Any]:
    """纯只读 0 注入：列出指定国家待决的他国外交提议队列。"""
    co = g._c(tag)
    p = g.p
    base = int(p.base)
    q_ptr = struct.unpack("<Q", p.read(int(co.ptr) + int(_OW.CO_INCOMING_DIPLO_QUEUE), 8))[0]
    if not q_ptr:
        return {"ok": True, "tag": str(co.tag), "count": 0, "actions": []}
    arr_data = struct.unpack("<Q", p.read(q_ptr + int(_OW.DIPLO_INCOMING_Q_DATA), 8))[0]
    arr_cap, arr_cnt = struct.unpack("<ii", p.read(q_ptr + int(_OW.DIPLO_INCOMING_Q_CAP), 8))
    if not arr_data or arr_cnt <= 0:
        return {"ok": True, "tag": str(co.tag), "count": 0, "actions": []}
    tags, zero_based = _load_tag_table(g)
    n = min(int(arr_cnt), _MAX_QUEUE_ITEMS)
    raw_ptrs = struct.unpack("<%dQ" % n, p.read(arr_data, 8 * n))
    items: List[Dict[str, Any]] = []
    for item_ptr in raw_ptrs:
        if not item_ptr:
            continue
        handle = struct.unpack("<Q", p.read(item_ptr + int(_OW.DIPLO_INCOMING_ITEM_HANDLE), 8))[0]
        act_ptr = struct.unpack("<Q", p.read(item_ptr + int(_OW.DIPLO_INCOMING_ITEM_ACTION), 8))[0]
        if not act_ptr:
            continue
        vt_abs = struct.unpack("<Q", p.read(act_ptr, 8))[0]
        vt_rva = int(vt_abs - base)
        token = struct.unpack("<i", p.read(act_ptr + int(_OW.DIPLO_ACTION_TOKEN), 4))[0]
        sender_id = struct.unpack("<i", p.read(act_ptr + int(_OW.DIPLO_ACTION_SENDER), 4))[0]
        recip_id = struct.unpack("<i", p.read(act_ptr + int(_OW.DIPLO_ACTION_RECIPIENT), 4))[0]
        items.append({
            "handle": hex(handle),
            "action_ptr": hex(act_ptr),
            "action_token": token,
            "action_class": _read_rtti_name(p, base, vt_rva),
            "vt_rva": hex(vt_rva),
            "sender": _tag_of(tags, sender_id, zero_based=zero_based),
            "sender_id": sender_id,
            "recipient": _tag_of(tags, recip_id, zero_based=zero_based),
            "recipient_id": recip_id,
        })
    return {
        "ok": True,
        "tag": str(co.tag),
        "queue_ptr": hex(q_ptr),
        "capacity": int(arr_cap),
        "count": len(items),
        "actions": items,
    }


def _find_pending(g: Any, tag: Optional[str], handle: int) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    listing = list_incoming_diplomatic_actions(g, tag=tag)
    want = hex(handle)
    hit = next((a for a in listing["actions"] if str(a.get("handle", "")).lower() == want.lower()), None)
    return hit, listing


def respond_incoming_diplomatic_action(
    g: Any,
    handle: Any,
    decision: Any,
    tag: Optional[str] = None,
    *,
    process_ai_response: bool = False,
    dry_run: bool = False,
    seconds: float = 2.0,
    cmdwin_mod: Any = None,
) -> Dict[str, Any]:
    """响应待决外交提议（decision: 'accept'/2 或 'decline'/1）。"""
    dec_code, dec_label = parse_decision(decision)
    h = parse_handle(handle)
    co = g._c(tag)
    hit, listing = _find_pending(g, co.tag, h)
    if hit is None:
        return {
            "ok": False,
            "blocked_by": "handle_not_found",
            "tag": str(co.tag),
            "handle": hex(h),
            "decision": dec_label,
            "decision_code": dec_code,
            "error": "incoming diplomatic action %s not found in %s queue (count=%d)" % (
                hex(h), co.tag, listing["count"]
            ),
        }
    info: Dict[str, Any] = {
        "ok": True,
        "tag": str(co.tag),
        "handle": hex(h),
        "decision": dec_label,
        "decision_code": dec_code,
        "target_action": hit,
        "dry_run": bool(dry_run),
        "command": "CIncomingDiplomaticActionActingCommand",
    }
    if dry_run:
        return info
    if cmdwin_mod is None:
        raise RuntimeError("cmdwin_mod is required for live CIncomingDiplomaticActionActingCommand execution")
    own = g._inj is None
    if own:
        g.attach()
    cmd = 0
    err_buf = 0
    enqueued = False
    try:
        fields = build_incoming_action_fields(
            tag_id=int(co.tag_id),
            handle=h,
            decision=dec_code,
            process_ai_response=process_ai_response,
        )
        cmd = cmdwin_mod.build_by_vt(
            g, int(_OW.DIPLO_VT_INCOMING_ACT), int(_OW.DIPLO_SIZE_INCOMING_ACT), fields
        )
        err_buf = cmdwin_mod.alloc(g, 0x20)
        g.p.write(err_buf, b"\x00" * 16 + struct.pack("<QQ", 0, 15))
        can_ok = bool(
            g.call(g.p.base + int(_OW.DIPLO_CANEXEC_INCOMING_ACT), (cmd, err_buf), absolute=True, force=True) & 0xFF
        )
        info["cmd_ptr"] = hex(cmd)
        info["can_execute"] = can_ok
        if not can_ok:
            info["ok"] = False
            info["error"] = _read_std_err(g.p, err_buf) or "CIncomingDiplomaticActionActingCommand::CanExecute refused"
            return info
        posted = cmdwin_mod.post_drained(g, cmd, seconds=min(2.5, float(seconds)))
        info["posted"] = posted
        ok_post = bool(posted.get("posted") if isinstance(posted, dict) else posted)
        enqueued = ok_post
        after_hit, after_listing = _find_pending(g, co.tag, h)
        info["removed_from_queue"] = after_hit is None
        info["queue_count_before"] = listing["count"]
        info["queue_count_after"] = after_listing["count"]
        info["ok"] = ok_post and (after_hit is None)
        return info
    finally:
        _free_fn = getattr(cmdwin_mod, "free", None)
        if callable(_free_fn):
            for _ptr in (err_buf, (cmd if not enqueued else 0)):
                if _ptr:
                    try:
                        _free_fn(g, _ptr)
                    except Exception:
                        continue
        if own:
            g.detach()
