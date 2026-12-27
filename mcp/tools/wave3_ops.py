# -*- coding: utf-8 -*-
"""第三波高价值陆/海/空/后勤/高级外交 Full MCP 薄壳工具（13 个，全量转发至 L1 @operation 注册表）。"""
from __future__ import annotations

from .common import TAG_DEFAULT, _BOOL, _INT, _STR, tool
from .extended_ops import _dispatch_registry_tool

_STR_ARR = {"type": "array", "items": _STR}
_INT_OR_STR = {"description": "Integer index/value or string name/handle/pointer"}
_INT_OR_STR_ARR = {"type": "array", "items": _INT_OR_STR}


@tool(
    "hoi4_set_state_garrison_template",
    "Set or clear (omit template) a per-state occupation garrison division template override (CSetStateGarrisonTemplateCommand).",
    dict(TAG_DEFAULT, state=_INT, template=_INT_OR_STR, dry_run=_BOOL),
    ["state"],
)
def _set_state_garrison_template(a):
    return _dispatch_registry_tool("hoi4_set_state_garrison_template", a)


@tool(
    "hoi4_update_supply_node_settings",
    "Update a supply hub's motorization level (0/cavalry, 1/motorized, 2/heavy) and/or disable_for_allies toggle (CUpdateSupplyNodeCountrySettingsCommand).",
    dict(TAG_DEFAULT, province=_INT, motorization=_INT_OR_STR, disable_for_allies=_BOOL, dry_run=_BOOL),
    ["province"],
)
def _update_supply_node_settings(a):
    return _dispatch_registry_tool("hoi4_update_supply_node_settings", a)


@tool(
    "hoi4_navy_repair_now",
    "Order a naval task force to immediately return to port for repairs; port_province=0 picks nearest naval base (CNavyRepairNowCommand).",
    dict(TAG_DEFAULT, task_force=_INT_OR_STR, port_province=_INT, dry_run=_BOOL),
    ["task_force"],
)
def _navy_repair_now(a):
    return _dispatch_registry_tool("hoi4_navy_repair_now", a)


@tool(
    "hoi4_set_naval_deployment_target",
    "Set default deployment target (task_force, fleet, or port_province) for ships produced by a dockyard line (CSetNavalDeploymentTargetCommand).",
    dict(TAG_DEFAULT, line=_INT_OR_STR, task_force=_INT_OR_STR, fleet=_INT_OR_STR, port_province=_INT, dry_run=_BOOL),
    ["line"],
)
def _set_naval_deployment_target(a):
    return _dispatch_registry_tool("hoi4_set_naval_deployment_target", a)


@tool(
    "hoi4_support_attack",
    "Order divisions or an orders_group to support-attack target_province without advancing after victory (CSupportAttackCommand).",
    dict(TAG_DEFAULT, target_province=_INT, divisions=_STR_ARR, orders_group=_INT_OR_STR, dry_run=_BOOL),
    ["target_province"],
)
def _support_attack(a):
    return _dispatch_registry_tool("hoi4_support_attack", a)


@tool(
    "hoi4_merge_armies",
    "Merge one or more source_armies into target_army (CMergeArmiesCommand).",
    dict(TAG_DEFAULT, target_army=_INT_OR_STR, source_armies=_INT_OR_STR_ARR, dry_run=_BOOL),
    ["target_army", "source_armies"],
)
def _merge_armies(a):
    return _dispatch_registry_tool("hoi4_merge_armies", a)


@tool(
    "hoi4_set_air_wing_day_night",
    "Set an air wing's day/night operating schedule: day(0), night(1), or both(2) (CStratAirDayNightCommand).",
    dict(TAG_DEFAULT, wing=_INT_OR_STR, mode=_INT_OR_STR, dry_run=_BOOL),
    ["wing", "mode"],
)
def _set_air_wing_day_night(a):
    return _dispatch_registry_tool("hoi4_set_air_wing_day_night", a)


@tool(
    "hoi4_set_air_wing_aggressiveness",
    "Set an air wing's mission aggressiveness: normal(0), low(1), or high(2) (CStratAirChangeAggressivnessCommand).",
    dict(TAG_DEFAULT, wing=_INT_OR_STR, level=_INT_OR_STR, dry_run=_BOOL),
    ["wing", "level"],
)
def _set_air_wing_aggressiveness(a):
    return _dispatch_registry_tool("hoi4_set_air_wing_aggressiveness", a)


@tool(
    "hoi4_split_air_wing",
    "Split an air wing into two wings; optional count specifies planes in the new wing (defaults to half) (CStratAirSplitCommand).",
    dict(TAG_DEFAULT, wing=_INT_OR_STR, count=_INT, dry_run=_BOOL),
    ["wing"],
)
def _split_air_wing(a):
    return _dispatch_registry_tool("hoi4_split_air_wing", a)


