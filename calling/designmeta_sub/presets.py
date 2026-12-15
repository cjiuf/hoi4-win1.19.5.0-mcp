# -*- coding: utf-8 -*-
"""内置老手装备蓝图预设库（从 presets.json 加载）与科技自适应降级裁剪引擎。"""
from __future__ import annotations

import json
import os
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from . import estimator as EST
from . import parser_chassis as PC
from . import validator as VAL
from ._facade import dm_hook

_PRESETS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "presets.json")


def _load_presets() -> Dict[str, Dict[str, Any]]:
    """从同目录 ``presets.json`` 加载静态老手装备蓝图预设表。"""
    with open(_PRESETS_PATH, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    return dict(data)


PRESETS: Dict[str, Dict[str, Any]] = _load_presets()


def list_presets() -> List[Dict[str, Any]]:
    """按预设名排序返回内置老手装备蓝图预设摘要列表。"""
    presets_map = dm_hook("PRESETS", PRESETS)
    return [
        {
            "preset": k,
            "title": v["title"],
            "domain": v["domain"],
            "default_name": v["default_name"],
            "chassis_candidates": list(v["chassis_candidates"]),
        }
        for k, v in sorted(presets_map.items())
    ]


# ---------------------------------------------------------------------------
# resolve_preset 拆解子阶段辅助函数
# ---------------------------------------------------------------------------

def _choose_preset_chassis(
    spec: Dict[str, Any],
    chassis_db: Dict[str, Dict[str, Any]],
    tech_set: Set[str],
    avail_set: Optional[Set[str]],
    adaptations: List[str],
) -> Optional[str]:
    """按预设候选顺序选择首个已解锁底盘，若降级则记录适配说明。"""
    candidates = spec["chassis_candidates"]
    for idx, ck in enumerate(candidates):
        cdef = chassis_db.get(ck)
        if not cdef:
            continue
        if avail_set is not None:
            unlocked = ck in avail_set
        else:
            req = cdef.get("required_techs") or ()
            unlocked = (not req) or any(t in tech_set for t in req)
        if unlocked:
            if idx > 0:
                adaptations.append(f"底盘从首选 {candidates[0]} 降级为已解锁 {ck}")
            return ck
    return None


def _build_limit_maps(cdef: Dict[str, Any]) -> Tuple[Dict[str, int], Dict[str, int]]:
    """整理底盘的按模块与按分类数量上限表。"""
    mod_limit_map: Dict[str, int] = {}
    cat_limit_map: Dict[str, int] = {}
    for lim in cdef.get("module_count_limits") or ():
        if "module" in lim:
            mk = lim["module"]
            mod_limit_map[mk] = min(mod_limit_map.get(mk, 99), int(lim["max_count"]))
        elif "category" in lim:
            ck = lim["category"]
            cat_limit_map[ck] = min(cat_limit_map.get(ck, 99), int(lim["max_count"]))
    return mod_limit_map, cat_limit_map


def _is_module_pickable(
    sk: str,
    mk: str,
    slots_def: Dict[str, Dict[str, Any]],
    mods_db: Dict[str, Dict[str, Any]],
    used_mod_counts: Dict[str, int],
    used_cat_counts: Dict[str, int],
    mod_limit_map: Dict[str, int],
    cat_limit_map: Dict[str, int],
    tech_set: Set[str],
    db: Dict[str, Any],
    known_active_modules: Optional[Iterable[str]],
) -> bool:
    """判断指定模块在当前槽位分类、数量上限及科技解锁约束下是否可选。"""
    mdef = mods_db.get(mk)
    if not mdef:
        return False
    mcat = mdef.get("category")
    if mcat not in set(slots_def[sk].get("allowed_module_categories") or ()):
        return False
    if used_mod_counts.get(mk, 0) >= mod_limit_map.get(mk, 99):
        return False
    if mcat and used_cat_counts.get(mcat, 0) >= cat_limit_map.get(mcat, 99):
        return False
    unlock_fn = dm_hook("is_module_unlocked", VAL.is_module_unlocked)
    ok_u, _ = unlock_fn(mk, tech_set, db=db, known_active_modules=known_active_modules)
    return ok_u


def _record_picked_module(
    sk: str,
    mk: str,
    chosen_mods: Dict[str, str],
    used_mod_counts: Dict[str, int],
    used_cat_counts: Dict[str, int],
    mods_db: Dict[str, Dict[str, Any]],
) -> None:
    """记录单个槽位选中的模块并同步更新模块与分类使用计数。"""
    chosen_mods[sk] = mk
    used_mod_counts[mk] = used_mod_counts.get(mk, 0) + 1
    mc = (mods_db.get(mk) or {}).get("category")
    if mc:
        used_cat_counts[mc] = used_cat_counts.get(mc, 0) + 1


def _pick_slot_module(
    sk: str,
    cands: List[Optional[str]],
    allowed_cats: Set[str],
    mods_db: Dict[str, Dict[str, Any]],
    can_pick: Callable[[str, str], bool],
) -> Tuple[Optional[str], Optional[str]]:
    """扫描单槽位候选链，返回 ``(picked_module, first_valid_for_slot)``。"""
    picked = None
    first_valid_for_slot = None
    for cand in cands:
        if cand is None:
            break
        mdef = mods_db.get(cand)
        if mdef and mdef.get("category") in allowed_cats and first_valid_for_slot is None:
            first_valid_for_slot = cand
        if can_pick(sk, cand):
            picked = cand
            break
    return picked, first_valid_for_slot


def _pick_required_fallback(
    sk: str, mods_db: Dict[str, Dict[str, Any]], can_pick: Callable[[str, str], bool]
) -> Optional[str]:
    """兜底扫描全部已解锁合法模块，防止预设列表漏掉某开局基础模块。"""
    for mk in sorted(mods_db):
        if can_pick(sk, mk):
            return mk
    return None


def _fill_missing_required_slots(
    cdef: Dict[str, Any],
    slots_def: Dict[str, Dict[str, Any]],
    chosen_mods: Dict[str, str],
    can_pick: Callable[[str, str], bool],
    adaptations: List[str],
) -> None:
    """确保所有必选槽位均被覆盖（即便预设未显式列出该槽位）。"""
    defaults = cdef.get("default_modules") or {}
    for sk, sdef in slots_def.items():
        if sdef.get("required") and sk not in chosen_mods:
            dmod = defaults.get(sk)
            if dmod and can_pick(sk, dmod):
                chosen_mods[sk] = dmod
                adaptations.append(f"必选槽位 {sk}: 补齐默认模块 {dmod}")


def _select_preset_modules(
    spec: Dict[str, Any],
    cdef: Dict[str, Any],
    mods_db: Dict[str, Dict[str, Any]],
    tech_set: Set[str],
    db: Dict[str, Any],
    known_active_modules: Optional[Iterable[str]],
    adaptations: List[str],
) -> Tuple[Dict[str, str], Callable[[str, str], bool]]:
    """按槽位候选链自适应降级选择模块，并返回选定模块表与复用型可选判定闭包。"""
    slots_def = cdef.get("module_slots") or {}
    chosen_mods: Dict[str, str] = {}
    used_mod_counts: Dict[str, int] = {}
    used_cat_counts: Dict[str, int] = {}
    mod_limit_map, cat_limit_map = _build_limit_maps(cdef)

    def _can_pick(sk: str, mk: str) -> bool:
        return _is_module_pickable(
            sk, mk, slots_def, mods_db, used_mod_counts, used_cat_counts,
            mod_limit_map, cat_limit_map, tech_set, db, known_active_modules,
        )

    for sk, cands in (spec.get("slot_candidates") or {}).items():
        if sk not in slots_def:
            continue
        allowed_cats = set(slots_def[sk].get("allowed_module_categories") or ())
        picked, first_valid = _pick_slot_module(sk, cands, allowed_cats, mods_db, _can_pick)
        if picked is not None:
            _record_picked_module(sk, picked, chosen_mods, used_mod_counts, used_cat_counts, mods_db)
            if first_valid and picked != first_valid:
                adaptations.append(f"槽位 {sk}: {first_valid} 未解锁或已达上限 -> 降级为 {picked}")
        elif slots_def[sk].get("required"):
            fb_mod = _pick_required_fallback(sk, mods_db, _can_pick)
            if fb_mod:
                _record_picked_module(sk, fb_mod, chosen_mods, used_mod_counts, used_cat_counts, mods_db)
                adaptations.append(f"必选槽位 {sk}: 兜底选用已解锁模块 {fb_mod}")
        elif first_valid:
            adaptations.append(f"可选槽位 {sk}: 候选均未解锁或已达上限，已跳过")

    _fill_missing_required_slots(cdef, slots_def, chosen_mods, _can_pick, adaptations)
    return chosen_mods, _can_pick


def _try_lighten_air_slot(
    sk: str,
    chosen_mods: Dict[str, str],
    spec: Dict[str, Any],
    mods_db: Dict[str, Dict[str, Any]],
    can_pick: Callable[[str, str], bool],
    adaptations: List[str],
) -> bool:
    """尝试将飞机单个非必选槽位替换为同槽更轻的合法模块，成功返回 True。"""
    cur_m = chosen_mods[sk]
    cur_w = float(((mods_db.get(cur_m) or {}).get("add_stats") or {}).get("weight", 0.0))
    for cand in (spec.get("slot_candidates") or {}).get(sk, ()):
        if not cand or cand == cur_m:
            continue
        cw = float(((mods_db.get(cand) or {}).get("add_stats") or {}).get("weight", 0.0))
        if cw < cur_w and can_pick(sk, cand):
            chosen_mods[sk] = cand
            adaptations.append(f"飞机推重比不足: 槽位 {sk} 从 {cur_m} 减重为 {cand}")
            return True
    return False


def _trim_air_preset_weight(
    chosen_chassis: str,
    chosen_mods: Dict[str, str],
    cdef: Dict[str, Any],
    spec: Dict[str, Any],
    mods_db: Dict[str, Dict[str, Any]],
    db: Dict[str, Any],
    can_pick: Callable[[str, str], bool],
    adaptations: List[str],
) -> None:
    """当飞机设计总重量大于发动机推力时，按 ``trim_order`` 逐槽减重或卸除非必选模块。"""
    if cdef.get("domain") != "air":
        return
    est_fn = dm_hook("estimate_design_stats", EST.estimate_design_stats)
    stats_tmp, _ = est_fn(chosen_chassis, chosen_mods, {}, db=db)
    if stats_tmp.get("thrust", 0.0) >= stats_tmp.get("weight", 0.0):
        return

    slots_def = cdef.get("module_slots") or {}
    explicit_trim = list(spec.get("trim_order") or ())
    trim_seq = explicit_trim + [
        sk for sk, sd in slots_def.items() if not sd.get("required") and sk not in explicit_trim
    ]
    for sk in trim_seq:
        if sk not in chosen_mods or slots_def[sk].get("required"):
            continue
        cur_m = chosen_mods[sk]
        cur_w = float(((mods_db.get(cur_m) or {}).get("add_stats") or {}).get("weight", 0.0))
        if cur_w <= 0:
            continue
        if not _try_lighten_air_slot(sk, chosen_mods, spec, mods_db, can_pick, adaptations):
            removed = chosen_mods.pop(sk)
            adaptations.append(f"飞机推重比不足: 裁剪可选槽位 {sk} ({removed})")
        stats_tmp, _ = est_fn(chosen_chassis, chosen_mods, {}, db=db)
        if stats_tmp.get("thrust", 0.0) >= stats_tmp.get("weight", 0.0):
            break


def _clamp_preset_upgrades(
    spec: Dict[str, Any],
    cdef: Dict[str, Any],
    tech_set: Set[str],
    db: Dict[str, Any],
    adaptations: List[str],
) -> Dict[str, int]:
    """按国家当前科技门槛将预设升级目标等级自适应夹紧。"""
    chosen_ups: Dict[str, int] = {}
    valid_ups = set(cdef.get("upgrades") or ())
    max_lv_fn = dm_hook("max_allowed_upgrade_level", VAL.max_allowed_upgrade_level)
    for uk, want_lv in (spec.get("upgrades") or {}).items():
        if valid_ups and uk not in valid_ups:
            continue
        cap = max_lv_fn(uk, tech_set, db=db)
        lv = min(int(want_lv), cap)
        chosen_ups[uk] = lv
        if lv < int(want_lv):
            adaptations.append(f"升级项 {uk}: 目标 {want_lv} 级受科技限制夹紧为 {lv} 级")
    return chosen_ups


def resolve_preset(
    preset_name: str,
    researched_techs: Iterable[str],
    available_chassis: Optional[Iterable[str]] = None,
    parent_modules_by_chassis: Optional[Dict[str, Dict[str, str]]] = None,
    parent_upgrades_by_chassis: Optional[Dict[str, Dict[str, int]]] = None,
    custom_name: Optional[str] = None,
    db: Optional[Dict[str, Any]] = None,
    known_active_modules: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """将预设蓝图结合当前国家已研科技自适应降级裁剪为 100% 合法的可落盘设计。"""
    db = db or dm_hook("load_design_db", PC.load_design_db)()
    presets_map = dm_hook("PRESETS", PRESETS)
    spec = presets_map.get(preset_name)
    if not spec:
        return {
            "ok": False,
            "error": f"未知预设 {preset_name!r}，可选: {sorted(presets_map)}",
        }

    tech_set = set(researched_techs or ())
    avail_set = set(available_chassis) if available_chassis is not None else None
    chassis_db = db.get("chassis") or {}
    mods_db = db.get("modules") or {}
    adaptations: List[str] = []

    chosen_chassis = _choose_preset_chassis(spec, chassis_db, tech_set, avail_set, adaptations)
    if not chosen_chassis:
        return {
            "ok": False,
            "preset": preset_name,
            "error": f"国家尚未解锁预设 {preset_name} 的任何候选底盘: {spec['chassis_candidates']}",
        }

    cdef = chassis_db[chosen_chassis]
    chosen_mods, can_pick = _select_preset_modules(
        spec, cdef, mods_db, tech_set, db, known_active_modules, adaptations
    )
    _trim_air_preset_weight(chosen_chassis, chosen_mods, cdef, spec, mods_db, db, can_pick, adaptations)
    chosen_ups = _clamp_preset_upgrades(spec, cdef, tech_set, db, adaptations)

    parent_mods = (parent_modules_by_chassis or {}).get(chosen_chassis)
    parent_ups = (parent_upgrades_by_chassis or {}).get(chosen_chassis)
    val = dm_hook("validate_design", VAL.validate_design)(
        chosen_chassis,
        chosen_mods,
        chosen_ups,
        researched_techs=tech_set,
        parent_modules=parent_mods,
        parent_upgrades=parent_ups,
        db=db,
        known_active_modules=known_active_modules,
        check_techs=True,
    )
    val["preset"] = preset_name
    val["title"] = spec["title"]
    val["name"] = (custom_name or spec["default_name"]).strip()
    val["adaptations"] = adaptations
    return val
