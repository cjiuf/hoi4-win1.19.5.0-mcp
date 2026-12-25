# -*- coding: utf-8 -*-
"""PE 1.19.5.0 扩展外交动作封装：占领区移交/接管与志愿军派遣。

经 PE 反汇编（Clone / dtor / WriteMembers）实证：
  - `CAskForStateControlAction`（size=0x90）：`+0x78` 嵌入 `CPdxArray<i32>`（state_id 列表）
  - `CGiveStateControlAction`（size=0x90）：`+0x78` 嵌入 `CPdxArray<i32>`（state_id 列表）
  - `CSendVolunteerAction`（size=0xB8）：`+0x78` 嵌入 `CPdxArray<u64>`（unit/division 句柄列表）、
    `+0xB0` 为 `u8 send_air_volunteers`
"""
from __future__ import annotations

import struct
from typing import Any, Dict, List, Optional, Sequence

import offsets_win as _OW

_STATE_CONTROL_SPECS = {
    "ask": (
        "CAskForStateControlAction",
        int(_OW.DIPLO_ACT_ASK_STATE_CONTROL_VT),
        int(_OW.DIPLO_ACT_ASK_STATE_CONTROL_CTOR),
        int(_OW.DIPLO_ACT_ASK_STATE_CONTROL_SIZE),
    ),
    "give": (
        "CGiveStateControlAction",
        int(_OW.DIPLO_ACT_GIVE_STATE_CONTROL_VT),
        int(_OW.DIPLO_ACT_GIVE_STATE_CONTROL_CTOR),
        int(_OW.DIPLO_ACT_GIVE_STATE_CONTROL_SIZE),
    ),
}


def _parse_int_list(raw: Sequence[Any], *, label: str) -> List[int]:
    if not raw:
        raise ValueError("%s must be a non-empty sequence" % label)
    out: List[int] = []
    for item in raw:
        if isinstance(item, bool):
            raise ValueError("invalid %s entry: %r" % (label, item))
        if isinstance(item, int):
            out.append(item)
        else:
            s = str(item).strip()
            out.append(int(s, 16) if s.lower().startswith("0x") else int(s))
    return out


def _free_unposted(cmdwin_mod: Any, g: Any, ptrs: Sequence[int]) -> None:
    """仅在命令未入队时安全释放游戏堆指针（避免 UAF 与内存泄漏）。"""
    free_fn = getattr(cmdwin_mod, "free", None)
    if not callable(free_fn):
        return
    for ptr in ptrs:
        if ptr:
            try:
                free_fn(g, ptr)
            except Exception:
                continue


def _wrap_and_submit(
    g: Any,
    cmdwin_mod: Any,
    act_ptr: int,
    vt_rva: int,
    from_id: int,
    *,
    dry_run: bool,
    seconds: float,
    meta: Dict[str, Any],
    extra_ptrs: Sequence[int] = (),
) -> Dict[str, Any]:
    p = g.p
    cmd = cmdwin_mod.alloc(g, 0x30)
    enqueued = False
    try:
        blob = bytearray(0x30)
        struct.pack_into("<Q", blob, 0x00, p.base + int(_OW.CMD_VT_DIPLO_CMD))
        struct.pack_into("<i", blob, 0x08, -1)
        struct.pack_into("<i", blob, 0x24, int(from_id))
        struct.pack_into("<Q", blob, 0x28, int(act_ptr))
        p.write(cmd, bytes(blob))
        cmdwin_mod.fake_vtable(g, vt_rva, size=0x230)
        cmdwin_mod.attach_fake_vtable(g, act_ptr, vt_rva)
        cmdwin_mod.attach_fake_vtable(g, cmd, int(_OW.CMD_VT_DIPLO_CMD))
        can_ok = bool(cmdwin_mod.can_exec(g, cmd, int(_OW.CMD_FN_DIPLO_VALIDATE)))
        out = dict(meta)
        out.update({"act": hex(act_ptr), "cmd": hex(cmd), "can_execute": can_ok, "dry_run": bool(dry_run)})
        if dry_run or not can_ok:
            out["ok"] = can_ok if dry_run else False
            if not can_ok:
                out["error"] = "CDiplomaticActionCommand::CanExecute refused (%s)" % meta.get("class")
            return out
        drained = cmdwin_mod.post_drained(g, cmd, seconds=min(2.5, float(seconds)))
        out["posted"] = drained.get("posted")
        out["drained"] = drained.get("drained")
        enqueued = bool(drained.get("posted"))
        out["ok"] = enqueued
        return out
    finally:
        if not enqueued:
            _free_unposted(cmdwin_mod, g, [cmd, *extra_ptrs, act_ptr])


