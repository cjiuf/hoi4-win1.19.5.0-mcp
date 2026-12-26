"""宏观游戏入口层：薄 Facade 聚合 `calling/domains/` 领域 Mixin 与运行期辅助。

本模块仅保留 `Game` 组装壳、向后兼容 Mixin 别名与常量重导出，
运行期索引/缓存/RTTI 扫描逻辑已下沉至 `runtime_sub/game_runtime.py`。
"""
from __future__ import annotations

import os
import re
import struct
import sys
import time
from typing import Optional

from api import HOI4, Country
import autopilot_hooks as _aph
from commands import CommandLayer
from explore import cstring
import frontd as _frontd
from runtime_sub import game_runtime as _GR
from housekeep import HousekeepMixin
import legality
from objindex import ObjectIndex
import offsets as O
import rtti_win as R
import session_state as _SS

from domains import (
    FocusMixin, PoliticsMixin, ResearchMixin, EconomyMixin, EconomyBuildMixin,
    OverviewMixin, StatsVarsMixin, MilitaryLandMixin, MilitaryLeadersMixin,
    BattleplanMixin, BattleplanOrdersMixin, DiplomacyWarMixin, AirNavyMixin,
    ResolverMixin,
)
from domains._shared import (
    BG_LEVEL, BG_TYPE_ID, BL_BUILDING, BL_COST, BL_OWNER, BL_PROGRESS, BL_RATE,
    BT_ID, BT_KEY, BT_NAME, BUILDING_REF_VTABLE, CH_KEY, CH_NAME, CO_ARMIES,
    CO_ARMY_UPGRADES, CO_CAPITAL_STATE, CO_COMMAND_POWER, CO_CONT_FOCUS_PAL,
    CO_COUNTRY_INTEL, CO_DECISIONS, CO_DIPLOMACY, CO_DIV_TEMPLATES,
    CO_EQUIPMENT_TYPES, CO_FACTION, CO_FLEETS, CO_FOCUS_COMPLETED,
    CO_FOCUS_PROGRESS, CO_FOCUS_TREE, CO_INTEL_AGENCY, CO_OCCUPATION,
    CO_OPERATIONS, CO_OWNED_STATES, CO_POLITICS, CO_PRODUCTION,
    CO_PROGRAM_STATUS, CO_PROJECT_POOL, CO_RELATIONS_ARR, CO_RESOURCES,
    CO_RESOURCE_ORIGINS, CO_STATES, CO_SUBUNITS, CO_TECH_STATUS, CO_THEATRES,
    CO_TRADE_ROUTES, DECISION_NAME, DP_RELATIONS, DS_ACTIVE, DS_ALL,
    DS_RUNNING, DS_TARGETED, DS_VISIBLE, DT_NAME, ET_ID, ET_NAME, EV_TYPE_ID,
    FACTION_MEMBERS, FL_NAME, FN_CAN_RESEARCH, FN_DYNAMIC_VAR, FP_COMPLETED,
    FP_COUNTRY, FP_CURRENT, FP_DAILY, FP_ROOT_FOCUSES, FRONT_SNAPSHOT_PATH,
    FT_FOCUSES, HANDLE_OFFSETS, HERE, IDEA_NAME, ML_EFF_COST, ML_FACTORIES,
    ML_MAX_EFFICIENCY, ML_OUTPUT, ML_OWNER, ML_PRIORITY, ML_TOTAL_PRODUCED,
    ML_UNIT_COST, ML_VARIANT, NF_AVAIL_TRIGGER_N, NF_FILTERS, NF_ICON, NF_ID,
    NF_KEY, NF_LOCKEY, NF_MUTEX, NF_NAME, NF_PREREQ, OBJINDEX_CACHE_PATH,
    PL_ACTIVE_IDEAS, PL_ALL_IDEAS, PL_PARTIES, PL_PP, PL_RULING,
    PS_CONSTRUCTION, PS_LINES, PS_MIL_LINES, PS_VARIANTS_ACTIVE,
    PS_VARIANTS_ALL, REL_INDEX, RESOURCE_NAMES, RES_ARRAY, RES_STRIDE,
    RS_CURRENT, RS_INDEX, RS_OWNER, RS_PROGRESS, RS_REQUIRED, RS_SPEED,
    ST_BUILDINGS, ST_BUILDING_LEVELS, ST_BUILDING_MAX, ST_COMPLIANCE, ST_ID,
    ST_PROVINCES, ST_RESISTANCE, SU_CATEGORY, SU_KEY, TE_ID, TE_PROGRESS,
    TE_TEMPLATE, TS_ALL_TECHS, TS_PRODUCTION_LINES, TS_RESEARCHED, TS_SLOTS,
    TT_ID, TT_NAME, TT_RESEARCH_COST, TT_YEAR, _AIR_SNAP, _CONV_PROGRESS,
    _arr, _count, _count_by, _wargoal_gate, annotations, item_name,
)
from domains.resolver import _VERIFIED_NAMES


