# -*- coding: utf-8 -*-
"""和平会议可索取选项缓存、多战败国诉求保序合并提交与旧版回放接口模块。"""
from __future__ import annotations

import struct

import cmdwin

from . import commands as CMD
from . import constants as C
from . import reader as R
from session_state import make_facade_hook as _mk_facade_hook
pw_hook = _mk_facade_hook(("peacewin", "calling.peacewin"))
def _clear_options_cache(g):
    """清空挂在 Game 实例上的和会选项只读缓存。"""
    if hasattr(g, "_peace_opts_cache"):
        g._peace_opts_cache.clear()
    g._peace_opts_conf = None


def _get_options_cache(g, conf):
    """按 `(pid, conf_ptr)` 隔离获取或重置和会选项缓存字典，防止跨会议串值。"""
    pid = getattr(getattr(g, "p", None), "pid", None)
    conf_sig = (pid, int(conf))
    if getattr(g, "_peace_opts_conf", None) != conf_sig:
        g._peace_opts_conf = conf_sig
        g._peace_opts_cache = {}
    cache = getattr(g, "_peace_opts_cache", None)
    if cache is None:
        cache = {}
        g._peace_opts_cache = cache
    return cache


def _build_option_rows(g, acts, kind):
    """将引擎构造出的 CPeaceAction* 列表转换为去重且含州名的选项字典列表。"""
    desc_fn = pw_hook("describe", CMD.describe)
    rows = []
    seen_states = set()
    for act in acts:
        if not (0x10000 < act < 0x7F0000000000) or (act & 7):
            continue
        d = desc_fn(g, act)
        sid = d.get("state")
        if kind == "state":
            if sid in seen_states:
                continue
            if sid is not None:
                seen_states.add(sid)
        sname = None
        if sid is not None and sid > 0:
            try:
                det = g.state_detail(int(sid)) or {}
                sname = det.get("name")
            except Exception:
                sname = None
        rows.append({
            "state": sid,
            "name": sname,
            "type": d.get("type"),
            "cost": d.get("cost"),
            "act": hex(int(d["act"])),
            "extra": d.get("extra"),
        })
    return rows


def options(g, loser_idx, winner_idx=None, kind="state", refresh=False):
    """列出当前和平会谈中可向某战败国索取的地区选项（按会议隔离缓存，避免堆泄漏）。"""
    kind = str(kind or "state")
    if kind not in C.SAFE_OPTION_KINDS:
        return {
            "ok": False,
            "error": (
                "kind=%r is not safe for peace_options builder "
                "(allowed: %s; puppet/navy builders crash outside window context)"
                % (kind, ", ".join(C.SAFE_OPTION_KINDS))
            ),
        }
    conf = pw_hook("live_conference", R.live_conference)(g)
    if not conf:
        _clear_options_cache(g)
        return {"ok": False, "error": "no peace conference is open"}

    winner_idx = int(g.player_tag_id()) if winner_idx is None else int(winner_idx)
    if winner_idx <= 0:
        return {"ok": False, "error": "invalid winner country index (%d); must be > 0" % winner_idx}
    loser_idx = int(loser_idx)

    cache = _get_options_cache(g, conf)
    key = (winner_idx, loser_idx, kind)
    if (not refresh) and key in cache:
        rows = cache[key]
        return {
            "ok": True,
            "conf": hex(int(conf)),
            "winner_idx": winner_idx,
            "loser_idx": loser_idx,
            "kind": kind,
            "cached": True,
            "count": len(rows),
            "options": [dict(r) for r in rows],
        }

    acts = pw_hook("build_actions", CMD.build_actions)(g, loser_idx, kind, winner_idx=winner_idx)
    rows = _build_option_rows(g, acts, kind)
    cache[key] = rows
    return {
        "ok": True,
        "conf": hex(int(conf)),
        "winner_idx": winner_idx,
        "loser_idx": loser_idx,
        "kind": kind,
        "cached": False,
        "count": len(rows),
        "options": [dict(r) for r in rows],
    }


def _normalize_wanted_states(states):
    """去重并严格保留调用方指定的州优先级顺序；显式传空列表时抛 ValueError。"""
    if states is None:
        return None
    wanted = []
    seen = set()
    for s in states:
        si = int(s)
        if si not in seen:
            seen.add(si)
            wanted.append(si)
    if not wanted:
        raise ValueError("states subset cannot be an empty list; omit `states` to demand all")
    return wanted


