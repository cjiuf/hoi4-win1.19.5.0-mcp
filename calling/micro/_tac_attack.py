# -*- coding: utf-8 -*-
"""进攻与牵制法则：目标评分、角色分离宽幅规划、集中重点进攻（法则 3）与牵制进攻（法则 4）。"""
from __future__ import annotations

from ._tac_common import _div_strength_score, _prepare_errbuf, _tac_hook
from .front_state import (
    CA_AVOID_STATES as _orig_CA_AVOID_STATES,
    CA_PRIORITY_STATES as _orig_CA_PRIORITY_STATES,
    MIN_ATTACK_ORG_PCT as _orig_MIN_ATTACK_ORG_PCT,
    MIN_ATTACK_STR_PCT as _orig_MIN_ATTACK_STR_PCT,
    _attack_keep as _orig_attack_keep,
    _enemy_state as _orig_enemy_state,
    _is_front_src as _orig_is_front_src,
    _needed as _orig_needed,
    _own_or_held as _orig_own_or_held,
    _state_of_province as _orig_state_of_province,
    _terrain_name as _orig_terrain_name,
    _terrain_width as _orig_terrain_width,
    _vp_ring_bonus as _orig_vp_ring_bonus,
)
from ._path_graph import FLAG_SETS as _orig_FLAG_SETS
from ._path_move import _run_move as _orig_run_move

_HARD_TERRAINS = ("mountain", "urban", "city", "marsh", "jungle")


def _terrain_score_delta(terrain: str) -> float:
    """根据目标省地形返回进攻评分加减值（平原加分，山地/城市/沼泽扣分）。"""
    if "plains" in terrain:
        return 60.0
    if "hills" in terrain or "forest" in terrain:
        return -25.0
    if any(x in terrain for x in _HARD_TERRAINS):
        return -80.0
    return 0.0


def _strategic_score_bonus(st, prov, st_id, directive, why: list) -> float:
    """叠加剧本优先级州/避战州、战区指定省州与胜利点环带加分。"""
    etag = str(st.get("target_tag") or "").upper()
    ca_prio = _tac_hook("CA_PRIORITY_STATES", _orig_CA_PRIORITY_STATES)
    ca_avoid = _tac_hook("CA_AVOID_STATES", _orig_CA_AVOID_STATES)
    vp_bonus_fn = _tac_hook("_vp_ring_bonus", _orig_vp_ring_bonus)
    score = 0.0
    ca_add = (ca_prio.get(etag) or {}).get(st_id, 0)
    ca_sub = (ca_avoid.get(etag) or {}).get(st_id, 0)
    if ca_add:
        score += ca_add
        why.append("ca_priority_state_%s" % st_id)
    if ca_sub:
        score += ca_sub
        why.append("ca_avoid_state_%s" % st_id)
    if prov in (directive.get("priority_provinces") or ()):
        score += 300
        why.append("priority_province")
    if st_id in (directive.get("priority_states") or ()):
        score += 200
        why.append("priority_state")
    vp_b = vp_bonus_fn().get(prov, 0)
    if vp_b:
        score += vp_b
        why.append("vp_ring_%d" % vp_b)
    return score


def _score_target_v5(st, q, directive):
    """综合敌军空防、断补、地形、多方向夹击与战略权重为敌省打分。"""
    terrain_fn = _tac_hook("_terrain_name", _orig_terrain_name)
    enemy_fn = _tac_hook("_enemy_state", _orig_enemy_state)
    p2s_fn = _tac_hook("_state_of_province", _orig_state_of_province)
    terrain = (terrain_fn(st, q) or "").lower()
    enemy = enemy_fn(st, q)
    st_id = p2s_fn().get(q)
    dirs = [p for p in st["adj"].get(q, ()) if st["owners"].get(p) in st["own_tags"]]
    why = []
    score = _strategic_score_bonus(st, q, st_id, directive, why)
    if enemy["count"] == 0:
        score += 600
        why.append("undefended")
    if enemy["oos"] >= 3:
        score += 500
        why.append("out_of_supply")
    score += _terrain_score_delta(terrain)
    score += 35 * max(0, len(dirs) - 1)
    score -= 30 * enemy["count"]
    return {"province": q, "score": round(score, 1), "terrain": terrain,
            "directions": len(dirs), "enemy": enemy, "why": why}


def _is_defended_ready(row: dict, min_org: float) -> bool:
    """判定单师是否达到强攻有守军省份的组织度/编制/补给门槛。"""
    if row["org_pct"] < min_org or row["str_pct"] < 0.55:
        return False
    return row["oos"] < 3 and row["org"] > 0


