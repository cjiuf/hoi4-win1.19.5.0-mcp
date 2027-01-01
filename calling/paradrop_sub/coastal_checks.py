# -*- coding: utf-8 -*-
"""海狮联合突击纯只读探测辅助（制海权估算、港口部队在位检查与联合就绪度评估）。"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from session_state import make_facade_hook as _mk_facade_hook
psm_hook = _mk_facade_hook(("paradrop_sm", "calling.paradrop_sm"))
from paradrop_sub.paradrop_checks import (
    _count_group_divs_at_province,
    _load_group_divisions,
    _resolve_enemies_set,
    evaluate_readiness,
)
from paradrop_sub.state_io import (
    DEFAULT_MIN_AIR_SUPERIORITY,
    DEFAULT_MIN_NAVAL_SUPREMACY,
    DEFAULT_MIN_TRANSPORT_PLANES,
    _tag_of,
)


def _direct_naval_supremacy(g: Any, me_tag: str, regs: List[int]) -> Dict[int, Optional[float]]:
    """优先调用游戏对象（或测试桩）直接提供的精确制海权查询接口。"""
    by_reg: Dict[int, Optional[float]] = {}
    if not hasattr(g, "naval_supremacy_in_region"):
        return by_reg
    for rid in regs:
        try:
            v = g.naval_supremacy_in_region(rid, me_tag)
            if isinstance(v, (int, float)):
                by_reg[rid] = round(float(v), 3)
            elif isinstance(v, dict) and v.get("ratio") is not None:
                by_reg[rid] = round(float(v["ratio"]), 3)
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('paradrop_sub.coastal_checks._direct_naval_supremacy', _diag_e)
    return by_reg


def _count_fleet_active_ships(fl: Dict[str, Any]) -> int:
    """统计单支舰队中处于非待命任务（巡逻/打击/护航/登陆支援等）的在岗舰艇数。"""
    active_ships = 0
    for tf in (fl.get("task_forces") or ()):
        mtype = tf.get("mission_type")
        ships = int(tf.get("ships") or tf.get("ship_count") or 0)
        if ships > 0 and (mtype not in (None, 0, "none", "hold")):
            active_ships += ships
    return active_ships


def _fleet_active_ships_by_region(g: Any, me_tag: str, regs: List[int]) -> Dict[int, int]:
    """回落读取本国舰队在各目标海域的在岗任务特混舰队舰艇总数（0 注入纯只读）。"""
    covered_ships: Dict[int, int] = {rid: 0 for rid in regs}
    try:
        fleets_res = g.fleets(me_tag) if hasattr(g, "fleets") else {}
        fleets = fleets_res.get("fleets") if isinstance(fleets_res, dict) else (fleets_res or ())
        for fl in (fleets or ()):
            fl_regs = {
                int(x)
                for x in (fl.get("regions") or ())
                if isinstance(x, (int, float)) or str(x).isdigit()
            }
            active_ships = _count_fleet_active_ships(fl)
            if active_ships <= 0:
                continue
            for rid in regs:
                if rid in fl_regs:
                    covered_ships[rid] += active_ships
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('paradrop_sub.coastal_checks._fleet_active_ships_by_region', _diag_e)
    return covered_ships


def _estimate_naval_supremacy(
    g: Any,
    me_tag: str,
    sea_regions: Iterable[int],
) -> Dict[str, Any]:
    """纯只读评估目标海域的制海权比例（0.0 ~ 1.0）。"""
    regs = [int(r) for r in (sea_regions or ()) if int(r) > 0]
    if not regs:
        return {"min_ratio": 1.0, "by_region": {}, "source": "no_sea_regions_specified", "ok_hint": True}

    by_reg = _direct_naval_supremacy(g, me_tag, regs)
    if len(by_reg) == len(regs):
        vals = [v for v in by_reg.values() if v is not None]
        return {
            "min_ratio": min(vals) if vals else None,
            "by_region": by_reg,
            "source": "direct",
        }

    covered_ships = _fleet_active_ships_by_region(g, me_tag, regs)
    for rid in regs:
        if rid not in by_reg:
            by_reg[rid] = 1.0 if covered_ships.get(rid, 0) > 0 else 0.0
    vals = [v for v in by_reg.values() if v is not None]
    return {
        "min_ratio": min(vals) if vals else 0.0,
        "by_region": by_reg,
        "active_ships_by_region": covered_ships,
        "source": "fleet_mission_regions",
    }


def _check_troops_at_port(
    g: Any,
    orders_group: Any,
    port_province: int,
    tag: str,
) -> Dict[str, Any]:
    """纯只读确认登陆集团军至少有 1 支师已集结在起航港口省。"""
    port_p = int(port_province)
    divs = _load_group_divisions(g, orders_group)
    if not divs and hasattr(g, "divisions"):
        try:
            res = g.divisions(tag) or {}
            rows = res.get("divisions") or ()
            in_port = sum(1 for d in rows if d.get("province") == port_p)
            return {"in_port": in_port, "total": len(rows), "ok": in_port > 0}
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('paradrop_sub.coastal_checks._check_troops_at_port', _diag_e)
    if not divs:
        return {"in_port": 0, "total": 0, "ok": False}
    in_port = _count_group_divs_at_province(g, divs, port_p)
    return {"in_port": in_port, "total": len(divs), "ok": in_port > 0}


def _eval_joint_paradrop_subtask(
    g: Any,
    me: str,
    enemy: str,
    task: Dict[str, Any],
    enemies_set: Set[str],
) -> Tuple[bool, Optional[Dict[str, Any]], bool]:
    """若海狮任务启用了空降协同，则复用空降就绪度评估子任务。"""
    has_para = bool(task.get("paradrop_orders_group") and task.get("paradrop_target_province"))
    if not has_para:
        return False, None, True
    def_sup = psm_hook("DEFAULT_MIN_AIR_SUPERIORITY", DEFAULT_MIN_AIR_SUPERIORITY)
    def_tr = psm_hook("DEFAULT_MIN_TRANSPORT_PLANES", DEFAULT_MIN_TRANSPORT_PLANES)
    para_subtask = {
        "tag": me,
        "orders_group": task.get("paradrop_orders_group"),
        "source_province": task.get("paradrop_source_province"),
        "target_province": task.get("paradrop_target_province"),
        "target_enemy": enemy,
        "air_region": task.get("air_region"),
        "min_air_superiority": task.get("min_air_superiority", def_sup),
        "min_transport_planes": task.get("min_transport_planes", def_tr),
    }
    eval_fn = psm_hook("evaluate_readiness", evaluate_readiness)
    para_eval = eval_fn(g, para_subtask, cur_enemies=enemies_set)
    return True, para_eval, bool(para_eval.get("ready"))


def _collect_coastal_missing(
    enemy: str,
    port_p: int,
    at_war: bool,
    troops_ok: bool,
    naval_ok: bool,
    nav_ratio: Optional[float],
    min_nav: float,
    has_para: bool,
    para_ok: bool,
    para_eval: Optional[Dict[str, Any]],
) -> List[str]:
    """汇总海狮联合突击尚未满足的触发条件描述列表。"""
    missing: List[str] = []
    if not at_war:
        missing.append("not_at_war_with_%s" % enemy)
    if not troops_ok:
        missing.append("invasion_troops_not_at_port(%d)" % port_p)
    if not naval_ok:
        ratio_txt = "%.0f%%" % (nav_ratio * 100.0) if nav_ratio is not None else "N/A"
        missing.append("naval_supremacy(%s<%.0f%%)" % (ratio_txt, min_nav * 100.0))
    if has_para and not para_ok and para_eval:
        for m in (para_eval.get("missing") or ()):
            if not str(m).startswith("not_at_war_"):
                missing.append("paradrop:" + str(m))
    return missing


def evaluate_coastal_readiness(
    g: Any,
    task: Dict[str, Any],
    *,
    cur_enemies: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """100% 纯只读评估海狮联合突击任务当前是否满足全部触发条件。"""
    tag_fn = psm_hook("_tag_of", _tag_of)
    me = str(task.get("tag") or tag_fn(g)).upper()
    enemy = str(task.get("target_enemy") or "").upper()
    port_p = int(task.get("naval_source_province") or 0)
    sea_regs = list(task.get("sea_regions") or ())
    def_nav = psm_hook("DEFAULT_MIN_NAVAL_SUPREMACY", DEFAULT_MIN_NAVAL_SUPREMACY)
    raw_min_nav = task.get("min_naval_supremacy")
    min_nav = float(def_nav if raw_min_nav is None else raw_min_nav)

    # 1) 开战状态
    enemies_set = _resolve_enemies_set(g, me, cur_enemies)
    at_war = enemy in enemies_set

    # 2) 登陆部队在港口就位
    troops_fn = psm_hook("_check_troops_at_port", _check_troops_at_port)
    troops_info = troops_fn(g, task.get("naval_orders_group"), port_p, me)
    troops_ok = bool(troops_info.get("ok"))

    # 3) 制海权检查
    nav_fn = psm_hook("_estimate_naval_supremacy", _estimate_naval_supremacy)
    nav_info = nav_fn(g, me, sea_regs)
    nav_ratio = nav_info.get("min_ratio")
    naval_ok = (nav_ratio is not None) and (float(nav_ratio) >= min_nav)

    # 4) 可选空降协同检查
    has_para, para_eval, para_ok = _eval_joint_paradrop_subtask(g, me, enemy, task, enemies_set)

    missing = _collect_coastal_missing(
        enemy, port_p, at_war, troops_ok, naval_ok, nav_ratio, min_nav, has_para, para_ok, para_eval
    )
    return {
        "ready": bool(at_war and troops_ok and naval_ok and para_ok),
        "missing": missing,
        "joint_paradrop": has_para,
        "checks": {
            "at_war": at_war,
            "troops_ok": troops_ok,
            "troops_in_port": troops_info.get("in_port", 0),
            "naval_supremacy_ok": naval_ok,
            "naval_supremacy": nav_ratio,
            "min_naval_supremacy": min_nav,
            "sea_regions": sea_regs,
            "naval_by_region": nav_info.get("by_region"),
            "paradrop_ok": para_ok,
            "paradrop_checks": (para_eval or {}).get("checks") if has_para else None,
        },
    }
