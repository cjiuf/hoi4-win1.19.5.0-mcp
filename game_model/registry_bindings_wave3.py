# -*- coding: utf-8 -*-
"""第三波高价值陆/海/空/后勤/高级外交 L1 `@operation` 统一注册绑定（13 项）。

经由 `game_model/__init__.py::ensure_operations_loaded()` 幂等加载，
同时驱动 Full MCP（`mcp/tools/wave3_ops.py`）与 Compact Plan DSL（`mcp_server/compact/actions/`）。
"""
from __future__ import annotations

from typing import Any, Dict

from ._registry import operation
from .air_ops import (
    delete_air_wings,
    detach_air_wings,
    set_air_wing_aggressiveness,
    set_air_wing_day_night,
    split_air_wing,
)
from .diplomacy_ops import create_faction, request_foreign_manpower
from .theater_navy_ops import (
    merge_armies,
    navy_repair_now,
    set_naval_deployment_target,
    set_state_garrison_template,
    support_attack,
    update_supply_node_settings,
)

_STR: Dict[str, Any] = {"type": "string"}
_INT: Dict[str, Any] = {"type": "integer"}
_BOOL: Dict[str, Any] = {"type": "boolean"}
_INT_OR_STR: Dict[str, Any] = {"type": ["integer", "string"]}
_STR_ARR: Dict[str, Any] = {"type": "array", "items": _STR}
_INT_OR_STR_ARR: Dict[str, Any] = {"type": "array", "items": _INT_OR_STR}


# ===================================================================== 驻军 / 补给 / 陆海协同（6 项）

