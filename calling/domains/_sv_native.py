# -*- coding: utf-8 -*-
"""国家作用域原生动态变量读取器（数据表 + 函数分派表实现）。"""
from __future__ import annotations

import struct

import offsets as O

from ._shared import (
    BG_LEVEL,
    BG_TYPE_ID,
    CO_ARMIES,
    CO_COMMAND_POWER,
    CO_OWNED_STATES,
    CO_STATES,
    ST_BUILDINGS,
    _arr,
)

# 直接从 Country.summary() 字典读取的原生变量映射表
_DIRECT_SUMMARY_KEYS = {
    "manpower": "manpower",
    "fuel": "fuel",
    "max_available_manpower": "manpower",
    "political_power": "political_power",
    "stability": "stability",
    "war_support": "war_support",
    "num_of_civilian_factories": "civilian_factories",
    "num_of_military_factories": "military_factories",
    "num_of_naval_factories": "naval_dockyards",
    "num_of_nukes": "nukes",
}

# 从 Country.summary() 读取并按千为单位（保留 3 位小数）缩放的变量映射表
_SCALED_K_SUMMARY_KEYS = {
    "manpower_k": "manpower",
    "fuel_k": "fuel",
}

# 从 Country.experience 读取的三军经验映射表
_EXPERIENCE_KEYS = {
    "army_experience": "army",
    "navy_experience": "navy",
    "air_experience": "air",
}

# 依赖 CCountry 控制/拥有双州列表的州计数变量集合
_STATE_COUNT_KEYS = frozenset({
    "num_owned_states",
    "num_controlled_states",
    "num_core_states",
    "num_occupied_states",
})

# 核心州工厂变量前缀到建筑类型名的映射表
_CORE_FACTORY_BUILDINGS = {
    "num_of_civilian_factories_in_cores": "industrial_complex",
    "num_of_military_factories_in_cores": "arms_factory",
    "num_of_naval_factories_in_cores": "dockyard",
}


def _read_num_divisions(g, c, _s, arr_fn):
    """读取国家在编师数量（对应 CCountry 的 CArmy 数组长度）。"""
    return len(arr_fn(g.p, c.ptr, CO_ARMIES))


def _read_command_power(g, c, _s, _arr_fn):
    """读取国家当前指挥点数（fixed 1e5）。"""
    try:
        return round(g.p.i64(c.ptr + CO_COMMAND_POWER) / O.FIXED, 5)
    except Exception:
        return None


def _read_total_factories(_g, _c, s, _arr_fn):
    """读取国家民工、军工与船坞之和。"""
    civ = s.get("civilian_factories")
    mil = s.get("military_factories")
    dock = s.get("naval_dockyards")
    if civ is None or mil is None or dock is None:
        return None
    return civ + mil + dock


def _read_num_armies(g, c, _s, _arr_fn):
    """读取玩家可见的集团军数量（COrdersGroup 计数，与 hoi4_armies 对齐）。"""
    try:
        return g.order_groups(c.tag)["count"]
    except Exception:
        return None


def _read_num_researched_techs(g, c, _s, _arr_fn):
    """读取已研发科技数量。"""
    try:
        return len(g.researched(c.tag) or [])
    except Exception:
        return None


def _read_research_slots_count(g, c, _s, _arr_fn):
    """读取国家科研槽位总数。"""
    try:
        return len(g.research_slots(c.tag) or [])
    except Exception:
        return None


def _read_max_manpower(_g, c, _s, _arr_fn):
    """读取未扣除三军占用前的总人力池（manpower_total）。"""
    try:
        return c.manpower_total
    except Exception:
        return None


def _read_available_civ_factories(g, c, s, _arr_fn):
    """读取空闲民用工厂数（民工总数减去建造队列已占用数量）。"""
    try:
        used = sum(
            int(q.get("factories") or 0)
            for q in g.construction_queue(c.tag)
        )
        return max(0, (s.get("civilian_factories") or 0) - used)
    except Exception:
        return None


def _read_available_prod_factories(g, c, s, cls_name, summary_key):
    """读取空闲军工或船坞数量（总数减去对应产线类型已占用数量）。"""
    total = s.get(summary_key)
    try:
        used = sum(
            int(line.get("factories") or 0)
            for line in g.production_lines(c.tag)
            if line.get("class") == cls_name
        )
        return max(0, (total or 0) - used)
    except Exception:
        return None


def _read_available_mil_factories(g, c, s, _arr_fn):
    """读取空闲军用工厂数。"""
    return _read_available_prod_factories(
        g, c, s, "CMilitaryProductionLine", "military_factories",
    )


def _read_available_nav_factories(g, c, s, _arr_fn):
    """读取空闲海军船坞数。"""
    return _read_available_prod_factories(
        g, c, s, "CNavalProductionLine", "naval_dockyards",
    )


