# -*- coding: utf-8 -*-
"""正在进行的正当化活动读取（全量 justifying 与 O(1)/毫秒级 justifying_fast）。"""
from __future__ import annotations

import struct
import sys

import offsets as O
from session_state import make_facade_hook as _mk_facade_hook
dip_hook = _mk_facade_hook(("diplomacy", "calling.diplomacy"))
from diplomacy_sub.timed_activities import (
    WARGOAL_DAILY_PP,
    _TRACKED_ACTIVITIES,
    _add_game_days,
    _country_timed_activities,
    _win_direct_timed_activities,
    track_activity_ptr,
)
from diplomacy_sub.wargoals import tag_index

_PTR_MIN = 0x10000
_PTR_MAX = 0x7F0000000000


def _raw_date_to_str(raw_val):
    """将 CBaseTimedActivity 内部的 CGameDate (+0x38/+0x50) 转成 'YYYY.MM.DD'；无效哨兵返回 None。"""
    try:
        rv = int(raw_val)
        # 1930..2020 合理游戏小时范围；无效哨兵为 0 或极大负数
        if not (16_000_000 <= rv <= 18_500_000):
            return None
        from api_clock_scan import date_to_parts
        y, m, d, _h = date_to_parts(rv)
        if 1930 <= y <= 2020:
            return "%04d.%02d.%02d" % (y, m, d)
    except (ImportError, TypeError, ValueError):
        return None
    return None


def _build_idx2tag(g):
    """构建国家整数索引 -> TAG 映射，优先复用 combat 缓存，回退逐国 tag_index。"""
    idx2tag = {}
    try:
        import combat as _cb
        idx2tag = _cb._country_id_map(g) or {}
    except Exception:
        idx2tag = {}
    if idx2tag:
        return idx2tag
    ti_fn = dip_hook("tag_index", tag_index)
    try:
        tags = g.tags() or ()
    except Exception:
        return {}
    for t in tags:
        try:
            idx2tag[ti_fn(g, t)] = t
        except (OSError, struct.error, KeyError, AttributeError, TypeError, ValueError, RuntimeError):
            continue
    return idx2tag


def _safe_cur_date_raw(g):
    """安全读取当前游戏原始小时时间戳。"""
    try:
        return int(g.date_raw())
    except Exception:
        return None


def _sort_justifying_rows(rows):
    """多条正当化活动按剩余天数升序排列，优先展示最快到期的借口。"""
    rows.sort(
        key=lambda r: (
            float("inf") if r.get("days_left") is None else float(r["days_left"]),
            str(r.get("target") or ""),
        )
    )


def _bust_negative_activity_cache(g, cache_name):
    """仅驱逐 CTimedWargoalActivity 的空缓存项，避免事件刚发生时读到过期的空列表。"""
    c = getattr(getattr(g, "oi", None), cache_name, None)
    if c and "CTimedWargoalActivity" in c and not c["CTimedWargoalActivity"][1]:
        c.pop("CTimedWargoalActivity", None)


def _fallback_rtti_activities(g):
    """按 instances -> live_instances -> deep_instances 顺序回退查找正当化活动。"""
    oi = getattr(g, "oi", None)
    _bust_negative_activity_cache(g, "_live_cache")
    live_fn = getattr(oi, "live_instances", None)
    seen = list(live_fn("CTimedWargoalActivity")) if callable(live_fn) else []
    if seen:
        return seen
    _bust_negative_activity_cache(g, "_deep_cache")
    try:
        deep_fn = getattr(oi, "deep_instances", None)
        return list(deep_fn("CTimedWargoalActivity")) if callable(deep_fn) else []
    except Exception:
        return []


