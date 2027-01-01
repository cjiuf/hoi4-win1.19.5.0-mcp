# -*- coding: utf-8 -*-
"""军工产线效率平滑换线护栏（P2.3 跨底盘新开线爬坡 vs 同族原地保效率）。"""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from session_state import make_facade_hook as _mk_facade_hook
mc_hook = _mk_facade_hook(("macros", "calling.macros"))
from .presets import (
    _classify_equipment_transition,
    _line_efficiency,
    _read_production_lines,
    _safe_tag,
    _set_line_amount_compat,
)


def _read_idle_military_factories(g, tag: str) -> int:
    """读取当前国家空闲军工工厂数，读取失败时保守返回 0。"""
    if not hasattr(g, "factory_allocation"):
        return 0
    try:
        alloc = g.factory_allocation(tag) or {}
        return max(0, int(alloc.get("military_idle") or 0))
    except Exception:
        return 0


def _plan_smooth_ramp(
    old_fac: int,
    idle_mil: int,
    ramp_factories: Optional[int],
) -> Tuple[int, int, int, int]:
    """计算平滑换线的新线爬坡厂数与老线保留厂数（保证老线至少保留 2 厂）。"""
    want_ramp = int(ramp_factories) if ramp_factories is not None else max(1, min(5, old_fac // 3))
    want_ramp = max(1, min(want_ramp, old_fac + idle_mil))
    from_idle = min(idle_mil, want_ramp)
    from_old = max(0, want_ramp - from_idle)
    if old_fac - from_old < 2:
        from_old = max(0, old_fac - 2)
        want_ramp = max(1, from_idle + from_old)
    return want_ramp, from_idle, from_old, old_fac - from_old


def _build_smooth_plan_info(
    me: str,
    line_index: int,
    old_eq: str,
    target_eq: str,
    trans: Dict[str, Any],
    eff_float: float,
    old_fac: int,
    new_old_fac: int,
    want_ramp: int,
    from_idle: int,
    from_old: int,
    dry_run: bool,
) -> Dict[str, Any]:
    """构造跨底盘平滑爬坡策略的规划与执行结果字典。"""
    return {
        "ok": True,
        "tag": me,
        "line": int(line_index),
        "before": old_eq,
        "requested": target_eq,
        "strategy": "smooth_new_line_ramp",
        "transition": trans,
        "old_line_efficiency": round(eff_float, 4),
        "old_line_efficiency_pct": round(eff_float * 100.0, 2),
        "old_line_factories_before": old_fac,
        "old_line_factories_after": new_old_fac,
        "new_line_ramp_factories": want_ramp,
        "from_idle_factories": from_idle,
        "from_old_line_factories": from_old,
        "smooth_transition": True,
        "dry_run": bool(dry_run),
        "note": (
            "检测到跨底盘/跨代换装(%s -> %s)且原线实时效率高达 %.1f%%，"
            "已启用平滑爬坡护栏：保留原线 %d 厂维持供给，新开产线先拨 %d 厂爬坡"
            % (old_eq, target_eq, eff_float * 100.0, new_old_fac, want_ramp)
        ),
    }


def _resolve_new_line_index(
    g,
    tag: str,
    create_res: Dict[str, Any],
    target_eq: str,
    old_index: int,
) -> Optional[int]:
    """解析刚新建的目标装备产线索引（优先取返回值，缺失时倒序扫描产线表）。"""
    new_idx = create_res.get("line_index")
    if new_idx is None:
        new_idx = create_res.get("line")
    if new_idx is not None:
        return new_idx
    after_lines = _read_production_lines(g, tag, swallow_error=True)
    for ln_a in reversed(after_lines):
        if ln_a.get("equipment") == target_eq and int(ln_a.get("index", -1)) != int(old_index):
            return int(ln_a["index"])
    return None


def _resolve_target_archetype_key(
    g, tag: str, target_eq: str, variant_name=None, variant_handle=None,
) -> str:
    """若调用方传入自定义变体名/句柄，反查其底层 archetype key，避免高效率同底盘换代误判跨底盘。"""
    if not hasattr(g, "_variant_for"):
        return target_eq
    try:
        if variant_name is None and variant_handle is None:
            var, _vh = g._variant_for(target_eq, tag)
        else:
            var, _vh = g._variant_for(
                target_eq, tag, variant_name=variant_name, variant_handle=variant_handle
            )
    except (TypeError, AttributeError, OSError, KeyError, ValueError):
        return target_eq
    if not var:
        return target_eq
    try:
        import offsets as _O
        eq_map = getattr(g, "_eq_by_id", None) or {}
        resolved = eq_map.get(g.p.i32(int(var) + _O.EV_TYPE_ID))
        if resolved:
            return str(resolved)
    except (AttributeError, OSError, KeyError, TypeError, ValueError):
        return target_eq
    return target_eq


def _swap_line_compat(g, line_index: int, target_eq: str, tag: str, dry_run: bool,
                      variant_name=None, variant_handle=None):
    kw = {}
    if variant_name is not None:
        kw["variant_name"] = variant_name
    if variant_handle is not None:
        kw["variant_handle"] = variant_handle
    if kw:
        try:
            return g.set_production_line_equipment(
                int(line_index), target_eq, tag=tag, dry_run=dry_run, **kw
            )
        except TypeError:
            pass
    return g.set_production_line_equipment(int(line_index), target_eq, tag=tag, dry_run=dry_run)


def _execute_smooth_transition(
    g,
    me: str,
    line_index: int,
    target_eq: str,
    plan_info: Dict[str, Any],
    variant_name=None,
    variant_handle=None,
) -> Dict[str, Any]:
    """实机执行平滑换线：先释放老线多余工厂，再开新线并调拨初始爬坡厂数。"""
    from_old = int(plan_info["from_old_line_factories"])
    new_old_fac = int(plan_info["old_line_factories_after"])
    want_ramp = int(plan_info["new_line_ramp_factories"])

    if from_old > 0 and hasattr(g, "set_production_amount"):
        shrink_res = _set_line_amount_compat(g, int(line_index), new_old_fac, me)
        plan_info["shrink_old_line"] = shrink_res
        if isinstance(shrink_res, dict) and not shrink_res.get("ok"):
            plan_info["ok"] = False
            plan_info["error"] = shrink_res.get("error") or "failed to release factories from old line"
            return plan_info

    create_kw = {}
    if variant_name is not None:
        create_kw["variant_name"] = variant_name
    if variant_handle is not None:
        create_kw["variant_handle"] = variant_handle
    if create_kw:
        try:
            create_res = g.create_production_line(target_eq, tag=me, dry_run=False, **create_kw)
        except TypeError:
            create_res = g.create_production_line(target_eq, tag=me, dry_run=False)
    else:
        create_res = g.create_production_line(target_eq, tag=me, dry_run=False)
    plan_info["create_new_line"] = create_res
    if not (isinstance(create_res, dict) and create_res.get("ok")):
        plan_info["ok"] = False
        plan_info["error"] = (create_res or {}).get("error") if isinstance(create_res, dict) else str(create_res)
        return plan_info

    new_idx = _resolve_new_line_index(g, me, create_res, target_eq, int(line_index))
    plan_info["new_line_index"] = new_idx
    if new_idx is not None and want_ramp > 1 and hasattr(g, "set_production_amount"):
        plan_info["ramp_new_line"] = _set_line_amount_compat(g, int(new_idx), want_ramp, me)
    return plan_info


def _apply_in_place_upgrade(
    g,
    me: str,
    line_index: int,
    target_eq: str,
    trans: Dict[str, Any],
    eff_float: Optional[float],
    is_cross: bool,
    high_eff: bool,
    smooth_transition: bool,
    dry_run: bool,
    variant_name=None,
    variant_handle=None,
) -> Dict[str, Any]:
    """原地换装产线装备，并在显式强制跨底盘换高效率线时补充折损警告。"""
    res = _swap_line_compat(
        g, int(line_index), target_eq, me, dry_run,
        variant_name=variant_name, variant_handle=variant_handle,
    )
    if not isinstance(res, dict):
        res = {"ok": bool(res)}
    res = dict(res)
    res["strategy"] = "in_place_upgrade"
    res["transition"] = trans
    res["smooth_transition"] = bool(smooth_transition)
    if eff_float is not None:
        res["old_line_efficiency"] = round(eff_float, 4)
        res["old_line_efficiency_pct"] = round(eff_float * 100.0, 2)
    if is_cross and high_eff and not smooth_transition and eff_float is not None:
        res["efficiency_loss_warning"] = (
            "已强制原地跨底盘换装高效率老线(%.1f%%)，生产效率将大幅回落；"
            "若需保产能请使用 smooth_transition=True" % (eff_float * 100.0)
        )
    return res


def upgrade_production_line(
    g,
    line_index: int,
    equipment: str,
    *,
    tag=None,
    smooth_transition: bool = True,
    efficiency_threshold: float = 0.50,
    ramp_factories: Optional[int] = None,
    dry_run: bool = False,
    variant_name: Optional[str] = None,
    variant_handle=None,
) -> Dict[str, Any]:
    """P2.3 产线效率平滑换线护栏。

    - 同底盘小改 / 同族近代升级 或 旧线实时效率 < efficiency_threshold (50%)：
      原地调用 `set_production_line_equipment` 换装，最大限度保留产线既有生产效率；
    - 跨底盘/跨代换型 且 旧线实时效率 >= 50% 且工厂数 >= 3：
      - 当 `smooth_transition=True` 时，新开产线先拨 `ramp_factories` 厂爬坡并保留老线维持供给；
      - 当 `smooth_transition=False` 时，按调用方显式指令原地换装并返回效率折损提醒。
    """
    me = mc_hook("_safe_tag", _safe_tag)(g, tag)
    target_eq = str(equipment or "").strip()
    if not target_eq:
        return {"ok": False, "tag": me, "error": "equipment is required"}

    all_lines = _read_production_lines(g, me, swallow_error=True)
    cur_line = next((ln for ln in all_lines if int(ln.get("index", -1)) == int(line_index)), None)
    if cur_line is None or (cur_line.get("class") and cur_line.get("class") != "CMilitaryProductionLine"):
        return _swap_line_compat(
            g, int(line_index), target_eq, me, dry_run,
            variant_name=variant_name, variant_handle=variant_handle,
        )

    old_eq = str(cur_line.get("equipment") or "")
    old_fac = int(cur_line.get("factories") or 0)
    eff_float = _line_efficiency(cur_line)

    classify_fn = mc_hook("_classify_equipment_transition", _classify_equipment_transition)
    target_arch = _resolve_target_archetype_key(
        g, me, target_eq, variant_name=variant_name, variant_handle=variant_handle,
    )
    trans = classify_fn(old_eq, target_arch)
    is_cross = trans["kind"] in ("cross_chassis", "cross_generation")
    high_eff = eff_float is not None and eff_float >= float(efficiency_threshold)

    if is_cross and high_eff and old_fac >= 3 and smooth_transition:
        idle_mil = _read_idle_military_factories(g, me)
        want_ramp, from_idle, from_old, new_old_fac = _plan_smooth_ramp(old_fac, idle_mil, ramp_factories)
        plan_info = _build_smooth_plan_info(
            me, int(line_index), old_eq, target_eq, trans, float(eff_float),
            old_fac, new_old_fac, want_ramp, from_idle, from_old, dry_run,
        )
        if dry_run:
            return plan_info
        return _execute_smooth_transition(
            g, me, int(line_index), target_eq, plan_info,
            variant_name=variant_name, variant_handle=variant_handle,
        )

    return _apply_in_place_upgrade(
        g, me, int(line_index), target_eq, trans, eff_float,
        is_cross, high_eff, smooth_transition, dry_run,
        variant_name=variant_name, variant_handle=variant_handle,
    )
