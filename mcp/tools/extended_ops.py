# -*- coding: utf-8 -*-
"""扩展领域 Full MCP 工具（密码破译、空军联队新建、将领任命、防线/区域防卫、扩展外交、海军拓扑、跨海海运）。"""
from __future__ import annotations

from .common import TAG, TAG_DEFAULT, _BOOL, _INT, _STR, game, tool

_INT_ARR = {"type": "array", "items": _INT}
_STR_ARR = {"type": "array", "items": _STR}


@tool(
    "hoi4_cryptology_status",
    "Read-only La Resistance CCryptology department status and per-target decryption progress.",
    TAG,
)
def _cryptology_status(a):
    from game_model import cryptology as _cr
    return _cr.cryptology_status(game(), tag=a.get("tag"))


@tool(
    "hoi4_set_decryption",
    "Start (start=true) or stop (start=false) decrypting a target country's cipher (CStartStopDecryptionCommand).",
    dict(TAG_DEFAULT, target=_STR, start=_BOOL, dry_run=_BOOL),
    ["target"],
)
def _set_decryption(a):
    import cmdwin
    from game_model import cryptology as _cr
    return _cr.set_decryption(
        game(), str(a["target"]).upper(),
        start=bool(a.get("start", True)), tag=a.get("tag"),
        dry_run=bool(a.get("dry_run", False)), backend=cmdwin,
    )


@tool(
    "hoi4_activate_decryption_bonus",
    "Activate active decryption combat/intel bonuses against a decrypted target country (CActivateActiveDecryptionBonuses).",
    dict(TAG_DEFAULT, target=_STR, dry_run=_BOOL),
    ["target"],
)
def _activate_decryption_bonus(a):
    import cmdwin
    from game_model import cryptology as _cr
    return _cr.activate_decryption_bonus(
        game(), str(a["target"]).upper(), tag=a.get("tag"),
        dry_run=bool(a.get("dry_run", False)), backend=cmdwin,
    )


@tool(
    "hoi4_hide_decryption",
    "Hide a target country's decryption entry in the cryptology panel (CHideDecryptionCommand).",
    dict(TAG_DEFAULT, target=_STR, dry_run=_BOOL),
    ["target"],
)
def _hide_decryption(a):
    import cmdwin
    from game_model import cryptology as _cr
    return _cr.hide_decryption(
        game(), str(a["target"]).upper(), tag=a.get("tag"),
        dry_run=bool(a.get("dry_run", False)), backend=cmdwin,
    )


@tool(
    "hoi4_deploy_air_wing",
    "Deploy a new air wing from stockpile to an airbase (CDeployAirWingCommand). Pass state_id or airbase_handle plus equipment or variant_ptr.",
    dict(
        TAG_DEFAULT,
        state_id=_INT,
        airbase_handle=_STR,
        equipment=_STR,
        variant_ptr=_STR,
        amount=_INT,
        exile_tag_id=_INT,
        dry_run=_BOOL,
    ),
)
def _deploy_air_wing(a):
    ab = a.get("airbase_handle")
    ab_i = int(ab, 0) if isinstance(ab, str) and ab.strip() else ab
    return game().deploy_air_wing(
        tag=a.get("tag"),
        state_id=a.get("state_id"),
        airbase_handle=ab_i,
        equipment=a.get("equipment"),
        variant_ptr=a.get("variant_ptr"),
        amount=int(a.get("amount") or 100),
        exile_tag_id=int(a.get("exile_tag_id") or 0),
        dry_run=bool(a.get("dry_run", False)),
    )


@tool(
    "hoi4_set_army_leader",
    "Assign or unassign a general for an army/orders_group (CSetArmyLeaderCommand). Omit leader to unassign.",
    dict(TAG_DEFAULT, orders_group=_STR, leader=_STR, flag=_INT, dry_run=_BOOL),
    ["orders_group"],
)
def _set_army_leader(a):
    return game().set_army_leader(
        tag=a.get("tag"),
        orders_group=a["orders_group"],
        leader=a.get("leader"),
        flag=int(a.get("flag") or 0),
        dry_run=bool(a.get("dry_run", False)),
    )


@tool(
    "hoi4_order_new_fallback",
    "Create a native fallback line order for an army (COrderNewFallbackCommand).",
    dict(TAG_DEFAULT, orders_group=_STR, province_ids=_INT_ARR, division_handles=_STR_ARR, dry_run=_BOOL),
    ["orders_group", "province_ids"],
)
def _order_new_fallback(a):
    return game().order_new_fallback(
        tag=a.get("tag"),
        orders_group=a["orders_group"],
        province_ids=a["province_ids"],
        division_handles=a.get("division_handles"),
        dry_run=bool(a.get("dry_run", False)),
    )


