# -*- coding: utf-8 -*-
"""战备综合核验（war_readiness_check）的外交升级、战争借口与战术子检查纯函数模块。"""
from __future__ import annotations

import time as _time

from ._shared import _wargoal_gate


def _read_rifles_stockpile(g, me):
    """安全汇总本国步兵装备（infantry_equipment）库存总量。"""
    rifles = 0.0
    try:
        for row in (g.equipment_stockpile(me) or {}).get("stockpile") or []:
            if "infantry_equipment" in str(row.get("equipment") or "").lower():
                rifles += float(row.get("count") or 0)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('domains._bpo_readiness_checks._read_rifles_stockpile', _diag_e)
    return rifles


def read_country_war_basics(g, me, tgt_tag, timings_ms):
    """读取双方师数、步枪库存、已完成国策与当前年份并记录耗时。"""
    t0 = _time.perf_counter()
    div = g.divisions(me, limit=1, deep=False)
    my_divs = int(div.get("count") or 0)
    try:
        enemy_divs = int((g.divisions(tgt_tag, limit=1, deep=False) or {}).get("count") or 0)
    except Exception:
        enemy_divs = 0
    timings_ms["divisions"] = round((_time.perf_counter() - t0) * 1000.0, 2)
    rifles = _read_rifles_stockpile(g, me)
    try:
        completed = set(g.completed_focuses(me) or [])
    except Exception:
        completed = set()
    try:
        year = int(g.date().get("year") or 0)
    except Exception:
        year = 0
    return div, my_divs, enemy_divs, rifles, completed, year


def parse_ack_co_belligerents(ack_co_belligerents):
    """解析 `ack_co_belligerents` 参数，兼容布尔值与具名国家列表。"""
    if isinstance(ack_co_belligerents, (list, tuple, set)):
        named = {str(x).strip().upper() for x in ack_co_belligerents if str(x).strip()}
        return named, bool(named)
    return set(), bool(ack_co_belligerents)


def _collect_severe_escalation_tags(
    my_divs, total_enemy_est, new_guarantors, undefended_list, undefended_majors, new_major_cbs
):
    """按 D-20 高危灾难升级条件汇总必须具名确认或 confirm_escalation 放行的国家列表。"""
    overwhelming = bool(
        (new_guarantors or new_major_cbs)
        and my_divs > 0
        and total_enemy_est >= max(my_divs * 2, my_divs + 50)
    )
    multi_undef = len(undefended_list) >= 2
    guarantor_major = bool(
        new_guarantors
        and undefended_majors
        and my_divs > 0
        and total_enemy_est >= int(my_divs * 1.8)
    )
    if not (overwhelming or multi_undef or guarantor_major):
        return []
    candidates = list(new_guarantors) + [
        str(u.get("tag") or "").upper() for u in undefended_majors
    ]
    if overwhelming:
        candidates.extend(new_major_cbs)
    if multi_undef:
        candidates.extend(str(u.get("tag") or "").upper() for u in undefended_list)
    severe = []
    for tag in candidates:
        if tag and tag not in severe:
            severe.append(tag)
    return severe


def _append_escalation_blockers(
    me,
    tgt_tag,
    my_divs,
    total_enemy_est,
    new_cbs_count,
    new_guarantors,
    undefended_list,
    severe_tags,
    unconfirmed,
    hard,
    force,
    ack_bool,
    esc_confirmed,
    strategic_blockers,
):
    """根据 D-20 严重升级或单条裸边境条件向 strategic_blockers 追加对应阻断说明。"""
    allow_block = hard or not force
    if severe_tags and (not esc_confirmed) and unconfirmed:
        if not allow_block:
            return
        undef_desc = (
            ", ".join(
                "%s(0 divisions on %d border provinces)"
                % (u.get("tag"), int(u.get("border_provinces") or 0))
                for u in undefended_list
            )
            or "none"
        )
        strategic_blockers.append(
            "STRATEGIC ESCALATION GUARD: declaring on %s triggers catastrophic escalation "
            "(guaranteed_by=%s, new_co_belligerents=%d, est. %d enemy divs vs your %d, "
            "undefended_borders=[%s]). Generic override_checks/ack_co_belligerents=true does NOT "
            "auto-approve overwhelming guarantor coalitions or multi-front undefended borders -- pass "
            "confirm_escalation=true or ack_co_belligerents=%s to explicitly confirm."
            % (
                tgt_tag,
                new_guarantors or [],
                new_cbs_count,
                total_enemy_est,
                my_divs,
                undef_desc,
                sorted(severe_tags),
            )
        )
        return
    if (not ack_bool) and (not esc_confirmed) and allow_block:
        for ub in undefended_list:
            strategic_blockers.append(
                "undefended co-belligerent border: declaring on %s pulls in %s (%s, %d enemy divs) "
                "which shares %d border provinces with %s, but 0 divisions guard that border -- "
                "deploy defense first or pass ack_co_belligerents=true to proceed anyway"
                % (
                    tgt_tag,
                    ub["tag"],
                    ", ".join(ub.get("reasons") or ["ally"])[:80],
                    int(ub.get("enemy_divisions") or 0),
                    int(ub.get("border_provinces") or 0),
                    me,
                )
            )


