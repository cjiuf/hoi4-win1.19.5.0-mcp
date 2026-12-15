# -*- coding: utf-8 -*-
"""Standing Orders 策略参数校验与单阶段配置编译器（拆解原 604 行 _compile_stage_profile）。"""
from __future__ import annotations

import copy

from .predicates import validate_predicate
from .registry import (
    DEFAULT_FOCUS_TIER_PREFERENCE,
    KERNEL_FLOOR_RULES,
    _CONSTRUCTION_ALLOWED_KEYS,
    _CONSTRUCTION_QUEUE_ITEM_KEYS,
    _CONSTRUCTION_RULE_KEYS,
    _DIVISIONS_ALLOWED_KEYS,
    _DOCTRINE_SERVICE,
    _EVENTS_ALLOWED_KEYS,
    _FOCUS_ALLOWED_KEYS,
    _FUEL_ALLOWED_KEYS,
    _INTERRUPTS_EXTRA_ALLOWED_KEYS,
    _PP_AGENDA_ITEM_KEYS,
    _PP_POLICY_ALLOWED_KEYS,
    _PRODUCTION_ALLOWED_KEYS,
    _RESEARCH_ALLOWED_KEYS,
    _VALID_FOCUS_TIERS,
    _XP_DOCTRINE_ITEM_KEYS,
    _XP_POLICY_ALLOWED_KEYS,
    _XP_TEMPLATE_ITEM_KEYS,
    _check_unknown_keys,
    _expect_list,
    _is_irreversible_focus,
)
from .strategy_norm import _check_param, _normalize_strategy

__all__ = ["_check_param", "_normalize_strategy", "_compile_stage_profile"]


def _as_section_dict(st_raw, key, stage_path, allowed, errors, skip=()):
    raw = st_raw.get(key) or {}
    if not isinstance(raw, dict):
        errors.append("%s.%s 必须是 JSON 对象" % (stage_path, key))
        return {}
    _check_unknown_keys(raw, allowed, "%s.%s" % (stage_path, key), errors, skip=skip)
    return raw


# ===================================================================== 各子系统编译器
def _compile_interrupts(st_raw, stage_path, obs_wt, errors, warnings):
    ie_raw = _as_section_dict(st_raw, "interrupts_extra", stage_path, _INTERRUPTS_EXTRA_ALLOWED_KEYS, errors)
    for rk in KERNEL_FLOOR_RULES:
        if ie_raw.get(rk) is False:
            errors.append("%s.interrupts_extra.%s=false 被拒绝：内核熔断地板不可关闭" % (stage_path, rk))
    for bk in ("on_phase_change", "on_focus_queue_empty", "on_research_queue_empty", "on_construction_queue_empty"):
        if bk in ie_raw and not isinstance(ie_raw[bk], bool):
            errors.append("%s.interrupts_extra.%s 必须是布尔值" % (stage_path, bk))
    cb = ie_raw.get("on_construction_queue_below")
    if cb is not None and (isinstance(cb, bool) or not isinstance(cb, int) or not (0 <= cb <= 30)):
        errors.append("%s.interrupts_extra.on_construction_queue_below 必须是 0..30 之间的整数" % stage_path)
    pc = ie_raw.get("on_pp_near_cap")
    if pc is not None and not isinstance(pc, bool) and (not isinstance(pc, (int, float)) or not (200.0 <= float(pc) <= 2000.0)):
        errors.append("%s.interrupts_extra.on_pp_near_cap 必须是布尔值或 200..2000 之间的数值" % stage_path)
    mv = ie_raw.get("on_manpower_below")
    if mv is not None and (isinstance(mv, bool) or not isinstance(mv, (int, float)) or float(mv) < 0):
        errors.append("%s.interrupts_extra.on_manpower_below 必须是非负数值" % stage_path)
    if ie_raw.get("custom_when") is not None:
        validate_predicate(ie_raw["custom_when"], "%s.interrupts_extra.custom_when" % stage_path, errors, warnings, observable_tension=obs_wt)
    return copy.deepcopy(ie_raw)