class Game(
    HousekeepMixin,
    FocusMixin,
    PoliticsMixin,
    ResearchMixin,
    EconomyMixin,
    EconomyBuildMixin,
    OverviewMixin,
    StatsVarsMixin,
    MilitaryLandMixin,
    MilitaryLeadersMixin,
    BattleplanMixin,
    BattleplanOrdersMixin,
    DiplomacyWarMixin,
    AirNavyMixin,
    ResolverMixin,
    HOI4,
):
    """HOI4 进程句柄与宏观游戏机制门面。"""

    _VT_RTTI = None
    _VT_SCAN = {}

    def __init__(self, pid=None):
        super().__init__(pid)
        self.cmd = CommandLayer(self)
        self._oi = None
        self._tech_by_name = None
        self._tech_by_id = None
        self._idea_by_name = None
        self._decision_by_name = None

    @property
    def oi(self) -> ObjectIndex:
        return _GR.get_object_index(self, R, OBJINDEX_CACHE_PATH)

    def reset_caches(self):
        """清空全部依赖对局世界的缓存（游戏内重启/读档后调用）。"""
        return _GR.reset_game_caches(self)

    def rescan_objects(self):
        self.oi.build(force=True)

    @staticmethod
    def _settle(seconds=0.25):
        """短暂停顿以便引擎主线程消费已入队命令。"""
        time.sleep(seconds)

    def _c(self, tag) -> Country:
        return self.player() if tag in (None, "", "player") else self.country(tag)

    def _win_vt_cache(self, class_name):
        return _GR.win_vt_cache(self, class_name)

    def _kick_tech_scan(self):
        """后台启动 CTechnologyTemplate 扫描。"""
        return _GR.kick_tech_scan(self)

    def _run_cmd(self, cmd):
        """Windows PE 命令入队（经 cmdwin.enqueue 补齐会话 tick/seq 并投递队列）。"""
        inv = getattr(self, "invalidate_read_scope", None)
        if callable(inv):
            inv()
        import cmdwin
        rv = cmdwin.enqueue(self, cmd)
        self._last_cmd_error = ""
        return rv

    def _read_stdstring_at(self, s):
        return _GR.read_stdstring_at(self.p, s)

    def _rtti_classes(self):
        return _GR.rtti_classes(Game)

    def _rtti_vt_rvas(self, class_name):
        return _GR.rtti_vt_rvas(Game, class_name)

    def win_scan_class(self, class_name, use_cache=True):
        """扫描 PE 进程中属于 `class_name` 的全部存活对象。"""
        return _GR.win_scan_class(self, Game, class_name, use_cache=use_cache)

    def win_arrays(self, obj, span=0x800, limit=400000):
        """枚举 PE 对象内部 CPdxArray 容器及其元素类型。"""
        return _GR.win_arrays(self, obj, span=span, limit=limit)

    # ------------------------------------------------- Standing Orders v1 薄封装
    def compile_standing_orders(self, profile, tag=None):
        """干跑编译校验 Standing Orders profile（纯只读 0 注入）。"""
        return _aph.require_autopilot_provider().compile_profile(self, profile, tag=tag)

    def set_standing_orders(self, profile, dry_run=False, replace=True, tag=None):
        """声明、编译并激活 Standing Orders。"""
        return _aph.require_autopilot_provider().set_standing_orders(
            self, profile, dry_run=dry_run, replace=replace, tag=tag
        )

    def clear_standing_orders(self, reason="", tag=None):
        """停用并清空当前会话的 Standing Orders。"""
        return _aph.require_autopilot_provider().clear_standing_orders(self, reason=reason, tag=tag)

    def autopilot_status(self, tag=None, journal_limit=15):
        """查询当前会话 Standing Orders 状态与执行日志。"""
        return _aph.require_autopilot_provider().status(self, tag=tag, journal_limit=journal_limit)

    def autopilot_tick(self, tag=None, dry_run=False):
        """立即执行一次 Standing Orders 确定性 tick。"""
        return _aph.require_autopilot_provider().run_tick(self, tag=tag, dry_run=dry_run)

    def ack_autopilot(self, reason="", extend_max_days=False, tag=None):
        """只读签收自动驾驶心跳或熔断唤醒（0 引擎注入、免前台窗口）。"""
        return _aph.require_autopilot_provider().acknowledge_wakeup(
            self, tag=tag, reason=reason, extend_max_days=extend_max_days
        )

    @staticmethod
    def strategy_catalog(domain=None):
        """列出 Standing Orders Strategy Registry 的全部可审计策略公式与参数。"""
        return _aph.require_autopilot_provider().strategy_catalog(domain=domain)


