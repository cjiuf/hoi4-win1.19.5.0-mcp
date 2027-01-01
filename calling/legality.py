# -*- coding: utf-8 -*-
"""玩家规则合法性校验与 Paradox 三值触发器求值门面模块（实际实现拆解至 calling/legality_sub/）。

确保命令通道仅允许玩家在正常界面下可执行的操作（如军衔匹配、执政意识形态、
国策与顾问互斥、角色 `visible` / `available` 脚本块求值），拒绝时给出明确原因。
本文件作为薄门面 100% 保留原有公开与私有符号导出，并经由 `session_state.make_facade_hook`
透传测试对本模块符号的 monkey-patch。
"""
from __future__ import annotations

import os
import re
import sys as _sys

from legality_sub.characters import (
    _blocks,
    _chars_cache,
    character_defs,
)
from legality_sub.checks import (
    check_commander,
    leader_available,
    rank_of,
)
from legality_sub.constants import (
    AL_RANK,
    CO_POLITICS,
    GAME,
    IDEO_GROUP_KEY,
    PARTY_IDEOLOGY_TOKEN,
    PARTY_IDEO_GROUP,
    PO_RULING_SUB,
    RANKS,
    _O,
    config,
)
from legality_sub.state import (
    _state,
    ruling_ideology,
)
from legality_sub.syntax import (
    _TOK,
    _parse_top_items,
    _split_top,
    _unquote,
)
from legality_sub.tristate import (
    _eval,
    _eval_char_hired,
    _eval_tristate,
)

__all__ = [
    "GAME",
    "AL_RANK",
    "RANKS",
    "CO_POLITICS",
    "PO_RULING_SUB",
    "PARTY_IDEOLOGY_TOKEN",
    "PARTY_IDEO_GROUP",
    "IDEO_GROUP_KEY",
    "character_defs",
    "ruling_ideology",
    "leader_available",
    "rank_of",
    "check_commander",
]

# 私有符号与历史模块别名重导出（保留 `from legality import _name` 兼容，并消除静态未使用告警）
_PRIVATE_EXPORTS = (
    os,
    re,
    config,
    _O,
    _sys,
    _chars_cache,
    _blocks,
    _state,
    _TOK,
    _parse_top_items,
    _unquote,
    _eval_char_hired,
    _eval_tristate,
    _eval,
    _split_top,
)
