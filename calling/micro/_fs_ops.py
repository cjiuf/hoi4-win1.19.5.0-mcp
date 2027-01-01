# -*- coding: utf-8 -*-
"""旧版战时微操接口层：边境补洞、残血停攻、集中突击与单步战时 Tick。"""
from __future__ import annotations

import importlib

from ._fs_meta import (
    HALT_ORG,
    HALT_STR_PCT,
    MIN_ATTACK_ORG,
    MIN_ATTACK_STR_PCT,
    _enemy_state,
    _fs_hook,
    _is_front_src,
    _own_or_held,
    _terrain_name,
)
from ._fs_scan import _front_state
from . import _path_graph as _pgraph
from . import _path_move as _pmove
from ._path_graph import DEFAULT_GARRISON, FLAG_SETS


def _adjacent_gap_candidates(st, ep, empty, min_garrison):
    """优先从缺口邻省筛选可立即顶上的静止师，且不抽空其他前线省驻防。"""
    own_or_held = _fs_hook("_own_or_held", _own_or_held)
    is_front_src = _fs_hook("_is_front_src", _is_front_src)
    candidates = []
    for src in st["adj"].get(ep, ()):
        if not own_or_held(st, src):
            continue
        stay = st["staying"].get(src, 0)
        if is_front_src(st, src) and stay - 1 < min_garrison:
            continue
        if src in empty and stay <= 1:
            continue
        for r in st["ours_by"].get(src, []):
            if r["moving"]:
                continue
            # 超过 4 师的超叠省允许低组织度/断补师疏散走出
            if stay <= 4 and (r["oos"] >= 5 or r["org_pct"] < 0.35):
                continue
            score = 100.0 + r["org_pct"] * 50.0 + min(stay, 4) * 10.0
            candidates.append((score, src, r))
    return candidates


def _depth_gap_candidates(g, st, ep, border):
    """邻省无可用兵力时，从非边境纵深省寻找存在合法陆路路径的预备师。"""
    owners, own_tags = st["owners"], st["own_tags"]
    candidates = []
    for src, rows in st["ours_by"].items():
        if src in border:
            continue
        idle = [r for r in rows if not r["moving"]]
        if not idle:
            continue
        if _pgraph._land_path(g, src, ep, owners, own_tags) is None:
            continue
        for r in idle:
            candidates.append((60.0 + r["org_pct"] * 50.0, src, r))
    return candidates


def _pick_gap_divisions(g, st, ep, min_garrison=DEFAULT_GARRISON):
    """为空边境省 ep 挑选 1-2 个增援师，避免抽空原有前线驻防。"""
    border = set(st["border"])
    empty = {p for p in border if st["staying"][p] + st["incoming"][p] == 0}
    candidates = _adjacent_gap_candidates(st, ep, empty, min_garrison)
    if not candidates:
        candidates = _depth_gap_candidates(g, st, ep, border)
    candidates.sort(key=lambda x: -x[0])
    return candidates


def _plug_single_gap(g, st, ep, min_garrison, used, errbuf, dry_run):
    """为单个空边境省 ep 挑选并下达 1-2 个师的补洞移动命令，返回结果记录列表。"""
    pick_fn = _fs_hook("_pick_gap_divisions", _pick_gap_divisions)
    picks = [
        (s, src, r)
        for s, src, r in pick_fn(g, st, ep, min_garrison)
        if r["ptr"] not in used
    ]
    want = 2 if len(picks) >= 4 else 1
    chosen = picks[:want]
    if not chosen:
        return [{"province": ep, "ok": False, "error": "no reserve division available"}]
    rows = []
    for _, src, r in chosen:
        used.add(r["ptr"])
        if dry_run:
            rows.append({
                "province": ep, "from": src, "division": hex(r["ptr"]),
                "ok": True, "dry_run": True,
            })
            st["incoming"][ep] += 1
            st["staying"][src] -= 1
            continue
        ok, cmd, planned, err, fb = _pmove._run_move(
            g, r["ptr"], ep, FLAG_SETS["move"], errbuf
        )
        rows.append({
            "province": ep, "from": src, "division": hex(r["ptr"]),
            "ok": ok, "command": hex(cmd) if cmd else None,
            "planned_path": planned, "error": err, "fallback": fb,
        })
        if ok:
            st["incoming"][ep] += 1
            st["staying"][src] -= 1
    return rows


