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
    "TEMPLATE_PRESETS", "upgrade_production_line", "rebalance_production",
    "upgrade_template_preset", "plan_front_allocation", "strategic_health_board",
    "format_health_board_markdown",
]

# 私有重导出（不列入 __all__；保留 `from x import _name` 兼容，同时让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _BATTALION_ARMOR_BASE, _classify_equipment_transition, _estimate_infantry_piercing,
    _estimate_template_armor, _estimate_template_xp_cost, _normalize_extra_demand,
    _pick_template_for_role, _prod_family, _read_template_comp, _safe_tag,
    _scan_enemy_armor_threat, _sum_stockpile_by_family,
)
