# -*- coding: utf-8 -*-
"""兼容层代理壳：原 4,847 行 standing_orders 已拆解迁入 `autopilot.orders`。"""
from __future__ import annotations

import sys

from .orders import engine as _engine

sys.modules[__name__] = _engine
