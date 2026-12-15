# -*- coding: utf-8 -*-
"""HOI4 红点硬门禁与后台急刹守护子包（`autopilot.reddots`）。"""
from __future__ import annotations

from .engine import (
    AUTO_SOLVABLE_CODES,
    CONFIG,
    DEFAULT_CONFIG,
    NON_IGNORABLE_CODES,
    RedDotGuard,
    STATE_PATH,
    STRICT_CODES,
    STREAK_LIMITED_CODES,
    ack,
    ack_many,
    check_unpause_gate,
    configure,
    evaluate,
    format_briefing_section,
    guard_status,
    reset_state,
    start_guard,
    stop_guard,
    summary,
)

__all__ = [
    "AUTO_SOLVABLE_CODES",
    "CONFIG",
    "DEFAULT_CONFIG",
    "NON_IGNORABLE_CODES",
    "RedDotGuard",
    "STATE_PATH",
    "STRICT_CODES",
    "STREAK_LIMITED_CODES",
    "ack",
    "ack_many",
    "check_unpause_gate",
    "configure",
    "evaluate",
    "format_briefing_section",
    "guard_status",
    "reset_state",
    "start_guard",
    "stop_guard",
    "summary",
]
