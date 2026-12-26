# -*- coding: utf-8 -*-
"""补给超载诊断、疏散路线规划、前线补给预算与系数校准纯函数模块（拆自 staff_supply.py）。"""
from __future__ import annotations

import json


def build_province_rows(by: dict, caps: dict, c: dict) -> list:
    """结合模型容量与实测补给率构造逐省诊断行并按超载度降序排列。"""
    healthy = c["healthy_pct"]
    provinces = []
    for prov, d in by.items():
        cap = caps.get(prov)
        row = dict(cap) if cap else {
            "prov": prov, "cap_divs": 0.0, "state": None,
            "foreign": None, "infra": None, "rail": None,
            "vp": None, "hub": None, "dist": None, "isolated": None,
        }
        row.update({
            "n": d["n"], "pct": d["pct"], "pct_min": d["pct_min"],
            "oos_days": d["oos_days"], "moving": d["moving"],
        })
        n, pct = d["n"], d["pct"]
        feedable = None
        if pct is not None and n:
            feedable = n if pct >= healthy else round(n * (pct / healthy), 2)
        row["feedable"] = feedable
        has_model = cap is not None
        row["model_missing"] = not has_model
        if has_model:
            model_over = round(n - row["cap_divs"] * c["hard_margin"], 2)
        else:
            model_over = None
            row["model_missing_why"] = (
                "this province is not in the supply model (state/node table); "
                "feedable/over_measured come from the game's own supply ratio"
            )
        measured_over = round(n - feedable, 2) if feedable is not None else 0.0
        row["over_model"] = model_over
        row["over_measured"] = measured_over
        row["over"] = max([v for v in (model_over, measured_over) if v is not None] or [0.0])
        row["state_name"] = None
        provinces.append(row)
    provinces.sort(key=lambda r: (-r["over"], r["pct"] if r["pct"] is not None else 9))
    return provinces


def build_state_saturation(provinces: list, healthy_pct: float):
    """按州汇总师数、加权补给率与超载数，返回 (states_list, saturated_state_set)。"""
    state_rows = {}
    for r in provinces:
        st = r.get("state")
        if st is None:
            continue
        sr = state_rows.setdefault(st, {"state": st, "n": 0, "_w": 0.0, "_p": 0.0})
        sr["n"] += r["n"]
        if r["pct"] is not None:
            sr["_w"] += r["n"]
            sr["_p"] += r["pct"] * r["n"]
    for sr in state_rows.values():
        sr["pct"] = round(sr["_p"] / sr["_w"], 3) if sr["_w"] else None
        sr["feedable"] = round(sr["n"] * (sr["pct"] / healthy_pct), 2) if sr["pct"] is not None else None
        sr["over"] = round(sr["n"] - sr["feedable"], 2) if sr["feedable"] is not None else 0.0
        sr.pop("_w", None)
        sr.pop("_p", None)
    states = sorted(state_rows.values(), key=lambda x: -(x["over"] or 0))
    saturated = {sr["state"] for sr in states if sr["pct"] is not None and sr["pct"] < healthy_pct}
    return states, saturated


def _pick_adjacent_moves(r, need, caps, room, p2st, adj, saturated, max_batch, moves):
    src_state = p2st.get(r["prov"])
    cands = []
    for q in adj.get(r["prov"], ()):
        if q not in caps or room.get(q, 0) < 1 or caps[q].get("isolated"):
            continue
        q_state = p2st.get(q)
        if q_state in saturated:
            continue
        rank = 0 if (q_state == src_state and src_state not in saturated) else 1
        cands.append((rank, -room[q], q))
    cands.sort()
    for _, _, q in cands:
        if need <= 0:
            break
        take = int(min(need, room[q], max_batch))
        if take <= 0:
            continue
        moves.append({
            "from": r["prov"], "to": q, "count": take,
            "same_state": p2st.get(q) == src_state,
            "to_cap": caps[q]["cap_divs"], "to_room": round(room[q], 2),
        })
        room[q] -= take
        need -= take
    return need


def _pick_far_moves(r, need, measured_rows, caps, room, p2st, saturated, healthy, max_batch, moves):
    far = []
    for q in caps:
        if q == r["prov"] or caps[q].get("isolated") or p2st.get(q) in saturated:
            continue
        qr = measured_rows.get(q)
        qpct = qr.get("pct") if qr else None
        qn = qr.get("n") if qr else 0
        if qpct is not None and qpct < healthy:
            continue
        cap_q = caps[q]["cap_divs"]
        room_q = room.get(q, max(0.0, cap_q - qn))
        if qpct is None:
            room_q = min(room_q, cap_q * 0.5)
        if room_q < 1:
            continue
        far.append(((1.0 if qpct is not None else 0.0, qpct or 0.0), room_q, q))
    far.sort(key=lambda t: (-t[0][0], -t[0][1], -t[1]))
    for _, room_q, q in far[:3]:
        if need <= 0:
            break
        take = int(min(need, room_q, max_batch))
        if take <= 0:
            continue
        moves.append({
            "from": r["prov"], "to": q, "count": take, "far": True,
            "to_cap": caps[q]["cap_divs"],
            "to_pct": measured_rows.get(q, {}).get("pct"),
            "to_room": round(room_q, 2),
        })
        room[q] = room.get(q, 0.0) - take
        need -= take


