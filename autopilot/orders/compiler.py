# -*- coding: utf-8 -*-
"""Standing Orders 多阶段合并、静态编译预测与激活入口。"""
from __future__ import annotations
from autopilot._diag_util import warn_exc as _diag_warn

import copy
import time

from .kernel import check_kernel_floor
from .predicates import _extract_core_laws, collect_context, eval_predicate, validate_predicate
from .registry import (
    DEFAULT_HEARTBEAT_DAYS,
    DEFAULT_MAX_AUTOPILOT_DAYS,
    DEFAULT_NO_PROGRESS_LIMIT,
    KERNEL_FLOOR_RULES,
    MAX_HEARTBEAT_DAYS,
    MAX_MAX_AUTOPILOT_DAYS,
    MAX_NO_PROGRESS_LIMIT,
    MIN_HEARTBEAT_DAYS,
    MIN_MAX_AUTOPILOT_DAYS,
    MIN_NO_PROGRESS_LIMIT,
    _KERNEL_FLOOR_ALLOWED_KEYS,
    _STAGE_PROFILE_KEYS,
    _TOP_LEVEL_KEYS,
    _check_unknown_keys,
    hook,
)
from .stage_compiler import _compile_stage_profile
from .state import _LOCK, _MEM_STATES, _append_journal, _load_persisted, _save_persisted, _state_key
from .ticks_construction import _init_construction_queue_done, _select_states_for_building, _tick_construction
from .ticks_divisions import _tick_divisions
from .ticks_policy import _tick_pp_policy, _tick_xp_policy
from .ticks_politics import _tick_events, _tick_focus, _tick_research
from .ticks_production import _tick_production


def _deep_merge(base, override):
    out = copy.deepcopy(base) if isinstance(base, dict) else {}
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _extract_phases(profile, errors):
    """将单阶段或 `phases` 多阶段 profile 统一规范化为 phases 列表。"""
    defaults = {}
    if "defaults" in profile:
        if not isinstance(profile["defaults"], dict):
            errors.append("defaults 必须是 JSON 对象")
        else:
            defaults = copy.deepcopy(profile["defaults"])

    top_inline = {k: copy.deepcopy(profile[k]) for k in _STAGE_PROFILE_KEYS if k in profile}
    if "phases" not in profile:
        return [{
            "name": str(profile.get("name") or "default").strip() or "default",
            "enter_when": {"always": True}, "sticky": False,
            "profile": _deep_merge(defaults, top_inline),
        }]

    raw_phases = profile["phases"]
    if isinstance(raw_phases, dict):
        phase_list = []
        for pname, pbody in raw_phases.items():
            if not isinstance(pbody, dict):
                errors.append("phases.%s 必须是 JSON 对象" % pname)
                continue
            phase_list.append({**pbody, "name": pbody.get("name") or str(pname)})
        raw_phases = phase_list
    if not isinstance(raw_phases, list) or not raw_phases:
        errors.append("phases 必须是非空列表或命名阶段映射")
        return []

    merged_defaults, out = _deep_merge(defaults, top_inline), []
    for idx, ph in enumerate(raw_phases):
        if not isinstance(ph, dict):
            errors.append("phases[%d] 必须是 JSON 对象" % idx)
            continue
        pname = str(ph.get("name") or ("phase_%d" % idx)).strip()
        enter_when = ph.get("enter_when")
        if enter_when is None:
            enter_when = {"always": True} if idx == 0 else None
        if enter_when is None:
            errors.append("phases[%d](%s) 缺少 enter_when 显式谓词树" % (idx, pname))
        sticky = ph.get("sticky", False)
        if not isinstance(sticky, bool):
            errors.append("phases[%d](%s).sticky 必须是布尔值" % (idx, pname))
            sticky = False
        sub = ph["profile"] if isinstance(ph.get("profile"), dict) else {k: v for k, v in ph.items() if k in _STAGE_PROFILE_KEYS}
        unknown_ph = set(ph.keys()) - {"name", "enter_when", "sticky", "profile"} - _STAGE_PROFILE_KEYS
        if unknown_ph:
            errors.append("phases[%d](%s) 含未知键: %s" % (idx, pname, ", ".join(sorted(unknown_ph))))
        out.append({"name": pname, "enter_when": enter_when, "sticky": sticky, "profile": _deep_merge(merged_defaults, sub)})
    return out


