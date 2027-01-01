# -*- coding: utf-8 -*-
"""密码破译（La Résistance CCryptology）L1 纯净组合服务。

全部偏移与命令虚表均由 `engine_abi/spec/{abi_spec.json,defaults_1.19.5.0.json}` 驱动，
通过 L0 `engine_abi.command.dispatch_command` 统一发令（零 `calling/` 依赖、零裸 RVA）：
  - `cryptology_status`: 0 注入读取本国破译部门状态与全部目标国破译条目；
  - `set_decryption`: `CStartStopDecryptionCommand` 启动/停止破译目标国密码；
  - `activate_decryption_bonus`: `CActivateActiveDecryptionBonuses` 激活破译加成；
  - `hide_decryption`: `CHideDecryptionCommand` 隐藏目标国破译条目。
"""
from __future__ import annotations

import struct
from typing import Any, Dict, List, Optional, Tuple

from engine_abi.command import dispatch_command

from ._abi_offsets import build_base_init_bytes, load_scalars, resolve_command_spec, resolve_country


def _heap_ptr(addr: int) -> bool:
    return 0x10000 < int(addr or 0) < 0x7F0000000000


def _load_tag_table(game: Any) -> Tuple[List[str], Dict[str, int]]:
    if hasattr(game, "_load_tags"):
        game._load_tags()
    tags = list(getattr(game, "_tags", None) or [])
    tag_to_id = {
        str(t).upper(): tid
        for tid, t in enumerate(tags)
        if t and t != "---"
    }
    return tags, tag_to_id


def _resolve_target_tag(game: Any, target_tag: str) -> Tuple[str, int]:
    tgt_u = str(target_tag or "").strip().upper()
    if not tgt_u:
        raise ValueError("target_tag 不能为空")
    _tags, tag_to_id = _load_tag_table(game)
    if tgt_u in tag_to_id:
        return tgt_u, tag_to_id[tgt_u]
    if hasattr(game, "country"):
        co = game.country(tgt_u)
        return str(co.tag).upper(), int(co.tag_id)
    raise ValueError("未知目标国家标签: %s" % tgt_u)


def _read_entry(proc: Any, entry_ptr: int, sc: Dict[str, int], tags: List[str]) -> Dict[str, Any]:
    target_tid = int(proc.i32(entry_ptr + int(sc["CRYPTO_ST_TARGET_TAG"])))
    target_tag = tags[target_tid] if 0 <= target_tid < len(tags) else None
    activated_days = int(proc.i32(entry_ptr + int(sc["CRYPTO_ST_ACTIVATED_DAYS"])))
    return {
        "ptr": hex(entry_ptr),
        "target_tag_id": target_tid,
        "target_tag": target_tag,
        "is_decrypting": bool(proc.u8(entry_ptr + int(sc["CRYPTO_ST_IS_DECRYPTING"]))),
        "hidden": bool(proc.u8(entry_ptr + int(sc["CRYPTO_ST_HIDDEN"]))),
        "bonus_active": bool(proc.u8(entry_ptr + int(sc["CRYPTO_ST_BONUS_ACTIVE"]))),
        "activated_days": None if activated_days < 0 else activated_days,
        "activated_days_raw": activated_days,
        "progress_raw": int(proc.u64(entry_ptr + int(sc["CRYPTO_ST_PROGRESS_RAW"]))),
    }


