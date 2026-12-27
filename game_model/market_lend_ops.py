# -*- coding: utf-8 -*-
"""远征军、租借法案与国际军火市场合规写命令 L1 独立组合服务（6 项，PE 1.19.5.0 实证）。

全部经 `hoi4.exe` 静态反汇编逐字节实证，复用 L0 `dispatch_command` 与引擎原生 `CEquipmentStorage`：
  1. `send_expeditionary_force`  —— `CSendExpeditionaryForceAction`（派遣远征军师给盟友）
  2. `send_lend_lease`           —— `CLendLeaseAction`（按月固定/月产百分比/一次性库存/燃油租借）
  3. `market_sell_equipment`     —— `CMarketStockpileEquipmentTransferCommand`（挂售或撤回国际市场库存）
  4. `market_clear_stockpile`    —— `CMarketStockpileClearCommand`（一键清空己方市场全部挂单）
  5. `market_set_automation`     —— `CSetMarketRequestAutomationOptionsCommand`（市场准入自动审批开关）
  6. `market_purchase_equipment` —— `CRequestEquipmentPurchaseAction`（通过引擎原生合同生成器向卖方采购装备）
"""
from __future__ import annotations

import struct
from typing import Any, Dict, List, Optional, Sequence, Tuple

from engine_abi.command import BASE_INIT, dispatch_command, ensure_live_version

from ._abi_offsets import build_base_init_bytes, load_scalars, resolve_command_spec, resolve_country
from ._equip_storage import (
    Q1E5,
    alloc_date_scope,
    attach_fake_vtable_sized,
    dispatch_custom_diplo_action,
    fill_equipment_storage,
    parse_eq_map,
)
from .diplomacy_ops import _dispatch_param_diplo_action
from .logistics_ops import _default_alloc_va
from .tactical_ops import _collect_unit_handles


