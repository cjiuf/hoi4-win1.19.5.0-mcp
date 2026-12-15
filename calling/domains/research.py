# -*- coding: utf-8 -*-
"""科技库、科研槽位管理、陆海空学说、科学家与特别工程领域 Mixin（薄门面）。"""
from __future__ import annotations

from ._res_db import ResearchDbMixin
from ._res_doctrines import ResearchDoctrinesMixin
from ._res_slots import ResearchSlotsMixin
from ._res_start import ResearchStartMixin

# 保留所有常量对象引用以便外部模块向后兼容导入
TECH_IDS_CACHE = ResearchDbMixin.TECH_IDS_CACHE
_LEGACY_TECH_IDS_CACHE = ResearchDbMixin._LEGACY_TECH_IDS_CACHE
DLC_MUTEX_FOLDERS = ResearchDbMixin.DLC_MUTEX_FOLDERS
_LAR_DISABLED_TECHS = ResearchDbMixin._LAR_DISABLED_TECHS
DOCTRINE_LOC = ResearchDoctrinesMixin.DOCTRINE_LOC
_DOCTRINE_LOC_TO_KEY = ResearchDoctrinesMixin._DOCTRINE_LOC_TO_KEY
_DOCTRINE_SLOT_SERVICES = ResearchDoctrinesMixin._DOCTRINE_SLOT_SERVICES


class ResearchMixin(
    ResearchDbMixin,
    ResearchSlotsMixin,
    ResearchStartMixin,
    ResearchDoctrinesMixin,
):
    """科技库、科研槽位管理、陆海空学说、科学家与特别工程领域 Mixin。"""


__all__ = [
    "ResearchMixin",
    "ResearchDbMixin",
    "ResearchSlotsMixin",
    "ResearchStartMixin",
    "ResearchDoctrinesMixin",
    "TECH_IDS_CACHE",
    "_LEGACY_TECH_IDS_CACHE",
    "DLC_MUTEX_FOLDERS",
    "_LAR_DISABLED_TECHS",
    "DOCTRINE_LOC",
    "_DOCTRINE_LOC_TO_KEY",
    "_DOCTRINE_SLOT_SERVICES",
]
