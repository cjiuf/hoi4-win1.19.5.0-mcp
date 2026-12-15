# -*- coding: utf-8 -*-
"""兼容层代理壳：原 1,229 行 turnloop 已拆解迁入 `autopilot.turnloop`。

采用 `sys.modules[__name__] = _loop` 保证所有既有调用方及单元测试对
`turnloop.snapshot`、`turnloop.TurnLoop._force_pause_safe` 等的猴补丁 100% 透传生效。
"""
from __future__ import annotations

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import autopilot.turnloop.loop as _loop  # noqa: E402

sys.modules[__name__] = _loop
