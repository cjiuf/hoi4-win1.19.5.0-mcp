# -*- coding: utf-8 -*-
"""地图静态文件、邻接图、像素质心与实时省所有权/控制权门面模块（实际实现拆解至 calling/mapdata_sub/）。"""
from __future__ import annotations

import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
if _HERE not in _sys.path:
    _sys.path.insert(0, _HERE)

from mapdata_sub.live_controllers import (
    _win_controller_map,
    border_provinces,
    live_province_map,
    province_controller_map,
)
from mapdata_sub.live_owners import (
    CO_STATES,
    PROV_ID,
    PROV_MAX_ID,
    PROV_PTR_CACHE,
    PROV_STATE,
    PROV_VT_OFF,
    STATE_ID,
    _CAP_PROV_CACHE,
    capital_provinces,
    province_objects,
    province_owner_map,
)
from mapdata_sub.static_files import (
    AIRBASE_PROV_CACHE,
    CACHE,
    CENTROID_CACHE,
    GAME,
    HERE,
    MAP_SCALE_PIXEL_TO_KM,
    RIVER_CACHE,
    STATE_CACHE,
    TERRAIN_CACHE,
    _MEM,
    _NP,
    _build_adjacency_raw,
    _build_province_centroids_raw,
    _build_rivers_raw,
    _load_air_base_provinces_raw,
    _load_definitions_raw,
    _load_state_provinces_raw,
    _load_terrain_raw,
    _np,
    _once,
    _read_bmp_indexed,
    _read_bmp_rgb,
    build_adjacency,
    build_rivers,
    load_air_base_provinces,
    load_definitions,
    load_state_provinces,
    load_terrain,
    province_centroids,
    province_distance_km,
    river_between,
)

__all__ = [
    # 常量、路径与进程内缓存容器
    "_NP",
    "GAME",
    "HERE",
    "CACHE",
    "_MEM",
    "TERRAIN_CACHE",
    "RIVER_CACHE",
    "STATE_CACHE",
    "CENTROID_CACHE",
    "AIRBASE_PROV_CACHE",
    "MAP_SCALE_PIXEL_TO_KM",
    "PROV_ID",
    "PROV_STATE",
    "STATE_ID",
    "CO_STATES",
    "PROV_VT_OFF",
    "PROV_PTR_CACHE",
    "PROV_MAX_ID",
    "_CAP_PROV_CACHE",
    # 静态文件解析、邻接图、河流、质心、机场与距离
    "_np",
    "_once",
    "_load_definitions_raw",
    "_load_terrain_raw",
    "_read_bmp_indexed",
    "_read_bmp_rgb",
    "_build_rivers_raw",
    "_load_state_provinces_raw",
    "river_between",
    "_build_adjacency_raw",
    "_build_province_centroids_raw",
    "_load_air_base_provinces_raw",
    "load_definitions",
    "load_terrain",
    "build_adjacency",
    "build_rivers",
    "load_state_provinces",
    "province_centroids",
    "load_air_base_provinces",
    "province_distance_km",
    # 实时所有权、CProvince 对象与首都省
    "province_owner_map",
    "province_objects",
    "capital_provinces",
    # 实时逐省控制图、边境与统一入口
    "_win_controller_map",
    "province_controller_map",
    "border_provinces",
    "live_province_map",
]