def _collect_full_activity_instances(g, is_pe):
    """收集全量 justifying 所需活动实例，返回 (instances, win_authoritative_empty)。"""
    if is_pe:
        direct_fn = dip_hook("_win_direct_timed_activities", _win_direct_timed_activities)
        direct, has_flag, direct_ok = direct_fn(g, want=None)
        if direct:
            return direct, False
        if direct_ok and not has_flag:
            return [], True
        inst_fn = getattr(getattr(g, "oi", None), "instances", None)
        if callable(inst_fn):
            try:
                indexed = [(None, a) for a in (inst_fn("CTimedWargoalActivity") or ())]
                if indexed:
                    return indexed, False
            except (OSError, KeyError, AttributeError, TypeError, ValueError, RuntimeError) as _ie:
                import diag as _diag
                _diag.warn("diplomacy.justifying.instances", _ie)
    else:
        direct = dip_hook("_country_timed_activities", _country_timed_activities)(g)
        if direct:
            return direct, False
    return _fallback_rtti_activities(g), False


def _read_activity_src_tgt(p, a, owner, idx2tag, is_pe):
    """按平台读取活动发起国 TAG 与目标国索引。"""
    if is_pe:
        return idx2tag.get(p.i32(a + 0x10)), p.i32(a + 0x14)
    tgt = p.i32(a + 0x10)
    src_tag = owner if owner else idx2tag.get(p.i32(a + 0x0C))
    return src_tag, tgt


def _compute_remaining_days(total, per, done, end_date_raw, end_date_str, cur_date_raw):
    """对齐 CBaseTimedActivity::GetDaysLeft，取进度剩余天数与截止日差值的较小者。"""
    rem_raw = max(0.0, total - done)
    days_by_progress = (rem_raw / per) if per > 1e-6 else rem_raw
    days = days_by_progress
    if end_date_str is not None and cur_date_raw is not None and end_date_raw is not None:
        days_by_end = max(0.0, (end_date_raw - cur_date_raw) / 24.0)
        if days_by_end < days:
            days = days_by_end
    return max(0.0, round(days, 2)), days_by_progress


def _is_paused_by_pp(g, src_tag, per):
    """判定发起国当前 PP 是否低于每日消耗门槛（导致正当化暂停）。"""
    try:
        if per > 0 and hasattr(g, "country"):
            src_pp = getattr(g.country(src_tag), "political_power", None)
            if src_pp is not None and float(src_pp) < float(per):
                return True
    except (OSError, KeyError, AttributeError, TypeError, ValueError, RuntimeError):
        return False
    return False


def _compute_full_eta(g, days, days_by_progress, end_str, end_raw, cur_date_raw):
    """推导正当化预计完成日期字符串。"""
    if end_str and cur_date_raw is not None and (end_raw - cur_date_raw) / 24.0 <= days_by_progress + 0.5:
        return end_str
    if days is not None:
        return dip_hook("_add_game_days", _add_game_days)(g, days)
    return None


def _decode_full_activity(g, p, item, idx2tag, cur_date_raw, is_pe):
    """解码单条 CTimedWargoalActivity 完整信息，无效时返回 None。"""
    owner, a = item if isinstance(item, tuple) else (None, item)
    src_tag, tgt = _read_activity_src_tgt(p, a, owner, idx2tag, is_pe)
    if tgt not in idx2tag or not src_tag or src_tag == idx2tag.get(tgt):
        return None
    total = p.i64(a + 0x18) / O.FIXED
    per = p.i64(a + 0x20) / O.FIXED
    done = p.i64(a + 0x28) / O.FIXED

    start_raw, end_raw = None, None
    try:
        start_raw = int(p.i32(a + 0x38))
    except (OSError, struct.error, KeyError, AttributeError, TypeError, ValueError, RuntimeError):
        start_raw = None
    try:
        end_raw = int(p.i32(a + 0x50))
    except (OSError, struct.error, KeyError, AttributeError, TypeError, ValueError, RuntimeError):
        end_raw = None
    start_str = _raw_date_to_str(start_raw) if start_raw is not None else None
    end_str = _raw_date_to_str(end_raw) if end_raw is not None else None

    days, days_by_progress = _compute_remaining_days(total, per, done, end_raw, end_str, cur_date_raw)
    eta = _compute_full_eta(g, days, days_by_progress, end_str, end_raw, cur_date_raw)
    dip_hook("track_activity_ptr", track_activity_ptr)(g, a)
    return {
        "ptr": hex(a),
        "from": src_tag,
        "target": idx2tag[tgt],
        "field_0x14": p.i32(a + 0x14),
        "source_class": "CTimedWargoalActivity",
        "days_left": days,
        "eta_date": eta,
        "start_date": start_str,
        "end_date": end_str,
        "progress_days": round(done, 2),
        "total_days": round(total, 2),
        "per_day": round(per, 3),
        "paused_by_pp": _is_paused_by_pp(g, src_tag, per),
        "progress": round(min(1.0, done / total), 3) if total > 0 else None,
        "remaining_pp_drain": round(days * WARGOAL_DAILY_PP, 1) if days is not None else None,
        "states_in_activity": p.i32(a + 0x74),
    }


