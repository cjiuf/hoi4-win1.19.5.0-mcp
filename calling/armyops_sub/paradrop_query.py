# -*- coding: utf-8 -*-
"""伞降纯只读查询子模块：运输机航程、机场驻机明细与可达目标陆地省计算（0 注入）。"""
from __future__ import annotations

from . import constants as C
from session_state import make_facade_hook as _mk_facade_hook
aw_hook = _mk_facade_hook(("armyops_win", "calling.armyops_win"))
from .groups import _heap, divisions_of, paratrooper_divisions
from .orders_read import orders


def _transport_range_km(g, tag=None):
    """根据本国已研运输机科技估算运输机航程（km，纯只读 0 注入）。"""
    try:
        done = set(g.researched(tag) or ())
    except Exception:
        done = set()
    if any(k in done for k in ("advanced_transport_plane", "bba_advanced_transport_plane", "transport_plane3")):
        return 1600.0
    if any(k in done for k in ("improved_transport_plane", "bba_improved_transport_plane", "transport_plane2")):
        return 1300.0
    return 1000.0


def _transport_tier_name(range_km):
    """航程 -> 运输机等级可读名。"""
    r = float(range_km or 0)
    return "先进运输机" if r >= 1600.0 else ("改良运输机" if r >= 1300.0 else "基础运输机")


def _paradrop_order_targets(p, optr):
    """纯只读读取 type-3/type-4 订单的目标省数组 (order+0x70/+0x7C)。"""
    try:
        d0, n0 = p.u64(int(optr) + 0x70), p.i32(int(optr) + 0x7C)
        if _heap(d0) and 0 < n0 < 256:
            return [int(p.i32(d0 + 4 * k)) for k in range(n0)]
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('armyops_sub.paradrop_query._paradrop_order_targets', _diag_e)
    return []


def _collect_transport_wings(g, my_tag):
    """从 airops_win 收集本国全部运输机联队明细（含驻地与转场态）。"""
    out = []
    try:
        import airops_win as AW
        aw = AW.country_wings(g, my_tag) or {}
    except Exception:
        return out
    for w in (aw.get("wings") or []):
        if not (bool(w.get("can_paradrop")) or str(w.get("type") or "").startswith("transport")):
            continue
        tw = {
            "id": w.get("id"), "ptr": w.get("ptr"), "type": w.get("type"),
            "planes": int(w.get("planes") or 0), "mission": w.get("mission"), "mission_name": w.get("mission_name"),
        }
        for k in ("air_base_state", "air_base_province", "range_km"):
            if w.get(k) is not None:
                tw[k] = w.get(k)
        if "paradrop_ready" in w:
            tw["paradrop_ready"] = bool(w.get("paradrop_ready"))
        if w.get("transferring"):
            tw["transferring"] = True
            for k in ("transfer_target_handle", "transferring_to_state", "transferring_to_province"):
                if w.get(k) is not None:
                    tw[k] = w.get(k)
        out.append(tw)
    return out


def _resolve_airbase_prov(sid, engine_state_provs, air_prov_by_state, mapdata):
    eprovs = engine_state_provs.get(sid) or []
    if eprovs:
        return int(eprovs[0]), list(eprovs)
    ap = air_prov_by_state.get(sid)
    if ap:
        return int(ap), [int(ap)]
    try:
        st2p, _ = mapdata.load_state_provinces()
        cand = sorted(st2p.get(sid) or ())
        if cand:
            return int(cand[0]), [int(cand[0])]
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('armyops_sub.paradrop_query._resolve_airbase_prov', _diag_e)
    return None, []


