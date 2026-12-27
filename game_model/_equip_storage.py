# -*- coding: utf-8 -*-
"""L1 公共基础设施：`CEquipmentStorage`（0x40B）原生填充、装备变体解析与带自定义构造器的外交投递器。"""
from __future__ import annotations

import inspect
import struct
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from engine_abi.command import BASE_INIT, ensure_live_version

from ._abi_offsets import load_scalars
from .logistics_ops import _parse_int

Q1E5 = 100000


def resolve_variant_ptr(game: Any, eq_key: Any, owner_tag: str) -> int:
    """将装备变体指针/脚本键/名称解析为目标国家的 `CEquipmentVariant*` 内存地址。"""
    if isinstance(eq_key, int) and not isinstance(eq_key, bool) and eq_key > 0x10000:
        return int(eq_key)
    s = str(eq_key or "").strip()
    if s.lower().startswith("0x"):
        return int(s, 16)
    want = s.lower()
    if hasattr(game, "equipment_variants"):
        res = game.equipment_variants(owner_tag)
        rows = (res.get("variants") if isinstance(res, dict) else res) or []
        for row in rows:
            if not isinstance(row, dict) or not row.get("ptr"):
                continue
            cand_keys = (
                str(row.get("key") or "").lower(),
                str(row.get("name") or "").lower(),
                str(row.get("equipment") or "").lower(),
                str(row.get("archetype") or "").lower(),
                str(row.get("ptr") or "").lower(),
            )
            if want in cand_keys:
                return _parse_int(row["ptr"])
    if hasattr(game, "equipment_stockpile"):
        st = game.equipment_stockpile(owner_tag)
        if isinstance(st, dict):
            rows = (
                list(st.get("available_variants") or [])
                + list(st.get("stockpile") or [])
                + list(st.get("variants") or [])
                + list(st.get("items") or [])
            )
        else:
            rows = []
        for row in rows:
            raw_ptr = row.get("variant_ptr") or row.get("ptr") if isinstance(row, dict) else None
            if not raw_ptr:
                continue
            cand = (
                str(row.get("key") or "").lower(),
                str(row.get("name") or "").lower(),
                str(row.get("equipment") or "").lower(),
                str(row.get("type") or "").lower(),
                str(row.get("archetype") or "").lower(),
                str(raw_ptr).lower(),
            )
            if want in cand:
                return _parse_int(raw_ptr)
    raise ValueError(f"无法在 {owner_tag} 装备变体中定位 {eq_key!r}（可传变体键名或 0x 指针）")


def parse_eq_map(
    game: Any,
    items: Optional[Dict[str, Any]],
    owner_tag: str,
    *,
    is_pct: bool = False,
) -> List[Tuple[str, int, int]]:
    """将 `{eq_key: amount}` 解析为 `[(key, variant_ptr, amount_q1e5)]` 列表。"""
    if not items:
        return []
    out: List[Tuple[str, int, int]] = []
    for k, raw_amt in items.items():
        val = float(raw_amt)
        if val <= 0:
            raise ValueError(f"装备 {k!r} 数量/比例必须 > 0，实际: {raw_amt!r}")
        if is_pct and val > 1.0:
            val = val / 100.0
        q1e5 = int(round(val * Q1E5))
        if q1e5 <= 0:
            raise ValueError(f"装备 {k!r} 转换 Q1e5 后 <= 0: {raw_amt!r}")
        vptr = resolve_variant_ptr(game, k, owner_tag)
        out.append((str(k), vptr, q1e5))
    return out


def fill_equipment_storage(
    game: Any,
    storage_va: int,
    entries: Sequence[Tuple[str, int, int]],
    sc: Dict[str, int],
    *,
    call_ctor: bool = False,
) -> None:
    """调用引擎原生 `CEquipmentStorage::ctor` / `Add` 填充 0x40B 装备容器。"""
    base = int(game.p.base)
    if call_ctor:
        game.call(base + int(sc["EQ_STORAGE_CTOR"]), (storage_va,), absolute=True, force=True)
    fn_add = base + int(sc["EQ_STORAGE_ADD"])
    for _key, vptr, q1e5 in entries:
        game.call(fn_add, (storage_va, int(vptr), int(q1e5)), absolute=True, force=True)


