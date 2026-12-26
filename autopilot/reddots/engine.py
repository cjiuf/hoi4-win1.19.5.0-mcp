# -*- coding: utf-8 -*-
"""红点门禁调度内核：Detector 注册表、评估、签收、开表硬拦与后台急刹守护。"""
from __future__ import annotations
from autopilot._diag_util import warn_exc as _diag_warn

import os
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import session_state as _SS

from .ack_flow import run_ack as _run_ack
from .detectors_economy import (
    detect_factories,
    detect_obsolete_lines,
    detect_resource_shortage,
    detect_training_balance,
)
from .guard import RedDotGuard as _BaseRedDotGuard
from .detectors_military import (
    _check_territory_loss,
    _read_controlled_land_count,
    detect_air_navy_and_fuel,
    detect_front_collapse,
    detect_headless_armies,
    detect_hostile_landing,
    detect_unassigned_divs,
    detect_wargoals,
)
from .detectors_politics import (
    detect_active_missions,
    detect_focus,
    detect_new_decisions,
    detect_peace_conference,
    detect_pending_events,
    detect_pp_cap,
    detect_research,
    detect_xp_caps,
)
from .rules import (
    AUTO_SOLVABLE_CODES,
    CONFIG,
    DEFAULT_CONFIG,
    NON_IGNORABLE_CODES,
    STRICT_CODES,
    STREAK_LIMITED_CODES,
    _LAST_FOCUS_CANDS,
    _LOCK,
    _LOW_EFFORT_REASONS,
    _PERSIST_STATE,
    _STATES,
    RedDotContext,
    _clear_reddots_caches,
    _date_info,
    _empty_state,
    _force_pause_safe,
    _is_at_war,
    _is_passive_unsolvable_mission,
    _is_paused_fast,
    _make_item,
    _oi_ready,
    _state_key,
    _tier_for,
    load_persisted,
    save_persisted,
)

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = _SS.state_path(_SS.REDDOTS_STATE_NAME)

# 按扫描先后有序排列的红点检测插件注册表（detect_factories 需位于 detect_obsolete_lines 之前以填充 ctx.lines）
DETECTORS: Tuple[Callable[[RedDotContext], List[Dict[str, Any]]], ...] = (
    detect_peace_conference,
    detect_pending_events,
    detect_new_decisions,
    detect_active_missions,
    detect_focus,
    detect_research,
    detect_factories,
    detect_resource_shortage,
    detect_pp_cap,
    detect_xp_caps,
    detect_unassigned_divs,
    detect_headless_armies,
    detect_training_balance,
    detect_air_navy_and_fuel,
    detect_wargoals,
    detect_obsolete_lines,
    detect_front_collapse,
    detect_hostile_landing,
)

_SIGNATURE_SENSITIVE_CODES = frozenset({
    "PENDING_EVENT", "NEW_DECISION", "ACTIVE_MISSION", "ARMY_NO_GENERAL",
    "OBSOLETE_LINE", "CB_AVAILABLE", "JUSTIFY_LOST", "FRONT_COLLAPSE", "HOSTILE_LANDING",
})


def _load_persisted() -> None:
    load_persisted(STATE_PATH)


def _save_persisted() -> None:
    save_persisted(STATE_PATH)


def _get_state(g: Any) -> Dict[str, Any]:
    with _LOCK:
        _load_persisted()
        k = _state_key(g)
        st = _STATES.get(k)
        if st is None:
            st = _empty_state()
            _STATES[k] = st
        return st


def reset_state(g: Any = None, persist: bool = False) -> None:
    with _LOCK:
        if g is None:
            _STATES.clear()
            _PERSIST_STATE["loaded"] = True
        else:
            _STATES.pop(_state_key(g), None)
        if persist:
            _save_persisted()


def configure(**kwargs: Any) -> Dict[str, Any]:
    with _LOCK:
        for k, v in kwargs.items():
            if k in CONFIG and v is not None:
                CONFIG[k] = tuple(int(x) for x in v) if k in ("pp_tiers", "xp_tiers") and isinstance(v, (list, tuple)) else v
        return dict(CONFIG)


def _scan_raw(g: Any, fast: bool = False) -> Dict[str, Any]:
    from read_scope import enter_read_scope

    with enter_read_scope(g):
        return _scan_raw_body(g, fast=fast)