def _make_source_row(sid, sname, aprov, all_provs, lvl, ab_meta):
    meta = ab_meta or {}
    avail = int(meta.get("available_paradrop_planes") or 0)
    tws = [
        {"id": x.get("id"), "planes": x.get("planes"), "paradrop_ready": x.get("paradrop_ready"),
         "range_km": x.get("range_km"), "mission_name": x.get("mission_name")}
        for x in (meta.get("wings") or ())
        if x.get("can_paradrop") or str(x.get("type") or "").startswith("transport")
    ]
    return {
        "state_id": sid, "state_name": sname, "province": int(aprov), "all_provinces": all_provs,
        "air_base_level": lvl, "transport_planes": int(meta.get("transport_planes") or 0),
        "available_paradrop_planes": avail, "max_transport_range_km": meta.get("max_transport_range_km"),
        "can_launch_paradrop": avail >= C.MIN_PARADROP_PLANES, "transport_wings": tws,
    }


def _collect_airbase_sources(g, my_tag, ab_by_state, engine_state_provs, air_prov_by_state, mapdata):
    sources, seen_states = [], set()
    try:
        states = g.states(my_tag) or []
    except Exception:
        states = []
    for st in states:
        sid = int(st.get("id") or 0)
        if sid <= 0:
            continue
        try:
            sd = g.state_detail(sid, my_tag) or {}
        except Exception:
            sd = {}
        lvl = int((sd.get("buildings") or {}).get("air_base") or 0)
        ab_meta = ab_by_state.get(sid)
        if lvl <= 0 and not (ab_meta and ab_meta.get("transport_planes", 0) > 0):
            continue
        aprov, all_provs = _resolve_airbase_prov(sid, engine_state_provs, air_prov_by_state, mapdata)
        if aprov:
            seen_states.add(sid)
            sources.append(_make_source_row(sid, sd.get("name") or st.get("name"), aprov, all_provs, lvl, ab_meta))
    for sid, ab_meta in ab_by_state.items():
        if sid in seen_states or int(ab_meta.get("transport_planes") or 0) <= 0:
            continue
        aprov, all_provs = _resolve_airbase_prov(sid, engine_state_provs, air_prov_by_state, mapdata)
        if not aprov:
            continue
        sname, lvl = None, 0
        try:
            sd = g.state_detail(sid) or {}
            sname, lvl = sd.get("name"), int((sd.get("buildings") or {}).get("air_base") or 0)
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('armyops_sub.paradrop_query._collect_airbase_sources', _diag_e)
        sources.append(_make_source_row(sid, sname, aprov, all_provs, lvl, ab_meta))
    sources.sort(key=lambda r: (
        -int(bool(r.get("can_launch_paradrop"))), -int(r.get("available_paradrop_planes") or 0),
        -int(r.get("transport_planes") or 0), -int(r.get("air_base_level") or 0), r["state_id"],
    ))
    return sources