# ============================================================================
#  历史测试夹具向后兼容 Mixin 别名（纯 Mixin 组合，不继承 HOI4.__init__）
# ============================================================================
class MacroMixin(
    FocusMixin, PoliticsMixin, ResearchMixin, EconomyMixin, EconomyBuildMixin,
    OverviewMixin, StatsVarsMixin, MilitaryLandMixin, MilitaryLeadersMixin,
    BattleplanMixin, BattleplanOrdersMixin, DiplomacyWarMixin, AirNavyMixin,
    ResolverMixin,
):
    """向后兼容别名：旧测试通过 `game.MacroMixin.<method>` 读取方法源码或绑定。"""


class MacroMixin2(EconomyBuildMixin, PoliticsMixin, ResolverMixin):
    """向后兼容别名：旧测试通过 `game.MacroMixin2.state_detail` 等直接引用。"""


class HandleMixin(ResolverMixin):
    """向后兼容别名：句柄解析方法已并入 `domains.resolver.ResolverMixin`。"""


class ExtraMixin(DiplomacyWarMixin, MilitaryLeadersMixin, ResolverMixin):
    """向后兼容别名：旧测试通过 `class _FakeDip(game.ExtraMixin)` 继承。"""


class MoveMixin(MilitaryLandMixin):
    """向后兼容别名：陆战微操委托方法已并入 `domains.military_land.MilitaryLandMixin`。"""


def _clear_game_vt_scan():
    Game._VT_SCAN.clear()
    empty_at = getattr(Game, "_VT_SCAN_EMPTY_AT", None)
    if isinstance(empty_at, dict):
        empty_at.clear()
    running = getattr(Game, "_VT_SCAN_RUNNING", None)
    if isinstance(running, set):
        running.clear()


_SS.register_cache("game._VT_SCAN", _clear_game_vt_scan)


