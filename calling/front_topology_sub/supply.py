# -*- coding: utf-8 -*-
"""我方补给负载快速直读与按州归并的补给瓶颈诊断模块。"""
from __future__ import annotations

from collections import Counter
import struct

from session_state import make_facade_hook as _mk_facade_hook
ft_hook = _mk_facade_hook(("front_topology", "calling.front_topology"))
from front_topology_sub.static_data import _state_name


def _read_div_supply_pct(p, div_ptr, raw_buf, off_supply_ratio):
    """优先从批量读缓冲解析单师补给率，缺省时单次读取回退。"""
    if raw_buf and len(raw_buf) >= 8:
        return struct.unpack("<q", raw_buf[:8])[0] / 1e5
    try:
        return p.i64(int(div_ptr) + off_supply_ratio) / 1e5
    except Exception:
        return None


def _aggregate_supply_by_prov(p, valid, sup_raws, doc_mod):
    """将各师的补给率与断补天数聚合为按省索引的负载字典。"""
    by = {}
    for idx, (d, prov, oos_v) in enumerate(valid):
        oos_clean = max(0, oos_v) if (0 <= oos_v <= 3650) else 0
        raw_buf = sup_raws[idx] if (sup_raws is not None and idx < len(sup_raws)) else None
        raw_pct = _read_div_supply_pct(p, d, raw_buf, doc_mod.A_SUPPLY_RATIO)
        norm, _pct = doc_mod._clamp_supply_ratio(raw_pct)
        rec = by.setdefault(prov, {"prov": prov, "n": 0, "pcts": [], "oos": [], "oos_divs": 0})
        rec["n"] += 1
        rec["pcts"].append(norm)
        rec["oos"].append(oos_clean)
        if oos_clean > 0 or norm < 0.50:
            rec["oos_divs"] += 1

    for rec in by.values():
        pcts = rec.pop("pcts")
        oos_list = rec.pop("oos")
        rec["pct"] = round(sum(pcts) / len(pcts), 3) if pcts else None
        rec["pct_min"] = round(min(pcts), 3) if pcts else None
        rec["oos_days"] = round(sum(oos_list) / len(oos_list), 1) if oos_list else 0.0
        rec["max_oos_days"] = max(oos_list) if oos_list else 0
    return by


def _fast_our_supply_load(g, tag, my_div_ptrs=None):
    """快速纯只读收集我方每省师数、断补天数与补给率。

    优先走 `fastmem.read_divisions_batch` + `fastmem.read_batch(A_SUPPLY_RATIO)`（毫秒级）；
    离线测试桩或缺少真实 `g.p` 时无缝回落 `staff_supply.load(g, tag)`。
    """
    import staff_supply as _ss

    # 若测试对 staff_supply.load 做了 monkeypatch，或没有真实内存对象，直接调用 staff_supply.load
    if getattr(_ss.load, "__module__", "") != "staff_supply":
        return _ss.load(g, tag)

    p = getattr(g, "p", None)
    if p is None or not hasattr(p, "u64"):
        return _ss.load(g, tag)

    try:
        import doctrine as _doc
        import fastmem as _fm
        from domains._shared import CO_ARMIES, _arr

        if my_div_ptrs is None:
            c = g._c(tag) if hasattr(g, "_c") else g.player()
            my_div_ptrs = list(_arr(p, c.ptr, CO_ARMIES) or ())
        if not my_div_ptrs:
            return {}

        rows = _fm.read_divisions_batch(
            p,
            my_div_ptrs,
            off_prov_ptr=_doc.CARMY_PROVINCE,
            off_prov_id=_doc.PROV_ID,
            off_oos=_doc.A_OOS,
        )
        if rows is None or not any(r is not None for r in rows):
            return _ss.load(g, tag)

        valid = [(r["ptr"], r["prov"], int(r.get("oos") or 0)) for r in rows if r and r.get("prov") is not None]
        if not valid:
            return {}

        sup_raws = _fm.read_batch(p, [(int(d) + _doc.A_SUPPLY_RATIO, 8) for d, _, _ in valid])
        return _aggregate_supply_by_prov(p, valid, sup_raws, _doc)
    except Exception:
        try:
            return _ss.load(g, tag)
        except Exception:
            return {}