def _dir_ready_for_empty(src, rows, keep):
    """空省快占：允许比常规留守少留 1 师，挑选满足低门槛的突击师。"""
    eff_keep = max(0, keep - 1)
    cand = [
        r for r in rows
        if r["org_pct"] >= 0.40 and r["str_pct"] >= 0.40 and r["oos"] < 4
    ]
    cand.sort(key=lambda r: (0 if r.get("role") == "spearhead" else 1, -r["org_pct"]))
    allowed = max(0, len(rows) - eff_keep)
    if allowed > 0 and cand:
        return {"province": src, "keep": eff_keep,
                "staying": len(rows), "ready": cand[:allowed]}
    return None


def _dir_ready_for_defended(src, rows, keep):
    """有守军强攻：优先保留填线师看家，多余装甲/填线师按各自组织度门槛出击。"""
    line = [r for r in rows if r.get("role") != "spearhead"]
    spear = [r for r in rows if r.get("role") == "spearhead"]
    line.sort(key=_div_strength_score)
    guards_line = line[:keep]
    spare_line = line[keep:]
    guard_short = max(0, keep - len(guards_line))
    spare_spear = spear[guard_short:]
    ready_spear = [r for r in spare_spear if _is_defended_ready(r, 0.50)]
    ready_line = [r for r in spare_line if _is_defended_ready(r, 0.62)]
    ready = ready_spear + ready_line
    if not ready:
        return None
    return {"province": src, "keep": keep, "staying": len(rows), "ready": ready}


def _collect_width_directions(st, prov, enemy_n, used):
    """汇总目标省各我方邻省的可用突击梯队与师宽度样本。"""
    own_or_held = _tac_hook("_own_or_held", _orig_own_or_held)
    attack_keep = _tac_hook("_attack_keep", _orig_attack_keep)
    is_front_src = _tac_hook("_is_front_src", _orig_is_front_src)
    per_dir, widths = [], []
    for src in st["adj"].get(prov, ()):
        if not own_or_held(st, src):
            continue
        rows = [r for r in st["ours_by"].get(src, [])
                if not r["moving"] and r["ptr"] not in used]
        if not rows:
            continue
        widths.extend(float(r.get("width") or 20) for r in rows[:2])
        keep = attack_keep(st, src, prov) if is_front_src(st, src) else 0
        entry = (_dir_ready_for_empty(src, rows, keep) if enemy_n == 0
                 else _dir_ready_for_defended(src, rows, keep))
        if entry is not None:
            per_dir.append(entry)
    return per_dir, widths


def _meets_width_threshold(per_dir, enemy_n, need) -> bool:
    """校验待命总师数与多方向夹击条件（杜绝单方向步兵硬撞 2+ 守军）。"""
    if enemy_n < 1:
        return True
    total_ready = sum(len(d["ready"]) for d in per_dir)
    spear_n = sum(1 for d in per_dir for r in d["ready"]
                  if r.get("role") == "spearhead")
    need_eff = (2 if spear_n >= 1 else 3) if enemy_n == 1 else need
    if total_ready < need_eff:
        return False
    if enemy_n >= 2 and len(per_dir) < 2 and spear_n < 3:
        return False
    return True


def _select_width_units(per_dir, widths, enemy_n, max_width):
    """先每方向各取 1 师铺开正面宽度，再按矛头/战力补齐预备队列上限。"""
    widths.sort()
    div_w = widths[len(widths) // 2] if widths else 20.0
    width_cap = max_width + 2.0 * div_w
    chosen, width = [], 0.0
    for item in sorted(per_dir, key=lambda x: -len(x["ready"])):
        if not item["ready"]:
            continue
        w0 = float(item["ready"][0].get("width") or 20.0)
        if width + w0 > max_width:
            continue
        row = item["ready"].pop(0)
        chosen.append((item["province"], row))
        width += float(row.get("width") or 20.0)
    if enemy_n == 0:
        return chosen[:2], width
    pool = [(d["province"], r) for d in per_dir for r in d["ready"]]
    pool.sort(key=lambda x: (0 if x[1].get("role") == "spearhead" else 1,
                             _div_strength_score(x[1])))
    for src, row in pool:
        if len(chosen) >= 12:
            break
        rw = float(row.get("width") or 20.0)
        if width + rw > width_cap:
            continue
        chosen.append((src, row))
        width += rw
    return chosen, width


def _width_plan(st, target, directive, used):
    """角色分离的重点突破宽幅编组：空省快占、强攻守家与多方向宽度上限控制。"""
    prov = target["province"]
    terrain_width = _tac_hook("_terrain_width", _orig_terrain_width)
    needed_fn = _tac_hook("_needed", _orig_needed)
    max_width = terrain_width(st, prov, target["directions"])
    enemy_n = int(target["enemy"].get("count") or 0)
    need = needed_fn(enemy_n)
    per_dir, widths = _collect_width_directions(st, prov, enemy_n, used)
    if not per_dir or not _meets_width_threshold(per_dir, enemy_n, need):
        return [], max_width, 0.0
    chosen, width = _select_width_units(per_dir, widths, enemy_n, max_width)
    return chosen, max_width, width


def _rank_attack_candidates(st, directive) -> list:
    """对所有相邻敌省打分并按降序排列。"""
    score_fn = _tac_hook("_score_target_v5", _score_target_v5)
    candidates = []
    for prov in sorted(st["enemy_provs"]):
        item = score_fn(st, prov, directive)
        if item["directions"]:
            candidates.append(item)
    candidates.sort(key=lambda x: -x["score"])
    return candidates


def _dispatch_attack_target(g, target, plan, max_width, width, used,
                            max_moves, accepted_total, errbuf, dry_run: bool):
    """向单一目标省下发编组进攻指令并汇总接受/拒单统计。"""
    run_move = _tac_hook("_run_move", _orig_run_move)
    flag_sets = _tac_hook("FLAG_SETS", _orig_FLAG_SETS)
    target["max_width"] = max_width
    target["planned_width"] = round(width, 1)
    rec = {
        "province": target["province"], "score": target["score"],
        "terrain": target["terrain"], "directions": target["directions"],
        "enemy": target["enemy"], "max_width": max_width,
        "planned_width": round(width, 1), "why": target["why"], "results": [],
    }
    for src, row in plan:
        if row["ptr"] in used or accepted_total >= max_moves:
            continue
        used.add(row["ptr"])
        if dry_run:
            rec["results"].append({"division": hex(row["ptr"]), "from": src,
                                   "ok": True, "dry_run": True})
            continue
        ok, cmd, _planned, err, fb = run_move(
            g, row["ptr"], target["province"], flag_sets["attack"], errbuf
        )
        rec["results"].append({
            "division": hex(row["ptr"]), "from": src, "role": row.get("role"),
            "ok": ok, "command": hex(cmd) if cmd else None,
            "error": err, "fallback": fb,
        })
        if ok:
            accepted_total += 1
    rec["accepted"] = sum(1 for x in rec["results"] if x.get("ok"))
    rec["refused"] = sum(1 for x in rec["results"] if not x.get("ok"))
    return rec, accepted_total


def _is_already_under_attack(st, target, need_q: int) -> bool:
    """判定目标省是否已有足够师正在进攻，避免每拍重发重置战斗进度。"""
    already_atk = st.get("attacking_into", {}).get(target["province"], 0)
    if already_atk >= need_q or (target["enemy"]["count"] == 0 and already_atk >= 1):
        target["skipped"] = "already_under_attack (%d/%d)" % (already_atk, need_q)
        return True
    return False


def _width_attack(g, st, directive, stance="balanced_attack", max_targets=None,
                  dry_run=False, max_moves=16, skip=None):
    """法则 3：集中重点突破进攻（空省免费快占上限 4，有守军重点轴受 max_targets 约束）。"""
    if max_targets is None:
        max_targets = 3 if stance == "blitzkrieg" else 2
    skip_set = {int(x) for x in (skip or ()) if x}
    needed_fn = _tac_hook("_needed", _orig_needed)
    width_plan = _tac_hook("_width_plan", _width_plan)
    candidates = _rank_attack_candidates(st, directive)
    empties = [t for t in candidates if t["enemy"]["count"] == 0][:4]
    defended = [t for t in candidates if t["enemy"]["count"] >= 1]
    rows, used = [], set()
    accepted_total = schwerpunkt_n = 0
    errbuf = _prepare_errbuf(g, dry_run, reset=True)
    for target in empties + defended:
        if accepted_total >= max_moves:
            break
        if target["province"] in skip_set:
            continue
        enemy_n = target["enemy"]["count"]
        need_q = needed_fn(enemy_n)
        if _is_already_under_attack(st, target, need_q):
            continue
        if enemy_n >= 1 and schwerpunkt_n >= max_targets:
            break
        plan, max_width, width = width_plan(st, target, directive, used)
        if len(plan) < need_q:
            target["skipped"] = "not enough ready divisions after home guard (%d)" % len(plan)
            continue
        rec, accepted_total = _dispatch_attack_target(
            g, target, plan, max_width, width, used,
            max_moves, accepted_total, errbuf, dry_run,
        )
        if rec["accepted"] and enemy_n >= 1:
            schwerpunkt_n += 1
        rows.append(rec)
    return {
        "ok": sum(r["accepted"] for r in rows) > 0,
        "targets": rows,
        "schwerpunkte": schwerpunkt_n,
        "empty_grabs": sum(1 for r in rows if r["enemy"]["count"] == 0),
        "accepted_total": sum(r["accepted"] for r in rows),
        "refused_total": sum(r["refused"] for r in rows),
        "skipped": [{"province": t["province"], "score": t["score"],
                     "reason": t.get("skipped")}
                    for t in candidates if t.get("skipped")][:20],
        "scored_count": len(candidates),
        "note": "accepted != captured; verify with hoi4_front_changes(reset=true)",
    }


def _find_pin_donor(st, enemy_prov, directive):
    """在正在增援的敌省周边寻找满足进攻门槛的富余填线师执行牵制。"""
    own_or_held = _tac_hook("_own_or_held", _orig_own_or_held)
    is_front_src = _tac_hook("_is_front_src", _orig_is_front_src)
    min_org = _tac_hook("MIN_ATTACK_ORG_PCT", _orig_MIN_ATTACK_ORG_PCT)
    min_str = _tac_hook("MIN_ATTACK_STR_PCT", _orig_MIN_ATTACK_STR_PCT)
    min_garr = int(directive.get("min_garrison") or 1)
    for src in st["adj"].get(enemy_prov, ()):
        if not own_or_held(st, src):
            continue
        keep = min_garr if is_front_src(st, src) else 0
        if st["staying"][src] - keep < 2:
            continue
        cand = [
            r for r in st["ours_by"].get(src, [])
            if not r["moving"] and r.get("role") == "line_holder"
            and r["org_pct"] >= min_org and r["str_pct"] >= min_str and r["oos"] < 3
        ]
        if cand:
            cand.sort(key=lambda r: -r["org_pct"])
            return src, cand[0]
    return None


def _dispatch_pin_move(g, st, target, pin_prov, src, row, feeding_n, errbuf, dry_run: bool) -> dict:
    """下发单师牵制进攻指令并同步出发省留守计数。"""
    if dry_run:
        return {"target": target, "pin_province": pin_prov, "from": src,
                "division": hex(row["ptr"]), "feeding": feeding_n,
                "ok": True, "dry_run": True}
    run_move = _tac_hook("_run_move", _orig_run_move)
    flag_sets = _tac_hook("FLAG_SETS", _orig_FLAG_SETS)
    ok, _cmd, _planned, err, fb = run_move(
        g, row["ptr"], pin_prov, flag_sets["attack"], errbuf
    )
    if ok:
        st["staying"][src] = st["staying"].get(src, 0) - 1
    return {"target": target, "pin_province": pin_prov, "from": src,
            "division": hex(row["ptr"]), "feeding": feeding_n,
            "ok": ok, "error": err, "fallback": fb}


def _try_pin_target(g, st, directive, target, errbuf, dry_run: bool):
    """检查目标省周围正在向其增援的敌省并下发至多 1 次牵制进攻。"""
    for enemy_prov in st["adj"].get(target, ()):
        if st["owners"].get(enemy_prov) != st["target_tag"]:
            continue
        feeding = [r for r in st["theirs_by"].get(enemy_prov, [])
                   if r.get("path") and target in r["path"]]
        if not feeding:
            continue
        donor = _find_pin_donor(st, enemy_prov, directive)
        if not donor:
            continue
        src, row = donor
        return _dispatch_pin_move(
            g, st, target, enemy_prov, src, row, len(feeding), errbuf, dry_run
        )
    return None


def _pinning_attack(g, st, directive, attack_rows, max_pins=2, dry_run=False):
    """法则 4：对正往我方突破目标增援的邻近敌省派 1 个填线师实施牵制钉死。"""
    targets = [r["province"] for r in attack_rows.get("targets", [])]
    if not targets:
        return {"ok": True, "pins": [], "note": "no attack target this tick"}
    pins = []
    errbuf = _prepare_errbuf(g, dry_run, reset=True)
    for target in targets:
        if len(pins) >= max_pins:
            break
        rec = _try_pin_target(g, st, directive, target, errbuf, dry_run)
        if rec is not None:
            pins.append(rec)
    return {"ok": True, "pins": pins, "pinned": sum(1 for p in pins if p.get("ok"))}
