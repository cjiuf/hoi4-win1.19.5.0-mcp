# -*- coding: utf-8 -*-
"""Windows 事件工具门面模块（实际实现已按无环 DAG 拆解至 calling/events_sub/）。"""
from __future__ import annotations

import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
if _HERE not in _sys.path:
    _sys.path.insert(0, _HERE)

import offsets_win as _OW

from events_sub.constants import (
    EVT_OFF_COUNT,
    EVT_OFF_ID,
    EVT_OFF_OPTS,
    EVT_VTS,
    GS_HANDLE_RVA,
    GS_PENDING,
    GS_PENDING_N,
    HERE,
    PEND_STRIDE,
    ROOT,
    SCOPE_SCAN_LEN,
    SCOPE_VT,
    SEL_CANEXEC,
    SEL_CTOR,
    SEL_EXECUTE,
    SEL_SCOPE_OFF,
    SEL_SCOPE_SIZE,
    SEL_SIZE,
    SEL_VT,
    WND_OFF_EVENT,
    WND_VTS,
    _BOOL_FALSE,
    _BOOL_TRUE,
    _BUILTIN_COUNTRY_NAMES,
    _EVENT_ID_FROM_HINTS,
    _EXTRA_LOC_CACHE,
    _FULL_LOC_CACHE,
    _GER_INNER_CIRCLE_MAP,
    _LOGIC_KEYS,
    _SCRIPTED_LOC_CACHE,
)
from events_sub.db import (
    _DB,
    _localized_event_field,
    build_db,
    db_path,
    info,
    load_db,
    news,
    search,
)
from events_sub.loc import (
    _COUNTRY_LEADER_CACHE,
    _DEFAULT_START_IDEOLOGY,
    _country_display_name,
    _country_leader_name,
    _expand_dollar_refs,
    _extract_event_text_key,
    _lang,
    _load_country_leaders,
    _load_full_loc,
    _load_scripted_loc_defs,
    _lookup_event_loc_fallback,
    _strip_script_comments,
    _subtypes_of,
    _top_level_blocks,
    ger_inner_circle_slots,
)
from events_sub.loc_resolve import (
    _eval_scripted_loc,
    resolve_loc_text,
)
from events_sub.reader import (
    _mfcstr,
    _pool_scan,
    _wnd_needles,
    find_windows,
    open_events,
    pending,
    read_event_obj,
)
from events_sub.select_cmd import (
    can_execute,
    make_select_option,
    option_name_for,
    scope_copy_in,
    scope_copy_out,
)
from events_sub.select_exec import select_option
from events_sub.trigger_eval import (
    _EvalCtx,
    _as_bool,
    _extract_candidate_states,
    _is_country_tag_token,
    _pairs,
    _trig,
    _trig1,
    _trigger_positively_names_tag,
    applicable_options,
)

__all__ = [
    "HERE", "ROOT", "EVT_VTS", "WND_VTS", "WND_OFF_EVENT", "EVT_OFF_ID", "EVT_OFF_OPTS",
    "EVT_OFF_COUNT", "GS_HANDLE_RVA", "GS_PENDING", "GS_PENDING_N", "PEND_STRIDE", "SEL_VT",
    "SEL_SIZE", "SEL_CTOR", "SEL_CANEXEC", "SEL_EXECUTE", "SEL_SCOPE_OFF", "SEL_SCOPE_SIZE",
    "SCOPE_VT", "SCOPE_SCAN_LEN", "db_path", "build_db", "load_db", "ger_inner_circle_slots",
    "resolve_loc_text",
    "info", "search", "news", "read_event_obj", "pending", "open_events", "find_windows",
    "applicable_options", "scope_copy_in", "scope_copy_out", "make_select_option",
    "option_name_for", "can_execute", "select_option",
]

# 私有重导出（不列入 __all__；保留 `from x import _name` 兼容，同时让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _BOOL_FALSE, _BOOL_TRUE, _BUILTIN_COUNTRY_NAMES, _DB, _EVENT_ID_FROM_HINTS, _EXTRA_LOC_CACHE,
    _COUNTRY_LEADER_CACHE, _DEFAULT_START_IDEOLOGY, _EvalCtx, _FULL_LOC_CACHE,
    _GER_INNER_CIRCLE_MAP, _LOGIC_KEYS, _OW, _SCRIPTED_LOC_CACHE,
    _as_bool, _country_display_name, _eval_scripted_loc, _expand_dollar_refs,
    _extract_candidate_states, _extract_event_text_key, _is_country_tag_token, _lang,
    _country_leader_name, _load_country_leaders, _load_full_loc, _load_scripted_loc_defs,
    _localized_event_field, _lookup_event_loc_fallback, _mfcstr, _pairs, _pool_scan,
    _strip_script_comments, _subtypes_of, _top_level_blocks, _trig, _trig1,
    _trigger_positively_names_tag,
    _wnd_needles,
)
