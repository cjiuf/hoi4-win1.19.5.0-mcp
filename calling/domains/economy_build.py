# -*- coding: utf-8 -*-
"""建筑类型、建造队列与州建筑/占领详情领域 Mixin（薄门面）。

底层实现按职责拆解为 3 个无环子 Mixin 模块：
  - `_eb_states.py`：建筑模板磁盘缓存加载、州列表与州建筑/占领/槽位详情只读查询；
  - `_eb_queue.py`：建造队列三段式批读解析、建筑/铁路产线分类与停滞/占槽诊断；
  - `_eb_ops.py`：建造队列下单（含同州复排合并校验）与队列数组精确移除。
"""
from __future__ import annotations

from ._eb_ops import EconomyBuildOpsMixin
from ._eb_queue import EconomyBuildQueueMixin
from ._eb_states import EconomyBuildStatesMixin


class EconomyBuildMixin(
    EconomyBuildStatesMixin,
    EconomyBuildQueueMixin,
    EconomyBuildOpsMixin,
):
    """建筑类型、建造队列与州建筑/占领详情领域 Mixin。"""


__all__ = [
    "EconomyBuildMixin",
    "EconomyBuildStatesMixin",
    "EconomyBuildQueueMixin",
    "EconomyBuildOpsMixin",
]