def _compile_focus(st_raw, stage_path, focus_keys, errors, warnings):
    f_raw = st_raw.get("focus") or {}
    if not isinstance(f_raw, dict):
        errors.append("%s.focus 必须是 JSON 对象" % stage_path)
        f_raw = {}
    else:
        _check_unknown_keys(f_raw, _FOCUS_ALLOWED_KEYS, "%s.focus" % stage_path, errors)
    f_must = _expect_list(f_raw, "must", "%s.focus.must" % stage_path, errors)
    f_queue = _expect_list(f_raw, "queue", "%s.focus.queue" % stage_path, errors)
    f_avoid = _expect_list(f_raw, "avoid", "%s.focus.avoid" % stage_path, errors)
    f_on_blocked = str(f_raw.get("on_blocked") or "wake").strip().lower()
    if f_on_blocked not in ("wake", "wait", "skip"):
        errors.append("%s.focus.on_blocked=%r 无效（仅支持 wake/wait/skip）" % (stage_path, f_on_blocked))
    f_fallback = str(f_raw.get("fallback") or "none").strip().lower()
    if f_fallback not in ("none", "tier_score"):
        errors.append("%s.focus.fallback=%r 无效（仅支持 none/tier_score）" % (stage_path, f_fallback))
    allow_excl = bool(f_raw.get("allow_exclusive_focus", False))
    for lst_name, lst in (("must", f_must), ("queue", f_queue), ("avoid", f_avoid)):
        if not all(isinstance(x, str) and x.strip() for x in lst):
            errors.append("%s.focus.%s 必须是非空字符串列表" % (stage_path, lst_name))
            continue
        for fk in lst:
            if focus_keys and fk not in focus_keys:
                errors.append("%s.focus.%s 中不存在国策 key %r（请核对拼写或版本差异）" % (stage_path, lst_name, fk))
            if lst_name in ("must", "queue") and _is_irreversible_focus(fk) and not (lst_name == "must" and allow_excl):
                errors.append(
                    "%s.focus.%s 包含不可逆/排他分支国策 %r；硬护栏默认禁止自动选择"
                    "（若确需执行，请放入 must 并显式设 allow_exclusive_focus=true）" % (stage_path, lst_name, fk)
                )
    overlap = (set(f_must) | set(f_queue)) & set(f_avoid)
    if overlap:
        errors.append("%s.focus 冲突：%s 同时出现在 avoid 与 must/queue" % (stage_path, sorted(overlap)))
    allow_skip_sb = bool(f_raw.get("allow_skip_snowball", False))
    tier_pref = _compile_focus_tiers(f_raw.get("tier_preference"), f_fallback, allow_skip_sb, stage_path, errors, warnings)
    enabled = bool(f_raw.get("enabled", bool(f_must or f_queue or f_fallback != "none")))
    if enabled and f_on_blocked == "skip" and f_fallback == "none":
        warnings.append(
            "%s.focus.on_blocked='skip' 但 fallback='none'：当 queue 中剩余国策全部阻塞或完成时不会自动从 "
            "selectable_focuses 补选，而是触发 focus_queue_empty 唤醒（如需自动兜底请显式设 fallback='tier_score'）" % stage_path
        )
    return {
        "enabled": enabled, "must": f_must, "queue": f_queue, "avoid": f_avoid,
        "on_blocked": f_on_blocked, "fallback": f_fallback, "tier_preference": tier_pref,
        "allow_exclusive_focus": allow_excl, "allow_skip_snowball": allow_skip_sb,
    }


def _compile_focus_tiers(raw_tiers, f_fallback, allow_skip_sb, stage_path, errors, warnings):
    if raw_tiers is None:
        return list(DEFAULT_FOCUS_TIER_PREFERENCE)
    if not isinstance(raw_tiers, list) or not raw_tiers or not all(isinstance(x, str) and x.strip() for x in raw_tiers):
        errors.append("%s.focus.tier_preference 必须是非空字符串列表" % stage_path)
        return list(DEFAULT_FOCUS_TIER_PREFERENCE)
    tier_pref = [x.strip() for x in raw_tiers]
    bad = [t for t in tier_pref if t not in _VALID_FOCUS_TIERS]
    if bad:
        errors.append("%s.focus.tier_preference 包含未知层级 %s（合法层级: %s）" % (stage_path, bad, ", ".join(sorted(_VALID_FOCUS_TIERS))))
    missing_def = [t for t in DEFAULT_FOCUS_TIER_PREFERENCE if t not in tier_pref]
    if f_fallback == "tier_score" and "S0_snowball" in missing_def and not allow_skip_sb:
        errors.append(
            "%s.focus.tier_preference 排除了核心吞并雪球层级 'S0_snowball'（德奥合并 / 苏台德 / 捷克 / 但泽等主线将不会被自动执行）；"
            "请保留 'S0_snowball' 或省略 tier_preference 使用默认层级（若确需走非史实路线请显式设 allow_skip_snowball=true）" % stage_path
        )
    elif missing_def:
        warnings.append(
            "%s.focus.tier_preference 排除了默认关键层级 %s，对应类别国策在 tier_score 兜底中将降为最低优先级" % (stage_path, missing_def)
        )
    return tier_pref


