# -*- coding: utf-8 -*-
"""空降突袭纯只读探测辅助（起飞机场、运输机数量、制空权、伞兵在位与就绪度评估）。"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from session_state import make_facade_hook as _mk_facade_hook
psm_hook = _mk_facade_hook(("paradrop_sm", "calling.paradrop_sm"))
from paradrop_sub.state_io import (
    DEFAULT_MIN_AIR_SUPERIORITY,
    DEFAULT_MIN_TRANSPORT_PLANES,
    Tuple_Or_None,
    _FIGHTER_KEYS,
    _parse_orders_group_int,
    _tag_of,
)

_PARATROOPER_KEYWORDS = ("paratroop", "parachut", "fallschirm", "伞", "空降")


def _infer_region_for_province(prov_id: int) -> Optional[int]:
    """根据静态战略空域映射表推断指定省份所属的战略空域 ID。"""
    try:
        import front_topology as _ft
        sr = _ft.load_strategic_regions()
        rid = (sr.get("prov_to_region") or {}).get(int(prov_id))
        return int(rid) if rid is not None else None
    except Exception:
        return None


def _resolve_enemies_set(
    g: Any,
    me: str,
    cur_enemies: Optional[Iterable[str]] = None,
) -> Set[str]:
    """解析当前交战敌国 TAG 集合（优先使用调用方传入的快照，否则只读查询 combat）。"""
    if cur_enemies is not None:
        return {str(e).upper() for e in cur_enemies if e}
    try:
        import combat
        return {str(e).upper() for e in (combat.enemy_tags(g, me) or ()) if e}
    except Exception:
        return set()


def _load_group_divisions(g: Any, orders_group: Any) -> List[Any]:
    """通过 armyops 读取指定集团军指针下的所有师对象列表。"""
    og_int = _parse_orders_group_int(orders_group)
    if og_int is None:
        return []
    try:
        import armyops
        return list(armyops.group_divisions(g, og_int) or ())
    except Exception:
        return []


def _count_group_divs_at_province(g: Any, divs: List[Any], province: int) -> int:
    """使用 unitorders 统计集团军中位于目标省份的师数量。"""
    in_prov = 0
    try:
        import unitorders
        for d in divs:
            pr = unitorders.province_of(g, d)
            if pr is not None and int(pr) == province:
                in_prov += 1
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('paradrop_sub.paradrop_checks._count_group_divs_at_province', _diag_e)
    return in_prov


def _fetch_paradrop_source_rows(g: Any, tag: str) -> List[Dict[str, Any]]:
    """优先调用游戏对象 `paradrop_sources` 获取可用空降起飞机场列表。"""
    try:
        if hasattr(g, "paradrop_sources"):
            res = g.paradrop_sources(tag)
            return list((res or {}).get("sources") or (res or {}).get("airbases") or ())
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('paradrop_sub.paradrop_checks._fetch_paradrop_source_rows', _diag_e)
    return []


def _fetch_airbase_wing_rows(g: Any, tag: str) -> List[Dict[str, Any]]:
    """回落通过 `airops_win.airbase_wings` 读取机场列表。"""
    try:
        import airops_win as _aw
        abw = _aw.airbase_wings(g, tag) or {}
        return list(abw.get("airbases") or ())
    except Exception:
        return []


def _score_airbase_candidate(
    ab: Dict[str, Any],
    target_province: int,
    min_transport: int,
) -> Optional[Tuple[Tuple[int, int, int, float], int, Any, int, Optional[float], Any]]:
    """计算单个起飞机场的排序评分与基础元数据；缺少省份信息时返回 None。"""
    prov = ab.get("province")
    if prov is None and ab.get("provinces"):
        prov = ab["provinces"][0]
    if prov is None:
        return None
    avail = int(ab.get("available_paradrop_planes") or ab.get("transport_planes") or 0)
    rng = ab.get("max_transport_range_km")
    dist = None
    try:
        import mapdata
        dist = mapdata.province_distance_km(int(prov), int(target_province))
    except Exception:
        dist = None
    in_range = (dist is None or rng is None or float(dist) <= float(rng))
    score = (
        0 if avail >= min_transport else 1,
        0 if in_range else 1,
        -avail,
        dist if dist is not None else 99999.0,
    )
    return (score, int(prov), ab.get("state_id"), avail, dist, rng)


def _pick_source_province(g: Any, tag: str, target_province: int) -> Tuple_Or_None:
    """纯只读从可用空降起飞机场中挑选最接近目标省且满足航程的起飞省。"""
    sources = _fetch_paradrop_source_rows(g, tag)
    if not sources:
        sources = _fetch_airbase_wing_rows(g, tag)
    min_tr = psm_hook("DEFAULT_MIN_TRANSPORT_PLANES", DEFAULT_MIN_TRANSPORT_PLANES)
    best = None
    for ab in sources:
        cand = _score_airbase_candidate(ab, target_province, min_tr)
        if cand is not None and (best is None or cand[0] < best[0]):
            best = cand
    if best is None:
        return None
    return {
        "source_province": best[1],
        "source_state_id": best[2],
        "available_transport_planes": best[3],
        "distance_km": round(best[4], 1) if isinstance(best[4], (int, float)) else None,
        "max_range_km": best[5],
    }


def _match_airbase_transport(rows: Iterable[Dict[str, Any]], src_p: int) -> Optional[Dict[str, Any]]:
    """在机场行列表中匹配包含指定起飞省的记录并提取运输机与航程信息。"""
    for ab in rows:
        provs = set(ab.get("provinces") or ())
        if ab.get("province") is not None:
            provs.add(int(ab["province"]))
        if src_p in provs:
            return {
                "transport_planes": int(ab.get("available_paradrop_planes") or ab.get("transport_planes") or 0),
                "state_id": ab.get("state_id"),
                "max_range_km": ab.get("max_transport_range_km"),
            }
    return None


def _count_transport_planes_at(g: Any, tag: str, source_province: int) -> Dict[str, Any]:
    """纯只读查询指定起飞机场省当前的可用运输机数量与航程。"""
    src_p = int(source_province)
    hit = _match_airbase_transport(_fetch_paradrop_source_rows(g, tag), src_p)
    if hit is not None:
        return hit
    hit = _match_airbase_transport(_fetch_airbase_wing_rows(g, tag), src_p)
    if hit is not None:
        return hit
    return {"transport_planes": 0, "state_id": None, "max_range_km": None}


def _direct_air_superiority(g: Any, rid: int, me_tag: str) -> Optional[Dict[str, Any]]:
    """优先使用游戏对象（或测试桩）直接提供的精确空优接口。"""
    if not hasattr(g, "air_superiority_in_region"):
        return None
    try:
        v = g.air_superiority_in_region(rid, me_tag)
        if isinstance(v, (int, float)):
            return {"ratio": round(float(v), 3), "our_fighters": None, "enemy_fighters": None, "source": "direct"}
        if isinstance(v, dict) and v.get("ratio") is not None:
            return {
                "ratio": round(float(v["ratio"]), 3),
                "our_fighters": v.get("our_fighters"),
                "enemy_fighters": v.get("enemy_fighters"),
                "source": "direct",
            }
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('paradrop_sub.paradrop_checks._direct_air_superiority', _diag_e)
    return None


def _fighters_in_region(g: Any, tag_x: str, rid: int) -> int:
    """统计指定国家在目标战略空域执行制空或拦截任务的战斗机总数。"""
    fighter_keys = psm_hook("_FIGHTER_KEYS", _FIGHTER_KEYS)
    try:
        res = g.air_wings(tag_x) if hasattr(g, "air_wings") else {}
        wings = (res or {}).get("wings") or ()
    except Exception:
        wings = ()
    total = 0
    for w in wings:
        wt = str(w.get("type") or "").lower()
        if not any(k in wt for k in fighter_keys):
            continue
        planes = int(w.get("planes") or 0)
        if planes <= 0:
            continue
        # 1=air_superiority, 4=interception
        if not (int(w.get("mission") or 0) & (1 | 4)):
            continue
        tr = w.get("target_region")
        if tr is not None and int(tr) == rid:
            total += planes
    return total


def _estimate_air_superiority(
    g: Any,
    me_tag: str,
    enemy_tag: str,
    air_region: Optional[int],
) -> Dict[str, Any]:
    """纯只读评估目标战略空域的制空权比例（0.0 ~ 1.0）。"""
    if air_region is None:
        return {"ratio": None, "our_fighters": 0, "enemy_fighters": 0, "source": "no_region"}
    rid = int(air_region)
    direct = _direct_air_superiority(g, rid, me_tag)
    if direct is not None:
        return direct
    our_f = _fighters_in_region(g, me_tag, rid)
    en_f = _fighters_in_region(g, enemy_tag, rid)
    ratio = 0.0 if our_f <= 0 else round(our_f / float(our_f + en_f), 3)
    return {
        "ratio": ratio,
        "our_fighters": our_f,
        "enemy_fighters": en_f,
        "source": "wing_target_region",
    }


def _count_paratroopers_from_divisions_api(g: Any, tag: str, src_p: int) -> Optional[Dict[str, Any]]:
    """当集团军指针不可用时，回落扫描 `g.divisions(tag)` 中的伞兵编制并统计在位数量。"""
    if not hasattr(g, "divisions"):
        return None
    try:
        rows = (g.divisions(tag) or {}).get("divisions") or ()
        in_src = 0
        total_para = 0
        for d in rows:
            nm = str(d.get("template") or "").lower()
            if any(k in nm for k in _PARATROOPER_KEYWORDS):
                total_para += 1
                if d.get("province") == src_p:
                    in_src += 1
        if total_para > 0:
            return {"in_source": in_src, "total": total_para, "ok": in_src > 0}
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('paradrop_sub.paradrop_checks._count_paratroopers_from_divisions_api', _diag_e)
    return None


def _check_paratroopers_at_source(
    g: Any,
    orders_group: Any,
    source_province: int,
    tag: str,
) -> Dict[str, Any]:
    """纯只读确认该集团军内至少有一支伞兵师位于起飞省。"""
    src_p = int(source_province)
    divs = _load_group_divisions(g, orders_group)
    if not divs:
        fallback = _count_paratroopers_from_divisions_api(g, tag, src_p)
        if fallback is not None:
            return fallback
        return {"in_source": 0, "total": 0, "ok": False}
    in_src = _count_group_divs_at_province(g, divs, src_p)
    return {"in_source": in_src, "total": len(divs), "ok": in_src > 0}


def _collect_paradrop_missing(
    enemy: str,
    src_p: int,
    at_war: bool,
    tr_ok: bool,
    tr_count: int,
    min_tr: int,
    air_ok: bool,
    ratio: Optional[float],
    min_sup: float,
    para_ok: bool,
) -> List[str]:
    """汇总空降突袭尚未满足的触发条件描述列表。"""
    missing: List[str] = []
    if not at_war:
        missing.append("not_at_war_with_%s" % enemy)
    if not tr_ok:
        missing.append("transport_planes(%d<%d)" % (tr_count, min_tr))
    if not air_ok:
        ratio_txt = "%.0f%%" % (ratio * 100.0) if ratio is not None else "N/A"
        missing.append("air_superiority(%s<%.0f%%)" % (ratio_txt, min_sup * 100.0))
    if not para_ok:
        missing.append("paratroopers_not_at_source(%d)" % src_p)
    return missing


def evaluate_readiness(
    g: Any,
    task: Dict[str, Any],
    *,
    cur_enemies: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """100% 纯只读评估空降突袭任务当前是否满足全部触发条件。"""
    tag_fn = psm_hook("_tag_of", _tag_of)
    me = str(task.get("tag") or tag_fn(g)).upper()
    enemy = str(task.get("target_enemy") or "").upper()
    src_p = int(task.get("source_province") or 0)
    air_reg = task.get("air_region")
    def_sup = psm_hook("DEFAULT_MIN_AIR_SUPERIORITY", DEFAULT_MIN_AIR_SUPERIORITY)
    def_tr = psm_hook("DEFAULT_MIN_TRANSPORT_PLANES", DEFAULT_MIN_TRANSPORT_PLANES)
    min_sup = float(task.get("min_air_superiority") or def_sup)
    min_tr = int(task.get("min_transport_planes") or def_tr)

    # 1) 开战状态
    at_war = enemy in _resolve_enemies_set(g, me, cur_enemies)

    # 2) 起飞机场运输机
    count_tr = psm_hook("_count_transport_planes_at", _count_transport_planes_at)
    tr_info = count_tr(g, me, src_p) if src_p > 0 else {"transport_planes": 0}
    tr_count = int(tr_info.get("transport_planes") or 0)
    tr_ok = tr_count >= min_tr

    # 3) 目标空域制空权
    air_fn = psm_hook("_estimate_air_superiority", _estimate_air_superiority)
    air_info = air_fn(g, me, enemy, air_reg)
    ratio = air_info.get("ratio")
    air_ok = (ratio is not None) and (float(ratio) >= min_sup)

    # 4) 伞兵师在位
    para_fn = psm_hook("_check_paratroopers_at_source", _check_paratroopers_at_source)
    para_info = para_fn(g, task.get("orders_group"), src_p, me)
    para_ok = bool(para_info.get("ok"))

    missing = _collect_paradrop_missing(
        enemy, src_p, at_war, tr_ok, tr_count, min_tr, air_ok, ratio, min_sup, para_ok
    )
    return {
        "ready": bool(at_war and tr_ok and air_ok and para_ok),
        "missing": missing,
        "checks": {
            "at_war": at_war,
            "transport_ok": tr_ok,
            "transport_planes": tr_count,
            "min_transport_planes": min_tr,
            "air_superiority_ok": air_ok,
            "air_superiority": ratio,
            "min_air_superiority": min_sup,
            "our_fighters": air_info.get("our_fighters"),
            "enemy_fighters": air_info.get("enemy_fighters"),
            "air_region": air_reg,
            "paratroopers_ok": para_ok,
            "paratroopers_in_source": para_info.get("in_source", 0),
        },
    }