def cryptology_status(game: Any, tag: Optional[str] = None) -> Dict[str, Any]:
    """0 注入读取指定国家的 `CCryptology` 部门状态与目标国破译条目。"""
    proc = getattr(game, "p", None)
    if proc is None:
        return {"ok": False, "error": "no process handle", "entries": []}
    sc = load_scalars(game)
    tags, _ = _load_tag_table(game)
    co, tag_u = resolve_country(game, tag)
    cptr = int(co.ptr)
    tid = int(co.tag_id)
    agency = int(proc.u64(cptr + int(sc["CO_INTELLIGENCE_AGENCY"])))
    if not _heap_ptr(agency) or not bool(proc.u8(agency + int(sc["INTEL_AG_CREATED"]))):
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
    crypto = int(proc.u64(agency + int(sc["INTEL_AG_CRYPTO"])))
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
    dept_active = bool(proc.u8(crypto + int(sc["CRYPTO_DEPT_ACTIVE"])))
    arr_ptr = int(proc.u64(crypto + int(sc["CRYPTO_STATES_DATA"])))
    count = int(proc.i32(crypto + int(sc["CRYPTO_STATES_COUNT"])))
    entries: List[Dict[str, Any]] = []
    if _heap_ptr(arr_ptr) and 0 < count <= 512:
        stride = int(sc["CRYPTO_STATE_STRIDE"])
        raw = proc.try_read(arr_ptr, count * stride) if hasattr(proc, "try_read") else None
        if raw and len(raw) == count * stride:
            off_tgt, off_days = int(sc["CRYPTO_ST_TARGET_TAG"]), int(sc["CRYPTO_ST_ACTIVATED_DAYS"])
            off_dec, off_hid = int(sc["CRYPTO_ST_IS_DECRYPTING"]), int(sc["CRYPTO_ST_HIDDEN"])
            off_bon, off_prog = int(sc["CRYPTO_ST_BONUS_ACTIVE"]), int(sc["CRYPTO_ST_PROGRESS_RAW"])
            for i in range(count):
                base = i * stride
                target_tid = int(struct.unpack_from("<i", raw, base + off_tgt)[0])
                activated_days = int(struct.unpack_from("<i", raw, base + off_days)[0])
                entries.append({
                    "ptr": hex(arr_ptr + base),
                    "target_tag_id": target_tid,
                    "target_tag": tags[target_tid] if 0 <= target_tid < len(tags) else None,
                    "is_decrypting": bool(raw[base + off_dec]),
                    "hidden": bool(raw[base + off_hid]),
                    "bonus_active": bool(raw[base + off_bon]),
                    "activated_days": None if activated_days < 0 else activated_days,
                    "activated_days_raw": activated_days,
                    "progress_raw": int(struct.unpack_from("<Q", raw, base + off_prog)[0]),
                })
        else:
            for i in range(count):
                entries.append(_read_entry(proc, arr_ptr + i * stride, sc, tags))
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


def _dispatch_crypto_cmd(
    game: Any,
    *,
    cmd_class: str,
    prefix: str,
    target_tag: str,
    tag: Optional[str],
    extra_fields: Tuple[Tuple[int, str, Any], ...] = (),
    extra_meta: Optional[Dict[str, Any]] = None,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    sc = load_scalars(game)
    co, tag_u = resolve_country(game, tag)
    tgt_u, target_tid = _resolve_target_tag(game, target_tag)
    spec = resolve_command_spec(game, cmd_class, prefix, scalars=sc)
    fields: List[Tuple[int, str, Any]] = [
        (int(sc["CRYPTO_CMD_OFF_OWNER"]), "<i", int(co.tag_id)),
        (int(sc["CRYPTO_CMD_OFF_TARGET"]), "<i", int(target_tid)),
        *extra_fields,
    ]
    meta = {"tag": tag_u, "target_tag": tgt_u, **(extra_meta or {})}
    return dispatch_command(
        game,
        spec,
        field_writes=fields,
        base_init=build_base_init_bytes(spec.size),
        dry_run=bool(dry_run),
        backend=backend,
        extra_meta=meta,
    )


def set_decryption(
    game: Any,
    target_tag: str,
    *,
    start: bool = True,
    tag: Optional[str] = None,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """启动（`start=True`）或停止（`start=False`）破译目标国密码。"""
    sc = load_scalars(game)
    return _dispatch_crypto_cmd(
        game,
        cmd_class="CStartStopDecryptionCommand",
        prefix="CRYPTO_START_STOP",
        target_tag=target_tag,
        tag=tag,
        extra_fields=((int(sc["CRYPTO_CMD_OFF_START"]), "<B", 1 if start else 0),),
        extra_meta={"start": bool(start)},
        dry_run=dry_run,
        backend=backend,
    )


def activate_decryption_bonus(
    game: Any,
    target_tag: str,
    *,
    tag: Optional[str] = None,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """激活已破译目标国的破译加成（`CActivateActiveDecryptionBonuses`）。"""
    return _dispatch_crypto_cmd(
        game,
        cmd_class="CActivateActiveDecryptionBonuses",
        prefix="CRYPTO_ACTIVATE",
        target_tag=target_tag,
        tag=tag,
        dry_run=dry_run,
        backend=backend,
    )


def hide_decryption(
    game: Any,
    target_tag: str,
    *,
    tag: Optional[str] = None,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """隐藏目标国的密码破译条目（`CHideDecryptionCommand`）。"""
    return _dispatch_crypto_cmd(
        game,
        cmd_class="CHideDecryptionCommand",
        prefix="CRYPTO_HIDE",
        target_tag=target_tag,
        tag=tag,
        dry_run=dry_run,
        backend=backend,
    )
