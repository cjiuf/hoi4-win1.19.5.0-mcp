# -*- coding: utf-8 -*-
"""Standing Orders 会话状态持久化、签收心跳与简报摘要格式化。"""
from __future__ import annotations
from autopilot._diag_util import warn_exc as _diag_warn

import json
import os
import threading
import time

import session_state as _SS

from .predicates import _extract_core_laws, _safe_date_default
from .registry import DEFAULT_MAX_AUTOPILOT_DAYS, MAX_JOURNAL_ENTRIES, hook

STATE_PATH = _SS.state_path(_SS.AUTOPILOT_STATE_NAME)

_LOCK = threading.RLock()
_MEM_STATES = {}  # (pid, tag) -> state dict
_PERSIST_LOADED = False


def _clear_autopilot_caches():
    global _PERSIST_LOADED
    with _LOCK:
        _MEM_STATES.clear()
        _PERSIST_LOADED = False


_SS.register_cache("autopilot._MEM_STATES", _clear_autopilot_caches)


def _state_key(g, tag=None):
    pid = getattr(getattr(g, "p", None), "pid", None)
    t = tag
    if not t:
        try:
            t = g.player_tag()
        except Exception:
            t = None
    return (int(pid) if pid is not None else 0, str(t or "?").upper())


def _safe_date(g):
    return hook("_safe_date", _safe_date_default)(g)


