# -*- coding: utf-8 -*-
"""战略多线兵力划分与补给防抽空部署宏（含保独联军评估、预备队配额与战力比裁决）。"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from session_state import make_facade_hook as _mk_facade_hook
mc_hook = _mk_facade_hook(("macros", "calling.macros"))
from .presets import _read_division_count, _safe_tag


def _count_protected_divisions(g, me: str) -> int:
    """统计 divreserve 中锁定为 spearhead/manual 的受保护师数，避免误计入填线兵力池。"""
    try:
        import divreserve as _dr_pf

        return len(_dr_pf.protected_division_ptrs(g, tag=me) or {})
    except Exception:
        return 0


def _build_secondary_fronts(
    g,
    me: str,
    tgt: str,
    diplo: Dict[str, Any],
    ss_mod: Any,
) -> List[Dict[str, Any]]:
    """根据外交连锁推演收集全部陆路接壤次要参战国及受补给上限约束的守备底线。"""
    sec_fronts: List[Dict[str, Any]] = []
    for cb in diplo.get("co_belligerent_borders") or []:
        ftag = str(cb.get("tag") or "").upper()
        if not ftag or ftag == tgt:
            continue
        bprovs = int(cb.get("border_provinces") or 0)
        if bprovs <= 0:
            continue
        fb = ss_mod.front_budget(g, ftag, me) or {}
        fcap = float(fb.get("capacity") or max(2.0, bprovs * 2.5))
        edivs = int(cb.get("enemy_divisions") or 0)
        per_tile_min = 2 if (cb.get("is_major") or edivs >= 40) else 1
        min_guard = int(min(math.floor(fcap), max(1, bprovs * per_tile_min)))
        sec_fronts.append({
            "tag": ftag,
            "role": "secondary_defense",
            "border_provinces": bprovs,
            "enemy_divisions": edivs,
            "is_major": bool(cb.get("is_major")),
            "current_divisions_on_border": int(cb.get("divisions_on_border") or 0),
            "supply_capacity": round(fcap, 2),
            "recommended_divisions": min_guard,
            "has_front_line": bool(cb.get("has_front_line")),
            "reasons": cb.get("reasons") or [],
        })
    return sec_fronts


def _compute_overseas_already_war_divs(
    diplo: Dict[str, Any],
    sec_fronts: List[Dict[str, Any]],
) -> int:
    """统计早已交战且无陆地接触的跨海/流亡敌军师数。"""
    if diplo.get("effective_enemy_divisions_est") is not None:
        return int(diplo.get("already_at_war_overseas_divisions") or 0)
    details = diplo.get("co_belligerent_details")
    if not details:
        return int(diplo.get("already_at_war_overseas_divisions") or 0)
    border_tags = {str(f.get("tag") or "").upper() for f in sec_fronts}
    return sum(
        int(r.get("divisions") or 0)
        for r in details
        if r.get("already_at_war") and str(r.get("tag") or "").upper() not in border_tags
    )


def _compute_force_metrics(
    g,
    tgt: str,
    my_divs: int,
    diplo: Dict[str, Any],
    sec_fronts: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """计算全局/局部/有效敌军师数及对应战力比（剔除已交战且无陆地接触的跨海/流亡国）。"""
    tgt_divs_cnt = _read_division_count(g, tgt)
    total_enemy = int(diplo.get("total_enemy_divisions_est") or 0) or tgt_divs_cnt
    local_enemy = (tgt_divs_cnt + sum(int(f.get("enemy_divisions") or 0) for f in sec_fronts)) or total_enemy
    overseas_divs = _compute_overseas_already_war_divs(diplo, sec_fronts)

    if diplo.get("effective_enemy_divisions_est") is not None:
        effective_enemy = int(diplo.get("effective_enemy_divisions_est") or 0)
    elif diplo.get("co_belligerent_details"):
        effective_enemy = max(local_enemy, total_enemy - overseas_divs)
    else:
        effective_enemy = total_enemy
    effective_enemy = effective_enemy or total_enemy

    return {
        "total_enemy": total_enemy,
        "local_enemy": local_enemy,
        "overseas_already_war_divs": overseas_divs,
        "effective_enemy": effective_enemy,
        "force_ratio": round(my_divs / float(max(1, total_enemy)), 2) if total_enemy > 0 else None,
        "local_force_ratio": round(my_divs / float(max(1, local_enemy)), 2) if local_enemy > 0 else None,
        "effective_force_ratio": round(my_divs / float(max(1, effective_enemy)), 2) if effective_enemy > 0 else None,
    }


def _split_blockers_and_notes(raw_blockers: List[Any]) -> Tuple[bool, List[Any], List[str]]:
    """将已处于交战态的提示从硬阻断列表剥离至 notes，避免战中救急调兵被误判 suicidal。"""
    already_at_war = False
    blockers: List[Any] = []
    notes: List[str] = []
    for blk in raw_blockers:
        if str(blk or "").strip().lower().startswith("already at war"):
            already_at_war = True
            notes.append(str(blk))
        else:
            blockers.append(blk)
    return already_at_war, blockers, notes


def _append_ratio_diagnostics(
    me: str,
    my_divs: int,
    fm: Dict[str, Any],
    already_at_war: bool,
    warnings: List[str],
    notes: List[str],
) -> None:
    """根据有效战力比与跨海敌军剥离结果追加告警或说明。"""
    eff_ratio = fm["effective_force_ratio"]
    eff_enemy = fm["effective_enemy"]
    if eff_ratio is not None and eff_ratio < 0.45 and eff_enemy >= 60:
        if already_at_war:
            warnings.append(
                "战中有效敌军兵力显著劣势：%s %d 师 vs 有效威胁 %d 师（有效比 %.2f / 接壤局部比 %s / 全球含跨海已交战 %d 师），"
                "已允许战中调兵救急但请优先固守关键战线"
                % (me, my_divs, eff_enemy, eff_ratio, fm["local_force_ratio"], fm["total_enemy"])
            )
        else:
            warnings.append(
                "战力严重悬殊：%s %d 师 vs 联军合计 %d 师（有效比 %.2f），盲目宣战大概率溃败"
                % (me, my_divs, eff_enemy, eff_ratio)
            )
    elif fm["overseas_already_war_divs"] > 0 and fm["force_ratio"] is not None and fm["force_ratio"] < 0.45:
        notes.append(
            "已剔除早已交战且无陆地接触的跨海/流亡敌军约 %d 师（全局 %d 师 -> 有效新增/陆路威胁 %d 师，有效比 %.2f）"
            % (fm["overseas_already_war_divs"], fm["total_enemy"], eff_enemy, eff_ratio or 0.0)
        )


def _evaluate_allocation_verdict(
    me: str,
    tgt: str,
    my_divs: int,
    protected_divs: int,
    line_pool_divs: int,
    primary_provs: int,
    primary_cap_int: int,
    sec_need_total: int,
    reserve_target: int,
    shortfall: int,
    min_total_required: int,
    fm: Dict[str, Any],
    already_at_war: bool,
    blockers: List[Any],
    warnings: List[str],
    notes: List[str],
    sec_fronts: List[Dict[str, Any]],
) -> str:
    """汇总全部硬阻断与告警并裁定部署结论（suicidal / risky / ready）。"""
    if primary_provs <= 0:
        blockers.append("no land border with %s" % tgt)
    if shortfall > 0:
        warnings.append(
            "兵力缺口 %d 师：可用填线师 %d（总 %d - 锁定 %d），多线最低守备(%d) + 主攻(%d) + 本土预备队(%d) 至少需 %d 师"
            % (
                shortfall, line_pool_divs, my_divs, protected_divs, sec_need_total,
                min(primary_cap_int, max(primary_provs, 4)), reserve_target, min_total_required,
            )
        )
    _append_ratio_diagnostics(me, my_divs, fm, already_at_war, warnings, notes)
    for sf in sec_fronts:
        if sf["current_divisions_on_border"] < sf["recommended_divisions"]:
            warnings.append(
                "次要参战国 %s 边境防线偏薄：当前 %d 师，建议至少 %d 师（补给上限 %.1f）"
                % (sf["tag"], sf["current_divisions_on_border"], sf["recommended_divisions"], sf["supply_capacity"])
            )

    eff_ratio = fm["effective_force_ratio"]
    eff_enemy = fm["effective_enemy"]
    if blockers:
        return "suicidal"
    if (not already_at_war) and (
        (eff_ratio is not None and eff_ratio < 0.45 and eff_enemy >= 60)
        or shortfall > max(6, line_pool_divs * 0.25)
    ):
        return "suicidal"
    if (
        shortfall > 0
        or (eff_ratio is not None and eff_ratio < 0.75)
        or any(sf["current_divisions_on_border"] < sf["recommended_divisions"] for sf in sec_fronts)
    ):
        return "risky"
    return "ready"


def _read_as_of_date(g) -> Optional[str]:
    """读取当前游戏日期文本，用于评估快照时效提示。"""
    try:
        d_now = g.date() or {}
        if d_now.get("text"):
            return d_now.get("text")
        if all(k in d_now for k in ("year", "month", "day")):
            return "%04d.%02d.%02d" % (int(d_now["year"]), int(d_now["month"]), int(d_now["day"]))
    except Exception:
        return None
    return None


def _execute_front_deploy(
    g,
    me: str,
    tgt: str,
    sec_fronts: List[Dict[str, Any]],
    primary_alloc: int,
    total_reserve: int,
) -> Dict[str, Any]:
    """调用 `g.deploy_to_border` 落地部署主攻战线，兼容三代可选参数签名。"""
    protect_tags = [sf["tag"] for sf in sec_fronts]
    min_guard = 2 if any(sf["is_major"] for sf in sec_fronts) else 1
    try:
        try:
            return g.deploy_to_border(
                tgt,
                tag=me,
                protect_borders=protect_tags,
                min_other_garrison=min_guard,
                max_divisions=primary_alloc,
                reserve_divisions=total_reserve,
                fill_reserve_hubs=False,
            )
        except TypeError:
            try:
                return g.deploy_to_border(
                    tgt,
                    tag=me,
                    protect_borders=protect_tags,
                    min_other_garrison=min_guard,
                    max_divisions=primary_alloc,
                    reserve_divisions=total_reserve,
                )
            except TypeError:
                return g.deploy_to_border(
                    tgt,
                    tag=me,
                    protect_borders=protect_tags,
                    min_other_garrison=min_guard,
                )
    except Exception as e:
        return {"ok": False, "error": repr(e)}


def _build_allocation_result(
    me: str,
    tgt: str,
    as_of_date: Optional[str],
    verdict: str,
    my_divs: int,
    protected_divs: int,
    line_pool_divs: int,
    fm: Dict[str, Any],
    shortfall: int,
    total_reserve: int,
    fronts: List[Dict[str, Any]],
    diplo: Dict[str, Any],
    already_at_war: bool,
    blockers: List[Any],
    warnings: List[str],
    notes: List[str],
) -> Dict[str, Any]:
    """组装多线兵力规划的标准返回结果字典。"""
    return {
        "ok": True,
        "tag": me,
        "target_tag": tgt,
        "as_of_date": as_of_date,
        "snapshot_note": (
            "本评估为当前日期(%s)的即时快照；外交保独(guaranteed_by)与阵营联军规模"
            "会随世界紧张度升高动态变化，宣战前务必重新运行 hoi4_plan_front_allocation "
            "或 hoi4_war_readiness 复核。" % (as_of_date or "unknown")
        ),
        "verdict": verdict,
        "my_divisions": my_divs,
        "protected_divisions": protected_divs,
        "line_pool_divisions": line_pool_divs,
        "total_enemy_divisions_est": fm["total_enemy"],
        "effective_enemy_divisions_est": fm["effective_enemy"],
        "already_at_war_overseas_divisions": fm["overseas_already_war_divs"],
        "local_enemy_divisions_est": fm["local_enemy"],
        "force_ratio": fm["force_ratio"],
        "effective_force_ratio": fm["effective_force_ratio"],
        "local_force_ratio": fm["local_force_ratio"],
        "shortfall_divisions": shortfall,
        "reserve_divisions": total_reserve,
        "reserve_ratio_actual": round(total_reserve / float(max(1, line_pool_divs)), 2),
        "fronts": fronts,
        "co_belligerents": diplo.get("co_belligerents") or [],
        "guaranteed_by": diplo.get("guaranteed_by") or [],
        "already_at_war": already_at_war,
        "blockers": blockers,
        "warnings": warnings,
        "notes": notes,
        "executed": False,
    }


def plan_front_allocation(
    g,
    target_tag: str,
    tag=None,
    reserve_ratio: float = 0.12,
    min_reserve: int = 4,
    execute: bool = False,
    allow_understrength: bool = True,
) -> Dict[str, Any]:
    """按目标国+保独联军+真实补给上限+强制预备队一次性规划多线兵力（可选落地部署）。"""
    me = mc_hook("_safe_tag", _safe_tag)(g, tag)
    tgt = str(target_tag or "").upper()
    if not tgt:
        return {"ok": False, "error": "missing target_tag"}

    import diplomacy as _dip
    import staff_supply as _ss

    diplo = _dip.war_escalation_forecast(g, tgt, me_tag=me) or {}
    my_divs = _read_division_count(g, me)
    protected_divs = _count_protected_divisions(g, me)
    line_pool_divs = max(0, my_divs - min(my_divs, protected_divs))

    primary_bd = _dip.divisions_on_border(g, tgt, me_tag=me)
    primary_provs = int(primary_bd.get("border_provinces") or 0)
    primary_cur = int(primary_bd.get("divisions_on_border") or 0)
    primary_fb = _ss.front_budget(g, tgt, me) or {}
    primary_cap = float(primary_fb.get("capacity") or max(2.0, primary_provs * 2.5))
    sec_fronts = _build_secondary_fronts(g, me, tgt, diplo, _ss)

    r_ratio = max(0.05, min(0.35, float(reserve_ratio)))
    reserve_target = (
        min(line_pool_divs // 3, max(int(min_reserve), int(round(line_pool_divs * r_ratio))))
        if line_pool_divs >= 6 else 0
    )
    usable = max(0, line_pool_divs - reserve_target)
    sec_need_total = sum(f["recommended_divisions"] for f in sec_fronts)
    primary_cap_int = max(1, int(math.floor(primary_cap))) if primary_provs > 0 else 0
    primary_ideal = (
        min(primary_cap_int, max(primary_provs * 2, int(round(primary_cap_int * 0.9))))
        if primary_provs > 0 else 0
    )
    rem_after_sec = max(0, usable - sec_need_total)
    primary_alloc = min(primary_cap_int, rem_after_sec)
    total_reserve = reserve_target + max(0, rem_after_sec - primary_alloc)

    min_total_required = reserve_target + sec_need_total + min(primary_cap_int, max(primary_provs, 4))
    shortfall = max(0, min_total_required - line_pool_divs)
    fm = _compute_force_metrics(g, tgt, my_divs, diplo, sec_fronts)
    already_at_war, blockers, notes = _split_blockers_and_notes(list(diplo.get("diplomatic_blockers") or []))
    warnings = list(diplo.get("diplomatic_warnings") or [])
    verdict = _evaluate_allocation_verdict(
        me, tgt, my_divs, protected_divs, line_pool_divs, primary_provs, primary_cap_int,
        sec_need_total, reserve_target, shortfall, min_total_required, fm,
        already_at_war, blockers, warnings, notes, sec_fronts,
    )

    fronts = [
        {
            "tag": tgt,
            "role": "primary_offense",
            "border_provinces": primary_provs,
            "current_divisions_on_border": primary_cur,
            "supply_capacity": round(primary_cap, 2),
            "ideal_divisions": primary_ideal,
            "allocated_divisions": primary_alloc,
            "measured_capped_provinces": primary_fb.get("measured_capped_provinces") or [],
        }
    ] + sec_fronts
    out = _build_allocation_result(
        me, tgt, _read_as_of_date(g), verdict, my_divs, protected_divs, line_pool_divs,
        fm, shortfall, total_reserve, fronts, diplo, already_at_war, blockers, warnings, notes,
    )
    if not execute:
        return out
    if verdict == "suicidal" and not allow_understrength:
        out["ok"] = False
        out["blocked_by"] = "suicidal_allocation"
        out["error"] = (
            "拒绝执行部署：当前评估为 suicidal（我方 %d 师 vs 联军 %d 师，缺口 %d 师）。"
            "请先用 hoi4_upgrade_template_preset 提升师质量并扩军，或显式传 allow_understrength=true。"
            % (my_divs, fm["total_enemy"], shortfall)
        )
        return out
    dep_res = _execute_front_deploy(g, me, tgt, sec_fronts, primary_alloc, total_reserve)
    out["executed"] = True
    out["deploy_result"] = dep_res
    out["ok"] = bool(dep_res.get("ok"))
    return out