def _scan_queued_wargoal_actions(g, p, idx2tag):
    """扫描已入队但引擎尚未生成 CTimedWargoalActivity 的 CGenerateWarGoalAction。"""
    try:
        left = g.oi.deep_instances("CGenerateWarGoalAction")
    except Exception:
        left = g.oi.live_instances("CGenerateWarGoalAction")
    out = []
    for act in left:
        try:
            src, tgt = p.i32(act + 0x10), p.i32(act + 0x18)
            if src in idx2tag and tgt in idx2tag and src != tgt:
                out.append({
                    "ptr": hex(act),
                    "from": idx2tag[src],
                    "target": idx2tag[tgt],
                    "source_class": "CGenerateWarGoalAction",
                    "days_left": None,
                    "eta_date": None,
                    "note": "queued, engine has not created the timed activity yet",
                })
        except (OSError, struct.error, KeyError, AttributeError, TypeError, ValueError, RuntimeError):
            continue
    return out


def justifying(g, include_queued=False):
    """所有正在进行的正当化（读引擎真实对象，Windows PE 优先 O(1) 直读零堆扫描）。"""
    custom = getattr(g, "_mock_justifying", None)
    if custom is not None:
        raw = custom(None) if callable(custom) else list(custom)
        return [dict(r) for r in (raw or []) if isinstance(r, dict)]

    p = g.p
    is_pe = sys.platform == "win32"
    insts, win_auth_empty = _collect_full_activity_instances(g, is_pe)
    if not insts and win_auth_empty and not include_queued:
        return []

    idx2tag = _build_idx2tag(g)
    cur_date_raw = _safe_cur_date_raw(g) if insts else None
    out = []
    for item in insts:
        try:
            rec = _decode_full_activity(g, p, item, idx2tag, cur_date_raw, is_pe)
            if rec is not None:
                out.append(rec)
        except (OSError, struct.error, KeyError, AttributeError, TypeError, ValueError, RuntimeError):
            continue
    _sort_justifying_rows(out)
    if not out and (include_queued or not win_auth_empty):
        out.extend(_scan_queued_wargoal_actions(g, p, idx2tag))
    return out


def _filter_mock_justifying_fast(custom, tag, want):
    """处理离线单测通过 g._mock_justifying 注入的快速正当化数据。"""
    raw = custom(tag) if callable(custom) else list(custom)
    out = []
    for r in (raw or []):
        if not isinstance(r, dict):
            continue
        sc = r.get("source_class")
        if sc and sc != "CTimedWargoalActivity":
            continue
        if want and str(r.get("from") or "").upper() != want:
            continue
        out.append(dict(r))
    return out


def _collect_rtti_fast_ptrs(g, add_fn):
    """从已就绪 g._oi 的轻量索引补充候选活动指针（绝不调 deep_instances）。"""
    oi = getattr(g, "_oi", None)
    if oi is None:
        return
    for fn_name in ("instances", "live_instances"):
        fn = getattr(oi, fn_name, None)
        if not callable(fn):
            continue
        try:
            for a in (fn("CTimedWargoalActivity") or ()):
                add_fn(a)
        except Exception:
            continue