def _scan_raw_body(g: Any, fast: bool = False) -> Dict[str, Any]:
    """统一调度全部红点 Detector（每个检测器独立异常隔离，绝不相互污染）。"""
    try:
        tag = g.player_tag()
        c = g.player()
    except Exception as e:
        return {"ok": False, "error": "player_unreadable: %s" % e, "items": []}

    date_text, date_raw = _date_info(g)
    ctx = RedDotContext(
        g=g, tag=tag, country=c, date_text=date_text, date_raw=date_raw,
        state=_get_state(g), at_war=_is_at_war(g), fast=fast, config=CONFIG,
    )
    items: List[Dict[str, Any]] = []
    for detector in DETECTORS:
        try:
            items.extend(detector(ctx) or ())
        except Exception as _exc:
            _diag_warn('autopilot\\reddots\\engine._scan_raw_body', _exc)
    return {"ok": True, "tag": tag, "date": date_text, "date_raw": date_raw, "at_war": ctx.at_war, "items": items}


def _is_acked(item: Dict[str, Any], acks: Dict[str, Any], now_date_raw: Optional[int]) -> bool:
    code = item["code"]
    rec = acks.get(code)
    if not rec:
        return False
    exp = rec.get("expire_date_raw")
    if exp is not None and now_date_raw is not None and int(now_date_raw) >= int(exp):
        return False
    old_t, cur_t = rec.get("tier"), item.get("tier")
    if isinstance(old_t, (int, float)) and isinstance(cur_t, (int, float)) and cur_t > old_t:
        return False
    if code in _SIGNATURE_SENSITIVE_CODES and rec.get("signature") != item.get("signature"):
        return False
    return True


def _split_ignore_codes(ignore_codes: Any) -> Tuple[set, set]:
    allowed, rejected = set(), set()
    for raw in ignore_codes or ():
        c = str(raw or "").strip().upper()
        if c:
            (rejected if c in NON_IGNORABLE_CODES else allowed).add(c)
    return allowed, rejected


def _update_xp_spend_grace(raw_items: List[Dict[str, Any]], st: Dict[str, Any], now_raw: Optional[int]) -> None:
    """消费 XP >= 10 自动清零连续 ack 计数；单次消费 >= 40 给予 7 天宽限防二次阻断。"""
    acks = st["acks"]
    streaks = st.setdefault("ack_streaks", {})
    last_xp = st.setdefault("last_xp_by_code", {})
    cur_codes = {it["code"] for it in raw_items}
    for it in raw_items:
        ic = it.get("code")
        if ic not in ("ARMY_XP_CAP", "NAVY_XP_CAP", "AIR_XP_CAP"):
            continue
        cur_xp = (it.get("detail") or {}).get("xp")
        if not isinstance(cur_xp, (int, float)):
            continue
        prev_xp = last_xp.get(ic)
        if isinstance(prev_xp, (int, float)) and cur_xp <= prev_xp - 10.0:
            streaks.pop(ic, None)
            if cur_xp <= prev_xp - 40.0 and ic not in acks:
                acks[ic] = {
                    "code": ic, "reason": "auto_xp_spend_grace (%.1f -> %.1f)" % (prev_xp, cur_xp),
                    "snooze_days": 7, "force": False, "tier": it.get("tier"), "signature": it.get("signature"),
                    "ack_date_raw": now_raw, "expire_date_raw": (int(now_raw) + 7 * 24) if now_raw is not None else None,
                    "acked_at": round(time.time(), 1), "auto_grace": True,
                }
        last_xp[ic] = float(cur_xp)
    for old_xc in list(last_xp):
        if old_xc not in cur_codes:
            last_xp.pop(old_xc, None)


def _update_deficit_improvement(raw_items: List[Dict[str, Any]], st: Dict[str, Any]) -> None:
    """训练线减少或步枪显著回升时自动重置 DEFICIT_OVER_TRAINING 连续 ack 计数。"""
    last_def = st.setdefault("last_deficit_state", {})
    streaks = st.setdefault("ack_streaks", {})
    def_item = next((it for it in raw_items if it.get("code") == "DEFICIT_OVER_TRAINING"), None)
    if def_item is None:
        last_def.clear()
        return
    det = def_item.get("detail") or {}
    cur_tl, cur_rf = det.get("training_lines"), det.get("rifles_stockpile")
    prev_tl, prev_rf = last_def.get("training_lines"), last_def.get("rifles_stockpile")
    improved = (isinstance(cur_tl, (int, float)) and isinstance(prev_tl, (int, float)) and cur_tl < prev_tl) or (
        isinstance(cur_rf, (int, float)) and isinstance(prev_rf, (int, float))
        and (cur_rf >= prev_rf + 250.0 or (prev_rf < 200.0 and cur_rf >= 200.0))
    )
    if improved:
        streaks.pop("DEFICIT_OVER_TRAINING", None)
    if isinstance(cur_tl, (int, float)):
        last_def["training_lines"] = int(cur_tl)
    if isinstance(cur_rf, (int, float)):
        last_def["rifles_stockpile"] = float(cur_rf)


