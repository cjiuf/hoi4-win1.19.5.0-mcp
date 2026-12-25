# -*- coding: utf-8 -*-
"""海军指挥部（Naval HQ）与海军上将（CNavyLeader）L1 服务（拆自 navy_ext.py）。"""
from __future__ import annotations

import struct
from typing import Any, Dict, List, Optional, Tuple

from engine_abi.command import dispatch_command

from ._abi_offsets import (
    build_base_init_bytes,
    load_scalars,
    read_stdstring_safe,
    resolve_command_spec,
    resolve_country,
)

_PTR_MIN, _PTR_MAX = 0x10000, 0x7FFFFFFFFFFF


def is_valid_ptr(addr: int) -> bool:
    """校验是否为有效的 Windows x64 用户态堆指针。"""
    return _PTR_MIN < int(addr or 0) < _PTR_MAX


def parse_handle(ref: Any) -> Optional[Tuple[int, int]]:
    """解析 `[t, id]`、`(t, id)`、`{"type": t, "id": id}`、`'t:id'`、`'0x...'` 或 64 位打包句柄。

    显式拒绝 `bool` 与小于 `2^32` 的纯小整数（避免把列表索引 `0`/`1` 误拆成非法句柄 `(1, 0)`）。
    """
    if isinstance(ref, bool) or ref is None:
        return None
    if isinstance(ref, (list, tuple)) and len(ref) == 2:
        if isinstance(ref[0], bool) or isinstance(ref[1], bool):
            return None
        return int(ref[0]), int(ref[1])
    if isinstance(ref, dict) and "type" in ref and "id" in ref:
        return int(ref["type"]), int(ref["id"])
    if isinstance(ref, int):
        if ref >= (1 << 32):
            return ref & 0xFFFFFFFF, (ref >> 32) & 0xFFFFFFFF
        return None
    if isinstance(ref, str):
        s = ref.strip()
        if ":" in s:
            left, right = s.split(":", 1)
            if left.strip().isdigit() and right.strip().isdigit():
                return int(left.strip()), int(right.strip())
        if s.lower().startswith("0x"):
            try:
                val = int(s, 16)
            except ValueError:
                return None
            if val > 0:
                return val & 0xFFFFFFFF, (val >> 32) & 0xFFFFFFFF
        if s.isdigit():
            val = int(s)
            if val >= (1 << 32):
                return val & 0xFFFFFFFF, (val >> 32) & 0xFFFFFFFF
    return None


def pack_handle_bytes(h: Tuple[int, int]) -> bytes:
    """将 `(type, id)` 句柄元组打包为 8 字节小端二进制。"""
    return struct.pack("<ii", int(h[0]), int(h[1]))


def read_admirals(p: Any, country_ptr: int, sc: Dict[str, int]) -> List[Dict[str, Any]]:
    """只读枚举指定国家 `CCharacterManager` 下的全部海军上将（`CNavyLeader`）。"""
    ch_mgr = p.u64(country_ptr + sc["CO_SCIENTIST_POOL"])
    if not is_valid_ptr(ch_mgr):
        return []
    arr = p.u64(ch_mgr + sc["PROJECT_CHAR_LIST"])
    cnt = p.i32(ch_mgr + sc["PROJECT_CHAR_LIST"] + 0x0C)
    if not is_valid_ptr(arr) or not (0 < cnt <= 512):
        return []
    nl_off = sc["NHQ_CHAR_NAVY_LEADER"]
    nl_vt = p.base + sc["NHQ_VT_NAVY_LEADER"]
    out: List[Dict[str, Any]] = []
    for i in range(cnt):
        ch = p.u64(arr + i * sc["PROJECT_CHAR_STRIDE"])
        if not is_valid_ptr(ch):
            continue
        nl = p.u64(ch + nl_off)
        if not is_valid_ptr(nl) or p.u64(nl) != nl_vt:
            continue
        ht, hid = int(p.i32(nl + 8)), int(p.i32(nl + 0x0C))
        key = read_stdstring_safe(p, ch + sc["LEADER_CH_KEY"])
        name = read_stdstring_safe(p, ch + sc["LEADER_CH_NAME"])
        out.append({
            "handle": [ht, hid],
            "handle_str": f"{ht}:{hid}",
            "key": key,
            "name": name or key,
            "char_handle": [
                int(p.i32(nl + sc["NHQ_LEADER_CHAR_HANDLE"])),
                int(p.i32(nl + sc["NHQ_LEADER_CHAR_HANDLE"] + 4)),
            ],
        })
    return out