def _compile_research(st_raw, stage_path, ctx, tech_defs, errors, warnings):
    r_raw = st_raw.get("research") or {}
    if not isinstance(r_raw, dict):
        errors.append("%s.research 必须是 JSON 对象" % stage_path)
        r_raw = {}
    else:
        _check_unknown_keys(r_raw, _RESEARCH_ALLOWED_KEYS, "%s.research" % stage_path, errors)
    r_queue = _expect_list(r_raw, "queue", "%s.research.queue" % stage_path, errors)
    r_never = _expect_list(r_raw, "never", "%s.research.never" % stage_path, errors)
    max_ahead = r_raw.get("max_ahead_years", 0.5)
    if isinstance(max_ahead, bool) or not isinstance(max_ahead, (int, float)) or float(max_ahead) < 0:
        errors.append("%s.research.max_ahead_years 必须是非负数值" % stage_path)
        max_ahead = 0.5
    r_fb = _normalize_strategy("research_fallback", r_raw.get("fallback_strategy"), "none", "%s.research.fallback_strategy" % stage_path, errors)
    if not all(isinstance(x, str) and x.strip() for x in r_queue):
        errors.append("%s.research.queue 必须是非空字符串列表" % stage_path)
    if not all(isinstance(x, str) and x.strip() for x in r_never):
        errors.append("%s.research.never 必须是非空字符串列表" % stage_path)
    overlap_r = set(r_queue) & set(r_never)
    if overlap_r:
        errors.append("%s.research 冲突：%s 同时出现在 queue 与 never" % (stage_path, sorted(overlap_r)))

    active_now = {s.get("researching") for s in (ctx.get("research_slots") or ()) if s.get("researching")}
    planned = set(r_queue) | set(ctx.get("researched") or ()) | active_now
    cur_yr = int(ctx.get("year") or 1936)
    for tk in r_queue:
        if tech_defs and tk not in tech_defs:
            errors.append("%s.research.queue 中不存在科技 key %r" % (stage_path, tk))
            continue
        tinfo = tech_defs.get(tk) or {}
        if tinfo.get("special_project_gated"):
            warnings.append("%s.research.queue 中科技 %r 需要先完成对应特别工程（special_project）才可研发，未完成前将被引擎拒绝并自动退避" % (stage_path, tk))
        if tinfo.get("always_no"):
            warnings.append("%s.research.queue 中科技 %r 在脚本中标注 allow={always=no}（仅由国策/事件授予），无法通过常规科研槽研发" % (stage_path, tk))
        bad_xor = sorted(set(tinfo.get("xor") or ()) & planned)
        if bad_xor:
            errors.append("%s.research.queue 中科技 %r 与已研/在研或同队列科技 %s 存在 XOR 互斥冲突" % (stage_path, tk, bad_xor))
        sy = int(tinfo.get("start_year") or tinfo.get("year") or 1936)
        if sy - cur_yr > float(max_ahead) + 2.0:
            warnings.append("%s.research.queue 中科技 %r 为 %d 年科技，远超当前年份 %d + max_ahead_years=%.2f（将被延迟至对应年份再点）" % (stage_path, tk, sy, cur_yr, float(max_ahead)))
    return {
        "enabled": bool(r_raw.get("enabled", bool(r_queue or r_fb["strategy"] != "none"))),
        "queue": r_queue, "never": r_never, "max_ahead_years": float(max_ahead), "fallback_strategy": r_fb,
    }