def _collect_fast_candidate_ptrs(g, pid, want, tracked):
    """合并追踪缓存、Windows O(1) 直读及必要时的轻量 RTTI 候选指针。"""
    cand_ptrs = []
    seen = set()

    def _add(addr):
        try:
            a = int(addr)
        except Exception:
            return
        if (_PTR_MIN < a < _PTR_MAX) and a not in seen:
            seen.add(a)
            cand_ptrs.append(a)

    if sys.platform == "win32":
        for a in list(tracked.get(pid) or ()):
            _add(a)
        direct_fn = dip_hook("_win_direct_timed_activities", _win_direct_timed_activities)
        direct_ptrs, has_just_flag, direct_ok = direct_fn(g, want=want)
        for _owner, a in direct_ptrs:
            _add(a)
        if (not direct_ok) or (has_just_flag and not direct_ptrs):
            _collect_rtti_fast_ptrs(g, _add)
    else:
        for _owner, a in dip_hook("_country_timed_activities", _country_timed_activities)(g):
            _add(a)
    return cand_ptrs


def _decode_fast_activity(g, p, oi, a, idx2tag, cur_date_raw, is_pe, want):
    """校验并解码单条快速正当化记录，返回 (record_or_None, is_stale)。"""
    if oi is not None:
        cls_nm = oi.class_of(a)
        if cls_nm is not None and cls_nm != "CTimedWargoalActivity":
            return None, True
    src_tag, tgt_id = _read_activity_src_tgt(p, a, None, idx2tag, is_pe)
    tgt_tag = idx2tag.get(tgt_id)
    if not src_tag or not tgt_tag or src_tag == tgt_tag:
        return None, True
    total = p.i64(a + 0x18) / O.FIXED
    per = p.i64(a + 0x20) / O.FIXED
    done = p.i64(a + 0x28) / O.FIXED
    if not (1.0 <= total <= 5000.0) or done < -1.0 or done > total + 10.0:
        return None, True
    try:
        end_raw = int(p.i32(a + 0x50))
    except Exception:
        end_raw = None
    end_str = _raw_date_to_str(end_raw) if end_raw is not None else None
    days, _ = _compute_remaining_days(total, per, done, end_raw, end_str, cur_date_raw)
    if days <= 0.0 and done >= total - 0.01:
        return None, True
    dip_hook("track_activity_ptr", track_activity_ptr)(g, a)
    if want and str(src_tag).upper() != want:
        return None, False
    eta = end_str or dip_hook("_add_game_days", _add_game_days)(g, days)
    return {
        "ptr": hex(a),
        "from": src_tag,
        "target": tgt_tag,
        "source_class": "CTimedWargoalActivity",
        "days_left": days,
        "eta_date": eta,
        "progress_days": round(done, 2),
        "total_days": round(total, 2),
        "progress": round(min(1.0, done / total), 3) if total > 0 else None,
    }, False


def justifying_fast(g, tag=None):
    """供 1.5s 轮询与红点 fast 巡检使用的 O(1)/毫秒级正当化查询（绝不触发 deep_instances 全堆慢扫）。"""
    want = str(tag).upper() if tag else None
    custom = getattr(g, "_mock_justifying", None)
    if custom is not None:
        return _filter_mock_justifying_fast(custom, tag, want)

    p = getattr(g, "p", None)
    if p is None:
        return []

    pid = int(getattr(p, "pid", 0) or 0)
    tracked = dip_hook("_TRACKED_ACTIVITIES", _TRACKED_ACTIVITIES)
    cand_ptrs = _collect_fast_candidate_ptrs(g, pid, want, tracked)
    if not cand_ptrs:
        return []

    idx2tag = _build_idx2tag(g)
    if not idx2tag:
        return []

    cur_date_raw = _safe_cur_date_raw(g)
    oi = getattr(g, "_oi", None)
    is_pe = sys.platform == "win32"
    out = []
    stale = set()
    for a in cand_ptrs:
        try:
            rec, is_stale = _decode_fast_activity(g, p, oi, a, idx2tag, cur_date_raw, is_pe, want)
            if is_stale:
                stale.add(a)
            elif rec is not None:
                out.append(rec)
        except Exception:
            stale.add(a)

    if stale and pid in tracked:
        tracked[pid].difference_update(stale)
    _sort_justifying_rows(out)
    return out
