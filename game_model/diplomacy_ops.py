# -*- coding: utf-8 -*-
"""高级带参外交动作合规发令 L1 独立组合服务（PE 1.19.5.0 字节级实证）。

统一经由 `CDiplomaticActionCommand` 包装 + `CanExecute(cmd, NULL)` 前置校验 + `fake_vtable` 防跨堆释放：
  1. `create_faction`           —— `CCreateFactionAction`（sz=0x98, +0x78 MSVC `std::string` 阵营名）
  2. `request_foreign_manpower` —— `CRequestForeignManpowerAction`（sz=0x80, +0x78 `i32` 驻军人力数量）
"""
from __future__ import annotations

import struct
from typing import Any, Callable, Dict, List, Optional, Tuple

from engine_abi.command import BASE_INIT, ensure_live_version

from ._abi_offsets import load_scalars, resolve_country
from ._equip_storage import attach_fake_vtable_sized


def _write_msvc_stdstring(
    game: Any,
    backend: Any,
    target_va: int,
    text: str,
    heap_allocs: List[Tuple[int, int]],
) -> None:
    """将 UTF-8 字符串按 MSVC x64 `std::string`（32B SSO 阈值=15）布局写入远程内存。"""
    raw = text.encode("utf-8")
    n = len(raw)
    blob = bytearray(32)
    if n <= 15:
        blob[:n] = raw
        struct.pack_into("<QQ", blob, 0x10, n, 15)
    else:
        cap = max(31, n)
        buf = int(backend.alloc(game, cap + 1))
        heap_allocs.append((buf, cap + 1))
        game.p.write(buf, raw + b"\x00")
        struct.pack_into("<QQQ", blob, 0x00, buf, 0, n)
        struct.pack_into("<Q", blob, 0x18, cap)
    game.p.write(target_va, bytes(blob))


def _alloc_and_wrap_action(
    game: Any,
    backend: Any,
    *,
    vt_rva: int,
    ctor_rva: int,
    size: int,
    cmd_vt: int,
    flag_off: int,
    from_id: int,
    to_id: int,
    patch_fn: Callable[[Any, Any, int, List[Tuple[int, int]]], None],
    force: bool,
    heap_allocs: List[Tuple[int, int]],
) -> Tuple[int, int]:
    """在目标进程构造 `CDiplomaticAction` 子类并包装为 0x30B `CDiplomaticActionCommand`。"""
    p = game.p
    act = int(backend.alloc(game, size))
    p.write(act, b"\x00" * size)
    game.call(p.base + ctor_rva, (act,), absolute=True, force=True)
    p.write(act + 0x14, struct.pack("<iiii", int(from_id), int(from_id), int(to_id), int(to_id)))
    patch_fn(game, backend, act, heap_allocs)
    if force:
        p.write(act + flag_off, b"\x01")
    attach_fake_vtable_sized(game, backend, act, vt_rva, 0x280)

    cmd = int(backend.alloc(game, 0x30))
    blob = bytearray(0x30)
    struct.pack_into("<Q", blob, 0x00, p.base + cmd_vt)
    for off, fmt, val in BASE_INIT:
        struct.pack_into(fmt, blob, off, val)
    struct.pack_into("<i", blob, 0x24, int(from_id))
    struct.pack_into("<Q", blob, 0x28, act)
    p.write(cmd, bytes(blob))
    attach_fake_vtable_sized(game, backend, cmd, cmd_vt, 0xC0)
    return act, cmd


