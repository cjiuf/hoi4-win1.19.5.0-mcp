# -*- coding: utf-8 -*-
"""军工机构（MIO / `COrganisation`）读写与合规命令服务（L1 独立组合模块）。

能力清单：
  - 只读：`list_mios` 枚举本国全部 `COrganisation`，含 handle、key/icon/name、size、
    funds、points、auto_update、unlocked_traits（读取 `+0x140` MSVC 红黑树 `std::set<CTraitRef>`）、
    queued_traits、allowed_policies、current_policy 与完整模板特质列表。
  - 写操作（全部复用 `engine_abi.command.dispatch_command`，支持 `dry_run` +
    `CanExecute` + `attach_fake_vtable` + `post_drained` + 回读验真）：
    - `add_trait_to_queue` / `remove_trait_from_queue` / `move_trait_in_queue`
    - `attach_policy` / `set_auto_update`
"""
from __future__ import annotations

import struct
from typing import Any, Dict, List, Optional, Tuple

from engine_abi.command import dispatch_command

from ._abi_offsets import (
    build_base_init_bytes,
    find_game_dir,
    load_scalars,
    read_stdstring_safe,
    resolve_command_spec,
    resolve_country,
)
from ._mio_meta import (
    match_org as _match_org,
    match_policy as _match_policy,
    match_trait as _match_trait,
    parse_handle as _parse_handle,
    select_script_policy_keys,
)

_VALID_HANDLE_PTR_MIN = 0x10000
_VALID_HANDLE_PTR_MAX = 0x7FFFFFFFFFFF


def _is_valid_ptr(addr: int) -> bool:
    return _VALID_HANDLE_PTR_MIN < int(addr or 0) < _VALID_HANDLE_PTR_MAX


