# -*- coding: utf-8 -*-
"""预备队多轴集结（法则 3a）与止损撤退（法则 5）。"""
from __future__ import annotations

from ._tac_attack import _score_target_v5 as _orig_score_target_v5
from ._tac_common import (
    _DMG_HISTORY,
    _ENEMY_DMG_HISTORY,
    _div_strength_score,
    _prepare_errbuf,
    _tac_hook,
)
from .front_state import (
    _attack_keep as _orig_attack_keep,
    _free_pool as _orig_free_pool,
    _launch_provs as _orig_launch_provs,
    _lock_valid as _orig_lock_valid,
    _needed as _orig_needed,
    _required_garrison as _orig_required_garrison,
)
from ._path_graph import (
    FLAG_SETS as _orig_FLAG_SETS,
    _allowed_tags as _orig_allowed_tags,
    _land_path as _orig_land_path,
)
from ._path_move import _run_move as _orig_run_move
from .state_io import _date_raw as _orig_date_raw


def _fill_axes_pass(targets, st, active_axes, claimed_launch,
                    max_axes, allow_overlap, launch_provs) -> None:
    """单趟填充新重点轴；首趟严格要求出发省互不重叠，次趟允许共享出发省补足。"""
    for item in targets:
        if len(active_axes) >= max_axes:
            break
        prov = item["province"]
        if prov in active_axes:
            continue
        lps = set(launch_provs(st, prov))
        if not lps:
            continue
        if not allow_overlap and (lps & claimed_launch):
            continue
        active_axes.append(prov)
        claimed_launch |= lps


def _select_staging_axes(st, directive, targets, by_prov, max_axes):
    """沿用仍有效的既有集结轴，并补充空间分离的新轴直至达到 max_axes。"""
    lock_valid = _tac_hook("_lock_valid", _orig_lock_valid)
    launch_provs = _tac_hook("_launch_provs", _orig_launch_provs)
    prev_axes = [int(x) for x in (directive.get("staging_targets") or ())]
    legacy = directive.get("staging_target")
    if legacy and int(legacy) not in prev_axes:
        prev_axes.insert(0, int(legacy))
    active_axes, claimed_launch = [], set()
    for prov in prev_axes:
        if prov in by_prov and lock_valid(st, prov) and prov not in active_axes:
            active_axes.append(prov)
            claimed_launch |= set(launch_provs(st, prov))
            if len(active_axes) >= max_axes:
                break
    _fill_axes_pass(targets, st, active_axes, claimed_launch, max_axes, False, launch_provs)
    _fill_axes_pass(targets, st, active_axes, claimed_launch, max_axes, True, launch_provs)
    return active_axes, claimed_launch


def _is_axis_div_ready(row: dict) -> bool:
    """判定出发省内单师是否达到集结轴发起突击的战备门槛。"""
    min_org = 0.50 if row.get("role") == "spearhead" else 0.62
    return (row["org_pct"] >= min_org and row["str_pct"] >= 0.55
            and row["oos"] < 3 and row["org"] > 0)


def _collect_axis_ready(st, target_prov, launch, used) -> list:
    """汇总该轴所有出发省扣除留守后的可用突击师。"""
    attack_keep = _tac_hook("_attack_keep", _orig_attack_keep)
    ready = []
    for prov in launch:
        rows = [r for r in st["ours_by"].get(prov, [])
                if not r["moving"] and r["ptr"] not in used]
        spare = max(0, len(rows) - attack_keep(st, prov, target_prov))
        cand = [r for r in rows if _is_axis_div_ready(r)]
        cand.sort(key=lambda r: (0 if r.get("role") == "spearhead" else 1,
                                 _div_strength_score(r)))
        ready.extend(cand[:spare])
    return ready


def _count_axis_en_route(st, launch_set, used) -> int:
    """统计正在赶往该轴出发省或在出发省恢复组织度的预备师数量。"""
    total = 0
    for row in st["ours"]:
        if row["ptr"] in used:
            continue
        if row["moving"]:
            path = row.get("path") or [None]
            if path[-1] in launch_set and row.get("org_pct", 0) >= 0.35:
                total += 1
        elif row.get("prov") in launch_set and 0.40 <= row.get("org_pct", 0) < 0.62:
            total += 1
    return total


