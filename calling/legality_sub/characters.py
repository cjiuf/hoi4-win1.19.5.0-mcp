# -*- coding: utf-8 -*-
"""游戏目录 `common/characters/*.txt` 静态角色定义解析与按国缓存。"""
from __future__ import annotations

import os
import re

from session_state import make_facade_hook as _mk_facade_hook
leg_hook = _mk_facade_hook(("legality", "calling.legality"))
from .constants import GAME, LEADER_ROLES
from .syntax import _scan_brace_end

# 进程内按国家标签缓存的角色定义映射（门面 `legality._chars_cache` 持有同一字典引用）
_chars_cache = {}


def _extract_role_info(blk):
    """从单个角色定义块中提取首个将领角色类型与可选 `visible` 块文本。"""
    for role in LEADER_ROLES:
        mm = re.search(role + r"\s*=\s*\{", blk)
        if not mm:
            continue
        sub_end = _scan_brace_end(blk, mm.end())
        sub = blk[mm.end():sub_end]
        vis = re.search(r"visible\s*=\s*\{", sub)
        vtxt = None
        if vis:
            vis_end = _scan_brace_end(sub, vis.end())
            vtxt = sub[vis.end():vis_end - 1]
        return {"role": role, "visible": vtxt}
    return None


def _blocks(text):
    """解析角色文件文本，返回 `{character_key: {'role': ..., 'visible': '<raw block>'}}`。"""
    out = {}
    for m in re.finditer(r"\n\t([A-Za-z0-9_]+) = \{", text):
        end = _scan_brace_end(text, m.end())
        info = _extract_role_info(text[m.end():end])
        if info is not None:
            out[m.group(1)] = info
    return out


def _read_character_file(path, defs, blocks_fn):
    """读取单个角色文件并将解析结果合入 `defs`，忽略无法访问的 I/O 错误。"""
    try:
        with open(path, encoding="utf8", errors="replace") as fh:
            defs.update(blocks_fn(fh.read()))
    except OSError:
        return


def character_defs(tag):
    """返回指定国家的角色定义映射（角色类型 + `visible` 块），按国家缓存。"""
    cache = leg_hook("_chars_cache", _chars_cache)
    if tag in cache:
        return cache[tag]
    defs = {}
    game_dir = leg_hook("GAME", GAME)
    if not game_dir:
        return defs
    char_dir = os.path.join(game_dir, "common", "characters")
    if not os.path.isdir(char_dir):
        return defs
    tag_up = tag.upper()
    blocks_fn = leg_hook("_blocks", _blocks)
    for fn in os.listdir(char_dir):
        if not fn.endswith(".txt"):
            continue
        fn_up = fn.upper()
        if not (fn_up.startswith(tag_up) or tag_up in fn_up):
            continue
        _read_character_file(os.path.join(char_dir, fn), defs, blocks_fn)
    cache[tag] = defs
    return defs
