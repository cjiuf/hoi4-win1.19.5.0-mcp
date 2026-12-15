# -*- coding: utf-8 -*-
"""装备底盘角色派生推导（基础底盘回落 / 主武器派生底盘）与属性资源估算。"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from . import parser_chassis as PC
from ._facade import dm_hook

_DERIVED_PLANE_CHASSIS_RE = re.compile(
    r"^((?:cv_)?(?:small|medium|large)_plane)_(?:cas|naval_bomber|scout_plane|tac_bomber|"
    r"strat_bomber|maritime_patrol_plane|heavy_fighter|fighter)_airframe(.*)$"
)
_DERIVED_TANK_CHASSIS_RE = re.compile(
    r"^(light|medium|heavy|super_heavy|modern|amphibious)_tank_"
    r"(?:artillery|destroyer|aa|flame|amphibious)_chassis(.*)$"
)

# HOI4 1.19.5.0 x_plane_airframes.txt / plane_airframes.txt 静态权威兜底表（供离线单测/精简 db 使用）
_FALLBACK_DERIVED_ARCHETYPES: Dict[str, str] = {
    "small_plane_airframe:cas": "small_plane_cas_airframe",
    "small_plane_airframe:naval_bomber": "small_plane_naval_bomber_airframe",
    "small_plane_airframe:suicide": "small_plane_suicide_airframe",
    "cv_small_plane_airframe:cas": "cv_small_plane_cas_airframe",
    "cv_small_plane_airframe:naval_bomber": "cv_small_plane_naval_bomber_airframe",
    "cv_small_plane_airframe:suicide": "cv_small_plane_suicide_airframe",
    "medium_plane_airframe:heavy_fighter": "medium_plane_fighter_airframe",
    "medium_plane_airframe:scout_plane": "medium_plane_scout_plane_airframe",
    "large_plane_airframe:maritime_patrol_plane": "large_plane_maritime_patrol_plane_airframe",
}

_FALLBACK_PLANE_ARCH_DEFAULTS: Dict[str, Tuple[str, str, Tuple[str, ...]]] = {
    # archetype: (base_type, type_override_slot, allowed_types)
    "small_plane_airframe": (
        "fighter",
        "fixed_main_weapon_slot",
        ("fighter", "interceptor", "cas", "naval_bomber", "suicide"),
    ),
    "cv_small_plane_airframe": (
        "fighter",
        "fixed_main_weapon_slot",
        ("fighter", "interceptor", "cas", "naval_bomber", "suicide"),
    ),
    "medium_plane_airframe": (
        "tactical_bomber",
        "fixed_main_weapon_slot",
        ("tactical_bomber", "heavy_fighter", "scout_plane"),
    ),
    "large_plane_airframe": (
        "strategic_bomber",
        "fixed_main_weapon_slot",
        ("strategic_bomber", "maritime_patrol_plane"),
    ),
}

_FALLBACK_CATEGORY_EQ_TYPES: Dict[str, Tuple[str, ...]] = {
    "fighter_weapon": ("fighter", "heavy_fighter"),
    "cas_weapon": ("cas", "tactical_bomber"),
    "tac_weapon": ("cas", "tactical_bomber"),
    "nav_bomber_weapon": ("naval_bomber", "maritime_patrol_plane"),
    "recon_camera": ("scout_plane",),
    "kamikaze_bomber_weapon": ("suicide",),
    "strat_weapon": ("strategic_bomber",),
}

_MISSION_STAT_KEYS = ("weight", "air_ground_attack", "naval_strike_attack", "air_bombing")


def _get_db(db: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """返回传入规则库，缺省时通过门面钩子加载离线规则库。"""
    return db or dm_hook("load_design_db", PC.load_design_db)()


# ---------------------------------------------------------------------------
# 底盘基础键回落与主武器派生类型推导
# ---------------------------------------------------------------------------

def resolve_base_chassis_key(chassis_key: str, db: Optional[Dict[str, Any]] = None) -> str:
    """将引擎运行时派生的角色特化子底盘名映射回静态设计库中的基础底盘键。

    2026-12-06 (#9e 根治): Ju 87 (small_plane_cas_airframe_1)、Do 22
    (small_plane_naval_bomber_airframe_1)、蟋蟀 (medium_tank_artillery_chassis_1)、
    IV号坦克歼击车 (medium_tank_destroyer_chassis_1) 等均为角色特化派生子类型，
    需回落至 small_plane_airframe_1 / medium_tank_chassis_1 读取基础造价与属性。
    """
    ck = str(chassis_key or "").strip()
    if not ck:
        return ck
    db = _get_db(db)
    chassis_map = db.get("chassis") or {}
    if ck in chassis_map:
        return ck
    m_air = _DERIVED_PLANE_CHASSIS_RE.match(ck)
    if m_air:
        cand = "%s_airframe%s" % (m_air.group(1), m_air.group(2))
        if cand in chassis_map:
            return cand
        if cand.startswith("cv_") and cand[3:] in chassis_map:
            return cand[3:]
    m_tank = _DERIVED_TANK_CHASSIS_RE.match(ck)
    if m_tank:
        cand = "%s_tank_chassis%s" % (m_tank.group(1), m_tank.group(2))
        if cand in chassis_map:
            return cand
    return ck


def _extract_arch_override_meta(base_ck: str, ch: Dict[str, Any]) -> Tuple[str, str, str, List[str]]:
    """提取基础底盘的原型名、基础角色类型、主武器覆写槽位与允许角色类型列表。"""
    base_arch = str(ch.get("archetype") or "")
    if not base_arch:
        m_sfx = re.match(r"^(.+?)_(\d+)$", base_ck)
        base_arch = m_sfx.group(1) if m_sfx else base_ck
    fb = _FALLBACK_PLANE_ARCH_DEFAULTS.get(base_arch)
    fb_type, fb_slot, fb_allowed = fb if fb else ("", "", ())
    base_type = str(ch.get("type") or fb_type)
    override_slot = str(ch.get("type_override") or fb_slot)
    allowed_types = list(ch.get("allowed_types") or fb_allowed)
    return base_arch, base_type, override_slot, allowed_types


def _pick_role_type_for_module(
    mdef: Dict[str, Any], base_type: str, allowed_types: List[str]
) -> str:
    """根据主武器模块的装备类型标签及底盘允许角色列表确定生效角色类型。"""
    mod_eq_types = list(mdef.get("add_equipment_type") or ())
    if not mod_eq_types:
        mcat = str(mdef.get("category") or "")
        mod_eq_types = list(_FALLBACK_CATEGORY_EQ_TYPES.get(mcat, ()))
    if not mod_eq_types:
        return base_type
    if not allowed_types:
        return mod_eq_types[0]
    allowed_set = set(allowed_types)
    for t in mod_eq_types:
        if t in allowed_set:
            return t
    return base_type


def resolve_effective_chassis_key(
    chassis_key: str,
    modules: Optional[Dict[str, str]],
    db: Optional[Dict[str, Any]] = None,
) -> Tuple[str, str]:
    """根据底盘 ``type_override`` 槽位主武器推导引擎真实的派生装备类型键。

    2026-12-07 根治 1938.09.07 CTD (hoi4.exe+0x10A1017)：
    在 BBA 飞机设计器中，轻型机身装 ``bomb_locks`` 时引擎要求 ``CEquipmentType``
    必须切换为派生类型 ``small_plane_cas_airframe_<N>``（装 ``torpedo_mounting``
    须切换为 ``small_plane_naval_bomber_airframe_<N>``，中型机身装机炮/机枪须切换为
    ``medium_plane_fighter_airframe_<N>``，装侦察相机须切换为 ``medium_plane_scout_plane_airframe_<N>``，
    大型机身装鱼雷须切换为 ``large_plane_maritime_patrol_plane_airframe_<N>``）。
    若错用基础 ``small_plane_airframe_1``，会导致 ``type_mask`` 为 ``cas`` 而 ``eq_type``
    为 ``fighter``，令 ``0xCAECD0`` 查找 ``CSubUnitDefinition*`` 返回 ``NULL`` 触发必现崩溃。

    返回 ``(effective_chassis_key, role_type)``。
    """
    ck = str(chassis_key or "").strip()
    if not ck:
        return ck, ""
    db = _get_db(db)
    base_ck = dm_hook("resolve_base_chassis_key", resolve_base_chassis_key)(ck, db=db)
    ch = (db.get("chassis") or {}).get(base_ck) or {}
    base_arch, base_type, override_slot, allowed_types = _extract_arch_override_meta(base_ck, ch)

    # 无 type_override（如坦克/舰船底盘）：保持传入底盘键原样
    if not override_slot:
        return ck, base_type

    clean_mods = {sk: mk for sk, mk in (modules or {}).items() if mk and mk != "empty"}
    main_mod_key = clean_mods.get(override_slot)
    if not main_mod_key:
        return base_ck, base_type

    mdef = (db.get("modules") or {}).get(main_mod_key) or {}
    role_type = _pick_role_type_for_module(mdef, base_type, allowed_types)
    if not role_type or role_type == base_type:
        return base_ck, role_type or base_type

    derived_map = dict(_FALLBACK_DERIVED_ARCHETYPES)
    derived_map.update(db.get("derived_archetypes") or {})
    derived_arch = derived_map.get(f"{base_arch}:{role_type}")
    if not derived_arch:
        return base_ck, role_type

    suffix = base_ck[len(base_arch):] if base_ck.startswith(base_arch) else ""
    return f"{derived_arch}{suffix}", role_type


# ---------------------------------------------------------------------------
# 属性与资源消耗估算（estimate_design_stats 拆解）
# ---------------------------------------------------------------------------

def _accumulate_mission_stats(ms_list: List[Dict[str, Any]], mission_totals: Dict[str, float]) -> None:
    """累加飞机任务挂载（炸弹/鱼雷）按最重单任务计入的重量与主任务攻击力。"""
    for stat_k in _MISSION_STAT_KEYS:
        val = max(float((ms.get("add_stats") or {}).get(stat_k, 0.0)) for ms in ms_list)
        mission_totals[stat_k] = mission_totals.get(stat_k, 0.0) + val


def _accumulate_module_stats(
    modules: Dict[str, str],
    mods_db: Dict[str, Dict[str, Any]],
    base: Dict[str, float],
    mult: Dict[str, float],
    avg_sum: Dict[str, float],
    avg_cnt: Dict[str, int],
    res: Dict[str, float],
) -> None:
    """将已装配模块的加值、倍率、均值、资源与任务挂载属性汇总至累加容器。"""
    mission_totals: Dict[str, float] = {}
    for mk in modules.values():
        if not mk or mk == "empty":
            continue
        mdef = mods_db.get(mk)
        if not mdef:
            continue
        for k, v in (mdef.get("add_stats") or {}).items():
            base[k] = base.get(k, 0.0) + float(v)
        for k, v in (mdef.get("multiply_stats") or {}).items():
            mult[k] = mult.get(k, 0.0) + float(v)
        for k, v in (mdef.get("add_average_stats") or {}).items():
            avg_sum[k] = avg_sum.get(k, 0.0) + float(v)
            avg_cnt[k] = avg_cnt.get(k, 0) + 1
        for rk, rv in (mdef.get("build_cost_resources") or {}).items():
            res[rk] = res.get(rk, 0.0) + float(rv)
        ms_list = mdef.get("mission_stats") or ()
        if ms_list:
            _accumulate_mission_stats(ms_list, mission_totals)

    for stat_k, total in mission_totals.items():
        if total > 0:
            base[stat_k] = base.get(stat_k, 0.0) + total


def _accumulate_upgrade_stats(
    upgrades: Optional[Dict[str, int]],
    ups_db: Dict[str, Dict[str, Any]],
    base: Dict[str, float],
    mult: Dict[str, float],
) -> None:
    """将各升级项的线性加值与倍率加成汇总至基础/倍率表。"""
    for uk, lv in (upgrades or {}).items():
        lv_i = int(lv or 0)
        if lv_i <= 0:
            continue
        udef = ups_db.get(uk)
        if not udef:
            continue
        for k, v in (udef.get("add_stats") or {}).items():
            base[k] = base.get(k, 0.0) + float(v) * lv_i
        for k, v in (udef.get("mult_stats") or {}).items():
            mult[k] = mult.get(k, 0.0) + float(v) * lv_i


def _finalize_estimated_stats(
    base: Dict[str, float],
    mult: Dict[str, float],
    avg_sum: Dict[str, float],
    avg_cnt: Dict[str, int],
    res: Dict[str, float],
) -> Tuple[Dict[str, float], Dict[str, float]]:
    """结算平均加成、倍率乘算、舍入精度并清理零消耗资源。"""
    for k, s in avg_sum.items():
        base[k] = base.get(k, 0.0) + s / max(1, avg_cnt[k])

    final: Dict[str, float] = {}
    for k in sorted(set(base) | set(mult)):
        v = base.get(k, 0.0)
        m = mult.get(k, 0.0)
        if k == "reliability":
            final[k] = round(max(0.0, v * (1.0 + m)), 3)
        else:
            final[k] = round(v * (1.0 + m), 2)

    res_clean = {k: round(v, 2) for k, v in sorted(res.items()) if v > 0}
    return final, res_clean


def estimate_design_stats(
    chassis_key: str,
    modules: Dict[str, str],
    upgrades: Optional[Dict[str, int]] = None,
    db: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, float], Dict[str, float]]:
    """根据底盘基础值 + 各模块 add/multiply/average + 升级点数估算核心属性与资源消耗。"""
    db = _get_db(db)
    base_ck = dm_hook("resolve_base_chassis_key", resolve_base_chassis_key)(chassis_key, db=db)
    ch = (db.get("chassis") or {}).get(base_ck) or {}
    mods_db = db.get("modules") or {}
    ups_db = db.get("upgrades") or {}

    base: Dict[str, float] = {k: float(v) for k, v in (ch.get("base_stats") or {}).items()}
    mult: Dict[str, float] = {}
    avg_sum: Dict[str, float] = {}
    avg_cnt: Dict[str, int] = {}
    res: Dict[str, float] = {k: float(v) for k, v in (ch.get("base_resources") or {}).items()}

    _accumulate_module_stats(modules, mods_db, base, mult, avg_sum, avg_cnt, res)
    _accumulate_upgrade_stats(upgrades, ups_db, base, mult)
    return _finalize_estimated_stats(base, mult, avg_sum, avg_cnt, res)