def _dispatch_axis_attack(g, prov, ready, need, used, errbuf, dry_run: bool):
    """兵力就位时向该集结轴目标省发起突击。"""
    run_move = _tac_hook("_run_move", _orig_run_move)
    flag_sets = _tac_hook("FLAG_SETS", _orig_FLAG_SETS)
    atk = ready[:max(need, min(8, len(ready)))]
    moves = []
    for row in atk:
        used.add(row["ptr"])
        if dry_run:
            moves.append({"division": hex(row["ptr"]), "target": prov,
                          "ok": True, "dry_run": True})
            continue
        ok, cmd, _planned, err, fb = run_move(
            g, row["ptr"], prov, flag_sets["attack"], errbuf
        )
        moves.append({"division": hex(row["ptr"]), "target": prov, "ok": ok,
                      "command": hex(cmd) if cmd else None,
                      "error": err, "fallback": fb})
    return moves, sum(1 for m in moves if m.get("ok"))


def _pick_staging_pool(g, st, launch, launch_set, raw_pool, used, ready_ptrs, limit) -> list:
    """从自由预备池挑选 6 跳以内最近且战力最高的师向出发省集结。"""
    land_path = _tac_hook("_land_path", _orig_land_path)
    pool = []
    for src, row in raw_pool:
        if row["ptr"] in used or row["ptr"] in ready_ptrs or src in launch_set:
            continue
        dst = min(
            launch,
            key=lambda lp: (0 if src in st["adj"].get(lp, ()) else 1,
                            len(st["ours_by"].get(lp, []))),
        )
        path = land_path(g, src, dst, st["owners"], st["own_tags"])
        if path is None or len(path) > 6:
            continue
        pool.append((len(path), 0 if row.get("role") == "spearhead" else 1,
                     _div_strength_score(row), src, row, dst))
    pool.sort(key=lambda x: (x[0], x[1], x[2]))
    return pool[:limit]


def _dispatch_axis_staging(g, prov, chosen, used, errbuf, dry_run: bool):
    """向集结轴出发省下发预备师行军集结指令。"""
    run_move = _tac_hook("_run_move", _orig_run_move)
    flag_sets = _tac_hook("FLAG_SETS", _orig_FLAG_SETS)
    moves = []
    for hops, _role, _score, src, row, dst in chosen:
        used.add(row["ptr"])
        if dry_run:
            moves.append({"from": src, "to": dst, "target": prov, "hops": hops,
                          "division": hex(row["ptr"]), "ok": True, "dry_run": True})
            continue
        ok, cmd, _planned, err, fb = run_move(
            g, row["ptr"], dst, flag_sets["move"], errbuf
        )
        moves.append({"from": src, "to": dst, "target": prov, "hops": hops,
                      "division": hex(row["ptr"]), "ok": ok,
                      "command": hex(cmd) if cmd else None,
                      "error": err, "fallback": fb})
    return moves, sum(1 for m in moves if m.get("ok"))


def _process_staging_axis(g, st, prov, target, raw_pool, used,
                          max_stage_per_axis, errbuf, dry_run: bool):
    """按战备状态推进单条重点集结轴：交战中 -> 立即开打 -> 等援 -> 抽池集结。"""
    launch_provs = _tac_hook("_launch_provs", _orig_launch_provs)
    needed_fn = _tac_hook("_needed", _orig_needed)
    launch = launch_provs(st, prov)
    if not launch:
        return None
    launch_set = set(launch)
    ready = _collect_axis_ready(st, prov, launch, used)
    enemy_n = target["enemy"]["count"]
    need = needed_fn(enemy_n)
    already_atk = st.get("attacking_into", {}).get(prov, 0)
    if already_atk >= need or (enemy_n == 0 and already_atk >= 1):
        rep = {"target": prov, "status": "in_combat",
               "attacking": already_atk, "ready": len(ready), "needed": need}
        return True, [], 0, 0, rep
    if len(ready) >= need:
        moves, n_ok = _dispatch_axis_attack(g, prov, ready, need, used, errbuf, dry_run)
        rep = {"target": prov, "status": "attacked",
               "attacked": n_ok, "ready": len(ready), "needed": need}
        return True, moves, 0, n_ok, rep
    en_route = _count_axis_en_route(st, launch_set, used)
    if len(ready) + en_route + already_atk >= need:
        rep = {"target": prov, "status": "waiting", "ready": len(ready),
               "waiting": en_route + already_atk, "needed": need}
        return True, [], 0, 0, rep
    deficit = need - (len(ready) + en_route + already_atk)
    chosen = _pick_staging_pool(
        g, st, launch, launch_set, raw_pool, used,
        {x["ptr"] for x in ready}, min(deficit, max_stage_per_axis),
    )
    if not chosen:
        rep = {"target": prov, "status": "no_pool", "ready": len(ready), "needed": need}
        return False, [], 0, 0, rep
    moves, n_staged = _dispatch_axis_staging(g, prov, chosen, used, errbuf, dry_run)
    rep = {"target": prov, "status": "staged", "staged": n_staged,
           "ready": len(ready), "needed": need, "launch": launch}
    return bool(n_staged or ready), moves, n_staged, 0, rep


