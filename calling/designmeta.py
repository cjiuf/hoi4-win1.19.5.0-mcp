# -*- coding: utf-8 -*-
"""HOI4 装备设计器离线静态规则库薄门面（实际实现已按无环 DAG 拆解至 calling/designmeta_sub/）。

职责与红线：
1. 100% 离线静态解析游戏安装目录下的装备底盘、模块、升级、科技与特别工程解锁规则；
2. 纯 JSON 本地缓存走 ``safe_cache``，严禁生成 ``.pkl`` 或执行任何进程注入；
3. 提供科技自适应降级裁剪（``resolve_preset``）与完整合法性/XP/属性预览校验
   （``validate_design``），对全部原有公开与半私有符号保持 100% 向后兼容。
"""
from __future__ import annotations

import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
if _HERE not in _sys.path:
    _sys.path.insert(0, _HERE)

from designmeta_sub.parser_modules import (
    DEFAULT_MODULE_ADD_XP,
    DEFAULT_MODULE_CONVERT_XP,
    DEFAULT_MODULE_REMOVE_XP,
    DEFAULT_MODULE_REPLACE_XP,
    _CACHE_SCHEMA,
    _MEM_DB,
    _SS,
    _TRACKED_STATS,
    _domain_to_xp_branch,
    _extract_macros,
    _find_game_dir,
    _infer_domain,
    _iter_container_blocks,
    _parse_block_items,
    _parse_float_map,
    _parse_modules,
    _parse_tech_and_sp_unlocks,
    _parse_token_list,
    _pdx_strip_comments,
    _strip_comments,
    _to_float,
    game_dir,
)
from designmeta_sub.parser_chassis import (
    _fingerprint_game_scripts,
    _parse_chassis,
    _parse_derived_archetypes,
    _parse_module_slots_block,
    _parse_upgrades,
    load_design_db,
)
from designmeta_sub.estimator import (
    _DERIVED_PLANE_CHASSIS_RE,
    _DERIVED_TANK_CHASSIS_RE,
    _FALLBACK_CATEGORY_EQ_TYPES,
    _FALLBACK_DERIVED_ARCHETYPES,
    _FALLBACK_PLANE_ARCH_DEFAULTS,
    estimate_design_stats,
    resolve_base_chassis_key,
    resolve_effective_chassis_key,
)
from designmeta_sub.validator import (
    _module_slot_xp_cost,
    is_module_unlocked,
    max_allowed_upgrade_level,
    unlocked_modules_for_chassis,
    validate_design,
)
from designmeta_sub.presets import (
    PRESETS,
    list_presets,
    resolve_preset,
)

__all__ = [
    "_SS",
    "_CACHE_SCHEMA",
    "DEFAULT_MODULE_ADD_XP",
    "DEFAULT_MODULE_REPLACE_XP",
    "DEFAULT_MODULE_CONVERT_XP",
    "DEFAULT_MODULE_REMOVE_XP",
    "_TRACKED_STATS",
    "_MEM_DB",
    "_extract_macros",
    "_find_game_dir",
    "_iter_container_blocks",
    "_parse_block_items",
    "_parse_float_map",
    "_parse_token_list",
    "_pdx_strip_comments",
    "_to_float",
    "game_dir",
    "_strip_comments",
    "_infer_domain",
    "_domain_to_xp_branch",
    "_parse_tech_and_sp_unlocks",
    "_parse_modules",
    "_parse_module_slots_block",
    "_parse_chassis",
    "_parse_derived_archetypes",
    "_parse_upgrades",
    "_fingerprint_game_scripts",
    "load_design_db",
    "is_module_unlocked",
    "max_allowed_upgrade_level",
    "unlocked_modules_for_chassis",
    "_module_slot_xp_cost",
    "_DERIVED_PLANE_CHASSIS_RE",
    "_DERIVED_TANK_CHASSIS_RE",
    "resolve_base_chassis_key",
    "_FALLBACK_DERIVED_ARCHETYPES",
    "_FALLBACK_PLANE_ARCH_DEFAULTS",
    "_FALLBACK_CATEGORY_EQ_TYPES",
    "resolve_effective_chassis_key",
    "estimate_design_stats",
    "validate_design",
    "PRESETS",
    "list_presets",
    "resolve_preset",
]
