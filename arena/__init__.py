# -*- coding: utf-8 -*-
"""L3 多国博弈竞技场、异构大模型适配、双时钟驱动与 Web/OBS 观战台。"""
from __future__ import annotations

from arena.agent import (
    BrainDecision,
    CountryAgent,
    apply_ai_masks,
    clear_ai_masks,
)
from arena.cli import (
    build_arg_parser,
    parse_country_specs,
    probe_gateway_models,
    run_arena_cli,
)
from arena.clocks import (
    IdlerPauseController,
    LockstepDriver,
    RealtimeAsyncDriver,
)
from arena.match import (
    ArenaMatchConfig,
    ArenaMatchRunner,
    CountrySlot,
)
from arena.providers import (
    ModelSpec,
    build_llm_brain,
    build_strategy_prompt,
    parse_brain_decision,
)
from arena.spectator_web import SpectatorWebServer
from arena.telemetry import ArenaTelemetry

__all__ = [
    "ArenaMatchConfig",
    "ArenaMatchRunner",
    "ArenaTelemetry",
    "BrainDecision",
    "CountryAgent",
    "CountrySlot",
    "IdlerPauseController",
    "LockstepDriver",
    "ModelSpec",
    "RealtimeAsyncDriver",
    "SpectatorWebServer",
    "apply_ai_masks",
    "build_arg_parser",
    "build_llm_brain",
    "build_strategy_prompt",
    "clear_ai_masks",
    "parse_brain_decision",
    "parse_country_specs",
    "probe_gateway_models",
    "run_arena_cli",
]