def evaluate_diplomatic_escalation(
    g,
    me,
    tgt_tag,
    my_divs,
    enemy_divs,
    hard,
    force,
    ack_named_tags,
    ack_bool,
    esc_confirmed,
    checks,
    strategic_blockers,
    warnings,
    timings_ms,
):
    """执行外交连锁推演与 D-20 战略升级门禁判定，回填 strategic_blockers 与 warnings。"""
    t0 = _time.perf_counter()
    try:
        import diplomacy as _dip_fc

        diplo = _dip_fc.war_escalation_forecast(g, tgt_tag, me_tag=me) or {}
    except Exception as de:
        diplo = {"error": repr(de)}
    timings_ms["diplomacy"] = round((_time.perf_counter() - t0) * 1000.0, 2)
    checks["diplomacy"] = diplo
    strategic_blockers.extend(diplo.get("diplomatic_blockers") or [])
    warnings.extend(diplo.get("diplomatic_warnings") or [])

    new_cbs_set = {str(t).upper() for t in (diplo.get("new_co_belligerents") or [])}
    new_guarantors = [
        str(t).upper()
        for t in (diplo.get("guaranteed_by") or [])
        if str(t).upper() in new_cbs_set
    ]
    undefended_list = list(diplo.get("undefended_new_co_belligerents") or [])
    undefended_majors = [u for u in undefended_list if u.get("is_major")]
    new_major_cbs = [
        str(r.get("tag") or "").upper()
        for r in (diplo.get("co_belligerent_details") or [])
        if (not r.get("already_at_war")) and r.get("is_major")
    ]
    total_enemy_est = int(diplo.get("total_enemy_divisions_est") or enemy_divs)
    severe_tags = _collect_severe_escalation_tags(
        my_divs, total_enemy_est, new_guarantors, undefended_list, undefended_majors, new_major_cbs
    )
    unconfirmed = [t for t in severe_tags if t not in ack_named_tags]
    _append_escalation_blockers(
        me,
        tgt_tag,
        my_divs,
        total_enemy_est,
        len(new_cbs_set),
        new_guarantors,
        undefended_list,
        severe_tags,
        unconfirmed,
        hard,
        force,
        ack_bool,
        esc_confirmed,
        strategic_blockers,
    )
    return diplo, total_enemy_est, severe_tags, unconfirmed


def _lookup_casus_belli(g, dip, me, tgt_tag):
    """优先走 O(1) CDiplomacyStatus+0x80 直读核验战争借口，非 Windows/桩环境回退 find_wargoal。"""
    cb = None
    wg_source = "unknown"
    direct_auth = False
    if hasattr(dip, "country_wargoals_direct"):
        drows, dok = dip.country_wargoals_direct(g, tag=me, valid_only=True)
        if dok:
            direct_auth = True
            wg_source = "CDiplomacyStatus+0x80 (O(1) live)"
            cb = next(
                (w for w in drows if str(w.get("target_tag") or "").upper() == tgt_tag),
                None,
            )
            if cb is None:
                try:
                    itgt = dip.tag_index(g, tgt_tag)
                    cb = next((w for w in drows if w.get("target_index") == itgt), None)
                except Exception as _diag_e:
                    import diag as _diag; _diag.warn('domains._bpo_readiness_checks._lookup_casus_belli', _diag_e)
    if cb is None and not direct_auth:
        try:
            cb = dip.find_wargoal(g, tgt_tag, deep=None)
        except TypeError:
            cb = dip.find_wargoal(g, tgt_tag)
        wg_source = "find_wargoal(deep=None)"
    return cb, wg_source, direct_auth


def _lookup_justifying(g, dip, me, tgt_tag):
    """优先走 0-deep-scan 的 justifying_fast 查询正在正当化的目标，同时尊重单测桩替换。"""
    try:
        if getattr(dip.justifying, "__name__", "") != "justifying":
            jrows = dip.justifying(g)
        elif hasattr(dip, "justifying_fast"):
            jrows = dip.justifying_fast(g, tag=me)
        else:
            jrows = dip.justifying(g)
        return [
            j for j in (jrows or ()) if str((j or {}).get("target") or "").upper() == tgt_tag
        ]
    except Exception:
        return []