def list_naval_headquarters(game: Any, tag: Optional[str] = None) -> Dict[str, Any]:
    """只读枚举指定国家的海军指挥部对象列表与全部可用海军上将句柄。"""
    sc = load_scalars(game)
    country, eff_tag = resolve_country(game, tag)
    p = game.p
    hqs: List[Dict[str, Any]] = []
    col = p.u64(country.ptr + sc["NHQ_CO_COLLECTION"])
    if is_valid_ptr(col):
        arr = p.u64(col + sc["NHQ_COL_ITEMS"])
        cnt = p.i32(col + sc["NHQ_COL_ITEMS"] + 0x0C)
        item_vt = p.base + sc["NHQ_VT_ITEM"]
        stride = sc["NHQ_ITEM_STRIDE"]
        if is_valid_ptr(arr) and 0 < cnt <= 128:
            for i in range(cnt):
                ep = arr + i * stride
                if p.u64(ep) != item_vt:
                    continue
                ht = int(p.i32(ep + sc["NHQ_ITEM_HANDLE"]))
                hid = int(p.i32(ep + sc["NHQ_ITEM_HANDLE"] + 4))
                hqs.append({"index": i, "handle": [ht, hid], "handle_str": f"{ht}:{hid}"})
    admirals = read_admirals(p, country.ptr, sc)
    return {
        "ok": True,
        "tag": eff_tag,
        "hq_count": len(hqs),
        "headquarters": hqs,
        "admiral_count": len(admirals),
        "admirals": admirals,
    }


def match_admiral_handle(game: Any, admiral_ref: Any, tag: str) -> Tuple[int, int]:
    """按句柄、精确键名/姓名或唯一子串匹配海军上将句柄。"""
    parsed = parse_handle(admiral_ref)
    if parsed is not None:
        return parsed
    info = list_naval_headquarters(game, tag)
    needle = str(admiral_ref or "").strip().lower()
    if not needle:
        raise ValueError("海军上将引用不能为空")
    for adm in info["admirals"]:
        if adm["key"].lower() == needle or adm["name"].lower() == needle:
            return int(adm["handle"][0]), int(adm["handle"][1])
    hits = [a for a in info["admirals"] if needle in a["key"].lower() or needle in a["name"].lower()]
    if len(hits) == 1:
        return int(hits[0]["handle"][0]), int(hits[0]["handle"][1])
    raise ValueError(f"无法唯一匹配海军上将: {admiral_ref!r}")


def assign_admiral_to_hq(
    game: Any,
    hq: Any,
    admiral: Any,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """将海军上将分配到指定海军指挥部（`CAssignAdmiralToNavyHeadquarter`）。"""
    sc = load_scalars(game)
    _c, eff_tag = resolve_country(game, tag)
    hq_h = parse_handle(hq)
    if hq_h is None:
        raise ValueError(f"无效的海军指挥部句柄: {hq!r}")
    adm_h = match_admiral_handle(game, admiral, eff_tag)
    spec = resolve_command_spec(game, "CAssignAdmiralToNavyHeadquarter", "NHQ_ASSIGN", sc)
    return dispatch_command(
        game, spec,
        field_writes=[(0x28, "raw", pack_handle_bytes(hq_h)), (0x30, "raw", pack_handle_bytes(adm_h))],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        verify=lambda: {"hq_count": list_naval_headquarters(game, eff_tag).get("hq_count")},
        extra_meta={"tag": eff_tag, "hq_handle": list(hq_h), "admiral_handle": list(adm_h)},
    )


def remove_admiral_from_hq(
    game: Any,
    hq: Any,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """移除海军指挥部当前分配的海军上将（`CRemoveAdmiralFromNavyHeadquarter`）。"""
    sc = load_scalars(game)
    _c, eff_tag = resolve_country(game, tag)
    hq_h = parse_handle(hq)
    if hq_h is None:
        raise ValueError(f"无效的海军指挥部句柄: {hq!r}")
    spec = resolve_command_spec(game, "CRemoveAdmiralFromNavyHeadquarter", "NHQ_REMOVE", sc)
    return dispatch_command(
        game, spec,
        field_writes=[(0x28, "raw", pack_handle_bytes(hq_h))],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        verify=lambda: {"hq_count": list_naval_headquarters(game, eff_tag).get("hq_count")},
        extra_meta={"tag": eff_tag, "hq_handle": list(hq_h)},
    )