def _dispatch_param_diplo_action(
    game: Any,
    *,
    action_name: str,
    class_name: str,
    abi_prefix: str,
    from_id: int,
    to_id: int,
    patch_fn: Callable[[Any, Any, int, List[Tuple[int, int]]], None],
    force: bool = True,
    dry_run: bool = False,
    seconds: float = 2.0,
    backend: Any = None,
) -> Dict[str, Any]:
    """构造带额外字段的 `CDiplomaticAction` 子类，经 `CanExecute` 校验后投递。"""
    sc = load_scalars(game)
    vt_rva = int(sc[f"{abi_prefix}_VT"])
    ctor_rva = int(sc[f"{abi_prefix}_CTOR"])
    size = int(sc[f"{abi_prefix}_SIZE"])
    cmd_vt = int(sc["CMD_VT_DIPLO_CMD"])
    fn_validate = int(sc["CMD_FN_DIPLO_VALIDATE"])
    flag_off = int(sc["CMD_DECLARE_WAR_FLAG_OFF"])

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "action": action_name,
            "class": class_name,
            "from": int(from_id),
            "to": int(to_id),
            "size": size,
            "vt_rva": hex(vt_rva),
        }
    if backend is None:
        raise RuntimeError(f"执行 {class_name} 需要注入 cmdwin backend（或 dry_run=True）")

    ensure_live_version(game, only_if_live=True)
    own = getattr(game, "_inj", None) is None
    if own and hasattr(game, "attach"):
        game.attach()
    act, cmd = 0, 0
    heap_allocs: List[Tuple[int, int]] = []
    posted = False
    try:
        act, cmd = _alloc_and_wrap_action(
            game, backend, vt_rva=vt_rva, ctor_rva=ctor_rva, size=size,
            cmd_vt=cmd_vt, flag_off=flag_off, from_id=from_id, to_id=to_id,
            patch_fn=patch_fn, force=force, heap_allocs=heap_allocs,
        )
        can_ok = bool(backend.can_exec(game, cmd, fn_validate))
        if not can_ok:
            return {
                "ok": False, "action": action_name, "class": class_name,
                "from": int(from_id), "to": int(to_id), "can_execute": False,
                "error": f"CDiplomaticActionCommand::CanExecute refused ({class_name})",
            }
        drained = backend.post_drained(game, cmd, seconds=seconds)
        posted = bool(drained.get("posted"))
        return {
            "ok": posted, "action": action_name, "class": class_name,
            "from": int(from_id), "to": int(to_id), "can_execute": True,
            "posted": drained.get("posted"), "drained": drained.get("drained"),
            "error": "" if posted else f"Post refused {class_name}",
        }
    finally:
        # 仅在未入队时释放远程堆块；已入队严禁释放以防 UAF
        if not posted and hasattr(backend, "free"):
            for ptr, _sz in heap_allocs:
                backend.free(game, ptr)
            if cmd:
                backend.free(game, cmd)
            if act:
                backend.free(game, act)
        if own and hasattr(game, "detach"):
            game.detach()


def create_faction(
    game: Any,
    target: str,
    faction_name: str,
    tag: Optional[str] = None,
    *,
    force: bool = True,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """邀请目标国共同创建新阵营（`CCreateFactionAction`, size=0x98, +0x78 `std::string` 阵营名）。"""
    name = str(faction_name or "").strip()
    if not name:
        raise ValueError("faction_name 不可为空")
    from_co, eff_tag = resolve_country(game, tag)
    to_co, tgt_tag = resolve_country(game, target)
    from_id, to_id = int(from_co.tag_id), int(to_co.tag_id)
    if from_id == to_id:
        raise ValueError(f"创建阵营目标国不可为己方: {tgt_tag}")

    def _patch(g: Any, b: Any, act: int, allocs: List[Tuple[int, int]]) -> None:
        _write_msvc_stdstring(g, b, act + 0x78, name, allocs)

    res = _dispatch_param_diplo_action(
        game,
        action_name="create_faction",
        class_name="CCreateFactionAction",
        abi_prefix="DIPLO_ACT_CREATE_FACTION",
        from_id=from_id,
        to_id=to_id,
        patch_fn=_patch,
        force=force,
        dry_run=dry_run,
        backend=backend,
    )
    res.update(tag=eff_tag, target=tgt_tag, faction_name=name)
    return res


def request_foreign_manpower(
    game: Any,
    target: str,
    amount: int,
    tag: Optional[str] = None,
    *,
    force: bool = True,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """向傀儡/盟友请求外国驻军人力（`CRequestForeignManpowerAction`, size=0x80, +0x78 `i32` 人力数量）。"""
    amt = int(amount)
    if amt <= 0:
        raise ValueError(f"amount 必须为正整数，实际: {amount!r}")
    from_co, eff_tag = resolve_country(game, tag)
    to_co, tgt_tag = resolve_country(game, target)
    from_id, to_id = int(from_co.tag_id), int(to_co.tag_id)
    if from_id == to_id:
        raise ValueError(f"请求外籍人力目标国不可为己方: {tgt_tag}")

    def _patch(g: Any, _b: Any, act: int, _allocs: List[Tuple[int, int]]) -> None:
        g.p.write(act + 0x78, struct.pack("<i", amt))

    res = _dispatch_param_diplo_action(
        game,
        action_name="request_foreign_manpower",
        class_name="CRequestForeignManpowerAction",
        abi_prefix="DIPLO_ACT_REQ_FOREIGN_MANPOWER",
        from_id=from_id,
        to_id=to_id,
        patch_fn=_patch,
        force=force,
        dry_run=dry_run,
        backend=backend,
    )
    res.update(tag=eff_tag, target=tgt_tag, amount=amt)
    return res
