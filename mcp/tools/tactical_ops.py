# -*- coding: utf-8 -*-
"""第二波高价值后勤/战区/工业/行政 Full MCP 薄壳工具（12 个，全量转发至 L1 @operation 注册表）。"""
from __future__ import annotations

from .common import TAG_DEFAULT, _BOOL, _INT, _STR, tool
from .extended_ops import _dispatch_registry_tool

_INT_ARR = {"type": "array", "items": _INT}
_STR_ARR = {"type": "array", "items": _STR}
_INT_OR_STR = {"description": "Integer index/value or string name/level"}


@tool(
    "hoi4_set_army_motorization",
    "Set supply motorization level for an army or army group: 0/cavalry, 1/motorized, 2/heavy_motorized (CSetOrderGroupMotorizationCommand).",
    dict(TAG_DEFAULT, orders_group=_INT_OR_STR, level=_INT_OR_STR, dry_run=_BOOL),
    ["orders_group", "level"],
)
def _set_army_motorization(a):
    return _dispatch_registry_tool("hoi4_set_army_motorization", a)


@tool(
    "hoi4_build_railway",
    "Queue railway construction or upgrade (level 1..5) along a contiguous list of province IDs (CBuildRailwayCommand).",
    dict(TAG_DEFAULT, provinces=_INT_ARR, level=_INT, move_to_top=_BOOL, dry_run=_BOOL),
    ["provinces"],
)
def _build_railway(a):
    return _dispatch_registry_tool("hoi4_build_railway", a)


@tool(
    "hoi4_set_naval_region_access",
    "Set sea-zone access (allowed=0, avoid=1, blocked=2) for strategic naval regions to keep convoys/troopships out of danger zones (CSetNavalRegionAccessCommand).",
    dict(TAG_DEFAULT, regions=_INT_ARR, access=_INT_OR_STR, reset_all=_BOOL, dry_run=_BOOL),
)
def _set_naval_region_access(a):
    return _dispatch_registry_tool("hoi4_set_naval_region_access", a)


@tool(
    "hoi4_set_max_repair_factories",
    "Set maximum civilian factories allowed for automatic building repairs (CSetMaxAllowedRepairFactoriesCommand).",
    dict(TAG_DEFAULT, max_factories=_INT, dry_run=_BOOL),
    ["max_factories"],
)
def _set_max_repair_factories(a):
    return _dispatch_registry_tool("hoi4_set_max_repair_factories", a)


@tool(
    "hoi4_set_equipment_priority",
    "Set national equipment priority (low/medium/high or 0/1/2) for category in {'reinforcement', 'upgrade', 'garrison'}.",
    dict(
        TAG_DEFAULT,
        category={"type": "string", "enum": ["reinforcement", "upgrade", "garrison"]},
        priority=_INT_OR_STR,
        dry_run=_BOOL,
    ),
    ["category", "priority"],
)
def _set_equipment_priority(a):
    return _dispatch_registry_tool("hoi4_set_equipment_priority", a)


@tool(
    "hoi4_set_production_convert",
    "Toggle stockpile equipment conversion on a production line (CSetProductionLineConvertCommand).",
    dict(TAG_DEFAULT, line=_INT_OR_STR, convert=_BOOL, dry_run=_BOOL),
    ["line"],
)
def _set_production_convert(a):
    return _dispatch_registry_tool("hoi4_set_production_convert", a)


@tool(
    "hoi4_set_main_garrison_template",
    "Switch the default national occupation garrison division template (CSetMainGarrisonTemplateCommand).",
    dict(TAG_DEFAULT, template=_INT_OR_STR, dry_run=_BOOL),
    ["template"],
)
def _set_main_garrison_template(a):
    return _dispatch_registry_tool("hoi4_set_main_garrison_template", a)


@tool(
    "hoi4_strategic_redeploy",
    "Strategically redeploy divisions or an orders_group by rail to target_province (CStrategicRedeploymentCommand).",
    dict(TAG_DEFAULT, target_province=_INT, divisions=_STR_ARR, orders_group=_INT_OR_STR, append=_BOOL, dry_run=_BOOL),
    ["target_province"],
)
def _strategic_redeploy(a):
    return _dispatch_registry_tool("hoi4_strategic_redeploy", a)


@tool(
    "hoi4_deploy_training_line",
    "Force early emergency deployment of an in-training division conveyor line (CDeployConveyorLineCommand).",
    dict(TAG_DEFAULT, conveyor_index=_INT, conveyor_handle=_INT_OR_STR, dry_run=_BOOL),
)
def _deploy_training_line(a):
    return _dispatch_registry_tool("hoi4_deploy_training_line", a)


@tool(
    "hoi4_disband_divisions",
    "Disband specified divisions to recover manpower and equipment (CDeleteUnitCommand).",
    dict(TAG_DEFAULT, divisions=_STR_ARR, force_without_return=_BOOL, dry_run=_BOOL),
    ["divisions"],
)
def _disband_divisions(a):
    return _dispatch_registry_tool("hoi4_disband_divisions", a)


@tool(
    "hoi4_bypass_focus",
    "Bypass a national focus when its bypass condition is satisfied (CBypassNationalFocusCommand).",
    dict(TAG_DEFAULT, focus_key=_STR, dry_run=_BOOL),
    ["focus_key"],
)
def _bypass_focus(a):
    return _dispatch_registry_tool("hoi4_bypass_focus", a)


@tool(
    "hoi4_set_scorched_state",
    "Toggle scorched earth on a state to destroy railways/infrastructure ahead of enemy advance (CSetScorchedStateCommand).",
    dict(TAG_DEFAULT, state_id=_INT, scorched=_BOOL, dry_run=_BOOL),
    ["state_id"],
)
def _set_scorched_state(a):
    return _dispatch_registry_tool("hoi4_set_scorched_state", a)