__all__ = [
    "Country", "CommandLayer", "ExtraMixin", "Game", "HOI4", "HandleMixin",
    "HousekeepMixin", "MacroMixin", "MacroMixin2", "MoveMixin", "ObjectIndex",
    "ResolverMixin", "BG_LEVEL", "BG_TYPE_ID", "BL_BUILDING", "BL_COST",
    "BL_OWNER", "BL_PROGRESS", "BL_RATE", "BT_ID", "BT_KEY", "BT_NAME",
    "BUILDING_REF_VTABLE", "CH_KEY", "CH_NAME", "CO_ARMIES", "CO_ARMY_UPGRADES",
    "CO_CAPITAL_STATE", "CO_COMMAND_POWER", "CO_CONT_FOCUS_PAL",
    "CO_COUNTRY_INTEL", "CO_DECISIONS", "CO_DIPLOMACY", "CO_DIV_TEMPLATES",
    "CO_EQUIPMENT_TYPES", "CO_FACTION", "CO_FLEETS", "CO_FOCUS_COMPLETED",
    "CO_FOCUS_PROGRESS", "CO_FOCUS_TREE", "CO_INTEL_AGENCY", "CO_OCCUPATION",
    "CO_OPERATIONS", "CO_OWNED_STATES", "CO_POLITICS", "CO_PRODUCTION",
    "CO_PROGRAM_STATUS", "CO_PROJECT_POOL", "CO_RELATIONS_ARR", "CO_RESOURCES",
    "CO_RESOURCE_ORIGINS", "CO_STATES", "CO_SUBUNITS", "CO_TECH_STATUS",
    "CO_THEATRES", "CO_TRADE_ROUTES", "DECISION_NAME", "DP_RELATIONS",
    "DS_ACTIVE", "DS_ALL", "DS_RUNNING", "DS_TARGETED", "DS_VISIBLE",
    "DT_NAME", "ET_ID", "ET_NAME", "EV_TYPE_ID", "FACTION_MEMBERS", "FL_NAME",
    "FN_CAN_RESEARCH", "FN_DYNAMIC_VAR", "FP_COMPLETED", "FP_COUNTRY",
    "FP_CURRENT", "FP_DAILY", "FP_ROOT_FOCUSES", "FRONT_SNAPSHOT_PATH",
    "FT_FOCUSES", "HANDLE_OFFSETS", "HERE", "IDEA_NAME", "ML_EFF_COST",
    "ML_FACTORIES", "ML_MAX_EFFICIENCY", "ML_OUTPUT", "ML_OWNER",
    "ML_PRIORITY", "ML_TOTAL_PRODUCED", "ML_UNIT_COST", "ML_VARIANT",
    "NF_AVAIL_TRIGGER_N", "NF_FILTERS", "NF_ICON", "NF_ID", "NF_KEY",
    "NF_LOCKEY", "NF_MUTEX", "NF_NAME", "NF_PREREQ", "OBJINDEX_CACHE_PATH",
    "PL_ACTIVE_IDEAS", "PL_ALL_IDEAS", "PL_PARTIES", "PL_PP", "PL_RULING",
    "PS_CONSTRUCTION", "PS_LINES", "PS_MIL_LINES", "PS_VARIANTS_ACTIVE",
    "PS_VARIANTS_ALL", "REL_INDEX", "RESOURCE_NAMES", "RES_ARRAY",
    "RES_STRIDE", "RS_CURRENT", "RS_INDEX", "RS_OWNER", "RS_PROGRESS",
    "RS_REQUIRED", "RS_SPEED", "ST_BUILDINGS", "ST_BUILDING_LEVELS",
    "ST_BUILDING_MAX", "ST_COMPLIANCE", "ST_ID", "ST_PROVINCES",
    "ST_RESISTANCE", "SU_CATEGORY", "SU_KEY", "TE_ID", "TE_PROGRESS",
    "TE_TEMPLATE", "TS_ALL_TECHS", "TS_PRODUCTION_LINES", "TS_RESEARCHED",
    "TS_SLOTS", "TT_ID", "TT_NAME", "TT_RESEARCH_COST", "TT_YEAR",
    "annotations", "item_name",
]

# 显式标记私有兼容导出为已使用，保持 pyflakes 零噪声
_COMPAT_EXPORTS = (
    os, re, struct, sys, time, Optional, cstring, legality, O, R,
    _AIR_SNAP, _CONV_PROGRESS, _VERIFIED_NAMES, _arr, _count, _count_by, _wargoal_gate,
)

_frontd.register_game_factory(Game)


def _register_c2_service_loaders() -> None:
    """由 C-L2 总装壳向 C-L1 依赖倒置槽注册惰性加载器（零冷启动开销，零反向依赖）。"""
    from runtime_sub import c2_hooks as _c2

    def _load_macros():
        import macros
        return macros

    def _load_movemicro():
        import movemicro
        return movemicro

    def _load_paradrop_sm():
        import paradrop_sm
        return paradrop_sm

    def _load_staff_supply():
        import staff_supply
        return staff_supply

    _c2.register_loader("macros", _load_macros)
    _c2.register_loader("movemicro", _load_movemicro)
    _c2.register_loader("paradrop_sm", _load_paradrop_sm)
    _c2.register_loader("staff_supply", _load_staff_supply)


_register_c2_service_loaders()