@tool(
    "hoi4_create_area_defense",
    "Create an area defense (garrison) order for an army across non-empty state_ids (CCreateAreaDefenseCommand).",
    dict(TAG_DEFAULT, orders_group=_STR, state_ids=_INT_ARR, flags=_INT, dry_run=_BOOL),
    ["orders_group", "state_ids"],
)
def _create_area_defense(a):
    return game().create_area_defense(
        a["orders_group"],
        a["state_ids"],
        flags=int(a["flags"]) if a.get("flags") is not None else 0x1F,
        tag=a.get("tag"),
        dry_run=bool(a.get("dry_run", False)),
    )


@tool(
    "hoi4_edit_area_defense_states",
    "Replace or toggle states on an area defense order (CEditAreaDefenseStateCommand).",
    dict(
        TAG_DEFAULT,
        orders_group=_STR,
        order_id=_INT,
        state_ids=_INT_ARR,
        replace=_BOOL,
        mode={"type": "string", "enum": ["replace", "toggle"]},
        dry_run=_BOOL,
    ),
    ["orders_group", "order_id", "state_ids"],
)
def _edit_area_defense_states(a):
    return game().edit_area_defense_states(
        a["orders_group"],
        int(a["order_id"]),
        a["state_ids"],
        replace=bool(a.get("replace", True)),
        mode=a.get("mode"),
        tag=a.get("tag"),
        dry_run=bool(a.get("dry_run", False)),
    )


@tool(
    "hoi4_set_area_defense_setting",
    "Toggle a 16-bit setting bitmask on an area defense order (CSetAreaDefenseSettingCommand).",
    dict(TAG_DEFAULT, orders_group=_STR, order_id=_INT, flag_mask=_INT, enabled=_BOOL, dry_run=_BOOL),
    ["orders_group", "order_id", "flag_mask", "enabled"],
)
def _set_area_defense_setting(a):
    return game().set_area_defense_setting(
        a["orders_group"],
        int(a["order_id"]),
        int(a["flag_mask"]),
        bool(a["enabled"]),
        tag=a.get("tag"),
        dry_run=bool(a.get("dry_run", False)),
    )


@tool(
    "hoi4_send_state_control",
    "Ask for (kind='ask') or give (kind='give') occupied state control to an ally (CAskForStateControlAction / CGiveStateControlAction).",
    dict(
        TAG_DEFAULT,
        kind={"type": "string", "enum": ["ask", "give"]},
        target=_STR,
        state_ids=_INT_ARR,
        force=_BOOL,
        dry_run=_BOOL,
    ),
    ["kind", "target", "state_ids"],
)
def _send_state_control(a):
    import _diplo_extended as _de
    import cmdwin
    return _de.send_state_control_action(
        game(),
        str(a["kind"]).lower(),
        str(a["target"]).upper(),
        a["state_ids"],
        tag=a.get("tag"),
        force=bool(a.get("force", True)),
        dry_run=bool(a.get("dry_run", False)),
        cmdwin_mod=cmdwin,
    )


@tool(
    "hoi4_send_volunteers",
    "Send volunteer divisions (and optional air volunteers) to a target country (CSendVolunteerAction).",
    dict(
        TAG_DEFAULT,
        target=_STR,
        division_handles=_STR_ARR,
        send_air_volunteers=_BOOL,
        force=_BOOL,
        dry_run=_BOOL,
    ),
    ["target", "division_handles"],
)
def _send_volunteers(a):
    import _diplo_extended as _de
    import cmdwin
    return _de.send_volunteer_action(
        game(),
        str(a["target"]).upper(),
        a["division_handles"],
        tag=a.get("tag"),
        send_air_volunteers=bool(a.get("send_air_volunteers", False)),
        force=bool(a.get("force", True)),
        dry_run=bool(a.get("dry_run", False)),
        cmdwin_mod=cmdwin,
    )


@tool(
    "hoi4_naval_topology",
    "Read-only live strategic naval dominance topology across sea zones (CNavalRegionDominance).",
    dict(TAG, regions=_INT_ARR),
)
def _naval_topology(a):
    import _naval_topology as _nt
    import front_topology as _ft
    import navalops_win as _nw
    return _nt.build_naval_topology(
        game(),
        tag=a.get("tag"),
        regions=a.get("regions"),
        nw_mod=_nw,
        strategic_regions=_ft.load_strategic_regions(),
    )


@tool(
    "hoi4_transport_units",
    "Order divisions or an orders_group to sea-transport to a friendly naval-base province (CTransportUnitCommand).",
    dict(
        TAG_DEFAULT,
        target_province=_INT,
        divisions=_STR_ARR,
        orders_group=_STR,
        source_province=_INT,
        force_move=_BOOL,
        clear_existing=_BOOL,
        dry_run=_BOOL,
    ),
    ["target_province"],
)
def _transport_units(a):
    import cmdwin
    from game_model import transport_unit as _tu
    return _tu.transport_units(
        game(),
        int(a["target_province"]),
        divisions=a.get("divisions"),
        orders_group=a.get("orders_group"),
        source_province=a.get("source_province"),
        force_move=bool(a.get("force_move", False)),
        clear_existing=bool(a.get("clear_existing", True)),
        tag=a.get("tag"),
        dry_run=bool(a.get("dry_run", False)),
        backend=cmdwin,
    )
