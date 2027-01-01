# -*- coding: utf-8 -*-
"""装备设计器静态常量、路径定位、科技解锁与模块脚本解析。"""
from __future__ import annotations

import glob
import os
import re
from typing import Any, Dict, List, Optional, Set, Tuple

import session_state as _SS
from pdx_parser import (
    extract_macros as _extract_macros,
    find_game_dir as _find_game_dir,
    iter_container_blocks as _iter_container_blocks,
    parse_block_items as _parse_block_items,
    parse_float_map as _parse_float_map,
    parse_token_list as _parse_token_list,
    strip_comments as _pdx_strip_comments,
    to_float as _to_float,
)


_CACHE_SCHEMA = 3

# 源自 HOI4 1.19.5.0 common/defines/00_defines.lua 的权威默认 XP 成本
DEFAULT_MODULE_ADD_XP = 5.0
DEFAULT_MODULE_REPLACE_XP = 6.0
DEFAULT_MODULE_CONVERT_XP = 3.0
DEFAULT_MODULE_REMOVE_XP = 1.0

# 汇总预览时重点展示的核心战斗与工业数值字段
_TRACKED_STATS = frozenset({
    "build_cost_ic",
    "reliability",
    "maximum_speed",
    "soft_attack",
    "hard_attack",
    "breakthrough",
    "defense",
    "armor_value",
    "ap_attack",
    "hardness",
    "fuel_consumption",
    "max_strength",
    "air_attack",
    "air_defence",
    "air_agility",
    "air_ground_attack",
    "air_bombing",
    "air_range",
    "naval_strike_attack",
    "naval_strike_targetting",
    "air_superiority",
    "thrust",
    "weight",
    "lg_attack",
    "lg_armor_piercing",
    "hg_attack",
    "hg_armor_piercing",
    "torpedo_attack",
    "sub_attack",
    "anti_air_attack",
    "surface_detection",
    "sub_detection",
    "surface_visibility",
    "sub_visibility",
    "naval_speed",
    "naval_range",
})

# 进程内数据库缓存（注册到 session_state 以便测试重置）
_MEM_DB: Dict[str, Dict[str, Any]] = {}
_SS.register_cache("designmeta._MEM_DB", container=_MEM_DB)


# ---------------------------------------------------------------------------
# 路径定位、文本清洗与领域归类
# ---------------------------------------------------------------------------

def game_dir() -> Optional[str]:
    """定位本地 HOI4 安装目录（优先环境变量与 mapdata，兜底 pdx_parser）。"""
    env_dir = os.environ.get("HOI4_GAME_DIR")
    if env_dir and os.path.isdir(env_dir):
        return env_dir
    try:
        import mapdata
        gd = getattr(mapdata, "GAME", None)
        if gd and os.path.isdir(gd):
            return gd
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('designmeta_sub.parser_modules.game_dir', _diag_e)
    return _find_game_dir()


def _strip_comments(text: str) -> str:
    """去除 Clausewitz 脚本文本注释并压缩空白。"""
    return _pdx_strip_comments(text, compact=True)


def _read_clean_script(path: str) -> Optional[str]:
    """读取并清洗单个 Clausewitz 脚本文本；读取失败时返回 None。"""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            raw = fh.read()
    except OSError:
        return None
    return _strip_comments(raw)


def _infer_domain(key: str, interface_cat: str = "", filename: str = "") -> str:
    """根据键名、界面分类与文件名推断装备所属域（land / air / naval / other）。"""
    low = f"{key} {interface_cat} {filename}".lower()
    if any(t in low for t in ("plane", "airframe", "air_", "interface_category_air")):
        return "air"
    if any(t in low for t in ("ship", "submarine", "hull", "naval", "capital_ship", "screen_ship")):
        return "naval"
    if any(t in low for t in ("tank", "armor", "land", "amphibious", "railway", "train")):
        return "land"
    return "other"


def _domain_to_xp_branch(domain: str) -> str:
    """将装备域映射至对应的三军经验分支（army / navy / air）。"""
    if domain == "air":
        return "air"
    if domain == "naval":
        return "navy"
    return "army"


# ---------------------------------------------------------------------------
# 科技解锁与特别工程模块解析
# ---------------------------------------------------------------------------

def _append_unique_tokens(target: Dict[str, List[str]], tkey: str, block_body: str) -> None:
    """将科技块内解锁的装备/模块标识追加至反向映射（去重保序）。"""
    for tok in _parse_token_list(block_body):
        lst = target.setdefault(tok, [])
        if tkey not in lst:
            lst.append(tkey)