def resolve_active_phase(compiled_profile, ctx, prev_idx=0, sticky_floor=-1):
    """按优先级（后声明覆盖前声明）计算当前生效阶段，并遵守 sticky 不回退规则。"""
    phases = compiled_profile.get("phases") or []
    if not phases:
        return 0, None, sticky_floor
    floor = max(-1, int(sticky_floor))
    matched_idx = None
    for idx in range(len(phases) - 1, -1, -1):
        if idx < floor:
            break
        if eval_predicate(phases[idx]["enter_when"], ctx):
            matched_idx = idx
            break
    if matched_idx is None:
        matched_idx = max(0, max(floor, min(prev_idx, len(phases) - 1)))
    if phases[matched_idx].get("sticky"):
        floor = max(floor, matched_idx)
    return matched_idx, phases[matched_idx], floor


def _validate_kernel_floor_config(raw_kf, raw_profile, errors):
    """解析并强校验不可关闭的 Kernel Floor 参数。"""
    for bad_key in ("disable_kernel_floor", "ignore_kernel_floor", "no_kernel_floor"):
        if raw_profile.get(bad_key):
            errors.append("安全硬约束：禁止通过 %r 关闭内核熔断地板（Kernel Floor）" % bad_key)
    if raw_kf is None:
        raw_kf = {}
    elif not isinstance(raw_kf, dict):
        errors.append("kernel_floor 必须是 JSON 对象")
        raw_kf = {}
    for rule_name in KERNEL_FLOOR_RULES:
        if rule_name in raw_kf and raw_kf[rule_name] is False:
            errors.append("安全硬约束：kernel_floor.%s 不可关闭（必须保持启用）" % rule_name)
    _check_unknown_keys(raw_kf, _KERNEL_FLOOR_ALLOWED_KEYS, "kernel_floor", errors)

    def _bound_int(key, default, lo, hi):
        v = raw_kf.get(key, default)
        if v is False or v is None or isinstance(v, bool) or not isinstance(v, int):
            errors.append("kernel_floor.%s 必须是 [%d..%d] 之间的整数（不可关闭）" % (key, lo, hi))
            return default
        if v < lo or v > hi:
            errors.append("kernel_floor.%s=%d 超出允许范围 [%d..%d]" % (key, v, lo, hi))
            return max(lo, min(hi, v))
        return int(v)

    return {
        "max_autopilot_days": _bound_int("max_autopilot_days", DEFAULT_MAX_AUTOPILOT_DAYS, MIN_MAX_AUTOPILOT_DAYS, MAX_MAX_AUTOPILOT_DAYS),
        "heartbeat_days": _bound_int("heartbeat_days", DEFAULT_HEARTBEAT_DAYS, MIN_HEARTBEAT_DAYS, MAX_HEARTBEAT_DAYS),
        "no_progress_limit": _bound_int("no_progress_limit", DEFAULT_NO_PROGRESS_LIMIT, MIN_NO_PROGRESS_LIMIT, MAX_NO_PROGRESS_LIMIT),
    }