def _load_supply_context(g, me_tag, ctrl_map, load_by_prov, hubs_set, rails_map, hdist_map, reachable_provs):
    """解析补给瓶颈诊断所需的负载、枢纽、铁路等级、枢纽距离与本土可达省集。"""
    import staff_supply as _ss

    if load_by_prov is None:
        load_by_prov = ft_hook("_fast_our_supply_load", _fast_our_supply_load)(g, me_tag)
    if not load_by_prov:
        return None, None, None, None, None

    hubs_ = hubs_set if hubs_set is not None else _ss.hubs()
    rails = rails_map if rails_map is not None else _ss.rail_levels()
    if hdist_map is not None:
        hdist = hdist_map
    else:
        try:
            hdist = _ss.hub_distance()
        except Exception:
            hdist = {}
    if reachable_provs is None:
        try:
            reachable_provs = _ss.land_reachable(g, me_tag, ctrl=ctrl_map)
        except Exception:
            reachable_provs = None
    return load_by_prov, hubs_, rails, hdist, reachable_provs


def _aggregate_supply_states(load_by_prov, p2st, hubs_, rails, hdist, reachable_provs):
    """将每省补给负载按州聚合为州级统计表。"""
    by_state = {}
    for prov, row in load_by_prov.items():
        n = int(row.get("n") or 0)
        sid = p2st.get(prov)
        if n <= 0 or sid is None:
            continue
        raw_max_oos = row.get("max_oos_days")
        max_oos = int(raw_max_oos) if raw_max_oos is not None else int(round(float(row.get("oos_days") or 0.0)))
        pct = row.get("pct")
        pct_min = row.get("pct_min") if row.get("pct_min") is not None else pct
        if "oos_divs" in row:
            oos_n = int(row["oos_divs"])
        else:
            is_bad = (max_oos > 0) or (pct_min is not None and float(pct_min) < 0.50)
            oos_n = n if is_bad else 0

        st = by_state.setdefault(sid, {
            "state_id": sid,
            "provs": [],
            "total_divs": 0,
            "oos_divs": 0,
            "max_oos_days": 0,
            "min_pct": 9.0,
            "any_reachable": False,
            "min_hub_dist": 99,
            "rail_levels": [],
            "has_hub": False,
        })
        st["provs"].append(prov)
        st["total_divs"] += n
        st["oos_divs"] += oos_n
        st["max_oos_days"] = max(st["max_oos_days"], max_oos)
        if pct_min is not None and float(pct_min) < st["min_pct"]:
            st["min_pct"] = float(pct_min)
        if reachable_provs is None or prov in reachable_provs:
            st["any_reachable"] = True
        st["min_hub_dist"] = min(st["min_hub_dist"], int(hdist.get(prov, 99)))
        if prov in hubs_:
            st["has_hub"] = True
        st["rail_levels"].append(int(rails.get(prov, 0)))
    return by_state


def _find_safe_retreat_state(me_u, ctrl_map, p2st, reachable_provs, by_state, state_name_fn):
    """寻找未断补且在本土连通的可用安全撤师后方州，返回 `(safe_sid, safe_name)`。"""
    our_states_all = Counter()
    for q, t in (ctrl_map or {}).items():
        if t == me_u and (reachable_provs is None or q in reachable_provs):
            sid = p2st.get(q)
            if sid is not None:
                our_states_all[sid] += 1

    healthy_states = []
    for sid in our_states_all:
        st_rec = by_state.get(sid)
        if st_rec is None:
            healthy_states.append((0, sid))
        elif st_rec["oos_divs"] == 0 and st_rec["total_divs"] <= 12:
            healthy_states.append((st_rec["total_divs"], sid))
    healthy_states.sort()
    safe_sid = healthy_states[0][1] if healthy_states else None
    safe_name = state_name_fn(safe_sid) if safe_sid is not None else None
    return safe_sid, safe_name


def _diagnose_state_cause(sid, st, reachable_provs, safe_sid, safe_name, rail_max, state_name_fn):
    """按 HOI4 NSupply 因果链优先级判定州级断补原因并给出可执行建议。"""
    has_alt_safe = bool(safe_sid and safe_sid != sid)
    if reachable_provs is not None and not st["any_reachable"]:
        return (
            "hub_cut",
            "州%d(%s) 与本土补给网断开，需打通陆路走廊或确保制海权与运输船护航"
            % (sid, state_name_fn(sid)),
        )
    if (not st["has_hub"]) and st["min_hub_dist"] >= 4:
        if has_alt_safe:
            msg = (
                "距补给枢纽 %d 格：减少该州驻军至州%d(%s)，或 add_construction(state=%d, building='supply_node')"
                % (st["min_hub_dist"], safe_sid, safe_name, sid)
            )
        else:
            msg = "距补给枢纽 %d 格：建议 add_construction(state=%d, building='supply_node') 或抽走多余师" % (
                st["min_hub_dist"], sid
            )
        return "no_nearby_hub", msg
    if rail_max <= 1:
        if has_alt_safe:
            msg = (
                "该州铁路最高仅 Lv%d（工具链暂不支持自动建铁路）：建议优先改走相邻 Lv2+ 铁路走廊、"
                "使用 add_construction(state=%d, building='supply_node')，或将多余师暂撤至安全州%d(%s)"
                % (rail_max, sid, safe_sid, safe_name)
            )
        else:
            msg = (
                "该州铁路最高仅 Lv%d（工具链暂不支持自动建铁路）：建议改走相邻 Lv2+ 铁路走廊、"
                "建 supply_node 或抽调多余驻军" % rail_max
            )
        return "low_rail_level", msg
    if has_alt_safe:
        msg = "州内堆师过多(%d 师)：建议将多余师撤往安全州%d(%s) 作预备队" % (
            st["total_divs"], safe_sid, safe_name
        )
    else:
        msg = "州内堆师过多(%d 师)：建议抽调多余师回后方预备队" % st["total_divs"]
    return "overstacked", msg


def diagnose_supply_bottlenecks(
    g,
    me_tag,
    ctrl_map,
    p2st,
    adj,
    *,
    load_by_prov=None,
    hubs_set=None,
    rails_map=None,
    hdist_map=None,
    reachable_provs=None,
    limit=5,
):
    """按州归并断补危机（Top 5），给出精确归因与具体可执行修复建议。"""
    del adj  # 保留既有签名兼容外部调用
    state_name_fn = ft_hook("_state_name", _state_name)

    load_by_prov, hubs_, rails, hdist, reachable_provs = _load_supply_context(
        g, me_tag, ctrl_map, load_by_prov, hubs_set, rails_map, hdist_map, reachable_provs
    )
    if not load_by_prov:
        return []

    by_state = _aggregate_supply_states(load_by_prov, p2st, hubs_, rails, hdist, reachable_provs)
    safe_sid, safe_name = _find_safe_retreat_state(
        str(me_tag).upper(), ctrl_map, p2st, reachable_provs, by_state, state_name_fn
    )

    bottlenecks = []
    for sid, st in by_state.items():
        # 仅保留真正存在断补/低补给风险的州
        if st["oos_divs"] <= 0 and st["max_oos_days"] <= 0 and st["min_pct"] >= 0.50:
            continue
        rail_vals = st["rail_levels"]
        rail_nz = [v for v in rail_vals if v > 0]
        rail_min = min(rail_nz) if rail_nz else 0
        rail_max = max(rail_vals) if rail_vals else 0
        cause, suggested = _diagnose_state_cause(
            sid, st, reachable_provs, safe_sid, safe_name, rail_max, state_name_fn
        )
        bottlenecks.append({
            "state_id": sid,
            "state_name": state_name_fn(sid),
            "oos_divs": st["oos_divs"],
            "total_divs": st["total_divs"],
            "max_oos_days": st["max_oos_days"],
            "min_supply_pct": round(st["min_pct"], 2) if st["min_pct"] <= 2.0 else None,
            "cause": cause,
            "rail_min_level": rail_min,
            "rail_max_level": rail_max,
            "min_hub_dist": st["min_hub_dist"] if st["min_hub_dist"] < 99 else None,
            "suggested_action": suggested,
        })

    bottlenecks.sort(
        key=lambda r: (
            -int(r["oos_divs"]),
            -int(r["max_oos_days"]),
            float(r["min_supply_pct"]) if r.get("min_supply_pct") is not None else 1.0,
            r["state_id"],
        )
    )
    return bottlenecks[:max(1, int(limit or 5))]