def plug_border_gaps(
    g, target_tag, min_garrison=DEFAULT_GARRISON, max_gaps=None, dry_run=False
):
    """扫描无驻防且无在途增援的边境省并调兵填补缺口。"""
    importlib.import_module("unitorders")
    st = _fs_hook("_front_state", _front_state)(g, target_tag)
    border = st["border"]
    empty = [p for p in border if st["staying"][p] + st["incoming"][p] == 0]
    if max_gaps:
        empty = empty[:int(max_gaps)]
    if not empty:
        return {
            "ok": True, "target_tag": st["target_tag"],
            "border_province_count": len(border),
            "empty_border_provinces": [], "plugged_gaps": 0,
            "gaps": [], "note": "no empty border province",
        }
    rows, used = [], set()
    own_attach = g._inj is None
    if own_attach:
        g.attach()
    try:
        errbuf = _pgraph._alloc_errbuf(g)
        _pgraph._reset_errbuf(g.p, errbuf)
        for ep in empty:
            rows.extend(_plug_single_gap(g, st, ep, min_garrison, used, errbuf, dry_run))
    finally:
        if own_attach:
            g.detach()
    plugged = len({r["province"] for r in rows if r.get("ok")})
    still = [p for p in empty if st["staying"][p] + st["incoming"][p] == 0]
    return {
        "ok": plugged > 0 and not still,
        "target_tag": st["target_tag"],
        "border_province_count": len(border),
        "empty_border_provinces": empty,
        "plugged_gaps": plugged,
        "still_empty": still,
        "gaps": rows,
        "dry_run": bool(dry_run),
    }


def _halt_dying_attacks(g, st, max_halt=10):
    """停止已失去战斗力却仍在强攻敌省的残血师，避免进攻耗光整师编制（撤退行军放行）。"""
    import unitorders
    halted, failed = [], []
    for pv, rows in (st.get("ours_by") or {}).items():
        for r in rows:
            if len(halted) >= max_halt:
                return halted, failed
            if not r.get("moving"):
                continue
            if r["str_pct"] >= HALT_STR_PCT and r["org"] >= HALT_ORG:
                continue
            path = r.get("path") or []
            dest = path[-1] if path else None
            if dest is None or st["owners"].get(dest) in st["own_tags"]:
                continue
            try:
                ok, err = unitorders.halt(g, r["ptr"])
                rec = {"division": hex(r["ptr"]), "from": pv, "to": dest,
                       "str_pct": r["str_pct"], "org": r["org"]}
                if not ok and err:
                    rec["error"] = err
                (halted if ok else failed).append(rec)
            except Exception as e:
                failed.append({"division": hex(r["ptr"]), "error": str(e)})
    return halted, failed


def _ready_divisions_for_dir(st, p, q, min_org_pct, max_oos):
    """计算从单个进攻方向 p 突击敌省 q 时，留守保底后可投入的就绪师列表。"""
    adj, owners = st["adj"], st["owners"]
    rows = [r for r in st["ours_by"].get(p, []) if not r["moving"]]
    stay = len(rows)
    other_enemy = [
        n for n in adj.get(p, ())
        if owners.get(n) == st["target_tag"] and n != q
    ]
    keep = (2 if stay >= 5 else 1) if other_enemy else 0
    ready = [
        r for r in rows
        if r["str_pct"] >= MIN_ATTACK_STR_PCT
        and r["org"] >= MIN_ATTACK_ORG
        and r["org_pct"] >= min_org_pct
        and r["oos"] < max_oos
        and r["org"] > 0
    ]
    max_take = max(0, stay - keep)
    ready.sort(key=lambda r: -(r["org_pct"] * 0.6 + r["str_pct"] * 0.4))
    return {
        "province": p, "staying": stay, "keep": keep,
        "ready": ready[:max_take], "other_enemy": other_enemy,
    }


def _select_attack_plan(per_dir, total_want):
    """确保各方向先各贡献 1 师展开多向宽幅，再按综合战斗力降序补满至 total_want 并去重。"""
    chosen = []
    for d in sorted(per_dir, key=lambda x: -len(x["ready"])):
        if d["ready"] and len(chosen) < total_want:
            chosen.append((d["province"], d["ready"][0]))
            d["ready"] = d["ready"][1:]
    pool = [(d["province"], r) for d in per_dir for r in d["ready"]]
    pool.sort(key=lambda item: -(item[1]["org_pct"] * 0.6 + item[1]["str_pct"] * 0.4))
    for src, r in pool:
        if len(chosen) >= total_want:
            break
        chosen.append((src, r))
    seen, out = set(), []
    for src, r in chosen:
        if src is None or r["ptr"] in seen:
            continue
        seen.add(r["ptr"])
        out.append((src, r))
    return out


def _attack_candidates(st, q, mode):
    """为敌省 q 挑选多方向进攻候选师组合，同时保留各发起省的基础守军。"""
    total_want = {"careful": 6, "balanced": 8, "aggressive": 9}.get(mode, 8)
    dirs = [p for p in st["adj"].get(q, ()) if st["owners"].get(p) in st["own_tags"]]
    per_dir = [_ready_divisions_for_dir(st, p, q, 0.55, 3) for p in dirs]
    out = _select_attack_plan(per_dir, total_want)
    return out, per_dir, dirs