def _load_static_focus_keys(g, tag):
    keys = set()
    try:
        for f in g.focuses(tag) or ():
            keys.add(f["key"] if isinstance(f, dict) and f.get("key") else f) if (isinstance(f, str) or (isinstance(f, dict) and f.get("key"))) else None
    except Exception as _exc:
        _diag_warn('autopilot\\orders\\compiler._load_static_focus_keys', _exc)
    if not keys:
        try:
            for r in ((g.selectable_focuses(tag) or {}).get("selectable") or ()):
                if isinstance(r, dict) and (r.get("key") or r.get("id")):
                    keys.add(r.get("key") or r.get("id"))
        except Exception as _exc:
            _diag_warn('autopilot\\orders\\compiler._load_static_focus_keys', _exc)
    try:
        import focusplan as _fp
        keys.update(((_fp.load() or {}).get("focuses") or {}).keys())
    except Exception as _exc:
        _diag_warn('autopilot\\orders\\compiler._load_static_focus_keys', _exc)
    return keys


def _load_static_tech_defs(g):
    try:
        import techdata as _td
        defs = dict(_td.load() or {})
    except Exception:
        defs = {}
    live_names = getattr(g, "_tech_by_name", None)
    if isinstance(live_names, dict):
        for k in live_names:
            defs.setdefault(k, {"year": 1936, "xor": [], "parents": [], "category": "other"})
    return defs


def _load_idea_and_advisor_lookup(g, tag):
    lookup = {}
    try:
        if hasattr(g, "idea_catalog"):
            for it in ((g.idea_catalog(tag, limit=600) or {}).get("items") or ()):
                if it.get("key"):
                    lookup[str(it["key"]).lower()] = it
                if it.get("idea_token"):
                    lookup.setdefault(str(it["idea_token"]).lower(), it)
    except Exception as _exc:
        _diag_warn('autopilot\\orders\\compiler._load_idea_and_advisor_lookup', _exc)
    try:
        import advisors as _adv
        for k, meta in (_adv.load_ideas_catalog() or {}).items():
            lookup.setdefault(k.lower(), {"key": k, "kind": "law" if meta.get("is_law") else "idea", "slot": meta.get("slot"), "cost": int(meta["cost"] if meta.get("cost") is not None else 150), "mutually_exclusive_with": meta.get("mutually_exclusive_with") or []})
        for a in (_adv.load_advisors(tag) or ()):
            ck, tok = str(a.get("character") or ""), str(a.get("idea_token") or a.get("character") or "")
            rec = {"key": ck, "idea_token": tok, "kind": "advisor", "slot": a.get("slot") or "political_advisor", "cost": int(a["cost"] if a.get("cost") is not None else 150)}
            if ck:
                lookup.setdefault(ck.lower(), rec)
            if tok:
                lookup.setdefault(tok.lower(), rec)
    except Exception as _exc:
        _diag_warn('autopilot\\orders\\compiler._load_idea_and_advisor_lookup', _exc)
    return lookup


def _load_known_decisions(g, tag):
    keys = set()
    try:
        for which in ("ordinary", "targeted", "missions"):
            for d in g.decisions(tag, which=which, rich=False) or ():
                if isinstance(d, dict) and d.get("key"):
                    keys.add(d["key"])
    except Exception as _exc:
        _diag_warn('autopilot\\orders\\compiler._load_known_decisions', _exc)
    try:
        import decisions_meta as _dm
        if hasattr(_dm, "load"):
            keys.update((_dm.load() or {}).keys())
    except Exception as _exc:
        _diag_warn('autopilot\\orders\\compiler._load_known_decisions', _exc)
    return keys


def _run_subsystems_pass(g, st, st_cfg, ctx, dry_run=False):
    """单一真源：按固定顺序执行 8 个子系统，供 compile_profile 预览与 run_tick 共用。"""
    all_actions, wake_triggers, per_domain = [], [], {}
    for name, fn in (
        ("events", _tick_events), ("focus", _tick_focus), ("research", _tick_research),
        ("pp_policy", _tick_pp_policy), ("xp_policy", _tick_xp_policy),
        ("construction", _tick_construction), ("production", _tick_production), ("divisions", _tick_divisions),
    ):
        sub = fn(g, st, st_cfg, ctx, dry_run=dry_run)
        acts, wks = list(sub.get("actions") or ()), list(sub.get("wake") or ())
        per_domain[name] = {"actions": acts, "wake": wks}
        all_actions.extend(acts)
        wake_triggers.extend(wks)
    return all_actions, wake_triggers, per_domain


