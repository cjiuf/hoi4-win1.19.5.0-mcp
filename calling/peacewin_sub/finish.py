# -*- coding: utf-8 -*-
"""和平会议结算执行与回读校验模块（空单白和平拦截、州归属核对与残余战争状态消歧）。"""
from __future__ import annotations

import time

from . import commands as CMD
from . import constants as C
from . import reader as R
from session_state import make_facade_hook as _mk_facade_hook
pw_hook = _mk_facade_hook(("peacewin", "calling.peacewin"))
def _resolve_winner_tag(g, idx_map, winner_idx):
    """解析战胜国 TAG，优先走索引映射，未命中则回退 g.player_tag()。"""
    winner_tag = idx_map.get(int(winner_idx))
    if winner_tag:
        return winner_tag
    try:
        return str(g.player_tag() or "").upper() or None
    except Exception:
        return None


def _collect_demanded_summary(p, conf, pid, winner_idx, idx_map):
    """汇总 +0x1F8 队列与本会话缓存中的全部索赔动作、诉求州列表及涉及战败国集合。"""
    read_acts_fn = pw_hook("_read_existing_turn_actions", R._read_existing_turn_actions)
    queued_acts_now = read_acts_fn(p, conf, int(winner_idx), C.CONF_SUBMIT_MAP)
    demanded_states = []
    demanded_losers = set()
    seen_dem = set()
    for a in queued_acts_now:
        try:
            atype, lidx, sid = R._action_key(p, a)
            if lidx > 0 and lidx in idx_map:
                demanded_losers.add(idx_map[lidx])
            if atype == C.ACT_TYPE_TAKE_STATE and sid > 0 and sid not in seen_dem:
                seen_dem.add(sid)
                demanded_states.append(sid)
        except Exception:
            continue
    cached_rec = C._SUBMITTED_DEMANDS.get((pid, int(conf))) or {}
    for ltag in (cached_rec.get("queued_states_by_loser") or {}).keys():
        if ltag and not str(ltag).startswith("#"):
            demanded_losers.add(str(ltag).upper())
    for sid in (cached_rec.get("states") or ()):
        if sid > 0 and sid not in seen_dem:
            seen_dem.add(sid)
            demanded_states.append(int(sid))
    return queued_acts_now, demanded_states, demanded_losers


def _collect_conference_participants(g, idx_map):
    """读取结算前的和会参与者 TAG 集合，用于结算后区分场内残余与场外活跃敌国。"""
    tags = set()
    try:
        sum0 = pw_hook("summary", R.summary)(g) or {}
        for pt in (sum0.get("participants") or ()):
            cid = int(pt.get("country") or -1)
            if cid in idx_map:
                tags.add(idx_map[cid])
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('peacewin_sub.finish._collect_conference_participants', _diag_e)
    return tags


def _build_empty_blocked_result(before_maps, submitted_turns):
    """构造 D-18 零索赔白和平拦截返回载荷。"""
    return {
        "ok": False,
        "blocked_by": "empty_peace_demands",
        "submitted_turns": int(submitted_turns or 0),
        "queued_actions": 0,
        "conference_still_open": True,
        "before": before_maps,
        "error": (
            "refusing to finalize peace conference with 0 queued demands (submitted_turns=0; "
            "closing now would produce a WHITE PEACE with 0 states gained). "
            "Queue demands via peace_demands(loser=...) first, or pass allow_empty=true "
            "if you genuinely intend a white peace."
        ),
    }


def _run_pass_and_done(g, p, conf, winner_idx, do_pass, wait, out):
    """按需执行可选 pass 等待并触发 done 命令，写入结算状态标志。"""
    exec_fn = pw_hook("execute", CMD.execute)
    maps_fn = pw_hook("maps", R.maps)
    ms_fn = pw_hook("map_size", R.map_size)
    if do_pass:
        out["pass"] = exec_fn(g, "pass", winner_idx)
        out["after_pass"] = maps_fn(g)
        t0 = time.time()
        while time.time() - t0 < wait:
            if ms_fn(g, conf, 0x1F8) <= 1:
                break
            time.sleep(0.25)
        out["waited_after_pass"] = round(time.time() - t0, 2)
    out["done"] = exec_fn(g, "done", winner_idx)
    out["after_done"] = maps_fn(g, conf)
    out["started"] = bool(p.read(conf + 0xDD, 1)[0])
    out["finalized"] = R._is_finalized_conference(p, conf)
    out["treaty_applied"] = out["finalized"]


def _check_demanded_states(g, winner_tag, states_after, demanded_states):
    """逐州核对已提交诉求州在条约应用后的最终归属，返回 `(acquired, not_acquired)`。"""
    acquired = []
    not_acquired = []
    winner_up = str(winner_tag).upper() if winner_tag else None
    for sid in demanded_states:
        if states_after is not None and sid in states_after:
            acquired.append(sid)
            continue
        cur_owner = None
        sname = None
        try:
            det = g.state_detail(int(sid)) or {}
            cur_owner = det.get("owner")
            sname = det.get("name")
        except Exception:
            cur_owner = None
        if winner_up and cur_owner and str(cur_owner).upper() == winner_up:
            acquired.append(sid)
        else:
            row = {"state": sid, "owner": cur_owner}
            if sname:
                row["name"] = sname
            not_acquired.append(row)
    return acquired, not_acquired