def _collect_new_actions(g, p, winner_idx, loser_idx, kinds, wanted_states):
    """按 kinds 调用构造器并按 wanted_states 严格保序装配本次新动作列表。"""
    build_fn = pw_hook("build_actions", CMD.build_actions)
    new_acts = []
    available_states = []
    matched_states = []
    for kind in kinds:
        built = [
            act for act in build_fn(g, loser_idx, kind, winner_idx=winner_idx)
            if (0x10000 < act < 0x7F0000000000) and (act & 7) == 0
        ]
        if kind != "state":
            new_acts.extend(built)
            continue
        state_to_act = {}
        for act in built:
            sid = int(p.i32(act + 0x48))
            if sid not in state_to_act:
                state_to_act[sid] = act
                available_states.append(sid)
        order = wanted_states if wanted_states is not None else available_states
        for sid in order:
            act = state_to_act.get(sid)
            if act is not None:
                matched_states.append(sid)
                new_acts.append(act)
    return new_acts, available_states, matched_states


def _group_states_by_loser(act_keys, idx_map):
    """将 `(atype, lidx, sid)` 列表按战败国 TAG 聚合为 `{tag: [sid, ...]}`。"""
    grouped = {}
    for atype, lidx, sid in act_keys:
        if atype == C.ACT_TYPE_TAKE_STATE and sid > 0:
            lkey = idx_map.get(lidx, "#%d" % lidx)
            grouped.setdefault(lkey, []).append(sid)
    return grouped


def _partition_existing_actions(p, existing_all, loser_idx, idx_map, effective_append, want_replace_loser):
    """按追加 / 单战败国替换 / 全量替换策略划分既有已排队动作。"""
    if effective_append:
        return list(existing_all), [], {}, {}
    prev_acts = []
    dropped_acts = []
    preserved_other_keys = []
    for a in existing_all:
        try:
            key = R._action_key(p, a)
        except Exception:
            continue
        if want_replace_loser and key[1] != loser_idx:
            prev_acts.append(a)
            preserved_other_keys.append(key)
        else:
            dropped_acts.append(key)
    preserved_other_by_loser = _group_states_by_loser(preserved_other_keys, idx_map)
    dropped_by_loser = _group_states_by_loser(dropped_acts, idx_map)
    return prev_acts, dropped_acts, preserved_other_by_loser, dropped_by_loser


def _merge_dedup_actions(p, prev_acts, new_acts):
    """按 `(type, loser_idx, state_id)` 保序去重合并旧动作与新动作。"""
    merged_acts = []
    added_acts = []
    seen_keys = set()
    skipped_dup = 0
    for a in prev_acts:
        try:
            k = R._action_key(p, a)
        except Exception:
            continue
        if k not in seen_keys:
            seen_keys.add(k)
            merged_acts.append(a)
    for a in new_acts:
        try:
            k = R._action_key(p, a)
        except Exception:
            continue
        if k in seen_keys:
            skipped_dup += 1
            continue
        seen_keys.add(k)
        merged_acts.append(a)
        added_acts.append(a)
    return merged_acts, added_acts, skipped_dup


def _install_merged_turn(g, p, conf, winner_idx, merged_acts, map_off):
    """构造单个 CPeaceBiddingTurn 写入全部合并动作并安装至 conf+map_off。"""
    turn = pw_hook("new_turn", CMD.new_turn)(g)
    if merged_acts:
        data = cmdwin.alloc(g, 8 * len(merged_acts))
        p.write(data, b"".join(struct.pack("<Q", a) for a in merged_acts))
        alloc = pw_hook("_allocator", CMD._allocator)(g)
        p.write(turn + 0x10, struct.pack("<QiiQ", data, len(merged_acts), len(merged_acts), alloc))
    pw_hook("install_turns", CMD.install_turns)(g, conf, winner_idx, [turn], map_off)
    return turn


def _summarize_queued_budget(g, p, winner_idx, merged_acts, added_acts, idx_map):
    """汇总当前完整队列的按战败国州分布、分值开销与预算超支判定。"""
    queued_by_loser = {}
    queued_states = []
    est_total_cost = 0
    for a in merged_acts:
        atype, lidx, sid = R._action_key(p, a)
        est_total_cost += R._action_cost(p, a)
        if atype == C.ACT_TYPE_TAKE_STATE and sid > 0:
            lkey = idx_map.get(lidx, "#%d" % lidx)
            queued_by_loser.setdefault(lkey, []).append(sid)
            queued_states.append(sid)
    est_added_cost = sum(R._action_cost(p, a) for a in added_acts)
    score_now, score_total = R._winner_score_info(g, winner_idx)
    over_budget = (
        bool(est_total_cost > int(score_now))
        if (score_now is not None and est_total_cost > 0)
        else False
    )
    return {
        "queued_by_loser": queued_by_loser,
        "queued_states": queued_states,
        "est_total_cost": est_total_cost,
        "est_added_cost": est_added_cost,
        "score_now": score_now,
        "score_total": score_total,
        "over_budget": over_budget,
    }


