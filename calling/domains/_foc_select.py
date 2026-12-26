# -*- coding: utf-8 -*-
"""可点国策筛选、史实/雪球/攻略启发式评分、引擎 CanExecute 探针与回执组装子模块。"""
from __future__ import annotations

import sys
import time as _time

from ._foc_scripts import matched_mutex_keys, unmet_prereq_groups
from ._shared import (
    CO_ARMIES,
    CO_FOCUS_PROGRESS,
    FP_COMPLETED,
    FP_CURRENT,
    NF_KEY,
    NF_NAME,
    _arr,
    item_name,
)

# 静态元数据奖励标记到基础分层得分的顺序分派表
_META_SCORE_RULES = (
    (("research_slot",), 300, "A_research_slot", "奖励额外科研槽"),
    (("annex", "wargoal"), 300, "A_annex", "政治吞并/宣战目标"),
    (("industry",), 150, "B_industry", "工业主线（民工/军工）"),
    (("air_naval",), 0, "C_air_naval", "空军/海军支线，默认排后"),
)


def _empty_selectable_result():
    """国家无国策进度对象时返回空的可选国策结构。"""
    return {
        "recommended": None,
        "recommended_reason": "",
        "count": 0,
        "selectable": [],
        "focuses": [],
        "blocked": [],
    }


def _read_completed_set(p, prog, arr_fn, name_fn):
    """读取国家已完成国策的 key 集合。"""
    completed = set()
    for f in arr_fn(p, prog, FP_COMPLETED):
        k = name_fn(p, f + NF_KEY)
        if k:
            completed.add(k)
    return completed


def _load_blacklist(tag, allow_civil_war):
    """加载国家国策警示/黑名单（默认 allow_civil_war=True 仅作提示，不再隐藏合法可选国策）。"""
    try:
        import playbooks
        blacklist = set(playbooks.blacklist(tag))
    except Exception:
        blacklist = set()
    if tag == "GER":
        blacklist |= {"GER_oppose_hitler", "GER_oppose_hitler_ww"}
    return blacklist


def _safe_current_year(g):
    """安全读取当前游戏年份，读取失败返回 0。"""
    try:
        return int(g.date().get("year") or 0)
    except Exception:
        return 0


def _safe_at_war(g, tag):
    """安全查询国家当前是否处于战争状态，失败时保守返回 False。"""
    try:
        import combat as _cb
        return bool(_cb.at_war(g, tag))
    except Exception:
        return False


def _safe_playbook_scores(tag, yr, my_divs, at_war):
    """安全读取攻略时间轴国策加分表，失败时返回空字典。"""
    try:
        import playbooks as _pb
        return _pb.focus_scores(tag, yr, my_divs, at_war)
    except Exception:
        return {}


def _build_selection_context(g, c, allow_civil_war, arr_fn, use_playbook=False):
    """汇总筛选与排序阶段所需的黑名单、脚本元数据、师数、年份、战时状态与可选攻略分。"""
    import focusplan
    data = focusplan.load()
    meta = data.get("focuses", {})
    plan = data.get("plans", {}).get(c.tag, [])
    plan_pos = {k: i for i, k in enumerate(plan)}
    my_divs = len(arr_fn(g.p, c.ptr, CO_ARMIES))
    yr = _safe_current_year(g)
    at_war = _safe_at_war(g, c.tag)
    caution_set = _load_blacklist(c.tag, allow_civil_war)
    return {
        "allow_civil_war": bool(allow_civil_war),
        "use_playbook": bool(use_playbook),
        "blacklist": set() if allow_civil_war else caution_set,
        "caution_set": caution_set,
        "meta": meta,
        "plan_pos": plan_pos,
        "my_divs": my_divs,
        "yr": yr,
        "at_war": at_war,
        "pb_scores": _safe_playbook_scores(c.tag, yr, my_divs, at_war) if use_playbook else {},
    }


def _passes_prereq_and_mutex(g, f, key, completed, meta):
    """校验国策是否满足全部前置条件且未与已完成国策互斥。"""
    if sys.platform == "win32":
        # PE 构建下 CNationalFocus 不暴露前置/互斥指针数组，统一以 focusplan 静态解析为准。
        entry = meta.get(key) or {}
        if unmet_prereq_groups(entry, completed):
            return False
        return not matched_mutex_keys(entry, completed)
    for group in g._focus_prereq_groups(f):
        if group and not any(item in completed for item in group):
            return False
    return not any(item in completed for item in g._focus_mutex_keys(f))


def _score_base_focus(key, meta_entry, plan_pos):
    """依据史实 AI 计划顺位与静态奖励标记计算基础分数与分层。"""
    if key in plan_pos:
        pos = plan_pos[key]
        return 1000 - min(pos, 100), "S_historical", "历史主线优先顺位 #%d" % (pos + 1)
    for flags, score, tier, reason in _META_SCORE_RULES:
        if any(meta_entry.get(flag) for flag in flags):
            return score, tier, reason
    return 0, "D_other", ""