def plan_evacuation_moves(overloaded, provinces, caps, by, p2st, adj, saturated, c):
    """为全部超载省先找邻省、再找全网健康空地规划疏散路线。"""
    moves = []
    room = {prov: max(0.0, caps[prov]["cap_divs"] - by.get(prov, {}).get("n", 0)) for prov in caps}
    measured_rows = {x["prov"]: x for x in provinces}
    healthy = c["healthy_pct"]
    max_batch = c["max_move_batch"]
    for r in overloaded:
        need = int(r["over"] // 1)
        if need <= 0:
            continue
        need = _pick_adjacent_moves(r, need, caps, room, p2st, adj, saturated, max_batch, moves)
        if need > 0:
            _pick_far_moves(r, need, measured_rows, caps, room, p2st, saturated, healthy, max_batch, moves)
    return moves


def fit_calibration(shadow_log_path, c, min_samples, write, save_cfg_fn):
    """基于 shadow_log 中的实测补给样本最小二乘拟合 5 项补给系数。"""
    import numpy as np

    samples = []
    try:
        with open(shadow_log_path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                for row in rec.get("provinces") or []:
                    if not row.get("foreign") and row.get("n") and row.get("pct") is not None:
                        samples.append(row)
    except OSError:
        return {"ok": False, "error": "no shadow log yet"}
    if len(samples) < min_samples:
        return {"ok": False, "error": "not enough samples", "samples": len(samples)}

    best = {}
    for r in samples:
        key = (r.get("prov"), r.get("n"))
        if key not in best or (r.get("pct") or 0) > (best[key].get("pct") or 0):
            best[key] = r
    rows, y, w = [], [], []
    for r in best.values():
        pct, n = float(r["pct"]), float(r["n"])
        if pct >= 0.99:
            target, weight = n, 0.4
        elif pct >= 0.08:
            target, weight = n * pct, 1.0
        else:
            continue
        reach = max(c["reach_floor"], 1.0 - c["reach_falloff_per_province"] * (r.get("dist") or 0))
        rows.append([
            reach, (r.get("infra") or 0) * reach, r.get("rail") or 0,
            1.0 if r.get("hub") else 0.0, min(r.get("vp") or 0, 20) * 0.05,
        ])
        y.append(target)
        w.append(weight)
    if len(rows) < min_samples:
        return {"ok": False, "error": "not enough usable samples", "samples": len(rows)}

    A, Y, W = np.array(rows), np.array(y), np.sqrt(np.array(w))
    coef = np.clip(np.linalg.lstsq(A * W[:, None], Y * W, rcond=None)[0], 0.0, None)
    err = (A @ coef) - Y
    out = {
        "ok": True,
        "samples": len(rows),
        "fit": {
            "base_divs": round(float(coef[0]), 3),
            "divs_per_infra": round(float(coef[1]), 3),
            "divs_per_rail": round(float(coef[2]), 3),
            "hub_divs": round(float(coef[3]), 3),
            "divs_per_vp": round(float(coef[4]) / 0.05, 3),
        },
        "residual": {
            "mean_abs": round(float(np.abs(err).mean()), 3),
            "p90_abs": round(float(np.percentile(np.abs(err), 90)), 3),
        },
        "trustworthy": bool(coef[1] > 0.2 and float(np.abs(err).mean()) < 2.0),
        "current": {k: c[k] for k in ("base_divs", "divs_per_infra", "divs_per_rail", "hub_divs", "divs_per_vp")},
    }
    if write:
        if not out["trustworthy"]:
            out["written"] = False
            out["refused"] = (
                "fit is degenerate (no infra/hub term or residual > 2 divisions); "
                "keep the measured coefficients"
            )
        else:
            save_cfg_fn("supply", {k: v for k, v in out["fit"].items() if v > 0})
            out["written"] = True
    return out


def compute_front_budget(enemy_tag, border, caps, live_load, c_cfg, margin):
    """按共享州折减 + 引擎实测封顶计算一条战线的总补给容量。"""
    state_counts = {}
    for bp in border:
        st = (caps.get(bp) or {}).get("state")
        if st is not None:
            state_counts[st] = state_counts.get(st, 0) + 1

    pen = float(c_cfg.get("shared_state_penalty", 0.18))
    floor_s = float(c_cfg.get("shared_state_floor", 0.55))
    healthy = float(c_cfg.get("healthy_pct", 0.65))
    per, measured_capped = {}, []
    for bp in border:
        c = caps.get(bp)
        if not c:
            base_cap = 2.0
        else:
            st = c.get("state")
            share_n = state_counts.get(st, 1) if st is not None else 1
            share_mult = max(floor_s, 1.0 / (1.0 + pen * max(0, share_n - 1)))
            base_cap = max(1.0, c["cap_divs"] * margin * share_mult)
        ld = live_load.get(bp)
        if ld and ld.get("n"):
            pct, oos = ld.get("pct"), ld.get("oos_days") or 0.0
            if pct is not None and (pct < healthy or oos > 0):
                feedable = max(1.0, float(ld["n"]) * (float(pct) / max(healthy, 0.1)))
                if feedable < base_cap:
                    measured_capped.append({
                        "province": int(bp), "divisions_now": int(ld["n"]),
                        "supply_pct": pct, "oos_days": oos,
                        "model_cap": round(base_cap, 2), "measured_cap": round(feedable, 2),
                    })
                    base_cap = feedable
        per[bp] = round(base_cap, 2)
    return {
        "ok": bool(border),
        "enemy_tag": str(enemy_tag).upper(),
        "border_provinces": border,
        "per_province": per,
        "capacity": round(sum(per.values()), 2),
        "margin": margin,
        "supply_model": "calibrated_hub_shared_plus_measured",
        "measured_capped_provinces": measured_capped,
    }
