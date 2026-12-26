# -*- coding: utf-8 -*-
"""陆军战线、矛头、伞降、海军登陆、空军与海军任务动作处理器（19 个）。"""
from __future__ import annotations

from . import parse_ptr_list, register_action, resolve_og_ptr


@register_action("plan_front_allocation")
def _act_plan_front_allocation(g, args, t):
    import macros as _mc
    return _mc.plan_front_allocation(
        g, target_tag=str(args["target"]).upper(), tag=t,
        reserve_ratio=float(args.get("reserve_ratio", 0.12)),
        min_reserve=int(args.get("min_reserve", 4)),
        execute=bool(args.get("execute", False)),
        allow_understrength=bool(args.get("allow_understrength", False)),
    )


@register_action("add_to_army")
def _act_add_to_army(g, args, t):
    return g.add_divisions_to_army(
        orders_group=args["orders_group"], divisions=args.get("divisions"),
        count=args.get("count"), from_army=args.get("from_army"), order_id=args.get("order_id"),
        tag=t, move_to_province=args.get("move_to_province"),
        spread=bool(args.get("spread", True)), max_per_province=args.get("max_per_province"),
    )


@register_action("delete_order")
def _act_delete_order(g, args, t):
    og_ptr, err = resolve_og_ptr(g, args["orders_group"], t)
    if err is not None:
        return err
    # 硬守安全红线：Plan DSL 禁止单独删除 type-1 子命令（allow_child 恒为 False），防 0xB2E62E 崩溃
    return g.delete_order(og_ptr, int(args["order_id"]), allow_child=False)


@register_action("purge_orders")
def _act_purge_orders(g, args, t):
    return g.purge_empty_orders(t)


@register_action("reset_battleplans")
def _act_reset_battleplans(g, args, t):
    return g.reset_battleplans(t)


@register_action("army_battleplan")
def _act_army_battleplan(g, args, t):
    return g.activate_army_battleplans(
        str(args["enemy_tag"]).upper(), t, bool(args.get("force", False)),
        int(args.get("wait_seconds") or 0),
        armies=args.get("armies"), split=bool(args.get("split", True)),
    )


@register_action("offensive_line")
def _act_offensive_line(g, args, t):
    og_ptr, err = resolve_og_ptr(g, args["orders_group"], t)
    if err is not None:
        return err
    return g.offensive_line(
        og_ptr, int(args["parent_order_id"]), provinces=args.get("provinces") or [],
        divisions=parse_ptr_list(args.get("divisions")),
        enemy_tag=args.get("enemy_tag"), depth=int(args.get("depth", 1)),
        enabled=args.get("enabled"),
    )


@register_action("set_army_role")
def _act_set_army_role(g, args, t):
    import divreserve as _dr
    return _dr.set_army_role(g, args["orders_group"], str(args["role"]), tag=t)


@register_action("set_spearhead_task")
def _act_set_spearhead_task(g, args, t):
    import divreserve as _dr
    return _dr.set_spearhead_task(
        g, args["orders_group"], str(args["target_enemy"]).upper(),
        target_provinces=args.get("target_provinces"),
        mode=str(args.get("mode", "encircle")),
        max_tiles=int(args.get("max_tiles") or 3), tag=t,
    )


@register_action("clear_spearhead_task")
def _act_clear_spearhead_task(g, args, t):
    import divreserve as _dr
    return _dr.clear_spearhead_task(
        g, orders_group=args.get("orders_group"),
        reset_role=bool(args.get("reset_role", False)), tag=t,
    )


@register_action("paradrop")
def _act_paradrop(g, args, t):
    og_ptr, err = resolve_og_ptr(g, args["orders_group"], t)
    if err is not None:
        return err
    return g.paradrop(
        og_ptr, source_province=args.get("source"), target_province=int(args["target"]),
        divisions=parse_ptr_list(args.get("divisions")),
        order_id=int(args.get("order_id") or 0),
        confirm=bool(args.get("confirm", False)), dry_run=bool(args.get("dry_run", False)),
        replace_existing=bool(args.get("replace_existing", False)),
        allow_duplicate=bool(args.get("allow_duplicate", False)),
    )


@register_action("arm_paradrop_assault")
def _act_arm_paradrop_assault(g, args, t):
    import paradrop_sm as _psm
    return _psm.arm_paradrop_assault(
        g, args["orders_group"], int(args["target_province"]), str(args["target_enemy"]).upper(),
        source_province=args.get("source_province"), air_region=args.get("air_region"),
        min_air_superiority=float(args.get("min_air_superiority", 0.70)),
        min_transport_planes=int(args.get("min_transport_planes", 50)),
        auto_transfer_transport=bool(args.get("auto_transfer_transport", False)),
        tag=t, dry_run=bool(args.get("dry_run", False)),
    )