def _build_pp_preview(st_cfg, ctx, warnings):
    pp_cfg = st_cfg["pp_policy"]
    pp_now = float(ctx.get("political_power") or 0.0)
    pp_daily_raw = ctx.get("political_power_daily")
    pp_daily = float(pp_daily_raw) if (pp_daily_raw is not None and float(pp_daily_raw) > 0) else 1.0
    reserve = float(pp_cfg["reserve_pp"])
    if reserve > pp_now:
        if pp_daily_raw is not None and float(pp_daily_raw) <= 0:
            warnings.append("pp_policy.reserve_pp=%.0f 高于当前 PP=%.1f 且当前 PP 日增 %.2f <= 0，PP 议程将处于停滞状态" % (reserve, pp_now, float(pp_daily_raw)))
        else:
            warnings.append("pp_policy.reserve_pp=%.0f 高于当前 PP=%.1f（按 %.2f PP/日 预计需 %.1f 天恢复至保留线以上，此前不执行 PP 议程）" % (reserve, pp_now, pp_daily, round((reserve - pp_now) / pp_daily, 1)))
    sim_pp, cum_days, pp_curve = pp_now, 0.0, []
    for item in pp_cfg["agenda"]:
        if item["key"] in ctx["active_ideas"]:
            pp_curve.append({"key": item["key"], "status": "already_active", "cost": item["cost"]})
            continue
        need = float(item["cost"]) + reserve
        if sim_pp >= need:
            wait_d, sim_pp = 0.0, sim_pp - float(item["cost"])
        else:
            wait_d = round((need - sim_pp) / float(pp_daily), 1)
            cum_days += wait_d
            sim_pp = reserve
        pp_curve.append({"key": item["key"], "kind": item["kind"], "cost": item["cost"], "est_wait_days": wait_d, "est_cum_days": round(cum_days, 1), "pp_after_est": round(sim_pp, 1)})
    return {
        "pp_now": round(pp_now, 1), "pp_daily_used": round(float(pp_daily), 2), "reserve_pp": reserve,
        "total_agenda_cost": sum(int(x["cost"]) for x in pp_cfg["agenda"] if x["key"] not in ctx["active_ideas"]),
        "items": pp_curve,
    }


def _build_construction_preview(g, my_tag, st_cfg, sim_st, ctx, sim_by_dom, warnings):
    c_cfg = st_cfg["construction"]
    try:
        q_live = g.construction_queue(my_tag) or []
    except Exception:
        q_live = []
    cur_q_len, target_q_len = len(q_live), int(c_cfg["target_queue_len"])
    if c_cfg["enabled"]:
        if cur_q_len >= target_q_len:
            warnings.append("construction: 当前已有 %d 条在建队列 >= target_queue_len=%d，需等空位腾出后才会追加新建筑（若要立即追加请调高 target_queue_len）" % (cur_q_len, target_q_len))
        if c_cfg["queue"] and not c_cfg["count_existing_in_queue"]:
            ex_counts = {}
            for row in q_live:
                if row.get("building"):
                    ex_counts[row["building"]] = ex_counts.get(row["building"], 0) + 1
            q0 = c_cfg["queue"][0]
            if int(ex_counts.get(q0["building"]) or 0) >= int(q0["count"]):
                warnings.append("construction.queue[0](%s x%d): 当前建造队列中已有 %d 座同类在建；默认 count_existing_in_queue=false 会额外再建 %d 座后才进入下一队列项（若希望把既有在建计入配额并直接轮到后续项，请设 count_existing_in_queue=true）" % (q0["building"], int(q0["count"]), int(ex_counts[q0["building"]]), int(q0["count"])))

    first_bldg = next((
        qit["building"] for qit in c_cfg["queue"]
        if (qit.get("when") is None or eval_predicate(qit["when"], ctx))
        and not (qit.get("until") is not None and eval_predicate(qit["until"], ctx))
        and int(sim_st["construction_queue_done"].get(qit["id"]) or 0) < int(qit["count"])
    ), None)
    if first_bldg is None:
        first_bldg = next((
            rl["building"] for rl in c_cfg["rules"]
            if (rl.get("when") is None or eval_predicate(rl["when"], ctx))
            and not (rl.get("until") is not None and eval_predicate(rl["until"], ctx))
        ), None)
    if not first_bldg:
        return None
    queued_by_st = {}
    for row in q_live:
        if row.get("state") is not None:
            queued_by_st[int(row["state"])] = queued_by_st.get(int(row["state"]), 0) + 1
    return {
        "next_building": first_bldg, "current_queue_len": cur_q_len, "target_queue_len": target_q_len,
        "will_add_now": [a["action"] for a in sim_by_dom["construction"]["actions"]],
        "state_strategy": c_cfg["state_strategy"]["strategy"],
        "top_states": _select_states_for_building(g, my_tag, first_bldg, c_cfg["state_strategy"], count=5, already_queued=queued_by_st),
    }


