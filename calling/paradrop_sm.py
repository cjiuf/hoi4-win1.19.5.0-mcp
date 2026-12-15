# -*- coding: utf-8 -*-
"""空降突袭（P2.2）与海狮联合突击（P3.1）状态机门面模块（实际实现拆解至 calling/paradrop_sub/）。"""
from __future__ import annotations

import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
if _HERE not in _sys.path:
    _sys.path.insert(0, _HERE)

from paradrop_sub.coastal_checks import (
    _check_troops_at_port,
    _estimate_naval_supremacy,
    evaluate_coastal_readiness,
)
from paradrop_sub.coastal_sm_core import (
    arm_coastal_assault,
    coastal_assault_status,
    disarm_coastal_assault,
    poll_coastal_assault,
)
from paradrop_sub.paradrop_checks import (
    _check_paratroopers_at_source,
    _count_transport_planes_at,
    _estimate_air_superiority,
    _infer_region_for_province,
    _pick_source_province,
    evaluate_readiness,
)
from paradrop_sub.paradrop_sm_core import (
    arm_paradrop_assault,
    disarm_paradrop_assault,
    paradrop_assault_status,
    poll_paradrop_assault,
)
from paradrop_sub.state_io import (
    COASTAL_SM_PATH,
    DEFAULT_MIN_AIR_SUPERIORITY,
    DEFAULT_MIN_NAVAL_SUPREMACY,
    DEFAULT_MIN_TRANSPORT_PLANES,
    PARADROP_SM_PATH,
    Tuple_Or_None,
    _FIGHTER_KEYS,
    _STATE_LOCK,
    _coastal_path,
    _load_state,
    _path,
    _save_state,
    _tag_of,
    has_armed_coastal_task,
    has_armed_task,
)

__all__ = [
    "PARADROP_SM_PATH", "COASTAL_SM_PATH", "DEFAULT_MIN_AIR_SUPERIORITY",
    "DEFAULT_MIN_TRANSPORT_PLANES", "DEFAULT_MIN_NAVAL_SUPREMACY", "Tuple_Or_None",
    "has_armed_task", "has_armed_coastal_task", "evaluate_readiness", "arm_paradrop_assault",
    "disarm_paradrop_assault", "paradrop_assault_status", "poll_paradrop_assault",
    "evaluate_coastal_readiness", "arm_coastal_assault", "disarm_coastal_assault",
    "coastal_assault_status", "poll_coastal_assault",
]

# 私有重导出（不列入 __all__；保留 `from x import _name` 兼容，同时让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _FIGHTER_KEYS, _STATE_LOCK, _check_paratroopers_at_source, _check_troops_at_port,
    _coastal_path, _count_transport_planes_at, _estimate_air_superiority,
    _estimate_naval_supremacy, _infer_region_for_province, _load_state, _path,
    _pick_source_province, _save_state, _tag_of,
)