def _fill_state_acquisition_report(g, winner_tag, states_before, states_after, demanded_states, out):
    """回填和会结算前后的法理拥有州变化与诉求兑现报告（P0-3 / P3-10）。"""
    gained = []
    if states_before is not None:
        out["states_before_count"] = len(states_before)
    if states_after is not None:
        out["states_after_count"] = len(states_after)
    if states_before is not None and states_after is not None:
        gained = sorted(states_after - states_before)
        out["net_states_gained_count"] = len(gained)
        out["net_states_gained"] = gained

    if not demanded_states:
        return
    acquired, not_acquired = _check_demanded_states(g, winner_tag, states_after, demanded_states)
    out["demanded_states"] = demanded_states
    out["demanded_count"] = len(demanded_states)
    out["acquired_states"] = acquired
    out["acquired_count"] = len(acquired)
    out["not_acquired_states"] = not_acquired
    out["not_acquired_count"] = len(not_acquired)
    out["partial_acquisition"] = bool(not_acquired)
    if gained:
        dem_set = set(demanded_states)
        unreq = [s for s in gained if s not in dem_set]
        if unreq:
            out["unrequested_states_gained"] = unreq
    if not_acquired:
        preview = ", ".join(
            "%d(owner=%s)" % (x["state"], x.get("owner")) for x in not_acquired[:8]
        )
        out["acquisition_warning"] = (
            "requested %d state(s) but only acquired %d (%d not acquired: %s); "
            "remaining demands may have exceeded warscore budget or been contested by other victors"
            % (len(demanded_states), len(acquired), len(not_acquired), preview)
        )


def _fill_post_finalize_war_status(g, winner_tag, demanded_losers, conf_participants_tags, out):
    """结算完成后区分本场和会残余关系与场外活跃战争，并附上资源刷新提示（D-18 / P3-11）。"""
    try:
        import combat as _cb_pw
        raw_enemies = list(_cb_pw.enemy_tags(g, winner_tag) or [])
        raw_at_war = bool(raw_enemies) if raw_enemies else bool(_cb_pw.at_war(g, winner_tag))
        out["at_war_after_raw"] = raw_at_war
        winner_set = {str(winner_tag).upper()} if winner_tag else set()
        settled_tags = set(demanded_losers) | (conf_participants_tags - winner_set)
        remaining_outside = (
            [e for e in raw_enemies if str(e).upper() not in settled_tags] if settled_tags else []
        )
        try:
            has_live_combats = bool(_cb_pw.combats(g, only_mine=True, me=winner_tag))
        except Exception:
            has_live_combats = False
        if raw_at_war and not remaining_outside and not has_live_combats:
            out["at_war_after"] = False
            if raw_enemies:
                out["at_war_pending_cleanup_enemies"] = raw_enemies
            label = ", ".join(raw_enemies) if raw_enemies else "conference_closing"
            out["at_war_note"] = (
                "treaty finalized on paused frame; residual CWarRelation entries (%s) "
                "for this settled conference clear on the next game hour" % label
            )
        else:
            out["at_war_after"] = raw_at_war
            if remaining_outside:
                out["remaining_enemies_outside_conference"] = remaining_outside
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('peacewin_sub.finish._fill_post_finalize_war_status', _diag_e)
    out["resources_refresh_note"] = (
        "peace treaty applied on the current frame; CCountryResources (e.g. rubber/oil), "
        "factory totals, and residual conference/war-relation objects finish clearing after >= 1 game hour."
    )


def finish(g, winner_idx, do_pass=False, wait=20.0, allow_empty=False):
    """关闭和平会议并应用条约，规避 pass -> done 双回合竞态并回读验证州归属。

    2026-11-26 (P0-3): 执行 done 前后纯只读回读法理拥有州，透明汇报获得/未获得州。
    2026-11-27 (D-18): 默认拦截零索赔白和平关闭；结算后区分场内残余敌国与场外活跃战争。
    """
    p = g.p
    pid = getattr(p, "pid", None)
    conf = pw_hook("live_conference", R.live_conference)(g)
    if not conf:
        raise RuntimeError("no peace conference is open")

    idx_map = R._tag_by_idx(g)
    winner_tag = _resolve_winner_tag(g, idx_map, winner_idx)
    owned_fn = pw_hook("_owned_state_ids", R._owned_state_ids)
    states_before = owned_fn(g, winner_tag)

    queued_acts_now, demanded_states, demanded_losers = _collect_demanded_summary(
        p, conf, pid, winner_idx, idx_map
    )
    conf_participants_tags = _collect_conference_participants(g, idx_map)

    before_maps = pw_hook("maps", R.maps)(g, conf)
    n = before_maps.get("0x1f8")
    out = {
        "before": before_maps,
        "submitted_turns": n,
        "queued_actions": len(queued_acts_now),
    }

    is_empty = len(queued_acts_now) == 0 and (not n or int(n) == 0) and not demanded_states
    if is_empty and not allow_empty:
        return _build_empty_blocked_result(before_maps, n)
    if is_empty and allow_empty:
        out["white_peace_confirmed"] = True
        out["warning"] = (
            "finalizing peace conference with 0 queued demands (white peace confirmed via allow_empty=True)"
        )
    if n and int(n) > 1:
        out["warning"] = (
            "+0x1F8 already holds %s turns; install_turns should have left exactly one" % n
        )

    _run_pass_and_done(g, p, conf, winner_idx, do_pass, wait, out)
    states_after = owned_fn(g, winner_tag)
    _fill_state_acquisition_report(g, winner_tag, states_before, states_after, demanded_states, out)

    if out["finalized"]:
        C._SUBMITTED_DEMANDS.pop((pid, int(conf)), None)
        _fill_post_finalize_war_status(g, winner_tag, demanded_losers, conf_participants_tags, out)
    return out