def _build_compile_preview(g, my_tag, compiled, kernel_floor, ctx, warnings):
    ph_idx, active_ph, sticky_floor = resolve_active_phase(compiled, ctx)
    st_cfg = active_ph["profile"]
    sim_st = {
        "active": True, "profile": compiled, "started_date_raw": ctx.get("date_raw"),
        "last_heartbeat_date_raw": ctx.get("date_raw"), "last_tick_date_raw": ctx.get("date_raw"),
        "current_phase": active_ph["name"], "current_phase_index": ph_idx, "sticky_floor_index": sticky_floor,
        "no_progress_streak": 0, "last_pp": ctx.get("political_power"),
        "known_ruling_ideology": ctx.get("ruling_ideology"),
        "known_core_laws": _extract_core_laws(ctx.get("active_ideas")),
        "construction_queue_done": _init_construction_queue_done(g, st_cfg, my_tag),
        "pp_agenda_done": [], "focus_blocked_reasons": {}, "army_roles": {}, "journal": [],
    }
    sim_actions, sim_wakes, sim_by_dom = _run_subsystems_pass(g, sim_st, st_cfg, ctx, dry_run=True)
    seen_sw = {(w.get("floor"), w.get("detail")) for w in sim_wakes}
    for fl in check_kernel_floor(g, sim_st, ctx=ctx):
        if (fl.get("floor"), fl.get("detail")) not in seen_sw:
            seen_sw.add((fl.get("floor"), fl.get("detail")))
            sim_wakes.append(fl)

    f_cfg, r_cfg, xp_cfg = st_cfg["focus"], st_cfg["research"], st_cfg.get("xp_policy") or {}
    f_acts = [a["action"] for a in sim_by_dom["focus"]["actions"]]
    r_acts = [a["action"] for a in sim_by_dom["research"]["actions"]]
    preview = {
        "active_phase": active_ph["name"], "active_phase_index": ph_idx, "kernel_floor": dict(kernel_floor),
        "next_tick_actions": sim_actions, "next_tick_wake_triggers": sim_wakes,
        "pp_projection": _build_pp_preview(st_cfg, ctx, warnings),
        "focus_preview": {
            "current": ctx.get("current_focus"), "next_planned": [a.split(":", 1)[1] for a in f_acts if ":" in a],
            "next_actions": f_acts, "blocked_or_wake": [w["detail"] for w in sim_by_dom["focus"]["wake"]],
            "on_blocked": f_cfg["on_blocked"], "fallback": f_cfg["fallback"],
        },
        "research_preview": {
            "free_slots": sum(1 for s in ctx.get("research_slots") or () if not s.get("slot_busy") or s.get("slot_done")),
            "next_planned": [a.split(":", 1)[1].split("@", 1)[0] for a in r_acts if ":" in a],
            "next_actions": r_acts, "blocked_or_wake": [w["detail"] for w in sim_by_dom["research"]["wake"]],
            "max_ahead_years": r_cfg["max_ahead_years"], "fallback_strategy": r_cfg["fallback_strategy"]["strategy"],
        },
        "xp_preview": {
            "army_xp": ctx.get("army_xp"), "navy_xp": ctx.get("navy_xp"), "air_xp": ctx.get("air_xp"),
            "planned_upgrades": [u["preset"] for u in (xp_cfg.get("army_template_upgrades") or ())],
            "planned_doctrines": [d["doctrine"] for d in (xp_cfg.get("doctrines") or ())],
            "next_actions": [a["action"] for a in (sim_by_dom.get("xp_policy") or {}).get("actions") or ()],
            "blocked_or_wake": [w["detail"] for w in (sim_by_dom.get("xp_policy") or {}).get("wake") or ()],
        },
        "expected_first_wakeup": {
            "heartbeat_days": kernel_floor["heartbeat_days"], "max_autopilot_days": kernel_floor["max_autopilot_days"],
            "always_wake_on": list(KERNEL_FLOOR_RULES),
        },
    }
    c_prev = _build_construction_preview(g, my_tag, st_cfg, sim_st, ctx, sim_by_dom, warnings)
    if c_prev is not None:
        preview["construction_preview"] = c_prev
    return preview