def _stage_reserves(g, st, directive, dry_run=False, max_axes=3, max_stage_per_axis=5):
    """法则 3a：并行维持至多 3 条空间分离重点突破轴，满编即打、不足即抽池集结。"""
    req_fn = _tac_hook("_required_garrison", _orig_required_garrison)
    score_fn = _tac_hook("_score_target_v5", _orig_score_target_v5)
    free_pool = _tac_hook("_free_pool", _orig_free_pool)
    req = st.get("required") or req_fn(st, directive)
    st["required"] = req
    targets = [t for q in sorted(st["enemy_provs"])
               if (t := score_fn(st, q, directive))["directions"] and t["score"] > -200]
    targets.sort(key=lambda x: -x["score"])
    if not targets:
        return {"ok": True, "staged": 0, "attacked": 0, "axes": [],
                "schwerpunkte": 0, "note": "no target"}
    by_prov = {t["province"]: t for t in targets}
    active_axes, claimed_launch = _select_staging_axes(st, directive, targets, by_prov, max_axes)
    errbuf = _prepare_errbuf(g, dry_run, reset=True)
    all_locked = set(st.get("locked_launch") or ()) | claimed_launch
    raw_pool = free_pool(g, st, req, locked=all_locked)
    used, all_moves, axis_reports, kept_axes = set(), [], [], []
    total_staged = total_attacked = 0
    for prov in active_axes:
        target = by_prov.get(prov)
        if not target:
            continue
        res = _process_staging_axis(
            g, st, prov, target, raw_pool, used, max_stage_per_axis, errbuf, dry_run
        )
        if res is None:
            continue
        keep_axis, moves, n_staged, n_ok, rep = res
        total_staged += n_staged
        total_attacked += n_ok
        all_moves.extend(moves)
        if keep_axis:
            kept_axes.append(prov)
        axis_reports.append(rep)
    directive["staging_targets"] = kept_axes[:max_axes]
    directive["staging_target"] = kept_axes[0] if kept_axes else None
    primary = axis_reports[0] if axis_reports else {}
    return {
        "ok": True, "staged": total_staged, "attacked": total_attacked,
        "target": directive["staging_target"], "targets": directive["staging_targets"],
        "schwerpunkte": len(kept_axes),
        "needed": primary.get("needed"), "ready": primary.get("ready"),
        "waiting": primary.get("waiting"), "axes": axis_reports,
        "moves": all_moves, "locked": bool(kept_axes),
    }


