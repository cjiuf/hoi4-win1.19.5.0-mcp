# -*- coding: utf-8 -*-
"""装备设计解锁判定、槽位可用模块、XP 计费与全面静态合法性校验。"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import estimator as EST
from . import parser_chassis as PC
from . import parser_modules as PM
from ._facade import dm_hook

# 炮塔/上层建筑对主炮槽的 allowed_module_categories 覆写（源：00_tank_modules.txt）
_MED = ("tank_medium_main_armament",)
_MED_HVY = ("tank_medium_main_armament", "tank_heavy_main_armament")
_ALL_MAIN = ("tank_medium_main_armament", "tank_heavy_main_armament", "tank_super_heavy_main_armament")
_TURRET_SLOT_OVERRIDES: Dict[str, Dict[str, Tuple[str, ...]]] = {
    "tank_light_fixed_superstructure_turret": {"main_armament_slot": _MED},
    "tank_medium_one_man_tank_turret": {"main_armament_slot": _MED},
    "tank_medium_two_man_tank_turret": {"main_armament_slot": _MED},
    "tank_medium_three_man_tank_turret": {"main_armament_slot": _MED},
    "tank_medium_fixed_superstructure_turret": {"main_armament_slot": _MED_HVY},
    "tank_heavy_two_man_tank_turret": {"main_armament_slot": _MED_HVY},
    "tank_heavy_three_man_tank_turret": {"main_armament_slot": _MED_HVY},
    "tank_heavy_fixed_superstructure_turret": {"main_armament_slot": _ALL_MAIN},
    "tank_super_heavy_three_man_tank_turret": {"main_armament_slot": _ALL_MAIN},
    "tank_super_heavy_four_man_tank_turret": {"main_armament_slot": _ALL_MAIN},
    "tank_modern_tank_turret": {"main_armament_slot": _MED_HVY},
}
from .estimator import (
    _DERIVED_PLANE_CHASSIS_RE,
    _DERIVED_TANK_CHASSIS_RE,
    _FALLBACK_CATEGORY_EQ_TYPES,
    _FALLBACK_DERIVED_ARCHETYPES,
    _FALLBACK_PLANE_ARCH_DEFAULTS,
    estimate_design_stats,
    resolve_base_chassis_key,
    resolve_effective_chassis_key,
)


def _get_db(db: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """返回传入规则库，缺省时通过门面钩子加载离线规则库。"""
    return db or dm_hook("load_design_db", PC.load_design_db)()


# ---------------------------------------------------------------------------
# 解锁判定、可用模块查询与槽位 XP 计费
# ---------------------------------------------------------------------------

def is_module_unlocked(
    mod_key: str,
    researched_techs: Iterable[str],
    db: Optional[Dict[str, Any]] = None,
    known_active_modules: Optional[Iterable[str]] = None,
) -> Tuple[bool, List[str]]:
    """判断指定模块在当前科技状态下是否已解锁，返回 ``(unlocked, missing_techs)``。"""
    db = _get_db(db)
    mod = (db.get("modules") or {}).get(mod_key)
    if not mod:
        return False, ["<unknown_module>"]
    if mod_key in set(known_active_modules or ()):
        return True, []
    req = list(mod.get("required_techs") or ())
    if mod.get("special_project_only") and not req:
        return False, ["<special_project>"]
    if not req:
        return True, []
    tech_set = set(researched_techs or ())
    if any(t in tech_set for t in req):
        return True, []
    return False, req


def max_allowed_upgrade_level(
    upgrade_key: str,
    researched_techs: Iterable[str],
    db: Optional[Dict[str, Any]] = None,
) -> int:
    """根据国家已研科技返回升级项（如引擎/装甲等级）允许的最大等级。"""
    db = _get_db(db)
    up = (db.get("upgrades") or {}).get(upgrade_key)
    if not up:
        return 0
    tech_set = set(researched_techs or ())
    max_lv = int(up.get("max_level") or 0)
    reqs = up.get("level_requirements") or {}
    # JSON 序列化后 int 键可能变为 str 键，兼容两种
    for threshold, req_tech in sorted((int(k), str(v)) for k, v in reqs.items()):
        if req_tech not in tech_set:
            return max(0, min(max_lv, threshold - 1))
    return max_lv


def unlocked_modules_for_chassis(
    chassis_key: str,
    researched_techs: Iterable[str],
    db: Optional[Dict[str, Any]] = None,
    known_active_modules: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """列出某底盘每个合法槽位当前已解锁的全部模块。"""
    db = _get_db(db)
    ch = (db.get("chassis") or {}).get(chassis_key)
    if not ch:
        return {"ok": False, "error": f"未知的可设计底盘: {chassis_key}"}
    mods_db = db.get("modules") or {}
    unlock_fn = dm_hook("is_module_unlocked", is_module_unlocked)
    slots_out: Dict[str, Any] = {}
    for sk, sdef in (ch.get("module_slots") or {}).items():
        allowed_cats = set(sdef.get("allowed_module_categories") or ())
        avail = []
        for mk, mdef in mods_db.items():
            if mdef.get("category") not in allowed_cats:
                continue
            ok_u, _ = unlock_fn(mk, researched_techs, db=db, known_active_modules=known_active_modules)
            if ok_u:
                add_st = mdef.get("add_stats") or {}
                avail.append({
                    "key": mk,
                    "category": mdef.get("category"),
                    "xp_cost": mdef.get("xp_cost"),
                    "ic": add_st.get("build_cost_ic", 0.0),
                    "add_stats": add_st,
                })
        avail.sort(key=lambda x: (str(x["category"]), str(x["key"])))
        slots_out[sk] = {
            "required": bool(sdef.get("required")),
            "allowed_categories": list(sdef.get("allowed_module_categories") or ()),
            "unlocked_modules": avail,
        }
    return {
        "ok": True,
        "chassis": chassis_key,
        "domain": ch.get("domain"),
        "xp_branch": ch.get("xp_branch"),
        "upgrades": list(ch.get("upgrades") or ()),
        "slots": slots_out,
    }


def _module_slot_xp_cost(
    old_mod: Optional[str],
    new_mod: Optional[str],
    mods_db: Dict[str, Dict[str, Any]],
    defines: Dict[str, float],
) -> float:
    """按 HOI4 1.19.5.0 规则计算单个槽位变动的 XP 成本。"""
    if old_mod == new_mod:
        return 0.0
    if new_mod is None:
        return float(defines.get("remove_xp", PM.DEFAULT_MODULE_REMOVE_XP))
    m_new = mods_db.get(new_mod) or {}
    explicit = m_new.get("xp_cost")
    if explicit is not None:
        return float(explicit)
    if old_mod is None:
        return float(defines.get("add_xp", PM.DEFAULT_MODULE_ADD_XP))
    m_old = mods_db.get(old_mod) or {}
    # 同分类、继承父子关系、或声明 can_convert_from 视为低费转换
    old_cat = m_old.get("category")
    same_cat = bool(old_cat and old_cat == m_new.get("category"))
    parent_rel = (m_new.get("parent") == old_mod) or (m_old.get("parent") == new_mod)
    conv_match = any(
        cf.get("module") == old_mod or (cf.get("module_category") and cf.get("module_category") == old_cat)
        for cf in (m_new.get("can_convert_from") or ())
    )
    if same_cat or parent_rel or conv_match:
        return float(defines.get("convert_xp", PM.DEFAULT_MODULE_CONVERT_XP))
    return float(defines.get("replace_xp", PM.DEFAULT_MODULE_REPLACE_XP))


# ---------------------------------------------------------------------------
# 设计静态合法性全面校验（validate_design 拆解）
# ---------------------------------------------------------------------------

def _check_slots_and_unlocks(
    chassis_key: str,
    clean_mods: Dict[str, str],
    slots_def: Dict[str, Dict[str, Any]],
    mods_db: Dict[str, Dict[str, Any]],
    db: Dict[str, Any],
    researched_techs: Optional[Iterable[str]],
    known_active_modules: Optional[Iterable[str]],
    check_techs: bool,
    errors: List[str],
) -> Tuple[Dict[str, int], Dict[str, int]]:
    """检查槽位存在性、模块存在性、分类匹配与科技解锁，并统计模块/分类计数。"""
    mod_counts: Dict[str, int] = {}
    cat_counts: Dict[str, int] = {}
    unlock_fn = dm_hook("is_module_unlocked", is_module_unlocked)

    # 汇总已装模块对其他槽位的 allowed_module_categories 覆写（如三人中型炮塔解锁中型主炮）
    slot_overrides: Dict[str, set] = {}
    for _mk in clean_mods.values():
        _md = mods_db.get(_mk) or {}
        _ov_map = _md.get("allowed_module_categories_override") or _TURRET_SLOT_OVERRIDES.get(_mk)
        if isinstance(_ov_map, dict):
            for _osk, _ocats in _ov_map.items():
                slot_overrides.setdefault(_osk, set()).update(_ocats)

    for sk, mk in clean_mods.items():
        if sk not in slots_def:
            errors.append(f"非法槽位 {sk!r}（底盘 {chassis_key} 不存在该槽位）")
            continue
        mdef = mods_db.get(mk)
        if not mdef:
            errors.append(f"未知模块 {mk!r}（槽位 {sk}）")
            continue
        allowed = set(slots_def[sk].get("allowed_module_categories") or ()) | slot_overrides.get(sk, set())
        mcat = mdef.get("category")
        if mcat not in allowed:
            errors.append(f"槽位 {sk} 不允许安装模块 {mk}（模块分类 {mcat} 不在允许列表 {sorted(allowed)} 中）")
        if check_techs and researched_techs is not None:
            ok_u, missing = unlock_fn(mk, researched_techs, db=db, known_active_modules=known_active_modules)
            if not ok_u:
                errors.append(f"模块 {mk} 尚未解锁（需先研发科技之一: {missing}）")
        mod_counts[mk] = mod_counts.get(mk, 0) + 1
        if mcat:
            cat_counts[mcat] = cat_counts.get(mcat, 0) + 1
    return mod_counts, cat_counts


def _check_required_and_limits(
    slots_def: Dict[str, Dict[str, Any]],
    ch: Dict[str, Any],
    clean_mods: Dict[str, str],
    mod_counts: Dict[str, int],
    cat_counts: Dict[str, int],
    errors: List[str],
) -> None:
    """检查必选槽位完整性与 ``module_count_limits`` 数量上限约束。"""
    for sk, sdef in slots_def.items():
        if sdef.get("required") and sk not in clean_mods:
            errors.append(f"缺少必选槽位 {sk}（允许分类: {sdef.get('allowed_module_categories')}）")

    for lim in ch.get("module_count_limits") or ():
        max_c = int(lim.get("max_count", 99))
        if "module" in lim:
            mk = lim["module"]
            if mod_counts.get(mk, 0) > max_c:
                errors.append(f"模块 {mk} 数量超限（当前 {mod_counts[mk]} > 上限 {max_c}）")
        elif "category" in lim:
            ck = lim["category"]
            if cat_counts.get(ck, 0) > max_c:
                errors.append(f"模块分类 {ck} 数量超限（当前 {cat_counts[ck]} > 上限 {max_c}）")


def _check_design_upgrades(
    chassis_key: str,
    ch: Dict[str, Any],
    clean_ups: Dict[str, int],
    ups_db: Dict[str, Dict[str, Any]],
    db: Dict[str, Any],
    researched_techs: Optional[Iterable[str]],
    check_techs: bool,
    errors: List[str],
) -> None:
    """校验底盘升级项合法性、非负等级以及科技门槛上限。"""
    valid_ups = set(ch.get("upgrades") or ())
    max_lv_fn = dm_hook("max_allowed_upgrade_level", max_allowed_upgrade_level)
    for uk, lv in clean_ups.items():
        if valid_ups and uk not in valid_ups:
            errors.append(f"底盘 {chassis_key} 不支持升级项 {uk}")
            continue
        if lv < 0:
            errors.append(f"升级项 {uk} 等级不能为负: {lv}")
            continue
        udef = ups_db.get(uk)
        if not udef:
            continue
        cap = int(udef.get("max_level") or 20)
        if check_techs and researched_techs is not None:
            cap = max_lv_fn(uk, researched_techs, db=db)
        if lv > cap:
            errors.append(f"升级项 {uk} 等级 {lv} 超过当前科技允许上限 {cap}")


def _check_stat_warnings(
    ch: Dict[str, Any], stats: Dict[str, float], errors: List[str], warnings: List[str]
) -> None:
    """执行飞机推重比硬检以及满载/低可靠性告警。"""
    if ch.get("domain") == "air":
        thrust = float(stats.get("thrust", 0.0))
        weight = float(stats.get("weight", 0.0))
        if thrust < weight:
            errors.append(f"飞机推重比不足：总重量 {weight:.1f} > 发动机推力 {thrust:.1f}")
        elif thrust > 0 and weight / thrust > 0.95:
            warnings.append(f"飞机接近满载（weight={weight:.1f} / thrust={thrust:.1f}）")
    if stats.get("reliability", 1.0) < 0.5:
        warnings.append(f"可靠性偏低（{stats.get('reliability', 0.0):.2f} < 0.50）")


def _calc_design_xp_cost(
    ch: Dict[str, Any],
    clean_mods: Dict[str, str],
    clean_ups: Dict[str, int],
    parent_modules: Optional[Dict[str, str]],
    parent_upgrades: Optional[Dict[str, int]],
    mods_db: Dict[str, Dict[str, Any]],
    ups_db: Dict[str, Dict[str, Any]],
    defines: Dict[str, float],
) -> float:
    """计算相对父变体（或默认模块）的模块变动与升级新增总 XP 费用。"""
    raw_base = parent_modules if parent_modules is not None else (ch.get("default_modules") or {})
    base_mods = {sk: mk for sk, mk in dict(raw_base).items() if mk and mk != "empty"}
    base_ups = dict(parent_upgrades or {})
    slot_cost_fn = dm_hook("_module_slot_xp_cost", _module_slot_xp_cost)

    xp_cost = 0.0
    for sk in set(base_mods) | set(clean_mods):
        xp_cost += slot_cost_fn(base_mods.get(sk), clean_mods.get(sk), mods_db, defines)
    for uk in set(base_ups) | set(clean_ups):
        old_lv = int(base_ups.get(uk, 0) or 0)
        new_lv = int(clean_ups.get(uk, 0) or 0)
        if new_lv > old_lv:
            cbl = float((ups_db.get(uk) or {}).get("cost_by_level", 1.0))
            xp_cost += (new_lv - old_lv) * cbl
    return xp_cost


def validate_design(
    chassis_key: str,
    modules: Dict[str, str],
    upgrades: Optional[Dict[str, int]] = None,
    researched_techs: Optional[Iterable[str]] = None,
    parent_modules: Optional[Dict[str, str]] = None,
    parent_upgrades: Optional[Dict[str, int]] = None,
    db: Optional[Dict[str, Any]] = None,
    known_active_modules: Optional[Iterable[str]] = None,
    check_techs: bool = True,
) -> Dict[str, Any]:
    """全面静态校验装备设计合法性，返回 ``{ok, errors, warnings, xp_cost, xp_branch, preview_stats, resources}``。"""
    db = _get_db(db)
    base_ck = dm_hook("resolve_base_chassis_key", EST.resolve_base_chassis_key)(chassis_key, db=db)
    ch = (db.get("chassis") or {}).get(base_ck)
    if not ch:
        return {"ok": False, "errors": [f"未知的可设计底盘: {chassis_key}"], "warnings": []}

    mods_db = db.get("modules") or {}
    ups_db = db.get("upgrades") or {}
    defines = db.get("defines") or {}
    slots_def = ch.get("module_slots") or {}
    clean_mods = {sk: mk for sk, mk in (modules or {}).items() if mk and mk != "empty"}
    clean_ups = {uk: int(lv) for uk, lv in (upgrades or {}).items() if lv is not None}

    errors: List[str] = []
    warnings: List[str] = []

    mod_counts, cat_counts = _check_slots_and_unlocks(
        chassis_key, clean_mods, slots_def, mods_db, db,
        researched_techs, known_active_modules, check_techs, errors,
    )
    _check_required_and_limits(slots_def, ch, clean_mods, mod_counts, cat_counts, errors)
    _check_design_upgrades(chassis_key, ch, clean_ups, ups_db, db, researched_techs, check_techs, errors)

    stats, resources = dm_hook("estimate_design_stats", EST.estimate_design_stats)(
        chassis_key, clean_mods, clean_ups, db=db
    )
    _check_stat_warnings(ch, stats, errors, warnings)
    xp_cost = _calc_design_xp_cost(
        ch, clean_mods, clean_ups, parent_modules, parent_upgrades, mods_db, ups_db, defines
    )
    effective_ck, role_type = dm_hook("resolve_effective_chassis_key", EST.resolve_effective_chassis_key)(
        chassis_key, clean_mods, db=db
    )

    return {
        "ok": len(errors) == 0,
        "chassis": effective_ck,
        "requested_chassis": chassis_key,
        "effective_chassis": effective_ck,
        "role_type": role_type,
        "domain": ch.get("domain"),
        "xp_branch": ch.get("xp_branch"),
        "xp_cost": round(xp_cost, 2),
        "modules": clean_mods,
        "upgrades": clean_ups,
        "preview_stats": stats,
        "resources": resources,
        "errors": errors,
        "warnings": warnings,
    }


__all__ = [
    "is_module_unlocked", "max_allowed_upgrade_level", "unlocked_modules_for_chassis",
    "resolve_base_chassis_key", "resolve_effective_chassis_key", "estimate_design_stats",
    "validate_design",
]

# 私有重导出（不列入 __all__；保留 `from x import _name` 兼容，同时让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _DERIVED_PLANE_CHASSIS_RE, _DERIVED_TANK_CHASSIS_RE, _FALLBACK_CATEGORY_EQ_TYPES,
    _FALLBACK_DERIVED_ARCHETYPES, _FALLBACK_PLANE_ARCH_DEFAULTS,
)
