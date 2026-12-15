# -*- coding: utf-8 -*-
"""兼容转发壳：真实实现已整体拆迁至同仓独立包 `autopilot.reddots`。

通过将本模块直接绑定到 `autopilot.reddots.engine` 同一模块对象，
保证既有测试对 `reddots.STATE_PATH` / `reddots._scan_raw` / `reddots.CONFIG` 的
原位猴补丁 100% 透传生效。
"""
from __future__ import annotations

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import autopilot.reddots.engine as _engine  # noqa: E402

sys.modules[__name__] = _engine