def _compile_construction(st_raw, stage_path, bldg_keys, obs_wt, errors, warnings):
    c_raw = st_raw.get("construction") or {}
    if not isinstance(c_raw, dict):
        errors.append("%s.construction 必须是 JSON 对象" % stage_path)
        c_raw = {}
    if "state_order" in c_raw:
        errors.append('%s.construction.state_order 已废弃；请改用显式策略字段 state_strategy: {"strategy": "infra_then_slots"|"max_free_slots"|"explicit", "params": {...}}' % stage_path)
    _check_unknown_keys(c_raw, _CONSTRUCTION_ALLOWED_KEYS, "%s.construction" % stage_path, errors, skip=("state_order",))
    c_strat = _normalize_strategy("construction_state", c_raw.get("state_strategy"), "infra_then_slots", "%s.construction.state_strategy" % stage_path, errors)
    target_q = c_raw.get("target_queue_len", 6)
    if isinstance(target_q, bool) or not isinstance(target_q, int) or not (1 <= target_q <= 30):
        errors.append("%s.construction.target_queue_len 必须是 1..30 之间的整数" % stage_path)
        target_q = 6
    count_existing = c_raw.get("count_existing_in_queue", False)
    if not isinstance(count_existing, bool):
        errors.append("%s.construction.count_existing_in_queue 必须是布尔值" % stage_path)
        count_existing = False

    c_queue = _parse_construction_queue(c_raw, stage_path, bldg_keys, obs_wt, errors, warnings)
    c_rules = _parse_construction_rules(c_raw, stage_path, bldg_keys, obs_wt, errors, warnings)
    c_enabled = bool(c_raw.get("enabled", bool(c_queue or c_rules)))
    if c_enabled and c_queue and not c_rules:
        warnings.append("%s.construction 配置了显式 queue 但 rules 为空：显式配额建完后将无后续补位规则，届时队列耗尽将触发唤醒（如需无缝续建请添加兜底 rules，例如 arms_factory / industrial_complex）" % stage_path)
    elif c_enabled and not c_queue and c_rules and all((r.get("when") not in (None, {"always": True})) or (r.get("until") is not None) for r in c_rules):
        warnings.append("%s.construction.rules 全部带有 when/until 条件且无无条件兜底规则：当条件均未满足时建造队列将为空、民工闲置并触发 construction_queue_empty 唤醒" % stage_path)
    return {
        "enabled": c_enabled, "target_queue_len": target_q, "count_existing_in_queue": count_existing,
        "state_strategy": c_strat, "queue": c_queue, "rules": c_rules,
    }


def _parse_construction_queue(c_raw, stage_path, bldg_keys, obs_wt, errors, warnings):
    out = []
    for idx_q, item in enumerate(_expect_list(c_raw, "queue", "%s.construction.queue" % stage_path, errors)):
        if not isinstance(item, dict) or not item.get("building"):
            errors.append("%s.construction.queue[%d] 必须是含 building 的对象" % (stage_path, idx_q))
            continue
        _check_unknown_keys(item, _CONSTRUCTION_QUEUE_ITEM_KEYS, "%s.construction.queue[%d]" % (stage_path, idx_q), errors)
        bname = str(item["building"]).strip()
        if bldg_keys and bname not in bldg_keys:
            errors.append("%s.construction.queue[%d] 未知建筑类型 %r" % (stage_path, idx_q, bname))
        cnt = item.get("count", 1)
        if isinstance(cnt, bool) or not isinstance(cnt, int) or cnt < 1:
            errors.append("%s.construction.queue[%d].count 必须是正整数" % (stage_path, idx_q))
            cnt = 1
        sid = item.get("state")
        if sid is not None and (isinstance(sid, bool) or not isinstance(sid, int) or sid <= 0):
            errors.append("%s.construction.queue[%d].state 必须是正整数州 ID" % (stage_path, idx_q))
            sid = None
        for pk in ("when", "until"):
            if item.get(pk) is not None:
                validate_predicate(item[pk], "%s.construction.queue[%d].%s" % (stage_path, idx_q, pk), errors, warnings, observable_tension=obs_wt)
        out.append({
            "id": str(item.get("id") or ("q%d_%s" % (idx_q, bname))),
            "building": bname, "count": cnt, "state": sid, "when": item.get("when"), "until": item.get("until"),
        })
    return out


def _parse_construction_rules(c_raw, stage_path, bldg_keys, obs_wt, errors, warnings):
    out = []
    for idx_r, rule in enumerate(_expect_list(c_raw, "rules", "%s.construction.rules" % stage_path, errors)):
        if not isinstance(rule, dict) or not rule.get("building"):
            errors.append("%s.construction.rules[%d] 必须是含 building 的对象" % (stage_path, idx_r))
            continue
        _check_unknown_keys(rule, _CONSTRUCTION_RULE_KEYS, "%s.construction.rules[%d]" % (stage_path, idx_r), errors)
        bname = str(rule["building"]).strip()
        if bldg_keys and bname not in bldg_keys:
            errors.append("%s.construction.rules[%d] 未知建筑类型 %r" % (stage_path, idx_r, bname))
        when_p, until_p = rule.get("when"), rule.get("until")
        if when_p is not None:
            validate_predicate(when_p, "%s.construction.rules[%d].when" % (stage_path, idx_r), errors, warnings, observable_tension=obs_wt)
        if until_p is not None:
            validate_predicate(until_p, "%s.construction.rules[%d].until" % (stage_path, idx_r), errors, warnings, observable_tension=obs_wt)
        out.append({
            "building": bname, "when": {"always": True} if (when_p is None and until_p is None) else when_p,
            "until": until_p, "max_in_queue": int(rule["max_in_queue"]) if rule.get("max_in_queue") is not None else None,
        })
    return out