def _load_persisted():
    global _PERSIST_LOADED
    if _PERSIST_LOADED:
        return
    _PERSIST_LOADED = True
    path = hook("STATE_PATH", STATE_PATH)
    if not os.path.isfile(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        if not isinstance(raw, dict):
            return
        for k_str, st in (raw.get("states") or {}).items():
            if not isinstance(st, dict) or ":" not in k_str:
                continue
            pid_s, tag = k_str.split(":", 1)
            try:
                key = (int(pid_s), tag.upper())
            except ValueError:
                continue
            _MEM_STATES[key] = st
    except Exception as _exc:
        _diag_warn('autopilot\\orders\\state._load_persisted', _exc)


def _save_persisted():
    path = hook("STATE_PATH", STATE_PATH)
    try:
        payload = {"version": 1, "states": {"%d:%s" % (pid, tag): st for (pid, tag), st in _MEM_STATES.items()}}
        _SS.ensure_parent(path)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception as _exc:
        _diag_warn('autopilot\\orders\\state._save_persisted', _exc)


def _check_session_continuity(g, st):
    """检测是否换档/日期倒退；若已跨局则自动作废旧 Standing Orders。"""
    if not st or not st.get("active"):
        return False
    cur_raw = _safe_date(g).get("raw")
    last_raw = st.get("last_tick_date_raw") or st.get("started_date_raw")
    if cur_raw is not None and last_raw is not None:
        if int(cur_raw) < int(last_raw) or (int(cur_raw) - int(last_raw)) > 365 * 24:
            st["active"] = False
            st["deactivated_reason"] = "save_date_discontinuity"
            hook("_save_persisted", _save_persisted)()
            return False
    return True


def get_active_state(g, tag=None):
    """获取当前会话生效中的 Standing Orders 状态，无激活则返回 None。"""
    _SS.sync(g)
    with _LOCK:
        hook("_load_persisted", _load_persisted)()
        st = _MEM_STATES.get(_state_key(g, tag=tag))
        if st is None or not _check_session_continuity(g, st):
            return None
        return st


def is_active(g, tag=None):
    """判断当前进程/国家是否已激活 Standing Orders。"""
    return hook("get_active_state", get_active_state)(g, tag=tag) is not None


def _append_journal(st, date_text, phase, domain, action, ok=True, detail=None):
    rec = {"date": date_text, "phase": phase, "domain": domain, "action": action, "ok": bool(ok)}
    if detail is not None:
        rec["detail"] = detail
    j = st.setdefault("journal", [])
    j.append(rec)
    if len(j) > MAX_JOURNAL_ENTRIES:
        del j[:-MAX_JOURNAL_ENTRIES]
    return rec


def clear_standing_orders(g, reason="", tag=None):
    """停用并清空当前会话的 Standing Orders。"""
    k = _state_key(g, tag=tag)
    with _LOCK:
        hook("_load_persisted", _load_persisted)()
        st = _MEM_STATES.get(k)
        was_active = bool(st and st.get("active"))
        if st is not None:
            st["active"] = False
            st["deactivated_reason"] = str(reason or "manual_clear")
            st["updated_at"] = time.time()
            hook("_save_persisted", _save_persisted)()
    return {"ok": True, "was_active": was_active, "reason": str(reason or "manual_clear")}


def _read_ack_baselines(g, tag):
    """0 注入纯只读抓取当前核心法案、执政意识形态与 PP。"""
    out = {}
    try:
        if hasattr(g, "politics"):
            pol = g.politics(tag) or {}
            active_keys = {str(k) for k in (pol.get("active_ideas") or ()) if k}
            if active_keys:
                laws = _extract_core_laws(active_keys)
                if laws:
                    out["core_laws"] = laws
            if pol.get("ruling_ideology") or pol.get("ruling_party"):
                out["ruling_ideology"] = str(pol.get("ruling_ideology") or pol.get("ruling_party"))
            if pol.get("political_power") is not None:
                out["political_power"] = float(pol["political_power"])
    except Exception as _exc:
        _diag_warn('autopilot\\orders\\state._read_ack_baselines', _exc)
    return out


def _sync_ack_state_locked(g, st, d, my_tag, cur_base, reason, extend_max_days):
    extended, synced = False, {}
    if d.get("raw") is not None:
        st["last_heartbeat_date_raw"] = d["raw"]
        if extend_max_days:
            st["started_date_raw"] = d["raw"]
            st["days_elapsed"] = 0.0
            extended = True
    if cur_base.get("core_laws"):
        old_laws, new_laws = dict(st.get("known_core_laws") or {}), dict(cur_base["core_laws"])
        if new_laws != old_laws:
            synced["core_laws"] = {"from": old_laws, "to": new_laws}
        st["known_core_laws"] = new_laws
    if cur_base.get("ruling_ideology"):
        old_ideo, new_ideo = st.get("known_ruling_ideology"), cur_base["ruling_ideology"]
        if old_ideo != new_ideo:
            synced["ruling_ideology"] = {"from": old_ideo, "to": new_ideo}
        st["known_ruling_ideology"] = new_ideo
    if "political_power" in cur_base:
        st["last_pp"] = cur_base["political_power"]
    st["no_progress_streak"] = 0
    last_trig = st.get("last_wake_trigger") or ()
    if any("weak_infantry_template" in str(x) for x in last_trig):
        st["weak_template_warned"] = True
    if any("FRONT_COLLAPSE" in str(x) for x in last_trig):
        try:
            from autopilot.reddots import engine as _rd_ack
            cur_land = _rd_ack._read_controlled_land_count(g, my_tag)
            if cur_land is not None and d.get("raw") is not None:
                st["territory_ring"] = [[int(d["raw"]) // 24, int(d["raw"]), int(cur_land)]]
                synced["territory_provinces"] = int(cur_land)
        except Exception as _exc:
            _diag_warn('autopilot\\orders\\state._sync_ack_state_locked', _exc)
    st["last_wake_trigger"] = None
    if reason:
        jdet = {"reason": str(reason)[:200], "extend_max_days": extended}
        if synced:
            jdet["synced_baselines"] = synced
        _append_journal(
            st, d.get("text"), st.get("current_phase"), "system",
            "ack_wakeup" + (":extend_max" if extended else ""), ok=True, detail=jdet,
        )
    st["updated_at"] = time.time()
    hook("_save_persisted", _save_persisted)()
    return extended, synced


def acknowledge_wakeup(g, tag=None, reason=None, extend_max_days=False):
    """模型收到心跳或熔断唤醒并检查完毕后签收放行（0 引擎注入、免前台窗口）。"""
    st = hook("get_active_state", get_active_state)(g, tag=tag)
    if not st:
        return {"ok": False, "active": False, "error": "当前会话未激活 Standing Orders"}
    d = _safe_date(g)
    compiled = st["profile"]
    kf = compiled["kernel_floor"]
    my_tag = tag or compiled.get("tag")
    cur_base = _read_ack_baselines(g, my_tag)
    with _LOCK:
        extended, synced = _sync_ack_state_locked(g, st, d, my_tag, cur_base, reason, extend_max_days)
    cur_raw, start_raw = d.get("raw"), st.get("started_date_raw")
    days_el = round(max(0.0, (int(cur_raw) - int(start_raw)) / 24.0), 2) if (cur_raw is not None and start_raw is not None) else 0.0
    out = {
        "ok": True, "active": True, "acked": True, "date": d.get("text"),
        "reason": str(reason or "manual_checkin_ok"), "extended_max_days": extended,
        "days_elapsed": days_el, "days_until_heartbeat": float(kf["heartbeat_days"]),
        "days_until_max": round(max(0.0, float(kf["max_autopilot_days"]) - days_el), 1),
    }
    if synced:
        out["synced_baselines"] = synced
    return out


def status(g, tag=None, journal_limit=15):
    """只读查看当前会话的 Standing Orders 状态、阶段、内核地板与最近 journal。"""
    st = hook("get_active_state", get_active_state)(g, tag=tag)
    if not st:
        return {"ok": True, "active": False, "note": "当前会话未激活 Standing Orders"}
    compiled = st["profile"]
    kf = compiled["kernel_floor"]
    d = _safe_date(g)
    days_elapsed, since_hb = st.get("days_elapsed", 0.0), 0.0
    if d.get("raw") is not None:
        if st.get("started_date_raw") is not None:
            days_elapsed = round(max(0.0, (int(d["raw"]) - int(st["started_date_raw"])) / 24.0), 2)
        hb_raw = st.get("last_heartbeat_date_raw") or st.get("started_date_raw")
        if hb_raw is not None:
            since_hb = round(max(0.0, (int(d["raw"]) - int(hb_raw)) / 24.0), 2)
    tail_rows = list((st.get("journal") or [])[-int(journal_limit or 15):])
    cur_phase = st.get("current_phase")
    return {
        "ok": True, "active": True, "name": compiled.get("name"), "tag": compiled.get("tag"),
        "phase": cur_phase, "current_phase": cur_phase,
        "phases": [p["name"] for p in compiled.get("phases") or ()],
        "sticky_floor_index": st.get("sticky_floor_index"),
        "compiled_at_date": st.get("compiled_at_date"),
        "days_elapsed": days_elapsed,
        "days_until_max": round(max(0.0, float(kf["max_autopilot_days"]) - days_elapsed), 1),
        "days_until_heartbeat": round(max(0.0, float(kf["heartbeat_days"]) - since_hb), 1),
        "ticks": st.get("ticks", 0), "no_progress_streak": st.get("no_progress_streak", 0),
        "kernel_floor": dict(kf), "last_wake_trigger": st.get("last_wake_trigger"),
        "journal": list(tail_rows), "journal_tail": tail_rows,
    }


def format_briefing_section(st_summary):
    """将激活的 Standing Orders 摘要渲染为 1~2 行高密度 Markdown（未激活时不占 token）。"""
    if not isinstance(st_summary, dict) or not st_summary.get("active"):
        return []
    lines = [
        "- **自动驾驶 (Standing Orders)**: `%s` | 阶段=`%s` | 已跑 %s/%s天 | 距心跳 %s天 | ticks=%s"
        % (
            st_summary.get("name") or "default",
            st_summary.get("current_phase") or "?",
            st_summary.get("days_elapsed", 0),
            (st_summary.get("kernel_floor") or {}).get("max_autopilot_days", DEFAULT_MAX_AUTOPILOT_DAYS),
            st_summary.get("days_until_heartbeat", "?"),
            st_summary.get("ticks", 0),
        )
    ]
    recent_ops = [
        "%s:%s%s" % (x.get("domain"), x.get("action"), "" if x.get("ok", True) else "[FAIL]")
        for x in (st_summary.get("journal_tail") or [])[-5:]
        if x.get("domain") not in ("system",)
    ]
    if recent_ops:
        lines.append("  - 最近自动执行: " + " | ".join(recent_ops))
    return lines