def _read_num_deployed_planes(g, c, _s, _arr_fn):
    """统计已部署空军联队的战机总数。"""
    try:
        aw = g.air_wings(c.tag)
        wings = aw.get("wings") if isinstance(aw, dict) else aw
        return sum(int(w.get("planes") or 0) for w in (wings or []))
    except Exception:
        return None


def _read_num_ships(g, c, _s, _arr_fn):
    """统计海军舰队与特遣编队中的舰船总数。"""
    try:
        import navalops_win as NW
        fleets = NW.naval_fleets(g, c.tag)
        return sum(
            int(tf.get("ships") or 0)
            for fleet in fleets
            for tf in (fleet.get("task_forces") or [])
        )
    except Exception:
        return None


def _read_num_battalions(g, c, _s, _arr_fn):
    """统计在编师的全部主力营与支援连总数（与引擎 get_var 一致）。"""
    try:
        comp = {t["name"]: t for t in g.template_composition(c.tag)}
        total = 0
        for div in (g.divisions(c.tag) or {}).get("divisions") or []:
            tmpl = comp.get(div.get("template"))
            if not tmpl:
                continue
            total += sum((tmpl.get("line") or {}).values())
            total += sum((tmpl.get("support") or {}).values())
        return total
    except Exception:
        return None


def _read_max_fuel_k(_g, c, _s, _arr_fn):
    """读取最大燃油容量（按千缩放，保留 3 位小数）。"""
    try:
        return round(c.fuel_capacity / 1000.0, 3)
    except Exception:
        return None


def _read_fuel_ratio(_g, c, _s, _arr_fn):
    """读取当前燃油占燃油容量的比值（保留 5 位小数）。"""
    try:
        cap = c.fuel_capacity
        return round(c.fuel / cap, 5) if cap else None
    except Exception:
        return None


def _read_highest_party_popularity(g, c, _s, arr_fn):
    """读取国内支持率最高政党的支持度（0.0..1.0，保留 5 位小数）。"""
    try:
        arr = arr_fn(g.p, c.politics, 0x20)
        vals = [g.p.i64(v + 0x88) / (O.FIXED * 100) for v in arr if v]
        return round(max(vals), 5) if vals else None
    except Exception:
        return None


def _read_num_faction_members(g, c, _s, _arr_fn):
    """读取所属阵营的成员国数量。"""
    try:
        return len((g.faction_members(c.tag) or {}).get("members") or [])
    except Exception:
        return None


def _focus_pp_cost(g, tag):
    """正在执行国策时每日消耗 1.0 政治点数；读取失败时视为无消耗。"""
    try:
        return 1.0 if (g.current_focus(tag) or {}).get("key") else 0.0
    except Exception:
        return 0.0


def _read_political_power_daily(g, c, _s, _arr_fn):
    """读取每日政治点数净收入（基础 2.0 乘修正项后扣除进行中国策消耗）。"""
    try:
        base_gain = 2.0 * (1.0 + c._win_modifier_value("political_power_factor"))
        return round(base_gain - _focus_pp_cost(g, c.tag), 5)
    except Exception:
        return None


def _read_command_power_daily(_g, c, _s, _arr_fn):
    """读取每日指挥点数收入（基础 0.4 乘修正项）。"""
    try:
        return round(
            0.4 * (1.0 + c._win_modifier_value("command_power_gain_mult")),
            5,
        )
    except Exception:
        return None


def _read_num_subjects(g, c, _s, arr_fn):
    """统计宗主国为本国的附属国数量（按 CDiplomacyStatus+0x20 关系表筛选）。"""
    try:
        dip = g.p.u64(c.ptr + O.CO_DIPLOMACY_STATUS)
        arr = arr_fn(g.p, dip, 0x20) if dip else []
        me = g.p.i32(c.ptr + 8)
        return sum(
            1 for entry in arr
            if g.p.i32(entry + 0x10) == me
            and "Subject" in (g.oi.class_of(entry) or "")
        )
    except Exception:
        return None


def _read_state_count(g, c, key, arr_fn):
    """分别计算拥有州、控制州、核心州与占领州数量（+0x460 控制 / +0x478 拥有）。"""
    try:
        controlled = arr_fn(g.p, c.ptr, CO_STATES)
        owned = arr_fn(g.p, c.ptr, CO_OWNED_STATES)
        noncore = sum(1 for st in owned if g.p.i32(st + 0x2F0) == 1)
    except Exception:
        return None
    if key == "num_controlled_states":
        return len(controlled)
    if key == "num_owned_states":
        return len(owned)
    if key == "num_core_states":
        return len(owned) - noncore
    mine = set(owned)
    return sum(1 for st in controlled if st not in mine)


def _read_num_equipment(g, c, key):
    """读取参数化库存装备数 `num_equipment@<装备类型>`；缺参时与引擎一致返回 0.0。"""
    _base, _, arg = key.partition("@")
    if not arg:
        return 0.0
    import eqprobe
    try:
        tot = eqprobe.stock_by_type(g, c.tag)
        val, _info = eqprobe.resolve(g, tot, arg)
    except Exception:
        return None
    return val