def paradrop_sources(g, tag=None):
    """纯只读枚举本国可作为伞降起飞机场的省份列表（含引擎精确停驻运输机明细，0 注入）。"""
    import mapdata
    my_tag = g._c(tag).tag
    try:
        air_prov_by_state = mapdata.load_air_base_provinces() or {}
    except Exception:
        air_prov_by_state = {}
    ab_by_state, engine_state_provs, airbase_scan_ok = {}, {}, False
    try:
        import airops_win as AW
        ab_scan = AW.airbase_wings(g, my_tag) or {}
        airbase_scan_ok = bool(ab_scan.get("ok"))
        engine_state_provs = ab_scan.get("state_provinces") or {}
        ab_by_state = {int(ab["state_id"]): ab for ab in (ab_scan.get("airbases") or ())}
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('armyops_sub.paradrop_query.paradrop_sources', _diag_e)
    transport_wings = _collect_transport_wings(g, my_tag)
    total_transports = sum(w["planes"] for w in transport_wings)
    total_avail = sum(w["planes"] for w in transport_wings if w.get("paradrop_ready", True))
    sources = _collect_airbase_sources(g, my_tag, ab_by_state, engine_state_provs, air_prov_by_state, mapdata)
    ready_sources = [s for s in sources if s.get("can_launch_paradrop")]
    real_ranges = [float(w["range_km"]) for w in transport_wings if w.get("range_km") and float(w["range_km"]) > 0]
    eff_range_km = max(real_ranges) if real_ranges else _transport_range_km(g, my_tag)
    note = (
        "已从引擎 CStrategicAirManager 直读各机场停驻运输机（0 注入）：当前可直接伞降的起飞机场（ready_sources，停驻空闲运输机 >= %d 架）共 %d 个。"
        "引擎要求起飞机场停驻的空闲运输机总数 >= %d 架（按机场总数计，非每师 50 架）；70%% 制空权在执行起飞阶段校验，而非建单阶段。"
        % (C.MIN_PARADROP_PLANES, len(ready_sources), C.MIN_PARADROP_PLANES)
        if airbase_scan_ok else
        "当前未能直读 CStrategicAirManager 联队驻地，sources 仅列出有跑道的空军基地省；引擎要求起飞机场停驻的空闲运输机总数 >= %d 架（按机场总数计，非每师 50 架）。"
        % C.MIN_PARADROP_PLANES
    )
    return {
        "ok": True, "tag": my_tag, "airbase_scan_ok": airbase_scan_ok, "range_km": eff_range_km,
        "min_planes_required": C.MIN_PARADROP_PLANES, "transport_wings": transport_wings,
        "total_transport_planes": total_transports, "available_paradrop_planes": total_avail,
        "has_enough_transports": (len(ready_sources) > 0) if airbase_scan_ok else (total_transports >= C.MIN_PARADROP_PLANES),
        "ready_sources": ready_sources, "note": note, "sources": sources,
    }


def _pick_source_province(g, orders_group, source_province, src_info, want_tag, ctrl_map, cdata, mapdata):
    src_prov = int(source_province) if source_province is not None else 0
    if src_prov <= 0 and orders_group:
        og = int(orders_group, 16) if isinstance(orders_group, str) else int(orders_group)
        try:
            for o in (aw_hook("orders", orders)(g, og) or []):
                if o.get("type") == C.ORDER_TYPE_PARADROP:
                    optr = int(o["ptr"], 16) if isinstance(o["ptr"], str) else int(o["ptr"])
                    sp = int(g.p.i32(optr + 0xB8))
                    if sp > 0:
                        return sp
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('armyops_sub.paradrop_query._pick_source_province', _diag_e)
    cand_pool = src_info.get("ready_sources") or src_info.get("sources") or []
    if src_prov > 0 or not cand_pool:
        return src_prov
    anchors = []
    if orders_group:
        try:
            import unitorders
            og = int(orders_group, 16) if isinstance(orders_group, str) else int(orders_group)
            anchors = [int(pv) for dp in (aw_hook("divisions_of", divisions_of)(g, og) or [])[:12] for pv in (unitorders.province_of(g, dp),) if pv]
        except Exception:
            anchors = []
    if not anchors and want_tag and ctrl_map:
        anchors = [int(pid) for pid, t in ctrl_map.items() if str(t or "").upper() == want_tag][:16]
    if not anchors:
        return int(cand_pool[0]["province"])
    def _key(s):
        ds = [d for dp in anchors for d in (mapdata.province_distance_km(s["province"], dp, cdata),) if d is not None]
        return (min(ds) if ds else 999999.0, -int(s.get("available_paradrop_planes") or 0), -int(s.get("air_base_level") or 0))
    return int(min(cand_pool, key=_key)["province"])


