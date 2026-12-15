# -*- coding: utf-8 -*-
"""Windows 和平会议读写、命令投递、索赔构造与结算薄门面（实现已拆解至 calling/peacewin_sub/）。"""
from __future__ import annotations

import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
if _HERE not in _sys.path:
    _sys.path.insert(0, _HERE)

import offsets_win as _OW

from peacewin_sub.constants import (
    ACT_COST,
    ACT_TYPE_TAKE_STATE,
    ACTION_SIZE,
    ACTION_SIZE_CTOR,
    BUILD_ALL,
    BUILD_CHANGE_GOV,
    BUILD_LIBERATE,
    BUILD_NAVY,
    BUILD_PUPPET,
    BUILD_STATES,
    BUILDERS,
    CANEXEC_DONE,
    CANEXEC_PASS,
    CONF_BID_MAP,
    CONF_SUBMIT_MAP,
    CONF_TURN_MAP,
    DONE_CTOR,
    DONE_SIZE,
    DONE_VT,
    ENDTURN_SIZE,
    ENDTURN_VT,
    EXEC,
    FN_INSTALL_TURN,
    FN_PUSH_BACK,
    GET_CONF,
    GS_PEACE_CONF,
    NAVY_CTOR,
    PASS_CTOR,
    PASS_SIZE,
    PASS_VT,
    PUPPET_CTOR,
    SAFE_OPTION_KINDS,
    TURN_SIZE,
    VALID_DEMAND_KINDS,
    VT_PEACE_CONFERENCE,
    VT_TURN,
    _KIND_SUGGESTIONS,
    _LAST_CONFERENCE,
    _SUBMITTED_DEMANDS,
    _apply_profile,
    validate_kinds,
)
from peacewin_sub.reader import (
    _action_cost,
    _action_key,
    _is_finalized_conference,
    _map_find,
    _owned_state_ids,
    _read_existing_turn_actions,
    _tag_by_idx,
    _winner_score_info,
    conference,
    live_conference,
    live_conference_readonly,
    map_size,
    maps,
    summary,
)
from peacewin_sub.commands import (
    _allocator,
    _post,
    build_actions,
    describe,
    done,
    end_turn,
    execute,
    install_turn,
    install_turns,
    make_action,
    make_navy_demand,
    make_puppet_demands,
    new_turn,
    passed,
)
from peacewin_sub.finish import finish
from peacewin_sub.demands import (
    _clear_options_cache,
    add_demands,
    options,
    show_submitted,
    submit_demands,
)

__all__ = [
    "DONE_VT", "DONE_CTOR", "DONE_SIZE", "ENDTURN_VT", "ENDTURN_SIZE", "PASS_VT", "PASS_CTOR",
    "PASS_SIZE", "CANEXEC_DONE", "CANEXEC_PASS", "CONF_TURN_MAP", "CONF_BID_MAP", "CONF_SUBMIT_MAP",
    "VT_TURN", "TURN_SIZE", "FN_INSTALL_TURN", "FN_PUSH_BACK", "BUILD_CHANGE_GOV", "BUILD_LIBERATE",
    "BUILD_PUPPET", "BUILD_NAVY", "BUILD_STATES", "BUILD_ALL", "BUILDERS", "VALID_DEMAND_KINDS",
    "ACTION_SIZE", "ACTION_SIZE_CTOR", "PUPPET_CTOR", "NAVY_CTOR", "SAFE_OPTION_KINDS",
    "VT_PEACE_CONFERENCE", "GET_CONF", "GS_PEACE_CONF", "ACT_COST", "ACT_TYPE_TAKE_STATE", "EXEC",
    "validate_kinds", "conference", "live_conference_readonly", "live_conference", "summary",
    "maps", "map_size", "execute", "done", "passed", "end_turn", "new_turn", "install_turn",
    "install_turns", "build_actions", "make_action", "describe", "make_puppet_demands",
    "make_navy_demand", "finish", "options", "submit_demands", "show_submitted", "add_demands",
]

# 私有重导出（不列入 __all__；保留 `from x import _name` 兼容，同时让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _KIND_SUGGESTIONS, _LAST_CONFERENCE, _OW, _SUBMITTED_DEMANDS, _action_cost, _action_key,
    _allocator, _apply_profile, _clear_options_cache, _is_finalized_conference, _map_find,
    _owned_state_ids, _post, _read_existing_turn_actions, _tag_by_idx, _winner_score_info,
)


if __name__ == "__main__":
    from game import Game
    g = Game()
    cs = conference(g)
    print("conferences", [hex(c) for c in cs])
    for c in cs:
        p = g.p
        print("  turn map head=%#x size=%d" % (p.u64(c + CONF_TURN_MAP), p.u64(c + CONF_TURN_MAP + 8)))
        print("  ints", [p.i32(c + o) for o in range(0, 0x40, 4)])