def send_expeditionary_force(
    game: Any,
    target: str,
    *,
    divisions: Optional[Sequence[Any]] = None,
    orders_group: Any = None,
    tag: Optional[str] = None,
    force: bool = True,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """向盟友派遣远征军师（`CSendExpeditionaryForceAction`, size=0x90, +0x78 `CPdxArray<Handle>`）。"""
    sc = load_scalars(game)
    from_co, eff_tag = resolve_country(game, tag)
    to_co, tgt_tag = resolve_country(game, target)
    if int(from_co.tag_id) == int(to_co.tag_id):
        raise ValueError(f"远征军目标国不可为己方: {tgt_tag}")
    handles, parse_errs = _collect_unit_handles(
        game, sc, divisions=divisions, orders_group=orders_group, tag=eff_tag
    )
    if not handles:
        return {"ok": False, "tag": eff_tag, "target": tgt_tag, "error": "未找到可派遣的师句柄", "errors": parse_errs}

    alloc_va = _default_alloc_va(game, sc)

    def _patch(g: Any, b: Any, act: int, allocs: List[Tuple[int, int]]) -> None:
        raw = b"".join(struct.pack("<Q", h & 0xFFFFFFFFFFFFFFFF) for h in handles)
        arr_ptr = int(b.alloc(g, max(8, len(raw))))
        allocs.append((arr_ptr, max(8, len(raw))))
        g.p.write(arr_ptr, raw)
        g.p.write(act + 0x78, struct.pack("<QiiQ", arr_ptr, len(handles), len(handles), alloc_va))

    res = _dispatch_param_diplo_action(
        game,
        action_name="send_expeditionary_force",
        class_name="CSendExpeditionaryForceAction",
        abi_prefix="DIPLO_ACT_SEND_EXPED",
        from_id=int(from_co.tag_id),
        to_id=int(to_co.tag_id),
        patch_fn=_patch,
        force=force,
        dry_run=dry_run,
        backend=backend,
    )
    res.update(tag=eff_tag, target=tgt_tag, divisions_count=len(handles), division_handles=[hex(h) for h in handles])
    return res


def send_lend_lease(
    game: Any,
    target: str,
    *,
    once: Optional[Dict[str, Any]] = None,
    monthly: Optional[Dict[str, Any]] = None,
    production_pct: Optional[Dict[str, Any]] = None,
    fuel_daily: float = 0.0,
    fuel_percentage: float = 0.0,
    tag: Optional[str] = None,
    force: bool = True,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """向目标国发起租借法案援助（`CLendLeaseAction`, size=0x148）。"""
    sc = load_scalars(game)
    from_co, eff_tag = resolve_country(game, tag)
    to_co, tgt_tag = resolve_country(game, target)
    from_id, to_id = int(from_co.tag_id), int(to_co.tag_id)
    if from_id == to_id:
        raise ValueError(f"租借法案目标国不可为己方: {tgt_tag}")

    once_list = parse_eq_map(game, once, eff_tag, is_pct=False)
    monthly_list = parse_eq_map(game, monthly, eff_tag, is_pct=False)
    pct_list = parse_eq_map(game, production_pct, eff_tag, is_pct=True)
    f_daily = max(0.0, float(fuel_daily or 0.0))
    f_pct = max(0.0, float(fuel_percentage or 0.0))
    if f_pct > 1.0:
        f_pct = f_pct / 100.0
    if not (once_list or monthly_list or pct_list or f_daily > 0 or f_pct > 0):
        raise ValueError("send_lend_lease 至少需要提供 once / monthly / production_pct / fuel 之一")

    vt_rva = int(sc["DIPLO_ACT_LEND_LEASE_VT"])
    pctor_rva = int(sc["DIPLO_ACT_LEND_LEASE_PCTOR"])
    size = int(sc["DIPLO_ACT_LEND_LEASE_SIZE"])
    summary = {
        "tag": eff_tag, "target": tgt_tag,
        "once": {k: q / Q1E5 for k, _, q in once_list},
        "monthly": {k: q / Q1E5 for k, _, q in monthly_list},
        "production_pct": {k: q / Q1E5 for k, _, q in pct_list},
        "fuel_daily": f_daily, "fuel_percentage": f_pct,
    }
    if dry_run:
        return {"ok": True, "dry_run": True, "action": "send_lend_lease", "class": "CLendLeaseAction", **summary}

    def _build(g: Any, b: Any, act: int, allocs: List[Tuple[int, int]]) -> Optional[str]:
        scope = alloc_date_scope(g, b, sc, allocs)
        f_buf = int(b.alloc(g, 8))
        t_buf = int(b.alloc(g, 8))
        allocs.extend([(f_buf, 8), (t_buf, 8)])
        g.p.write(f_buf, struct.pack("<i", from_id))
        g.p.write(t_buf, struct.pack("<i", to_id))
        g.call(g.p.base + pctor_rva, (act, f_buf, t_buf, scope), absolute=True, force=True)
        if f_daily > 0:
            g.p.write(act + 0x78, struct.pack("<q", int(round(f_daily * Q1E5))))
        if f_pct > 0:
            g.p.write(act + 0x80, struct.pack("<q", int(round(f_pct * Q1E5))))
        if monthly_list:
            fill_equipment_storage(g, act + 0x88, monthly_list, sc)
        if pct_list:
            fill_equipment_storage(g, act + 0xC8, pct_list, sc)
        if once_list:
            fill_equipment_storage(g, act + 0x108, once_list, sc)
        return None

    res = dispatch_custom_diplo_action(
        game, action_name="send_lend_lease", class_name="CLendLeaseAction",
        vt_rva=vt_rva, size=size, from_id=from_id, to_id=to_id,
        build_act_fn=_build, force=force, backend=backend,
    )
    res.update(summary)
    return res


def market_sell_equipment(
    game: Any,
    *,
    reserve: Optional[Dict[str, Any]] = None,
    release: Optional[Dict[str, Any]] = None,
    tag: Optional[str] = None,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """在国际军火市场挂售装备（`reserve`）或从市场撤回库存（`release`）（`CMarketStockpileEquipmentTransferCommand`, size=0xB0）。"""
    sc = load_scalars(game)
    country, eff_tag = resolve_country(game, tag)
    tag_id = int(country.tag_id)
    res_list = parse_eq_map(game, reserve, eff_tag, is_pct=False)
    rel_list = parse_eq_map(game, release, eff_tag, is_pct=False)
    if not res_list and not rel_list:
        raise ValueError("market_sell_equipment 至少需要提供 reserve（挂售）或 release（撤回）")

    meta = {
        "tag": eff_tag,
        "reserve": {k: q / Q1E5 for k, _, q in res_list},
        "release": {k: q / Q1E5 for k, _, q in rel_list},
    }
    spec = resolve_command_spec(game, "CMarketStockpileEquipmentTransferCommand", "MARKET_TRANSFER", sc)
    if dry_run:
        return {"ok": True, "dry_run": True, "command": spec.cls, **meta}
    if backend is None:
        raise RuntimeError("执行 CMarketStockpileEquipmentTransferCommand 需要注入 cmdwin backend")

    ensure_live_version(game, only_if_live=True)
    p = game.p
    own = getattr(game, "_inj", None) is None
    if own and hasattr(game, "attach"):
        game.attach()
    cmd, posted = 0, False
    try:
        cmd = int(backend.alloc(game, spec.size))
        blob = bytearray(spec.size)
        struct.pack_into("<Q", blob, 0x00, p.base + spec.vt)
        for off, fmt, val in BASE_INIT:
            struct.pack_into(fmt, blob, off, val)
        struct.pack_into("<i", blob, 0xA8, tag_id)
        p.write(cmd, bytes(blob))
        fill_equipment_storage(game, cmd + 0x28, res_list, sc, call_ctor=True)
        fill_equipment_storage(game, cmd + 0x68, rel_list, sc, call_ctor=True)
        attach_fake_vtable_sized(game, backend, cmd, spec.vt, 0xC0)
        can_ok = bool(backend.can_exec(game, cmd, spec.can_execute))
        if not can_ok:
            return {"ok": False, "command": spec.cls, "can_execute": False, "error": "CanExecute refused", **meta}
        drained = backend.post_drained(game, cmd, seconds=2.0)
        posted = bool(drained.get("posted"))
        return {
            "ok": posted, "command": spec.cls, "can_execute": True,
            "posted": drained.get("posted"), "drained": drained.get("drained"), **meta,
        }
    finally:
        if not posted and cmd and hasattr(backend, "free"):
            backend.free(game, cmd)
        if own and hasattr(game, "detach"):
            game.detach()


def market_clear_stockpile(
    game: Any,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """一键撤回己方在国际军火市场上的全部待售装备（`CMarketStockpileClearCommand`, size=0x30）。"""
    sc = load_scalars(game)
    country, eff_tag = resolve_country(game, tag)
    spec = resolve_command_spec(game, "CMarketStockpileClearCommand", "MARKET_CLEAR", sc)
    return dispatch_command(
        game,
        spec,
        field_writes=[(0x28, "<i", int(country.tag_id))],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={"tag": eff_tag},
    )


def market_set_automation(
    game: Any,
    auto_accept: bool,
    tag: Optional[str] = None,
    *,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """开关国际军火市场准入请求自动审批（`CSetMarketRequestAutomationOptionsCommand`, size=0x30）。"""
    sc = load_scalars(game)
    country, eff_tag = resolve_country(game, tag)
    spec = resolve_command_spec(game, "CSetMarketRequestAutomationOptionsCommand", "MARKET_AUTO_OPT", sc)
    return dispatch_command(
        game,
        spec,
        field_writes=[(0x28, "<i", int(country.tag_id)), (0x2C, "<B", 1 if auto_accept else 0)],
        base_init=build_base_init_bytes(),
        dry_run=dry_run,
        backend=backend,
        extra_meta={"tag": eff_tag, "auto_accept": bool(auto_accept)},
    )


def market_purchase_equipment(
    game: Any,
    seller: str,
    equipments: Dict[str, Any],
    *,
    factories: int = 1,
    tag: Optional[str] = None,
    force: bool = True,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """向卖方国家发起国际军火市场采购合同（`CRequestEquipmentPurchaseAction`, size=0x158）。"""
    sc = load_scalars(game)
    buyer_co, eff_tag = resolve_country(game, tag)
    seller_co, seller_tag = resolve_country(game, seller)
    buyer_id, seller_id = int(buyer_co.tag_id), int(seller_co.tag_id)
    if buyer_id == seller_id:
        raise ValueError(f"采购卖方不可为己方: {seller_tag}")
    speed = int(factories)
    if not (1 <= speed <= 15):
        raise ValueError(f"factories（支付民用工厂数）必须在 1..15 之间，实际: {factories!r}")
    eq_list = parse_eq_map(game, equipments, seller_tag, is_pct=False)
    if not eq_list:
        raise ValueError("equipments 不可为空")

    vt_rva = int(sc["DIPLO_ACT_MARKET_PURCHASE_VT"])
    pctor_rva = int(sc["DIPLO_ACT_MARKET_PURCHASE_PCTOR"])
    size = int(sc["DIPLO_ACT_MARKET_PURCHASE_SIZE"])
    meta = {
        "tag": eff_tag, "seller": seller_tag, "factories": speed,
        "equipments": {k: q / Q1E5 for k, _, q in eq_list},
    }
    if dry_run:
        return {"ok": True, "dry_run": True, "action": "market_purchase_equipment", "class": "CRequestEquipmentPurchaseAction", **meta}

    alloc_va = _default_alloc_va(game, sc)

    def _build(g: Any, b: Any, act: int, allocs: List[Tuple[int, int]]) -> Optional[str]:
        p = g.p
        gs_ptr = int(p.u64(p.base + int(sc["G_GAMESTATE"])))
        mkt_ptr = int(p.u64(gs_ptr + int(sc["GS_INTERNATIONAL_MARKET"]))) if gs_ptr else 0
        if not mkt_ptr:
            return "无法定位 CInternationalMarket* 单例（gamestate+0x3E8 为空）"
        draft = int(b.alloc(g, 0x70))
        out_def = int(b.alloc(g, 0xE0))
        allocs.extend([(draft, 0x70), (out_def, 0xE0)])
        p.write(draft, b"\x00" * 0x70)
        p.write(draft + 0x00, struct.pack("<ii", seller_id, buyer_id))
        fill_equipment_storage(g, draft + 0x08, eq_list, sc, call_ctor=True)
        p.write(draft + 0x60, struct.pack("<Q", alloc_va))
        p.write(draft + 0x68, struct.pack("<i", speed))

        can_mk = g.call(p.base + int(sc["MARKET_FN_CAN_MAKE_CONTRACT"]), (mkt_ptr, draft), absolute=True, force=True) & 0xFF
        if not can_mk:
            return f"CInternationalMarket::CanMakeContractDefinition 拒绝采购草案（请确认已获 {seller_tag} 市场准入且卖方有足够挂单）"
        p.write(out_def, b"\x00" * 0xE0)
        g.call(p.base + int(sc["MARKET_FN_MAKE_CONTRACT"]), (mkt_ptr, out_def, draft), absolute=True, force=True)
        scope = alloc_date_scope(g, b, sc, allocs)
        g.call(p.base + pctor_rva, (act, out_def, scope), absolute=True, force=True)
        return None

    res = dispatch_custom_diplo_action(
        game, action_name="market_purchase_equipment", class_name="CRequestEquipmentPurchaseAction",
        vt_rva=vt_rva, size=size, from_id=buyer_id, to_id=seller_id,
        build_act_fn=_build, force=force, backend=backend,
    )
    res.update(meta)
    return res
