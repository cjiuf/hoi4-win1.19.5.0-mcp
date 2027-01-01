# -*- coding: utf-8 -*-
"""装备设计器偏移常量、缓存容器与 fastmem 检测（所有偏移均源自 offsets_win 单一真源）。"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

import offsets_win as _OW
import session_state as _SS

# ---------------------------------------------------------------------------
# 装备数据库、模块、升级、槽位与经验值偏移（全部取自 offsets_win）
# ---------------------------------------------------------------------------
G_EQUIPMENT_DB = _OW.G_EQUIPMENT_DB
DESIGN_VT_EQ_DB = _OW.DESIGN_VT_EQ_DB
DESIGN_DB_MODULES = _OW.DESIGN_DB_MODULES
DESIGN_DB_UPGRADES = _OW.DESIGN_DB_UPGRADES
DESIGN_DB_EQ_TYPES = _OW.DESIGN_DB_EQ_TYPES

DESIGN_VT_MODULE = _OW.DESIGN_VT_MODULE
DESIGN_VT_UPGRADE = _OW.DESIGN_VT_UPGRADE
DESIGN_MOD_ID = _OW.DESIGN_MOD_ID
DESIGN_MOD_VALID = _OW.DESIGN_MOD_VALID
DESIGN_MOD_KEY = _OW.DESIGN_MOD_KEY
DESIGN_MOD_CAT_ID = _OW.DESIGN_MOD_CAT_ID
DESIGN_UPG_ID = _OW.DESIGN_UPG_ID
DESIGN_UPG_KEY = _OW.DESIGN_UPG_KEY

DESIGN_ET_SLOTS = _OW.DESIGN_ET_SLOTS
DESIGN_SLOT_STRIDE = _OW.DESIGN_SLOT_STRIDE
DESIGN_SLOT_ID = _OW.DESIGN_SLOT_ID
DESIGN_SLOT_CATS = _OW.DESIGN_SLOT_CATS
DESIGN_SLOT_KEY = _OW.DESIGN_SLOT_KEY

DESIGN_XP_ARMY_Q15 = _OW.DESIGN_XP_ARMY_Q15
DESIGN_XP_NAVY_Q15 = _OW.DESIGN_XP_NAVY_Q15
DESIGN_XP_AIR_Q15 = _OW.DESIGN_XP_AIR_Q15
DESIGN_XP_Q15_SCALE = _OW.DESIGN_XP_Q15_SCALE

# ---------------------------------------------------------------------------
# CEquipmentVariant 与四大变体命令布局偏移（全部取自 offsets_win）
# ---------------------------------------------------------------------------
VARIANT_HANDLE = _OW.VARIANT_HANDLE
VARIANT_OWNER_TAG = _OW.VARIANT_OWNER_TAG
VARIANT_VERSION = _OW.VARIANT_VERSION
VARIANT_NAME = _OW.VARIANT_NAME
VARIANT_UPGRADES_VT = _OW.VARIANT_UPGRADES_VT
VARIANT_UP_LEVELS = _OW.VARIANT_UP_LEVELS
VARIANT_UP_LOCKED = _OW.VARIANT_UP_LOCKED
VARIANT_UP_ENABLED = _OW.VARIANT_UP_ENABLED
VARIANT_MODULES = _OW.VARIANT_MODULES
VARIANT_EQ_TYPE = _OW.VARIANT_EQ_TYPE
VARIANT_PARENT = _OW.VARIANT_PARENT
VARIANT_OBSOLETE = _OW.VARIANT_OBSOLETE
VARIANT_ICON = _OW.VARIANT_ICON
VARIANT_MIO_HANDLE = _OW.VARIANT_MIO_HANDLE

DESIGN_VT_CREATE = _OW.DESIGN_VT_CREATE
DESIGN_VT_CREATE_TAIL = _OW.DESIGN_VT_CREATE_TAIL
DESIGN_CANEXEC_CREATE = _OW.DESIGN_CANEXEC_CREATE
DESIGN_SIZE_CREATE = _OW.DESIGN_SIZE_CREATE

DESIGN_VT_UPDATE = _OW.DESIGN_VT_UPDATE
DESIGN_SIZE_UPDATE = _OW.DESIGN_SIZE_UPDATE

DESIGN_VT_SET_OBSOLETE = _OW.DESIGN_VT_SET_OBSOLETE
DESIGN_CANEXEC_SET_OBSOLETE = _OW.DESIGN_CANEXEC_SET_OBSOLETE
DESIGN_SIZE_SET_OBSOLETE = _OW.DESIGN_SIZE_SET_OBSOLETE

DESIGN_VT_RENAME = _OW.DESIGN_VT_RENAME
DESIGN_CANEXEC_RENAME = _OW.DESIGN_CANEXEC_RENAME
DESIGN_SIZE_RENAME = _OW.DESIGN_SIZE_RENAME

# ---------------------------------------------------------------------------
# 业务协议常量与进程级只读缓存容器
# ---------------------------------------------------------------------------
_HANDLE_TYPE_VARIANT = 70
_OPTIONAL_EMPTY_TAG = 170  # MSVC std::optional 空哨兵字节 (0xAA)

# 进程级活内存装备数据库缓存：key = (pid, base) -> catalog dict
_CATALOG_CACHE: Dict[Tuple[Any, Any], Dict[str, Any]] = {}
_SS.register_cache("variant_win._CATALOG_CACHE", container=_CATALOG_CACHE)

# 每个 CEquipmentType 的槽位表缓存：key = (pid, eq_type_ptr) -> list[dict]
_SLOTS_CACHE: Dict[Tuple[Any, int], List[Dict[str, Any]]] = {}
_SS.register_cache("variant_win._SLOTS_CACHE", container=_SLOTS_CACHE)


def _proc_key(p: Any) -> Tuple[Any, Any]:
    """生成用于进程级缓存隔离的 (pid, base) 键。"""
    return (getattr(p, "pid", None), getattr(p, "base", None))


def _fastmem_module():
    """按需获取已启用的 fastmem 批量读模块；不可用或禁用时返回 None。"""
    try:
        import fastmem as _fm
        if _fm.is_enabled():
            return _fm
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('variant_sub.constants._fastmem_module', _diag_e)
    return None