def paradrop_targets(g, orders_group=None, source_province=None, limit=2000, target_tag=None, tag=None, max_range_km=None):
    """纯只读 0 注入计算伞降可达目标陆地省列表。"""
    import mapdata
    my_tag = g._c(tag).tag
    src_info = aw_hook("paradrop_sources", paradrop_sources)(g, my_tag)
    cdata = mapdata.province_centroids()
    try:
        ctrl_map = mapdata.province_controller_map(g) or {}
    except Exception:
        ctrl_map = {}
    want_tag = str(target_tag).upper() if target_tag else None
    src_prov = _pick_source_province(g, orders_group, source_province, src_info, want_tag, ctrl_map, cdata, mapdata)
    try:
        para_info = aw_hook("paratrooper_divisions", paratrooper_divisions)(g, orders_group=orders_group, tag=my_tag)
    except Exception:
        para_info = {}
    if src_prov <= 0:
        return {
            "ok": False, "error": "未找到己方可用空军基地起飞省（请先建造 air_base 或显式传入 source_province）",
            "source_province": None, "count": 0, "provinces": [], "targets": [],
            "ready_sources": src_info.get("ready_sources") or [], "transport_wings": src_info["transport_wings"],
            "total_transport_planes": src_info["total_transport_planes"],
            "paratrooper_count": para_info.get("paratrooper_count", 0), "paratrooper_divisions": para_info.get("paratroopers") or [],
        }

    matched_src = next(
        (s for s in (src_info.get("sources") or ()) if int(s["province"]) == src_prov or src_prov in (s.get("all_provinces") or ())),
        None,
    )
    src_t_planes = int((matched_src or {}).get("transport_planes") or 0)
    src_avail_planes = int((matched_src or {}).get("available_paradrop_planes") or 0)
    src_rng = (matched_src or {}).get("max_transport_range_km")
    range_km = float(max_range_km) if max_range_km is not None else (float(src_rng) if src_rng and float(src_rng) > 0 else float(src_info["range_km"]))
    _, ptype = mapdata.load_definitions()
    _, p2st = mapdata.load_state_provinces()
    hits = []
    for pid_k in (cdata or {}).get("centroids") or {}:
        pid = int(pid_k)
        if pid <= 0 or pid == src_prov or ptype.get(pid) != "land":
            continue
        owner_t = ctrl_map.get(pid)
        if want_tag and str(owner_t or "").upper() != want_tag:
            continue
        dkm = mapdata.province_distance_km(src_prov, pid, cdata)
        if dkm is not None and dkm <= range_km + 1e-6:
            hits.append({"province": pid, "distance_km": dkm, "controller": owner_t, "state": p2st.get(pid)})
    hits.sort(key=lambda r: (r["distance_km"], r["province"]))
    shown = hits[:max(1, int(limit or 2000))]
    return {
        "ok": True, "tag": my_tag, "source_province": src_prov, "source_state": (matched_src or {}).get("state_id"),
        "source_has_transports": (src_avail_planes >= C.MIN_PARADROP_PLANES if src_info.get("airbase_scan_ok") else bool(src_info.get("has_enough_transports"))),
        "source_transport_planes": src_t_planes, "source_available_paradrop_planes": src_avail_planes,
        "range_km": range_km, "transport_tier": _transport_tier_name(range_km), "target_tag_filter": want_tag,
        "min_planes_required": C.MIN_PARADROP_PLANES, "ready_sources": src_info.get("ready_sources") or [],
        "transport_wings": src_info["transport_wings"], "total_transport_planes": src_info["total_transport_planes"],
        "has_enough_transports": src_info["has_enough_transports"],
        "paratrooper_count": para_info.get("paratrooper_count", 0), "paratrooper_divisions": para_info.get("paratroopers") or [],
        "note": (
            "起飞省 %d 当前停驻空闲运输机 %d 架（总计 %d 架，%s，航程 %.0f km）。"
            "引擎要求起飞机场停驻的空闲运输机总数 >= %d 架（按机场总数计，不按师数倍乘；70%% 制空权在执行起飞阶段检查，而非建单阶段）。"
            % (src_prov, src_avail_planes, src_t_planes, _transport_tier_name(range_km), float(range_km), C.MIN_PARADROP_PLANES)
        ),
        "count": len(shown), "total_in_range": len(hits), "provinces": [r["province"] for r in shown], "targets": shown,
    }
