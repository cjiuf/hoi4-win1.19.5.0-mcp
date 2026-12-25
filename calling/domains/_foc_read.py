# -*- coding: utf-8 -*-
"""国策树读取、前置/互斥解析、详情与进度读取、启停命令及持续国策操作子模块。"""
from __future__ import annotations

import sys

import offsets as O

from ._foc_scripts import (
    extract_prereq_groups,
    load_focus_meta,
    load_focusplan_focuses,
    matched_mutex_keys,
    unmet_prereq_groups,
)
from ._shared import (
    CO_FOCUS_PROGRESS,
    FP_COMPLETED,
    FP_CURRENT,
    NF_ID,
    NF_KEY,
    NF_MUTEX,
    NF_NAME,
    NF_PREREQ,
    _arr,
    _count,
    item_name,
)


def read_focus_info(g, f, name_fn=item_name, count_fn=_count):
    """读取单个 CNationalFocus 基础信息，并在 Windows PE 上用脚本关系覆盖计数。"""
    p = g.p
    info = {
        "key": name_fn(p, f + NF_KEY),
        "name": name_fn(p, f + NF_NAME),
        "id": p.i32(f + NF_ID),
        "ptr": f,
        "prerequisites": count_fn(p, f, NF_PREREQ),
        "mutually_exclusive": count_fn(p, f, NF_MUTEX),
    }
    # Windows PE 下 NF_PREREQ / NF_MUTEX 偏移不指向国策指针数组，须以静态脚本为权威来源。
    if sys.platform == "win32" and info["key"]:
        meta = load_focus_meta(info["key"])
        if meta:
            groups = extract_prereq_groups(meta)
            info["prereq_groups"] = groups
            info["prerequisites"] = len(groups)
            info["mutually_exclusive"] = len(meta.get("mutex") or [])
            info["relationship_source"] = "common/national_focus"
    return info


def _read_focus_keys_at(p, ptr, offset, arr_fn, name_fn):
    """读取挂接在指定指针数组偏移上的非空国策 key 列表。"""
    keys = []
    for item in arr_fn(p, ptr, offset):
        k = name_fn(p, item + NF_KEY)
        if k:
            keys.append(k)
    return keys


def read_focus_prereq_groups(p, f, arr_fn=_arr, name_fn=item_name):
    """读取国策前置组列表：每个前置块内部为 OR 关系，多个块之间为 AND 关系。"""
    return [
        _read_focus_keys_at(p, dep, 0x08, arr_fn, name_fn)
        for dep in arr_fn(p, f, NF_PREREQ)
    ]


def read_focus_mutex_keys(p, f, arr_fn=_arr, name_fn=item_name):
    """读取与当前国策互斥的所有国策 key 列表。"""
    out = []
    for entry in arr_fn(p, f, NF_MUTEX):
        k = name_fn(p, entry + NF_KEY)
        if k:
            out.append(k)
        else:
            out.extend(_read_focus_keys_at(p, entry, 0x08, arr_fn, name_fn))
    return out


def _load_startable_context(g, tag):
    """加载 `only_startable=True` 过滤所需的已完成集合、当前国策指针与静态脚本表。"""
    completed = set(g.completed_focuses(tag))
    prog = g.p.u64(g._c(tag).ptr + CO_FOCUS_PROGRESS)
    cur = g.p.u64(prog + FP_CURRENT) if prog else 0
    static = load_focusplan_focuses() if sys.platform == "win32" else None
    return completed, cur, static


def _is_focus_startable(info, f, completed, cur, static):
    """判定单个国策在静态前置/互斥维度上是否具备启动资格。"""
    k = info["key"]
    if not k or k in completed or (cur and f == cur):
        return False
    if static is None:
        return not info["prerequisites"]
    meta = static.get(k) or {}
    if unmet_prereq_groups(meta, completed):
        return False
    if matched_mutex_keys(meta, completed):
        return False
    return True


