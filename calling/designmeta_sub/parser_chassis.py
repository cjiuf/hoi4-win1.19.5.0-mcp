# -*- coding: utf-8 -*-
"""装备底盘继承展开、角色派生原型、升级定义解析与 JSON 缓存加载。"""
from __future__ import annotations

import glob
import hashlib
import os
from typing import Any, Dict, List, Optional, Set, Tuple

from . import parser_modules as PM
from ._facade import dm_hook


# ---------------------------------------------------------------------------
# 底盘槽位、数量上限与原始条目解析（_parse_chassis 拆解）
# ---------------------------------------------------------------------------

def _parse_module_slots_block(inner: str) -> Dict[str, Any]:
    """解析 ``module_slots = { ... }``，保留 ``inherit`` / ``empty`` / 具体槽位定义。"""
    slots: Dict[str, Any] = {}
    scalars, subblocks = PM._parse_block_items(inner)
    for k, v in scalars:
        # 例：fixed_auxiliary_weapon_slot_1 = inherit / empty
        slots[k] = v
    for sk, sblk in subblocks:
        sc, sb = PM._parse_block_items(sblk)
        kv = dict(sc)
        cats: List[str] = []
        for ssk, ssblk in sb:
            if ssk == "allowed_module_categories":
                cats.extend(PM._parse_token_list(ssblk))
        slots[sk] = {
            "required": kv.get("required", "no").lower() == "yes",
            "allowed_module_categories": cats,
        }
    return slots


def _parse_module_count_limit(sblk: str, macros: Dict[str, float]) -> Optional[Dict[str, Any]]:
    """解析单个 ``module_count_limit`` 子块。"""
    lm_sc, _ = PM._parse_block_items(sblk)
    lm_entry: Dict[str, Any] = {}
    for lk, lv in lm_sc:
        if lk == "module":
            lm_entry["module"] = lv
        elif lk == "category":
            lm_entry["category"] = lv
        elif lk == "count<":
            fv = PM._to_float(lv, macros)
            if fv is not None:
                lm_entry["max_count"] = max(0, int(fv) - 1)
        elif lk == "count":
            fv = PM._to_float(lv, macros)
            if fv is not None:
                lm_entry["max_count"] = int(fv)
    if "max_count" in lm_entry and ("module" in lm_entry or "category" in lm_entry):
        return lm_entry
    return None


def _collect_chassis_subblocks(
    subblocks: List[Tuple[str, str]], macros: Dict[str, float], initial_slots_mode: Any
) -> Tuple[Any, Dict[str, str], Dict[str, float], List[str], List[Dict[str, Any]], List[str]]:
    """解析底盘的嵌套子块（槽位、默认模块、资源、升级、数量上限、允许角色类型）。"""
    slots_mode: Any = initial_slots_mode
    default_mods: Dict[str, str] = {}
    resources: Dict[str, float] = {}
    upgrades: List[str] = []
    limits: List[Dict[str, Any]] = []
    allowed_types: List[str] = []
    parse_slots_fn = dm_hook("_parse_module_slots_block", _parse_module_slots_block)

    for sk, sblk in subblocks:
        if sk == "module_slots":
            slots_mode = parse_slots_fn(sblk)
        elif sk == "allowed_types":
            allowed_types.extend(PM._parse_token_list(sblk))
        elif sk == "default_modules":
            dm_sc, _ = PM._parse_block_items(sblk)
            default_mods.update(dm_sc)
        elif sk == "resources":
            resources.update(PM._parse_float_map(sblk, macros))
        elif sk == "upgrades":
            upgrades.extend(PM._parse_token_list(sblk))
        elif sk == "module_count_limit":
            lm_entry = _parse_module_count_limit(sblk, macros)
            if lm_entry is not None:
                limits.append(lm_entry)
    return slots_mode, default_mods, resources, upgrades, limits, allowed_types


