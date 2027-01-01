# -*- coding: utf-8 -*-
"""军工产线全盘配平宏（需求估算、超储回收、缺口加权、效率护栏与先缩后扩落盘）。"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Set, Tuple

from session_state import make_facade_hook as _mk_facade_hook
mc_hook = _mk_facade_hook(("macros", "calling.macros"))
from .presets import (
    _line_efficiency,
    _normalize_extra_demand,
    _prod_family,
    _read_division_count,
    _read_production_lines,
    _read_stockpile_totals,
    _safe_tag,
    _set_line_amount_compat,
    _sum_stockpile_by_family,
)

_DEFAULT_DEPRIORITIZE = ("tac_bomber", "strategic_bomber", "heavy_fighter")
_DEFAULT_PB_RATIOS = {"inf": 0.22, "art": 0.20, "support": 0.10, "aa": 0.06, "armor": 0.18, "air": 0.24}
_SURPLUS_RIFLE_RATIOS = {"inf": 0.12, "art": 0.24, "support": 0.11, "aa": 0.07, "armor": 0.22, "air": 0.24}


def _surplus_ratio_of(sinfo: Optional[Dict[str, Any]]) -> float:
    """兼容 equipmeta 返回的 `ratio` 与 `surplus_ratio` 两种超储倍率字段。"""
    if not sinfo:
        return 0.0
    val = sinfo.get("ratio") if sinfo.get("ratio") is not None else sinfo.get("surplus_ratio")
    return float(val or 0.0)


def _read_factory_budget(g, me: str, mil_lines: List[Dict[str, Any]]) -> Tuple[int, int]:
    """读取精确可用军工总数与当前空闲军工数。"""
    alloc: Dict[str, Any] = {}
    if hasattr(g, "factory_allocation"):
        try:
            alloc = g.factory_allocation(me) or {}
        except Exception:
            alloc = {}
    used_now = sum(int(ln.get("factories") or 0) for ln in mil_lines)
    if isinstance(alloc, dict) and alloc.get("military_available") is not None:
        total_mil = int(alloc["military_available"])
        idle_now = int(alloc.get("military_idle") or max(0, total_mil - used_now))
        return total_mil, idle_now
    try:
        total_mil = int(g.country(me).military_factories)
    except Exception:
        total_mil = used_now
    return total_mil, max(0, total_mil - used_now)


def _load_surplus_and_rules(
    all_lines: List[Dict[str, Any]],
    st_tot: Dict[str, float],
    total_mil: int,
    divs_n: int,
    me: str,
) -> Tuple[Dict[int, Dict[str, Any]], Tuple[str, ...], float, Dict[str, float]]:
    """载入 equipmeta 超储产线诊断与国别剧本的军工配平规则。"""
    surplus_by_line: Dict[int, Dict[str, Any]] = {}
    try:
        import equipmeta as _em

        for sr in _em.compute_surplus_lines(all_lines, st_tot, total_mil, divs_n) or []:
            if "line" in sr:
                surplus_by_line[int(sr["line"])] = sr
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('macros_sub.production_rebalance._load_surplus_and_rules', _diag_e)

    deprioritize = _DEFAULT_DEPRIORITIZE
    rifle_soft_cap = 20000.0
    try:
        import playbooks as _pbk

        rules = (_pbk.get_playbook(me) or {}).get("production_rules") or {}
        if rules.get("deprioritize_equipment"):
            deprioritize = tuple(rules["deprioritize_equipment"])
        if rules.get("rifle_stockpile_soft_cap"):
            rifle_soft_cap = float(rules["rifle_stockpile_soft_cap"])
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('macros_sub.production_rebalance._load_surplus_and_rules', _diag_e)
    return surplus_by_line, deprioritize, rifle_soft_cap, dict(_DEFAULT_PB_RATIOS)


def _compute_ratios_and_urgency(
    fam_stock: Dict[str, float],
    surplus_by_line: Dict[int, Dict[str, Any]],
    mil_lines: List[Dict[str, Any]],
    divs_eff: int,
    rifle_soft_cap: float,
    pb_ratios: Dict[str, float],
    target_ratios: Optional[Dict[str, float]],
    ext_dem: Dict[str, float],
) -> Tuple[bool, Dict[str, float], Dict[str, float], List[str]]:
    """判定步枪是否超储、确定各族基准权重，并按库存+外部缺口计算紧急加权。"""
    prod_family_fn = mc_hook("_prod_family", _prod_family)
    rifles_now = fam_stock.get("inf", 0.0)
    inf_line_surplus = any(prod_family_fn(sr.get("equipment")) == "inf" for sr in surplus_by_line.values())
    rifle_surplus = (rifles_now >= max(rifle_soft_cap, divs_eff * 150.0)) or inf_line_surplus

    if target_ratios:
        ratios = {str(k).lower(): float(v) for k, v in target_ratios.items() if float(v) >= 0}
    elif rifle_surplus:
        ratios = dict(_SURPLUS_RIFLE_RATIOS)
    else:
        ratios = dict(pb_ratios)

    safe_floor = {
        "inf": max(3000.0, divs_eff * 40.0),
        "art": max(400.0, divs_eff * 14.0),
        "support": max(350.0, divs_eff * 10.0),
        "aa": max(150.0, divs_eff * 4.0),
        "armor": max(200.0, divs_eff * 5.0),
    }
    urgency: Dict[str, float] = {}
    missing_line_warnings: List[str] = []
    present_fams = {prod_family_fn(ln.get("equipment")) for ln in mil_lines}

    for fam in ("inf", "art", "support", "aa", "armor"):
        cur_s = fam_stock.get(fam, 0.0)
        want_s = safe_floor[fam] + ext_dem.get(fam, 0.0)
        gap = max(0.0, want_s - cur_s)
        if gap > 0:
            ratio_gap = gap / max(safe_floor[fam], 1.0)
            urgency[fam] = min(2.2, 1.0 + 0.55 * math.log1p(ratio_gap))
            if fam not in present_fams and (ext_dem.get(fam, 0.0) > 0 or fam in ("inf", "art", "support")):
                missing_line_warnings.append(
                    "缺口家族 %s（缺口约 %.0f）当前无对应军工产线，建议用 hoi4_add_production_line 开线"
                    % (fam, gap)
                )
        elif fam == "inf" and rifle_surplus:
            urgency[fam] = 0.55
        else:
            urgency[fam] = 1.0
    return rifle_surplus, ratios, urgency, missing_line_warnings


def _build_line_meta(
    mil_lines: List[Dict[str, Any]],
    deprioritize: Tuple[str, ...],
    surplus_by_line: Dict[int, Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[int, int], int]:
    """构造军工产线元数据，并先将低优先轰炸机等产线封顶至 <= 1 厂。"""
    prod_family_fn = mc_hook("_prod_family", _prod_family)
    line_meta: List[Dict[str, Any]] = []
    active_lines: List[Dict[str, Any]] = []
    target_map: Dict[int, int] = {}
    fixed_budget = 0

    for ln in mil_lines:
        idx = int(ln["index"])
        eq = str(ln.get("equipment") or "")
        cur_f = int(ln.get("factories") or 0)
        is_depr = any(w in eq.lower() for w in deprioritize)
        meta = {
            "line": idx,
            "equipment": eq,
            "family": prod_family_fn(eq),
            "before": cur_f,
            "efficiency": _line_efficiency(ln),
            "deprioritized": is_depr,
            "surplus_info": surplus_by_line.get(idx),
        }
        line_meta.append(meta)
        if is_depr:
            tf = min(cur_f, 1) if cur_f > 0 else 0
            target_map[idx] = tf
            fixed_budget += tf
        else:
            active_lines.append(meta)
    return line_meta, active_lines, target_map, fixed_budget


def _line_family_subweight(fam: str, equipment: str) -> float:
    """计算同族内部单条产线的相对子权重（空军族内向主战制空战斗机倾斜）。"""
    if fam != "air":
        return 1.0
    eq_l = str(equipment or "").lower()
    if "fighter" in eq_l and "heavy_fighter" not in eq_l:
        return 2.4
    if "cas" in eq_l:
        return 1.0
    return 0.6


def _distribute_by_largest_remainder(weights: List[Tuple[int, float]], rem_pool: int) -> Dict[int, int]:
    """按最大余数法将剩余军工严格守恒分配至各活跃产线。"""
    w_sum = sum(w for _, w in weights) or 1.0
    exact_extra = [(idx, rem_pool * (w / w_sum)) for idx, w in weights]
    floored = {idx: int(math.floor(val)) for idx, val in exact_extra}
    leftover = rem_pool - sum(floored.values())
    remainders = sorted([(val - floored[idx], idx) for idx, val in exact_extra], reverse=True)
    for _, idx in remainders[: max(0, leftover)]:
        floored[idx] += 1
    return floored


def _allocate_active_pool(
    active_lines: List[Dict[str, Any]],
    pool: int,
    min_fl: int,
    ratios: Dict[str, float],
    urgency: Dict[str, float],
    target_ratios: Optional[Dict[str, float]],
    total_mil: int,
    target_map: Dict[int, int],
) -> int:
    """为全部活跃产线分配保底厂数与按权重最大余数法摊派的剩余军工，返回实际保底值。"""
    eff_min = min_fl if pool >= len(active_lines) * min_fl else (1 if pool >= len(active_lines) else 0)
    for m in active_lines:
        target_map[m["line"]] = eff_min
    rem_pool = pool - eff_min * len(active_lines)

    fam_subweight_sum: Dict[str, float] = {}
    line_subweight: Dict[int, float] = {}
    for m in active_lines:
        sw = _line_family_subweight(m["family"], m.get("equipment", ""))
        line_subweight[m["line"]] = sw
        fam_subweight_sum[m["family"]] = fam_subweight_sum.get(m["family"], 0.0) + sw

    weights: List[Tuple[int, float]] = []
    for m in active_lines:
        fam = m["family"]
        base_w = ratios.get(fam, 0.06)
        if fam == "air" and not target_ratios and total_mil >= 40:
            base_w = max(base_w, 0.28)
        share = line_subweight[m["line"]] / max(0.01, fam_subweight_sum.get(fam, 1.0))
        w = base_w * urgency.get(fam, 1.0) * share
        if m["surplus_info"] and _surplus_ratio_of(m["surplus_info"]) >= 2.0:
            w *= 0.45
        weights.append((m["line"], max(0.01, w)))

    for idx, add_n in _distribute_by_largest_remainder(weights, rem_pool).items():
        target_map[idx] += add_n
    return eff_min


def _reclaim_protected_delta(
    active_lines: List[Dict[str, Any]],
    target_map: Dict[int, int],
    eff_min: int,
    protected_lines: Set[int],
    protected_delta: int,
) -> None:
    """从增长最多的非保护活跃线回扣受保护厂数，保证总厂数 100% 守恒 <= pool。"""
    grow_cands = sorted(
        [
            m for m in active_lines
            if m["line"] not in protected_lines and target_map[m["line"]] > max(eff_min, m["before"])
        ],
        key=lambda x: -(target_map[x["line"]] - x["before"]),
    )
    rem_d = protected_delta
    while rem_d > 0 and grow_cands:
        progressed = False
        for gc in grow_cands:
            if rem_d <= 0:
                break
            li = gc["line"]
            if target_map[li] > max(eff_min, gc["before"]):
                target_map[li] -= 1
                rem_d -= 1
                progressed = True
        if not progressed:
            break


def _apply_efficiency_guards(
    active_lines: List[Dict[str, Any]],
    target_map: Dict[int, int],
    eff_min: int,
    rifle_surplus: bool,
) -> List[Dict[str, Any]]:
    """P2.3 平滑效率护栏：保护非超储且效率 >= 65% 的大厂产线单次降幅不超过 40%。"""
    efficiency_guards: List[Dict[str, Any]] = []
    protected_delta = 0
    protected_lines: Set[int] = set()
    for m in active_lines:
        idx = m["line"]
        bf = m["before"]
        af = int(target_map[idx])
        eff_m = m.get("efficiency")
        if (
            bf >= 5
            and af < bf
            and eff_m is not None
            and eff_m >= 0.65
            and not m["surplus_info"]
            and not (m["family"] == "inf" and rifle_surplus)
        ):
            floor_keep = int(math.ceil(bf * 0.60))
            if af < floor_keep:
                saved = floor_keep - af
                target_map[idx] = floor_keep
                protected_delta += saved
                protected_lines.add(idx)
                efficiency_guards.append({
                    "line": idx,
                    "equipment": m["equipment"],
                    "efficiency_pct": round(eff_m * 100.0, 2),
                    "raw_target": af,
                    "guarded_target": floor_keep,
                    "saved_factories": saved,
                })
    if protected_delta > 0:
        _reclaim_protected_delta(active_lines, target_map, eff_min, protected_lines, protected_delta)
    return efficiency_guards


def _describe_line_change_reason(
    m: Dict[str, Any],
    af: int,
    bf: int,
    rifle_surplus: bool,
    rifles_now: float,
    ext_dem: Dict[str, float],
    urgency: Dict[str, float],
    fam_stock: Dict[str, float],
) -> str:
    """生成单条产线增减工厂的可读中文原因说明。"""
    if m["deprioritized"] and af < bf:
        return "压减低优先轰炸机"
    if m["surplus_info"] and af < bf:
        return "超储线挪厂(库存率%.1fx)" % _surplus_ratio_of(m["surplus_info"])
    if m["family"] == "inf" and rifle_surplus and af < bf:
        return "步枪库存%.0f超储抽厂" % rifles_now
    if ext_dem.get(m["family"], 0) > 0 and af > bf:
        return "补新编制缺口(+%.0f)" % ext_dem[m["family"]]
    if urgency.get(m["family"], 1.0) > 1.05 and af > bf:
        return "补紧缺库存(当前%.0f)" % fam_stock.get(m["family"], 0.0)
    return "按军工比例配平"


def _build_and_apply_plan(
    g,
    me: str,
    line_meta: List[Dict[str, Any]],
    target_map: Dict[int, int],
    rifle_surplus: bool,
    rifles_now: float,
    ext_dem: Dict[str, float],
    urgency: Dict[str, float],
    fam_stock: Dict[str, float],
    dry_run: bool,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int, int]:
    """汇总先缩后扩的变更计划，并在非 dry_run 时依次落盘执行。"""
    changes: List[Dict[str, Any]] = []
    for m in line_meta:
        idx, bf, af = m["line"], m["before"], int(target_map[m["line"]])
        if af == bf:
            continue
        reason = _describe_line_change_reason(
            m, af, bf, rifle_surplus, rifles_now, ext_dem, urgency, fam_stock
        )
        changes.append({
            "line": idx,
            "equipment": m["equipment"],
            "family": m["family"],
            "before": bf,
            "target": af,
            "delta": af - bf,
            "efficiency_pct": round(m["efficiency"] * 100.0, 2) if m.get("efficiency") is not None else None,
            "reason": reason,
        })

    shrinks = sorted([c for c in changes if c["delta"] < 0], key=lambda x: x["delta"])
    grows = sorted([c for c in changes if c["delta"] > 0], key=lambda x: -x["delta"])
    ordered_plan = shrinks + grows

    applied: List[Dict[str, Any]] = []
    if not dry_run and ordered_plan:
        for ch in ordered_plan:
            r = _set_line_amount_compat(g, ch["line"], ch["target"], me)
            applied.append({
                "line": ch["line"],
                "equipment": ch["equipment"],
                "before": ch["before"],
                "target": ch["target"],
                "after": r.get("after"),
                "ok": bool(r.get("ok")),
                "note": r.get("note") or r.get("error") or "",
            })

    reclaimed_planned = sum(-c["delta"] for c in shrinks)
    allocated_planned = sum(c["delta"] for c in grows)
    return ordered_plan, applied, reclaimed_planned, allocated_planned


def rebalance_production(
    g,
    tag=None,
    dry_run: bool = False,
    target_ratios: Optional[Dict[str, float]] = None,
    extra_demand: Optional[Dict[str, float]] = None,
    min_factories_per_line: int = 1,
    smooth_transition: bool = True,
) -> Dict[str, Any]:
    """按库存缺口 + 编制需求 + 老手目标比例自动重平衡全部军工产线。"""
    me = mc_hook("_safe_tag", _safe_tag)(g, tag)
    all_lines = _read_production_lines(g, me, swallow_error=False)
    mil_lines = [ln for ln in all_lines if ln.get("class") == "CMilitaryProductionLine"]
    if not mil_lines:
        return {"ok": False, "tag": me, "error": "no military production lines found"}

    total_mil, idle_now = _read_factory_budget(g, me, mil_lines)
    st_tot = _read_stockpile_totals(g, me)
    fam_stock = mc_hook("_sum_stockpile_by_family", _sum_stockpile_by_family)(st_tot)
    divs_n = _read_division_count(g, me)
    divs_eff = max(divs_n, 24)

    surplus_by_line, deprioritize, rifle_soft_cap, pb_ratios = _load_surplus_and_rules(
        all_lines, st_tot, total_mil, divs_n, me
    )
    ext_dem = mc_hook("_normalize_extra_demand", _normalize_extra_demand)(extra_demand)
    rifle_surplus, ratios, urgency, missing_line_warnings = _compute_ratios_and_urgency(
        fam_stock, surplus_by_line, mil_lines, divs_eff, rifle_soft_cap, pb_ratios, target_ratios, ext_dem
    )

    line_meta, active_lines, target_map, fixed_budget = _build_line_meta(mil_lines, deprioritize, surplus_by_line)
    pool = max(0, total_mil - fixed_budget)
    if not active_lines:
        return {
            "ok": True,
            "tag": me,
            "dry_run": dry_run,
            "total_military_factories": total_mil,
            "idle_before": idle_now,
            "changes": [],
            "note": "only deprioritized lines present",
        }

    eff_min = _allocate_active_pool(
        active_lines, pool, max(0, int(min_factories_per_line)),
        ratios, urgency, target_ratios, total_mil, target_map,
    )
    efficiency_guards = (
        _apply_efficiency_guards(active_lines, target_map, eff_min, rifle_surplus)
        if smooth_transition else []
    )
    ordered_plan, applied, reclaimed_planned, allocated_planned = _build_and_apply_plan(
        g, me, line_meta, target_map, rifle_surplus, fam_stock.get("inf", 0.0),
        ext_dem, urgency, fam_stock, dry_run,
    )

    return {
        "ok": True if dry_run or not ordered_plan else all(a.get("ok") for a in applied),
        "tag": me,
        "dry_run": bool(dry_run),
        "total_military_factories": total_mil,
        "idle_before": idle_now,
        "rifle_surplus_detected": rifle_surplus,
        "stockpile_by_family": {k: round(v, 1) for k, v in sorted(fam_stock.items())},
        "extra_demand_by_family": {k: round(v, 1) for k, v in sorted(ext_dem.items())},
        "reclaimed_factories": reclaimed_planned,
        "allocated_factories": allocated_planned,
        "smooth_transition": bool(smooth_transition),
        "efficiency_guards": efficiency_guards,
        "plan": ordered_plan,
        "applied": applied,
        "warnings": missing_line_warnings,
    }