def compile_profile(g, profile, tag=None):
    """三段式第二步：对 Standing Orders 进行静态 + 实时只读编译与单一真源 dry-run 预测。"""
    errors, warnings = [], []
    if not isinstance(profile, dict) or not profile:
        return {"ok": False, "errors": ["profile 必须是非空 JSON 对象"], "warnings": []}
    for bad_k in sorted(set(profile.keys()) - _TOP_LEVEL_KEYS):
        if "kernel_floor" in str(bad_k) or bad_k in KERNEL_FLOOR_RULES:
            errors.append("安全硬约束：不允许通过顶层键 %r 篡改或关闭内核熔断地板" % bad_k)
        else:
            errors.append("profile 含未知顶层键 %r（允许键: %s）" % (bad_k, ", ".join(sorted(_TOP_LEVEL_KEYS))))

    ctx = collect_context(g, tag=tag)
    my_tag = str(profile.get("tag") or ctx["tag"]).upper()
    if profile.get("tag") and my_tag != ctx["tag"]:
        warnings.append("profile.tag=%s 与当前玩家国家 %s 不一致，将按当前国家 %s 运行" % (my_tag, ctx["tag"], ctx["tag"]))
        my_tag = ctx["tag"]

    kernel_floor = _validate_kernel_floor_config(profile.get("kernel_floor"), profile, errors)
    raw_phases = _extract_phases(profile, errors)
    try:
        bldg_keys = set((g.building_types() or {}).keys())
    except Exception:
        bldg_keys = {
            "industrial_complex", "arms_factory", "dockyard", "infrastructure",
            "synthetic_refinery", "fuel_silo", "air_base", "anti_air_building",
            "radar_station", "supply_node", "bunker", "coastal_bunker",
        }
    refs = {
        "focus_keys": _load_static_focus_keys(g, my_tag), "tech_defs": _load_static_tech_defs(g),
        "idea_lookup": _load_idea_and_advisor_lookup(g, my_tag),
        "decision_keys": _load_known_decisions(g, my_tag), "building_keys": bldg_keys,
    }
    obs_wt = ctx.get("world_tension") is not None
    compiled_phases = []
    for idx, ph in enumerate(raw_phases):
        ppath = "phases[%d](%s)" % (idx, ph["name"])
        if ph.get("enter_when") is not None:
            validate_predicate(ph["enter_when"], "%s.enter_when" % ppath, errors, warnings, observable_tension=obs_wt)
        compiled_phases.append({
            "name": ph["name"], "enter_when": copy.deepcopy(ph["enter_when"]),
            "sticky": bool(ph.get("sticky", False)),
            "profile": _compile_stage_profile(g, ph["profile"], ppath, ctx, refs, errors, warnings),
        })

    compiled = {
        "name": str(profile.get("name") or ("standing_orders_%s" % my_tag)),
        "tag": my_tag, "description": str(profile.get("description") or ""),
        "kernel_floor": kernel_floor, "phases": compiled_phases,
    }
    preview = _build_compile_preview(g, my_tag, compiled, kernel_floor, ctx, warnings) if (compiled_phases and not errors) else {}
    return {"ok": len(errors) == 0, "errors": errors, "warnings": warnings, "compiled": compiled if not errors else None, "preview": preview}


