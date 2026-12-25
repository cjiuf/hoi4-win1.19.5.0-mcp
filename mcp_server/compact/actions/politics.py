# -*- coding: utf-8 -*-
"""政治、事件、国策、科研、学说、特别科研计划、MIO 与驻军法案动作处理器（23 个）。"""
from __future__ import annotations

from . import register_action


@register_action("select_event")
def _act_select_event(g, args, t):
    import events_win
    return events_win.select_option(
        g, index=args.get("index"), event_id=args.get("event_id") or None,
        lang=args.get("lang") or "zh", tag=t or None, write=True,
    )


@register_action("set_focus")
def _act_set_focus(g, args, t):
    return g.set_focus(args["key"], t)


@register_action("drop_focus")
def _act_drop_focus(g, args, t):
    return g.drop_focus(t)


@register_action("select_decision")
def _act_select_decision(g, args, t):
    return g.select_decision(args["key"], t)


@register_action("add_idea")
def _act_add_idea(g, args, t):
    return g.add_idea(args["key"], t)


@register_action("hire_advisor")
def _act_hire_advisor(g, args, t):
    return g.hire_advisor(args["key"], t, slot_override=args.get("slot"))


@register_action("fill_research")
def _act_fill_research(g, args, t):
    return g.fill_all_research_slots(
        args.get("technologies") or [], t, max_attempts=int(args.get("max_attempts") or 30),
    )


@register_action("start_research")
def _act_start_research(g, args, t):
    return g.start_research(args["technology"], slot=args.get("slot"), tag=t)


@register_action("unlock_doctrine")
def _act_unlock_doctrine(g, args, t):
    if args.get("force_switch"):
        return g.unlock_doctrine(str(args["doctrine"]), tag=t, force_switch=True)
    return g.unlock_doctrine(str(args["doctrine"]), tag=t)


@register_action("recruit_scientist")
def _act_recruit_scientist(g, args, t):
    return g.recruit_scientist(args["character"], tag=t, dry_run=bool(args.get("dry_run", False)))


@register_action("attach_scientist")
def _act_attach_scientist(g, args, t):
    raw_flag = args.get("flag")
    eff_flag = 1 if raw_flag is None else int(raw_flag)
    return g.attach_scientist(
        args["facility"], args["scientist"], flag=eff_flag,
        tag=t, dry_run=bool(args.get("dry_run", False)),
    )


@register_action("unattach_scientist")
def _act_unattach_scientist(g, args, t):
    return g.unattach_scientist(
        args["scientist"], args["facility"], tag=t, dry_run=bool(args.get("dry_run", False)),
    )


@register_action("start_special_project")
def _act_start_special_project(g, args, t):
    return g.start_special_project(
        args["facility"], args["project"], tag=t, dry_run=bool(args.get("dry_run", False)),
    )


@register_action("stop_special_project")
def _act_stop_special_project(g, args, t):
    return g.stop_special_project(args["project"], tag=t, dry_run=bool(args.get("dry_run", False)))


@register_action("select_prototype_reward")
def _act_select_prototype_reward(g, args, t):
    tok = args.get("option_token_id")
    idx = args.get("option_index")
    kw = {"tag": t, "dry_run": bool(args.get("dry_run", False))}
    if tok is not None:
        kw["option_token_id"] = int(tok)
    if idx is not None:
        kw["option_index"] = int(idx)
    return g.select_prototype_reward(args["project"], int(args["reward_id"]), **kw)


@register_action("mio_queue_trait")
def _act_mio_queue_trait(g, args, t):
    import cmdwin
    from game_model import mio as _mio
    return _mio.add_trait_to_queue(g, args["org"], args["trait"], t, dry_run=bool(args.get("dry_run", False)), backend=cmdwin)


@register_action("mio_remove_trait")
def _act_mio_remove_trait(g, args, t):
    import cmdwin
    from game_model import mio as _mio
    return _mio.remove_trait_from_queue(g, args["org"], args["trait"], t, dry_run=bool(args.get("dry_run", False)), backend=cmdwin)


@register_action("unlock_subdoctrine")
def _act_unlock_subdoctrine(g, args, t):
    import cmdwin
    from game_model import subdoctrines as _sd
    return _sd.unlock_subdoctrine(
        g, args["service"], int(args["track_index"]), args["subdoctrine"],
        tag=t, dry_run=bool(args.get("dry_run", False)), backend=cmdwin,
    )


@register_action("mio_set_manufacturer")
def _act_mio_set_manufacturer(g, args, t):
    import cmdwin
    from game_model import mio_assign as _ma
    return _ma.set_production_manufacturer(
        g, args["line"], args["mio"], tag=t, dry_run=bool(args.get("dry_run", False)), backend=cmdwin,
    )


@register_action("mio_move_trait")
def _act_mio_move_trait(g, args, t):
    import cmdwin
    from game_model import mio as _mio
    return _mio.move_trait_in_queue(g, args["org"], args["trait"], int(args["position"]), t, dry_run=bool(args.get("dry_run", False)), backend=cmdwin)


@register_action("mio_attach_policy")
def _act_mio_attach_policy(g, args, t):
    import cmdwin
    from game_model import mio as _mio
    return _mio.attach_policy(g, args["org"], args["policy"], t, dry_run=bool(args.get("dry_run", False)), backend=cmdwin)


@register_action("mio_set_auto_update")
def _act_mio_set_auto_update(g, args, t):
    import cmdwin
    from game_model import mio as _mio
    return _mio.set_auto_update(g, args["org"], bool(args["enabled"]), t, dry_run=bool(args.get("dry_run", False)), backend=cmdwin)


@register_action("set_occupation_policy")
def _act_set_occupation_policy(g, args, t):
    import cmdwin
    from game_model import garrison as _gar
    return _gar.set_default_occupation_policy(g, args["law"], t, dry_run=bool(args.get("dry_run", False)), backend=cmdwin)


@register_action("set_target_occupation_policy")
def _act_set_target_occupation_policy(g, args, t):
    import cmdwin
    from game_model import garrison as _gar
    return _gar.set_target_occupation_policy(g, args["target_tag"], args["law"], t, dry_run=bool(args.get("dry_run", False)), backend=cmdwin)


@register_action("set_state_occupation_policy")
def _act_set_state_occupation_policy(g, args, t):
    import cmdwin
    from game_model import garrison as _gar
    return _gar.set_state_occupation_policy(g, int(args["state_id"]), args["law"], t, dry_run=bool(args.get("dry_run", False)), backend=cmdwin)