def _parse_raw_chassis_entry(ekey: str, eblk: str, macros: Dict[str, float], fn: str) -> Dict[str, Any]:
    """将单个 ``equipments`` 条目解析为未展开继承链的原始底盘结构。"""
    scalars, subblocks = PM._parse_block_items(eblk)
    kv: Dict[str, str] = {}
    stats: Dict[str, float] = {}
    for k, v in scalars:
        kv[k] = v
        if k in PM._TRACKED_STATS:
            fv = PM._to_float(v, macros)
            if fv is not None:
                stats[k] = fv

    init_mode = "inherit" if kv.get("module_slots") == "inherit" else None
    slots_mode, default_mods, resources, upgrades, limits, allowed_types = (
        _collect_chassis_subblocks(subblocks, macros, init_mode)
    )
    year_val = PM._to_float(kv.get("year", ""), macros)
    return {
        "key": ekey, "archetype": kv.get("archetype"), "parent": kv.get("parent"),
        "year": int(year_val) if year_val is not None else None,
        "is_archetype": kv.get("is_archetype", "no").lower() == "yes",
        "is_buildable": kv.get("is_buildable", "yes").lower() != "no",
        "type": kv.get("type", ""), "type_override": kv.get("type_override", ""),
        "allowed_types": allowed_types, "interface_category": kv.get("interface_category", ""),
        "file": fn, "slots_mode": slots_mode, "default_modules": default_mods,
        "resources": resources, "upgrades": upgrades, "module_count_limits": limits, "stats": stats,
    }


