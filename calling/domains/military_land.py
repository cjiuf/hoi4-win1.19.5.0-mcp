# -*- coding: utf-8 -*-
"""陆军编制、新兵训练队列、师模板复制、集团军编组与陆战微操委托领域薄门面。

底层实现按职责拆解为 5 个无环子 Mixin 模块：
  - `_ml_conveyors_read.py`：训练传送带只读查询与特种部队上限诊断；
  - `_ml_conveyors_ops.py`：训练开线、加线、缩减/取消与部署操作；
  - `_ml_templates.py`：师模板列表、编制构成、子营类型与 PE 复制；
  - `_ml_armies.py`：集团军/集团军群编组查询、建军、并师与任命将领；
  - `_ml_divisions.py`：陆军师列表、逐师详情、陆军总览与陆战微操转发。
"""
from __future__ import annotations

from ._ml_armies import MilitaryArmiesMixin
from ._ml_conveyors_ops import MilitaryConveyorsOpsMixin
from ._ml_conveyors_read import MilitaryConveyorsReadMixin
from ._ml_divisions import MilitaryDivisionsMixin
from ._ml_templates import MilitaryTemplatesMixin


class MilitaryLandMixin(
    MilitaryConveyorsReadMixin,
    MilitaryConveyorsOpsMixin,
    MilitaryTemplatesMixin,
    MilitaryArmiesMixin,
    MilitaryDivisionsMixin,
):
    """陆军编制、新兵训练队列、师模板复制、集团军编组与陆战微操委托领域 Mixin。"""


__all__ = [
    "MilitaryArmiesMixin",
    "MilitaryConveyorsOpsMixin",
    "MilitaryConveyorsReadMixin",
    "MilitaryDivisionsMixin",
    "MilitaryLandMixin",
    "MilitaryTemplatesMixin",
]
