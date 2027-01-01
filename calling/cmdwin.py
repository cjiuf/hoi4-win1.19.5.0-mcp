# -*- coding: utf-8 -*-
"""Windows 命令构造与安全投递门面模块（实际实现已拆分至 calling/cmdwin_sub/）。"""
from __future__ import annotations

import sys as _sys

import offsets as O
import offsets_win as _OW
from engine_abi.command import BASE_INIT, register_default_backend as _register_default_backend
from engine_abi.version_gate import ensure_live_version as _ensure_live_version

from cmdwin_sub.constants import (
    ADD_ADVISOR_SIZE,
    ARG_HANDLEPTR,
    ARG_INT,
    ARG_KIND,
    ARG_PTR,
    ARG_STRING,
    ARG_TAGPTR,
    ARGSPEC,
    CANEXEC_ADD_ADVISOR,
    CANEXEC_REMOVE_CONVEYOR,
    CANEXEC_REMOVE_CONVEYOR_LINE,
    CANEXEC_SET_GAME_SPEED,
    CANEXEC_SET_PROD_LINE,
    CANEXEC_SET_RESEARCH,
    CANEXEC_UNLOCK_DOCTRINE,
    CTOR_ADD_ADVISOR,
    CTOR_ADD_CONSTRUCTION,
    CTOR_DECLARE_WAR,
    CTOR_DROP_NATIONAL_FOCUS,
    CTOR_GENERATE_WARGOAL_DEFAULT,
    CTOR_REMOVE_CONVEYOR,
    CTOR_REMOVE_CONVEYOR_LINE,
    CTOR_SET_GAME_SPEED,
    CTOR_SET_NATIONAL_FOCUS,
    CTOR_SET_PROD_LINE,
    CTOR_SET_RESEARCH,
    CTOR_UNLOCK_DOCTRINE,
    DECLARE_WAR_FLAG_OFF,
    DIPLO_ACTION_SPECS,
    FN_DIPLO_VALIDATE,
    FN_NOOP_DTOR,
    FN_POST,
    GENERATE_WARGOAL_SIZE,
    IDLER_VT_SESSION,
    IDLER_VT_TAG,
    MAX_TOOL_ENGINE_SPEED,
    OP_DELETE,
    OP_NEW,
    SCOPE_MAGIC,
    SIZE_DROP_NATIONAL_FOCUS,
    SIZE_REMOVE_CONVEYOR,
    SIZE_REMOVE_CONVEYOR_LINE,
    SIZE_SET_GAME_SPEED,
    SIZE_SET_PROD_LINE,
    SPEC_PATCH,
    UNLOCK_DOCTRINE_SIZE,
    VT_ADD_ADVISOR,
    VT_ADD_CONSTRUCTION,
    VT_BUILDING_REF,
    VT_DECLARE_WAR,
    VT_DIPLO_CMD,
    VT_DROP_NATIONAL_FOCUS,
    VT_GENERATE_WARGOAL,
    VT_INCREASE_GAME_SPEED,
    VT_REMOVE_CONVEYOR,
    VT_REMOVE_CONVEYOR_LINE,
    VT_SET_GAME_SPEED,
    VT_SET_NATIONAL_FOCUS,
    VT_SET_PROD_LINE,
    VT_SET_RESEARCH,
    VT_UNLOCK_DOCTRINE,
    WIN_SAFE,
    _DEFAULT_SPEED_SECONDS,
    _apply_profile,
)
from cmdwin_sub.commands_basic import (
    add_construction,
    can_add_advisor,
    can_unlock_doctrine,
    drop_national_focus,
    game_speed_seconds,
    get_game_speed,
    make_add_advisor,
    make_add_construction,
    make_drop_national_focus,
    make_national_focus,
    make_research,
    make_set_game_speed,
    make_unlock_doctrine,
    set_game_speed,
    set_national_focus,
    set_research,
)
from cmdwin_sub.core import (
    _alloc_obj,
    _game_string,
    _handle_block,
    _i32buf,
    _tag_block,
    alloc,
    attach_fake_vtable,
    build_by_vt,
    build_command,
    call_engine,
    can_exec,
    command_queue,
    delete_cmd,
    dispatch,
    enqueue,
    fake_vtable,
    free,
    idler,
    new_cmd,
    player_tag_id,
    player_tag_ptr,
    post,
    post_drained,
    session,
    session_flags,
    spec_of,
    uses_dll_transport,
    win_safe,
)
from cmdwin_sub.diplomacy import (
    declare_war,
    diplomatic_actions_catalog,
    justify_wargoal,
    make_declare_war,
    make_diplomatic_action,
    make_justify_wargoal,
    send_diplomatic_action,
    validate_declare_war,
)