def _read_policy_catalog(
    game: Any,
    country: Any,
    sc: Dict[str, int],
    eff_tag: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """读取 `CProductionStatus+MIO_PS_POLICIES` 中的 `CPolicy*` 与脚本键配对。"""
    p = game.p
    ps_ptr = p.u64(country.ptr + sc["CO_PRODUCTION_STATUS"])
    if not _is_valid_ptr(ps_ptr):
        return []
    arr_off = sc["MIO_PS_POLICIES"]
    arr_ptr = p.u64(ps_ptr + arr_off)
    count = p.i32(ps_ptr + arr_off + 0x0C)
    if not _is_valid_ptr(arr_ptr) or not (0 < count <= 128):
        return []
    script_keys = select_script_policy_keys(find_game_dir(game), count, country_tag=eff_tag)
    mapped = script_keys is not None and len(script_keys) == count
    raw_ptrs = p.try_read(arr_ptr, count * 8) if hasattr(p, "try_read") else None
    pol_ptrs = (
        struct.unpack("<%dQ" % count, raw_ptrs)
        if raw_ptrs and len(raw_ptrs) == count * 8
        else [p.u64(arr_ptr + idx * 8) for idx in range(count)]
    )
    out: List[Dict[str, Any]] = []
    for idx, pol_ptr in enumerate(pol_ptrs):
        if not _is_valid_ptr(pol_ptr):
            continue
        tok = p.i32(pol_ptr + sc["MIO_POLICY_TOKEN"])
        key = script_keys[idx] if mapped and script_keys is not None else f"policy_{tok}"
        out.append({
            "token_id": int(tok),
            "key": key,
            "cost_pp": int(p.i32(pol_ptr + sc["MIO_POLICY_COST"])),
            "days": int(p.i32(pol_ptr + sc["MIO_POLICY_DAYS"])),
            "mapped_from_script": mapped,
        })
    return out


def _read_template_traits(p: Any, org_ptr: int, sc: Dict[str, int]) -> List[Dict[str, Any]]:
    """读取 `COrganisation+0x110` 模板中的全部特质定义（含 token_id / key / icon）。"""
    tpl_ptr = p.u64(org_ptr + sc["MIO_ORG_TEMPLATE"])
    if not _is_valid_ptr(tpl_ptr):
        return []
    t_off = sc["MIO_TPL_TRAITS"]
    arr_ptr = p.u64(tpl_ptr + t_off)
    count = p.i32(tpl_ptr + t_off + 0x0C)
    if not _is_valid_ptr(arr_ptr) or not (0 < count <= 128):
        return []
    stride = sc["MIO_TRAIT_STRIDE"]
    tok_off, key_off, icon_off = sc["MIO_TRAIT_TOKEN"], sc["MIO_TRAIT_KEY"], sc["MIO_TRAIT_ICON"]
    traits: List[Dict[str, Any]] = []
    for idx in range(count):
        base = arr_ptr + idx * stride
        traits.append({
            "token_id": int(p.i32(base + tok_off)),
            "key": read_stdstring_safe(p, base + key_off),
            "icon": read_stdstring_safe(p, base + icon_off),
        })
    return traits


def _read_unlocked_trait_tokens(p: Any, org_ptr: int, sc: Dict[str, int]) -> List[int]:
    """安全中序遍历 `COrganisation+MIO_ORG_UNLOCKED`（MSVC `std::set<CTraitRef>` 红黑树）提取已解锁特质 token。

    PE 1.19.5.0 `COrganisation::WriteMembers` (`0xE2A700..0xE2A783`) 实证节点布局：
      - `org + 0x140`: `_Myhead*`（哨兵头节点，`_Left = +0x00` 指向最小节点，`_Parent = +0x08` 指向根节点）
      - `org + 0x148`: `u64 _Mysize`
      - `node + 0x00`: `_Left*`，`+0x10`: `_Right*`，`+0x19`: `u8 _Isnil`（非 0 为哨兵）
      - `node + 0x20`: 16B `CTraitRef`（`+0x28` 为 `i32 token_id`）
    """
    u_off = sc.get("MIO_ORG_UNLOCKED")
    if not u_off:
        return []
    try:
        head = int(p.u64(org_ptr + u_off) or 0)
        size = int(p.u64(org_ptr + u_off + 8) or 0)
        if not _is_valid_ptr(head) or not (0 < size <= 128):
            return []
        root = int(p.u64(head + 0x08) or 0)
        if not _is_valid_ptr(root):
            return []
    except (OSError, ValueError, TypeError, KeyError):
        return []

    tokens: List[int] = []
    stack: List[int] = []
    visited = {head}
    cur = root
    limit = min(size * 4 + 16, 512)
    steps = 0
    try:
        while (cur or stack) and steps < limit and len(tokens) < size:
            steps += 1
            while _is_valid_ptr(cur) and cur not in visited and p.u8(cur + 0x19) == 0:
                visited.add(cur)
                stack.append(cur)
                cur = int(p.u64(cur) or 0)
            if not stack:
                break
            node = stack.pop()
            tok = int(p.i32(node + 0x28))
            if tok > 0:
                tokens.append(tok)
            cur = int(p.u64(node + 0x10) or 0)
    except (OSError, ValueError, TypeError, KeyError):
        return tokens
    return tokens


def _read_queue_tokens(p: Any, org_ptr: int, sc: Dict[str, int]) -> List[int]:
    q_off = sc["MIO_ORG_QUEUE"]
    arr_ptr = p.u64(org_ptr + q_off)
    count = p.i32(org_ptr + q_off + 0x0C)
    if not _is_valid_ptr(arr_ptr) or not (0 < count <= 64):
        return []
    stride = sc["MIO_ORG_QUEUE_STRIDE"]
    raw = p.try_read(arr_ptr, count * stride) if hasattr(p, "try_read") else None
    if raw and len(raw) == count * stride:
        return [int(struct.unpack_from("<i", raw, idx * stride + 8)[0]) for idx in range(count)]
    return [int(p.i32(arr_ptr + idx * stride + 8)) for idx in range(count)]


def _read_allowed_policy_tokens(p: Any, org_ptr: int, sc: Dict[str, int]) -> List[int]:
    ap_off = sc["MIO_ORG_ALLOWED_POLICIES"]
    arr_ptr = p.u64(org_ptr + ap_off)
    count = p.i32(org_ptr + ap_off + 0x0C)
    if not _is_valid_ptr(arr_ptr) or not (0 < count <= 64):
        return []
    raw = p.try_read(arr_ptr, count * 4) if hasattr(p, "try_read") else None
    if raw and len(raw) == count * 4:
        return list(struct.unpack("<%di" % count, raw))
    return [int(p.i32(arr_ptr + idx * 4)) for idx in range(count)]


def _derive_org_key(name: str, icon: str, handle: Tuple[int, int]) -> str:
    if name:
        return name
    if icon.startswith("GFX_idea_"):
        return icon[len("GFX_idea_"):]
    return icon or f"org_{handle[0]}_{handle[1]}"


def _serialize_org(
    p: Any,
    org_ptr: int,
    sc: Dict[str, int],
    pol_by_tok: Dict[int, Dict[str, Any]],
    *,
    include_traits: bool = True,
    include_policies: bool = True,
) -> Dict[str, Any]:
    h_type = int(p.i32(org_ptr + sc["MIO_ORG_HANDLE"]))
    h_id = int(p.i32(org_ptr + sc["MIO_ORG_HANDLE"] + 4))
    name = read_stdstring_safe(p, org_ptr + sc["MIO_ORG_NAME"])
    icon = read_stdstring_safe(p, org_ptr + sc["MIO_ORG_ICON"])
    key = _derive_org_key(name, icon, (h_type, h_id))
    traits = _read_template_traits(p, org_ptr, sc)
    trait_key_by_tok = {t["token_id"]: t["key"] for t in traits}
    unlocked_toks = _read_unlocked_trait_tokens(p, org_ptr, sc)
    queue_toks = _read_queue_tokens(p, org_ptr, sc)
    cur_pol_tok = int(p.i32(org_ptr + sc["MIO_ORG_CURRENT_POLICY"]))
    cur_pol = None
    if cur_pol_tok and cur_pol_tok != sc["MIO_POLICY_UNDEFINED"]:
        cur_pol = pol_by_tok.get(cur_pol_tok, {"token_id": cur_pol_tok, "key": f"policy_{cur_pol_tok}"})
    row: Dict[str, Any] = {
        "handle": [h_type, h_id],
        "handle_str": f"{h_type}:{h_id}",
        "key": key,
        "name": name,
        "icon": icon,
        "size": int(p.i32(org_ptr + sc["MIO_ORG_SIZE"])),
        "funds": round(p.i64(org_ptr + sc["MIO_ORG_FUNDS"]) / 1e5, 2),
        "points": int(p.i32(org_ptr + sc["MIO_ORG_POINTS"])),
        "auto_update": bool(p.u8(org_ptr + sc["MIO_ORG_AUTO_UPDATE"])),
        "queue_idx": int(p.i32(org_ptr + sc["MIO_ORG_QUEUE_IDX"])),
        "unlocked_traits": [
            {"token_id": tk, "key": trait_key_by_tok.get(tk, f"trait_{tk}")}
            for tk in unlocked_toks
        ],
        "queued_traits": [
            {"token_id": tk, "key": trait_key_by_tok.get(tk, f"trait_{tk}")}
            for tk in queue_toks
        ],
        "current_policy": cur_pol,
        "trait_count": len(traits),
    }
    if include_traits:
        row["traits"] = traits
    if include_policies:
        allowed_toks = _read_allowed_policy_tokens(p, org_ptr, sc)
        row["allowed_policies"] = [
            pol_by_tok.get(tk, {"token_id": tk, "key": f"policy_{tk}"})
            for tk in allowed_toks
        ]
    return row


def _scan_country_orgs(game: Any, tag_id: int, sc: Dict[str, int]) -> List[int]:
    p = game.p
    owner_off = sc["MIO_ORG_OWNER_TAG"]
    return [ptr for ptr in game.win_scan_class("COrganisation") if p.i32(ptr + owner_off) == tag_id]


def list_mios(
    game: Any,
    tag: Optional[str] = None,
    *,
    include_traits: bool = True,
    include_policies: bool = True,
    filter_text: Optional[str] = None,
) -> Dict[str, Any]:
    """枚举指定国家的全部军工机构（MIO），支持关键字过滤。"""
    sc = load_scalars(game)
    country, eff_tag = resolve_country(game, tag)
    catalog = _read_policy_catalog(game, country, sc, eff_tag=eff_tag)
    pol_by_tok = {row["token_id"]: row for row in catalog}
    ptrs = _scan_country_orgs(game, int(country.tag_id), sc)
    rows = [
        _serialize_org(game.p, ptr, sc, pol_by_tok, include_traits=include_traits, include_policies=include_policies)
        for ptr in ptrs
    ]
    if filter_text:
        needle = str(filter_text).strip().lower()
        rows = [r for r in rows if needle in r["key"].lower() or needle in r["icon"].lower() or needle in r["name"].lower()]
    return {
        "ok": True,
        "tag": eff_tag,
        "count": len(rows),
        "mios_with_points": sum(1 for r in rows if r["points"] > 0),
        "policy_catalog_mapped": bool(catalog and catalog[0].get("mapped_from_script")),
        "mios": rows,
    }


def _pack_trait_ref(game: Any, sc: Dict[str, int], token_id: int) -> bytes:
    return struct.pack("<Qii", game.p.base + sc["MIO_VT_TRAIT_REF"], int(token_id), 0)


def _pack_handle(handle: List[int]) -> bytes:
    return struct.pack("<ii", int(handle[0]), int(handle[1]))


def _find_org_row(game: Any, org_ref: Any, tag: Optional[str]):
    sc = load_scalars(game)
    country, eff_tag = resolve_country(game, tag)
    catalog = _read_policy_catalog(game, country, sc, eff_tag=eff_tag)
    pol_by_tok = {row["token_id"]: row for row in catalog}
    rows = [
        _serialize_org(game.p, ptr, sc, pol_by_tok, include_traits=True, include_policies=True)
        for ptr in _scan_country_orgs(game, int(country.tag_id), sc)
    ]
    return sc, country, eff_tag, catalog, _match_org(rows, org_ref)


def _verify_queue(game: Any, org_handle: List[int], tag: str) -> Dict[str, Any]:
    res = list_mios(game, tag, include_traits=False, include_policies=False)
    for row in res["mios"]:
        if row["handle"] == org_handle:
            return {
                "points": row["points"],
                "queue_idx": row["queue_idx"],
                "unlocked_traits": row["unlocked_traits"],
                "queued_traits": row["queued_traits"],
                "auto_update": row["auto_update"],
                "current_policy": row["current_policy"],
            }
    return {}


def add_trait_to_queue(
    game: Any,
    org: Any,
    trait: Any,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """将指定特质加入 MIO 队列（有可用特质点时引擎自动消耗并解锁队列项）。"""
    sc, _c, eff_tag, _cat, org_row = _find_org_row(game, org, tag)
    tr = _match_trait(org_row, trait)
    spec = resolve_command_spec(game, "CAddIndustrialOrgTraitToQueueCommand", "MIO_ADD_TRAIT", sc)
    writes = [
        (0x30, "raw", _pack_trait_ref(game, sc, tr["token_id"])),
        (0x40, "raw", _pack_handle(org_row["handle"])),
    ]
    return dispatch_command(
        game, spec,
        field_writes=writes,
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        verify=lambda: _verify_queue(game, org_row["handle"], eff_tag),
        extra_meta={"tag": eff_tag, "org": org_row["key"], "handle": org_row["handle"], "trait": tr},
    )


def remove_trait_from_queue(
    game: Any,
    org: Any,
    trait: Any,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """从 MIO 特质队列移除指定特质。"""
    sc, _c, eff_tag, _cat, org_row = _find_org_row(game, org, tag)
    tr = _match_trait(org_row, trait)
    spec = resolve_command_spec(game, "CRemoveIndustrialOrgTraitFromQueueCommand", "MIO_REMOVE_TRAIT", sc)
    writes = [
        (0x30, "raw", _pack_trait_ref(game, sc, tr["token_id"])),
        (0x40, "raw", _pack_handle(org_row["handle"])),
    ]
    return dispatch_command(
        game, spec,
        field_writes=writes,
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        verify=lambda: _verify_queue(game, org_row["handle"], eff_tag),
        extra_meta={"tag": eff_tag, "org": org_row["key"], "handle": org_row["handle"], "trait": tr},
    )


def move_trait_in_queue(
    game: Any,
    org: Any,
    trait: Any,
    new_pos: int,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """调整指定特质在 MIO 队列中的位置索引（0-based）。"""
    sc, _c, eff_tag, _cat, org_row = _find_org_row(game, org, tag)
    tr = _match_trait(org_row, trait)
    spec = resolve_command_spec(game, "CMoveIndustrialOrgTraitInQueueCommand", "MIO_MOVE_TRAIT", sc)
    writes = [
        (0x30, "raw", _pack_trait_ref(game, sc, tr["token_id"])),
        (0x40, "raw", _pack_handle(org_row["handle"])),
        (0x48, "<i", int(new_pos)),
    ]
    return dispatch_command(
        game, spec,
        field_writes=writes,
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        verify=lambda: _verify_queue(game, org_row["handle"], eff_tag),
        extra_meta={"tag": eff_tag, "org": org_row["key"], "handle": org_row["handle"], "trait": tr, "new_pos": int(new_pos)},
    )


def attach_policy(
    game: Any,
    org: Any,
    policy: Any,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """为指定 MIO 挂载政策（`mio_policy_*` 键名或政策 token_id）。"""
    sc, country, eff_tag, catalog, org_row = _find_org_row(game, org, tag)
    pol = _match_policy(org_row, catalog, policy)
    spec = resolve_command_spec(game, "CAttachPolicyToIndustrialOrgCommand", "MIO_ATTACH_POLICY", sc)
    writes = [
        (0x28, "<i", int(country.tag_id)),
        (0x2C, "<i", int(pol["token_id"])),
        (0x30, "raw", _pack_handle(org_row["handle"])),
    ]
    return dispatch_command(
        game, spec,
        field_writes=writes,
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        verify=lambda: _verify_queue(game, org_row["handle"], eff_tag),
        extra_meta={"tag": eff_tag, "org": org_row["key"], "handle": org_row["handle"], "policy": pol},
    )


def set_auto_update(
    game: Any,
    org: Any,
    enabled: bool,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """开启或关闭指定 MIO 的自动更新设计开关。"""
    sc, _c, eff_tag, _cat, org_row = _find_org_row(game, org, tag)
    spec = resolve_command_spec(game, "CSetAutoUpdateDesignsForIndustrialOrgCommand", "MIO_SET_AUTO_UPDATE", sc)
    writes = [
        (0x28, "raw", _pack_handle(org_row["handle"])),
        (0x30, "<B", 1 if enabled else 0),
    ]
    return dispatch_command(
        game, spec,
        field_writes=writes,
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        verify=lambda: _verify_queue(game, org_row["handle"], eff_tag),
        extra_meta={"tag": eff_tag, "org": org_row["key"], "handle": org_row["handle"], "enabled": bool(enabled)},
    )


__all__ = [
    "_parse_handle",
    "list_mios",
    "add_trait_to_queue",
    "remove_trait_from_queue",
    "move_trait_in_queue",
    "attach_policy",
    "set_auto_update",
]
