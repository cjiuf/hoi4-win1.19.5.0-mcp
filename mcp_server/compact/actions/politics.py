# -*- coding: utf-8 -*-
"""政治、事件、国策、科研、学说与特别科研计划动作处理器（15 个）。"""
from __future__ import annotations

from . import register_action


@register_action("select_event")
def _act_select_event(g, args, t):
    import events_win
    return events_win.select_option(
        g, index=args.get("index"), event_id=args.get("event_id") or None,
        lang=args.get("lang") or "zh", tag=t or "GER", write=True,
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
    return g.attach_scientist(
        args["facility"], args["scientist"], flag=int(args.get("flag") or 0),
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
    return g.select_prototype_reward(
        args["project"], int(args["reward_id"]),
        option_index=int(args.get("option_index") or 0),
        tag=t, dry_run=bool(args.get("dry_run", False)),
    )