def _copy_slots(slots: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """深拷贝底盘槽位定义字典，避免继承链间共享可变列表。"""
    return {
        sk: {"required": bool(sv["required"]), "allowed_module_categories": list(sv["allowed_module_categories"])}
        for sk, sv in slots.items()
    }


def _merge_chassis_base_chain(base_chain: List[Dict[str, Any]]) -> Dict[str, Any]:
    """按 archetype -> parent 顺序聚合基类底盘的各项可继承字段。"""
    state: Dict[str, Any] = {
        "stats": {}, "resources": {}, "defaults": {}, "slots": {},
        "upgrades": [], "limits": [], "iface": "", "type": "", "type_override": "", "allowed_types": [],
    }
    for base in base_chain:
        state["stats"].update(base.get("base_stats") or {})
        state["resources"].update(base.get("base_resources") or {})
        state["defaults"].update(base.get("default_modules") or {})
        if base.get("module_slots"):
            state["slots"] = _copy_slots(base["module_slots"])
        if base.get("upgrades"):
            state["upgrades"] = list(base["upgrades"])
        if base.get("module_count_limits"):
            state["limits"] = [dict(x) for x in base["module_count_limits"]]
        for src_key, dst_key in (("interface_category", "iface"), ("type", "type"), ("type_override", "type_override")):
            if base.get(src_key):
                state[dst_key] = base[src_key]
        if base.get("allowed_types"):
            state["allowed_types"] = list(base["allowed_types"])
    return state


def _apply_chassis_slots_override(slots_mode: Any, merged_slots: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """根据当前底盘的 ``module_slots`` 声明覆写/继承/清空槽位表。"""
    if isinstance(slots_mode, dict):
        # 在 HOI4 中，module_slots = { ... } 显式列出该底盘的全部槽位；
        # 若某槽位值为 "inherit"，沿用父级同名槽位；值为 "empty" 则移除该槽位。
        new_slots: Dict[str, Dict[str, Any]] = {}
        for sk, sv in slots_mode.items():
            if sv == "inherit":
                if sk in merged_slots:
                    new_slots[sk] = dict(merged_slots[sk])
            elif sv == "empty":
                continue
            elif isinstance(sv, dict):
                new_slots[sk] = {
                    "required": bool(sv["required"]),
                    "allowed_module_categories": list(sv["allowed_module_categories"]),
                }
        return new_slots
    if slots_mode is None and not merged_slots:
        return {}
    return merged_slots


def _overlay_current_chassis(cur: Dict[str, Any], st: Dict[str, Any]) -> Dict[str, Any]:
    """将当前底盘定义叠加到基类聚合状态上，并返回合并后的关键元数据。"""
    st["stats"].update(cur["stats"])
    if cur["resources"]:
        st["resources"] = dict(cur["resources"])
    st["defaults"].update(cur["default_modules"])
    if cur["upgrades"]:
        st["upgrades"] = list(cur["upgrades"])
    if cur["module_count_limits"]:
        st["limits"].extend(dict(x) for x in cur["module_count_limits"])
    return {
        "slots": _apply_chassis_slots_override(cur["slots_mode"], st["slots"]),
        "iface": cur["interface_category"] or st["iface"],
        "eq_type": cur["type"] or st["type"],
        "type_override": cur["type_override"] or st["type_override"],
        "allowed_types": list(cur["allowed_types"]) if cur["allowed_types"] else list(st["allowed_types"]),
    }


def _resolve_chassis_entry(
    key: str,
    raw: Dict[str, Dict[str, Any]],
    eq_to_techs: Dict[str, List[str]],
    resolved_cache: Dict[str, Dict[str, Any]],
    visiting: Set[str],
) -> Dict[str, Any]:
    """递归展开单个底盘的 ``archetype -> parent -> current`` 继承链。"""
    if key in resolved_cache:
        return resolved_cache[key]
    if key in visiting:
        return {}
    cur = raw[key]
    visiting.add(key)

    base_chain: List[Dict[str, Any]] = []
    arch, parent = cur.get("archetype"), cur.get("parent")
    bases: List[str] = []
    if arch:
        bases.append(arch)
    if parent and parent != arch:
        bases.append(parent)
    for base_k in bases:
        if base_k in raw and base_k != key:
            base_chain.append(_resolve_chassis_entry(base_k, raw, eq_to_techs, resolved_cache, visiting))

    st = _merge_chassis_base_chain(base_chain)
    ov = _overlay_current_chassis(cur, st)
    domain = dm_hook("_infer_domain", PM._infer_domain)(key, f"{ov['iface']} {ov['eq_type']}", cur["file"])
    res = {
        "key": key, "archetype": arch or (key if cur["is_archetype"] else None), "parent": parent,
        "year": cur["year"], "is_archetype": bool(cur["is_archetype"]), "is_buildable": bool(cur["is_buildable"]),
        "type": ov["eq_type"], "type_override": ov["type_override"], "allowed_types": ov["allowed_types"],
        "interface_category": ov["iface"], "domain": domain,
        "xp_branch": dm_hook("_domain_to_xp_branch", PM._domain_to_xp_branch)(domain),
        "module_slots": ov["slots"],
        "default_modules": {k: v for k, v in st["defaults"].items() if v and v != "empty"},
        "module_count_limits": st["limits"], "upgrades": st["upgrades"],
        "base_stats": st["stats"], "base_resources": st["resources"],
        "required_techs": list(eq_to_techs.get(key, ())),
    }
    visiting.discard(key)
    resolved_cache[key] = res
    return res


def _parse_chassis(gdir: str, eq_to_techs: Dict[str, List[str]]) -> Dict[str, Dict[str, Any]]:
    """解析 ``common/units/equipment/*.txt`` 中全部可设计底盘并展开继承链。"""
    raw: Dict[str, Dict[str, Any]] = {}
    eq_glob = os.path.join(gdir, "common", "units", "equipment", "*.txt")
    for ef in sorted(glob.glob(eq_glob)):
        clean = PM._read_clean_script(ef)
        if clean is None:
            continue
        fn = os.path.basename(ef)
        macros = PM._extract_macros(clean)
        for ekey, eblk in PM._iter_container_blocks(clean, "equipments"):
            raw[ekey] = _parse_raw_chassis_entry(ekey, eblk, macros, fn)

    resolved_cache: Dict[str, Dict[str, Any]] = {}
    out: Dict[str, Dict[str, Any]] = {}
    for k in raw:
        r = _resolve_chassis_entry(k, raw, eq_to_techs, resolved_cache, set())
        if r.get("module_slots"):
            out[k] = r
    return out


# ---------------------------------------------------------------------------
# 角色派生原型与升级项解析
# ---------------------------------------------------------------------------

def _collect_derived_entry(dkey: str, dblk: str, mapping: Dict[str, str]) -> None:
    """解析单个 ``duplicate_archetypes`` 条目并写入角色派生映射表。"""
    scalars, subblocks = PM._parse_block_items(dblk)
    kv = dict(scalars)
    if (
        str(kv.get("module_slots", "")).lower() == "none"
        or str(kv.get("only_duplicate_archetype", "")).lower() == "yes"
    ):
        return
    base_arch = kv.get("archetype")
    if not base_arch:
        return
    role_types: List[str] = [kv["type"]] if kv.get("type") else []
    for sk, sblk in subblocks:
        if sk == "type":
            role_types.extend(PM._parse_token_list(sblk))
    for rt in role_types:
        if rt and rt != "armor":
            mapping.setdefault(f"{base_arch}:{rt}", dkey)


def _parse_derived_archetypes(gdir: str) -> Dict[str, str]:
    """解析 ``common/units/equipment/*.txt`` 中的 ``duplicate_archetypes`` 角色派生映射。

    返回 ``{"<base_archetype>:<role_type>": "<derived_archetype>"}``，例如：
    ``"small_plane_airframe:cas" -> "small_plane_cas_airframe"``。
    自动跳过 ``module_slots = none`` 的非设计器旧兼容条目（如 ``jet_fighter_equipment``）。
    """
    mapping: Dict[str, str] = {}
    eq_glob = os.path.join(gdir, "common", "units", "equipment", "*.txt")
    for ef in sorted(glob.glob(eq_glob)):
        clean = PM._read_clean_script(ef)
        if clean is None or "duplicate_archetypes" not in clean:
            continue
        for dkey, dblk in PM._iter_container_blocks(clean, "duplicate_archetypes"):
            _collect_derived_entry(dkey, dblk, mapping)
    return mapping


def _parse_upgrade_level_reqs(sblk: str) -> Dict[int, str]:
    """解析升级项 ``level_requirements`` 子块中的科技等级门槛。"""
    level_reqs: Dict[int, str] = {}
    _, req_blocks = PM._parse_block_items(sblk)
    for lv_str, rblk in req_blocks:
        try:
            lv_i = int(lv_str)
        except ValueError:
            continue
        r_sc, _ = PM._parse_block_items(rblk)
        r_kv = dict(r_sc)
        if "has_tech" in r_kv:
            level_reqs[lv_i] = r_kv["has_tech"]
    return level_reqs


def _parse_single_upgrade(ukey: str, ublk: str, macros: Dict[str, float]) -> Dict[str, Any]:
    """解析单个装备升级项（引擎/装甲/主炮等）的属性与费用定义。"""
    scalars, subblocks = PM._parse_block_items(ublk)
    kv = dict(scalars)
    max_lv = int(PM._to_float(kv.get("max_level", "5"), macros) or 5)
    cost_by_level = 1.0
    add_stats: Dict[str, float] = {}
    mult_stats: Dict[str, float] = {}
    level_reqs: Dict[int, str] = {}

    for k, v in scalars:
        if k not in PM._TRACKED_STATS:
            continue
        fv = PM._to_float(v, macros)
        if fv is not None:
            # 顶层 reliability 等为每级增量（tank_nsb_engine_upgrade: reliability = -0.015）
            (add_stats if k == "reliability" else mult_stats)[k] = fv

    for sk, sblk in subblocks:
        if sk == "linear_cost":
            lc_sc, _ = PM._parse_block_items(sblk)
            cbl = PM._to_float(dict(lc_sc).get("cost_by_level", "1"), macros)
            if cbl is not None:
                cost_by_level = cbl
        elif sk == "add_stats":
            add_stats.update(PM._parse_float_map(sblk, macros))
        elif sk == "level_requirements":
            level_reqs.update(_parse_upgrade_level_reqs(sblk))

    return {
        "key": ukey, "max_level": max_lv, "cost_branch": kv.get("cost", "land"),
        "cost_by_level": cost_by_level, "level_requirements": level_reqs,
        "add_stats": add_stats, "mult_stats": mult_stats,
    }


def _parse_upgrades(gdir: str) -> Dict[str, Dict[str, Any]]:
    """解析 ``common/units/equipment/upgrades/*.txt`` 中的全部装备升级定义。"""
    upgrades: Dict[str, Dict[str, Any]] = {}
    up_glob = os.path.join(gdir, "common", "units", "equipment", "upgrades", "*.txt")
    for uf in sorted(glob.glob(up_glob)):
        clean = PM._read_clean_script(uf)
        if clean is None:
            continue
        macros = PM._extract_macros(clean)
        for ukey, ublk in PM._iter_container_blocks(clean, "upgrades"):
            upgrades[ukey] = _parse_single_upgrade(ukey, ublk, macros)
    return upgrades


# ---------------------------------------------------------------------------
# 脚本指纹与纯 JSON 缓存加载
# ---------------------------------------------------------------------------

def _fingerprint_game_scripts(gdir: str) -> str:
    """对装备/模块/升级/科技脚本目录计算轻量内容指纹（文件名+大小+mtime）。"""
    h = hashlib.sha256()
    h.update(os.path.normcase(os.path.abspath(gdir)).encode("utf-8", "ignore"))
    patterns = (
        os.path.join(gdir, "common", "units", "equipment", "*.txt"),
        os.path.join(gdir, "common", "units", "equipment", "modules", "*.txt"),
        os.path.join(gdir, "common", "units", "equipment", "upgrades", "*.txt"),
        os.path.join(gdir, "common", "technologies", "*.txt"),
    )
    for pat in patterns:
        for fp in sorted(glob.glob(pat)):
            try:
                st = os.stat(fp)
                h.update(f"{os.path.basename(fp)}:{st.st_size}:{int(st.st_mtime)}|".encode("utf-8"))
            except OSError:
                continue
    return h.hexdigest()[:24]


def _try_load_cached_db(cache_path: str, fp: str) -> Optional[Dict[str, Any]]:
    """尝试从本地 JSON 缓存读取规则库，schema 或指纹不匹配时返回 None。"""
    try:
        import safe_cache
        if not safe_cache.exists(cache_path):
            return None
        cached = safe_cache.load(cache_path)
    except Exception:
        return None
    if (
        isinstance(cached, dict) and cached.get("schema") == PM._CACHE_SCHEMA
        and cached.get("fingerprint") == fp and cached.get("modules") and cached.get("chassis")
    ):
        return cached
    return None


def _save_db_cache(cache_path: str, db: Dict[str, Any]) -> None:
    """将构建好的规则库安全写入纯 JSON 缓存（静默忽略磁盘异常）。"""
    try:
        import safe_cache
        safe_cache.save(cache_path, db, fmt="json")
    except Exception:
        pass


def load_design_db(gdir: Optional[str] = None, force_rebuild: bool = False) -> Dict[str, Any]:
    """加载或构建离线装备设计器规则库（纯 JSON 本地缓存，0 注入）。"""
    gd = gdir or dm_hook("game_dir", PM.game_dir)()
    if not gd or not os.path.isdir(gd):
        raise FileNotFoundError("无法定位 HOI4 游戏安装目录（可设置 HOI4_GAME_DIR）")

    mem_db = dm_hook("_MEM_DB", PM._MEM_DB)
    norm_gd = os.path.normcase(os.path.abspath(gd))
    if not force_rebuild and norm_gd in mem_db:
        return mem_db[norm_gd]

    fp = dm_hook("_fingerprint_game_scripts", _fingerprint_game_scripts)(gd)
    cache_path = PM._SS.state_path("designmeta_v1.json")
    if not force_rebuild:
        cached = _try_load_cached_db(cache_path, fp)
        if cached is not None:
            mem_db[norm_gd] = cached
            return cached

    mod_to_techs, eq_to_techs, sp_modules = dm_hook("_parse_tech_and_sp_unlocks", PM._parse_tech_and_sp_unlocks)(gd)
    db = {
        "schema": PM._CACHE_SCHEMA,
        "fingerprint": fp,
        "modules": dm_hook("_parse_modules", PM._parse_modules)(gd, mod_to_techs, sp_modules),
        "chassis": dm_hook("_parse_chassis", _parse_chassis)(gd, eq_to_techs),
        "derived_archetypes": dm_hook("_parse_derived_archetypes", _parse_derived_archetypes)(gd),
        "upgrades": dm_hook("_parse_upgrades", _parse_upgrades)(gd),
        "defines": {
            "add_xp": PM.DEFAULT_MODULE_ADD_XP, "replace_xp": PM.DEFAULT_MODULE_REPLACE_XP,
            "convert_xp": PM.DEFAULT_MODULE_CONVERT_XP, "remove_xp": PM.DEFAULT_MODULE_REMOVE_XP,
        },
    }
    mem_db[norm_gd] = db
    _save_db_cache(cache_path, db)
    return db