def evaluate(g: Any, fast: bool = False, ignore_codes: Any = None) -> Dict[str, Any]:
    """完整评估当前红点，按未签收阻塞项 / 已签收项 / 提醒项分类返回。"""
    ign_allowed, ign_rejected = _split_ignore_codes(ignore_codes)
    with _LOCK:
        raw = _scan_raw(g, fast=fast)
        if not raw.get("ok"):
            return {"ok": False, "error": raw.get("error"), "blocking": [], "acked": [], "advisory": [], "has_blocking": False}
        st = _get_state(g)
        now_raw = raw.get("date_raw")
        acks = st["acks"]
        cur_codes = {it["code"] for it in raw["items"]}
        for bag in (st["braked_sigs"], st.setdefault("ack_streaks", {})):
            for old_c in list(bag):
                if old_c not in cur_codes:
                    bag.pop(old_c, None)
        _update_xp_spend_grace(raw["items"], st, now_raw)
        _update_deficit_improvement(raw["items"], st)

        blocking, acked, advisory, ignored = [], [], [], []
        for it in raw["items"]:
            if it["severity"] == "advisory":
                advisory.append(it)
            elif _is_acked(it, acks, now_raw):
                rec = acks[it["code"]]
                it_c = dict(it)
                it_c["ack"] = {k: rec.get(k) for k in ("reason", "snooze_days", "expire_date_raw")}
                acked.append(it_c)
            elif it["code"] in ign_allowed:
                it_i = dict(it)
                it_i["ignored_for_wait"] = True
                ignored.append(it_i)
            else:
                blocking.append(it)

        out: Dict[str, Any] = {
            "ok": True, "tag": raw["tag"], "date": raw["date"], "date_raw": now_raw, "at_war": raw["at_war"],
            "has_blocking": bool(blocking), "blocking_count": len(blocking),
            "blocking": blocking, "acked": acked, "advisory": advisory, "guard": guard_status(),
        }
        if ignored:
            out["ignored"] = ignored
            out["ignored_codes"] = [x["code"] for x in ignored]
        if ign_rejected:
            out["unignorable_codes"] = sorted(ign_rejected)
        return out


def ack(g: Any, code: Any, reason: Any, snooze_days: Any = None, force: bool = False, persist: bool = True) -> Dict[str, Any]:
    """显式签收单条红点（带反糊弄预算、连续续签上限、严控项与一键可清项保护）。"""
    return _run_ack(
        g, code, reason, snooze_days=snooze_days, force=force, persist=persist,
        evaluate_fn=evaluate, get_state_fn=_get_state, save_fn=_save_persisted,
    )


def ack_many(g: Any, ack_list: Any, persist: bool = True) -> Dict[str, Any]:
    results, all_ok = [], True
    for entry in ack_list or []:
        if not isinstance(entry, dict):
            results.append({"ok": False, "error": "ack 条目必须是 dict"})
            all_ok = False
            continue
        r = ack(g, code=entry.get("code"), reason=entry.get("reason"), snooze_days=entry.get("snooze_days"), force=bool(entry.get("force", False)), persist=False)
        results.append(r)
        if not r.get("ok"):
            all_ok = False
    if persist:
        with _LOCK:
            _save_persisted()
    return {"ok": all_ok, "results": results}


def check_unpause_gate(g: Any, ack_red_dots: Any = None, ensure_paused: bool = True, ignore_red_dots: Any = None) -> Optional[Dict[str, Any]]:
    if not CONFIG.get("enabled", True):
        return None
    if ack_red_dots:
        ack_res = ack_many(g, ack_red_dots)
        if not ack_res.get("ok"):
            return {"ok": False, "blocked_by": "red_dot_ack_failed", "error": "部分红点签收未通过（严控项需 force=True 且必须填写原因）", "ack_results": ack_res["results"]}
    ev = evaluate(g, fast=False, ignore_codes=ignore_red_dots)
    if not ev.get("has_blocking"):
        return None
    paused = _force_pause_safe(g) if ensure_paused else _is_paused_fast(g)
    blocking = ev["blocking"]
    codes = [x["code"] for x in blocking]
    ignorable = [c for c in codes if c not in NON_IGNORABLE_CODES]
    out: Dict[str, Any] = {
        "ok": False, "blocked_by": "red_dots", "paused": paused, "date": ev.get("date"),
        "blocking_count": len(blocking), "blocking_codes": codes,
        "housekeepable_codes": [x["code"] for x in blocking if x.get("housekeepable")],
        "error": "拒绝取消暂停/推进时间：存在 %d 项未处理红点 [%s]。请先调用对应工具清红点，或对确需战略保留的项调用 hoi4_ack_red_dot(code, reason, snooze_days)。" % (len(blocking), ", ".join(codes)),
        "red_dots": blocking, "advisory": ev.get("advisory") or [],
    }
    if ignorable and not ignore_red_dots:
        out["long_run_hint"] = "长跑期间如需仅屏蔽工业/训练类非严控红点而不关闭全局红点守护，可在 hoi4_wait_and_brief 传 ignore_red_dots=%s（或在 Standing Orders 开启 production.enabled=true 自动分配新厂）" % ignorable
    if ev.get("unignorable_codes"):
        out["unignorable_codes"] = ev["unignorable_codes"]
    return out