def _compile_production(st_raw, stage_path, ctx, errors, warnings):
    p_raw = st_raw.get("production") or {}
    if not isinstance(p_raw, dict):
        errors.append("%s.production 必须是 JSON 对象" % stage_path)
        p_raw = {}
    if "auto_upgrade_max_payback_days" in p_raw:
        errors.append('%s.production.auto_upgrade_max_payback_days 已废弃；请改用 upgrade_strategy: {"strategy": "payback", "params": {"max_payback_days": 45, "min_stockpile_days": 30}}' % stage_path)
    _check_unknown_keys(p_raw, _PRODUCTION_ALLOWED_KEYS, "%s.production" % stage_path, errors, skip=("auto_upgrade_max_payback_days",))
    p_alloc = _normalize_strategy("production_alloc", p_raw.get("strategy"), "ratio_hysteresis", "%s.production.strategy" % stage_path, errors)
    p_upg = _normalize_strategy("production_upgrade", p_raw.get("upgrade_strategy"), "payback", "%s.production.upgrade_strategy" % stage_path, errors)
    min_facs = p_alloc["params"].get("min_factories") or {}
    if min_facs and sum(min_facs.values()) > int(ctx.get("mil_total") or 0):
        warnings.append("%s.production.min_factories 合计 %d 超过当前军工总数 %d，部分底线需等新建军工后生效" % (stage_path, sum(min_facs.values()), int(ctx.get("mil_total") or 0)))
    return {
        "enabled": bool(p_raw.get("enabled", "strategy" in p_raw or "upgrade_strategy" in p_raw)),
        "strategy": p_alloc, "upgrade_strategy": p_upg,
    }


def _compile_pp_policy(st_raw, stage_path, ctx, idea_lookup, dec_keys, obs_wt, errors, warnings):
    pp_raw = st_raw.get("pp_policy") or {}
    if not isinstance(pp_raw, dict):
        errors.append("%s.pp_policy 必须是 JSON 对象" % stage_path)
        pp_raw = {}
    else:
        _check_unknown_keys(pp_raw, _PP_POLICY_ALLOWED_KEYS, "%s.pp_policy" % stage_path, errors)
    reserve_pp = pp_raw.get("reserve_pp", 55)
    if isinstance(reserve_pp, bool) or not isinstance(reserve_pp, (int, float)) or float(reserve_pp) < 0:
        errors.append("%s.pp_policy.reserve_pp 必须是非负数值" % stage_path)
        reserve_pp = 55
    elif float(reserve_pp) > 2000.0:
        errors.append("%s.pp_policy.reserve_pp=%.0f 超过 HOI4 政治点数硬上限 2000" % (stage_path, float(reserve_pp)))
    pp_strat = _normalize_strategy("pp_agenda", pp_raw.get("strategy"), "strict_agenda", "%s.pp_policy.strategy" % stage_path, errors)
    on_done = str(pp_raw.get("on_agenda_done") or "save_and_wake").strip().lower()
    if on_done not in ("save_and_wake", "hold"):
        errors.append("%s.pp_policy.on_agenda_done=%r 无效（仅支持 save_and_wake/hold）" % (stage_path, on_done))
    auto_fb = bool(pp_raw.get("auto_fallback_ideas", False))
    if auto_fb:
        warnings.append("%s.pp_policy.auto_fallback_ideas=true 会自动消费非议程项目（仍受 reserve_pp 保护），请确认有意开启" % stage_path)

    agenda_norm = _parse_pp_agenda(pp_raw, stage_path, reserve_pp, idea_lookup, dec_keys, obs_wt, errors, warnings)
    if not agenda_norm and not auto_fb and (pp_raw or float(ctx.get("political_power") or 0.0) >= 300.0):
        warnings.append(
            "%s.pp_policy.agenda 为空：自动驾驶期间不会消费政治点数（容易积压至 2000 顶格浪费）；"
            "请先用 hoi4_inspect(topic='idea_catalog') 与 hoi4_inspect(topic='decisions') 补齐可用顾问/设计商/决议，"
            "并在 PP 接近 1500/1800/1950 时注意系统自动阶梯唤醒" % stage_path
        )
    return {
        "enabled": bool(pp_raw.get("enabled", bool(agenda_norm))), "reserve_pp": float(reserve_pp),
        "strategy": pp_strat, "agenda": agenda_norm, "auto_fallback_ideas": auto_fb, "on_agenda_done": on_done,
    }


