# -*- coding: utf-8 -*-
"""跨海海运增援（`CTransportUnitCommand`）L1 纯净组合服务。

经 PE 1.19.5.0 静态反汇编实证（ctor `0x13F8300` / subobj `CUnitNavalMoveAction` ctor `0x12C1850` /
CanExecute `0x14022D0 -> 0x12C2F20` / Execute `0x13FE2C0 -> 0x12C2AA0`）：
  - `CTransportUnitCommand`（size = `0x58`）：
    * `+0x00`: vtable (`INVASION_VT_TRANSPORT_UNIT`)
    * `+0x28`: 内嵌 `CUnitNavalMoveAction` vtable (`INVASION_VT_UNIT_NAVAL_MOVE_ACT`)
    * `+0x30`: `u32` action token (`INVASION_UNIT_NAVAL_MOVE_TOKEN = 0x3649`)
    * `+0x38`: `u64` unit_handle（`CArmy` 句柄 `{type, id}`）
    * `+0x40`: `i32` target_province（目的地港口省 ID；非敌对且含海军基地，除非 `force_move=1`）
    * `+0x44`: `i32` source_province（出发港/起运省 ID，须 != target_province）
    * `+0x48`: `u8`  force_move（默认 `0`：正常港口间跨海海运增援）
    * `+0x50`: `u64` clear_unit_handle（非零时 Execute 先清空该师既有移动路径）
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from engine_abi.command import dispatch_command

from ._abi_offsets import build_base_init_bytes, load_scalars, resolve_command_spec, resolve_country

_SUBOBJ_VT_OFF = 0x28
_SUBOBJ_TOKEN_OFF = 0x30
_UNIT_HANDLE_OFF = 0x38
_TARGET_PROV_OFF = 0x40
_SOURCE_PROV_OFF = 0x44
_FORCE_MOVE_OFF = 0x48
_CLEAR_HANDLE_OFF = 0x50


def _parse_int(raw: Any) -> int:
    if isinstance(raw, bool):
        raise ValueError("bool 不可作为整数/句柄: %r" % (raw,))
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


def _unpack_handle(h: int) -> List[int]:
    v = int(h or 0)
    return [v & 0xFFFFFFFF, (v >> 32) & 0xFFFFFFFF]


def _resolve_division_entry(
    game: Any,
    raw_div: Any,
    sc: Dict[str, int],
    *,
    default_source: Optional[int] = None,
) -> Tuple[Optional[Tuple[int, int]], Optional[str]]:
    """把单个师引用（指针/句柄/[type,id]）解析为 `(packed_handle, source_province_id)`。"""
    proc = getattr(game, "p", None)
    if isinstance(raw_div, (list, tuple)) and len(raw_div) == 2:
        h = _pack_handle(raw_div)
        if not h:
            return None, "无效师句柄: %r" % (raw_div,)
        if default_source is None or default_source <= 0:
            return None, "传入纯句柄时必须显式提供正整数 source_province"
        return (h, int(default_source)), None

    try:
        val = _parse_int(raw_div)
    except (ValueError, TypeError) as exc:
        return None, "无效师标识 %r: %s" % (raw_div, exc)
    if val <= 0:
        return None, "师指针/句柄必须为正值: %r" % (raw_div,)

    # 优先将 > 0x10000 且指向活体 CArmy 的地址解为 ptr 并读取句柄与当前省
    if proc is not None and val > 0x10000 and (val >> 32) < 0x10000:
        try:
            h_off = int(sc["ORDER_CARMY_HANDLE"])
            handle = int(proc.u64(val + h_off))
            if handle > 0:
                src = default_source
                if src is None:
                    prov_ptr = int(proc.u64(val + int(sc["ORDER_CARMY_PROVINCE"])))
                    if prov_ptr > 0x10000:
                        src = int(proc.i32(prov_ptr + int(sc["PROV_ID"])))
                if src is None or src <= 0:
                    return None, "无法从师 %#x 读取当前省份，请显式传入 source_province" % val
                return (handle, int(src)), None
        except (OSError, ValueError, TypeError, OverflowError):
            return None, "读取师 %#x 属性失败，请显式传入 source_province 与句柄" % val

    if default_source is None or default_source <= 0:
        return None, "无法推断师 %#x 的起运省，请显式传入 source_province" % val
    return (val & 0xFFFFFFFFFFFFFFFF, int(default_source)), None


def _collect_group_divisions(game: Any, orders_group: Any, tag: str) -> List[Any]:
    if not hasattr(game, "divisions"):
        return []
    want = str(orders_group).strip().lower()
    raw = game.divisions(tag, limit=500)
    rows = (raw.get("divisions") or []) if isinstance(raw, dict) else list(raw or [])
    matched: List[Any] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        og = str(row.get("orders_group") or row.get("army") or "").strip().lower()
        if og and og == want and row.get("ptr"):
            matched.append(row["ptr"])
    return matched


def build_transport_unit_fields(
    base_addr: int,
    *,
    unit_handle: int,
    source_province: int,
    target_province: int,
    subobj_vt_rva: int,
    token_id: int,
    force_move: bool = False,
    clear_existing: bool = True,
) -> List[Tuple[int, str, Any]]:
    """装配 `CTransportUnitCommand`（size=0x58）全部字节字段。"""
    uh = int(unit_handle) & 0xFFFFFFFFFFFFFFFF
    sp = int(source_province)
    tp = int(target_province)
    if uh == 0:
        raise ValueError("unit_handle must be non-zero")
    if sp <= 0 or tp <= 0:
        raise ValueError("source_province and target_province must be positive integers")
    if sp == tp:
        raise ValueError("source_province and target_province must be different")
    return [
        (_SUBOBJ_VT_OFF, "<Q", int(base_addr) + int(subobj_vt_rva)),
        (_SUBOBJ_TOKEN_OFF, "<I", int(token_id) & 0xFFFFFFFF),
        (_UNIT_HANDLE_OFF, "<Q", uh),
        (_TARGET_PROV_OFF, "<i", tp),
        (_SOURCE_PROV_OFF, "<i", sp),
        (_FORCE_MOVE_OFF, "<B", 1 if force_move else 0),
        (_CLEAR_HANDLE_OFF, "<Q", uh if clear_existing else 0),
    ]


def _parse_transport_provinces(
    target_province: Any,
    source_province: Any,
) -> Tuple[Optional[int], Optional[int], Optional[str]]:
    try:
        tgt_p = _parse_int(target_province)
    except (ValueError, TypeError) as exc:
        return None, None, "invalid target_province: %s" % exc
    if tgt_p <= 0:
        return None, None, "target_province must be a positive integer"
    if source_province is None:
        return tgt_p, None, None
    try:
        src_p = _parse_int(source_province)
    except (ValueError, TypeError) as exc:
        return None, None, "invalid source_province: %s" % exc
    if src_p <= 0:
        return None, None, "source_province must be a positive integer"
    return tgt_p, src_p, None


def _resolve_division_batch(
    game: Any,
    div_list: Sequence[Any],
    sc: Dict[str, int],
    src_p: Optional[int],
    tgt_p: int,
) -> Tuple[List[Tuple[int, int]], List[str]]:
    resolved: List[Tuple[int, int]] = []
    errors: List[str] = []
    for item in div_list:
        pair, err = _resolve_division_entry(game, item, sc, default_source=src_p)
        if err or pair is None:
            errors.append(err or "unknown division error")
            continue
        if pair[1] == tgt_p:
            errors.append("师句柄 %s 已位于目标省 %d" % (_unpack_handle(pair[0]), tgt_p))
            continue
        resolved.append(pair)
    return resolved, errors


def transport_units(
    game: Any,
    target_province: int,
    *,
    divisions: Optional[Sequence[Any]] = None,
    orders_group: Any = None,
    source_province: Optional[int] = None,
    force_move: bool = False,
    clear_existing: bool = True,
    tag: Optional[str] = None,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """下达跨海海运增援命令（逐师构造并校验 `CTransportUnitCommand`）。"""
    tgt_p, src_p, p_err = _parse_transport_provinces(target_province, source_province)
    if p_err or tgt_p is None:
        return {"ok": False, "error": p_err or "invalid province"}

    _co, tag_u = resolve_country(game, tag)
    div_list = list(divisions or ())
    if not div_list and orders_group is not None:
        div_list = _collect_group_divisions(game, orders_group, tag_u)
    if not div_list:
        return {
            "ok": False,
            "tag": tag_u,
            "blocked_by": "no_divisions",
            "error": "必须提供非空 divisions 列表或包含师的 orders_group",
        }

    sc = load_scalars(game)
    spec = resolve_command_spec(game, "CTransportUnitCommand", "INVASION_TRANSPORT_UNIT", scalars=sc)
    resolved, errors = _resolve_division_batch(game, div_list, sc, src_p, tgt_p)
    if not resolved:
        return {
            "ok": False,
            "tag": tag_u,
            "target_province": tgt_p,
            "error": "; ".join(errors) if errors else "无有效可海运师",
            "errors": errors,
        }

    sub_vt_rva = int(sc["INVASION_VT_UNIT_NAVAL_MOVE_ACT"])
    tok_id = int(sc["INVASION_UNIT_NAVAL_MOVE_TOKEN"])
    base_addr = int(getattr(getattr(game, "p", None), "base", 0) or 0)
    base_init = build_base_init_bytes(spec.size)
    results: List[Dict[str, Any]] = []
    for uh, sp in resolved:
        fields = build_transport_unit_fields(
            base_addr,
            unit_handle=uh,
            source_province=sp,
            target_province=tgt_p,
            subobj_vt_rva=sub_vt_rva,
            token_id=tok_id,
            force_move=force_move,
            clear_existing=clear_existing,
        )
        results.append(
            dispatch_command(
                game,
                spec,
                field_writes=fields,
                base_init=base_init,
                dry_run=bool(dry_run),
                backend=backend,
                extra_meta={
                    "tag": tag_u,
                    "unit_handle": _unpack_handle(uh),
                    "source_province": sp,
                    "target_province": tgt_p,
                },
            )
        )

    ok_count = sum(1 for r in results if r.get("ok"))
    return {
        "ok": ok_count > 0 and ok_count == len(results),
        "tag": tag_u,
        "command": "CTransportUnitCommand",
        "target_province": tgt_p,
        "dry_run": bool(dry_run),
        "requested": len(div_list),
        "dispatched": len(results),
        "succeeded": ok_count,
        "skipped_errors": errors,
        "results": results,
    }