def send_state_control_action(
    g: Any,
    kind: str,
    target_tag: str,
    state_ids: Sequence[int],
    tag: Optional[str] = None,
    *,
    force: bool = True,
    dry_run: bool = False,
    seconds: float = 2.0,
    cmdwin_mod: Any = None,
) -> Dict[str, Any]:
    """发起请求控州（kind='ask'）或移交控州（kind='give'）。"""
    k = str(kind or "").strip().lower()
    if k not in _STATE_CONTROL_SPECS:
        return {"ok": False, "error": "kind must be 'ask' or 'give', got %r" % (kind,)}
    try:
        sids = _parse_int_list(state_ids, label="state_ids")
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if any(s <= 0 for s in sids):
        return {"ok": False, "error": "all state_ids must be positive integers"}
    src = g._c(tag)
    tgt = g.country(str(target_tag).strip().upper())
    cls_name, vt_rva, ctor_rva, size = _STATE_CONTROL_SPECS[k]
    meta = {
        "ok": True,
        "action": "%s_state_control" % k,
        "class": cls_name,
        "from_tag": str(src.tag),
        "target_tag": str(tgt.tag),
        "state_ids": sids,
        "dry_run": bool(dry_run),
    }
    if dry_run:
        return meta
    if cmdwin_mod is None:
        raise RuntimeError("cmdwin_mod is required for live %s execution" % cls_name)
    own = getattr(g, "_inj", None) is None
    if own:
        g.attach()
    act = 0
    buf = 0
    handed_off = False
    try:
        p = g.p
        act = cmdwin_mod.alloc(g, size)
        p.write(act, b"\x00" * size)
        g.call(p.base + ctor_rva, (act,), absolute=True, force=True)
        p.write(act + 0x14, struct.pack("<iiii", src.tag_id, src.tag_id, tgt.tag_id, tgt.tag_id))
        if force:
            p.write(act + int(_OW.CMD_DECLARE_WAR_FLAG_OFF), b"\x01")
        buf = cmdwin_mod.alloc(g, 4 * len(sids))
        p.write(buf, struct.pack("<%di" % len(sids), *sids))
        alloc_ptr = p.base + int(_OW.G_DEFAULT_ALLOC)
        p.write(act + 0x78, struct.pack("<QiiQ", buf, len(sids), len(sids), alloc_ptr))
        handed_off = True
        return _wrap_and_submit(
            g, cmdwin_mod, act, vt_rva, src.tag_id,
            dry_run=False, seconds=seconds, meta=meta, extra_ptrs=(buf,),
        )
    finally:
        if not handed_off:
            _free_unposted(cmdwin_mod, g, (buf, act))
        if own:
            g.detach()


def send_volunteer_action(
    g: Any,
    target_tag: str,
    division_handles: Sequence[Any],
    tag: Optional[str] = None,
    *,
    send_air_volunteers: bool = False,
    force: bool = True,
    dry_run: bool = False,
    seconds: float = 2.0,
    cmdwin_mod: Any = None,
) -> Dict[str, Any]:
    """向目标国家派遣志愿军（CSendVolunteerAction，+0x78 句柄数组，+0xB0 空军志愿标志）。"""
    try:
        handles = [h & 0xFFFFFFFFFFFFFFFF for h in _parse_int_list(division_handles, label="division_handles")]
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if any(h == 0 for h in handles):
        return {"ok": False, "error": "all division_handles must be non-zero"}
    src = g._c(tag)
    tgt = g.country(str(target_tag).strip().upper())
    vt_rva = int(_OW.DIPLO_ACT_SEND_VOLUNTEER_VT)
    ctor_rva = int(_OW.DIPLO_ACT_SEND_VOLUNTEER_CTOR)
    size = int(_OW.DIPLO_ACT_SEND_VOLUNTEER_SIZE)
    meta = {
        "ok": True,
        "action": "send_volunteer",
        "class": "CSendVolunteerAction",
        "from_tag": str(src.tag),
        "target_tag": str(tgt.tag),
        "division_handles": [hex(h) for h in handles],
        "send_air_volunteers": bool(send_air_volunteers),
        "dry_run": bool(dry_run),
    }
    if dry_run:
        return meta
    if cmdwin_mod is None:
        raise RuntimeError("cmdwin_mod is required for live CSendVolunteerAction execution")
    own = getattr(g, "_inj", None) is None
    if own:
        g.attach()
    act = 0
    buf = 0
    handed_off = False
    try:
        p = g.p
        act = cmdwin_mod.alloc(g, size)
        p.write(act, b"\x00" * size)
        g.call(p.base + ctor_rva, (act,), absolute=True, force=True)
        p.write(act + 0x14, struct.pack("<iiii", src.tag_id, src.tag_id, tgt.tag_id, tgt.tag_id))
        if force:
            p.write(act + int(_OW.CMD_DECLARE_WAR_FLAG_OFF), b"\x01")
        buf = cmdwin_mod.alloc(g, 8 * len(handles))
        p.write(buf, struct.pack("<%dQ" % len(handles), *handles))
        alloc_ptr = p.base + int(_OW.G_DEFAULT_ALLOC)
        p.write(act + 0x78, struct.pack("<QiiQ", buf, len(handles), len(handles), alloc_ptr))
        p.write(act + 0xB0, struct.pack("<B", 1 if send_air_volunteers else 0))
        handed_off = True
        return _wrap_and_submit(
            g, cmdwin_mod, act, vt_rva, src.tag_id,
            dry_run=False, seconds=seconds, meta=meta, extra_ptrs=(buf,),
        )
    finally:
        if not handed_off:
            _free_unposted(cmdwin_mod, g, (buf, act))
        if own:
            g.detach()
