# -*- coding: utf-8 -*-
"""内政托管子包共享常量与进程级缓存容器。

所有进程级可变容器（如 `_LEADER_FAULTED`、`_REJECTED_STATE_CACHE`）集中在此定义，
薄门面 `calling/housekeep.py` 与各业务子模块均直接引用同一对象实例，保证原位修改
与 `session_state` 统一清理完全同步。
"""
from __future__ import annotations

import session_state as _SS

# 一旦 `recruit_unit_leader` 在游戏内触发段错误（sig=11），置 True 熔断本进程后续重试，
# 避免每轮 housekeep 持续撞击崩溃路径；仅限进程生命周期内有效，不做持久化。
_LEADER_FAULTED = [False]

# 进程级满槽/引擎拒绝州短 TTL 缓存，避免已满槽州跨次调用反复试错。
# 键格式：(pid, tag, building, n_states) -> (timestamp, set[state_id])
_REJECTED_STATE_CACHE = {}
_SS.register_cache("housekeep._REJECTED_STATE_CACHE", container=_REJECTED_STATE_CACHE)

_REJECTED_STATE_TTL_S = 120.0
_MAX_QUEUED_SYNTH_REFINERY = 2
_MAX_OWNED_SYNTH_REFINERY_WAR = 4

# 州槽位建筑回退白名单与单州建筑等级上限
_DEFAULT_SLOT_BUILDINGS = {
    "industrial_complex",
    "arms_factory",
    "dockyard",
    "synthetic_refinery",
    "fuel_silo",
    "rocket_site",
    "nuclear_reactor",
}

_BLDG_STATE_CAP = {
    "synthetic_refinery": 3,
    "infrastructure": 5,
    "air_base": 10,
    "radar_station": 6,
    "rocket_site": 3,
    "nuclear_reactor": 1,
    "anti_air_building": 5,
    "fuel_silo": 10,
}

__all__ = [
    "_LEADER_FAULTED",
    "_REJECTED_STATE_CACHE",
    "_REJECTED_STATE_TTL_S",
    "_MAX_QUEUED_SYNTH_REFINERY",
    "_MAX_OWNED_SYNTH_REFINERY_WAR",
    "_DEFAULT_SLOT_BUILDINGS",
    "_BLDG_STATE_CAP",
]
