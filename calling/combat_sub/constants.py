# -*- coding: utf-8 -*-
"""陆战分析偏移常量（源自 offsets/offsets_win）、趋势阈值、定点数解码与进程级缓存容器。"""
from __future__ import annotations

import sys

import session_state as _SS

try:
    import offsets as O
except Exception:  # 兼容脱离包环境直接运行
    O = None


def _offset_or_die(name, linux_value):
    """严格从 offsets 表解析偏移；缺失时直接报错，绝不静默回落至 Linux 旧偏移（参见 P4-3）。"""
    v = getattr(O, name, None) if O is not None else None
    if v is None:
        raise RuntimeError(
            "combat.py: offsets table has no %s. Refusing to fall back to the "
            "Linux value %#x -- a wrong offset here reads as a valid-looking "
            "number, not an error (see KNOWN_ISSUES P4-3)." % (name, linux_value)
        )
    return v


# 全局游戏状态与活跃陆战列表偏移
G_GAMESTATE = _offset_or_die("G_GAMESTATE", 0x459E9F0)
GS_COMBATS = _offset_or_die("GS_COMBATS", 0x268)

# CLandCombat 双方阵营、交战省份与地形类型指针偏移
LC_SIDE_A, LC_SIDE_B = O.COMBAT_LC_SIDE_A, O.COMBAT_LC_SIDE_B
LC_PROVINCE, LC_TERRAIN = O.COMBAT_LC_PROVINCE, O.COMBAT_LC_TERRAIN

# 平台差异布局：PE 1.19.5 实证 +0x20=全部参战师、+0xE8=前线接战师、+0x100=预备队师；
# 伤害速率字段在 PE 尚未可靠定位，因此 DAMAGE_RATES=False，避免基于垃圾数据输出虚假胜负结论。
_WIN = sys.platform == "win32"
if _WIN:
    TERRAIN_NAME = 0x18
    CB_ALL = O.COMBAT_CB_ALL
    CB_FRONT = O.COMBAT_CB_FRONT
    CB_RESERVES = O.COMBAT_CB_RESERVES
    CB_RETREAT = None
    DAMAGE_RATES = False
else:
    TERRAIN_NAME = 0x10
    CB_FRONT, CB_RESERVES, CB_RETREAT = 0xC8, 0xE0, 0xF8
    CB_ALL = None
    DAMAGE_RATES = True

# 2026-12-06 实证：开局师句柄类型为 51，战时新训/增援师句柄类型为 4713；
# 仅过滤非 CArmy 脏对象（如铁路炮 61 或负值），绝不丢弃 4713 新训师。
_VALID_ARMY_HANDLE_TYPES = frozenset((51, 4713))

# CLandCombatant 地面/空中伤害速率字段偏移
CB_GROUND_STR, CB_GROUND_ORG = O.COMBAT_CB_GROUND_STR, O.COMBAT_CB_GROUND_ORG
CB_AIR_STR, CB_AIR_ORG = O.COMBAT_CB_AIR_STR, O.COMBAT_CB_AIR_ORG

# CArmy 核心战斗与状态字段偏移
A_HANDLE, A_STR, A_ORG, A_XP, A_OOS, A_TAG, A_MANPOWER, A_KILLED = (
    O.COMBAT_A_HANDLE, O.COMBAT_A_STR, O.COMBAT_A_ORG, O.COMBAT_A_XP,
    O.COMBAT_A_OOS, O.COMBAT_A_TAG, O.COMBAT_A_MANPOWER, O.COMBAT_A_KILLED,
)
A_TMPL = O.COMBAT_A_TMPL
# A_STR_DAMAGE / A_ORG_DAMAGE 为 Linux 历史偏移，PE 上恒读 0.0，仅保留兼容符号
A_STR_DAMAGE, A_ORG_DAMAGE = O.COMBAT_A_STR_DAMAGE, O.COMBAT_A_ORG_DAMAGE
ATTACK_PROV = O.COMBAT_ATTACK_PROV
PROV_ID = O.PROV_ID

# CCountry 交战计数与外交战争关系偏移
CO_ARMIES_IN_COMBAT = O.COMBAT_CO_ARMIES_IN_COMBAT
CO_DIPLOMACY_STATUS = _offset_or_die("CO_DIPLOMACY_STATUS", 0xF60)
DS_WAR_RELATIONS = O.COMBAT_DS_WAR_RELATIONS
WR_FIRST, WR_SECOND = O.COMBAT_WR_FIRST, O.COMBAT_WR_SECOND
WR_INSTIGATOR = O.COMBAT_WR_INSTIGATOR
WR_THREAT = O.COMBAT_WR_THREAT

# CWarRelation PE 1.19.5 虚表与交战双方国家 ID 字段偏移
WR_WIN_VTABLE = O.COMBAT_WR_WIN_VTABLE
WR_WIN_A, WR_WIN_B = O.COMBAT_WR_WIN_A, O.COMBAT_WR_WIN_B
WR_WIN_A2, WR_WIN_B2 = O.COMBAT_WR_WIN_A2, O.COMBAT_WR_WIN_B2

# 胜负判定与跨帧红/黄/绿泡趋势追踪阈值
MIN_RATE = 0.05
TREND_MAX_SAMPLES = 3
TREND_MAX_GAP_HOURS = 24 * 30
TREND_EPS_ORG_PER_DAY = 0.05
TREND_GREEN_EDGE = 1.25
TREND_RED_EDGE = 0.80

# 进程级缓存容器（保持原名精确对象注册至 session_state，读档/换进程自动清空）
_HIST = {}
_LAST_PREV = {}
_COMBAT_TREND_HIST = {}
_COUNTRY_ID_MAP_CACHE = {}
_WR_CACHE = {}

_SS.register_cache("combat._HIST", container=_HIST)
_SS.register_cache("combat._LAST_PREV", container=_LAST_PREV)
_SS.register_cache("combat._COMBAT_TREND_HIST", container=_COMBAT_TREND_HIST)
_SS.register_cache("combat._COUNTRY_ID_MAP_CACHE", container=_COUNTRY_ID_MAP_CACHE)
_SS.register_cache("combat._WR_CACHE", container=_WR_CACHE)


def _fx(p, a):
    """解码 HOI4 内部 1e5 缩放定点数（i64 / 1e5）。"""
    return p.i64(a) / 1e5