def format_briefing_section(ev: Any) -> List[str]:
    blocking = (ev or {}).get("blocking") or []
    advisory = (ev or {}).get("advisory") or []
    if not blocking and not advisory:
        return []
    out: List[str] = []
    if blocking:
        out.append("## MUST_RESOLVE（红点门禁，未处理或未 ack_red_dot 禁止推进时间）")
        for it in blocking:
            tag = "[严控]" if it.get("force_ack_only") else ("[可housekeep]" if it.get("housekeepable") else "[待决策]")
            out.append("- %s `%s`: %s" % (tag, it["code"], it["title"]))
            acts = it.get("suggested_actions") or []
            if acts:
                out.append("  -> 建议: %s" % acts[0])
    if advisory:
        out.append("- 红点提醒(不阻塞): %s" % "; ".join("%s(%s)" % (x["code"], x["title"]) for x in advisory[:3]))
    return out


class RedDotGuard(_BaseRedDotGuard):
    """绑定当前引擎模块钩子的后台急刹守护（保持测试对 `evaluate` / `_get_state` / `_force_pause_safe` 猴补丁兼容）。"""

    def __init__(self) -> None:
        super().__init__(
            lambda *a, **kw: evaluate(*a, **kw),
            lambda *a, **kw: _get_state(*a, **kw),
        )

    def poll_once(self, g: Any) -> Optional[Dict[str, Any]]:
        return super().poll_once(g, pause_fn=_force_pause_safe, is_paused_fn=_is_paused_fast)


_GUARD = RedDotGuard()


def start_guard(game_getter: Callable[[], Any], busy_check: Optional[Callable[[], bool]] = None) -> bool:
    return _GUARD.start(game_getter, busy_check=busy_check)


def stop_guard() -> bool:
    return _GUARD.stop()


def guard_status() -> Dict[str, Any]:
    return {
        "enabled": bool(CONFIG.get("enabled", True)),
        "guard_enabled": bool(CONFIG.get("guard_enabled", True)),
        "thread_alive": _GUARD.is_running(),
        "poll_seconds": float(CONFIG.get("guard_poll_seconds", 1.5)),
        "peace_air_navy_block": bool(CONFIG.get("peace_air_navy_block", False)),
        "ticks": _GUARD.ticks,
        "brakes": _GUARD.brakes,
        "last_pause": _GUARD.last_pause,
    }


def summary(g: Any) -> Dict[str, Any]:
    ev = evaluate(g, fast=True)
    return {
        "enabled": bool(CONFIG.get("enabled", True)),
        "has_blocking": bool(ev.get("has_blocking")),
        "blocking_count": int(ev.get("blocking_count") or 0),
        "blocking_codes": [x["code"] for x in (ev.get("blocking") or [])],
        "advisory_codes": [x["code"] for x in (ev.get("advisory") or [])],
        "acked_codes": [x["code"] for x in (ev.get("acked") or [])],
        "guard_last_pause": _GUARD.last_pause,
    }


__all__ = [
    "AUTO_SOLVABLE_CODES", "CONFIG", "DEFAULT_CONFIG", "DETECTORS", "HERE", "NON_IGNORABLE_CODES",
    "STATE_PATH", "STRICT_CODES", "STREAK_LIMITED_CODES", "RedDotContext", "RedDotGuard",
    "evaluate", "ack", "ack_many", "check_unpause_gate", "configure", "format_briefing_section",
    "guard_status", "reset_state", "start_guard", "stop_guard", "summary",
]

# 私有重导出（不列入 __all__；保留 `from x import _name` 兼容，同时让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _LAST_FOCUS_CANDS, _LOW_EFFORT_REASONS, _check_territory_loss, _clear_reddots_caches,
    _is_passive_unsolvable_mission, _make_item, _oi_ready, _read_controlled_land_count, _tier_for,
)
