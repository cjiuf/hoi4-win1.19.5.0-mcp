# -*- coding: utf-8 -*-
"""L3 运行时访问桥接：向 L4 `mcp/` 协议入口壳统一暴露 L2 `autopilot` 与 L3 `compact` 能力。"""
from __future__ import annotations


def get_autopilot():
    """返回并注册 L2 `autopilot` 包，确保 Game 门面与 housekeep 的 L1 钩子就绪。"""
    import autopilot as _ap
    return _ap


def get_reddots():
    """返回权威红点引擎模块（`autopilot.reddots.engine`）。"""
    from autopilot.reddots import engine as _rd
    return _rd


def get_turnloop():
    """返回权威等待循环模块（`autopilot.turnloop.loop`）。"""
    from autopilot.turnloop import loop as _tl
    return _tl


def get_turnengine():
    """返回权威 Compact 回合引擎模块（`mcp_server.compact.runner`）。"""
    from mcp_server.compact import runner as _te
    return _te


def get_transport_status(mode: str | None = None):
    """返回当前单人 MCP 命令传输通道状态（`winject` / `dll` / `auto` 及 DLL 连接快照）。"""
    from engine_abi.transport import describe_transport_status
    return describe_transport_status(mode)
