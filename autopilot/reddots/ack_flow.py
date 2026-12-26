# -*- coding: utf-8 -*-
"""红点签收（ack / ack_many）校验、阶梯计算与防死锁记账流水线。"""
from __future__ import annotations
from autopilot._diag_util import warn_exc as _diag_warn

import time
from typing import Any, Callable, Dict, Optional, Tuple

from .rules import (
    AUTO_SOLVABLE_CODES,
    CONFIG,
    STRICT_CODES,
    STREAK_LIMITED_CODES,
    _LOCK,
    _LOW_EFFORT_REASONS,
)


def _validate_ack_request(code: str, reason_s: str, force: bool) -> Optional[Dict[str, Any]]:
    if not code:
        return {"ok": False, "error": "缺少必填参数 code"}
    if not CONFIG.get("strict_anti_gaming", False):
        return None
    if len(reason_s) < 2 or reason_s.lower() in _LOW_EFFORT_REASONS:
        return {
            "ok": False, "blocked_by": "low_effort_reason",
            "error": "签收红点必须填写具体战略理由 reason（禁止空话/套话 '%s'），请说明你为何此刻不处理以及计划何时处理。" % reason_s,
        }
    cap_d = int(CONFIG["strict_max_snooze_days"])
    if code in STRICT_CODES and not force:
        return {
            "ok": False, "blocked_by": "strict_red_dot", "code": code,
            "error": "%s 属于严控红点，默认拒绝普通签收；请优先调用对应工具实际解决。如确有特殊战略原因（例如科技全超前/事件暂留），必须显式传 force=True 且最多豁免 %d 天。" % (code, cap_d),
        }
    if code in AUTO_SOLVABLE_CODES and not force:
        return {
            "ok": False, "blocked_by": "auto_solvable_red_dot", "code": code,
            "error": "%s 可由工具 1 步直接解决（如 hoi4_housekeep / hoi4_rebalance_production / hoi4_assign_commander），禁止用普通 ack 糊弄跳过！请直接调用对应工具处理；确有特殊原因必须传 force=True（最多豁免 %d 天）。" % (code, cap_d),
        }
    return None


def _compute_ack_tier_and_days(code: str, matched: Optional[Dict[str, Any]], snooze_days: Any, days: int, max_days: int) -> Tuple[int, int]:
    ack_tier = matched["tier"] if matched else 1
    if code in ("ARMY_XP_CAP", "NAVY_XP_CAP", "AIR_XP_CAP"):
        tiers_xp = sorted(int(t) for t in CONFIG["xp_tiers"])
        if not matched:
            ack_tier = tiers_xp[0] if tiers_xp else 150
        else:
            cur_xp = (matched.get("detail") or {}).get("xp")
            if isinstance(cur_xp, (int, float)):
                for t_next in tiers_xp:
                    if ack_tier < t_next < tiers_xp[-1] and (t_next - float(cur_xp)) <= 25.0:
                        ack_tier = t_next
    elif code == "PP_CAP" and not matched:
        tiers_pp = sorted(int(t) for t in CONFIG["pp_tiers"])
        ack_tier = tiers_pp[0] if tiers_pp else 500
    if code == "ACTIVE_MISSION" and matched:
        try:
            mt_i = int((matched.get("detail") or {}).get("max_timeout_days") or 0)
        except Exception:
            mt_i = 0
        if mt_i > 0:
            eff_cap = max(max_days, min(365, mt_i))
            if snooze_days is None:
                days = max(days, min(365, mt_i))
            else:
                try:
                    days = max(1, min(int(snooze_days), eff_cap))
                except Exception as _exc:
                    _diag_warn('autopilot.reddots.ack_flow._compute_ack_tier_and_days', _exc)
    return ack_tier, days


