# -*- coding: utf-8 -*-
"""装备类型、军工/船坞产线、工厂分配、装备库存、战略资源与装备设计器领域薄门面。

底层实现按职责拆解为 5 个无环子 Mixin 模块：
  - `_eco_lines.py`：装备类型加载、可产变体名与产线详情只读查询；
  - `_eco_factories.py`：工厂分配账本、装备库存与战略资源只读查询；
  - `_eco_set_amount.py`：产线调厂、自动超储抽厂回收与防错行校验；
  - `_eco_line_ops.py`：产线变体定位、换装、智能升级、开线与移除；
  - `_eco_variants.py`：装备变体列表、已解锁模块与陆海空设计器委托。
"""
from __future__ import annotations

from ._eco_factories import EconomyFactoriesMixin
from ._eco_line_ops import EconomyLineOpsMixin
from ._eco_lines import EconomyLinesMixin
from ._eco_set_amount import EconomySetAmountMixin
from ._eco_variants import EconomyVariantsMixin

# 保留所有原有常量对象引用以便外部模块向后兼容导入
PE_ADD_LINE_VT = EconomyLineOpsMixin.PE_ADD_LINE_VT
PE_ADD_LINE_CANEXE = EconomyLineOpsMixin.PE_ADD_LINE_CANEXE
PE_ADD_LINE_VARIANT_OK = EconomyLineOpsMixin.PE_ADD_LINE_VARIANT_OK
PS_STOCKPILE = EconomyFactoriesMixin.PS_STOCKPILE


class EconomyMixin(
    EconomyLinesMixin,
    EconomyFactoriesMixin,
    EconomySetAmountMixin,
    EconomyLineOpsMixin,
    EconomyVariantsMixin,
):
    """装备类型、军工/船坞产线、工厂分配、装备库存、战略资源与装备设计器领域 Mixin。"""


__all__ = [
    "EconomyMixin",
    "EconomyLinesMixin",
    "EconomyFactoriesMixin",
    "EconomySetAmountMixin",
    "EconomyLineOpsMixin",
    "EconomyVariantsMixin",
    "PE_ADD_LINE_VT",
    "PE_ADD_LINE_CANEXE",
    "PE_ADD_LINE_VARIANT_OK",
    "PS_STOCKPILE",
]
