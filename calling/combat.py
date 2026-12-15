# -*- coding: utf-8 -*-
"""陆战分析、跨帧红黄绿泡趋势追踪、师级活动采样与纯只读战态检测薄门面（实现已拆解至 calling/combat_sub/）。"""
from __future__ import annotations

import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
if _HERE not in _sys.path:
    _sys.path.insert(0, _HERE)

from combat_sub.constants import (
    ATTACK_PROV, A_HANDLE, A_KILLED, A_MANPOWER, A_OOS, A_ORG, A_ORG_DAMAGE,
    A_STR, A_STR_DAMAGE, A_TAG, A_TMPL, A_XP,
    CB_AIR_ORG, CB_AIR_STR, CB_ALL, CB_FRONT, CB_GROUND_ORG, CB_GROUND_STR,
    CB_RESERVES, CB_RETREAT, CO_ARMIES_IN_COMBAT, CO_DIPLOMACY_STATUS,
    DAMAGE_RATES, DS_WAR_RELATIONS, GS_COMBATS, G_GAMESTATE,
    LC_PROVINCE, LC_SIDE_A, LC_SIDE_B, LC_TERRAIN, MIN_RATE, O, PROV_ID,
    TERRAIN_NAME, TREND_EPS_ORG_PER_DAY, TREND_GREEN_EDGE,
    TREND_MAX_GAP_HOURS, TREND_MAX_SAMPLES, TREND_RED_EDGE,
    WR_FIRST, WR_INSTIGATOR, WR_SECOND, WR_THREAT,
    WR_WIN_A, WR_WIN_A2, WR_WIN_B, WR_WIN_B2, WR_WIN_VTABLE,
    _COMBAT_TREND_HIST, _COUNTRY_ID_MAP_CACHE, _HIST, _LAST_PREV, _SS,
    _VALID_ARMY_HANDLE_TYPES, _WIN, _WR_CACHE, _fx, _offset_or_die,
)
from combat_sub.war_status import (
    _country_id_map,
    _enemies_from_armies,
    _war_relation_ptrs,
    _war_relations_win,
    at_war,
    enemy_tags,
    war_relations,
)
from combat_sub.battles import (
    _current_date_raw,
    _divs,
    _side,
    combats,
    evaluate_combat_trend,
    neighbours_of,
    record_combat_trend,
    report,
    verdict,
    we_attack,
)
from combat_sub.activity import (
    _scan,
    active_division_combats,
    activity,
)

__all__ = [
    # 偏移代理、状态注册模块与平台开关
    "O", "_SS", "_WIN", "_VALID_ARMY_HANDLE_TYPES", "_offset_or_die", "_fx",
    # 偏移常量（全部源自 offsets / offsets_win）
    "G_GAMESTATE", "GS_COMBATS",
    "LC_SIDE_A", "LC_SIDE_B", "LC_PROVINCE", "LC_TERRAIN",
    "TERRAIN_NAME", "CB_ALL", "CB_FRONT", "CB_RESERVES", "CB_RETREAT", "DAMAGE_RATES",
    "CB_GROUND_STR", "CB_GROUND_ORG", "CB_AIR_STR", "CB_AIR_ORG",
    "A_HANDLE", "A_STR", "A_ORG", "A_XP", "A_OOS", "A_TAG", "A_MANPOWER", "A_KILLED",
    "A_TMPL", "A_STR_DAMAGE", "A_ORG_DAMAGE", "ATTACK_PROV", "PROV_ID",
    "CO_ARMIES_IN_COMBAT", "CO_DIPLOMACY_STATUS", "DS_WAR_RELATIONS",
    "WR_FIRST", "WR_SECOND", "WR_INSTIGATOR", "WR_THREAT",
    "WR_WIN_VTABLE", "WR_WIN_A", "WR_WIN_B", "WR_WIN_A2", "WR_WIN_B2",
    # 阈值常量与会话级缓存容器
    "MIN_RATE", "TREND_MAX_SAMPLES", "TREND_MAX_GAP_HOURS",
    "TREND_EPS_ORG_PER_DAY", "TREND_GREEN_EDGE", "TREND_RED_EDGE",
    "_HIST", "_LAST_PREV", "_COMBAT_TREND_HIST", "_COUNTRY_ID_MAP_CACHE", "_WR_CACHE",
    # 活跃陆战、胜负研判与跨帧趋势评估
    "_divs", "_side", "combats", "verdict", "_current_date_raw",
    "evaluate_combat_trend", "record_combat_trend", "report", "we_attack", "neighbours_of",
    # 师级实时战斗活动采样
    "_scan", "activity", "active_division_combats",
    # 国家 ID 映射与纯只读战态检测
    "_country_id_map", "_war_relation_ptrs", "_war_relations_win",
    "war_relations", "_enemies_from_armies", "at_war", "enemy_tags",
]