@operation(
    tool="hoi4_set_state_garrison_template",
    action="set_state_garrison_template",
    capability="occupation",
    tier=1,
    write=True,
    description="为指定占领州设置或清空单独驻军编制（CSetStateGarrisonTemplateCommand）。",
    properties={"tag": _STR, "state": _INT, "template": _INT_OR_STR, "dry_run": _BOOL},
    required=("state",),
)
def op_set_state_garrison_template(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return set_state_garrison_template(
        game,
        int(args["state"]),
        template=args.get("template"),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    tool="hoi4_update_supply_node_settings",
    action="update_supply_node_settings",
    capability="logistics",
    tier=1,
    write=True,
    description="调整补给枢纽摩托化等级（0/1/2）与盟友补给开关（CUpdateSupplyNodeCountrySettingsCommand）。",
    properties={
        "tag": _STR,
        "province": _INT,
        "motorization": _INT_OR_STR,
        "disable_for_allies": _BOOL,
        "dry_run": _BOOL,
    },
    required=("province",),
)
def op_update_supply_node_settings(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return update_supply_node_settings(
        game,
        int(args["province"]),
        motorization=args.get("motorization"),
        disable_for_allies=args.get("disable_for_allies"),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    tool="hoi4_navy_repair_now",
    action="navy_repair_now",
    capability="navy",
    tier=1,
    write=True,
    description="命令海军特遣队立即进港大修（CNavyRepairNowCommand）。",
    properties={"tag": _STR, "task_force": _INT_OR_STR, "port_province": _INT, "dry_run": _BOOL},
    required=("task_force",),
)
def op_navy_repair_now(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return navy_repair_now(
        game,
        args["task_force"],
        port_province=int(args.get("port_province", 0) or 0),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    tool="hoi4_set_naval_deployment_target",
    action="set_naval_deployment_target",
    capability="navy",
    tier=1,
    write=True,
    description="设置船坞产线新造舰艇的默认入列特遣队/舰队/港口（CSetNavalDeploymentTargetCommand）。",
    properties={
        "tag": _STR,
        "line": _INT_OR_STR,
        "task_force": _INT_OR_STR,
        "fleet": _INT_OR_STR,
        "port_province": _INT,
        "dry_run": _BOOL,
    },
    required=("line",),
)
def op_set_naval_deployment_target(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return set_naval_deployment_target(
        game,
        args["line"],
        task_force=args.get("task_force"),
        fleet=args.get("fleet"),
        port_province=int(args.get("port_province", 0) or 0),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    tool="hoi4_support_attack",
    action="support_attack",
    capability="land",
    tier=1,
    write=True,
    description="下达原地支援进攻命令，协助进攻目标省份但不前出、不丢堑壕（CSupportAttackCommand）。",
    properties={
        "tag": _STR,
        "target_province": _INT,
        "divisions": _STR_ARR,
        "orders_group": _INT_OR_STR,
        "dry_run": _BOOL,
    },
    required=("target_province",),
)
def op_support_attack(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return support_attack(
        game,
        int(args["target_province"]),
        divisions=args.get("divisions"),
        orders_group=args.get("orders_group"),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    tool="hoi4_merge_armies",
    action="merge_armies",
    capability="land",
    tier=1,
    write=True,
    description="将多个源集团军合并入目标集团军（CMergeArmiesCommand）。",
    properties={
        "tag": _STR,
        "target_army": _INT_OR_STR,
        "source_armies": _INT_OR_STR_ARR,
        "dry_run": _BOOL,
    },
    required=("target_army", "source_armies"),
)
def op_merge_armies(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return merge_armies(
        game,
        args["target_army"],
        list(args["source_armies"]),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


# ===================================================================== 空军联队控制（5 项）

@operation(
    tool="hoi4_set_air_wing_day_night",
    action="set_air_wing_day_night",
    capability="air",
    tier=1,
    write=True,
    description="设置空军联队昼夜出击时段：day(0) / night(1) / both(2)（CStratAirDayNightCommand）。",
    properties={"tag": _STR, "wing": _INT_OR_STR, "mode": _INT_OR_STR, "dry_run": _BOOL},
    required=("wing", "mode"),
)
def op_set_air_wing_day_night(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return set_air_wing_day_night(
        game,
        args["wing"],
        args["mode"],
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    tool="hoi4_set_air_wing_aggressiveness",
    action="set_air_wing_aggressiveness",
    capability="air",
    tier=1,
    write=True,
    description="设置空军联队出击激进度：normal(0) / low(1) / high(2)（CStratAirChangeAggressivnessCommand）。",
    properties={"tag": _STR, "wing": _INT_OR_STR, "level": _INT_OR_STR, "dry_run": _BOOL},
    required=("wing", "level"),
)
def op_set_air_wing_aggressiveness(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return set_air_wing_aggressiveness(
        game,
        args["wing"],
        args["level"],
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    tool="hoi4_split_air_wing",
    action="split_air_wing",
    capability="air",
    tier=1,
    write=True,
    description="拆分空军联队（可指定拆出架数 count，省略时默认对半拆分）（CStratAirSplitCommand）。",
    properties={"tag": _STR, "wing": _INT_OR_STR, "count": _INT, "dry_run": _BOOL},
    required=("wing",),
)
def op_split_air_wing(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return split_air_wing(
        game,
        args["wing"],
        count=args.get("count"),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    tool="hoi4_delete_air_wings",
    action="delete_air_wings",
    capability="air",
    tier=1,
    write=True,
    description="解散一个或多个空军联队并将飞机退回库存池（CDeleteAirWingCommand）。",
    properties={"tag": _STR, "wings": _INT_OR_STR_ARR, "dry_run": _BOOL},
    required=("wings",),
)
def op_delete_air_wings(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return delete_air_wings(
        game,
        list(args["wings"]),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    tool="hoi4_detach_air_wings",
    action="detach_air_wings",
    capability="air",
    tier=1,
    write=True,
    description="解除一个或多个空军联队对集团军的挂载（CDetachAirWingFromArmyCommand）。",
    properties={"tag": _STR, "wings": _INT_OR_STR_ARR, "dry_run": _BOOL},
    required=("wings",),
)
def op_detach_air_wings(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return detach_air_wings(
        game,
        list(args["wings"]),
        tag=args.get("tag"),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


# ===================================================================== 带参高级外交（2 项）

@operation(
    tool="hoi4_create_faction",
    action="create_faction",
    capability="diplomacy",
    tier=1,
    write=True,
    description="邀请目标国共同创建新阵营并指定阵营名称（CCreateFactionAction）。",
    properties={
        "tag": _STR,
        "target": _STR,
        "faction_name": _STR,
        "force": _BOOL,
        "dry_run": _BOOL,
    },
    required=("target", "faction_name"),
)
def op_create_faction(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return create_faction(
        game,
        str(args["target"]),
        str(args["faction_name"]),
        tag=args.get("tag"),
        force=bool(args.get("force", True)),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )


@operation(
    tool="hoi4_request_foreign_manpower",
    action="request_foreign_manpower",
    capability="diplomacy",
    tier=1,
    write=True,
    description="向傀儡或盟友请求外国驻军人力（CRequestForeignManpowerAction）。",
    properties={
        "tag": _STR,
        "target": _STR,
        "amount": _INT,
        "force": _BOOL,
        "dry_run": _BOOL,
    },
    required=("target", "amount"),
)
def op_request_foreign_manpower(game: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    return request_foreign_manpower(
        game,
        str(args["target"]),
        int(args["amount"]),
        tag=args.get("tag"),
        force=bool(args.get("force", True)),
        dry_run=bool(args.get("dry_run", False)),
        backend=args.get("_backend"),
    )
