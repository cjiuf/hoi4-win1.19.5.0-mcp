# -*- coding: utf-8 -*-
"""L3 顶层包：MCP 服务端与 Compact 5 工具回合引擎。"""
from __future__ import annotations

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CALLING = os.path.join(_ROOT, "calling")
for _p in (_ROOT, _CALLING):
    if _p not in sys.path:
        sys.path.append(_p)
