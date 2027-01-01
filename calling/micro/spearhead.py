# -*- coding: utf-8 -*-
"""单线程矛头突破与割包调度器（拆解自原 519 行 micro/tactics.py::spearhead_tactical_step）。"""
from __future__ import annotations

import sys
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Any, Dict, Set

from .front_state import _own_or_held
from ._path_graph import (
    FLAG_SETS,
    _alloc_errbuf,
    _border_distances,
    _land_path as _orig_land_path,
    _reset_errbuf,
)
from ._path_move import _run_move as _orig_run_move


def _tactics_hook(name: str, default: Any) -> Any:
    """透传测试在 micro.tactics 门面模块上的 monkey-patch（兼容双路径导入）。"""
    for mod_name in (
        f"{__package__}.tactics",
        "micro.tactics",
        "calling.micro.tactics",
    ):
        mod = sys.modules.get(mod_name)
        val = getattr(mod, name, default) if mod is not None else default
        if val is not default:
            return val
    return default

EMPTY_TILE_MAX_DIVS = 2
DEFENDED_TILE_MAX_DIVS = 6


@dataclass
class _SpearCtx:
    g: Any
    st: Dict[str, Any]
    th: Any
    dry_run: bool
    errbuf: Any
    rows_by_ptr: Dict[int, Dict[str, Any]]
    already_pocketed: Set[int]
    pocket_provs: Set[int]
    friendly_occ: Set[int]
    own_tags_set: Set[str]
    owners_map: Dict[int, str]
    theirs_by: Dict[int, Any]
    claimed: Counter = field(default_factory=Counter)
    front_occ: Counter = field(default_factory=Counter)
    used_divs: Set[int] = field(default_factory=set)
    total_orders: int = 0

    def is_true_enemy(self, pv: int) -> bool:
        if pv not in self.st.get("enemy_provs", ()):
            return False
        if pv in self.friendly_occ and not self.theirs_by.get(pv):
            return False
        if self.owners_map and self.owners_map.get(pv) in self.own_tags_set and not self.theirs_by.get(pv):
            return False
        return True

    def div_power(self, d_ptr: int) -> float:
        r = self.rows_by_ptr.get(int(d_ptr))
        if not r:
            return 1.0
        return max(0.05, float(r.get("org_pct") or 0.0) * float(r.get("str") or 1.0))

    def call_run_move(self, d_ptr: int, dst_p: int, flg: Any):
        run_move = _tactics_hook("_run_move", _orig_run_move)
        try:
            return run_move(
                self.g, d_ptr, dst_p, flg, self.errbuf,
                owners=self.owners_map, allowed=self.st.get("own_tags"),
            )
        except TypeError:
            return run_move(self.g, d_ptr, dst_p, flg, self.errbuf)


def _find_isolated_enemy_pockets(st, theirs_by, is_true_enemy, pocket_provs):
    """兜底识别 <=6 省且完全不连向敌方主力大片区的小型孤立口袋。"""
    try:
        e_land = {int(p) for p in (st.get("enemy_provs") or ()) if is_true_enemy(int(p))}
        adj_m, ptype_m = st.get("adj") or {}, st.get("ptype") or {}
        seen, comps = set(), []
        for ep in e_land:
            if ep in seen:
                continue
            q, comp = deque([ep]), {ep}
            seen.add(ep)
            while q:
                u = q.popleft()
                for nb in adj_m.get(u, ()):
                    if nb in e_land and nb not in seen and (not ptype_m or ptype_m.get(nb) == "land"):
                        seen.add(nb)
                        comp.add(nb)
                        q.append(nb)
            comps.append(comp)
        if len(comps) >= 2:
            largest = max(len(c) for c in comps)
            for comp in comps:
                if len(comp) <= 6 and len(comp) < largest and any(theirs_by.get(p) for p in comp):
                    pocket_provs.update(comp)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('micro.spearhead._find_isolated_enemy_pockets', _diag_e)


