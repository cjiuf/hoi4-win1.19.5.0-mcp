# -*- coding: utf-8 -*-
"""后方积压师前推与二线预备枢纽填满（法则 2c）。"""
from __future__ import annotations

from ._tac_common import _div_strength_score, _prepare_errbuf, _tac_hook
from .front_state import _own_or_held as _orig_own_or_held
from ._path_graph import (
    FLAG_SETS as _orig_FLAG_SETS,
    _border_distances as _orig_border_distances,
    _land_path as _orig_land_path,
    _nearest_border_path as _orig_nearest_border_path,
)
from ._path_move import _run_move as _orig_run_move


def _is_movable_rear_div(row: dict) -> bool:
    """判定后方师是否允许前推：排除移动中、type=3 地区驻防订单及受保护角色。"""
    if row["moving"] or row.get("on_garrison_order"):
        return False
    if row.get("order_type") == 3:
        return False
    return row.get("army_role", "line_holder") not in ("spearhead", "manual")


def _is_rear_donor_prov(st, prov, border, protected, hubs, hub_req, own_or_held) -> bool:
    """判定某省是否属于允许向外抽调深后方闲置师的陆地省份。"""
    if prov in border or prov in protected:
        return False
    if st["ptype"].get(prov) != "land":
        return False
    if not own_or_held(st, prov) or st["enemy_neighbors"].get(prov):
        return False
    if prov in hubs:
        held = st["staying"].get(prov, 0) + st["incoming"].get(prov, 0)
        if held <= hub_req.get(prov, 2):
            return False
    return True


def _collect_rear_candidates(st, border) -> list:
    """收集深后方可前推师列表，按所在省堆叠规模降序、低组织度优先排序以疏散黑洞。"""
    hubs = {int(h) for h in (st.get("reserve_hubs") or ())}
    hub_req = {int(k): int(v) for k, v in (st.get("reserve_req") or {}).items()}
    protected = set(st.get("second_line") or ()) | set(st.get("other_front") or ())
    own_or_held = _tac_hook("_own_or_held", _orig_own_or_held)
    rear = []
    for prov, rows in st["ours_by"].items():
        if not _is_rear_donor_prov(st, prov, border, protected, hubs, hub_req, own_or_held):
            continue
        idle = [r for r in rows if _is_movable_rear_div(r)]
        if not idle:
            continue
        # 2026-11-08 修复：后方堆叠省（如柏林新兵堆）会因超补给锁死低组织度，
        # 因此不做组织度门槛过滤且一次性提取整省所有闲置师以疏散堆叠。
        idle.sort(key=_div_strength_score)
        stack = st["staying"].get(prov, 0)
        rear.extend((prov, r, stack) for r in idle)
    rear.sort(key=lambda x: (-x[2], x[1]["org_pct"]))
    return rear


def _dispatch_rear_move(g, st, prov, row, dst, errbuf, dry_run: bool) -> dict:
    """执行单师深后方前推指令并同步内存状态计数。"""
    if dry_run:
        row["moving"] = True
        return {"division": hex(row["ptr"]), "from": prov, "to": dst,
                "ok": True, "dry_run": True}
    run_move = _tac_hook("_run_move", _orig_run_move)
    flag_sets = _tac_hook("FLAG_SETS", _orig_FLAG_SETS)
    ok, _cmd, _planned, err, _fb = run_move(
        g, row["ptr"], dst, flag_sets["move"], errbuf
    )
    if ok:
        row["moving"] = True
        st["staying"][prov] = st["staying"].get(prov, 0) - 1
        st["incoming"][dst] = st["incoming"].get(dst, 0) + 1
    return {"division": hex(row["ptr"]), "from": prov, "to": dst,
            "ok": ok, "error": err, "dry_run": bool(dry_run)}


def _forward_rear_divisions(g, st, directive, max_moves=4, dry_run=False):
    """将深后方（距前线 >=2 格）闲置师轮询前推至边境省，避免首都训练池积压成黑洞。"""
    border = set(st["border"])
    if not border:
        return {"ok": True, "moved": 0, "note": "no front"}
    rear = _collect_rear_candidates(st, border)
    if not rear:
        return {"ok": True, "moved": 0, "note": "no idle rear division"}
    eff_max = 16 if rear[0][2] > 8 else max_moves
    errbuf = _prepare_errbuf(g, dry_run, reset=False)
    land_path = _tac_hook("_land_path", _orig_land_path)
    nearest_border = _tac_hook("_nearest_border_path", _orig_nearest_border_path)
    rows = []
    border_list = sorted(border)
    for i, (prov, row, _stack) in enumerate(rear[:eff_max]):
        # 轮询分配边境目标，避免整叠新兵同时涌入同一边境省
        target = border_list[i % len(border_list)] if border_list else None
        path = land_path(g, prov, target, st["owners"], st["own_tags"]) if target else None
        if not path:
            path = nearest_border(g, prov, border, st["owners"], st["own_tags"])
        if not path:
            continue
        rows.append(_dispatch_rear_move(g, st, prov, row, path[-1], errbuf, dry_run))
    return {"ok": True, "moved": sum(1 for x in rows if x["ok"]),
            "tried": len(rows), "moves": rows, "dry_run": bool(dry_run)}