__all__ = [
    "O", "BASE_INIT", "ADD_ADVISOR_SIZE", "ARG_HANDLEPTR", "ARG_INT", "ARG_KIND", "ARG_PTR",
    "ARG_STRING", "ARG_TAGPTR", "ARGSPEC", "CANEXEC_ADD_ADVISOR", "CANEXEC_REMOVE_CONVEYOR",
    "CANEXEC_REMOVE_CONVEYOR_LINE", "CANEXEC_SET_GAME_SPEED", "CANEXEC_SET_PROD_LINE",
    "CANEXEC_SET_RESEARCH", "CANEXEC_UNLOCK_DOCTRINE", "CTOR_ADD_ADVISOR", "CTOR_ADD_CONSTRUCTION",
    "CTOR_DECLARE_WAR", "CTOR_DROP_NATIONAL_FOCUS", "CTOR_GENERATE_WARGOAL_DEFAULT",
    "CTOR_REMOVE_CONVEYOR", "CTOR_REMOVE_CONVEYOR_LINE", "CTOR_SET_GAME_SPEED",
    "CTOR_SET_NATIONAL_FOCUS", "CTOR_SET_PROD_LINE", "CTOR_SET_RESEARCH", "CTOR_UNLOCK_DOCTRINE",
    "DECLARE_WAR_FLAG_OFF", "DIPLO_ACTION_SPECS", "FN_DIPLO_VALIDATE", "FN_NOOP_DTOR", "FN_POST",
    "GENERATE_WARGOAL_SIZE", "IDLER_VT_SESSION", "IDLER_VT_TAG", "MAX_TOOL_ENGINE_SPEED",
    "OP_DELETE", "OP_NEW", "SCOPE_MAGIC", "SIZE_DROP_NATIONAL_FOCUS", "SIZE_REMOVE_CONVEYOR",
    "SIZE_REMOVE_CONVEYOR_LINE", "SIZE_SET_GAME_SPEED", "SIZE_SET_PROD_LINE", "SPEC_PATCH",
    "UNLOCK_DOCTRINE_SIZE", "VT_ADD_ADVISOR", "VT_ADD_CONSTRUCTION", "VT_BUILDING_REF",
    "VT_DECLARE_WAR", "VT_DIPLO_CMD", "VT_DROP_NATIONAL_FOCUS", "VT_GENERATE_WARGOAL",
    "VT_INCREASE_GAME_SPEED", "VT_REMOVE_CONVEYOR", "VT_REMOVE_CONVEYOR_LINE", "VT_SET_GAME_SPEED",
    "VT_SET_NATIONAL_FOCUS", "VT_SET_PROD_LINE", "VT_SET_RESEARCH", "VT_UNLOCK_DOCTRINE",
    "WIN_SAFE", "add_construction", "can_add_advisor", "can_unlock_doctrine", "drop_national_focus",
    "game_speed_seconds", "get_game_speed", "make_add_advisor", "make_add_construction",
    "make_drop_national_focus", "make_national_focus", "make_research", "make_set_game_speed",
    "make_unlock_doctrine", "set_game_speed", "set_national_focus", "set_research", "alloc",
    "attach_fake_vtable", "build_by_vt", "build_command", "call_engine", "can_exec", "command_queue", "delete_cmd",
    "dispatch", "enqueue", "fake_vtable", "free", "idler", "new_cmd", "player_tag_id",
    "player_tag_ptr", "post", "post_drained", "session", "session_flags", "spec_of", "uses_dll_transport", "win_safe",
    "declare_war", "diplomatic_actions_catalog", "justify_wargoal", "make_declare_war",
    "make_diplomatic_action", "make_justify_wargoal", "send_diplomatic_action",
    "validate_declare_war",
]

# 私有重导出（不列入 __all__；保留 `from x import _name` 兼容，同时让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _DEFAULT_SPEED_SECONDS, _OW, _alloc_obj, _apply_profile, _ensure_live_version, _game_string,
    _handle_block, _i32buf, _tag_block,
)

# 向 L0 engine_abi.command 注册默认 Windows 命令通道与惰性 PE Profile 加载器（依赖反转，彻底消除反向 import 环）
_register_default_backend(_sys.modules[__name__])
from engine_abi.transport import register_profile_loader as _register_profile_loader


def _load_profile_for_transport():
    prof_mod = _OW._load_local_profile()
    return prof_mod.load() if prof_mod is not None else None


_register_profile_loader(_load_profile_for_transport)
