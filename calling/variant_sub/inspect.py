# -*- coding: utf-8 -*-
"""装备变体纯只读详查、列表过滤、已解锁模块与设计器聚合视图（0 注入）。"""
from __future__ import annotations

import struct
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import designmeta as _DM
import offsets as O
from domains._shared import _arr, enter_read_scope

from . import catalog as CAT
from . import constants as C
from session_state import make_facade_hook as _mk_facade_hook
vw_hook = _mk_facade_hook(("variant_win", "calling.variant_win"))
_CATEGORY_ALIASES = {
    "tank": "land",
    "armor": "land",
    "army": "land",
    "plane": "air",
    "aircraft": "air",
    "ship": "naval",
    "navy": "naval",
}

_KEY_STAT_NAMES = (
    "soft_attack", "hard_attack", "breakthrough", "armor_value",
    "maximum_speed", "reliability",
    "air_attack", "air_defence", "air_agility", "air_ground_attack", "air_range",
    "lg_attack", "torpedo_attack", "sub_attack", "naval_speed",
)


def _match_category(domain: str, chassis: str, category: Optional[str]) -> bool:
    """判断变体/预设所属域或底盘名是否匹配过滤类别。"""
    if not category:
        return True
    want = str(category).strip().lower()
    if want in ("all", "*"):
        return True
    norm = _CATEGORY_ALIASES.get(want, want)
    if norm in ("land", "air", "naval", "other"):
        return domain == norm
    return norm in (chassis or "").lower()


# ---------------------------------------------------------------------------
# 单个变体解析（read_variant_detail 拆解）
# ---------------------------------------------------------------------------

def _resolve_chassis_key(p: Any, eq_type_ptr: int, ev_type_id: int, cat: Dict[str, Any]) -> str:
    """解析变体所属底盘键：优先读 CEquipmentType 名称，再回落目录表。"""
    if eq_type_ptr:
        chassis_key = CAT._read_std_string(p, eq_type_ptr + O.ET_NAME)
        if chassis_key:
            return chassis_key
    et_rec = (cat.get("eq_types_by_id") or {}).get(ev_type_id)
    return et_rec["key"] if et_rec else f"eq_{ev_type_id}"