def _init_spear_context(g, st, target_enemy, sp_rows, dry_run):
    import doctrine
    try:
        th = doctrine.Theatre(
            g, [target_enemy], controllers=st.get("owners"), adj=st.get("adj"),
            ptype=st.get("ptype"), terrain=st.get("terrain"),
        )
    except Exception:
        th = None

    already_pocketed, pocket_provs = set(), set()
    if th is not None:
        try:
            for pk in (doctrine.find_pockets(th) or ()):
                already_pocketed.update(pk.get("divisions", ()))
                pocket_provs.update(int(pv) for pv in pk.get("provinces", ()))
        except Exception:
            already_pocketed, pocket_provs = set(), set()

    errbuf = None
    if not dry_run:
        errbuf = _alloc_errbuf(g)
        _reset_errbuf(g.p, errbuf)

    friendly_occ = (
        set(st.get("friendly_occupied_provs") or ())
        | set((st.get("ours_by") or {}).keys())
        | {int(r["prov"]) for r in sp_rows if r.get("prov") is not None}
    )
    front_occ = Counter()
    for pv, dlist in (st.get("ours_by") or {}).items():
        front_occ[int(pv)] += len(dlist or ())
    for r in sp_rows:
        if r.get("prov") is not None:
            front_occ[int(r["prov"])] += 1

    ctx = _SpearCtx(
        g=g, st=st, th=th, dry_run=dry_run, errbuf=errbuf,
        rows_by_ptr={int(r["ptr"]): r for r in sp_rows},
        already_pocketed=already_pocketed, pocket_provs=pocket_provs,
        friendly_occ=friendly_occ, own_tags_set=set(st.get("own_tags") or ()),
        owners_map=st.get("owners") or {}, theirs_by=st.get("theirs_by") or {},
        front_occ=front_occ,
    )
    _find_isolated_enemy_pockets(st, ctx.theirs_by, ctx.is_true_enemy, ctx.pocket_provs)
    return ctx


def _rank_adj_candidates(ctx: _SpearCtx, ready, filter_set=None):
    cands = {}
    for r in ready:
        for nb in ctx.st["adj"].get(r["prov"], ()):
            if (filter_set is not None and nb not in filter_set) or not ctx.is_true_enemy(nb):
                continue
            n_def = len(ctx.theirs_by.get(nb, ()))
            cap = EMPTY_TILE_MAX_DIVS if n_def == 0 else DEFENDED_TILE_MAX_DIVS
            cands[nb] = (1 if ctx.claimed[nb] >= cap else 0, ctx.claimed[nb], n_def, nb)
    return [x[3] for x in sorted(cands.values())]


def _select_task_targets(ctx: _SpearCtx, ready, explicit_targets, max_tiles):
    """按优先级选取目标省：显式目标 -> 紧邻孤立口袋 -> doctrine.find_cut 割包切口 -> 弱守邻省。"""
    import doctrine
    cut_info = None
    target_tiles = list(explicit_targets)
    if not target_tiles and ctx.pocket_provs:
        target_tiles = _rank_adj_candidates(ctx, ready, ctx.pocket_provs)[:max_tiles]
    if not target_tiles and ctx.th is not None:
        try:
            cut_info = doctrine.find_cut(ctx.th, ctx.already_pocketed, max_tiles=max_tiles)
        except Exception:
            cut_info = None
        if cut_info and cut_info.get("tiles"):
            target_tiles = sorted(int(q) for q in cut_info["tiles"] if ctx.is_true_enemy(int(q)))
    if not target_tiles:
        target_tiles = _rank_adj_candidates(ctx, ready)[:max_tiles]
    return target_tiles, cut_info


def _issue_move(ctx: _SpearCtx, kind, r, dst, flag_key, extra):
    """统一执行干跑或真实移动指令并返回 (ok, move_record)。"""
    d_ptr = int(r["ptr"])
    base = {"kind": kind, "division": hex(d_ptr), "from": r["prov"], "to": dst, **extra}
    if ctx.dry_run:
        r["moving"] = True
        ctx.total_orders += 1
        return True, {**base, "ok": True, "dry_run": True}
    ok, cmd, _planned, err, fb = ctx.call_run_move(d_ptr, dst, FLAG_SETS[flag_key])
    if ok:
        r["moving"] = True
        ctx.total_orders += 1
    return ok, {**base, "ok": ok, "command": hex(cmd) if cmd else None, "error": err, "fallback": fb}