@register_action("disarm_paradrop_assault")
def _act_disarm_paradrop_assault(g, args, t):
    import paradrop_sm as _psm
    return _psm.disarm_paradrop_assault(g, tag=t, reason=str(args.get("reason") or "manual_disarm"))


@register_action("naval_invasion")
def _act_naval_invasion(g, args, t):
    return g.naval_invasion(
        args["orders_group"], source_province=int(args["source"]), target_province=int(args["target"]),
        divisions=parse_ptr_list(args.get("divisions")),
        order_id=int(args.get("order_id") or 0),
        confirm=bool(args.get("confirm", False)), dry_run=bool(args.get("dry_run", False)),
        replace_existing=bool(args.get("replace_existing", False)),
        allow_duplicate=bool(args.get("allow_duplicate", False)), tag=t,
    )


@register_action("arm_coastal_assault")
def _act_arm_coastal_assault(g, args, t):
    import paradrop_sm as _psm
    return _psm.arm_coastal_assault(
        g, naval_orders_group=args["naval_orders_group"],
        naval_source_province=int(args["naval_source_province"]),
        naval_target_province=int(args["naval_target_province"]),
        target_enemy=str(args["target_enemy"]).upper(),
        naval_order_id=int(args.get("naval_order_id") or 0),
        sea_regions=args.get("sea_regions"),
        min_naval_supremacy=float(args.get("min_naval_supremacy", 0.50)),
        paradrop_orders_group=args.get("paradrop_orders_group"),
        paradrop_source_province=args.get("paradrop_source_province"),
        paradrop_target_province=args.get("paradrop_target_province"),
        air_region=args.get("air_region"),
        min_air_superiority=float(args.get("min_air_superiority", 0.70)),
        min_transport_planes=int(args.get("min_transport_planes", 50)),
        tag=t, dry_run=bool(args.get("dry_run", False)),
    )


@register_action("disarm_coastal_assault")
def _act_disarm_coastal_assault(g, args, t):
    import paradrop_sm as _psm
    return _psm.disarm_coastal_assault(g, tag=t, reason=str(args.get("reason") or "manual_disarm"))


@register_action("air_mission")
def _act_air_mission(g, args, t):
    return g.air_mission(
        wings=args.get("wings") or "all", mission=args.get("mission", 0),
        flag1=args.get("flag1"), flag2=args.get("flag2"), tag=t,
    )


@register_action("air_transfer")
def _act_air_transfer(g, args, t):
    return g.air_transfer(
        wings=args["wings"], target_state=args.get("target_state"),
        target_province=args.get("target_province"),
        to_reserve=bool(args.get("to_reserve", False)),
        keep_army=bool(args.get("keep_army", False)),
        region_id=int(args.get("region_id") or 0),
        mission=args.get("mission", 0), tag=t, dry_run=bool(args.get("dry_run", False)),
    )


@register_action("naval_mission")
def _act_naval_mission(g, args, t):
    return g.naval_mission(
        fleet=args.get("fleet"), task_force=args.get("task_force"),
        mission=args.get("mission", 0), regions=args.get("regions"),
        remove_regions=args.get("remove_regions"),
        stand_down=bool(args.get("stand_down", False)), tag=t,
    )


@register_action("assign_admiral_hq")
def _act_assign_admiral_hq(g, args, t):
    import cmdwin
    from game_model import navy_ext as _ne
    return _ne.assign_admiral_to_hq(g, args["hq"], args["admiral"], t, dry_run=bool(args.get("dry_run", False)), backend=cmdwin)


@register_action("remove_admiral_hq")
def _act_remove_admiral_hq(g, args, t):
    import cmdwin
    from game_model import navy_ext as _ne
    return _ne.remove_admiral_from_hq(g, args["hq"], t, dry_run=bool(args.get("dry_run", False)), backend=cmdwin)


@register_action("set_fleet_leader")
def _act_set_fleet_leader(g, args, t):
    import cmdwin
    from game_model import navy_ext as _ne
    return _ne.set_fleet_leader(g, args["fleet"], args.get("admiral"), t, dry_run=bool(args.get("dry_run", False)), backend=cmdwin)


@register_action("set_navy_engagement")
def _act_set_navy_engagement(g, args, t):
    import cmdwin
    from game_model import navy_ext as _ne
    return _ne.set_engagement(g, args["task_forces"], args["level"], t, dry_run=bool(args.get("dry_run", False)), backend=cmdwin)


