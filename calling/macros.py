# -*- coding: utf-8 -*-
"""老手级原子化宏工具与战略体检看板门面模块（实际实现已按无环 DAG 拆解至 calling/macros_sub/）。

保留全部公开与半私有符号的重导出以维持 100% 向后兼容与测试 monkey-patch 透传：
  1. upgrade_production_line   —— P2.3 跨底盘平滑换线爬坡 / 同族原地保效率护栏；
  2. rebalance_production      —— 按库存/编制缺口与老手比例自动从超储线挪厂给紧缺线；
  3. upgrade_template_preset   —— 一键套用经典师编制预设并自动算缺口联动挪厂；
  4. plan_front_allocation     —— 按保独联军、真实补给上限与强制预备队划分多线兵力；
  5. strategic_health_board    —— 纯只读战略体检红字看板与 Markdown 渲染。
"""
from __future__ import annotations

import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
if _HERE not in _sys.path:
    _sys.path.insert(0, _HERE)

from macros_sub.allocation import plan_front_allocation
from macros_sub.health import (
    _BATTALION_ARMOR_BASE,
    _estimate_infantry_piercing,
    _estimate_template_armor,
    _scan_enemy_armor_threat,
    format_health_board_markdown,
    strategic_health_board,
)
from macros_sub.presets import (
    TEMPLATE_PRESETS,
    _classify_equipment_transition,
    _normalize_extra_demand,
    _prod_family,
    _safe_tag,
    _sum_stockpile_by_family,
)
from macros_sub.production_rebalance import rebalance_production
from macros_sub.production_upgrade import upgrade_production_line
from macros_sub.templates import (
    _estimate_template_xp_cost,
    _pick_template_for_role,
    _read_template_comp,
    upgrade_template_preset,
)

__all__ = [
    # 预设库与装备/库存分类基础函数
    "TEMPLATE_PRESETS",
    "_safe_tag",
    "_prod_family",
    "_sum_stockpile_by_family",
    "_normalize_extra_demand",
    "_classify_equipment_transition",
    # 产线平滑换装与全盘配平宏
    "upgrade_production_line",
    "rebalance_production",
    # 师编制识别、XP 估算与一键预设升级
    "_read_template_comp",
    "_pick_template_for_role",
    "_estimate_template_xp_cost",
    "upgrade_template_preset",
    # 战略多线兵力划分与补给防抽空部署
    "plan_front_allocation",
    # 敌方装甲威胁扫描与战略体检看板
    "_BATTALION_ARMOR_BASE",
    "_estimate_template_armor",
    "_estimate_infantry_piercing",
    "_scan_enemy_armor_threat",
    "strategic_health_board",
    "format_health_board_markdown",
]