def _collect_rear_hub_candidates(g, st, border, quota, deficits, used) -> list:
    """优先从深后方非边境、非枢纽省份按多目标 BFS 距离收集二线枢纽候选师。"""
    own_or_held = _tac_hook("_own_or_held", _orig_own_or_held)
    border_distances = _tac_hook("_border_distances", _orig_border_distances)
    deficit_list = list(deficits)
    cand = []
    for src, divs in st["ours_by"].items():
        if src in border or src in quota or st["ptype"].get(src) != "land":
            continue
        if not own_or_held(st, src):
            continue
        idle = [r for r in divs
                if not r["moving"] and r["ptr"] not in used and r["org_pct"] >= 0.55]
        if not idle:
            continue
        # 每个来源省仅做一次多目标 BFS
        dm = border_distances(g, src, deficit_list, st["owners"], st["own_tags"])
        for hub in deficits:
            if hub in dm:
                cand.extend((dm[hub], src, r, hub) for r in idle)
    cand.sort(key=lambda x: (x[0], -x[2]["org_pct"]))
    return cand


def _pick_border_spare_for_hub(g, st, src, divs, hub, used, land_path):
    """检查边境富裕省能否向预备枢纽匀出 1 个高于 2 师底线的富余师。"""
    req_map = st.get("required") or {}
    spare = st["staying"].get(src, 0) - max(2, int(req_map.get(src, 2)))
    if spare < 1:
        return None
    for row in divs:
        if row["moving"] or row["ptr"] in used or row["org_pct"] < 0.6:
            continue
        if land_path(g, src, hub, st["owners"], st["own_tags"]) is None:
            continue
        return row
    return None


def _collect_border_hub_fallback(g, st, border, deficits, used) -> list:
    """后方无可用师时的兜底方案：从高于配额底线的边境省各借 1 师填补枢纽。"""
    land_path = _tac_hook("_land_path", _orig_land_path)
    cand = []
    for hub in list(deficits):
        for src, divs in st["ours_by"].items():
            if src not in border:
                continue
            picked = _pick_border_spare_for_hub(g, st, src, divs, hub, used, land_path)
            if picked is not None:
                cand.append((1, src, picked, hub))
    return cand


def _dispatch_hub_move(g, st, src, row, hub, deficits, errbuf, dry_run: bool) -> dict:
    """下发单师前往二线枢纽指令并立即置位 moving 防同拍二次征用。"""
    if dry_run:
        row["moving"] = True
        st["staying"][src] = st["staying"].get(src, 0) - 1
        st["incoming"][hub] = st["incoming"].get(hub, 0) + 1
        deficits[hub] -= 1
        return {"hub": hub, "from": src, "division": hex(row["ptr"]),
                "ok": True, "dry_run": True}
    run_move = _tac_hook("_run_move", _orig_run_move)
    flag_sets = _tac_hook("FLAG_SETS", _orig_FLAG_SETS)
    ok, _cmd, _planned, err, _fb = run_move(
        g, row["ptr"], hub, flag_sets["move"], errbuf
    )
    if ok:
        row["moving"] = True
        st["staying"][src] = st["staying"].get(src, 0) - 1
        st["incoming"][hub] = st["incoming"].get(hub, 0) + 1
        deficits[hub] -= 1
    return {"hub": hub, "from": src, "division": hex(row["ptr"]),
            "ok": ok, "error": err}


def _fill_reserve_hubs(g, st, dry_run=False):
    """法则 2c：为每个二线预备枢纽维持配额守军（优先抽深后方，其次才从富裕边境借调）。"""
    hubs = [int(h) for h in (st.get("reserve_hubs") or ())]
    quota = {int(k): int(v) for k, v in (st.get("reserve_req") or {}).items()}
    if not hubs:
        return {"ok": True, "moved": 0, "note": "no reserve hub"}
    deficits = {}
    for hub in hubs:
        need = quota.get(hub, 2) - (st["staying"].get(hub, 0) + st["incoming"].get(hub, 0))
        if need > 0:
            deficits[hub] = need
    if not deficits:
        return {"ok": True, "moved": 0, "hubs": hubs, "attempts": [],
                "dry_run": bool(dry_run)}
    border = set(st["border"])
    rows, used = [], set()
    errbuf = _prepare_errbuf(g, dry_run, reset=True)
    cand = _collect_rear_hub_candidates(g, st, border, quota, deficits, used)
    if not cand:
        cand = _collect_border_hub_fallback(g, st, border, deficits, used)
    for _dist, src, row, hub in cand:
        if deficits.get(hub, 0) <= 0 or row["ptr"] in used:
            continue
        used.add(row["ptr"])
        rows.append(_dispatch_hub_move(g, st, src, row, hub, deficits, errbuf, dry_run))
    return {"ok": True, "moved": sum(1 for r in rows if r.get("ok")),
            "hubs": hubs, "unfilled": {k: v for k, v in deficits.items() if v > 0},
            "attempts": rows, "dry_run": bool(dry_run)}
