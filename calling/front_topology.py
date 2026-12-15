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
    "MAX_SNAPSHOT_DAYS", "BRIEF_FRONT_MAX_TOKENS", "load_strategic_regions", "load_static_ports",
    "record_control_snapshot", "compute_progress_7d", "build_theatres",
    "diagnose_supply_bottlenecks", "summarize_air_theatres", "find_undefended_ports",
    "find_encirclement_opportunities", "inspect_front_topology", "build_brief_front_summary",
    "format_brief_section",
]

# 私有重导出（不列入 __all__；保留 `from x import _name` 兼容，同时让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _CAS_KEYS, _CTRL_SNAPSHOT_RING, _FIGHTER_KEYS, _STATIC_CACHE, _TERRAIN_PENALTY_RANK,
    _TRANSPORT_KEYS, _capital_homeland_anchors, _classify_plane_role, _estimate_tokens,
    _fast_our_supply_load, _game_dir, _iter_named_blocks, _read_faction_allies, _read_major_tags,
    _state_name, _strip_comments, _worst_terrain,
)