def _score_target(st, q):
    """综合地形、多方向夹击数、敌军数量与敌军平均组织度为目标省 q 评分。"""
    terrain = (_fs_hook("_terrain_name", _terrain_name)(st, q) or "").lower()
    score = 0.0
    if "plains" in terrain:
        score += 50
    elif "hills" in terrain or "forest" in terrain:
        score -= 20
    elif any(x in terrain for x in ("mountain", "urban", "city", "marsh", "jungle")):
        score -= 60
    dirs = [p for p in st["adj"].get(q, ()) if st["owners"].get(p) in st["own_tags"]]
    score += max(0, len(dirs) - 1) * 30
    e = _fs_hook("_enemy_state", _enemy_state)(st, q)
    score -= e["count"] * 12
    score += (1.0 - e["avg_org_pct"]) * 25 if e["count"] else 35
    return round(score, 1), terrain, dirs, e


def _no_border_attack_result(g, st, mode, tag, plug_border_gaps_done):
    """本地邻接表无边境时向引擎 CFront 交叉求证，区分真无边境与 mapadj.pkl 缓存过期。"""
    eng, eng_err = None, None
    try:
        import armyops_win as _aw
        me_tag = g.player_tag() if tag is None else tag
        segs = _aw.fronts_towards(g, st["target_tag"], me_tag)
        eng = sum(len(s.get("border_provinces") or []) for s in segs)
    except Exception as exc:
        eng_err = repr(exc)
    out = {
        "ok": False, "target_tag": st["target_tag"], "mode": mode,
        "error": "no land border with %s (mapadj: 0)" % st["target_tag"],
        "mapadj_border_provinces": 0, "engine_border_provinces": eng,
        "accepted_total": 0, "refused_total": 0,
        "plugged_gaps": plug_border_gaps_done,
    }
    if eng_err:
        out["engine_error"] = eng_err
    if eng:
        out["error"] = (
            "no land border with %s according to mapadj.pkl, but the "
            "engine's CFront reports %d border province(s) -- the "
            "cached adjacency graph is stale. Use "
            "hoi4_border_fronts + hoi4_move_divisions instead."
            % (st["target_tag"], eng)
        )
        out["hint"] = "mapadj_stale"
    return out


def _select_attack_targets(st, mode, limit):
    """评分并筛选出兵力满足门槛的前 limit 个突击目标省及被跳过列表。"""
    score_fn = _fs_hook("_score_target", _score_target)
    cand_fn = _fs_hook("_attack_candidates", _attack_candidates)
    need = 4 if mode == "careful" else 6
    scored, skipped = [], []
    for q in sorted(st["enemy_provs"]):
        if not any(st["owners"].get(p) in st["own_tags"] for p in st["adj"].get(q, ())):
            continue
        score, terrain, dirs, e = score_fn(st, q)
        plan, per_dir, _ = cand_fn(st, q, mode)
        if len(plan) < need:
            skipped.append({
                "province": q, "terrain": terrain, "score": score,
                "ready": len(plan), "need": need,
                "reason": "not enough ready divisions after home guard",
            })
            continue
        scored.append({
            "province": q, "score": score, "terrain": terrain,
            "directions": len(dirs), "enemy": e, "plan": plan, "per_dir": per_dir,
        })
    scored.sort(key=lambda x: -x["score"])
    return scored[:limit], skipped


def _dispatch_target_attack(g, target, used_global, errbuf):
    """对单个突击目标省发送全部已选师的进攻命令，返回目标记录与接收/拒收计数。"""
    q = target["province"]
    rec = {
        "province": q, "terrain": target["terrain"], "score": target["score"],
        "directions": target["directions"], "enemy": target["enemy"],
        "divisions": [], "results": [],
    }
    accepted, refused = 0, 0
    for src, r in target["plan"]:
        if r["ptr"] in used_global:
            continue
        used_global.add(r["ptr"])
        ok, cmd, _planned, err, fb = _pmove._run_move(
            g, r["ptr"], q, FLAG_SETS["attack"], errbuf
        )
        rec["divisions"].append(hex(r["ptr"]))
        rec["results"].append({
            "division": hex(r["ptr"]), "from": src, "ok": ok,
            "command": hex(cmd) if cmd else None, "error": err, "fallback": fb,
        })
        if ok:
            accepted += 1
        else:
            refused += 1
    rec["accepted"] = accepted
    rec["refused"] = refused
    return rec, accepted, refused


