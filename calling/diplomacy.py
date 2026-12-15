# -*- coding: utf-8 -*-
"""外交、战争目标、正当化活动、阵营关系与宣战连锁推演门面模块（实际实现拆解至 calling/diplomacy_sub/）。"""
from __future__ import annotations

import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
if _HERE not in _sys.path:
    _sys.path.insert(0, _HERE)

from diplomacy_sub.escalation import (
    _border_exposure_for_tags,
    _quick_division_count,
    _quick_majors,
    divisions_on_border,
    war_escalation_forecast,
)
from diplomacy_sub.factions_relations import (
    REL_FROM_OFF,
    REL_ID_GUARANTEE,
    REL_ID_MIL_ACCESS,
    REL_ID_NAP,
    REL_ID_SUBJECT,
    REL_ID_WAR,
    REL_TO_OFF,
    REL_TYPE_ID_OFF,
    WIN_CO_DIPLO_STATUS,
    WIN_DS_RELATIONS,
    WIN_FACTION_MEMBERS,
    WIN_FACTION_NAME,
    WIN_FS_FACTIONS,
    WIN_GS_FACTION_SYSTEM,
    _classify_relation,
    _fast_faction_ptrs,
    all_factions,
    country_relations,
    non_declarable_friendly_tags,
)
from diplomacy_sub.justifying import (
    justifying,
    justifying_fast,
)
from diplomacy_sub.timed_activities import (
    POLITICAL_POWER_CAP,
    WARGOAL_BASE_COST,
    WARGOAL_DAILY_PP,
    WARGOAL_PER_COUNTRY,
    WARGOAL_PER_STATE_COST,
    WARGOAL_PRODUCTION_TERM,
    WIN_CO_POL_STATUS,
    WIN_DS_JUSTIFYING_TAGS,
    WIN_PS_TIMED_ACTIVITIES,
    _TRACKED_ACTIVITIES,
    _add_game_days,
    _country_timed_activities,
    _estimate_days,
    _win_direct_timed_activities,
    track_activity_ptr,
)
from diplomacy_sub.wargoals import (
    CO_TAG_INDEX,
    DP_WARGOALS,
    WARGOAL_NEEDS_STATES,
    WG_ID,
    WG_OWNER,
    WG_TARGET,
    WG_TYPE,
    _decode_wargoal_obj,
    _ensure_tags_map,
    _load_action_cache,
    _target_country_exists,
    action_catalog,
    build_action,
    country_wargoals_direct,
    country_wargoals_fast,
    declare_war,
    find_wargoal,
    justify_wargoal,
    send_action,
    tag_index,
    wargoal_quote,
    wargoal_types,
    wargoals,
)

__all__ = [
    "CO_TAG_INDEX", "WARGOAL_NEEDS_STATES", "WG_OWNER", "WG_TARGET", "WG_TYPE", "WG_ID",
    "DP_WARGOALS", "WARGOAL_BASE_COST", "WARGOAL_PER_STATE_COST", "WARGOAL_PRODUCTION_TERM",
    "WARGOAL_PER_COUNTRY", "WARGOAL_DAILY_PP", "POLITICAL_POWER_CAP", "WIN_CO_POL_STATUS",
    "WIN_DS_JUSTIFYING_TAGS", "WIN_PS_TIMED_ACTIVITIES", "WIN_GS_FACTION_SYSTEM", "WIN_FS_FACTIONS",
    "WIN_FACTION_NAME", "WIN_FACTION_MEMBERS", "WIN_CO_DIPLO_STATUS", "WIN_DS_RELATIONS",
    "REL_TYPE_ID_OFF", "REL_FROM_OFF", "REL_TO_OFF", "REL_ID_WAR", "REL_ID_GUARANTEE",
    "REL_ID_SUBJECT", "REL_ID_NAP", "REL_ID_MIL_ACCESS", "wargoal_types", "tag_index",
    "justify_wargoal", "country_wargoals_direct", "wargoals", "find_wargoal", "declare_war",
    "action_catalog", "build_action", "send_action", "country_wargoals_fast", "wargoal_quote",
    "track_activity_ptr", "justifying", "justifying_fast", "all_factions", "country_relations",
    "non_declarable_friendly_tags", "divisions_on_border", "war_escalation_forecast",
]

# 私有重导出（不列入 __all__；保留 `from x import _name` 兼容，同时让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _TRACKED_ACTIVITIES, _add_game_days, _border_exposure_for_tags, _classify_relation,
    _country_timed_activities, _decode_wargoal_obj, _ensure_tags_map, _estimate_days,
    _fast_faction_ptrs, _load_action_cache, _quick_division_count, _quick_majors,
    _target_country_exists, _win_direct_timed_activities,
)