def _score_ger_snowball(key, sb_rule, my_divs, yr, at_war):
    """评估德国吞并雪球主线门槛；被和平/年份/师数条件拦截时返回阻塞说明。"""
    sb_score, min_d, min_y, need_peace = sb_rule
    # 1.19.5 Gotterdammerung 中 GER_anschluss 真实条件为 has_war=no + 对奥陆军实力比，
    # 和平期且年份达标时不再因旧版 54 师静态门槛隐藏，交由引擎探针实测。
    if need_peace and at_war:
        return None, (
            "%s (blocked: requires has_war=no, currently at_war=True; divs=%d, year=%d)"
            % (key, my_divs, yr)
        )
    if yr < min_y:
        return None, (
            "%s (wait: year %d/%d, divs=%d, at_war=%s)"
            % (key, yr, min_y, my_divs, at_war)
        )
    if key != "GER_anschluss" and my_divs < min_d:
        return None, (
            "%s (wait: divs %d/%d, year %d/%d, at_war=%s)"
            % (key, my_divs, min_d, yr, min_y, at_war)
        )
    if key == "GER_anschluss" and my_divs < min_d:
        reason = (
            "德国史实吞并雪球核心主线（divs=%d；1.19.5 Gotterdammerung 使用 "
            "has_war=no + 对奥陆军实力比而非固定 54 师，须过引擎 available 条件）"
            % my_divs
        )
    else:
        reason = (
            "德国史实吞并雪球核心主线（启发式顺位，divs=%d；实际能否启动须过引擎 available 条件）"
            % my_divs
        )
    return (sb_score, "S0_snowball", reason), None


def _apply_ger_overrides(g, key, base_score, ctx):
    """应用德国专属雪球、开局置顶与低优填充覆写；若被拦则返回阻塞文案。"""
    sb = g.GER_SNOWBALL_CHAIN.get(key)
    if sb:
        return _score_ger_snowball(
            key, sb, ctx["my_divs"], ctx["yr"], ctx["at_war"]
        )
    if key in g.GER_OPENING_TOP:
        return (
            g.GER_OPENING_TOP[key], "S0_opening", "德国开局核心工业/政治主线"
        ), None
    if key in g.GER_LOW_PRIORITY:
        return (
            g.GER_LOW_PRIORITY[key], "Z_filler", "可重复填充国策，让位给吞并链"
        ), None
    return base_score, None


def _apply_ger_and_playbook_overrides(g, tag, key, base_score, ctx):
    """按需应用德国史实雪球与老手攻略时间轴加分（仅 use_playbook=True 时生效，避免绑死强 LLM 路线）。"""
    scored = base_score
    if ctx.get("use_playbook") and tag == "GER":
        scored, block_msg = _apply_ger_overrides(g, key, scored, ctx)
        if block_msg is not None:
            return None, block_msg
    score, tier, reason = scored
    pb_scores = ctx["pb_scores"]
    if key in pb_scores and pb_scores[key] > score:
        return (pb_scores[key], "S0_playbook", "老手攻略时间轴"), None
    return (score, tier, reason), None


def _resolve_focus_display_name(g, tag, f, name_fn):
    """读取国策显示名，并在含占位符时尝试通过本地化引擎解析中文文本。"""
    fname = name_fn(g.p, f + NF_NAME)
    if not (fname and ("[" in fname or "$" in fname)):
        return fname
    try:
        import events_win as _ew_foc
        return _ew_foc.resolve_loc_text(fname, lang="zh", g=g, root_tag=tag)
    except Exception:
        return fname


def _evaluate_candidate_focus(g, c, f, completed, current, ctx, name_fn):
    """评估单条国策节点：返回 `(row_or_None, blocked_msg_or_None)`。"""
    k = name_fn(g.p, f + NF_KEY)
    if not k or k in completed or f == current:
        return None, None
    if k in ctx["blacklist"]:
        return None, k
    if not _passes_prereq_and_mutex(g, f, k, completed, ctx["meta"]):
        return None, None
    meta_entry = ctx["meta"].get(k, {})
    base = _score_base_focus(k, meta_entry, ctx["plan_pos"])
    scored, block_msg = _apply_ger_and_playbook_overrides(g, c.tag, k, base, ctx)
    if block_msg is not None:
        return None, block_msg
    score, tier, reason = scored
    row = {
        "id": k,
        "key": k,
        "name": _resolve_focus_display_name(g, c.tag, f, name_fn),
        "ptr": hex(f),
        "tier": tier,
        "score": score,
        "days": meta_entry.get("days", 70),
        "reason": reason,
        "_plan": ctx["plan_pos"].get(k, 999),
    }
    if k in ctx.get("caution_set", ()):
        row["advisory_note"] = "civil_war_or_alt_history_branch"
    return row, None


