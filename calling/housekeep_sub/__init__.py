# -*- coding: utf-8 -*-
"""内政与军务一键托管子包（拆解自原 2,035 行 calling/housekeep.py）。

包内严格单向无环依赖：
  state -> (construction, politics)
  production / military / air_navy / orchestrate 彼此完全独立
  calling/housekeep.py 通过多重继承将全部子 Mixin 组合为兼容门面 HousekeepMixin。
"""
from __future__ import annotations

from .air_navy import AirNavyHousekeepMixin
from .construction import ConstructionHousekeepMixin
from .military import MilitaryHousekeepMixin
from .orchestrate import OrchestrateHousekeepMixin
from .politics import PoliticsHousekeepMixin
from .production import ProductionHousekeepMixin
from .state import (
    _LEADER_FAULTED,
    _MAX_OWNED_SYNTH_REFINERY_WAR,
    _MAX_QUEUED_SYNTH_REFINERY,
    _REJECTED_STATE_CACHE,
    _REJECTED_STATE_TTL_S,
)

__all__ = [
    "AirNavyHousekeepMixin", "ConstructionHousekeepMixin", "MilitaryHousekeepMixin",
    "OrchestrateHousekeepMixin", "PoliticsHousekeepMixin", "ProductionHousekeepMixin",
]

# 私有重导出（不列入 __all__；保留 `from x import _name` 兼容，同时让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _LEADER_FAULTED, _MAX_OWNED_SYNTH_REFINERY_WAR, _MAX_QUEUED_SYNTH_REFINERY,
    _REJECTED_STATE_CACHE, _REJECTED_STATE_TTL_S,
)