def _parse_pp_agenda(pp_raw, stage_path, reserve_pp, idea_lookup, dec_keys, obs_wt, errors, warnings):
    agenda_norm = []
    for idx_a, item in enumerate(_expect_list(pp_raw, "agenda", "%s.pp_policy.agenda" % stage_path, errors)):
        if not isinstance(item, dict):
            errors.append("%s.pp_policy.agenda[%d] 必须是 JSON 对象" % (stage_path, idx_a))
            continue
        _check_unknown_keys(item, _PP_AGENDA_ITEM_KEYS, "%s.pp_policy.agenda[%d]" % (stage_path, idx_a), errors)
        kind, key = str(item.get("kind") or "").strip().lower(), str(item.get("key") or "").strip()
        if kind not in ("law", "idea", "advisor", "decision"):
            errors.append("%s.pp_policy.agenda[%d].kind=%r 无效（仅支持 law/idea/advisor/decision）" % (stage_path, idx_a, kind))
            continue
        if not key:
            errors.append("%s.pp_policy.agenda[%d] 缺少 key" % (stage_path, idx_a))
            continue
        when_p = item.get("when")
        if when_p is not None:
            validate_predicate(when_p, "%s.pp_policy.agenda[%d].when" % (stage_path, idx_a), errors, warnings, observable_tension=obs_wt)
        est_cost, slot = item.get("cost"), item.get("slot")
        if kind in ("law", "idea", "advisor"):
            rec = idea_lookup.get(key.lower())
            if idea_lookup and rec is None:
                errors.append("%s.pp_policy.agenda[%d] 未在 idea_catalog 找到 %s key %r" % (stage_path, idx_a, kind, key))
            elif rec is not None:
                if est_cost is None:
                    est_cost = int(rec.get("cost") if rec.get("cost") is not None else 150)
                if slot is None:
                    slot = rec.get("slot")
        elif kind == "decision":
            if dec_keys and key not in dec_keys:
                warnings.append("%s.pp_policy.agenda[%d] 决议 %r 当前未在可见/静态表发现，若为后期解锁请配合 when 谓词" % (stage_path, idx_a, key))
            if est_cost is None:
                est_cost = 50
        est_cost = 150 if est_cost is None else int(est_cost)
        if float(est_cost) + float(reserve_pp) > 2000.0:
            errors.append("%s.pp_policy.agenda[%d](%s): cost(%d) + reserve_pp(%.0f) > 2000（HOI4 PP 上限），数学上永不可能购买" % (stage_path, idx_a, key, est_cost, float(reserve_pp)))
        agenda_norm.append({"kind": kind, "key": key, "slot": slot, "cost": est_cost, "when": when_p})
    return agenda_norm