def alloc_date_scope(game: Any, backend: Any, sc: Dict[str, int], heap_allocs: List[Tuple[int, int]]) -> int:
    """构造外交 `param_ctor` 所需的 24 字节 CDate scope 对象 `[vt0, date_tick, vt1]`。"""
    p = game.p
    gs_ptr = int(p.u64(p.base + int(sc["G_GAMESTATE"])))
    date_tick = int(p.i32(gs_ptr + int(sc["GS_DATE_TICK"]))) if gs_ptr else 0
    scope = int(backend.alloc(game, 0x18))
    heap_allocs.append((scope, 0x18))
    p.write(
        scope,
        struct.pack(
            "<QQQ",
            p.base + int(sc["DIPLO_DATE_SCOPE_VT0"]),
            date_tick & 0xFFFFFFFF,
            p.base + int(sc["DIPLO_DATE_SCOPE_VT1"]),
        ),
    )
    return scope


def attach_fake_vtable_sized(
    game: Any,
    backend: Any,
    obj_ptr: int,
    vt_rva: int,
    size: int,
) -> None:
    """以显式槽宽为命令/外交对象挂接假虚表，同时兼容仅接受 3 参数的旧式或测试 backend。"""
    attach_fn = getattr(backend, "attach_fake_vtable", None)
    if attach_fn is None:
        return
    accepts_size = False
    try:
        sig = inspect.signature(attach_fn)
        accepts_size = "size" in sig.parameters or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
    except (TypeError, ValueError):
        accepts_size = False
    if accepts_size:
        attach_fn(game, obj_ptr, vt_rva, size=size)
        return
    fv_fn = getattr(backend, "fake_vtable", None)
    if fv_fn is not None:
        fv_fn(game, vt_rva, size=size)
    attach_fn(game, obj_ptr, vt_rva)


def dispatch_custom_diplo_action(
    game: Any,
    *,
    action_name: str,
    class_name: str,
    vt_rva: int,
    size: int,
    from_id: int,
    to_id: int,
    build_act_fn: Callable[[Any, Any, int, List[Tuple[int, int]]], Optional[str]],
    force: bool = True,
    seconds: float = 2.0,
    backend: Any = None,
) -> Dict[str, Any]:
    """通用带自定义构造器的 `CDiplomaticAction` 投递器（版本门禁 + CanExecute + fake_vtable + 临时堆回收）。"""
    sc = load_scalars(game)
    cmd_vt = int(sc["CMD_VT_DIPLO_CMD"])
    fn_validate = int(sc["CMD_FN_DIPLO_VALIDATE"])
    flag_off = int(sc["CMD_DECLARE_WAR_FLAG_OFF"])
    if backend is None:
        raise RuntimeError(f"执行 {class_name} 需要注入 cmdwin backend（或 dry_run=True）")

    ensure_live_version(game, only_if_live=True)
    p = game.p
    own = getattr(game, "_inj", None) is None
    if own and hasattr(game, "attach"):
        game.attach()
    act, cmd = 0, 0
    # build_act_fn 登记的缓冲均为 param_ctor 按值拷贝的临时入参（scope/f_buf/t_buf/draft/out_def），
    # 无论是否投递成功都应在 finally 立即回收，避免远程引擎堆持续泄漏。
    temp_allocs: List[Tuple[int, int]] = []
    posted = False
    try:
        act = int(backend.alloc(game, size))
        p.write(act, b"\x00" * size)
        err_msg = build_act_fn(game, backend, act, temp_allocs)
        if err_msg:
            return {"ok": False, "action": action_name, "class": class_name, "error": err_msg}
        if force:
            p.write(act + flag_off, b"\x01")
        # CLendLeaseAction 虚表含 72 槽（0x240B），统一按 0x280（80 槽）挂接假虚表防尾部槽截断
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
        if hasattr(backend, "free"):
            for ptr, _sz in temp_allocs:
                backend.free(game, ptr)
            if not posted:
                if cmd:
                    backend.free(game, cmd)
                if act:
                    backend.free(game, act)
        if own and hasattr(game, "detach"):
            game.detach()
