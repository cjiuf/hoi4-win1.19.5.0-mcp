# -*- coding: utf-8 -*-
"""全局态势总览分段拼装辅助模块：工厂口径校准、轻量候选块、师数原子同步与总览子块构建。"""
from __future__ import annotations

import time as _time

from ._shared import CO_ARMIES, _arr


# ------------------------------------------------------------------ 统一工厂口径


def read_engine_factory_allocation(g, tag):
    """安全读取 factory_allocation(tag)，仅在来源为引擎 CProductionStatus 时返回。"""
    if not hasattr(g, "factory_allocation"):
        return None
    try:
        alloc = g.factory_allocation(tag)
    except Exception:
        return None
    if isinstance(alloc, dict) and alloc.get("source") == "engine_production_status":
        return alloc
    return None


def build_engine_factory_counts(alloc, summary, raw_mil, raw_dock):
    """将引擎 CProductionStatus 校准字典整理为统一工厂口径结构。"""
    raw_civ = int((summary or {}).get("civilian_factories") or 0)
    civ_eff = alloc.get("civilian_total_effective")
    if civ_eff is None:
        civ_eff = alloc.get("civilian_factories")
    if civ_eff is None:
        civ_eff = raw_civ
    civ_raw_val = alloc.get("civilian_raw_buildings")
    return {
        "source": "engine_production_status",
        "civ_total": int(civ_eff),
        "civ_raw": int(civ_raw_val if civ_raw_val is not None else raw_civ),
        "mil_total": int(alloc.get("military_available") or 0),
        "mil_raw": int(alloc.get("military_raw_buildings") or raw_mil),
        "mil_used": int(alloc.get("military_used") or 0),
        "mil_free": int(alloc.get("military_idle") or 0),
        "dock_total": int(alloc.get("naval_available") or 0),
        "dock_raw": int(alloc.get("naval_raw_buildings") or raw_dock),
        "dock_used": int(alloc.get("naval_used") or 0),
        "dock_free": int(alloc.get("naval_idle") or 0),
    }


def compute_factory_counts(g, tag, summary, lines):
    """统一权威工厂口径：优先使用引擎校准结果，离线或 mock 场景平滑回退。"""
    raw_mil = int((summary or {}).get("military_factories") or 0)
    raw_dock = int((summary or {}).get("naval_dockyards") or 0)
    alloc = read_engine_factory_allocation(g, tag)
    if alloc is not None:
        return build_engine_factory_counts(alloc, summary, raw_mil, raw_dock)
    used_mil_l = sum(
        int(row.get("factories") or 0)
        for row in (lines or ())
        if row.get("class") == "CMilitaryProductionLine"
    )
    used_dock_l = sum(
        int(row.get("factories") or 0)
        for row in (lines or ())
        if row.get("class") == "CNavalProductionLine"
    )
    raw_civ = int((summary or {}).get("civilian_factories") or 0)
    return {
        "source": "summary_fallback",
        "civ_total": raw_civ,
        "civ_raw": raw_civ,
        "mil_total": raw_mil,
        "mil_raw": raw_mil,
        "mil_used": used_mil_l,
        "mil_free": max(0, raw_mil - used_mil_l),
        "dock_total": raw_dock,
        "dock_raw": raw_dock,
        "dock_used": used_dock_l,
        "dock_free": max(0, raw_dock - used_dock_l),
    }


# ------------------------------------------------------------------ 轻量候选块


def collect_empty_research_slots(g, tag, slots=None):
    """提取空置或已完成的科研槽索引列表，读取异常时降级为空列表。"""
    try:
        rows = slots if slots is not None else g.research_slots(tag)
        return [s["slot"] for s in rows if not s.get("slot_busy") or s.get("slot_done")]
    except Exception:
        return []


def collect_mil_lines_preview(lines):
    """提取前 8 条军工产线的轻量摘要，读取异常时降级为空列表。"""
    try:
        return [
            {
                "line_index": row["index"],
                "equipment": row.get("equipment"),
                "factories": row.get("factories"),
            }
            for row in lines
            if row.get("class") == "CMilitaryProductionLine"
        ][:8]
    except Exception:
        return []


def filter_mine_decisions(g, tag, mine_rows):
    """在字段裁剪前复用 decisions_filter 过滤未运行的计时任务。"""
    try:
        from decisions_filter import filter_visible_decisions
        return filter_visible_decisions(g, tag, mine_rows)
    except Exception:
        return mine_rows