def _extract_tech_unlocks_from_text(
    clean: str,
    mod_to_techs: Dict[str, List[str]],
    eq_to_techs: Dict[str, List[str]],
) -> None:
    """从单个科技脚本文本中提取模块与装备的前置科技映射。"""
    for tkey, tblk in _iter_container_blocks(clean, "technologies"):
        for em in re.finditer(r"\benable_equipment_modules\s*=\s*\{([^}]+)\}", tblk):
            _append_unique_tokens(mod_to_techs, tkey, em.group(1))
        for ee in re.finditer(r"\benable_equipments\s*=\s*\{([^}]+)\}", tblk):
            _append_unique_tokens(eq_to_techs, tkey, ee.group(1))


def _parse_tech_and_sp_unlocks(gdir: str) -> Tuple[Dict[str, List[str]], Dict[str, List[str]], Set[str]]:
    """解析 technologies/*.txt 与 special_projects/**/*.txt。

    返回 ``(mod_to_techs, eq_to_techs, sp_modules)``。
    """
    mod_to_techs: Dict[str, List[str]] = {}
    eq_to_techs: Dict[str, List[str]] = {}
    sp_modules: Set[str] = set()

    tech_glob = os.path.join(gdir, "common", "technologies", "*.txt")
    for tf in sorted(glob.glob(tech_glob)):
        clean = _read_clean_script(tf)
        if clean is not None:
            _extract_tech_unlocks_from_text(clean, mod_to_techs, eq_to_techs)

    sp_glob = os.path.join(gdir, "common", "special_projects", "**", "*.txt")
    for spf in sorted(glob.glob(sp_glob, recursive=True)):
        clean = _read_clean_script(spf)
        if clean is None:
            continue
        for em in re.finditer(r"\benable_equipment_modules\s*=\s*\{([^}]+)\}", clean):
            sp_modules.update(_parse_token_list(em.group(1)))

    return mod_to_techs, eq_to_techs, sp_modules


# ---------------------------------------------------------------------------
# 模块定义解析（_parse_modules 拆解）
# ---------------------------------------------------------------------------

def _split_module_scalars(
    scalars: List[Tuple[str, str]],
) -> Tuple[Dict[str, str], List[str], List[str], List[str], List[str]]:
    """拆分模块顶层标量字段与装备类型允许/附加/禁用列表。"""
    kv: Dict[str, str] = {}
    allow_eq: List[str] = []
    add_eq: List[str] = []
    forbid_eq: List[str] = []
    forbid_exact: List[str] = []
    list_targets = {
        "allow_equipment_type": allow_eq,
        "add_equipment_type": add_eq,
        "forbid_equipment_type": forbid_eq,
        "forbid_equipment_type_exact_match": forbid_exact,
    }
    for k, v in scalars:
        target = list_targets.get(k)
        if target is not None:
            target.append(v)
        else:
            kv[k] = v
    return kv, allow_eq, add_eq, forbid_eq, forbid_exact


def _parse_mission_type_stats(sblk: str, macros: Dict[str, float]) -> Optional[Dict[str, Any]]:
    """解析单个 ``mission_type_stats`` 子块。"""
    _, m_subs = _parse_block_items(sblk)
    m_lim: List[str] = []
    m_add: Dict[str, float] = {}
    m_avg: Dict[str, float] = {}
    for msk, msblk in m_subs:
        if msk == "limit":
            m_lim.extend(_parse_token_list(msblk))
        elif msk == "add_stats":
            m_add.update(_parse_float_map(msblk, macros))
        elif msk == "add_average_stats":
            m_avg.update(_parse_float_map(msblk, macros))
    if not (m_add or m_avg):
        return None
    return {
        "missions": m_lim,
        "add_stats": m_add,
        "add_average_stats": m_avg,
    }


def _parse_can_convert_from(sblk: str, macros: Dict[str, float]) -> Optional[Dict[str, Any]]:
    """解析单个 ``can_convert_from`` 子块。"""
    cf_sc, _ = _parse_block_items(sblk)
    cf_kv = dict(cf_sc)
    entry: Dict[str, Any] = {}
    if "module" in cf_kv:
        entry["module"] = cf_kv["module"]
    if "module_category" in cf_kv:
        entry["module_category"] = cf_kv["module_category"]
    if "convert_cost_ic" in cf_kv:
        cv = _to_float(cf_kv["convert_cost_ic"], macros)
        if cv is not None:
            entry["convert_cost_ic"] = cv
    return entry or None