def _collect_candidate_rows(g, tag, c, completed, current, ctx, name_fn):
    """扫描国家国策树，拆出静态可选候选列表与静态拦截列表。"""
    rows, blocked = [], []
    for f in g.focus_tree(tag):
        row, block_msg = _evaluate_candidate_focus(
            g, c, f, completed, current, ctx, name_fn
        )
        if block_msg is not None:
            blocked.append(block_msg)
        elif row is not None:
            rows.append(row)
    return rows, blocked


def _probe_candidates_with_engine(g, c, rows, current, blocked):
    """无进行中国策时，在 8 秒预算内调用 CanExecute 逐一实测候选项 `available` 条件。"""
    if not rows or current:
        return rows, False, 0
    keep = []
    engine_unknown = 0
    deadline = _time.time() + 8.0
    for r in rows:
        if _time.time() > deadline:
            engine_unknown += 1
            keep.append(r)
            continue
        verdict = g._can_start_focus_cmd(int(r["ptr"], 16), c.tag_id)
        if verdict is None:
            engine_unknown += 1
            keep.append(r)
        elif verdict:
            keep.append(r)
        else:
            blocked.append(
                "%s (engine: available-trigger / manpower / "
                "political-power gate not met)" % r["id"]
            )
    return keep, (engine_unknown == 0), engine_unknown


def _build_pe_note(engine_checked, current, engine_unknown):
    """按引擎实测覆盖情况生成 Windows PE 构建的说明文案。"""
    if engine_checked:
        return (
            "PE build: candidates passed the script "
            "prerequisite/mutex filter AND the engine's own "
            "CSetNationalFocusCommand::CanExecute (its "
            "`available` evaluator), through a dry-run command "
            "that is never posted."
        )
    if current:
        return (
            "PE build: a focus is already in progress, so the "
            "engine refuses every other focus and the CanExecute "
            "probe is skipped. This is the ranked static "
            "candidate list; re-run once the slot is free to get "
            "an engine-verified set."
        )
    return (
        "PE build: %d candidate(s) could not be probed "
        "(the CanExecute call failed) and are listed "
        "unverified; the rest are engine-checked." % engine_unknown
    )


def _build_selectable_response(
    p, rows, blocked, current, engine_checked, engine_unknown, name_fn
):
    """排序候选列表并组装与旧版字段 100% 兼容的响应字典。"""
    rows.sort(key=lambda r: (-r["score"], r["_plan"], r["id"]))
    for r in rows:
        r.pop("_plan", None)
    res = {
        "recommended": rows[0]["id"] if rows else None,
        "recommended_reason": rows[0]["reason"] if rows else "",
        "recommended_verified": bool(engine_checked),
        "count": len(rows),
        "engine_checked": engine_checked,
        "focus_in_progress": name_fn(p, current + NF_KEY) if current else None,
        "selectable": rows[:60],
        # 保留 `selectable` 为完整对象列表，`focuses` 仅返回 key 列表以消除体积冗余。
        "focuses": [r["id"] for r in rows[:60]],
        "blocked": blocked[:40],
    }
    if not engine_checked:
        res["engine_checked_note"] = (
            "a focus is currently in progress, so engine CanExecute probes were skipped; "
            "`selectable` and `recommended` reflect static prerequisites/heuristics only and "
            "must still pass each focus's script `available` trigger once the focus slot is free"
            if current else
            "engine CanExecute verification was incomplete (%d unverified); check script "
            "`available` trigger before assuming startable" % engine_unknown
        )
    if sys.platform == "win32":
        res["verified"] = bool(engine_checked)
        res["note"] = _build_pe_note(engine_checked, current, engine_unknown)
        res["count"] = len(rows)
        res["truncated"] = max(0, len(rows) - 60)
    return res


def compute_selectable_focuses(
    g, tag=None, allow_civil_war=True, arr_fn=_arr, name_fn=item_name, use_playbook=False
):
    """筛选并客观排序当前可点国策（默认不屏蔽非历史/内战分支；传 use_playbook=True 启用史实剧本加权）。"""
    p = g.p
    c = g._c(tag)
    prog = p.u64(c.ptr + CO_FOCUS_PROGRESS)
    if not prog:
        return _empty_selectable_result()
    completed = _read_completed_set(p, prog, arr_fn, name_fn)
    current = p.u64(prog + FP_CURRENT)
    # 按进程/国家/日期/当前国策/已完成数/筛选模式六元组缓存，避免单日重复扫描整棵国策树。
    ckey = (p.pid, c.tag, g.date_raw(), current, len(completed), bool(allow_civil_war), bool(use_playbook))
    cached = getattr(g, "_sel_cache", None)
    if cached and cached[0] == ckey:
        return cached[1]

    ctx = _build_selection_context(g, c, allow_civil_war, arr_fn, use_playbook=use_playbook)
    rows, blocked = _collect_candidate_rows(g, tag, c, completed, current, ctx, name_fn)
    rows, engine_checked, engine_unknown = _probe_candidates_with_engine(
        g, c, rows, current, blocked
    )
    res = _build_selectable_response(
        p, rows, blocked, current, engine_checked, engine_unknown, name_fn
    )
    g._sel_cache = (ckey, res)
    return res
