# -*- coding: utf-8 -*-
"""兼容层代理壳：原 3,606 行 turnengine 已拆解迁入 `mcp_server.compact`。

采用 `sys.modules[__name__] = _runner` 直接将 `turnengine` 映射为权威模块对象，
保证旧有调用方与单元测试对 `turnengine.STATE_PATH`、`_window_guard`、`_dispatch_action`
等全局属性的猴补丁与读取 100% 透传生效。
"""
from __future__ import annotations

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import mcp_server.compact.runner as _runner  # noqa: E402

sys.modules[__name__] = _runner