def _sum_state_building_level(g, st, bname, arr_fn):
    """统计单个州内指定建筑类型的总等级。"""
    level_sum = 0
    for bld in arr_fn(g.p, st, ST_BUILDINGS):
        if g._bld_by_id.get(g.p.i32(bld + BG_TYPE_ID)) == bname:
            level_sum += struct.unpack("<h", g.p.read(bld + BG_LEVEL, 2))[0]
    return level_sum


def _sum_core_state_buildings(g, owned, ctl, bname, arr_fn):
    """统计受目标控制且属于本国核心州的指定建筑总等级。"""
    total = 0
    for st in owned:
        if st not in ctl or g.p.i32(st + 0x2F0) == 1:
            continue
        total += _sum_state_building_level(g, st, bname, arr_fn)
    return total


def _read_factories_in_cores(g, c, key, arr_fn):
    """读取参数化核心州工厂数 `num_of_<type>_factories_in_cores@<Tag|ROOT>`。"""
    base, _, arg = key.partition("@")
    bname = _CORE_FACTORY_BUILDINGS.get(base)
    if not arg or bname is None:
        return 0.0
    try:
        g._load_buildings()
        ctl_tag = c.tag if arg.lower() in ("root", "this") else arg.upper()
        ctl = set(arr_fn(g.p, g._c(ctl_tag).ptr, CO_STATES))
        owned = arr_fn(g.p, c.ptr, CO_OWNED_STATES)
        return _sum_core_state_buildings(g, owned, ctl, bname, arr_fn)
    except Exception:
        return None


def _read_num_equipment_in_armies(g, c, key):
    """读取参数化部队现役装备数 `num_equipment_in_armies[_k]@<装备类型>`。"""
    base, _, arg = key.partition("@")
    if not arg:
        return 0.0
    import eqprobe
    try:
        tot = eqprobe.army_equipment(g, c.tag)
        val, _info = eqprobe.resolve(g, tot, arg)
    except Exception:
        return None
    if base.endswith("_k"):
        return round(val / 1000.0, 5)
    return val


# 精确变量名到原生读取函数的分派表
_EXACT_HANDLERS = {
    "num_divisions": _read_num_divisions,
    "divisions": _read_num_divisions,
    "command_power": _read_command_power,
    "num_of_factories": _read_total_factories,
    "num_of_owned_factories": _read_total_factories,
    "num_of_controlled_factories": _read_total_factories,
    "num_armies": _read_num_armies,
    "num_researched_technologies": _read_num_researched_techs,
    "amount_research_slots": _read_research_slots_count,
    "original_research_slots": _read_research_slots_count,
    "max_manpower": _read_max_manpower,
    "num_of_available_civilian_factories": _read_available_civ_factories,
    "num_of_civilian_factories_available_for_projects": _read_available_civ_factories,
    "num_of_available_military_factories": _read_available_mil_factories,
    "num_of_available_naval_factories": _read_available_nav_factories,
    "num_deployed_planes": _read_num_deployed_planes,
    "num_ships": _read_num_ships,
    "num_battalions": _read_num_battalions,
    "max_fuel_k": _read_max_fuel_k,
    "fuel_ratio": _read_fuel_ratio,
    "highest_party_popularity": _read_highest_party_popularity,
    "num_faction_members": _read_num_faction_members,
    "political_power_daily": _read_political_power_daily,
    "command_power_daily": _read_command_power_daily,
    "num_subjects": _read_num_subjects,
}


def _read_param_var(g, c, key, arr_fn):
    """处理带 @<参数> 或前缀规则匹配的原生动态变量。"""
    if key == "num_equipment" or key.startswith("num_equipment@"):
        return _read_num_equipment(g, c, key)
    if key.startswith("num_of_") and key.split("@", 1)[0].endswith("_factories_in_cores"):
        return _read_factories_in_cores(g, c, key, arr_fn)
    if key.startswith("num_equipment_in_armies"):
        return _read_num_equipment_in_armies(g, c, key)
    return None


def read_native_var(g, name, c, arr_fn=_arr):
    """按注册表小写变量名分派原生国家变量读取器；无映射时返回 None。"""
    key = (name or "").strip().lower()
    s = c.summary() or {}
    exp = c.experience or {}
    if key in _DIRECT_SUMMARY_KEYS:
        return s.get(_DIRECT_SUMMARY_KEYS[key])
    if key in _SCALED_K_SUMMARY_KEYS:
        val = s.get(_SCALED_K_SUMMARY_KEYS[key])
        return None if val is None else round(val / 1000.0, 3)
    if key in _EXPERIENCE_KEYS:
        return exp.get(_EXPERIENCE_KEYS[key])
    if key in _STATE_COUNT_KEYS:
        return _read_state_count(g, c, key, arr_fn)
    handler = _EXACT_HANDLERS.get(key)
    if handler is not None:
        return handler(g, c, s, arr_fn)
    return _read_param_var(g, c, key, arr_fn)