def _attack_tile(ctx: _SpearCtx, tile, adj_ready, rem_cap, defs_rows, t_mode, cut_info, explicit_targets, moves, summary):
    """按 doctrine 营级宽度/修正系数评估战力比并下发矛头突击令。"""
    import doctrine
    cand_ptrs = [int(r["ptr"]) for r in adj_ready]
    if ctx.th is not None:
        for r in adj_ready:
            ctx.th.div_prov[int(r["ptr"])] = int(r["prov"])
        chosen, width_used, _dirs = doctrine.commit(ctx.th, tile, cand_ptrs, ctx.div_power)
        if not chosen:
            chosen = cand_ptrs[:min(rem_cap, len(cand_ptrs))]
        if len(chosen) > rem_cap:
            chosen = sorted(chosen, key=ctx.div_power, reverse=True)[:rem_cap]
            width_used = sum(
                float(doctrine.div_width(ctx.th, d) or 20.0) if hasattr(doctrine, "div_width") else 20.0
                for d in chosen
            )
        launch_set = {ctx.rows_by_ptr[d]["prov"] for d in chosen if d in ctx.rows_by_ptr}
        dirs_used = len(launch_set)
        amult, _ = doctrine.attack_modifier(ctx.th, tile, launch_set, len(chosen))
        dmult, _ = doctrine.defender_modifier(ctx.th, tile, ctx.already_pocketed)
    else:
        chosen = sorted(cand_ptrs, key=ctx.div_power, reverse=True)[:min(rem_cap, len(cand_ptrs))]
        width_used = len(chosen) * 20.0
        dirs_used = len({ctx.rows_by_ptr[d]["prov"] for d in chosen if d in ctx.rows_by_ptr})
        amult, dmult = 1.0, 1.0

    our_pow = sum(ctx.div_power(d) for d in chosen) * amult
    their_pow = sum(
        max(0.05, float(x.get("org_pct") or 0.5) * float(x.get("str") or 1.0)) for x in defs_rows
    ) * dmult
    ratio = (our_pow / their_pow) if their_pow > 0 else 99.0
    is_pocket = tile in ctx.pocket_provs
    min_ratio = 0.95 if (is_pocket or (t_mode == "encircle" and (cut_info or explicit_targets))) else 1.15
    if ratio < min_ratio:
        summary.append({
            "target": tile, "status": "hold_ratio_too_low", "ratio": round(ratio, 2),
            "min_ratio": min_ratio, "width": round(float(width_used), 1), "directions": int(dirs_used),
        })
        return

    sent = 0
    for d_ptr in chosen:
        ctx.used_divs.add(d_ptr)
        extra = {"ratio": round(ratio, 2), **({"width": round(float(width_used), 1)} if ctx.dry_run else {})}
        ok, rec = _issue_move(ctx, "spearhead_attack", ctx.rows_by_ptr[d_ptr], tile, "attack", extra)
        moves.append(rec)
        if ok:
            sent += 1
    if sent > 0:
        ctx.claimed[tile] += sent
    entry = {
        "target": tile, "status": "attacked", "committed": sent,
        "total_claimed_on_tile": int(ctx.claimed[tile]), "ratio": round(ratio, 2),
        "width": round(float(width_used), 1), "directions": int(dirs_used),
    }
    if is_pocket:
        entry["pocket_cleanup"] = True
    summary.append(entry)


def _stage_towards_tile(ctx: _SpearCtx, tile, ready, rem_cap, moves, summary):
    """矛头师不紧邻目标时，向紧邻目标的友方出发省集结（<=4 跳）。"""
    launch_cands = [
        nb for nb in ctx.st["adj"].get(tile, ())
        if _own_or_held(ctx.st, nb) and ctx.st["ptype"].get(nb) == "land"
    ]
    if not launch_cands:
        return
    staged_cnt, stage_limit = 0, min(4, max(1, rem_cap))
    for r in ready:
        if staged_cnt >= stage_limit:
            break
        if int(r["ptr"]) in ctx.used_divs:
            continue
        best_dst, best_hops = None, 99
        for lp in launch_cands:
            land_path = _tactics_hook("_land_path", _orig_land_path)
            path = land_path(ctx.g, r["prov"], lp, ctx.st["owners"], ctx.st["own_tags"])
            if path is not None and 0 < len(path) <= 4 and len(path) < best_hops:
                best_hops, best_dst = len(path), lp
        if best_dst is None:
            continue
        ctx.used_divs.add(int(r["ptr"]))
        staged_cnt += 1
        _ok, rec = _issue_move(ctx, "spearhead_stage", r, best_dst, "move", {"towards": tile, "hops": best_hops})
        moves.append(rec)
    if staged_cnt:
        summary.append({"target": tile, "status": "staging", "staged": staged_cnt})


def _advance_idle_rear(ctx: _SpearCtx, ready, moves, summary):
    """二线滞留纯矛头军沿己控安全陆路自动向最近前沿格贴线（单拍<=6师，每前沿<=6师）。"""
    idle_rear = [
        r for r in ready
        if int(r["ptr"]) not in ctx.used_divs
        and not any(ctx.is_true_enemy(nb) for nb in ctx.st["adj"].get(r["prov"], ()))
    ]
    if not idle_rear:
        return 0
    front_cands = [int(bp) for bp in (ctx.st.get("border") or ()) if ctx.st["ptype"].get(bp) == "land"]
    if not front_cands:
        front_cands = sorted({
            int(nb) for ep in ctx.st.get("enemy_provs", ()) if ctx.is_true_enemy(ep)
            for nb in ctx.st["adj"].get(ep, ())
            if _own_or_held(ctx.st, nb) and ctx.st["ptype"].get(nb) == "land"
        })
    if not front_cands:
        return 0

    adv_cnt = 0
    for r in idle_rear:
        if adv_cnt >= 6:
            break
        src_p = int(r["prov"])
        dists = _border_distances(ctx.g, src_p, front_cands, ctx.st["owners"], ctx.st["own_tags"])
        reach = [
            (dists[bp], ctx.front_occ[bp], bp)
            for bp in front_cands if bp in dists and 0 < dists[bp] <= 12 and ctx.front_occ[bp] < 6
        ]
        if not reach:
            continue
        best_hops, _, best_bp = min(reach)
        ctx.used_divs.add(int(r["ptr"]))
        ok, rec = _issue_move(ctx, "spearhead_front_advance", r, best_bp, "move", {"hops": int(best_hops)})
        moves.append(rec)
        if ok:
            ctx.front_occ[src_p] = max(0, ctx.front_occ[src_p] - 1)
            ctx.front_occ[best_bp] += 1
            adv_cnt += 1
    if adv_cnt:
        summary.append({"status": "advancing_to_front", "advanced": adv_cnt})
    return adv_cnt