def _apply_ack_side_effects(code: str, matched: Optional[Dict[str, Any]], st: Dict[str, Any], now_raw: Optional[int]) -> None:
    if not matched:
        return
    det = matched.get("detail") or {}
    if code == "NEW_DECISION":
        st["seen_decisions"].update(d["key"] for d in (det.get("decisions") or []) if d.get("key"))
    elif code == "JUSTIFY_LOST":
        for tgt_l in det.get("targets") or []:
            st.setdefault("lost_justifying", set()).discard(tgt_l)
    elif code == "FRONT_COLLAPSE" and det.get("current_provs") is not None and now_raw is not None:
        st["territory_ring"] = [[int(now_raw) // 24, int(now_raw), int(det["current_provs"])]]


def _check_budget_and_streak(
    code: str,
    force: bool,
    days: int,
    st: Dict[str, Any],
    ev: Dict[str, Any],
    now_raw: Optional[int],
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    day_bucket = str(int(now_raw) // 24) if now_raw is not None else "unknown"
    daily_log = st.setdefault("daily_ack_log", {})
    if len(daily_log) > 16:
        for k_old in list(daily_log)[:-8]:
            daily_log.pop(k_old, None)
    today_codes = list(daily_log.get(day_bucket) or [])
    strict_mode = bool(CONFIG.get("strict_anti_gaming", False))
    max_per_day = int(CONFIG.get("max_acks_per_day", 4))
    strict_cap = int(CONFIG["strict_max_snooze_days"])
    budget_override = False
    if strict_mode and code not in today_codes and len(today_codes) >= max_per_day:
        if not force:
            return {
                "ok": False, "blocked_by": "ack_budget_exceeded", "code": code,
                "acked_today": today_codes, "max_acks_per_day": max_per_day,
                "error": "今日已签收 %d 项红点 [%s]，达到单日上限 %d！禁止批量刷 ack_red_dot 绕过门禁，请先实际调用工具解决剩余红点（如 hoi4_housekeep / hoi4_upgrade_template_preset / hoi4_rebalance_production）。若因游戏暂停且同日爆发多项无法立解的严控红点导致日期冻结死锁，可显式传 force=True（最多豁免 %d 天）临时解锁。"
                % (len(today_codes), ", ".join(today_codes), max_per_day, strict_cap),
            }, {}
        budget_override = True
        days = min(days, strict_cap)

    matched = next((it for it in (ev.get("blocking") or []) + (ev.get("acked") or []) if it["code"] == code), None)
    streaks = st.setdefault("ack_streaks", {})
    cur_streak = int(streaks.get(code) or 0)
    max_streak = int(CONFIG.get("max_consecutive_acks", 2))
    pp_no_spend = bool(code == "PP_CAP" and isinstance(matched, dict) and (matched.get("detail") or {}).get("no_clear_spend"))
    if strict_mode and code in STREAK_LIMITED_CODES and not pp_no_spend and cur_streak >= max_streak and not force:
        return {
            "ok": False, "blocked_by": "ack_streak_exceeded", "code": code,
            "consecutive_acks": cur_streak, "max_consecutive_acks": max_streak,
            "error": "%s 已连续 %d 次靠 ack 推迟而从未实际解决！禁止无限续签，请先调用对应工具真正处理（如 ARMY_XP_CAP 调 hoi4_upgrade_template_preset）。" % (code, cur_streak),
        }, {}

    requested_days, cap_reason = days, None
    if strict_mode and code in STREAK_LIMITED_CODES and not pp_no_spend and cur_streak >= max_streak and force and days > strict_cap:
        days, cap_reason = strict_cap, "streak_force_cap_%dd" % strict_cap
    return None, {
        "day_bucket": day_bucket, "daily_log": daily_log, "today_codes": today_codes,
        "max_per_day": max_per_day, "budget_override": budget_override, "matched": matched,
        "streaks": streaks, "cur_streak": cur_streak, "max_streak": max_streak,
        "days": days, "requested_days": requested_days, "cap_reason": cap_reason,
    }


def run_ack(
    g: Any,
    code: Any,
    reason: Any,
    *,
    snooze_days: Any = None,
    force: bool = False,
    persist: bool = True,
    evaluate_fn: Callable[..., Dict[str, Any]],
    get_state_fn: Callable[[Any], Dict[str, Any]],
    save_fn: Callable[[], None],
) -> Dict[str, Any]:
    code_u = str(code or "").strip().upper()
    reason_s = str(reason or "").strip() or ("llm_ack" if not CONFIG.get("strict_anti_gaming", False) else "")
    err = _validate_ack_request(code_u, reason_s, force)
    if err is not None:
        return err

    strict_mode = bool(CONFIG.get("strict_anti_gaming", False))
    is_short = strict_mode and ((code_u in STRICT_CODES) or (code_u in AUTO_SOLVABLE_CODES))
    max_days = int(CONFIG["strict_max_snooze_days"] if is_short else CONFIG["max_snooze_days"])
    def_days = int(CONFIG["strict_max_snooze_days"] if is_short else CONFIG["default_snooze_days"])
    try:
        days = max(1, min(int(snooze_days) if snooze_days is not None else def_days, max_days))
    except Exception:
        days = def_days

    with _LOCK:
        ev = evaluate_fn(g, fast=False)
        st = get_state_fn(g)
        now_raw = ev.get("date_raw")
        blocked, ctx = _check_budget_and_streak(code_u, force, days, st, ev, now_raw)
        if blocked is not None:
            return blocked

        matched = ctx["matched"]
        ack_tier, eff_days = _compute_ack_tier_and_days(code_u, matched, snooze_days, ctx["days"], max_days)
        _apply_ack_side_effects(code_u, matched, st, now_raw)
        rec = {
            "code": code_u, "reason": reason_s, "snooze_days": eff_days,
            "requested_snooze_days": ctx["requested_days"], "snooze_capped_reason": ctx["cap_reason"],
            "force": bool(force), "budget_override": bool(ctx["budget_override"]),
            "tier": ack_tier, "signature": matched["signature"] if matched else ("%s:manual" % code_u),
            "ack_date_raw": now_raw, "expire_date_raw": (int(now_raw) + eff_days * 24) if now_raw is not None else None,
            "acked_at": round(time.time(), 1), "streak": ctx["cur_streak"] + 1,
        }
        st["acks"][code_u] = rec
        ctx["streaks"][code_u] = ctx["cur_streak"] + 1
        if code_u not in ctx["today_codes"]:
            ctx["today_codes"].append(code_u)
            ctx["daily_log"][ctx["day_bucket"]] = ctx["today_codes"]
        if persist:
            save_fn()
        strict_cap = int(CONFIG["strict_max_snooze_days"])
        return {
            "ok": True, "acked": rec, "matched_active": matched is not None,
            "budget_override": bool(ctx["budget_override"]),
            "daily_ack_used": len(ctx["today_codes"]), "daily_ack_limit": ctx["max_per_day"],
            "rules_hint": "strict/auto_solvable max snooze=%dd (force=true); max_consecutive_acks=%d; max_acks_per_day=%d (force=true overrides freeze deadlock with <=%dd cap); XP/PP cross-tier auto re-triggers"
            % (strict_cap, ctx["max_streak"], ctx["max_per_day"], strict_cap),
            "remaining_blocking": [x["code"] for x in (ev.get("blocking") or []) if x["code"] != code_u],
        }