def _compile_xp_policy(st_raw, stage_path, obs_wt, errors, warnings):
    xp_raw = st_raw.get("xp_policy") or {}
    if not isinstance(xp_raw, dict):
        errors.append("%s.xp_policy 必须是 JSON 对象" % stage_path)
        xp_raw = {}
    else:
        _check_unknown_keys(xp_raw, _XP_POLICY_ALLOWED_KEYS, "%s.xp_policy" % stage_path, errors)
    try:
        import macros as _mc
        valid_presets = dict(_mc.TEMPLATE_PRESETS)
    except Exception:
        valid_presets = {
            "inf_9_1": {"approx_xp": 25}, "inf_9_3": {"approx_xp": 45}, "inf_9_3_aa": {"approx_xp": 55},
            "inf_9_0_hold": {"approx_xp": 15}, "armor_light_20w": {"approx_xp": 35}, "armor_medium_30w": {"approx_xp": 60},
        }
    xp_upgrades = _parse_xp_upgrades(xp_raw, stage_path, valid_presets, obs_wt, errors, warnings)
    xp_doctrines = _parse_xp_doctrines(xp_raw, stage_path, obs_wt, errors, warnings)

    def _parse_thresh(raw_val, default_val, field_name):
        if raw_val is False or raw_val == 0:
            return 0.0
        if raw_val is True or raw_val is None:
            return float(default_val)
        if isinstance(raw_val, (int, float)) and 0.0 <= float(raw_val) <= 500.0:
            return float(raw_val)
        errors.append("%s.xp_policy.%s 必须是布尔值或 0..500 之间的数值" % (stage_path, field_name))
        return float(default_val)

    wake_weak = _parse_thresh(xp_raw.get("wake_on_weak_template_xp"), 50.0, "wake_on_weak_template_xp")
    wake_cap = _parse_thresh(xp_raw.get("wake_on_xp_cap"), 150.0, "wake_on_xp_cap")
    xp_enabled = bool(xp_raw.get("enabled", True))
    if not xp_upgrades and not xp_doctrines and (st_raw.get("xp_policy") is None or xp_enabled):
        warnings.append(
            '%s.xp_policy 未配置 army_template_upgrades 或 doctrines：长跑期间不会自动升级师编制或点学说'
            '（推荐配 army_template_upgrades=[{"preset":"inf_9_3","min_xp":45}] 消除 9步0炮弱编；'
            '弱编/经验满仓兜底唤醒默认保持开启）' % stage_path
        )
    return {
        "enabled": xp_enabled, "army_template_upgrades": xp_upgrades, "doctrines": xp_doctrines,
        "wake_on_weak_template_xp": wake_weak, "wake_on_xp_cap": wake_cap,
    }


def _parse_xp_upgrades(xp_raw, stage_path, valid_presets, obs_wt, errors, warnings):
    out = []
    for idx_u, item in enumerate(_expect_list(xp_raw, "army_template_upgrades", "%s.xp_policy.army_template_upgrades" % stage_path, errors)):
        if not isinstance(item, dict):
            errors.append("%s.xp_policy.army_template_upgrades[%d] 必须是 JSON 对象" % (stage_path, idx_u))
            continue
        _check_unknown_keys(item, _XP_TEMPLATE_ITEM_KEYS, "%s.xp_policy.army_template_upgrades[%d]" % (stage_path, idx_u), errors)
        preset = str(item.get("preset") or "").strip().lower()
        if not preset or preset not in valid_presets:
            errors.append("%s.xp_policy.army_template_upgrades[%d].preset=%r 无效（可用预设: %s）" % (stage_path, idx_u, preset, ", ".join(sorted(valid_presets))))
            continue
        tpl_opt = item.get("template")
        if tpl_opt is not None and (not isinstance(tpl_opt, str) or not tpl_opt.strip()):
            errors.append("%s.xp_policy.army_template_upgrades[%d].template 必须是非空字符串" % (stage_path, idx_u))
            tpl_opt = None
        min_xp = item.get("min_xp", int(valid_presets[preset].get("approx_xp", 25)))
        if isinstance(min_xp, bool) or not isinstance(min_xp, (int, float)) or float(min_xp) < 0:
            errors.append("%s.xp_policy.army_template_upgrades[%d].min_xp 必须是非负数值" % (stage_path, idx_u))
            min_xp = 25.0
        if item.get("when") is not None:
            validate_predicate(item["when"], "%s.xp_policy.army_template_upgrades[%d].when" % (stage_path, idx_u), errors, warnings, observable_tension=obs_wt)
        out.append({
            "preset": preset, "template": tpl_opt.strip() if isinstance(tpl_opt, str) else None,
            "min_xp": float(min_xp), "auto_rebalance": bool(item.get("auto_rebalance", True)), "when": item.get("when"),
        })
    return out


def _parse_xp_doctrines(xp_raw, stage_path, obs_wt, errors, warnings):
    out = []
    for idx_d, item in enumerate(_expect_list(xp_raw, "doctrines", "%s.xp_policy.doctrines" % stage_path, errors)):
        if isinstance(item, str):
            item = {"doctrine": item}
        if not isinstance(item, dict):
            errors.append("%s.xp_policy.doctrines[%d] 必须是学说名字符串或 JSON 对象" % (stage_path, idx_d))
            continue
        _check_unknown_keys(item, _XP_DOCTRINE_ITEM_KEYS, "%s.xp_policy.doctrines[%d]" % (stage_path, idx_d), errors)
        doc = str(item.get("doctrine") or "").strip().lower()
        if not doc or doc not in _DOCTRINE_SERVICE:
            errors.append("%s.xp_policy.doctrines[%d].doctrine=%r 无效（可用学说: %s）" % (stage_path, idx_d, doc, ", ".join(sorted(_DOCTRINE_SERVICE))))
            continue
        min_xp = item.get("min_xp", 100.0)
        if isinstance(min_xp, bool) or not isinstance(min_xp, (int, float)) or float(min_xp) < 0:
            errors.append("%s.xp_policy.doctrines[%d].min_xp 必须是非负数值" % (stage_path, idx_d))
            min_xp = 100.0
        if item.get("when") is not None:
            validate_predicate(item["when"], "%s.xp_policy.doctrines[%d].when" % (stage_path, idx_d), errors, warnings, observable_tension=obs_wt)
        out.append({"doctrine": doc, "service": _DOCTRINE_SERVICE[doc], "min_xp": float(min_xp), "when": item.get("when")})
    return out


