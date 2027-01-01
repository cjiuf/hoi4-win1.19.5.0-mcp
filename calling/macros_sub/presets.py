# -*- coding: utf-8 -*-
"""经典师编制预设库、装备分类与跨模块只读基础辅助。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from session_state import make_facade_hook as _mk_facade_hook
mc_hook = _mk_facade_hook(("macros", "calling.macros"))
# ===================================================================== 经典编制预设库
TEMPLATE_PRESETS: Dict[str, Dict[str, Any]] = {
    "inf_9_1": {
        "name": "9步1炮过渡填线师 (21w)",
        "role": "infantry",
        "width": 21,
        "line": {"infantry": 9, "artillery_brigade": 1},
        "support": {"engineer": 1, "artillery": 1},
        "approx_xp": 25,
        "summary": "前期炮兵产能尚低时的性价比过渡主力，自带炮兵软攻与工兵堑壕。",
    },
    "inf_9_3": {
        "name": "9步3炮主力步炮师 (27w)",
        "role": "infantry",
        "width": 27,
        "line": {"infantry": 9, "artillery_brigade": 3},
        "support": {"engineer": 1, "artillery": 1},
        "approx_xp": 45,
        "summary": "高软攻/低补给摊薄的泛用攻坚步兵师，用质量替代人海解决前线断补。",
    },
    "inf_9_3_aa": {
        "name": "9步3炮+防空主力师 (27w)",
        "role": "infantry",
        "width": 27,
        "line": {"infantry": 9, "artillery_brigade": 3},
        "support": {"engineer": 1, "artillery": 1, "anti_air": 1},
        "approx_xp": 55,
        "summary": "在 9/3 基础上加防空支援连，大幅减免敌方制空/CAS 伤害并补穿甲。",
    },
    "inf_9_0_hold": {
        "name": "9步纯填线守备师 (18w)",
        "role": "infantry",
        "width": 18,
        "line": {"infantry": 9},
        "support": {"engineer": 1},
        "approx_xp": 15,
        "summary": "低造价次要防线/海岸守备模板。",
    },
    "armor_light_20w": {
        "name": "6轻坦4摩步初期突击师 (20w)",
        "role": "armor",
        "width": 20,
        "line": {"light_armor": 6, "motorized": 4},
        "support": {"engineer": 1, "artillery": 1},
        "approx_xp": 35,
        "summary": "1936-1939 初期高速穿插包饺子矛头。",
    },
    "armor_medium_30w": {
        "name": "8中坦7摩步主力装甲矛头 (30w)",
        "role": "armor",
        "width": 30,
        "line": {"medium_armor": 8, "motorized": 7},
        "support": {"engineer": 1, "artillery": 1, "logistics_company": 1},
        "approx_xp": 60,
        "summary": "1939-1942 破线主力装甲师，兼顾组织度、突破与后勤省补给。",
    },
}

_KNOWN_FAMILIES = ("inf", "art", "support", "aa", "at", "armor", "air")


def _safe_tag(g, tag=None) -> str:
    """安全解析目标国家 TAG，默认回退至当前玩家国家。"""
    if tag and str(tag).lower() != "player":
        return str(tag).upper()
    try:
        return str(g.player_tag()).upper()
    except Exception:
        try:
            return str(g.player().tag).upper()
        except Exception:
            return "GER"


def _prod_family(equipment: str) -> str:
    """将装备名归类为生产配平族：inf / art / support / aa / at / armor / air / other。"""
    eq = str(equipment or "").lower()
    if "infantry_equipment" in eq:
        return "inf"
    if "artillery" in eq:
        return "art"
    if "support_equipment" in eq:
        return "support"
    if "anti_air" in eq:
        return "aa"
    if "anti_tank" in eq:
        return "at"
    if any(k in eq for k in ("tank", "armor", "motorized", "mechanized", "armored_car")):
        return "armor"
    if any(k in eq for k in ("fighter", "cas", "bomber", "airframe", "plane")):
        return "air"
    return "other"


def _sum_stockpile_by_family(totals: Dict[str, float]) -> Dict[str, float]:
    """将按装备键汇总的库存字典归并至生产配平家族维度。"""
    prod_family_fn = mc_hook("_prod_family", _prod_family)
    out: Dict[str, float] = {}
    for eq, cnt in (totals or {}).items():
        fam = prod_family_fn(eq)
        out[fam] = out.get(fam, 0.0) + float(cnt or 0.0)
    return out


def _normalize_extra_demand(extra_demand: Optional[Dict[str, float]]) -> Dict[str, float]:
    """把按装备 key 或族名传入的新增缺口统一归并到家族维度。"""
    prod_family_fn = mc_hook("_prod_family", _prod_family)
    out: Dict[str, float] = {}
    for k, v in (extra_demand or {}).items():
        fv = float(v or 0.0)
        if fv <= 0:
            continue
        fam = k if k in _KNOWN_FAMILIES else prod_family_fn(k)
        out[fam] = out.get(fam, 0.0) + fv
    return out


def _strip_equipment_tier(key: str) -> str:
    """剥离装备键末尾的数字代次后缀，供离线无 equipmeta 时兜底判断同族。"""
    parts = key.rsplit("_", 1)
    if len(parts) == 2 and parts[1].isdigit():
        return parts[0]
    return key


def _load_equipment_meta(old_eq: str, new_eq: str) -> Tuple[Any, Any, Any, Any]:
    """从 equipmeta 装备库查询新旧装备的 archetype 与研发年份。"""
    try:
        import equipmeta as _em

        db = _em.load_equipment_db() or {}
        oi = db.get(old_eq) or {}
        ni = db.get(new_eq) or {}
        return oi.get("archetype"), ni.get("archetype"), oi.get("year"), ni.get("year")
    except Exception:
        return None, None, None, None


def _classify_equipment_transition(
    old_eq: Optional[str],
    new_eq: Optional[str],
) -> Dict[str, Any]:
    """区分同底盘/同族小改（原地保效率）与跨底盘换代（建议平滑开新线爬坡）。"""
    o = str(old_eq or "").strip()
    n = str(new_eq or "").strip()
    if not o or not n:
        return {"kind": "unknown", "same_chassis": False, "same_archetype": False, "year_gap": 0}
    if o == n:
        return {"kind": "same_chassis_variant", "same_chassis": True, "same_archetype": True, "year_gap": 0}

    o_arch, n_arch, o_year, n_year = _load_equipment_meta(o, n)
    same_arch = bool(o_arch and n_arch and o_arch == n_arch)
    if not o_arch and not n_arch:
        same_arch = (_strip_equipment_tier(o) == _strip_equipment_tier(n))

    year_gap = abs(int(n_year) - int(o_year)) if (o_year is not None and n_year is not None) else 0
    if not same_arch:
        return {
            "kind": "cross_chassis",
            "same_chassis": False,
            "same_archetype": False,
            "year_gap": year_gap,
            "old_archetype": o_arch or _strip_equipment_tier(o),
            "new_archetype": n_arch or _strip_equipment_tier(n),
        }
    if year_gap >= 4:
        return {
            "kind": "cross_generation",
            "same_chassis": False,
            "same_archetype": True,
            "year_gap": year_gap,
            "old_archetype": o_arch,
            "new_archetype": n_arch,
        }
    return {
        "kind": "same_archetype_minor",
        "same_chassis": False,
        "same_archetype": True,
        "year_gap": year_gap,
        "old_archetype": o_arch or _strip_equipment_tier(o),
        "new_archetype": n_arch or _strip_equipment_tier(n),
    }


# ===================================================================== 跨子模块共享只读/兼容辅助
def _read_production_lines(g, tag: str, *, swallow_error: bool = True) -> List[Dict[str, Any]]:
    """读取国家全部有效产线，兼容真机 `include_obsolete=False` 与旧版 mock 签名。"""
    try:
        try:
            return g.production_lines(tag, include_obsolete=False) or []
        except TypeError:
            return g.production_lines(tag) or []
    except Exception:
        if swallow_error:
            return []
        raise


def _line_efficiency(line: Dict[str, Any]) -> Optional[float]:
    """统一提取单条军工产线的 0~1 浮点实时效率。"""
    eff_val = line.get("efficiency")
    if eff_val is None and line.get("efficiency_pct") is not None:
        eff_val = float(line["efficiency_pct"]) / 100.0
    return float(eff_val) if isinstance(eff_val, (int, float)) else None


def _read_stockpile_totals(g, tag: str) -> Dict[str, float]:
    """安全读取国家装备库存汇总（兼容 totals_by_equipment 与明细列表）。"""
    st_tot: Dict[str, float] = {}
    try:
        st = g.equipment_stockpile(tag) or {}
        if isinstance(st.get("totals_by_equipment"), dict) and st["totals_by_equipment"]:
            return {k: float(v or 0.0) for k, v in st["totals_by_equipment"].items()}
        for row in st.get("stockpile") or []:
            eq = row.get("equipment")
            if eq:
                st_tot[eq] = st_tot.get(eq, 0.0) + float(row.get("count") or 0.0)
    except Exception:
        return {}
    return st_tot


def _read_division_count(g, tag: str) -> int:
    """安全读取指定国家当前陆军师总数。"""
    try:
        return int((g.divisions(tag, limit=1) or {}).get("count") or 0)
    except Exception:
        return 0


def _read_army_xp_raw(g, tag: str) -> Optional[float]:
    """安全读取国家当前陆军经验浮点原值，读取失败返回 None。"""
    try:
        c = g.country(tag)
        xp_d = getattr(c, "experience", None)
        if not isinstance(xp_d, dict) and hasattr(c, "summary"):
            xp_d = (c.summary() or {}).get("experience")
        if isinstance(xp_d, dict) and xp_d.get("army") is not None:
            return float(xp_d["army"])
    except Exception:
        return None
    return None


def _set_line_amount_compat(g, line_index: int, amount: int, tag: str) -> Any:
    """以 `auto_reclaim=False` 调整产线厂数，兼容不接受该参数的离线桩对象。"""
    try:
        return g.set_production_amount(int(line_index), int(amount), tag=tag, auto_reclaim=False)
    except TypeError:
        return g.set_production_amount(int(line_index), int(amount), tag=tag)
