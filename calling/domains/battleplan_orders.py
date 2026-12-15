# -*- coding: utf-8 -*-
"""战线变动快照、订单树单步操作/空单清零、战备前线核验及空降两栖突袭领域薄门面。

底层实现按职责拆解为 4 个无环子 Mixin 模块：
  - `_bpo_fronts.py`：战线控制权变动快照、边境分段枚举、画前线与分师；
  - `_bpo_orders.py`：订单树单步读写、计划执行开关、进攻线、删单、空单扫描与批量清零；
  - `_bpo_readiness.py`：边境驻军、前线指令、原生战役计划与综合宣战战备核验；
  - `_bpo_assaults.py`：伞降/两栖登陆订单操作与海空联合突袭状态机转发。
"""
from __future__ import annotations

from ._bpo_assaults import BattleplanAssaultsMixin
from ._bpo_fronts import BattleplanFrontsMixin
from ._bpo_orders import BattleplanOrderOpsMixin
from ._bpo_readiness import BattleplanReadinessMixin
from ._shared import FRONT_SNAPSHOT_PATH, _wargoal_gate


class BattleplanOrdersMixin(
    BattleplanFrontsMixin,
    BattleplanOrderOpsMixin,
    BattleplanReadinessMixin,
    BattleplanAssaultsMixin,
):
    """战线变动快照、订单树单步操作/空单清零及战备前线核验领域 Mixin。"""


__all__ = [
    "BattleplanAssaultsMixin", "BattleplanFrontsMixin", "BattleplanOrderOpsMixin",
    "BattleplanOrdersMixin", "BattleplanReadinessMixin", "FRONT_SNAPSHOT_PATH",
]

# 私有重导出（不列入 __all__；保留 `from x import _name` 兼容，同时让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _wargoal_gate,
)