def _parse_module_subblocks(
    subblocks: List[Tuple[str, str]],
    macros: Dict[str, float],
    add_eq: List[str],
) -> Tuple[
    Dict[str, float],
    Dict[str, float],
    Dict[str, float],
    Dict[str, float],
    List[Dict[str, Any]],
    List[Dict[str, Any]],
]:
    """解析模块的全部嵌套子块（属性加成、资源、任务属性、低费转换规则）。"""
    add_stats: Dict[str, float] = {}
    mult_stats: Dict[str, float] = {}
    avg_stats: Dict[str, float] = {}
    resources: Dict[str, float] = {}
    convert_from: List[Dict[str, Any]] = []
    mission_stats: List[Dict[str, Any]] = []

    float_targets = {
        "add_stats": add_stats,
        "multiply_stats": mult_stats,
        "add_average_stats": avg_stats,
        "build_cost_resources": resources,
    }
    for sk, sblk in subblocks:
        if sk == "add_equipment_type":
            add_eq.extend(_parse_token_list(sblk))
        elif sk in float_targets:
            float_targets[sk].update(_parse_float_map(sblk, macros))
        elif sk == "mission_type_stats":
            ms_entry = _parse_mission_type_stats(sblk, macros)
            if ms_entry is not None:
                mission_stats.append(ms_entry)
        elif sk == "can_convert_from":
            cf_entry = _parse_can_convert_from(sblk, macros)
            if cf_entry is not None:
                convert_from.append(cf_entry)

    return add_stats, mult_stats, avg_stats, resources, convert_from, mission_stats


def _build_module_record(
    mkey: str,
    mblk: str,
    macros: Dict[str, float],
    fn: str,
    mod_to_techs: Dict[str, List[str]],
    sp_modules: Set[str],
) -> Dict[str, Any]:
    """构造单个装备模块的标准化元数据字典。"""
    scalars, subblocks = _parse_block_items(mblk)
    kv, allow_eq, add_eq, forbid_eq, forbid_exact = _split_module_scalars(scalars)
    add_stats, mult_stats, avg_stats, resources, convert_from, mission_stats = (
        _parse_module_subblocks(subblocks, macros, add_eq)
    )

    req_techs = list(mod_to_techs.get(mkey, ()))
    # 在 1.19.5.0 中所有常规模块都列于 technologies/*.txt；未出现在任何科技中的模块
    # 基本均为特别工程或特殊事件限定（如核引擎、冰航母甲板、喷气轴流引擎等）。
    sp_only = (mkey in sp_modules) or (not req_techs)

    xp_val = _to_float(kv.get("xp_cost", ""), macros)
    dismantle_val = _to_float(kv.get("dismantle_cost_ic", ""), macros)

    return {
        "key": mkey,
        "category": kv.get("category", ""),
        "parent": kv.get("parent"),
        "abbreviation": kv.get("abbreviation", ""),
        "domain": _infer_domain(mkey, kv.get("category", ""), fn),
        "xp_cost": xp_val,
        "dismantle_cost_ic": dismantle_val or 0.0,
        "add_stats": add_stats,
        "multiply_stats": mult_stats,
        "add_average_stats": avg_stats,
        "mission_stats": mission_stats,
        "build_cost_resources": resources,
        "can_convert_from": convert_from,
        "add_equipment_type": add_eq,
        "allow_equipment_type": allow_eq,
        "forbid_equipment_type": forbid_eq,
        "forbid_equipment_type_exact_match": forbid_exact,
        "required_techs": req_techs,
        "special_project_only": bool(sp_only),
    }


def _parse_modules(
    gdir: str,
    mod_to_techs: Dict[str, List[str]],
    sp_modules: Set[str],
) -> Dict[str, Dict[str, Any]]:
    """解析 ``common/units/equipment/modules/*.txt`` 中的全部装备模块定义。"""
    modules: Dict[str, Dict[str, Any]] = {}
    mod_glob = os.path.join(gdir, "common", "units", "equipment", "modules", "*.txt")
    for mf in sorted(glob.glob(mod_glob)):
        clean = _read_clean_script(mf)
        if clean is None:
            continue
        fn = os.path.basename(mf)
        macros = _extract_macros(clean)
        for mkey, mblk in _iter_container_blocks(clean, "equipment_modules"):
            if mkey == "limit":
                continue
            modules[mkey] = _build_module_record(
                mkey, mblk, macros, fn, mod_to_techs, sp_modules
            )
    return modules