def _run_single_task(ctx: _SpearCtx, task, sp_rows):
    t_key, t_ptr = str(task.get("key") or ""), str(task.get("ptr") or "").lower()
    t_mode = str(task.get("mode") or "encircle").lower()
    max_tiles = max(1, min(4, int(task.get("max_tiles") or 3)))
    explicit_targets = [int(x) for x in (task.get("target_provinces") or ()) if ctx.is_true_enemy(int(x))]

    my_sp = [
        r for r in sp_rows
        if int(r["ptr"]) not in ctx.used_divs and (
            (t_key and str(r.get("army_key") or "") == t_key)
            or (t_ptr and r.get("army_ptr") and hex(int(r["army_ptr"])).lower() == t_ptr)
        )
    ]
    ready = [
        r for r in my_sp
        if not r.get("moving") and r.get("prov") is not None
        and float(r.get("org_pct") or 0.0) >= 0.45 and float(r.get("str_pct") or 0.0) >= 0.55
        and int(r.get("oos") or 0) < 3
    ]
    if not ready:
        return {
            "army_key": t_key, "mode": t_mode, "ready_divisions": 0,
            "total_divisions": len(my_sp), "moves": [], "status": "no_ready_divisions",
        }

    target_tiles, cut_info = _select_task_targets(ctx, ready, explicit_targets, max_tiles)
    moves, summary = [], []
    for tile in target_tiles[:max_tiles]:
        if not ctx.is_true_enemy(tile):
            continue
        defs_rows = ctx.theirs_by.get(tile, ())
        cap = EMPTY_TILE_MAX_DIVS if not defs_rows else DEFENDED_TILE_MAX_DIVS
        already = int(ctx.claimed.get(tile, 0))
        rem_cap = max(0, cap - already)
        if rem_cap <= 0:
            summary.append({"target": tile, "status": "skipped_already_claimed", "already_claimed": already, "cap": cap})
            continue
        adj_ready = [r for r in ready if int(r["ptr"]) not in ctx.used_divs and tile in ctx.st["adj"].get(r["prov"], ())]
        if adj_ready:
            _attack_tile(ctx, tile, adj_ready, rem_cap, defs_rows, t_mode, cut_info, explicit_targets, moves, summary)
        else:
            _stage_towards_tile(ctx, tile, ready, rem_cap, moves, summary)

    front_adv_cnt = _advance_idle_rear(ctx, ready, moves, summary) if not moves else 0
    status = (
        "advancing_to_front" if (front_adv_cnt and not any(m.get("kind") == "spearhead_attack" for m in moves))
        else ("executed" if moves else "idle")
    )
    return {
        "army_key": t_key, "mode": t_mode, "ready_divisions": len(ready),
        "total_divisions": len(my_sp), "target_tiles": target_tiles,
        "cut_trapped": int(cut_info["trapped"]) if cut_info else 0,
        "summary": summary, "moves": moves, "status": status,
    }


def spearhead_tactical_step(g, st, directive=None, *, tag=None, dry_run=False, state_path=None):
    """P2.1 单线程矛头突破/割包调度器（仅驱动 spearhead 角色集团军，与填线/驻防严格隔离）。"""
    import divreserve as _dr
    target_enemy = str(st.get("target_tag") or "").upper()
    if not target_enemy:
        return {"ok": True, "orders": 0, "tasks": [], "note": "no target enemy"}
    tasks = _dr.get_spearhead_tasks(g, tag=tag, active_only=True, target_enemy=target_enemy, state_path=state_path)
    if not tasks:
        return {"ok": True, "orders": 0, "tasks": [], "note": "no active spearhead task for %s" % target_enemy}
    sp_rows = list(st.get("spearhead_rows") or ())
    if not sp_rows:
        return {"ok": True, "orders": 0, "tasks": [], "note": "no spearhead divisions present"}

    ctx = _init_spear_context(g, st, target_enemy, sp_rows, dry_run)
    task_reports = [_run_single_task(ctx, task, sp_rows) for task in tasks]
    return {"ok": True, "orders": ctx.total_orders, "tasks": task_reports, "dry_run": bool(dry_run)}
