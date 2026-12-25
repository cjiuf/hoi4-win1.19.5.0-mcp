# -*- coding: utf-8 -*-
"""海军指挥部、舰队挂将、交战/侵略优先级、维修模式、自动补充、合并与分离维修 Full 工具薄壳。"""
from __future__ import annotations

from game_model import navy_ext as _ne

from .common import TAG, _STR, ensure_cmd_backend as _cmd_bk, game, tool

_BOOL = {"type": "boolean"}
_DRY = dict(_BOOL, description="true=仅预检不注入命令")
_STR_LIST = {"type": "array", "items": {"type": "string"}}


@tool("hoi4_naval_headquarters", "List naval headquarters handles and available admirals (CNavyLeader).", TAG)
def _naval_hqs(a):
    return _ne.list_naval_headquarters(game(), a.get("tag"))


@tool(
    "hoi4_assign_admiral_hq",
    "Assign an admiral (handle or key/name) to a naval headquarters (handle 'type:id').",
    dict(TAG, hq=_STR, admiral=_STR, dry_run=_DRY),
    ["hq", "admiral"],
)
def _assign_admiral_hq(a):
    return _ne.assign_admiral_to_hq(
        game(), a["hq"], a["admiral"], a.get("tag"), dry_run=bool(a.get("dry_run", False)), backend=_cmd_bk()
    )


@tool(
    "hoi4_remove_admiral_hq",
    "Remove the assigned admiral from a naval headquarters.",
    dict(TAG, hq=_STR, dry_run=_DRY),
    ["hq"],
)
def _remove_admiral_hq(a):
    return _ne.remove_admiral_from_hq(
        game(), a["hq"], a.get("tag"), dry_run=bool(a.get("dry_run", False)), backend=_cmd_bk()
    )


@tool("hoi4_navy_settings", "Read fleets and task force handles, engagement risk, repair priority, and auto-split.", TAG)
def _navy_settings(a):
    return _ne.list_fleet_settings(game(), a.get("tag"))


@tool(
    "hoi4_set_fleet_leader",
    "Assign or clear (admiral=None/'none') an admiral on a fleet.",
    dict(TAG, fleet=_STR, admiral=_STR, dry_run=_DRY),
    ["fleet"],
)
def _set_fleet_leader(a):
    return _ne.set_fleet_leader(
        game(), a["fleet"], a.get("admiral"), a.get("tag"), dry_run=bool(a.get("dry_run", False)), backend=_cmd_bk()
    )


@tool(
    "hoi4_set_navy_engagement",
    "Set engagement risk (do_not_engage/low_risk/medium_risk/high_risk/always_engage or 0..4) for task forces.",
    dict(TAG, task_forces=_STR_LIST, level=_STR, dry_run=_DRY),
    ["task_forces", "level"],
)
def _set_navy_engagement(a):
    return _ne.set_engagement(
        game(), a["task_forces"], a["level"], a.get("tag"), dry_run=bool(a.get("dry_run", False)), backend=_cmd_bk()
    )


@tool(
    "hoi4_set_navy_repair_mode",
    "Set repair priority (do_not_repair/low/medium/high or 0..3) and/or auto-split repair for task forces.",
    dict(TAG, task_forces=_STR_LIST, priority=_STR, auto_split=_BOOL, cancel_repair=_BOOL, dry_run=_DRY),
    ["task_forces"],
)
def _set_navy_repair_mode(a):
    return _ne.set_repair_mode(
        game(),
        a["task_forces"],
        priority=a.get("priority"),
        auto_split=a.get("auto_split"),
        cancel_repair=bool(a.get("cancel_repair", False)),
        tag=a.get("tag"),
        dry_run=bool(a.get("dry_run", False)),
        backend=_cmd_bk(),
    )


@tool(
    "hoi4_set_navy_auto_reinforce",
    "Enable or disable automatic reinforcement for task forces.",
    dict(TAG, task_forces=_STR_LIST, enabled=_BOOL, dry_run=_DRY),
    ["task_forces", "enabled"],
)
def _set_navy_auto_reinforce(a):
    return _ne.set_auto_reinforce(
        game(), a["task_forces"], bool(a["enabled"]), a.get("tag"), dry_run=bool(a.get("dry_run", False)), backend=_cmd_bk()
    )


@tool(
    "hoi4_merge_task_forces",
    "Merge two or more task forces into the first one.",
    dict(TAG, task_forces=_STR_LIST, dry_run=_DRY),
    ["task_forces"],
)
def _merge_task_forces(a):
    return _ne.merge_task_forces(
        game(), a["task_forces"], a.get("tag"), dry_run=bool(a.get("dry_run", False)), backend=_cmd_bk()
    )


@tool(
    "hoi4_detach_ships_repair",
    "Detach specific ships from a task force and send them to repair.",
    dict(TAG, task_force=_STR, ships=_STR_LIST, dry_run=_DRY),
    ["task_force", "ships"],
)
def _detach_ships_repair(a):
    return _ne.detach_ships_and_repair(
        game(), a["task_force"], a["ships"], a.get("tag"), dry_run=bool(a.get("dry_run", False)), backend=_cmd_bk()
    )
