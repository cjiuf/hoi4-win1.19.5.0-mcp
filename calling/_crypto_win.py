# -*- coding: utf-8 -*-
"""密码破译（La Résistance CCryptology）Windows PE 1.19.5.0 只读与原生命令叶子模块。

全部结构体偏移与命令虚表/尺寸/CanExecute 均源自 `offsets_win` 单一真源（登记于
`engine_abi/spec/defaults_1.19.5.0.json`），零裸 RVA 字面量、零跨层循环依赖：
  - `CCountry + CO_INTELLIGENCE_AGENCY -> CIntelligenceAgency + INTEL_AG_CRYPTO -> CCryptology*`
  - `CStartStopDecryptionCommand`（启动/停止破译目标国密码）
  - `CActivateActiveDecryptionBonuses`（激活已破译目标国的破译加成）
  - `CHideDecryptionCommand`（隐藏破译条目）
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple


def _heap_ptr(addr: int) -> bool:
    return 0x10000 < int(addr or 0) < 0x7F0000000000


def _load_tag_helpers(g: Any) -> Tuple[List[str], Dict[str, int], Dict[int, int]]:
    g._load_tags()
    tags = list(getattr(g, "_tags", None) or [])
    raw_t2i = getattr(g, "_tag2idx", None)
    if isinstance(raw_t2i, dict):
        t2i = {int(k): int(v) for k, v in raw_t2i.items()}
    elif isinstance(raw_t2i, (list, tuple)):
        t2i = {i: int(v) for i, v in enumerate(raw_t2i)}
    else:
        t2i = {}
    tag_to_id: Dict[str, int] = {}
    for tid, t in enumerate(tags):
        if t and t != "---":
            tag_to_id[str(t).upper()] = tid
    return tags, tag_to_id, t2i


def _resolve_country_ptr(g: Any, tag: Optional[str]) -> Tuple[str, int, int]:
    tags, tag_to_id, t2i = _load_tag_helpers(g)
    tag_u = str(tag or g.player_tag()).upper()
    if tag_u not in tag_to_id:
        raise ValueError("未知国家标签: %s" % tag_u)
    tid = tag_to_id[tag_u]
    ptrs = g.country_ptrs()
    ci = t2i.get(tid, -1)
    if not (0 <= ci < len(ptrs)):
        raise ValueError("国家索引无效: %s (tid=%d)" % (tag_u, tid))
    cptr = int(ptrs[ci])
    if not _heap_ptr(cptr):
        raise ValueError("国家对象指针无效: %s" % tag_u)
    return tag_u, tid, cptr


def _resolve_target_tid(g: Any, target_tag: str) -> Tuple[str, int]:
    _tags, tag_to_id, _t2i = _load_tag_helpers(g)
    tgt_u = str(target_tag or "").upper()
    if tgt_u not in tag_to_id:
        raise ValueError("未知目标国家标签: %s" % tgt_u)
    return tgt_u, tag_to_id[tgt_u]


def _read_decryption_entry(
    p: Any,
    entry_ptr: int,
    ow: Any,
    tags: List[str],
) -> Dict[str, Any]:
    target_tid = int(p.i32(entry_ptr + ow.CRYPTO_ST_TARGET_TAG))
    target_tag = tags[target_tid] if 0 <= target_tid < len(tags) else None
    activated_days = int(p.i32(entry_ptr + ow.CRYPTO_ST_ACTIVATED_DAYS))
    bonus_active = bool(p.u8(entry_ptr + ow.CRYPTO_ST_BONUS_ACTIVE))
    hidden = bool(p.u8(entry_ptr + ow.CRYPTO_ST_HIDDEN))
    is_decrypting = bool(p.u8(entry_ptr + ow.CRYPTO_ST_IS_DECRYPTING))
    progress_raw = int(p.u64(entry_ptr + ow.CRYPTO_ST_PROGRESS_RAW))
    return {
        "ptr": hex(entry_ptr),
        "target_tag_id": target_tid,
        "target_tag": target_tag,
        "is_decrypting": is_decrypting,
        "hidden": hidden,
        "bonus_active": bonus_active,
        "activated_days": None if activated_days < 0 else activated_days,
        "activated_days_raw": activated_days,
        "progress_raw": progress_raw,
    }


def cryptology_status(g: Any, tag: Optional[str] = None, *, ow_mod: Any = None) -> Dict[str, Any]:
    """只读读取指定国家的 `CCryptology` 部门状态与全部目标国破译条目。"""
    if ow_mod is None:
        import offsets_win as ow_mod
    ow = ow_mod
    p = g.p
    tags, _tag_to_id, _t2i = _load_tag_helpers(g)
    tag_u, tid, cptr = _resolve_country_ptr(g, tag)
    agency = int(p.u64(cptr + ow.CO_INTELLIGENCE_AGENCY))
    if not _heap_ptr(agency) or not bool(p.u8(agency + ow.INTEL_AG_CREATED)):
        return {
            "ok": True,
            "tag": tag_u,
            "tag_id": tid,
            "agency_created": False,
            "crypto_ptr": None,
            "department_active": False,
            "count": 0,
            "entries": [],
        }
    crypto = int(p.u64(agency + ow.INTEL_AG_CRYPTO))
    if not _heap_ptr(crypto):
        return {
            "ok": True,
            "tag": tag_u,
            "tag_id": tid,
            "agency_created": True,
            "crypto_ptr": None,
            "department_active": False,
            "count": 0,
            "entries": [],
        }
    dept_active = bool(p.u8(crypto + ow.CRYPTO_DEPT_ACTIVE))
    arr_ptr = int(p.u64(crypto + ow.CRYPTO_STATES_DATA))
    count = int(p.i32(crypto + ow.CRYPTO_STATES_COUNT))
    entries: List[Dict[str, Any]] = []
    if _heap_ptr(arr_ptr) and 0 < count <= 512:
        stride = int(ow.CRYPTO_STATE_STRIDE)
        for i in range(count):
            ep = arr_ptr + i * stride
            entries.append(_read_decryption_entry(p, ep, ow, tags))
    return {
        "ok": True,
        "tag": tag_u,
        "tag_id": tid,
        "agency_created": True,
        "agency_ptr": hex(agency),
        "crypto_ptr": hex(crypto),
        "department_active": dept_active,
        "count": len(entries),
        "entries": entries,
    }


def _exec_crypto_cmd(
    g: Any,
    cmd_name: str,
    vt_rva: int,
    size: int,
    canexec_rva: int,
    fields: List[Tuple[int, str, Any]],
    *,
    tag_u: str,
    target_u: str,
    cmdwin_mod: Any,
    dry_run: bool,
) -> Dict[str, Any]:
    if cmdwin_mod is None:
        raise RuntimeError("cmdwin_mod is required for %s" % cmd_name)
    cmd = cmdwin_mod.build_by_vt(g, vt_rva, size, fields)
    enqueued = False
    try:
        can_ok = bool(cmdwin_mod.can_exec(g, cmd, canexec_rva))
        base_res: Dict[str, Any] = {
            "ok": can_ok,
            "command": cmd_name,
            "tag": tag_u,
            "target_tag": target_u,
            "cmd_ptr": hex(cmd),
            "can_execute": can_ok,
            "dry_run": bool(dry_run),
        }
        if dry_run or not can_ok:
            return base_res
        cmdwin_mod.attach_fake_vtable(g, cmd, vt_rva)
        posted = cmdwin_mod.post_drained(g, cmd)
        enqueued = bool(posted.get("posted") if isinstance(posted, dict) else posted)
        base_res["posted"] = posted
        base_res["ok"] = enqueued
        return base_res
    finally:
        free_fn = getattr(cmdwin_mod, "free", None)
        if cmd and not enqueued and callable(free_fn):
            try:
                free_fn(g, cmd)
            except (OSError, RuntimeError, ValueError, TypeError) as exc:
                base_res["free_warning"] = str(exc)


def set_decryption(
    g: Any,
    target_tag: str,
    *,
    start: bool = True,
    tag: Optional[str] = None,
    cmdwin_mod: Any = None,
    ow_mod: Any = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """启动（`start=True`）或停止（`start=False`）破译目标国密码（`CStartStopDecryptionCommand`）。"""
    if ow_mod is None:
        import offsets_win as ow_mod
    ow = ow_mod
    tag_u, owner_tid, _cptr = _resolve_country_ptr(g, tag)
    tgt_u, target_tid = _resolve_target_tid(g, target_tag)
    fields: List[Tuple[int, str, Any]] = [
        (ow.CRYPTO_CMD_OFF_OWNER, "<i", owner_tid),
        (ow.CRYPTO_CMD_OFF_TARGET, "<i", target_tid),
        (ow.CRYPTO_CMD_OFF_START, "<B", 1 if start else 0),
    ]
    res = _exec_crypto_cmd(
        g,
        "CStartStopDecryptionCommand",
        ow.CRYPTO_VT_START_STOP,
        ow.CRYPTO_SIZE_START_STOP,
        ow.CRYPTO_CANEXEC_START_STOP,
        fields,
        tag_u=tag_u,
        target_u=tgt_u,
        cmdwin_mod=cmdwin_mod,
        dry_run=dry_run,
    )
    res["start"] = bool(start)
    return res


def activate_decryption_bonus(
    g: Any,
    target_tag: str,
    *,
    tag: Optional[str] = None,
    cmdwin_mod: Any = None,
    ow_mod: Any = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """激活已破译目标国的破译加成（`CActivateActiveDecryptionBonuses`）。"""
    if ow_mod is None:
        import offsets_win as ow_mod
    ow = ow_mod
    tag_u, owner_tid, _cptr = _resolve_country_ptr(g, tag)
    tgt_u, target_tid = _resolve_target_tid(g, target_tag)
    fields: List[Tuple[int, str, Any]] = [
        (ow.CRYPTO_CMD_OFF_OWNER, "<i", owner_tid),
        (ow.CRYPTO_CMD_OFF_TARGET, "<i", target_tid),
    ]
    return _exec_crypto_cmd(
        g,
        "CActivateActiveDecryptionBonuses",
        ow.CRYPTO_VT_ACTIVATE,
        ow.CRYPTO_SIZE_ACTIVATE,
        ow.CRYPTO_CANEXEC_ACTIVATE,
        fields,
        tag_u=tag_u,
        target_u=tgt_u,
        cmdwin_mod=cmdwin_mod,
        dry_run=dry_run,
    )


def hide_decryption(
    g: Any,
    target_tag: str,
    *,
    tag: Optional[str] = None,
    cmdwin_mod: Any = None,
    ow_mod: Any = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """隐藏目标国的密码破译条目（`CHideDecryptionCommand`）。"""
    if ow_mod is None:
        import offsets_win as ow_mod
    ow = ow_mod
    tag_u, owner_tid, _cptr = _resolve_country_ptr(g, tag)
    tgt_u, target_tid = _resolve_target_tid(g, target_tag)
    fields: List[Tuple[int, str, Any]] = [
        (ow.CRYPTO_CMD_OFF_OWNER, "<i", owner_tid),
        (ow.CRYPTO_CMD_OFF_TARGET, "<i", target_tid),
    ]
    return _exec_crypto_cmd(
        g,
        "CHideDecryptionCommand",
        ow.CRYPTO_VT_HIDE,
        ow.CRYPTO_SIZE_HIDE,
        ow.CRYPTO_CANEXEC_HIDE,
        fields,
        tag_u=tag_u,
        target_u=tgt_u,
        cmdwin_mod=cmdwin_mod,
        dry_run=dry_run,
    )
