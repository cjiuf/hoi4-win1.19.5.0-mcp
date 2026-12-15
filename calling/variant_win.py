# -*- coding: utf-8 -*-
"""Windows PE 1.19.5.0 装备设计器引擎薄门面（实际实现已按无环 DAG 拆解至 calling/variant_sub/）。"""
from __future__ import annotations

import os as _os
import sys as _sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
if _HERE not in _sys.path:
    _sys.path.insert(0, _HERE)

import offsets as O
import offsets_win as _OW

from variant_sub.constants import (
    DESIGN_CANEXEC_CREATE,
    DESIGN_CANEXEC_RENAME,
    DESIGN_CANEXEC_SET_OBSOLETE,
    DESIGN_DB_EQ_TYPES,
    DESIGN_DB_MODULES,
    DESIGN_DB_UPGRADES,
    DESIGN_ET_SLOTS,
    DESIGN_MOD_CAT_ID,
    DESIGN_MOD_ID,
    DESIGN_MOD_KEY,
    DESIGN_MOD_VALID,
    DESIGN_SIZE_CREATE,
    DESIGN_SIZE_RENAME,
    DESIGN_SIZE_SET_OBSOLETE,
    DESIGN_SIZE_UPDATE,
    DESIGN_SLOT_CATS,
    DESIGN_SLOT_ID,
    DESIGN_SLOT_KEY,
    DESIGN_SLOT_STRIDE,
    DESIGN_UPG_ID,
    DESIGN_UPG_KEY,
    DESIGN_VT_CREATE,
    DESIGN_VT_CREATE_TAIL,
    DESIGN_VT_EQ_DB,
    DESIGN_VT_MODULE,
    DESIGN_VT_RENAME,
    DESIGN_VT_SET_OBSOLETE,
    DESIGN_VT_UPDATE,
    DESIGN_VT_UPGRADE,
    DESIGN_XP_AIR_Q15,
    DESIGN_XP_ARMY_Q15,
    DESIGN_XP_NAVY_Q15,
    DESIGN_XP_Q15_SCALE,
    G_EQUIPMENT_DB,
    VARIANT_EQ_TYPE,
    VARIANT_HANDLE,
    VARIANT_ICON,
    VARIANT_MIO_HANDLE,
    VARIANT_MODULES,
    VARIANT_NAME,
    VARIANT_OBSOLETE,
    VARIANT_OWNER_TAG,
    VARIANT_PARENT,
    VARIANT_UP_ENABLED,
    VARIANT_UP_LEVELS,
    VARIANT_UP_LOCKED,
    VARIANT_UPGRADES_VT,
    VARIANT_VERSION,
    _CATALOG_CACHE,
    _HANDLE_TYPE_VARIANT,
    _OPTIONAL_EMPTY_TAG,
    _SLOTS_CACHE,
    _fastmem_module,
    _proc_key,
)
from variant_sub.catalog import (
    _batch_read_blocks,
    _pack_handle,
    _read_pdx_i32_array,
    _read_std_string,
    _read_std_string_from_block,
    _unpack_handle,
    load_live_equipment_catalog,
    read_country_xp,
    read_eq_type_slots,
)
from variant_sub.inspect import (
    _match_category,
    equipment_variants,
    inspect_equipment_designer,
    read_variant_detail,
    unlocked_modules,
)
from variant_sub.commands import (
    _copy_parent_upgrades_to_cmd,
    _find_parent_variant_for_chassis,
    _resolve_variant_handle_in_country,
    _write_base_init,
    _write_msvc_string,
    _write_pdx_array,
    build_create_variant_cmd,
    build_rename_variant_cmd,
    build_set_obsolete_cmd,
    build_update_variant_cmd,
    rename_equipment_variant,
    set_variant_obsolete,
)
from variant_sub.designer import (
    design_equipment,
    design_equipment_preset,
)

__all__ = [
    "O", "G_EQUIPMENT_DB", "DESIGN_VT_EQ_DB", "DESIGN_DB_MODULES", "DESIGN_DB_UPGRADES",
    "DESIGN_DB_EQ_TYPES", "DESIGN_VT_MODULE", "DESIGN_VT_UPGRADE", "DESIGN_MOD_ID",
    "DESIGN_MOD_VALID", "DESIGN_MOD_KEY", "DESIGN_MOD_CAT_ID", "DESIGN_UPG_ID", "DESIGN_UPG_KEY",
    "DESIGN_ET_SLOTS", "DESIGN_SLOT_STRIDE", "DESIGN_SLOT_ID", "DESIGN_SLOT_CATS",
    "DESIGN_SLOT_KEY", "DESIGN_XP_ARMY_Q15", "DESIGN_XP_NAVY_Q15", "DESIGN_XP_AIR_Q15",
    "DESIGN_XP_Q15_SCALE", "VARIANT_HANDLE", "VARIANT_OWNER_TAG", "VARIANT_VERSION", "VARIANT_NAME",
    "VARIANT_UPGRADES_VT", "VARIANT_UP_LEVELS", "VARIANT_UP_LOCKED", "VARIANT_UP_ENABLED",
    "VARIANT_MODULES", "VARIANT_EQ_TYPE", "VARIANT_PARENT", "VARIANT_OBSOLETE", "VARIANT_ICON",
    "VARIANT_MIO_HANDLE", "DESIGN_VT_CREATE", "DESIGN_VT_CREATE_TAIL", "DESIGN_CANEXEC_CREATE",
    "DESIGN_SIZE_CREATE", "DESIGN_VT_UPDATE", "DESIGN_SIZE_UPDATE", "DESIGN_VT_SET_OBSOLETE",
    "DESIGN_CANEXEC_SET_OBSOLETE", "DESIGN_SIZE_SET_OBSOLETE", "DESIGN_VT_RENAME",
    "DESIGN_CANEXEC_RENAME", "DESIGN_SIZE_RENAME", "load_live_equipment_catalog", "read_country_xp",
    "read_eq_type_slots", "read_variant_detail", "equipment_variants", "unlocked_modules",
    "inspect_equipment_designer", "build_create_variant_cmd", "build_update_variant_cmd",
    "build_set_obsolete_cmd", "build_rename_variant_cmd", "set_variant_obsolete",
    "rename_equipment_variant", "design_equipment", "design_equipment_preset",
]

# 私有重导出（不列入 __all__；保留 `from x import _name` 兼容，同时让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _CATALOG_CACHE, _HANDLE_TYPE_VARIANT, _OPTIONAL_EMPTY_TAG, _OW, _SLOTS_CACHE,
    _batch_read_blocks, _copy_parent_upgrades_to_cmd, _fastmem_module,
    _find_parent_variant_for_chassis, _match_category, _pack_handle, _proc_key,
    _read_pdx_i32_array, _read_std_string, _read_std_string_from_block,
    _resolve_variant_handle_in_country, _unpack_handle, _write_base_init, _write_msvc_string,
    _write_pdx_array,
)
