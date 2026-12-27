# -*- coding: utf-8 -*-
"""第四波远征军、租借法案与国际军火市场 L1 `@operation` 统一注册绑定（6 项）。"""
from __future__ import annotations

from typing import Any, Dict

from ._registry import operation
from .market_lend_ops import (
    market_clear_stockpile,
    market_purchase_equipment,
    market_sell_equipment,
    market_set_automation,
    send_expeditionary_force,
    send_lend_lease,
)

_STR: Dict[str, Any] = {"type": "string"}
_INT: Dict[str, Any] = {"type": "integer"}
_NUM: Dict[str, Any] = {"type": "number"}
_BOOL: Dict[str, Any] = {"type": "boolean"}
_OBJ: Dict[str, Any] = {"type": "object"}
_INT_OR_STR: Dict[str, Any] = {"type": ["integer", "string"]}
_STR_ARR: Dict[str, Any] = {"type": "array", "items": _STR}


@operation(
    tool="hoi4_send_expeditionary_force",
    action="send_expeditionary_force",
    capability="diplomacy",
    tier=1,
    write=True,
    description="向盟友派遣远征军师（CSendExpeditionaryForceAction）。",
    properties={
        "tag": _STR,
        "target": _STR,
        "divisions": _STR_ARR,
        "orders_group": _INT_OR_STR,
        "force": _BOOL,
        "dry_run": _BOOL,
    },
    required=("target",),
)
def op_send_expeditionary_force(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return send_expeditionary_force(
        game,
        str(args["target"]),
        divisions=args.get("divisions"),
        orders_group=args.get("orders_group"),
        tag=args.get("tag"),
        force=bool(args.get("force", True)),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    tool="hoi4_send_lend_lease",
    action="send_lend_lease",
    capability="diplomacy",
    tier=1,
    write=True,
    description="向目标国发起租借法案装备/燃油援助（CLendLeaseAction）。",
    properties={
        "tag": _STR,
        "target": _STR,
        "once": _OBJ,
        "monthly": _OBJ,
        "production_pct": _OBJ,
        "fuel_daily": _NUM,
        "fuel_percentage": _NUM,
        "force": _BOOL,
        "dry_run": _BOOL,
    },
    required=("target",),
)
def op_send_lend_lease(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return send_lend_lease(
        game,
        str(args["target"]),
        once=args.get("once"),
        monthly=args.get("monthly"),
        production_pct=args.get("production_pct"),
        fuel_daily=float(args.get("fuel_daily", 0.0) or 0.0),
        fuel_percentage=float(args.get("fuel_percentage", 0.0) or 0.0),
        tag=args.get("tag"),
        force=bool(args.get("force", True)),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    tool="hoi4_market_sell_equipment",
    action="market_sell_equipment",
    capability="economy",
    tier=1,
    write=True,
    description="在国际军火市场挂售（reserve）或撤回（release）库存装备（CMarketStockpileEquipmentTransferCommand）。",
    properties={"tag": _STR, "reserve": _OBJ, "release": _OBJ, "dry_run": _BOOL},
)
def op_market_sell_equipment(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return market_sell_equipment(
        game,
        reserve=args.get("reserve"),
        release=args.get("release"),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    tool="hoi4_market_clear_stockpile",
    action="market_clear_stockpile",
    capability="economy",
    tier=1,
    write=True,
    description="一键撤回己方在国际军火市场上的全部待售装备（CMarketStockpileClearCommand）。",
    properties={"tag": _STR, "dry_run": _BOOL},
)
def op_market_clear_stockpile(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return market_clear_stockpile(
        game,
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    tool="hoi4_market_set_automation",
    action="market_set_automation",
    capability="economy",
    tier=1,
    write=True,
    description="开关国际军火市场准入请求自动审批（CSetMarketRequestAutomationOptionsCommand）。",
    properties={"tag": _STR, "auto_accept": _BOOL, "dry_run": _BOOL},
    required=("auto_accept",),
)
def op_market_set_automation(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return market_set_automation(
        game,
        bool(args["auto_accept"]),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    tool="hoi4_market_purchase_equipment",
    action="market_purchase_equipment",
    capability="economy",
    tier=1,
    write=True,
    description="向卖方国家发起国际军火市场装备采购合同（CRequestEquipmentPurchaseAction）。",
    properties={
        "tag": _STR,
        "seller": _STR,
        "equipments": _OBJ,
        "factories": _INT,
        "force": _BOOL,
        "dry_run": _BOOL,
    },
    required=("seller", "equipments"),
)
def op_market_purchase_equipment(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return market_purchase_equipment(
        game,
        str(args["seller"]),
        dict(args["equipments"]),
        factories=int(args.get("factories", 1) or 1),
        tag=args.get("tag"),
        force=bool(args.get("force", True)),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )
