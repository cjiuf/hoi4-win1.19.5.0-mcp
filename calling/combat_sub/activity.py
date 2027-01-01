# -*- coding: utf-8 -*-
"""师级实时战斗活动采样模块：全师阵亡/血量/组织度快照扫描、跨帧差分 activity 与低组织度筛选。"""
from __future__ import annotations

from combat_sub import constants as C
from session_state import make_facade_hook as _mk_facade_hook
cb_hook = _mk_facade_hook(("combat", "calling.combat"))
from combat_sub.war_status import enemy_tags


def _read_division_snapshot(p, d, tag, item_name):
    """从单个 CArmy* 读取 (killed, str, org) 核心三元组及可读师详情字典。"""
    try:
        killed = p.i32(d + C.A_KILLED)
        org = C._fx(p, d + C.A_ORG)
        st = C._fx(p, d + C.A_STR)
        tmpl = p.u64(d + C.A_TMPL)
    except Exception:
        return None, None, None
    name = None
    try:
        name = item_name(p, tmpl + 0x20) if tmpl else None
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('combat_sub.activity._read_division_snapshot', _diag_e)
    prov = None
    try:
        pr = p.u64(d + C.ATTACK_PROV)
        prov = p.i32(pr + C.PROV_ID) if pr else None
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('combat_sub.activity._read_division_snapshot', _diag_e)
    info = {
        "tag": tag,
        "division": hex(d),
        "province": prov,
        "template": name,
        "killed": killed,
        "str": round(st, 3),
        "org": round(org, 1),
        "out_of_supply_days": p.i32(d + C.A_OOS),
    }
    return (killed, st, org), info, name


def _scan(g, tags=None):
    """一次遍历目标各国全部师的伤亡、血量与组织度快照。

    返回 `(cur, info, maxorg, resolved_tags)`，其中 `cur[division_ptr] = (killed, str, org)`。
    """
    from domains._shared import CO_ARMIES, _arr, item_name

    p = g.p
    if tags is None:
        etags = cb_hook("enemy_tags", enemy_tags)(g)
        tags = [g.player_tag()] + [t for t in etags if t != g.player_tag()]
    cur, info, maxorg = {}, {}, {}
    for t in tags:
        try:
            c = g.country(t)
        except Exception:
            continue
        try:
            divs = _arr(p, c.ptr, CO_ARMIES)
        except Exception:
            continue
        for d in divs:
            sample, row, name = _read_division_snapshot(p, d, t, item_name)
            if sample is None:
                continue
            cur[d] = sample
            info[d] = row
            if name:
                maxorg[name] = max(maxorg.get(name, 0.0), sample[2])
    return cur, info, maxorg, tags


def activity(g, tags=None, limit=40):
    """跨帧对比各师阵亡数、血量与组织度变化，返回实际发生交火的师列表（纯只读）。"""
    p = g.p
    hist = cb_hook("_HIST", C._HIST)
    last_prev = cb_hook("_LAST_PREV", C._LAST_PREV)
    prev = hist.get(p.pid) or {}
    cur, info, _maxorg, tags = cb_hook("_scan", _scan)(g, tags)
    rows, new_seen = [], 0
    for d, (killed, st, org) in cur.items():
        old = prev.get(d)
        if old is None:
            new_seen += 1
            continue
        dk = killed - old[0]
        ds = st - old[1]
        do = org - old[2]
        if not dk and ds > -0.05 and do > -0.05:
            continue
        r = dict(info[d])
        r.update({
            "killed_delta": dk,
            "str_delta": round(ds, 3),
            "org_delta": round(do, 1),
        })
        rows.append(r)
    last_prev[p.pid] = prev
    hist[p.pid] = cur
    rows.sort(key=lambda r: (-r["killed_delta"], r["org_delta"]))
    engaged = sum(1 for r in rows if r["org_delta"] < -0.05 or r["str_delta"] < -0.05)
    return {
        "count": len(rows),
        "first_sample": not prev,
        "baseline_only": new_seen,
        "engaged": engaged,
        "divisions": rows[:limit],
    }


def _collect_delta_combats(cur, info, prev):
    """基于上一帧基线提取组织度/血量下降或阵亡增加的受击师列表。"""
    out = []
    for d, (killed, st, org) in cur.items():
        old = prev.get(d)
        if old is None:
            continue
        dk, ds, do = killed - old[0], st - old[1], org - old[2]
        if dk <= 0 and ds > -0.05 and do > -0.05:
            continue
        r = dict(info[d])
        r["str_damage"] = round(-ds if ds < 0 else 0.0, 3)
        r["org_damage"] = round(-do if do < 0 else 0.0, 1)
        r["killed_delta"] = dk
        out.append(r)
    return out


def _collect_low_org_combats(cur, info, maxorg):
    """尚无前序基线时，以同编制最高组织度的 97% 为标尺提取低组织度师列表。"""
    out = []
    for d, (_killed, _st, org) in cur.items():
        r = dict(info[d])
        mx = maxorg.get(r.get("template") or "", 0.0)
        if not mx or org >= mx * 0.97:
            continue
        r["str_damage"] = 0.0
        r["org_damage"] = round(mx - org, 1)
        r["killed_delta"] = None
        r["org_pct_of_max"] = round(org / mx, 2)
        out.append(r)
    return out


def active_division_combats(g, tags=None, limit=80):
    """列出正在承受火力打击或组织度显著偏低的师（不推进历史基线，避免与 activity 互相吞掉差分）。"""
    p = g.p
    last_prev = cb_hook("_LAST_PREV", C._LAST_PREV)
    hist = cb_hook("_HIST", C._HIST)
    prepared = last_prev.pop(p.pid, None)
    prev = prepared if prepared is not None else (hist.get(p.pid) or {})
    cur, info, maxorg, tags = cb_hook("_scan", _scan)(g, tags)
    if prev:
        out = _collect_delta_combats(cur, info, prev)
        basis = "delta"
    else:
        out = _collect_low_org_combats(cur, info, maxorg)
        basis = "org_vs_template_max"
    out.sort(key=lambda r: -(r["org_damage"] * 10 + abs(r.get("killed_delta") or 0)))
    return {
        "count": len(out),
        "tags": tags,
        "basis": basis,
        "divisions": out[:limit],
    }
