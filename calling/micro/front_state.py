# -*- coding: utf-8 -*-
"""前线态势扫描、单位角色/配额评估与旧版战时补洞/进攻薄门面。

内部实现按严格无环分层拆解为：
  - _fs_meta      : 阈值常量、缓存容器（session_state 原位注册）、门面透传与地图/模板辅助
  - _fs_divisions : 单国师内存扫描（_scan_country_locked）与角色/驻防标注
  - _fs_scan      : 战区全图态势构造（_front_state）、二线预备带与姐妹战线保护区
  - _fs_garrison  : 动态驻防配额、留守计算、锁定校验、进攻发起省与可用预备池
  - _fs_ops       : 边境补洞、残血停攻、集中突击与单步战时 Tick 接口
"""
from __future__ import annotations

from ._fs_divisions import _scan_country_locked
from ._fs_garrison import (
    _attack_keep,
    _free_pool,
    _launch_provs,
    _lock_valid,
    _needed,
    _required_garrison,
)
from ._fs_meta import (
    CA_AVOID_STATES,
    CA_PRIORITY_STATES,
    HALT_ORG,
    HALT_STR_PCT,
    MIN_ATTACK_ORG,
    MIN_ATTACK_ORG_PCT,
    MIN_ATTACK_STR_PCT,
    MOVE_ORG_PCT,
    MOVE_STR_PCT,
    SPEARHEAD_KEYS,
    WIDTH_BASE,
    _CAPITAL_CACHE,
    _PEAK_ORG,
    _PEAK_STR,
    _TEMPLATE_CACHE,
    _VP_CACHE,
    _VP_RING_CACHE,
    _capital_province,
    _classify_roles,
    _division_width,
    _enemy_state,
    _is_front_src,
    _own_or_held,
    _state_of_province,
    _template_meta,
    _terrain_name,
    _terrain_width,
    _vp_provinces,
    _vp_ring_bonus,
)
from ._fs_ops import (
    _attack_candidates,
    _halt_dying_attacks,
    _pick_gap_divisions,
    _score_target,
    attack_country,
    plug_border_gaps,
    wartime_status,
    wartime_step,
)
from ._fs_scan import _front_state

__all__ = [
    "CA_AVOID_STATES", "CA_PRIORITY_STATES", "HALT_ORG", "HALT_STR_PCT", "MIN_ATTACK_ORG",
    "MIN_ATTACK_ORG_PCT", "MIN_ATTACK_STR_PCT", "MOVE_ORG_PCT", "MOVE_STR_PCT", "SPEARHEAD_KEYS",
    "WIDTH_BASE", "attack_country", "plug_border_gaps", "wartime_status", "wartime_step",
]

# 私有重导出（不列入 __all__；保留 `from x import _name` 兼容，同时让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _CAPITAL_CACHE, _PEAK_ORG, _PEAK_STR, _TEMPLATE_CACHE, _VP_CACHE, _VP_RING_CACHE,
    _attack_candidates, _attack_keep, _capital_province, _classify_roles, _division_width,
    _enemy_state, _free_pool, _front_state, _halt_dying_attacks, _is_front_src, _launch_provs,
    _lock_valid, _needed, _own_or_held, _pick_gap_divisions, _required_garrison,
    _scan_country_locked, _score_target, _state_of_province, _template_meta, _terrain_name,
    _terrain_width, _vp_provinces, _vp_ring_bonus,
)