def set_standing_orders(g, profile, dry_run=False, replace=True, tag=None):
    """声明、编译并在通过后激活 Standing Orders。编译存在任何 error 即拒绝激活。"""
    comp = compile_profile(g, profile, tag=tag)
    if not comp["ok"]:
        return {"ok": False, "blocked_by": "compile_failed", "dry_run": bool(dry_run), "errors": comp["errors"], "warnings": comp["warnings"]}
    if dry_run:
        return {"ok": True, "dry_run": True, "activated": False, "warnings": comp["warnings"], "preview": comp["preview"]}

    ctx = collect_context(g, tag=tag)
    compiled = comp["compiled"]
    ph_idx, active_ph, sticky_floor = resolve_active_phase(compiled, ctx)
    now_raw, k = ctx.get("date_raw"), _state_key(g, tag=ctx["tag"])
    with _LOCK:
        hook("_load_persisted", _load_persisted)()
        old = _MEM_STATES.get(k) if not replace else None
        old_q_done = dict((old or {}).get("construction_queue_done") or {})
        for qk, qv in _init_construction_queue_done(g, active_ph["profile"] if active_ph else {}, ctx["tag"]).items():
            old_q_done.setdefault(qk, qv)
        st = {
            "active": True, "profile": compiled, "compiled_at_date": ctx.get("date"),
            "started_date_raw": now_raw, "last_heartbeat_date_raw": now_raw, "last_tick_date_raw": now_raw,
            "current_phase": active_ph["name"] if active_ph else "default",
            "current_phase_index": ph_idx, "sticky_floor_index": sticky_floor,
            "days_elapsed": 0.0, "ticks": 0, "no_progress_streak": 0, "last_state_fingerprint": None,
            "last_pp": ctx.get("political_power"), "known_ruling_ideology": ctx.get("ruling_ideology"),
            "known_core_laws": _extract_core_laws(ctx.get("active_ideas")),
            "construction_queue_done": old_q_done, "construction_failed_states": {},
            "pp_agenda_done": list((old or {}).get("pp_agenda_done") or []), "pp_cap_warned_tier": 0.0,
            "xp_upgrades_done": list((old or {}).get("xp_upgrades_done") or []),
            "xp_doctrines_done": list((old or {}).get("xp_doctrines_done") or []),
            "xp_doctrine_fails": {}, "xp_cap_warned_tier": {}, "weak_template_warned": False,
            "focus_blocked_reasons": {}, "focus_started_counts": {},
            "research_slot_done_skip": {}, "research_fail_counts": {}, "research_temp_blacklist": [],
            "last_prod_rebalance_date_raw": None, "journal": [], "last_wake_trigger": None, "updated_at": time.time(),
        }
        _append_journal(st, ctx.get("date"), st["current_phase"], "system", "activated:%s" % compiled["name"], ok=True, detail={"phases": [p["name"] for p in compiled["phases"]], "kernel_floor": compiled["kernel_floor"]})
        _MEM_STATES[k] = st
        hook("_save_persisted", _save_persisted)()
    return {
        "ok": True, "dry_run": False, "activated": True, "name": compiled["name"],
        "active_phase": st["current_phase"], "kernel_floor": compiled["kernel_floor"],
        "warnings": comp["warnings"], "preview": comp["preview"],
    }