def _execute_attack_targets(g, st, targets):
    """在单次 attach 会话内先叫停残血进攻，再向已选目标下达集中进攻指令。"""
    halt_fn = _fs_hook("_halt_dying_attacks", _halt_dying_attacks)
    rows, accepted_total, refused_total = [], 0, 0
    used_global = set()
    halted, halt_failed = [], []
    own_attach = g._inj is None
    if own_attach:
        g.attach()
    try:
        errbuf = _pgraph._alloc_errbuf(g)
        _pgraph._reset_errbuf(g.p, errbuf)
        try:
            halted, halt_failed = halt_fn(g, st)
        except Exception as exc:
            halt_failed = [{"error": str(exc)}]
        for target in targets:
            rec, acc, ref = _dispatch_target_attack(g, target, used_global, errbuf)
            accepted_total += acc
            refused_total += ref
            if rec["results"]:
                rows.append(rec)
    finally:
        if own_attach:
            g.detach()
    return rows, accepted_total, refused_total, halted, halt_failed


def attack_country(
    g, target_tag, mode="balanced", max_attacks=2, tag=None, plug_border_gaps_done=0
):
    """集中拳头进攻：精选 1-2 个软肋敌省、每省投入 6-9 师，并保留各发起省留守兵力。"""
    st = _fs_hook("_front_state", _front_state)(g, target_tag)
    if not st["border"]:
        return _no_border_attack_result(g, st, mode, tag, plug_border_gaps_done)
    limit = min(2, max(1, int(max_attacks or 2)))
    targets, skipped = _select_attack_targets(st, mode, limit)
    rows, accepted_total, refused_total, halted, halt_failed = _execute_attack_targets(
        g, st, targets
    )
    return {
        "ok": accepted_total > 0 or plug_border_gaps_done > 0,
        "target_tag": st["target_tag"], "mode": mode,
        "attacks": rows, "attacks_count": len(rows),
        "accepted_total": accepted_total, "refused_total": refused_total,
        "halted_weak_attacks": halted, "halt_failed": halt_failed,
        "plugged_gaps": plug_border_gaps_done,
        "skipped": skipped[:20], "skipped_count": len(skipped),
        "note": (
            "accepted means the game's CCommand::Run accepted the order; it does NOT "
            "mean the province was captured. Check hoi4_front_changes with reset=true."
        ),
    }


def wartime_status(g):
    """查询当前是否处于交战状态、敌国标签列表与游戏内日期文本。"""
    import combat
    try:
        at = bool(combat.at_war(g))
    except Exception:
        at = False
    enemies = []
    try:
        enemies = combat.enemy_tags(g)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('micro._fs_ops.wartime_status', _diag_e)
    date = None
    try:
        date = g.date()["text"]
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('micro._fs_ops.wartime_status', _diag_e)
    return {
        "ok": True, "at_war": at, "enemy": enemies[0] if enemies else None,
        "enemies": enemies, "date": date,
    }


def wartime_step(g, target_tag=None, max_attacks=2, dry_run=False):
    """执行一步本地战时微操：收编未分配师 -> 填补边境缺口 -> 发起集中突击。"""
    status = _fs_hook("wartime_status", wartime_status)(g)
    enemy = (target_tag or status.get("enemy") or "").upper() or None
    if not status.get("at_war") or not enemy:
        return {
            "ok": False, "at_war": bool(status.get("at_war")), "enemy": enemy,
            "date": status.get("date"), "error": "not at war or no enemy tag",
            "plugged_gaps": 0, "accepted_total": 0, "refused_total": 0,
        }
    housekeep = None
    try:
        n_unassigned = len(g.unassigned_divisions())
        if n_unassigned >= 1 and not dry_run:
            housekeep = g.housekeep_divisions()
        elif n_unassigned >= 1:
            housekeep = {"dry_run": True, "unassigned": n_unassigned}
    except Exception as exc:
        housekeep = {"ok": False, "error": str(exc)}
    plug_fn = _fs_hook("plug_border_gaps", plug_border_gaps)
    atk_fn = _fs_hook("attack_country", attack_country)
    gaps = plug_fn(g, enemy, dry_run=dry_run)
    atk = atk_fn(
        g, enemy, mode="balanced", max_attacks=max_attacks,
        plug_border_gaps_done=gaps.get("plugged_gaps", 0),
    )
    return {
        "ok": bool(gaps.get("plugged_gaps", 0) > 0 or atk.get("accepted_total", 0) > 0),
        "at_war": True, "enemy": enemy, "date": status.get("date"),
        "housekeep": housekeep,
        "plugged_gaps": gaps.get("plugged_gaps", 0),
        "still_empty": gaps.get("still_empty", []),
        "accepted_total": atk.get("accepted_total", 0),
        "refused_total": atk.get("refused_total", 0),
        "halted_weak_attacks": len(atk.get("halted_weak_attacks") or []),
        "gap_detail": gaps,
        "attack_detail": atk,
        "dry_run": bool(dry_run),
    }