def _compile_divisions_events_fuel(st_raw, stage_path, errors, warnings):
    d_raw = _as_section_dict(st_raw, "divisions", stage_path, _DIVISIONS_ALLOWED_KEYS, errors, skip=("auto_assign_general", "split_by_role"))
    for legacy_bool in ("auto_assign_general", "split_by_role"):
        if legacy_bool in d_raw:
            errors.append("%s.divisions.%s 已废弃（禁止裸布尔隐藏公式）；请改用 assign_strategy / general_strategy 对象" % (stage_path, legacy_bool))
    divisions = {
        "enabled": bool(d_raw.get("enabled", bool(d_raw))),
        "auto_deploy": bool(d_raw.get("auto_deploy", True)),
        "assign_strategy": _normalize_strategy("division_assign", d_raw.get("assign_strategy"), "merge_existing_then_new", "%s.divisions.assign_strategy" % stage_path, errors),
        "general_strategy": _normalize_strategy("general_assign", d_raw.get("general_strategy"), "trait_then_skill", "%s.divisions.general_strategy" % stage_path, errors),
    }

    e_raw = _as_section_dict(st_raw, "events", stage_path, _EVENTS_ALLOWED_KEYS, errors)
    events = {"strategy": _normalize_strategy("event_handling", e_raw.get("strategy"), "auto_trivial", "%s.events.strategy" % stage_path, errors)}

    fl_raw = _as_section_dict(st_raw, "fuel", stage_path, _FUEL_ALLOWED_KEYS, errors)
    pmode = str(fl_raw.get("peacetime_mode") or "conserve").strip().lower()
    aliases = {"save": "conserve", "eco": "conserve", "saving": "conserve", "conservative": "conserve"}
    if pmode in aliases:
        warnings.append("%s.fuel.peacetime_mode=%r 已自动归一化为 %r" % (stage_path, pmode, aliases[pmode]))
        pmode = aliases[pmode]
    if pmode not in ("conserve", "normal"):
        errors.append("%s.fuel.peacetime_mode=%r 无效（仅支持 conserve/normal）" % (stage_path, pmode))
    crit = fl_raw.get("critical_threshold", 50.0)
    if isinstance(crit, bool) or not isinstance(crit, (int, float)) or float(crit) < 0:
        errors.append("%s.fuel.critical_threshold 必须是非负数值" % stage_path)
        crit = 50.0
    fuel = {"peacetime_mode": pmode, "critical_threshold": float(crit), "wake_on_critical": bool(fl_raw.get("wake_on_critical", True))}
    return divisions, events, fuel


def _compile_stage_profile(g, st_raw, stage_path, ctx, refs, errors, warnings):
    """编译并规范化单个阶段的完整策略配置，同时执行静态存在性与冲突校验。"""
    obs_wt = ctx.get("world_tension") is not None
    divisions, events, fuel = _compile_divisions_events_fuel(st_raw, stage_path, errors, warnings)
    return {
        "interrupts_extra": _compile_interrupts(st_raw, stage_path, obs_wt, errors, warnings),
        "focus": _compile_focus(st_raw, stage_path, refs["focus_keys"], errors, warnings),
        "research": _compile_research(st_raw, stage_path, ctx, refs["tech_defs"], errors, warnings),
        "construction": _compile_construction(st_raw, stage_path, refs["building_keys"], obs_wt, errors, warnings),
        "production": _compile_production(st_raw, stage_path, ctx, errors, warnings),
        "pp_policy": _compile_pp_policy(st_raw, stage_path, ctx, refs["idea_lookup"], refs["decision_keys"], obs_wt, errors, warnings),
        "xp_policy": _compile_xp_policy(st_raw, stage_path, obs_wt, errors, warnings),
        "divisions": divisions, "events": events, "fuel": fuel,
    }
