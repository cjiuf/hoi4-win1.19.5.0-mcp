# -*- coding: utf-8 -*-
"""陆地 BFS 寻路、按师移动/分散部署（move_divisions / deploy_to_border）与底层移动发令薄门面。

内部实现按无环分层拆解为：
  - _path_graph         : 常量、错误缓冲、实时图 BFS、安全中继与师/集团军解析
  - _path_spread        : 分散部署目标规划（_plan_spread_targets）与单省堆叠上限检查
  - _path_move          : 底层单师发令（_run_move）与批量移动/停攻调度（move_divisions）
  - _path_deploy_report : 边境部署前置风控（多线保底/分流）与后置诊断告警
  - _path_deploy        : 边境均衡部署执行（deploy_to_border）
"""
from __future__ import annotations

from ._path_deploy import deploy_to_border
from ._path_graph import (
    A_OOS,
    A_ORG,
    A_STR,
    A_TMPL,
    DEFAULT_GARRISON,
    FLAG_SETS,
    _MOBILE_ARMOR_KEYS,
    _alloc_errbuf,
    _allowed_tags,
    _border_distances,
    _border_provinces,
    _fx,
    _has_unsafe_shortcut,
    _is_mobile_or_armor_division,
    _land_path,
    _live_province_map,
    _nearest_border_path,
    _other_neighbor_borders,
    _pick_safe_relay,
    _reset_errbuf,
    _resolve,
    _resolve_orders_group_ptr,
    mapdata_owner,
)
from ._path_move import _run_move, move_divisions
from ._path_spread import _plan_spread_targets

__all__ = [
    "A_OOS",
    "A_ORG",
    "A_STR",
    "A_TMPL",
    "DEFAULT_GARRISON",
    "FLAG_SETS",
    "_MOBILE_ARMOR_KEYS",
    "_alloc_errbuf",
    "_allowed_tags",
    "_border_distances",
    "_border_provinces",
    "_fx",
    "_has_unsafe_shortcut",
    "_is_mobile_or_armor_division",
    "_land_path",
    "_live_province_map",
    "_nearest_border_path",
    "_other_neighbor_borders",
    "_pick_safe_relay",
    "_plan_spread_targets",
    "_reset_errbuf",
    "_resolve",
    "_resolve_orders_group_ptr",
    "_run_move",
    "deploy_to_border",
    "mapdata_owner",
    "move_divisions",
]