def _fill_submit_filter_info(filter_info, meta):
    """向调用方传入的 filter_info 回填替换模式、动作计数、预算与告警详情。"""
    if filter_info is None:
        return
    mode = "append" if meta["effective_append"] else (
        "replace_all" if meta["want_replace_all"] else "replace_loser"
    )
    scope = "all" if meta["want_replace_all"] else (
        "loser" if meta["want_replace_loser"] else "none"
    )
    filter_info.update({
        "mode": mode,
        "replace_scope": scope,
        "previous_actions": meta["previous_actions"],
        "preserved_actions": meta["preserved_actions"],
        "replaced_actions_count": meta["replaced_actions_count"],
        "added_actions": meta["added_actions"],
        "skipped_duplicate_actions": meta["skipped_duplicate_actions"],
        "total_queued_actions": meta["total_queued_actions"],
        "queued_states_by_loser": meta["budget"]["queued_by_loser"],
        "estimated_added_cost": meta["budget"]["est_added_cost"],
        "estimated_total_cost": meta["budget"]["est_total_cost"],
        "score_now": meta["budget"]["score_now"],
        "score_total": meta["budget"]["score_total"],
        "over_budget": meta["budget"]["over_budget"],
        "available_states": meta["available_states"],
    })
    if meta["preserved_other_by_loser"]:
        filter_info["preserved_other_losers"] = {
            k: len(v) for k, v in meta["preserved_other_by_loser"].items()
        }
    dropped = meta["dropped_by_loser"]
    if dropped:
        filter_info["dropped_states_by_loser"] = dropped
    if meta["want_replace_all"] and dropped:
        cur_ltag = meta["idx_map"].get(meta["loser_idx"], "#%d" % meta["loser_idx"])
        other_dropped = {k: v for k, v in dropped.items() if k != cur_ltag}
        if other_dropped:
            summary_txt = ", ".join(
                "%s(%d states)" % (k, len(v)) for k, v in sorted(other_dropped.items())
            )
            filter_info["warning"] = (
                "replace_all=True cleared previous demands for other loser(s): %s" % summary_txt
            )
    if meta["budget"]["over_budget"]:
        filter_info["budget_warning"] = (
            "queued demands estimated cost (%d) exceeds current warscore (%s); "
            "later states in the queue may be truncated at peace_finish"
            % (meta["budget"]["est_total_cost"], meta["budget"]["score_now"])
        )
    wanted = meta["wanted_states"]
    if wanted is not None:
        matched = meta["matched_states"]
        matched_set = set(matched)
        filter_info["requested_states"] = wanted
        filter_info["matched_states"] = matched
        filter_info["ignored_states"] = [s for s in wanted if s not in matched_set]


