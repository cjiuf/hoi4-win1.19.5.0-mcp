# -*- coding: utf-8 -*-
"""前线战区指令 JSON 持久化、单次战区 Tick 与 frontd 对接薄门面。

内部实现按严格无环分层拆解为：
  - _dir_common   : 共享缓存容器（_TICK_COUNT / _SPEARHEAD_TICK_STATE 原位注册）、门面钩子透传与小工具
  - _dir_tick     : 单次战区 Tick 执行引擎（_run_front_tick / _run_spearhead_only_tick）
  - _dir_schedule : 多敌国前线调度与时钟节流门控（tactical_front_tick）
  - _dir_manage   : 前线指令 CRUD 与状态查询（set_front_directive / clear_front_directive / front_directives）
"""
from __future__ import annotations

from ._dir_common import (
    _SPEARHEAD_TICK_STATE,
    _TICK_COUNT,
)
from ._dir_manage import (
    clear_front_directive,
    front_directives,
    set_front_directive,
)
from ._dir_schedule import tactical_front_tick
from ._dir_tick import (
    _run_front_tick,
    _run_spearhead_only_tick,
)
from .state_io import (
    FRONT_STANCES,
    FRONT_STATE_PATH,
    TICK_HOURS,
    _STATE_LOCK,
    _date_raw,
    _front_state_path,
    _game_date,
    _load_front_state,
    _merge_save_front_state,
    _now_text,
    _save_front_state,
)

__all__ = [
    "FRONT_STANCES",
    "FRONT_STATE_PATH",
    "TICK_HOURS",
    "clear_front_directive",
    "front_directives",
    "set_front_directive",
    "tactical_front_tick",
]

# 私有重导出（不列入 __all__；保留 `from micro.directives import _name` 兼容，同时让 pyflakes 识别为已使用）
_PRIVATE_EXPORTS = (
    _SPEARHEAD_TICK_STATE,
    _STATE_LOCK,
    _TICK_COUNT,
    _date_raw,
    _front_state_path,
    _game_date,
    _load_front_state,
    _merge_save_front_state,
    _now_text,
    _run_front_tick,
    _run_spearhead_only_tick,
    _save_front_state,
)