@register_action("set_navy_repair_mode")
def _act_set_navy_repair_mode(g, args, t):
    import cmdwin
    from game_model import navy_ext as _ne
    return _ne.set_repair_mode(
        g, args["task_forces"], priority=args.get("priority"), auto_split=args.get("auto_split"),
        cancel_repair=bool(args.get("cancel_repair", False)), tag=t, dry_run=bool(args.get("dry_run", False)), backend=cmdwin,
    )


@register_action("set_navy_auto_reinforce")
def _act_set_navy_auto_reinforce(g, args, t):
    import cmdwin
    from game_model import navy_ext as _ne
    return _ne.set_auto_reinforce(g, args["task_forces"], bool(args["enabled"]), t, dry_run=bool(args.get("dry_run", False)), backend=cmdwin)


@register_action("merge_task_forces")
def _act_merge_task_forces(g, args, t):
    import cmdwin
    from game_model import navy_ext as _ne
    return _ne.merge_task_forces(g, args["task_forces"], t, dry_run=bool(args.get("dry_run", False)), backend=cmdwin)


@register_action("detach_ships_repair")
def _act_detach_ships_repair(g, args, t):
    import cmdwin
    from game_model import navy_ext as _ne
    return _ne.detach_ships_and_repair(g, args["task_force"], args["ships"], t, dry_run=bool(args.get("dry_run", False)), backend=cmdwin)


@register_action("set_army_training")
def _act_set_army_training(g, args, t):
    import cmdwin
    from game_model import army_training as _at
    return _at.set_army_training(
        g, args["orders_group"],
        enabled=bool(args.get("enabled", True)),
        stop_at_regular=bool(args.get("stop_at_regular", True)),
        tag=t, dry_run=bool(args.get("dry_run", False)), backend=cmdwin,
    )


@register_action("deploy_air_wing")
def _act_deploy_air_wing(g, args, t):
    return g.deploy_air_wing(
        tag=t,
        state_id=args.get("state_id"),
        airbase_handle=args.get("airbase_handle"),
        equipment=args.get("equipment"),
        variant_ptr=args.get("variant_ptr"),
        amount=int(args.get("amount") or 100),
        exile_tag_id=int(args.get("exile_tag_id") or 0),
        dry_run=bool(args.get("dry_run", False)),
    )


@register_action("set_army_leader")
def _act_set_army_leader(g, args, t):
    return g.set_army_leader(
        tag=t,
        orders_group=args["orders_group"],
        leader=args.get("leader"),
        flag=int(args.get("flag") or 0),
        dry_run=bool(args.get("dry_run", False)),
    )


@register_action("order_new_fallback")
def _act_order_new_fallback(g, args, t):
    return g.order_new_fallback(
        tag=t,
        orders_group=args["orders_group"],
        province_ids=args["province_ids"],
        division_handles=args.get("division_handles"),
        dry_run=bool(args.get("dry_run", False)),
    )


@register_action("create_area_defense")
def _act_create_area_defense(g, args, t):
    return g.create_area_defense(
        args["orders_group"],
        args["state_ids"],
        flags=int(args.get("flags") if args.get("flags") is not None else 0x1F),
        tag=t,
        dry_run=bool(args.get("dry_run", False)),
    )


@register_action("edit_area_defense_states")
def _act_edit_area_defense_states(g, args, t):
    return g.edit_area_defense_states(
        args["orders_group"],
        int(args["order_id"]),
        args["state_ids"],
        replace=bool(args.get("replace", True)),
        mode=args.get("mode"),
        tag=t,
        dry_run=bool(args.get("dry_run", False)),
    )


@register_action("set_area_defense_setting")
def _act_set_area_defense_setting(g, args, t):
    return g.set_area_defense_setting(
        args["orders_group"],
        int(args["order_id"]),
        int(args["flag_mask"]),
        bool(args["enabled"]),
        tag=t,
        dry_run=bool(args.get("dry_run", False)),
    )


@register_action("transport_units")
def _act_transport_units(g, args, t):
    import cmdwin
    from game_model import transport_unit as _tu
    return _tu.transport_units(
        g,
        int(args["target_province"]),
        divisions=args.get("divisions"),
        orders_group=args.get("orders_group"),
        source_province=args.get("source_province"),
        force_move=bool(args.get("force_move", False)),
        clear_existing=bool(args.get("clear_existing", True)),
        tag=t,
        dry_run=bool(args.get("dry_run", False)),
        backend=cmdwin,
    )