def list_focuses(g, tag=None, only_startable=False):
    """枚举国家国策列表；`only_startable=True` 时仅保留未完成且前置/互斥满足的条目。"""
    completed = set()
    cur = 0
    static = None
    if only_startable:
        completed, cur, static = _load_startable_context(g, tag)
    out = []
    for f in g.focus_tree(tag):
        info = g._focus_info(f)
        if only_startable and not _is_focus_startable(info, f, completed, cur, static):
            continue
        info["completed"] = info["key"] in completed
        out.append(info)
    return out


def diagnose_focus_block_reason(g, key, tag=None, name_fn=item_name):
    """诊断指定国策当前无法启动的直接原因；无明显静态阻塞时返回 None。"""
    completed = set(g.completed_focuses(tag))
    if key in completed:
        return "already completed"
    prog = g.p.u64(g._c(tag).ptr + CO_FOCUS_PROGRESS)
    cur = g.p.u64(prog + FP_CURRENT) if prog else 0
    if cur:
        cur_key = name_fn(g.p, cur + NF_KEY)
        if cur_key and cur_key != key:
            return (
                "another focus is already in progress (%s); "
                "call drop_focus (or hoi4_drop_focus) first" % cur_key
            )
    meta = load_focus_meta(key)
    unmet = unmet_prereq_groups(meta, completed)
    if unmet:
        return "prerequisites not met: " + " AND ".join(
            "(" + " OR ".join(grp) + ")" for grp in unmet
        )
    mx = matched_mutex_keys(meta, completed)
    if mx:
        return "mutually exclusive with completed focus %s" % ", ".join(mx)
    return None


def _attach_current_focus_progress(g, prog, info):
    """补充当前进行中国策的推进天数、总耗时、剩余天数与完成百分比。"""
    try:
        days_done = round(g.p.i64(prog + 0x38) / float(O.FIXED), 3)
        cost_days = g._focus_cost_days(info.get("key"))
    except Exception:
        return info
    info["progress"] = days_done
    info["days_done"] = round(days_done, 2)
    info["cost_days"] = cost_days
    if cost_days and cost_days > 0:
        info["days_left"] = round(max(0.0, cost_days - days_done), 2)
        info["percent"] = round(min(100.0, days_done / cost_days * 100.0), 1)
    return info


def read_current_focus(g, tag=None, count_fn=_count):
    """读取当前正在推进的国策详情及已完成国策计数，无进行中国策返回 None。"""
    c = g._c(tag)
    prog = g.p.u64(c.ptr + CO_FOCUS_PROGRESS)
    if not prog:
        return None
    cur = g.p.u64(prog + FP_CURRENT)
    if not cur:
        return None
    info = g._focus_info(cur)
    info["completed_count"] = count_fn(g.p, prog, FP_COMPLETED)
    return _attach_current_focus_progress(g, prog, info)


def _read_live_focus_entry(g, key, tag):
    """尽力从内存国策树中定位国策指针并读取基础字段，失败时返回 (None, {})。"""
    try:
        f = g.find_focus(key, tag)
    except Exception:
        f = None
    if not f:
        return None, {}
    try:
        info = dict(g._focus_info(f) or {})
    except Exception:
        info = {}
    return f, info


def read_focus_detail(g, key, tag=None):
    """聚合单条国策的脚本前置/互斥关系与内存实时指针、名称状态。"""
    import focusplan
    stat = (focusplan.load().get("focuses") or {}).get(key)
    f, info = _read_live_focus_entry(g, key, tag)
    if not stat and not f:
        raise KeyError("no such focus: %s" % key)
    info.setdefault("id", key)
    info.setdefault("key", key)
    groups = (stat or {}).get("prereq_groups") or []
    info["prerequisite_groups"] = groups  # 外层 AND，内层 OR
    info["prerequisite_keys"] = [x for grp in groups for x in grp]
    info["prerequisite_logic"] = (
        " AND ".join("(%s)" % " OR ".join(grp) for grp in groups) if groups else ""
    )
    info["mutually_exclusive_keys"] = (stat or {}).get("mutex") or []
    if stat:
        info["days"] = stat.get("days")
        info["resolution_1936"] = bool(stat.get("research_slot"))
    info["source"] = "script" if stat else "memory"
    info["ptr"] = hex(f) if f else None
    return info


