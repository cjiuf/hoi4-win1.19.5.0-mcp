# -*- coding: utf-8 -*-
"""L1 统一 `@operation` 注册绑定（同时向 Compact Plan DSL 与 Full MCP 暴露单源能力）。

说明：
  - 纯 L1 声明式注册，不导入任何 `calling/` 或高层协议模块；
  - 写命令默认经 `engine_abi.command._DEFAULT_BACKEND`（由 `calling/cmdwin` 运行期注入）
    或通过参数 `args.get("_backend")` 显式注入离线 fake backend。
"""
from __future__ import annotations

from typing import Any, Dict

from . import cryptology as _cr
from . import operations_catalog as _oc
from . import transport_unit as _tu
from ._registry import operation

_STR = {"type": "string"}
_INT = {"type": "integer"}
_BOOL = {"type": "boolean"}
_STR_ARR = {"type": "array", "items": _STR}


@operation(
    tool="hoi4_cryptology_status",
    topic="cryptology",
    capability="intel",
    tier=1,
    write=False,
    description="Read-only La Resistance CCryptology department status and per-target decryption progress.",
    properties={"tag": _STR},
)
def op_cryptology_status(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return _cr.cryptology_status(game, tag=args.get("tag"))


@operation(
    action="set_decryption",
    tool="hoi4_set_decryption",
    capability="intel",
    tier=1,
    write=True,
    description="Start (start=true) or stop (start=false) decrypting a target country's cipher (CStartStopDecryptionCommand).",
    properties={"tag": _STR, "target": _STR, "start": _BOOL, "dry_run": _BOOL},
    required=("target",),
)
def op_set_decryption(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return _cr.set_decryption(
        game,
        str(args["target"]).upper(),
        start=bool(args.get("start", True)),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    action="activate_decryption_bonus",
    tool="hoi4_activate_decryption_bonus",
    capability="intel",
    tier=1,
    write=True,
    description="Activate active decryption combat/intel bonuses against a decrypted target country (CActivateActiveDecryptionBonuses).",
    properties={"tag": _STR, "target": _STR, "dry_run": _BOOL},
    required=("target",),
)
def op_activate_decryption_bonus(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return _cr.activate_decryption_bonus(
        game,
        str(args["target"]).upper(),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    action="hide_decryption",
    tool="hoi4_hide_decryption",
    capability="intel",
    tier=1,
    write=True,
    description="Hide a target country's decryption entry in the cryptology panel (CHideDecryptionCommand).",
    properties={"tag": _STR, "target": _STR, "dry_run": _BOOL},
    required=("target",),
)
def op_hide_decryption(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return _cr.hide_decryption(
        game,
        str(args["target"]).upper(),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    action="transport_units",
    tool="hoi4_transport_units",
    capability="military",
    tier=1,
    write=True,
    description="Order divisions or an orders_group to sea-transport to a friendly naval-base province (CTransportUnitCommand).",
    properties={
        "tag": _STR,
        "target_province": _INT,
        "divisions": _STR_ARR,
        "orders_group": _STR,
        "source_province": _INT,
        "force_move": _BOOL,
        "clear_existing": _BOOL,
        "dry_run": _BOOL,
    },
    required=("target_province",),
    aliases={"target": "target_province", "source": "source_province"},
)
def op_transport_units(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return _tu.transport_units(
        game,
        int(args["target_province"]),
        divisions=args.get("divisions"),
        orders_group=args.get("orders_group"),
        source_province=args.get("source_province"),
        force_move=bool(args.get("force_move", False)),
        clear_existing=bool(args.get("clear_existing", True)),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    topic="operations_catalog",
    capability="intel",
    tier=1,
    write=False,
    description="Read-only live COperationsDatabase catalog mapping operation keys to integer operation IDs.",
    properties={"filter_text": _STR},
    aliases={"filter": "filter_text"},
)
def op_operations_catalog(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    rows = _oc.read_live_operations_catalog(game)
    flt = str(args.get("filter_text") or "").strip().lower()
    if flt:
        rows = [r for r in rows if flt in str(r.get("key") or "").lower()]
    return {"ok": True, "count": len(rows), "operations": rows}
