# -*- coding: utf-8 -*-
"""Windows (PE) 1.19.5.0 空军读写与命令门面模块（实际实现已按无环 DAG 拆解至 calling/airops_sub/）。"""
from __future__ import annotations

import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
if _HERE not in _sys.path:
    _sys.path.insert(0, _HERE)

import offsets_win as _OW

from airops_sub.airbases import (
    airbase_wings,
    all_airbases,
    find_airbase,
)
from airops_sub.commands import (
    _array_fields,
    _handle_array_block,
    can_exec,
    make_attach,
    make_enable_mission,
    make_set_mission,
    make_transfer,
    post,
    select_wings,
)
from airops_sub.constants import (
    ABC_POOLS,
    ABM_AIRBASES,
    AB_COUNTRIES,
    AWDEF_MISSION_FLAGS,
    AWDEF_PARADROP_BIT,
    AWP_DEF,
    AWP_WINGS,
    CANEXEC_ATTACH,
    CANEXEC_ENABLE_MISSION,
    CANEXEC_SET_MISSION,
    CANEXEC_TRANSFER,
    EXEC_TRANSFER,
    GS_STRAT_AIR_MGR,
    MISSION_NAMES,
    SAM_LAND_AIRBASE_PROVS,
    SAM_STRAT_AIRS,
    SA_AIRBASE_MGR,
    SA_OWNER,
    SIZE_ATTACH,
    SIZE_ENABLE_MISSION,
    SIZE_SET_MISSION,
    SIZE_TRANSFER,
    STRAT_REGION_ID,
    VT_AIRWINGPOOL,
    VT_AIRWING_MAIN,
    VT_AIRWING_SECONDARY,
    VT_ATTACH,
    VT_ENABLE_MISSION,
    VT_SET_MISSION,
    VT_TRANSFER,
    WING_ALLOWED_MISSIONS,
    WING_BUSY_0x79,
    WING_CUR_0x64,
    WING_MIN_0x60,
    WING_MISSION,
    WING_MISSION_ON,
    WING_PLANES,
    WING_RANGE,
    WING_TARGET_REGION_PTR,
    WING_TRANSFER_MISSION,
    WING_TRANSFER_REGION,
    WING_TRANSFER_TARGET,
    _AUTO_REFRESH_DONE,
    _AUTO_REFRESH_EMPTY_AT,
    _TRANSFER_MISSION_ALIASES,
    _heap_ptr,
    _msvc_str,
    _read_wing_range_km,
    _read_wing_target_region,
    decode_mission_mask,
    mission_name,
    wing_type,
)
from airops_sub.transfer import transfer_wings
from airops_sub.wings_read import (
    air_force_report,
    all_wings,
    country_wings,
    german_wings,
    wing_allowed_missions,
    wing_groups,
    wing_state,
)

__all__ = [
    "VT_AIRWING_MAIN", "VT_AIRWING_SECONDARY", "VT_AIRWINGPOOL", "SA_OWNER",
    "WING_ALLOWED_MISSIONS", "WING_PLANES", "WING_MISSION", "WING_MISSION_ON",
    "WING_TARGET_REGION_PTR", "STRAT_REGION_ID", "WING_MIN_0x60", "WING_CUR_0x64", "WING_BUSY_0x79",
    "WING_RANGE", "WING_TRANSFER_TARGET", "WING_TRANSFER_REGION", "WING_TRANSFER_MISSION",
    "GS_STRAT_AIR_MGR", "SAM_STRAT_AIRS", "SAM_LAND_AIRBASE_PROVS", "SA_AIRBASE_MGR",
    "ABM_AIRBASES", "AB_COUNTRIES", "ABC_POOLS", "AWP_DEF", "AWP_WINGS", "AWDEF_MISSION_FLAGS",
    "AWDEF_PARADROP_BIT", "MISSION_NAMES", "VT_ATTACH", "SIZE_ATTACH", "CANEXEC_ATTACH",
    "VT_SET_MISSION", "SIZE_SET_MISSION", "CANEXEC_SET_MISSION", "VT_ENABLE_MISSION",
    "SIZE_ENABLE_MISSION", "CANEXEC_ENABLE_MISSION", "VT_TRANSFER", "SIZE_TRANSFER",
    "CANEXEC_TRANSFER", "EXEC_TRANSFER", "wing_type", "mission_name", "decode_mission_mask",
    "wing_allowed_missions", "wing_state", "all_wings", "wing_groups", "air_force_report",
    "german_wings", "airbase_wings", "country_wings", "all_airbases", "find_airbase",
    "select_wings", "make_attach", "make_set_mission", "make_transfer", "transfer_wings",
    "make_enable_mission", "can_exec", "post",
]

# 私有重导出（不列入 __all__；保留 `from x import _name` 兼容，同时让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _AUTO_REFRESH_DONE, _AUTO_REFRESH_EMPTY_AT, _OW, _TRANSFER_MISSION_ALIASES, _array_fields,
    _handle_array_block, _heap_ptr, _msvc_str, _read_wing_range_km, _read_wing_target_region,
)
