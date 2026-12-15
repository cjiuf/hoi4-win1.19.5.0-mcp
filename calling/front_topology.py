# -*- coding: utf-8 -*-
"""纯只读战区态势拓扑与战机雷达门面模块（实际实现拆解至 calling/front_topology_sub/）。"""
from __future__ import annotations

import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
if _HERE not in _sys.path:
    _sys.path.insert(0, _HERE)

from front_topology_sub.air_theatres import (
    _classify_plane_role,
    summarize_air_theatres,
)
from front_topology_sub.report import (
    build_brief_front_summary,
    format_brief_section,
    inspect_front_topology,
)
from front_topology_sub.static_data import (
    BRIEF_FRONT_MAX_TOKENS,
    MAX_SNAPSHOT_DAYS,
    _CAS_KEYS,
    _CTRL_SNAPSHOT_RING,
    _FIGHTER_KEYS,
    _STATIC_CACHE,
    _TERRAIN_PENALTY_RANK,
    _TRANSPORT_KEYS,
    _estimate_tokens,
    _game_dir,
    _iter_named_blocks,
    _state_name,
    _strip_comments,
    compute_progress_7d,
    load_static_ports,
    load_strategic_regions,
    record_control_snapshot,
)
from front_topology_sub.supply import (
    _fast_our_supply_load,
    diagnose_supply_bottlenecks,
)
from front_topology_sub.tactical_scan import (
    _worst_terrain,
    find_encirclement_opportunities,
    find_undefended_ports,
)
from front_topology_sub.theatres import (
    _capital_homeland_anchors,
    _read_faction_allies,
    _read_major_tags,
    build_theatres,
)

__all__ = [
    # 常量与进程内缓存容器
    "_STATIC_CACHE",
    "_CTRL_SNAPSHOT_RING",
    "MAX_SNAPSHOT_DAYS",
    "BRIEF_FRONT_MAX_TOKENS",
    "_TERRAIN_PENALTY_RANK",
    "_FIGHTER_KEYS",
    "_CAS_KEYS",
    "_TRANSPORT_KEYS",
    "_game_dir",
    "_iter_named_blocks",
    "_strip_comments",
    # 静态解析、通用辅助与 14 天快照
    "_estimate_tokens",
    "_state_name",
    "load_strategic_regions",
    "load_static_ports",
    "record_control_snapshot",
    "compute_progress_7d",
    # 战区切分与本土锚点
    "_read_faction_allies",
    "_read_major_tags",
    "_capital_homeland_anchors",
    "build_theatres",
    # 补给负载与瓶颈诊断
    "_fast_our_supply_load",
    "diagnose_supply_bottlenecks",
    # 空军战区摘要
    "_classify_plane_role",
    "summarize_air_theatres",
    # 战机雷达：包围切口与空防港口
    "find_undefended_ports",
    "_worst_terrain",
    "find_encirclement_opportunities",
    # 对外详查入口与战时简报渲染
    "inspect_front_topology",
    "build_brief_front_summary",
    "format_brief_section",
]