def read_focus_progress(g, tag=None, count_fn=_count):
    """读取国策推进进度、结余天数与已完成数量快照。"""
    p = g.p
    prog = p.u64(g._c(tag).ptr + CO_FOCUS_PROGRESS)
    cur = g.current_focus(tag)
    days_done = round(p.i64(prog + 0x38) / float(O.FIXED), 3) if prog else 0.0
    cost_days = cur.get("cost_days") if isinstance(cur, dict) else None
    if cur and not cost_days:
        cost_days = g._focus_cost_days(cur.get("key"))
    has_cost = bool(cur and cost_days and cost_days > 0)
    days_left = round(max(0.0, cost_days - days_done), 2) if has_cost else None
    pct = round(min(100.0, days_done / cost_days * 100.0), 1) if has_cost else None
    return {
        "current": cur,
        "progress": days_done,
        "days_done": round(days_done, 2),
        "cost_days": cost_days,
        "days_left": days_left,
        "percent": pct,
        "banked_days": round(days_done, 2) if not cur else 0.0,
        "raw_0x38": days_done if prog else None,
        "completed": count_fn(p, prog, FP_COMPLETED) if prog else 0,
    }


def _resolve_set_focus_failure(g, key, tag, result):
    """为未成功切换国策的回执补齐 `reason` 与脚本 `available_trigger` 诊断。"""
    reason = result.get("reason") or g.focus_block_reason(key, tag)
    if reason:
        result["reason"] = reason
        return result
    avail_snip = g._focus_available_snippet(key)
    if avail_snip:
        result["available_trigger"] = avail_snip
        result["reason"] = (
            "the engine did not switch to %s; its script `available` trigger is not met: %s"
            % (key, avail_snip)
        )
        return result
    result["reason"] = (
        "the engine took the command but did not switch the focus; "
        "its `available` trigger (manpower / army ratio / political "
        "power / war state) is the remaining candidate — the same "
        "focus keeps failing until that condition changes"
    )
    return result


def execute_set_focus(g, key, tag=None):
    """通过引擎命令启动指定 key 的国策，并回读验证是否实际切换生效。"""
    c = g._c(tag)
    f = g.find_focus(key, tag)
    if not f:
        raise KeyError("focus not found: %s" % key)
    if sys.platform != "win32":
        raise NotImplementedError("set_focus requires Windows PE 1.19.5.0")
    import cmdwin
    r = cmdwin.set_national_focus(g, f, c.tag_id)
    g._settle()
    prog = g.p.u64(c.ptr + CO_FOCUS_PROGRESS)
    got = g.p.u64(prog + FP_CURRENT) if prog else 0
    r.update({
        "focus": key,
        "current": hex(got) if got else None,
        "ok": bool(r.get("ok")) and got == f,
    })
    if not r["ok"]:
        _resolve_set_focus_failure(g, key, tag, r)
    return r


def execute_set_focus_ptr(g, focus_ptr, tag=None, name_fn=item_name):
    """按实时国策树指针启动国策，并回读确认。"""
    c = g._c(tag)
    f = int(focus_ptr)
    import cmdwin
    p = g.p
    r = cmdwin.set_national_focus(g, f, c.tag_id)
    g._settle()
    prog = p.u64(c.ptr + CO_FOCUS_PROGRESS)
    got = p.u64(prog + FP_CURRENT) if prog else 0
    r.update({
        "focus_ptr": hex(f),
        "current": hex(got) if got else None,
        "ok": bool(r.get("ok")) and got == f,
    })
    if not r["ok"] and not r.get("reason"):
        k = name_fn(p, f + NF_KEY)
        r["reason"] = (
            g.focus_block_reason(k, tag)
            if k else "the pointer does not resolve to a focus in the live tree"
        )
    return r