def _eval_abort_reason(row, dst, pid, raw_now, st, dmg_hist, enemy_dmg_hist):
    """评估正在进攻的师是否触发止损条件（低组织度/低编制/2.5倍战损比）并刷新战损历史。"""
    if row["org_pct"] < 0.30:
        return "org %.0f%% < 30%%" % (row["org_pct"] * 100)
    if row["str_pct"] < 0.55:
        return "str %.0f%% < 55%%" % (row["str_pct"] * 100)
    key = (pid, row["ptr"])
    ekey = (pid, dst)
    e_now = sum(x["org_damage"] for x in st["theirs_by"].get(dst, []))
    prev = dmg_hist.get(key)
    e_prev = enemy_dmg_hist.get(ekey)
    why = None
    if isinstance(prev, tuple) and isinstance(e_prev, tuple) and raw_now:
        days = max(1.0, (raw_now - prev[1]) / 24.0)
        mine_d = (row["org_damage"] - prev[0]) / days
        theirs_d = (e_now - e_prev[0]) / days
        if mine_d > 0.1 and mine_d > 2.5 * max(theirs_d, 0.01):
            why = "org loss %.2f/day vs enemy %.2f/day (>2.5x)" % (mine_d, theirs_d)
    dmg_hist[key] = (row["org_damage"], raw_now)
    enemy_dmg_hist[ekey] = (e_now, raw_now)
    return why


def _retreat_fallback(g, st, div_ptr, cur, err, errbuf):
    """unitorders.halt 失败时的兜底撤退：退往相邻我方控制陆地省避免原地流血。"""
    allowed_fn = _tac_hook("_allowed_tags", _orig_allowed_tags)
    run_move = _tac_hook("_run_move", _orig_run_move)
    flag_sets = _tac_hook("FLAG_SETS", _orig_FLAG_SETS)
    try:
        import mapdata
        owners = st.get("owners") or mapdata.live_province_map(g)
        allowed = st.get("own_tags") or allowed_fn(g)
        ptype = st.get("ptype") or {}
        adj = st.get("adj") or mapdata.build_adjacency()
        for nb in adj.get(cur, ()):
            if ptype and ptype.get(nb) != "land":
                continue
            if owners.get(nb) not in allowed:
                continue
            ok2, _cmd2, _pl2, err2, _fb2 = run_move(
                g, div_ptr, nb, flag_sets["move"], errbuf
            )
            if ok2:
                return True, "", {"retreat_to": nb}
            err = err2 or err
    except Exception as exc:
        err = "%s; fallback failed: %r" % (err, exc)
    return False, err, None


def _execute_abort_order(g, st, row, cur, dst, why, errbuf, dry_run: bool) -> dict:
    """下发停攻命令（优先 unitorders.halt，失败再走邻省兜底撤退）。"""
    if dry_run:
        return {"division": hex(row["ptr"]), "province": cur,
                "target": dst, "reason": why, "ok": True, "dry_run": True}
    import unitorders
    ok, err = unitorders.halt(g, row["ptr"])
    fb = None
    if not ok:
        ok, err, fb = _retreat_fallback(g, st, row["ptr"], cur, err, errbuf)
    return {"division": hex(row["ptr"]), "province": cur, "target": dst,
            "reason": why, "action": "halt", "ok": ok, "error": err, "fallback": fb}


def _abort_losing_attacks(g, st, directive, dry_run=False):
    """法则 5：对低组织度（<30%）、低编制（<55%）或战损比恶化（>2.5x）的进攻师立即止损停攻。"""
    pid = g.p.pid
    date_raw = _tac_hook("_date_raw", _orig_date_raw)
    dmg_hist = _tac_hook("_DMG_HISTORY", _DMG_HISTORY)
    enemy_dmg_hist = _tac_hook("_ENEMY_DMG_HISTORY", _ENEMY_DMG_HISTORY)
    raw_now = date_raw(g) or 0
    rows = []
    errbuf = _prepare_errbuf(g, dry_run, reset=True)
    for row in st["ours"]:
        path = row.get("path") or []
        if not path or path[-1] not in st["enemy_provs"]:
            continue
        dst = path[-1]
        cur = row.get("prov")
        why = _eval_abort_reason(row, dst, pid, raw_now, st, dmg_hist, enemy_dmg_hist)
        if not why or cur is None:
            continue
        rows.append(_execute_abort_order(g, st, row, cur, dst, why, errbuf, dry_run))
    # 刷新非进攻师的战损基线，防止下次开打时历史值过期
    for row in st["ours"]:
        if not (row.get("path") and row["path"][-1] in st["enemy_provs"]):
            dmg_hist[(pid, row["ptr"])] = (row["org_damage"], raw_now)
    return {"ok": True, "aborted": sum(1 for x in rows if x.get("ok")), "cancelled": rows}
