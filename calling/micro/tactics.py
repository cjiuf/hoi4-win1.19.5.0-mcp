# -*- coding: utf-8 -*-
"""五法则战区微操执行引擎薄门面：后方补位、新占守城、补洞换防、宽幅进攻、预备队集结、牵制与止损。

内部实现按无环分层拆解为：
  - _tac_common   : 门面猴补丁透传（_tac_hook）、止损缓存容器注册与共享小工具
  - _tac_rear     : 深后方积压师前推（_forward_rear_divisions）与二线枢纽填满（_fill_reserve_hubs）
  - _tac_garrison : 新占省追踪守城（_update_captured_tracker/_garrison_captured）、补洞（_plug_state）与换防（_org_cycle）
  - _tac_attack   : 目标评分（_score_target_v5）、宽幅编组与重点进攻（_width_plan/_width_attack）及牵制（_pinning_attack）
  - _tac_reserves : 多轴预备队集结（_stage_reserves）与止损撤退（_abort_losing_attacks）
  - spearhead     : 单线程矛头突破与割包调度（spearhead_tactical_step）
"""
from __future__ import annotations

from ._tac_attack import (
    _pinning_attack,
    _score_target_v5,
    _width_attack,
    _width_plan,
)
from ._tac_common import (
    _DMG_HISTORY,
    _ENEMY_DMG_HISTORY,
    _tac_hook,
)
from ._tac_garrison import (
    _garrison_captured,
    _org_cycle,
    _plug_state,
    _update_captured_tracker,
)
from ._tac_rear import (
    _fill_reserve_hubs,
    _forward_rear_divisions,
)
from ._tac_reserves import (
    _abort_losing_attacks,
    _stage_reserves,
)
from .front_state import (
    CA_AVOID_STATES,
    CA_PRIORITY_STATES,
    MIN_ATTACK_ORG_PCT,
    MIN_ATTACK_STR_PCT,
    _attack_keep,
    _enemy_state,
    _free_pool,
    _is_front_src,
    _launch_provs,
    _lock_valid,
    _needed,
    _own_or_held,
    _required_garrison,
    _state_of_province,
    _terrain_name,
    _terrain_width,
    _vp_ring_bonus,
)
from .pathing import (
    FLAG_SETS,
    _alloc_errbuf,
    _allowed_tags,
    _border_distances,
    _land_path,
    _nearest_border_path,
    _reset_errbuf,
    _run_move,
)
from .spearhead import spearhead_tactical_step
from .state_io import _date_raw

__all__ = [
    "CA_AVOID_STATES", "CA_PRIORITY_STATES", "FLAG_SETS",
    "MIN_ATTACK_ORG_PCT", "MIN_ATTACK_STR_PCT",
    "_DMG_HISTORY", "_ENEMY_DMG_HISTORY",
    "_abort_losing_attacks", "_alloc_errbuf", "_allowed_tags", "_attack_keep",
    "_border_distances", "_date_raw", "_enemy_state",
    "_fill_reserve_hubs", "_forward_rear_divisions", "_free_pool",
    "_garrison_captured", "_is_front_src", "_land_path", "_launch_provs",
    "_lock_valid", "_nearest_border_path", "_needed", "_org_cycle",
    "_own_or_held", "_pinning_attack", "_plug_state", "_required_garrison",
    "_reset_errbuf", "_run_move", "_score_target_v5", "_stage_reserves",
    "_state_of_province", "_tac_hook", "_terrain_name", "_terrain_width",
    "_update_captured_tracker", "_vp_ring_bonus", "_width_attack", "_width_plan",
    "spearhead_tactical_step",
]