def submit_demands(g, conf, winner_idx, loser_idx, kinds=("state",),
                   map_off=C.CONF_SUBMIT_MAP, states=None, filter_info=None,
                   append=True, replace=False, replace_all=False):
    """构造并保序合并提交和会诉求至 conf+map_off（单回合防双回合卡死，支持按战败国替换与预算透出）。"""
    p = g.p
    pid = getattr(p, "pid", None)
    winner_idx = int(winner_idx)
    loser_idx = int(loser_idx)
    if winner_idx <= 0:
        raise ValueError("winner_idx must be > 0 (got %d)" % winner_idx)

    # D-17: 前置校验 kinds，防止裸 KeyError
    try:
        kinds = C.validate_kinds(kinds)
    except ValueError:
        if filter_info is not None:
            filter_info["blocked_by"] = "invalid_peace_kind"
            filter_info["valid_kinds"] = list(C.VALID_DEMAND_KINDS)
            filter_info["safe_kinds"] = list(C.SAFE_OPTION_KINDS)
            filter_info["default_kinds"] = ["state"]
        raise

    want_replace_all = bool(replace_all)
    want_replace_loser = (not want_replace_all) and (bool(replace) or (not bool(append)))
    effective_append = (not want_replace_all) and (not want_replace_loser)

    wanted_states = _normalize_wanted_states(states)
    new_acts, available_states, matched_states = _collect_new_actions(
        g, p, winner_idx, loser_idx, kinds, wanted_states
    )
    if wanted_states is not None and not new_acts:
        if filter_info is not None:
            filter_info["available_states"] = available_states
            filter_info["requested_states"] = wanted_states
            filter_info["matched_states"] = []
            filter_info["ignored_states"] = list(wanted_states)
        raise ValueError(
            "none of the requested states %s are available for loser %d (available: %s)"
            % (wanted_states, loser_idx, available_states)
        )

    idx_map = R._tag_by_idx(g)
    existing_all = pw_hook("_read_existing_turn_actions", R._read_existing_turn_actions)(
        p, conf, winner_idx, map_off
    )
    prev_acts, dropped_acts, preserved_other_by_loser, dropped_by_loser = _partition_existing_actions(
        p, existing_all, loser_idx, idx_map, effective_append, want_replace_loser
    )
    merged_acts, added_acts, skipped_dup = _merge_dedup_actions(p, prev_acts, new_acts)
    turn = _install_merged_turn(g, p, conf, winner_idx, merged_acts, map_off)
    budget = _summarize_queued_budget(g, p, winner_idx, merged_acts, added_acts, idx_map)

    C._SUBMITTED_DEMANDS[(pid, int(conf))] = {
        "winner_idx": winner_idx,
        "states": list(budget["queued_states"]),
        "queued_states_by_loser": {k: list(v) for k, v in budget["queued_by_loser"].items()},
        "estimated_total_cost": budget["est_total_cost"],
    }

    _fill_submit_filter_info(filter_info, {
        "effective_append": effective_append,
        "want_replace_all": want_replace_all,
        "want_replace_loser": want_replace_loser,
        "previous_actions": len(existing_all),
        "preserved_actions": len(prev_acts),
        "replaced_actions_count": len(dropped_acts),
        "added_actions": len(added_acts),
        "skipped_duplicate_actions": skipped_dup,
        "total_queued_actions": len(merged_acts),
        "preserved_other_by_loser": preserved_other_by_loser,
        "dropped_by_loser": dropped_by_loser,
        "idx_map": idx_map,
        "loser_idx": loser_idx,
        "budget": budget,
        "available_states": available_states,
        "wanted_states": wanted_states,
        "matched_states": matched_states,
    })
    return turn, merged_acts


def show_submitted(g, conf, country_idx, map_off=C.CONF_SUBMIT_MAP):
    """调试用纯只读函数：列出 conf+map_off 中某战胜国已提交的回合及前 32 条动作摘要。"""
    p = g.p
    node = pw_hook("_map_find", R._map_find)(p, conf, map_off, country_idx)
    if not node:
        return None
    data = p.u64(node + 0x28)
    size = p.i32(node + 0x34)
    out = []
    for i in range(min(size, 16)):
        t = p.u64(data + 8 * i)
        adata = p.u64(t + 0x10)
        asize = p.i32(t + 0x1C)
        acts = []
        for j in range(min(asize, 32)):
            a = p.u64(adata + 8 * j)
            acts.append((p.i32(a + 8), p.i32(a + 0x34), p.i32(a + 0x48)))
        out.append((t, acts))
    return out


def add_demands(g, conf, winner_idx, loser_idx, kinds=("state",), map_off=None):
    """向一个或多个竞价 map 偏移分别构造并安装独立回合（每个偏移使用独立动作对象）。"""
    p = g.p
    alloc = pw_hook("_allocator", CMD._allocator)(g)
    build_fn = pw_hook("build_actions", CMD.build_actions)
    new_turn_fn = pw_hook("new_turn", CMD.new_turn)
    install_turn_fn = pw_hook("install_turn", CMD.install_turn)
    offs = map_off or [C.CONF_BID_MAP]
    if isinstance(offs, int):
        offs = [offs]
    turns, acts = [], []
    for off in offs:
        got = []
        for kind in kinds:
            for act in build_fn(g, loser_idx, kind, winner_idx=winner_idx):
                if not (0x10000 < act < 0x7F0000000000) or (act & 7):
                    continue
                got.append(act)
        turn = new_turn_fn(g)
        if got:
            data = cmdwin.alloc(g, 8 * len(got))
            p.write(data, b"".join(struct.pack("<Q", a) for a in got))
            p.write(turn + 0x10, struct.pack("<QiiQ", data, len(got), len(got), alloc))
        install_turn_fn(g, conf, winner_idx, turn, off)
        turns.append(turn)
        acts.extend(got)
    return turns, acts