def _read_variant_modules(
    p: Any, var_ptr: int, slot_id_to_key: Dict[int, str], cat: Dict[str, Any]
) -> Dict[str, str]:
    """读取变体已安装模块表（+0xB8, stride 0x10），映射为 {slot_key: module_key}。"""
    mods_map: Dict[str, str] = {}
    md_data = p.u64(var_ptr + C.VARIANT_MODULES + O.PDXARRAY_DATA)
    md_cnt = p.i32(var_ptr + C.VARIANT_MODULES + O.PDXARRAY_SIZE)
    if not md_data or not (0 < md_cnt <= 64):
        return mods_map
    raw_m = p.try_read(md_data, md_cnt * 16) or b""
    n_m = min(md_cnt, len(raw_m) // 16)
    m_by_ptr = cat.get("modules_by_ptr") or {}
    for i in range(n_m):
        sid, _, mp = struct.unpack_from("<IIQ", raw_m, i * 16)
        sk = slot_id_to_key.get(sid, f"slot_{sid}")
        mk = m_by_ptr.get(int(mp))
        if not mk and mp:
            mk = CAT._read_std_string(p, int(mp) + C.DESIGN_MOD_KEY)
        if mk:
            mods_map[sk] = mk
    return mods_map


def _read_variant_upgrades(p: Any, var_ptr: int, cat: Dict[str, Any]) -> Dict[str, int]:
    """读取变体升级等级表（+0x70, stride 0x10: {CEquipmentUpgrade*, u8 level}）。"""
    upgrades_map: Dict[str, int] = {}
    up_data = p.u64(var_ptr + C.VARIANT_UP_LEVELS + O.PDXARRAY_DATA)
    up_cnt = p.i32(var_ptr + C.VARIANT_UP_LEVELS + O.PDXARRAY_SIZE)
    if not up_data or not (0 < up_cnt <= 32):
        return upgrades_map
    raw_u = p.try_read(up_data, up_cnt * 16) or b""
    n_u = min(up_cnt, len(raw_u) // 16)
    u_by_ptr = cat.get("upgrades_by_ptr") or {}
    for i in range(n_u):
        up_ptr = struct.unpack_from("<Q", raw_u, i * 16)[0]
        lv = raw_u[i * 16 + 8]
        uk = u_by_ptr.get(int(up_ptr))
        if not uk and up_ptr:
            uk = CAT._read_std_string(p, int(up_ptr) + C.DESIGN_UPG_KEY)
        if uk:
            upgrades_map[uk] = int(lv)
    return upgrades_map


def _read_parent_handle(p: Any, parent_ptr: int) -> Optional[List[int]]:
    """读取父变体的 [type, id] 句柄；空指针或读取失败返回 None。"""
    if not parent_ptr:
        return None
    try:
        return [
            int(p.i32(parent_ptr + C.VARIANT_HANDLE)),
            int(p.i32(parent_ptr + C.VARIANT_HANDLE + 4)),
        ]
    except Exception:
        return None


def _attach_estimated_stats(
    out: Dict[str, Any], chassis_key: str, mods_map: Dict[str, str],
    upgrades_map: Dict[str, int], db: Optional[Dict[str, Any]],
) -> None:
    """按设计静态规则库估算变体面板属性与资源消耗并写入输出字典。"""
    if not db:
        return
    resolved_ck = _DM.resolve_base_chassis_key(chassis_key, db=db)
    if resolved_ck in (db.get("chassis") or {}):
        est_stats, est_res = _DM.estimate_design_stats(resolved_ck, mods_map, upgrades_map, db=db)
        out["estimated_stats"] = est_stats
        out["estimated_resources"] = est_res


def read_variant_detail(
    g: Any,
    var_ptr: int,
    *,
    catalog: Optional[Dict[str, Any]] = None,
    active_ptrs: Optional[Iterable[int]] = None,
    db: Optional[Dict[str, Any]] = None,
    estimate_stats: bool = True,
) -> Dict[str, Any]:
    """纯只读解析单个 ``CEquipmentVariant`` 对象（底盘、命名、模块映射、升级、过时状态）。"""
    p = g.p
    cat = catalog or vw_hook("load_live_equipment_catalog", CAT.load_live_equipment_catalog)(g)
    active_set = set(active_ptrs or ())

    h_type = p.i32(var_ptr + C.VARIANT_HANDLE)
    h_id = p.i32(var_ptr + C.VARIANT_HANDLE + 4)
    ev_type_id = p.i32(var_ptr + O.EV_TYPE_ID)
    owner_tag = p.i32(var_ptr + C.VARIANT_OWNER_TAG)
    version = p.i32(var_ptr + C.VARIANT_VERSION)
    name = CAT._read_std_string(p, var_ptr + C.VARIANT_NAME)
    eq_type_ptr = p.u64(var_ptr + C.VARIANT_EQ_TYPE)
    parent_ptr = p.u64(var_ptr + C.VARIANT_PARENT)
    is_obsolete = bool(p.u8(var_ptr + C.VARIANT_OBSOLETE))
    icon = p.i32(var_ptr + C.VARIANT_ICON)
    mio_handle = p.u64(var_ptr + C.VARIANT_MIO_HANDLE)

    chassis_key = _resolve_chassis_key(p, eq_type_ptr, ev_type_id, cat)
    slots = vw_hook("read_eq_type_slots", CAT.read_eq_type_slots)(g, eq_type_ptr) if eq_type_ptr else []
    slot_id_to_key = {s["slot_id"]: s["slot_key"] for s in slots}
    mods_map = _read_variant_modules(p, var_ptr, slot_id_to_key, cat)
    upgrades_map = _read_variant_upgrades(p, var_ptr, cat)

    cdef = (db.get("chassis") or {}).get(chassis_key) if db else None
    domain = cdef["domain"] if cdef else _DM._infer_domain(chassis_key)
    is_designable = bool(slots)
    out: Dict[str, Any] = {
        "ptr": hex(int(var_ptr)),
        "ptr_int": int(var_ptr),
        "handle": [int(h_type), int(h_id)],
        "packed_handle": CAT._pack_handle(h_type, h_id),
        "chassis": chassis_key,
        "eq_type_ptr": hex(int(eq_type_ptr)) if eq_type_ptr else None,
        "eq_type_ptr_int": int(eq_type_ptr),
        "ev_type_id": int(ev_type_id),
        "owner_tag_id": int(owner_tag),
        "version": int(version),
        "name": name,
        "domain": domain,
        "is_designable": is_designable,
        "is_active": int(var_ptr) in active_set,
        "is_obsolete": is_obsolete,
        "is_blank_chassis": (not name) and (parent_ptr == 0),
        "parent_ptr": hex(int(parent_ptr)) if parent_ptr else None,
        "parent_handle": _read_parent_handle(p, parent_ptr),
        "icon": int(icon),
        "mio_handle": int(mio_handle),
        "slot_count": len(slots),
        "modules": mods_map,
        "upgrades": upgrades_map,
    }
    if estimate_stats and is_designable:
        _attach_estimated_stats(out, chassis_key, mods_map, upgrades_map, db)
    return out


# ---------------------------------------------------------------------------
# 国家变体列表与已解锁模块查询
# ---------------------------------------------------------------------------

def _load_design_db_safe() -> Optional[Dict[str, Any]]:
    """安全加载静态设计规则库，异常时返回 None 以不阻塞只读内存遍历。"""
    try:
        return _DM.load_design_db()
    except Exception:
        return None


def _collect_in_production_ptrs(p: Any, ps: int) -> Set[int]:
    """收集当前军工产线正在生产的变体指针集合。"""
    ptrs: Set[int] = set()
    for ln in _arr(p, ps, O.PS_MIL_LINES):
        vp = p.u64(ln + O.ML_VARIANT)
        if vp:
            ptrs.add(int(vp))
    return ptrs


def _should_include_variant_row(
    rec: Dict[str, Any], category: Optional[str],
    include_obsolete: bool, include_blank_chassis: bool, designable_only: bool,
) -> bool:
    """判断单个变体记录是否满足调用方过滤条件。"""
    if designable_only and not rec["is_designable"]:
        return False
    if not include_obsolete and rec["is_obsolete"]:
        return False
    if not include_blank_chassis and rec["is_blank_chassis"]:
        return False
    return _match_category(rec["domain"], rec["chassis"], category)


def equipment_variants(
    g: Any, tag: Optional[str] = None, category: Optional[str] = None, *,
    include_obsolete: bool = False, include_blank_chassis: bool = True, designable_only: bool = True,
) -> Dict[str, Any]:
    """纯只读列出指定国家活内存中的装备变体（``PS_VARIANTS_ALL`` / ``PS_VARIANTS_ACTIVE``）。"""
    with enter_read_scope(g):
        p = g.p
        c = g._c(tag)
        ps = p.u64(c.ptr + O.CO_PRODUCTION_STATUS)
        cat = vw_hook("load_live_equipment_catalog", CAT.load_live_equipment_catalog)(g)
        db = _load_design_db_safe()

        active_ptrs = _arr(p, ps, O.PS_VARIANTS_ACTIVE)
        all_ptrs = _arr(p, ps, O.PS_VARIANTS_ALL)
        active_set = set(active_ptrs)
        in_prod_ptrs = _collect_in_production_ptrs(p, ps)

        rows: List[Dict[str, Any]] = []
        unlocked_chassis: Dict[str, List[str]] = {"land": [], "air": [], "naval": [], "other": []}
        seen_chassis: Set[str] = set()
        read_detail_fn = vw_hook("read_variant_detail", read_variant_detail)

        for vp in all_ptrs:
            if not vp:
                continue
            rec = read_detail_fn(g, vp, catalog=cat, active_ptrs=active_set, db=db)
            if rec["is_designable"] and rec["chassis"] not in seen_chassis:
                seen_chassis.add(rec["chassis"])
                unlocked_chassis.setdefault(rec["domain"], []).append(rec["chassis"])
            if not _should_include_variant_row(
                rec, category, include_obsolete, include_blank_chassis, designable_only
            ):
                continue
            rec["in_production"] = int(vp) in in_prod_ptrs
            rows.append({k: v for k, v in rec.items() if not k.endswith("_int")})

        return {
            "ok": True,
            "tag": c.tag,
            "category": category or "all",
            "xp": vw_hook("read_country_xp", CAT.read_country_xp)(g, c.tag),
            "total_active_variants": len(active_ptrs),
            "total_all_variants": len(all_ptrs),
            "unlocked_chassis": {k: sorted(v) for k, v in unlocked_chassis.items() if v},
            "count": len(rows),
            "variants": rows,
        }


def _resolve_archetype_chassis(
    archetype: str, owned_chassis: Sequence[str], db: Dict[str, Any]
) -> Optional[str]:
    """根据原型名解析优先目标底盘（优先已拥有底盘中的最高年代型号）。"""
    ch_db = db.get("chassis") or {}
    if archetype in ch_db and not ch_db[archetype].get("is_archetype"):
        return archetype
    prefix = str(archetype)
    cands = [
        ck for ck in set(owned_chassis)
        if ck in ch_db and (ch_db[ck].get("archetype") == archetype or ck.startswith(prefix))
    ]
    if not cands:
        cands = [
            ck for ck, cd in ch_db.items()
            if not cd.get("is_archetype")
            and (cd.get("archetype") == archetype or ck.startswith(prefix))
        ]
    if not cands:
        return None
    cands.sort(key=lambda k: (int(ch_db[k].get("year") or 0), k), reverse=True)
    return cands[0]


def unlocked_modules(
    g: Any, tag: Optional[str] = None,
    archetype: Optional[str] = None, chassis: Optional[str] = None,
) -> Dict[str, Any]:
    """纯只读查询国家针对指定底盘/原型在每个槽位当前已解锁的合法模块清单。"""
    with enter_read_scope(g):
        c = g._c(tag)
        db = _DM.load_design_db()
        techs = set(g.researched(c.tag) or ())
        vinfo = vw_hook("equipment_variants", equipment_variants)(
            g, c.tag, include_obsolete=True, include_blank_chassis=True, designable_only=True
        )
        known_mods: Set[str] = set()
        owned_chassis: List[str] = []
        for v in vinfo.get("variants") or ():
            owned_chassis.append(v["chassis"])
            known_mods.update((v.get("modules") or {}).values())

        target_chassis = chassis or (
            _resolve_archetype_chassis(archetype, owned_chassis, db) if archetype else None
        )
        if not target_chassis:
            return {
                "ok": False,
                "tag": c.tag,
                "error": "请指定 chassis 或 archetype（例如 medium_tank_chassis_1 / small_plane_airframe / ship_hull_light）",
                "unlocked_chassis": vinfo.get("unlocked_chassis"),
            }
        res = _DM.unlocked_modules_for_chassis(
            target_chassis, techs, db=db, known_active_modules=known_mods
        )
        res["tag"] = c.tag
        res["chassis_unlocked"] = target_chassis in set(owned_chassis)
        return res


# ---------------------------------------------------------------------------
# 装备设计器聚合视图（inspect_equipment_designer 拆解）
# ---------------------------------------------------------------------------

def _extract_owned_chassis_baseline(
    v_full: Dict[str, Any],
) -> Tuple[Set[str], Dict[str, Dict[str, str]], Dict[str, Dict[str, int]], Set[str]]:
    """从全量变体列表提取已拥有底盘集合、各底盘父模板模块/升级基线与活跃模块集。"""
    avail_chassis: Set[str] = set()
    parent_mods: Dict[str, Dict[str, str]] = {}
    parent_ups: Dict[str, Dict[str, int]] = {}
    known_mods: Set[str] = set()
    for row in v_full.get("variants") or ():
        ck = row["chassis"]
        avail_chassis.add(ck)
        known_mods.update((row.get("modules") or {}).values())
        if row.get("is_blank_chassis") or ck not in parent_mods:
            parent_mods[ck] = dict(row.get("modules") or {})
            parent_ups[ck] = dict(row.get("upgrades") or {})
    return avail_chassis, parent_mods, parent_ups, known_mods


def _compact_variant_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """将完整变体详情精简为面向大模型展示的紧凑字典。"""
    st = row.get("estimated_stats") or {}
    return {
        "name": row["name"],
        "chassis": row["chassis"],
        "domain": row["domain"],
        "handle": row["handle"],
        "in_production": row.get("in_production", False),
        "obsolete": row["is_obsolete"],
        "modules": row["modules"],
        "upgrades": {k: v for k, v in (row.get("upgrades") or {}).items() if v > 0},
        "ic": st.get("build_cost_ic"),
        "key_stats": {k: st[k] for k in _KEY_STAT_NAMES if k in st},
    }


def _build_presets_preview(
    category: Optional[str], techs: Set[str], xp: Dict[str, float],
    baseline: Tuple[Set[str], Dict[str, Dict[str, str]], Dict[str, Dict[str, int]], Set[str]],
    db: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """推演全部 9 套老手预设在当前科技与经验下的可用性摘要。"""
    avail_chassis, parent_mods, parent_ups, known_mods = baseline
    previews: List[Dict[str, Any]] = []
    for pname, spec in sorted(_DM.PRESETS.items()):
        if category and not _match_category(spec["domain"], pname, category):
            continue
        pr = _DM.resolve_preset(
            pname, techs, available_chassis=avail_chassis,
            parent_modules_by_chassis=parent_mods, parent_upgrades_by_chassis=parent_ups,
            db=db, known_active_modules=known_mods,
        )
        xp_branch = pr.get("xp_branch") or _DM._domain_to_xp_branch(spec["domain"])
        need_xp = float(pr.get("xp_cost") or 0.0)
        have_xp = float(xp.get(xp_branch, 0.0))
        st = pr.get("preview_stats") or {}
        err_msg = pr.get("error") or ("; ".join(pr.get("errors") or ()) or None)
        previews.append({
            "preset": pname,
            "title": spec["title"],
            "domain": spec["domain"],
            "ok": bool(pr.get("ok")),
            "chassis": pr.get("chassis"),
            "xp_branch": xp_branch,
            "xp_cost": need_xp,
            "can_afford": bool(pr.get("ok")) and have_xp >= need_xp,
            "ic": st.get("build_cost_ic"),
            "adaptations": len(pr.get("adaptations") or ()),
            "error": err_msg,
        })
    return previews


def _pick_default_module_chassis(unlocked_chassis: Dict[str, List[str]]) -> Optional[str]:
    """未指定底盘时按陆/空/海优先级选取最新解锁底盘。"""
    for dom in ("land", "air", "naval"):
        if unlocked_chassis.get(dom):
            return unlocked_chassis[dom][-1]
    return None


def inspect_equipment_designer(
    g: Any, tag: Optional[str] = None, *, category: Optional[str] = None,
    chassis: Optional[str] = None, include_obsolete: bool = False, include_modules: bool = False,
) -> Dict[str, Any]:
    """``hoi4_inspect(topic='equipment_designer')`` 的纯只读聚合视图（0 注入）。"""
    with enter_read_scope(g):
        c = g._c(tag)
        db = _DM.load_design_db()
        techs = set(g.researched(c.tag) or ())
        xp = vw_hook("read_country_xp", CAT.read_country_xp)(g, c.tag)
        eq_vars_fn = vw_hook("equipment_variants", equipment_variants)
        v_all = eq_vars_fn(
            g, c.tag, category=category, include_obsolete=include_obsolete,
            include_blank_chassis=False, designable_only=True,
        )
        v_full = eq_vars_fn(
            g, c.tag, include_obsolete=True, include_blank_chassis=True, designable_only=True
        )
        baseline = _extract_owned_chassis_baseline(v_full)
        compact_variants = [_compact_variant_row(r) for r in (v_all.get("variants") or ())]
        presets_preview = _build_presets_preview(category, techs, xp, baseline, db)

        out: Dict[str, Any] = {
            "ok": True,
            "tag": c.tag,
            "xp": xp,
            "unlocked_chassis": v_full.get("unlocked_chassis") or {},
            "named_variants_count": len(compact_variants),
            "named_variants": compact_variants,
            "presets_preview": presets_preview,
        }
        if chassis or include_modules:
            target_ch = chassis or _pick_default_module_chassis(out["unlocked_chassis"])
            if target_ch:
                out["unlocked_modules"] = vw_hook("unlocked_modules", unlocked_modules)(
                    g, c.tag, chassis=target_ch
                )
        return out