def collect_decision_candidates(g, tag, dec_rows=None):
    """整理本国可见决议候选块；异常时回退为空可用决议列表。"""
    try:
        raw_rows = (
            dec_rows if dec_rows is not None else g.decisions(tag, "visible", rich=True)
        ) or []
        mine_rows = [d for d in raw_rows if isinstance(d, dict) and d.get("mine", True)]
        mine_rows = filter_mine_decisions(g, tag, mine_rows)
        available = [
            {
                "key": d["key"],
                "title": d.get("title"),
                "cost_pp": d.get("cost_pp"),
                "days": d.get("days_remove") or d.get("days_mission_timeout"),
                "category": d.get("category"),
                "mine": d.get("mine", True),
                "list": d.get("list"),
                "trigger_unverified": bool(d.get("trigger_unverified")),
            }
            for d in mine_rows
        ][:12]
        return {
            "available_decisions": available,
            "available_decisions_total": len(mine_rows),
            "available_decisions_note": (
                "merged from missions(+0x88) + ordinary(+0x10) + targeted(+0xD0); "
                "trigger_unverified=true means visible trigger could not be fully evaluated"
            ),
        }
    except Exception:
        return {"available_decisions": []}


def build_light_candidates(g, tag, lines, dec_rows=None, _slots=None):
    """构建轻量候选块：不含耗时的国策排行与完整科技树扫描。"""
    out = {
        "empty_research_slots": collect_empty_research_slots(g, tag, _slots),
        "production_lines": collect_mil_lines_preview(lines),
    }
    out.update(collect_decision_candidates(g, tag, dec_rows))
    out["note"] = (
        "heavy blocks (focus ranking / tech list / build states / ideas) "
        "moved to hoi4_selectable_focuses, hoi4_research_available, "
        "hoi4_states_detail and hoi4_advisors"
    )
    return out


# ------------------------------------------------------------------ 总览子块与原子同步


def record_overview_hb(g, tag, hb_box):
    """将本次 overview 计算得到的战略体检结果缓存到实例，供回合简报复用。"""
    val = hb_box.get("value")
    if not val:
        return
    try:
        g._last_overview_hb = (tag, _time.monotonic(), val)
    except Exception:
        return


def invalidate_unassigned_read_scope(g):
    """总师数在读取窗口内变化时，失效 read_scope 中的未编师缓存条目。"""
    try:
        rs = getattr(g, "_read_scope", None)
        if not isinstance(rs, dict):
            return
        for rk in list(rs.keys()):
            if isinstance(rk, tuple) and rk and rk[0] == "unassigned_divisions":
                rs.pop(rk, None)
    except Exception:
        return


def sync_army_summary(g, c):
    """同步读取总师数与未编师数；若期间新师落地导致长度变化则立刻重读防撕裂。"""
    armies_n = len(_arr(g.p, c.ptr, CO_ARMIES))
    unassigned_list = g.unassigned_divisions(c.tag)
    armies_n_after = len(_arr(g.p, c.ptr, CO_ARMIES))
    if armies_n_after != armies_n:
        armies_n = armies_n_after
        invalidate_unassigned_read_scope(g)
        unassigned_list = g.unassigned_divisions(c.tag)
    return {
        "total_divisions": armies_n,
        "unassigned_divisions": len(unassigned_list),
    }


def build_focus_block(cur, tree):
    """拼装 overview 的国策状态摘要块。"""
    block = {
        "current": cur["key"] if cur else None,
        "name": cur["name"] if cur else None,
        "tree_size": len(tree),
    }
    if not cur:
        return block
    for key in ("progress", "days_done", "cost_days", "days_left", "percent"):
        if key in cur:
            block[key] = cur[key]
    return block


def build_factories_block(fcounts, summary, cons):
    """拼装 overview 的工厂与建造队列口径汇总块。"""
    return {
        "civ_total": fcounts.get("civ_total", summary.get("civilian_factories")),
        "civ_raw_buildings": fcounts.get("civ_raw", summary.get("civilian_factories")),
        "mil_total": fcounts["mil_total"],
        "mil_raw_buildings": fcounts["mil_raw"],
        "mil_used": fcounts["mil_used"],
        "mil_free": fcounts["mil_free"],
        "dock_total": fcounts["dock_total"],
        "dock_raw_buildings": fcounts["dock_raw"],
        "dock_used": fcounts["dock_used"],
        "dock_free": fcounts["dock_free"],
        "factory_source": fcounts["source"],
        "construction_queue_len": len(cons),
    }
