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
from . import logistics_ops as _lo
from . import operations_catalog as _oc
from . import tactical_ops as _to
from . import transport_unit as _tu
from ._registry import operation

_STR = {"type": "string"}
_INT = {"type": "integer"}
_BOOL = {"type": "boolean"}
_INT_OR_STR = {"type": ["integer", "string"]}
_INT_ARR = {"type": "array", "items": _INT}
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


@operation(
    action="set_army_motorization",
    tool="hoi4_set_army_motorization",
    capability="military",
    tier=1,
    write=True,
    description="Set army/army-group supply motorization level: 0=cavalry, 1=motorized, 2=heavy_motorized (CSetOrderGroupMotorizationCommand).",
    properties={"tag": _STR, "orders_group": _INT_OR_STR, "level": _INT_OR_STR, "dry_run": _BOOL},
    required=("orders_group", "level"),
    aliases={"army": "orders_group", "group": "orders_group"},
)
def op_set_army_motorization(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return _lo.set_army_motorization(
        game,
        args["orders_group"],
        args["level"],
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    action="build_railway",
    tool="hoi4_build_railway",
    capability="economy",
    tier=1,
    write=True,
    description="Queue railway construction/upgrade along an adjacent province path (CBuildRailwayCommand, level 1..5).",
    properties={"tag": _STR, "provinces": _INT_ARR, "level": _INT, "move_to_top": _BOOL, "dry_run": _BOOL},
    required=("provinces",),
)
def op_build_railway(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return _lo.build_railway(
        game,
        args["provinces"],
        level=int(args.get("level", 1)),
        move_to_top=bool(args.get("move_to_top", False)),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    action="set_naval_region_access",
    tool="hoi4_set_naval_region_access",
    capability="navy",
    tier=1,
    write=True,
    description="Set sea-zone access level (allowed/avoid/blocked or 0/1/2) to protect convoys/troopships (CSetNavalRegionAccessCommand).",
    properties={"tag": _STR, "regions": _INT_ARR, "access": _INT_OR_STR, "reset_all": _BOOL, "dry_run": _BOOL},
    required=(),
)
def op_set_naval_region_access(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return _lo.set_naval_region_access(
        game,
        args.get("regions") or (),
        access=args.get("access", "blocked"),
        reset_all=bool(args.get("reset_all", False)),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    action="set_max_repair_factories",
    tool="hoi4_set_max_repair_factories",
    capability="economy",
    tier=1,
    write=True,
    description="Set max civilian factories allowed for automatic building repairs (CSetMaxAllowedRepairFactoriesCommand).",
    properties={"tag": _STR, "max_factories": _INT, "dry_run": _BOOL},
    required=("max_factories",),
    aliases={"factories": "max_factories"},
)
def op_set_max_repair_factories(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return _lo.set_max_repair_factories(
        game,
        int(args["max_factories"]),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    action="set_equipment_priority",
    tool="hoi4_set_equipment_priority",
    capability="economy",
    tier=1,
    write=True,
    description="Set national equipment allocation priority (low/medium/high or 0/1/2) for reinforcement, upgrade, or garrison.",
    properties={"tag": _STR, "category": _STR, "priority": _INT_OR_STR, "dry_run": _BOOL},
    required=("category", "priority"),
)
def op_set_equipment_priority(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return _lo.set_equipment_priority(
        game,
        str(args["category"]),
        args["priority"],
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    action="set_production_convert",
    tool="hoi4_set_production_convert",
    capability="economy",
    tier=1,
    write=True,
    description="Toggle stockpile equipment conversion on a production line (CSetProductionLineConvertCommand).",
    properties={"tag": _STR, "line": _INT_OR_STR, "convert": _BOOL, "dry_run": _BOOL},
    required=("line",),
)
def op_set_production_convert(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return _lo.set_production_convert(
        game,
        args["line"],
        convert=bool(args.get("convert", True)),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    action="set_main_garrison_template",
    tool="hoi4_set_main_garrison_template",
    capability="occupation",
    tier=1,
    write=True,
    description="Switch the default national occupation garrison division template (CSetMainGarrisonTemplateCommand).",
    properties={"tag": _STR, "template": _INT_OR_STR, "dry_run": _BOOL},
    required=("template",),
)
def op_set_main_garrison_template(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return _lo.set_main_garrison_template(
        game,
        args["template"],
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    action="strategic_redeploy",
    tool="hoi4_strategic_redeploy",
    capability="military",
    tier=1,
    write=True,
    description="Order divisions or an orders_group to strategically redeploy by rail to target_province (CStrategicRedeploymentCommand).",
    properties={"tag": _STR, "target_province": _INT, "divisions": _STR_ARR, "orders_group": _INT_OR_STR, "append": _BOOL, "dry_run": _BOOL},
    required=("target_province",),
    aliases={"target": "target_province"},
)
def op_strategic_redeploy(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return _to.strategic_redeploy(
        game,
        int(args["target_province"]),
        divisions=args.get("divisions"),
        orders_group=args.get("orders_group"),
        append=bool(args.get("append", False)),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    action="deploy_training_line",
    tool="hoi4_deploy_training_line",
    capability="military",
    tier=1,
    write=True,
    description="Force early emergency deployment of a training conveyor line (CDeployConveyorLineCommand).",
    properties={"tag": _STR, "conveyor_index": _INT, "conveyor_handle": _INT_OR_STR, "dry_run": _BOOL},
    required=(),
    aliases={"index": "conveyor_index", "line": "conveyor_index"},
)
def op_deploy_training_line(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return _to.deploy_training_line(
        game,
        conveyor_index=args.get("conveyor_index"),
        conveyor_handle=args.get("conveyor_handle"),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    action="disband_divisions",
    tool="hoi4_disband_divisions",
    capability="military",
    tier=1,
    write=True,
    description="Disband specified divisions to return manpower and equipment to stockpile (CDeleteUnitCommand).",
    properties={"tag": _STR, "divisions": _STR_ARR, "force_without_return": _BOOL, "dry_run": _BOOL},
    required=("divisions",),
)
def op_disband_divisions(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return _to.disband_divisions(
        game,
        args["divisions"],
        force_without_return=bool(args.get("force_without_return", False)),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    action="bypass_focus",
    tool="hoi4_bypass_focus",
    capability="politics",
    tier=1,
    write=True,
    description="Bypass a national focus whose bypass trigger is satisfied (CBypassNationalFocusCommand).",
    properties={"tag": _STR, "focus_key": _STR, "dry_run": _BOOL},
    required=("focus_key",),
    aliases={"focus": "focus_key", "key": "focus_key"},
)
def op_bypass_focus(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return _to.bypass_focus(
        game,
        str(args["focus_key"]),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    action="set_scorched_state",
    tool="hoi4_set_scorched_state",
    capability="military",
    tier=1,
    write=True,
    description="Toggle scorched earth on a state to destroy railways/infrastructure ahead of enemy advance (CSetScorchedStateCommand).",
    properties={"tag": _STR, "state_id": _INT, "scorched": _BOOL, "dry_run": _BOOL},
    required=("state_id",),
    aliases={"state": "state_id"},
)
def op_set_scorched_state(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return _to.set_scorched_state(
        game,
        int(args["state_id"]),
        scorched=bool(args.get("scorched", True)),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )
