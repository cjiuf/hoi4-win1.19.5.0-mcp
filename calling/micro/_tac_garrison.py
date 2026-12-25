# -*- coding: utf-8 -*-
"""战线稳固法则：新占省追踪与守城、前线补洞（法则 2a）及组织度轮换换防（法则 2b）。"""
from __future__ import annotations

from ._tac_common import (
    _div_strength_score,
    _effective_tile_count,
    _prepare_errbuf,
    _tac_hook,
)
from .front_state import (
    _free_pool as _orig_free_pool,
    _is_front_src as _orig_is_front_src,
    _own_or_held as _orig_own_or_held,
    _required_garrison as _orig_required_garrison,
)
from ._path_graph import (
    FLAG_SETS as _orig_FLAG_SETS,
    _land_path as _orig_land_path,
)
from ._path_move import _run_move as _orig_run_move
from .state_io import _date_raw as _orig_date_raw


def _update_captured_tracker(g, st, directive):
    """追踪最近 5 个游戏日（120 小时）内新占领的陆地省份集合。"""
    date_raw = _tac_hook("_date_raw", _orig_date_raw)
    raw_now = date_raw(g) or 0
    own_now = sorted(
        p for p, t in st["owners"].items()
        if t in st["own_tags"] and st["ptype"].get(p) == "land"
    )
    prev_own = {int(x) for x in (directive.get("known_own_provs") or ())}
    cap_map = dict(directive.get("captured_at") or {})
    if prev_own and raw_now:
        for prov in own_now:
            if prov not in prev_own:
                cap_map[str(prov)] = raw_now
    own_set = set(own_now)
    fresh_map, recent_set = {}, set()
    for key, ts in cap_map.items():
        try:
            pid = int(key)
        except Exception:
            continue
        if pid in own_set and (not raw_now or (raw_now - int(ts)) <= 120):
            fresh_map[str(pid)] = int(ts)
            recent_set.add(pid)
    directive["known_own_provs"] = own_now
    directive["captured_at"] = fresh_map
    st["recent_captured"] = recent_set
    return recent_set


def _garrison_adjacent_donors(st, prov, recent, border_set, hubs, req, used) -> list:
    """从新占省的相邻友方省（原出发省）提取 1 跳增援师，避免拉锯回吐。"""
    own_or_held = _tac_hook("_own_or_held", _orig_own_or_held)
    donors = []
    for src in st["adj"].get(prov, ()):
        if not own_or_held(st, src) or src in recent:
            continue
        if src in border_set:
            keep = max(2, int(req.get(src, 2)))
        elif src in hubs:
            keep = 1
        else:
            keep = 0
        spare = st["staying"].get(src, 0) - keep
        if spare <= 0:
            continue
        avail = [
            r for r in st["ours_by"].get(src, [])
            if not r["moving"] and r["org_pct"] >= 0.45 and r["ptr"] not in used
        ]
        avail.sort(key=lambda r: (0 if r.get("role") == "spearhead" else 1,
                                  _div_strength_score(r)))
        donors.extend((1, src, r) for r in avail[:spare])
    return donors


def _garrison_pool_donors(g, st, prov, req, locked, used, existing_ptrs) -> list:
    """当邻格增援不足时，从 3 跳以内的自由预备池补充新占省守军。"""
    free_pool = _tac_hook("_free_pool", _orig_free_pool)
    land_path = _tac_hook("_land_path", _orig_land_path)
    extra = []
    for src, row in free_pool(g, st, req, locked=locked):
        if row["ptr"] in used or row["ptr"] in existing_ptrs:
            continue
        path = land_path(g, src, prov, st["owners"], st["own_tags"])
        if path is None or len(path) > 3:
            continue
        extra.append((len(path), src, row))
    return extra


def _dispatch_garrison_move(g, st, src, prov, hops, row, errbuf, dry_run: bool) -> dict:
    """执行单师增援新占省指令并同步内存状态，置位 moving 防同拍重分配。"""
    if dry_run:
        row["moving"] = True
        st["staying"][src] = st["staying"].get(src, 0) - 1
        st["incoming"][prov] = st["incoming"].get(prov, 0) + 1
        return {"from": src, "to": prov, "hops": hops,
                "division": hex(row["ptr"]), "ok": True, "dry_run": True}
    run_move = _tac_hook("_run_move", _orig_run_move)
    flag_sets = _tac_hook("FLAG_SETS", _orig_FLAG_SETS)
    ok, cmd, _planned, err, fb = run_move(
        g, row["ptr"], prov, flag_sets["move"], errbuf
    )
    if ok:
        row["moving"] = True
        st["staying"][src] = st["staying"].get(src, 0) - 1
        st["incoming"][prov] = st["incoming"].get(prov, 0) + 1
    return {"from": src, "to": prov, "hops": hops,
            "division": hex(row["ptr"]), "ok": ok,
            "command": hex(cmd) if cmd else None, "error": err, "fallback": fb}


def _select_garrison_donors(g, st, prov, need, recent, border_set, hubs, req, locked, used) -> list:
    """合并邻格与 3 跳自由池的候选守军并按距离与战力排序，最多取 min(need, 3) 师。"""
    donors = _garrison_adjacent_donors(st, prov, recent, border_set, hubs, req, used)
    if len(donors) < need:
        existing_ptrs = {x[2]["ptr"] for x in donors}
        donors.extend(_garrison_pool_donors(g, st, prov, req, locked, used, existing_ptrs))
    donors.sort(key=lambda x: (x[0], _div_strength_score(x[2])))
    return donors[:min(need, 3)]


def _garrison_captured(g, st, directive, target_garrison=3, max_moves=16, dry_run=False):
    """将原进攻出发省的闲置师快速推进至新占省份，杜绝单残师守城被敌反推。"""
    recent = set(st.get("recent_captured") or ())
    if not recent:
        return {"ok": True, "reinforced": 0, "moves": [], "provinces": []}
    req_fn = _tac_hook("_required_garrison", _orig_required_garrison)
    req = st.get("required") or req_fn(st, directive)
    st["required"] = req
    border_set = set(st["border"])
    hubs = set(st.get("reserve_hubs") or ())
    locked = set(st.get("locked_launch") or ()) | recent
    candidates = sorted(
        [p for p in recent
         if p in border_set or st["staying"].get(p, 0) + st["incoming"].get(p, 0) == 0],
        key=lambda p: (0 if p in border_set else 1,
                       st["staying"].get(p, 0) + st["incoming"].get(p, 0)),
    )
    if not candidates:
        return {"ok": True, "reinforced": 0, "moves": [], "provinces": []}
    errbuf = _prepare_errbuf(g, dry_run, reset=True)
    moves, used, reinforced = [], set(), []
    for prov in candidates:
        if len(moves) >= max_moves:
            break
        want = target_garrison if prov in border_set else 1
        need = want - _effective_tile_count(st, prov)
        if need <= 0:
            continue
        chosen = _select_garrison_donors(
            g, st, prov, need, recent, border_set, hubs, req, locked, used
        )
        if not chosen:
            continue
        reinforced.append(prov)
        for hops, src, row in chosen:
            if len(moves) >= max_moves:
                break
            used.add(row["ptr"])
            moves.append(_dispatch_garrison_move(g, st, src, prov, hops, row, errbuf, dry_run))
    return {"ok": True, "reinforced": sum(1 for m in moves if m.get("ok")),
            "provinces": reinforced, "recent_captured": sorted(recent),
            "moves": moves, "dry_run": bool(dry_run)}


def _collect_plug_deficits(st, border, req, max_gaps) -> list:
    """按空省优先、缺口降序汇总前线低于配额的省份清单。"""
    deficits = []
    for prov in border:
        have = _effective_tile_count(st, prov)
        need = req.get(prov, 1) - have
        if need > 0:
            deficits.append((0 if have == 0 else 1, -need, prov, need))
    deficits.sort()
    if max_gaps:
        return deficits[:int(max_gaps)]
    return deficits


def _build_plug_pool(g, st, req, locked, border, directive) -> list:
    """构建补洞预备池；防守态势（hold/prepare/defend）仅限本战线 2 跳纵深。"""
    free_pool = _tac_hook("_free_pool", _orig_free_pool)
    pool = free_pool(g, st, req, locked=locked)
    stance = str((directive or {}).get("stance") or "").lower()
    if stance in ("hold", "prepare", "defend", "defend_only"):
        near = set(border)
        for _ in range(2):
            near |= {nb for p in list(near) for nb in st["adj"].get(p, ())}
        pool = [(p, r) for (p, r) in pool if p in near]
    return pool


def _pick_pool_plug_donors(g, st, prov, want, pool, used) -> list:
    """优先取邻格预备师，不足时按陆路跳数（<=10 跳）从预备池取最近增援。"""
    adj_set = st["adj"].get(prov, ())
    picks = [(src, r) for src, r in pool if r["ptr"] not in used and src in adj_set]
    if len(picks) >= want:
        return picks
    land_path = _tac_hook("_land_path", _orig_land_path)
    picked_ptrs = {x[1]["ptr"] for x in picks}
    near = []
    for src, row in pool:
        if row["ptr"] in used or row["ptr"] in picked_ptrs:
            continue
        path = land_path(g, src, prov, st["owners"], st["own_tags"])
        if path is None or len(path) > 10:
            continue
        near.append((len(path), src, row))
    near.sort(key=lambda x: (x[0], _div_strength_score(x[2])))
    picks += [(src, r) for _dist, src, r in near[:max(0, want - len(picks))]]
    return picks


def _borrow_locked_plug_donor(st, locked, used) -> list:
    """空省紧急特例：常规预备池耗尽时，从锁定集结省借 1 师（永不抽空最后 1 师）。"""
    for src in sorted(locked):
        if st["staying"].get(src, 0) <= 1:
            continue
        cand = [
            r for r in st["ours_by"].get(src, [])
            if not r["moving"] and r["org_pct"] >= 0.35 and r["ptr"] not in used
        ]
        if cand:
            cand.sort(key=_div_strength_score)
            return [(src, cand[0])]
    return []


def _borrow_border_plug_donor(g, st, prov, used) -> list:
    """2026-11-18 BUG-G 兜底：从堆叠最厚（>2 师）且陆路可达的边境省借调 1 师。"""
    land_path = _tac_hook("_land_path", _orig_land_path)
    donors = []
    for src in st["border"]:
        if src == prov or st["staying"].get(src, 0) <= 2:
            continue
        if land_path(g, src, prov, st["owners"], st["own_tags"]) is None:
            continue
        cand = [
            r for r in st["ours_by"].get(src, [])
            if not r["moving"] and r["org_pct"] >= 0.45 and r["ptr"] not in used
        ]
        if cand:
            cand.sort(key=_div_strength_score)
            donors.append((st["staying"].get(src, 0), src, cand[0]))
    donors.sort(key=lambda x: -x[0])
    if donors:
        return [(donors[0][1], donors[0][2])]
    return []


def _select_plug_picks(g, st, prov, want, pool, locked, used) -> list:
    """三级降级选师：常规预备池 -> 空省借调锁定集结省 -> 厚堆边境省借调。"""
    picks = _pick_pool_plug_donors(g, st, prov, want, pool, used)
    if not picks and st["staying"].get(prov, 0) == 0 and locked:
        picks = _borrow_locked_plug_donor(st, locked, used)
    if not picks:
        picks = _borrow_border_plug_donor(g, st, prov, used)
    return picks[:want]


def _dispatch_plug_move(g, st, prov, src, row, need, used, errbuf, dry_run: bool) -> dict:
    """执行单师补洞指令；仅干跑或实际发令成功时计入 used 并更新计数。"""
    if dry_run:
        used.add(row["ptr"])
        row["moving"] = True
        st["incoming"][prov] = st["incoming"].get(prov, 0) + 1
        st["staying"][src] = st["staying"].get(src, 0) - 1
        return {"province": prov, "from": src, "division": hex(row["ptr"]),
                "role": row.get("role"), "ok": True, "dry_run": True, "need": need}
    run_move = _tac_hook("_run_move", _orig_run_move)
    flag_sets = _tac_hook("FLAG_SETS", _orig_FLAG_SETS)
    ok, cmd, planned, err, fb = run_move(
        g, row["ptr"], prov, flag_sets["move"], errbuf
    )
    if ok:
        used.add(row["ptr"])
        row["moving"] = True
        st["incoming"][prov] = st["incoming"].get(prov, 0) + 1
        st["staying"][src] = st["staying"].get(src, 0) - 1
    return {"province": prov, "from": src, "division": hex(row["ptr"]),
            "role": row.get("role"), "ok": ok, "need": need,
            "command": hex(cmd) if cmd else None,
            "planned_path": planned, "error": err, "fallback": fb}


def _plug_state(g, st, min_garrison=1, max_gaps=None, dry_run=False, directive=None):
    """法则 2a：按动态 required_garrison 配额补齐所有缺口边境省。"""
    req_fn = _tac_hook("_required_garrison", _orig_required_garrison)
    req = req_fn(st, directive)
    st["required"] = req
    locked = set(st.get("locked_launch") or ())
    border = st["border"]
    deficits = _collect_plug_deficits(st, border, req, max_gaps)
    rows, used = [], set()
    errbuf = _prepare_errbuf(g, dry_run, reset=True)
    pool = _build_plug_pool(g, st, req, locked, border, directive)
    for _prio, _neg, prov, need in deficits:
        chosen = _select_plug_picks(g, st, prov, min(need, 2), pool, locked, used)
        if not chosen:
            rows.append({"province": prov, "ok": False,
                         "error": "no reserve division available"})
            continue
        for src, row in chosen:
            rows.append(_dispatch_plug_move(
                g, st, prov, src, row, need, used, errbuf, dry_run
            ))
    still = [p for p in border if _effective_tile_count(st, p) < req.get(p, 1)]
    empty = [p for p in border if _effective_tile_count(st, p) == 0]
    return {"empty": empty, "still_empty": still,
            "required": req,
            "deficits": [{"province": p, "need": n} for _a, _b, p, n in deficits],
            "plugged_gaps": len({r["province"] for r in rows if r.get("ok")}),
            "gaps": rows, "dry_run": bool(dry_run)}


def _collect_org_cycle_donors(st, pv, locked, hubs, min_garrison, used) -> list:
    """从相邻未锁定省挑选高组织度（>=65%）填线师作为换防增援。"""
    own_or_held = _tac_hook("_own_or_held", _orig_own_or_held)
    is_front_src = _tac_hook("_is_front_src", _orig_is_front_src)
    donors = []
    for src in st["adj"].get(pv, ()):
        if src in locked or not own_or_held(st, src):
            continue
        # 二线预备枢纽不低于 2 师底线
        if src in hubs and st["staying"].get(src, 0) <= 2:
            continue
        keep = min_garrison if is_front_src(st, src) else 0
        spare = st["staying"][src] - keep
        if spare < 1:
            continue
        cand = [
            r for r in st["ours_by"].get(src, [])
            if not r["moving"] and r["org_pct"] >= 0.65
            and r.get("role") == "line_holder" and r["ptr"] not in used
        ]
        cand.sort(key=lambda r: -r["org_pct"])
        donors.extend((src, r) for r in cand[:max(0, min(2, spare))])
    return donors


def _dispatch_org_cycle_move(g, st, pv, src, row, reason, errbuf, dry_run: bool) -> dict:
    """执行单师组织度轮换指令并同步内存状态计数。"""
    if dry_run:
        row["moving"] = True
        st["staying"][src] = st["staying"].get(src, 0) - 1
        st["incoming"][pv] = st["incoming"].get(pv, 0) + 1
        return {"province": pv, "from": src, "division": hex(row["ptr"]),
                "ok": True, "dry_run": True, "reason": reason}
    run_move = _tac_hook("_run_move", _orig_run_move)
    flag_sets = _tac_hook("FLAG_SETS", _orig_FLAG_SETS)
    ok, _cmd, _planned, err, fb = run_move(
        g, row["ptr"], pv, flag_sets["move"], errbuf
    )
    if ok:
        row["moving"] = True
        st["staying"][src] = st["staying"].get(src, 0) - 1
        st["incoming"][pv] = st["incoming"].get(pv, 0) + 1
    return {"province": pv, "from": src, "division": hex(row["ptr"]),
            "ok": ok, "error": err, "fallback": fb, "reason": reason}


def _org_cycle(g, st, min_garrison=1, max_moves=6, dry_run=False, locked=None):
    """法则 2b：向正受敌攻打或平均组织度濒危（<22%）的边境省轮换满组织度填线师。"""
    locked_set = {int(x) for x in (locked or ())}
    hubs = {int(h) for h in (st.get("reserve_hubs") or ())}
    attacked = {r["path"][-1] for r in st["theirs"] if r.get("path")}
    rows, used = [], set()
    errbuf = _prepare_errbuf(g, dry_run, reset=True)
    for pv in st["border"]:
        if len(rows) >= max_moves:
            break
        here = [r for r in st["ours_by"].get(pv, []) if not r["moving"]]
        if not here:
            continue
        avg = sum(r["org_pct"] for r in here) / len(here)
        if pv not in attacked and avg >= 0.22:
            continue
        donors = _collect_org_cycle_donors(st, pv, locked_set, hubs, min_garrison, used)
        reason = "attacked" if pv in attacked else "low_org"
        for src, row in donors[:2]:
            if len(rows) >= max_moves:
                break
            used.add(row["ptr"])
            rows.append(_dispatch_org_cycle_move(
                g, st, pv, src, row, reason, errbuf, dry_run
            ))
    return {"ok": bool(rows), "province_count": len(st["border"]),
            "attacked": sorted(attacked), "moves": rows,
            "moved": sum(1 for r in rows if r.get("ok")), "dry_run": bool(dry_run)}