def _check_wargoal_status(g, me, tgt_tag, checks, tactical_blockers, timings_ms):
    """执行硬检查 4：战争借口与正在正当化状态核验。"""
    t0 = _time.perf_counter()
    cb, just, werr = None, [], None
    wg_source, direct_auth = "unknown", False
    try:
        import diplomacy as dip

        cb, wg_source, direct_auth = _lookup_casus_belli(g, dip, me, tgt_tag)
    except Exception as e:
        werr = repr(e)
        dip = None
    if dip is not None:
        just = _lookup_justifying(g, dip, me, tgt_tag)
    timings_ms["wargoal"] = round((_time.perf_counter() - t0) * 1000.0, 2)
    prob, state = _wargoal_gate(tgt_tag, cb, just)
    checks["wargoal"] = {
        "state": state,
        "casus_belli": cb,
        "justifying": just,
        "error": werr,
        "authoritative": bool(direct_auth or (cb is not None)),
        "source": wg_source,
    }
    if werr:
        checks["wargoal"]["state"] = "unknown"
        tactical_blockers.append(
            "cannot verify a casus belli against %s (%s) -- tool lookup error, "
            "do NOT re-justify blindly; verify with hoi4_wargoals first" % (tgt_tag, werr)
        )
    elif prob:
        tactical_blockers.append(prob)


def run_hard_tactical_checks(g, me, tgt_tag, tag, checks, tactical_blockers, warnings, timings_ms):
    """顺序执行边境驻军、原生战役计划、战争借口与 frontd 微操提示检查。"""
    t0 = _time.perf_counter()
    bd = g._border_divisions(tgt_tag, tag=tag)
    timings_ms["border"] = round((_time.perf_counter() - t0) * 1000.0, 2)
    checks["border"] = bd
    if bd.get("error"):
        tactical_blockers.append("cannot verify the border: %s" % bd["error"])
    elif not bd.get("border_provinces"):
        tactical_blockers.append(
            "no land border province owned by %s touches %s" % (me, tgt_tag)
        )
    elif not bd.get("divisions_on_border"):
        tactical_blockers.append(
            "no division on the %s border: %d divisions exist (%d border "
            "provinces) but none stands on one of them -- deploy first"
            % (tgt_tag, bd.get("divisions_count") or 0, bd.get("border_provinces") or 0)
        )
    t0 = _time.perf_counter()
    fp = g._front_plan_check(tgt_tag, tag=tag)
    timings_ms["front_plan"] = round((_time.perf_counter() - t0) * 1000.0, 2)
    checks["front_plan"] = fp
    if not fp.get("ok"):
        tactical_blockers.append(
            fp.get("problem") or "no battle plan with an offensive line faces %s" % tgt_tag
        )
    _check_wargoal_status(g, me, tgt_tag, checks, tactical_blockers, timings_ms)
    # frontd 指令降级为提示：仅负责逐师微操，不再作为宣战硬门禁
    fd = g._front_directive_check(tgt_tag)
    checks["front_directive"] = fd
    if not fd.get("ok"):
        warnings.append(fd.get("problem") or "front directive is not ticking")
    elif fd.get("warning"):
        warnings.append(fd["warning"])


def append_advisory_warnings(
    g, me, tgt_tag, my_divs, enemy_divs, total_enemy_est, rifles, year, completed, warnings
):
    """补充可被 force=True 跳过的兵力配比、步枪库存与德国历史线建议告警。"""
    min_divs = max(12 if me == "GER" else 8, int(enemy_divs * 1.2))
    if my_divs < min_divs:
        warnings.append(
            "thin army: have %d, want >= %d (%s has %d)"
            % (my_divs, min_divs, tgt_tag, enemy_divs)
        )
    elif total_enemy_est > enemy_divs and my_divs < int(total_enemy_est * 0.8):
        warnings.append(
            "coalition imbalance: %s has %d divisions against est. %d total enemy divisions "
            "(%s %d + co-belligerents %d)"
            % (
                me,
                my_divs,
                total_enemy_est,
                tgt_tag,
                enemy_divs,
                max(0, total_enemy_est - enemy_divs),
            )
        )
    if rifles < 1500:
        warnings.append("low infantry_equipment stockpile: %.0f (want >= 1500)" % rifles)
    if (
        me == "GER"
        and year < 1939
        and "GER_danzig_or_war" not in completed
        and not all(f in completed for f in g.GER_SNOWBALL[:2])
    ):
        have = [f for f in g.GER_SNOWBALL[:2] if f in completed]
        warnings.append(
            "historical timeline: %s not done (year=%d, done=%s) -- a minor "
            "war goal before that is allowed, it just raises world tension"
            % (" + ".join(g.GER_SNOWBALL[:2]), year, have)
        )
