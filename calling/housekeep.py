# -*- coding: utf-8 -*-
"""一键内政与军务托管薄门面（科研槽、建造队列、空闲军工/船坞、政治点、募兵与海空军）。

所有具体实现已按职责拆解至 `calling/housekeep_sub/` 无环子包，本文件通过多重继承
组合回同名 `HousekeepMixin`，并透传全部原有模块级缓存容器与常量，确保 100% 向后兼容。
"""
from __future__ import annotations

import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
if _HERE not in _sys.path:
    _sys.path.insert(0, _HERE)

from housekeep_sub.air_navy import AirNavyHousekeepMixin
from housekeep_sub.construction import ConstructionHousekeepMixin
from housekeep_sub.military import MilitaryHousekeepMixin
from housekeep_sub.orchestrate import OrchestrateHousekeepMixin
from housekeep_sub.politics import PoliticsHousekeepMixin
from housekeep_sub.production import ProductionHousekeepMixin
from housekeep_sub.state import (
    _LEADER_FAULTED,
    _MAX_OWNED_SYNTH_REFINERY_WAR,
    _MAX_QUEUED_SYNTH_REFINERY,
    _REJECTED_STATE_CACHE,
    _REJECTED_STATE_TTL_S,
)


class HousekeepMixin(
    OrchestrateHousekeepMixin,
    AirNavyHousekeepMixin,
    MilitaryHousekeepMixin,
    PoliticsHousekeepMixin,
    ProductionHousekeepMixin,
    ConstructionHousekeepMixin,
):
    """组合全部托管子 Mixin 的向后兼容门面类。"""

    @staticmethod
    def _empty_research_slots(slots):
        """按 slot_busy 识别空闲科研槽编号（保持与历史回归断言一致）。"""
        return [s["slot"] for s in slots if not s.get("slot_busy")]


__all__ = [
    "HousekeepMixin",
]

# 私有重导出（不列入 __all__；保留 `from x import _name` 兼容，同时让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _LEADER_FAULTED, _MAX_OWNED_SYNTH_REFINERY_WAR, _MAX_QUEUED_SYNTH_REFINERY,
    _REJECTED_STATE_CACHE, _REJECTED_STATE_TTL_S,
)