@tool(
    "hoi4_delete_air_wings",
    "Disband one or more air wings and return their aircraft to the stockpile (CDeleteAirWingCommand).",
    dict(TAG_DEFAULT, wings=_INT_OR_STR_ARR, dry_run=_BOOL),
    ["wings"],
)
def _delete_air_wings(a):
    return _dispatch_registry_tool("hoi4_delete_air_wings", a)


@tool(
    "hoi4_detach_air_wings",
    "Detach one or more air wings from their assigned armies (CDetachAirWingFromArmyCommand).",
    dict(TAG_DEFAULT, wings=_INT_OR_STR_ARR, dry_run=_BOOL),
    ["wings"],
)
def _detach_air_wings(a):
    return _dispatch_registry_tool("hoi4_detach_air_wings", a)


@tool(
    "hoi4_create_faction",
    "Create a new faction with a target country and custom faction_name (CCreateFactionAction).",
    dict(TAG_DEFAULT, target=_STR, faction_name=_STR, force=_BOOL, dry_run=_BOOL),
    ["target", "faction_name"],
)
def _create_faction(a):
    return _dispatch_registry_tool("hoi4_create_faction", a)


@tool(
    "hoi4_request_foreign_manpower",
    "Request foreign garrison manpower from a subject or ally (CRequestForeignManpowerAction).",
    dict(TAG_DEFAULT, target=_STR, amount=_INT, force=_BOOL, dry_run=_BOOL),
    ["target", "amount"],
)
def _request_foreign_manpower(a):
    return _dispatch_registry_tool("hoi4_request_foreign_manpower", a)


# ===================================================================== Wave 4: 远征军 / 租借 / 国际军火市场（6 项）

_OBJ = {"type": "object"}
_NUM = {"type": "number"}


@tool(
    "hoi4_send_expeditionary_force",
    "Send specified divisions or an orders_group as expeditionary forces to an ally (CSendExpeditionaryForceAction).",
    dict(TAG_DEFAULT, target=_STR, divisions=_STR_ARR, orders_group=_INT_OR_STR, force=_BOOL, dry_run=_BOOL),
    ["target"],
)
def _send_expeditionary_force(a):
    return _dispatch_registry_tool("hoi4_send_expeditionary_force", a)


@tool(
    "hoi4_send_lend_lease",
    "Send Lend-Lease equipment (once/monthly/production_pct dicts mapping variant key/ptr to amount) and/or fuel to a target country (CLendLeaseAction).",
    dict(
        TAG_DEFAULT,
        target=_STR,
        once=_OBJ,
        monthly=_OBJ,
        production_pct=_OBJ,
        fuel_daily=_NUM,
        fuel_percentage=_NUM,
        force=_BOOL,
        dry_run=_BOOL,
    ),
    ["target"],
)
def _send_lend_lease(a):
    return _dispatch_registry_tool("hoi4_send_lend_lease", a)


@tool(
    "hoi4_market_sell_equipment",
    "Reserve stockpile equipment for sale on the International Market (reserve={variant: count}) or release it back to stockpile (release={variant: count}) (CMarketStockpileEquipmentTransferCommand).",
    dict(TAG_DEFAULT, reserve=_OBJ, release=_OBJ, dry_run=_BOOL),
)
def _market_sell_equipment(a):
    return _dispatch_registry_tool("hoi4_market_sell_equipment", a)


@tool(
    "hoi4_market_clear_stockpile",
    "Clear all equipment currently listed for sale on the International Market back into national stockpile (CMarketStockpileClearCommand).",
    dict(TAG_DEFAULT, dry_run=_BOOL),
)
def _market_clear_stockpile(a):
    return _dispatch_registry_tool("hoi4_market_clear_stockpile", a)


@tool(
    "hoi4_market_set_automation",
    "Toggle automatic approval of incoming International Market access requests (CSetMarketRequestAutomationOptionsCommand).",
    dict(TAG_DEFAULT, auto_accept=_BOOL, dry_run=_BOOL),
    ["auto_accept"],
)
def _market_set_automation(a):
    return _dispatch_registry_tool("hoi4_market_set_automation", a)


@tool(
    "hoi4_market_purchase_equipment",
    "Submit an International Market purchase contract to seller for equipments={variant: count} paying with factories (1..15) civilian factories (CRequestEquipmentPurchaseAction).",
    dict(TAG_DEFAULT, seller=_STR, equipments=_OBJ, factories=_INT, force=_BOOL, dry_run=_BOOL),
    ["seller", "equipments"],
)
def _market_purchase_equipment(a):
    return _dispatch_registry_tool("hoi4_market_purchase_equipment", a)