def execute_drop_focus(g, tag=None):
    """取消当前正在推进的国家国策，并回读确认槽位已清空。"""
    c = g._c(tag)
    before = g.current_focus(tag)
    if not before:
        return {
            "ok": False, "posted": 0, "was": None, "current": None,
            "reason": "no focus in progress",
        }
    import cmdwin
    r = cmdwin.drop_national_focus(g, c.tag_id)
    g._settle()
    prog = g.p.u64(c.ptr + CO_FOCUS_PROGRESS)
    got = g.p.u64(prog + FP_CURRENT) if (prog and FP_CURRENT is not None) else 0
    ok = bool(r.get("ok")) and got == 0
    r.update({
        "was": before.get("key") if isinstance(before, dict) else None,
        "current": hex(got) if got else None,
        "ok": ok,
    })
    if not ok and not r.get("reason") and not r.get("error"):
        r["reason"] = "focus remained active after drop command (game may be paused)"
    return r


def _safe_free_win_cmd(g, cmdwin_mod, cmd):
    """安全释放临时构造的引擎探测命令对象，异常时返回 False。"""
    try:
        cmdwin_mod.free(g, cmd)
        return True
    except Exception:
        return False


def probe_can_start_focus_win(g, focus_ptr, tag_id):
    """通过 Windows PE 干跑 CSetNationalFocusCommand::CanExecute 探测国策是否可启动。"""
    import cmdwin as W
    try:
        cmd = W.make_national_focus(g, int(focus_ptr), int(tag_id))
    except Exception:
        return None
    try:
        return bool(
            g.call(g.p.base + g.VCAN_FOCUS_WIN, (cmd, 0), absolute=True, force=True)
            & 0xFF
        )
    except Exception:
        return None
    finally:
        _safe_free_win_cmd(g, W, cmd)


def list_continuous_focuses(g, name_fn=item_name):
    """遍历全局 CContinuousNationalFocus 目录并返回按通用优先排序的持续国策列表。"""
    p = g.p
    out = []
    for d in g.oi.instances("CContinuousNationalFocus"):
        k = name_fn(p, d + 0x18)
        if not k:
            continue
        out.append({
            "key": k,
            "id": name_fn(p, d + 0x58) or k,
            "name": name_fn(p, d + 0x38),
            "ptr": hex(d),
            "generic": k.startswith("continuous_"),
        })
    out.sort(key=lambda r: (not r["generic"], r["key"]))
    return out


def execute_set_continuous_focus(g, key, tag=None):
    """尝试选择持续国策，并如实上报引擎 CanExecute / 队列回执。"""
    c = g._c(tag)
    rows = g.continuous_focuses(c.tag)
    row = next((r for r in rows if key in (r["key"], r["id"])), None)
    if row is None:
        raise KeyError(
            "no such continuous focus: %s (available: %s)"
            % (key, ", ".join(r["key"] for r in rows))
        )
    if not row["generic"]:
        return {
            "ok": False, "focus": key, "queued": False,
            "error": (
                "%s is a country-specific continuous focus and is not offered to %s"
                % (key, c.tag)
            ),
        }
    cmd = g.cmd.make("SetContinuousFocus", tag=c.tag_id, focus_ptr=int(row["ptr"], 16))
    rv = g.cmd.post(cmd)
    g._settle(0.4)
    ok = bool(rv & 0xFF) if isinstance(rv, int) else False
    return {
        "ok": ok, "focus": key, "queued": ok, "verified": False,
        "error": "" if ok else (
            "engine refused CSetContinuousFocusCommand::CanExecute: this "
            "build wants the per-country CContinuousFocusItem, not the "
            "definition pointer; select it in the UI instead"
        ),
    }


def execute_drop_continuous_focus(g, tag=None):
    """投递取消当前持续国策的引擎命令并返回结果。"""
    c = g._c(tag)
    cmd = g.cmd.make("DropContinuousFocus", tag=c.tag_id)
    rv = g.cmd.post(cmd)
    g._settle(0.4)
    return {
        "ok": bool(rv & 0xFF) if isinstance(rv, int) else False,
        "error": getattr(g.cmd, "last_error", ""),
    }
