"""Supply policy: how many divisions a province can actually feed.

Everything static here comes from the game's own files (NSupply / supply_nodes /
railways / history/states), corrected against each division's live supply ratio.
"""
import json
import os
import sys

import session_state as _SS
from staff_sub.supply_plan import (
    build_province_rows,
    build_state_saturation,
    compute_front_budget,
    fit_calibration,
    plan_evacuation_moves,
)
from staff_sub.supply_static import (
    compute_capacity,
    compute_hub_distance,
    compute_land_reachable,
    load_hubs,
    load_rail_levels,
    load_state_infra_static,
    load_vp_levels,
    read_division_load,
    read_state_infrastructure,
)

HERE = os.path.dirname(os.path.abspath(__file__))
CFG_PATH = os.path.join(HERE, "staff_config.json")
SHADOW_LOG = _SS.state_path(_SS.STAFF_SHADOW_NAME)

DEFAULTS = {
    "enabled": True,
    "shadow": True,
    "base_divs": 1.2,
    "divs_per_infra": 0.55,
    "divs_per_rail": 0.35,
    "rail_cap": 1.5,
    "hub_divs": 2.0,
    "divs_per_vp": 0.05,
    "vp_cap_divs": 0.8,
    "reach_falloff_per_province": 0.16,
    "reach_floor": 0.20,
    "shared_state_penalty": 0.18,
    "shared_state_floor": 0.55,
    "foreign_factor": 0.5,
    "isolated_factor": 0.35,
    "hard_margin": 1.0,
    "soft_margin": 0.9,
    "healthy_pct": 0.65,
    "starving_pct": 0.30,
    "rest_pct": 0.667,
    "max_move_batch": 6,
    "same_state_first": True,
}

_STATIC = {}
REST_PCT = 72.0 / 108.0


def cfg():
    """Supply coefficients: config file wins, DEFAULTS fill the gaps."""
    out = dict(DEFAULTS)
    try:
        with open(CFG_PATH, encoding="utf-8") as f:
            doc = json.load(f)
        out.update(doc.get("supply") or {})
    except (OSError, ValueError, TypeError):
        return out
    return out


def save_cfg(section, values):
    """Merge one section into staff_config.json (used by the calibration pass)."""
    try:
        with open(CFG_PATH, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        doc = {}
    doc.setdefault(section, {}).update(values)
    with open(CFG_PATH, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2, ensure_ascii=False)
        f.write("\n")


def _game_dir():
    import config as _c
    return _c.game_dir()


def hubs():
    """Province ids that carry a supply hub."""
    if "hubs" not in _STATIC:
        _STATIC["hubs"] = load_hubs(_game_dir())
    return _STATIC["hubs"]


def rail_levels():
    """province_id -> best railway level passing through it."""
    if "rails" not in _STATIC:
        _STATIC["rails"] = load_rail_levels(_game_dir())
    return _STATIC["rails"]


def state_infra_static():
    """state_id -> baseline infrastructure level, from history/states."""
    if "st_infra_static" not in _STATIC:
        _STATIC["st_infra_static"] = load_state_infra_static(_game_dir())
    return _STATIC["st_infra_static"]


def vp_levels():
    """province_id -> victory point level (max over the state files)."""
    if "vps" not in _STATIC:
        _STATIC["vps"] = load_vp_levels(_game_dir())
    return _STATIC["vps"]


def province_state():
    """province_id -> state_id (static, from history/states)."""
    if "p2st" not in _STATIC:
        import mapdata
        _, _STATIC["p2st"] = mapdata.load_state_provinces()
    return _STATIC["p2st"]


def adjacency():
    if "adj" not in _STATIC:
        import mapdata
        _STATIC["adj"] = mapdata.build_adjacency()
    return _STATIC["adj"]


def _our_tag(g, tag=None):
    if tag:
        return tag
    for fn in ("player_tag", "current_tag"):
        f = getattr(g, fn, None)
        if callable(f):
            try:
                t = f()
                if t:
                    return t
            except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
                continue
    try:
        t = getattr(g.player(), "tag", None)
        if isinstance(t, str) and 2 <= len(t) <= 3:
            return t
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
        t = None
    for tid, t in enumerate(getattr(g, "_tags", []) or []):
        if t and t != "---" and getattr(g, "_tag2idx", {}).get(tid) == 0:
            return t
    return None


def land_reachable(g, tag=None, ctrl=None, max_depth=400):
    """Provinces our CAPITAL can reach over land we actually control."""
    import mapdata

    me = _our_tag(g, tag)
    if ctrl is None:
        ctrl = mapdata.province_controller_map(g)
    caps = mapdata.capital_provinces(g)
    return compute_land_reachable(me, ctrl, caps, adjacency(), max_depth=max_depth)


def hub_distance(max_depth=12):
    """province_id -> province steps to the nearest supply hub (BFS over land)."""
    key = "hubdist:%d" % max_depth
    if key not in _STATIC:
        _STATIC[key] = compute_hub_distance(hubs(), adjacency(), max_depth=max_depth)
    return _STATIC[key]


def state_infrastructure(g, tag=None):
    """state_id -> {"infra": level, "buildings": {name: level}} for owned states."""
    return read_state_infrastructure(g, tag=tag)


def capacity(g, tag=None, extra_states=(), ctrl=None):
    """province_id -> capacity record for owned and extra states."""
    c = cfg()
    st_infra = state_infrastructure(g, tag)
    want = set(st_infra) | set(extra_states or ())
    try:
        reachable = land_reachable(g, tag, ctrl)
    except Exception:
        reachable = None
    return compute_capacity(
        c, st_infra, state_infra_static(), province_state(),
        rail_levels(), vp_levels(), hubs(), hub_distance(), want, reachable,
    )


def load(g, tag=None, limit=400):
    """province_id -> what is actually standing there and how well it is fed."""
    return read_division_load(g, tag=tag, limit=limit)


def plan(g, tag=None, apply_moves=False):
    """The staff's supply decision for this tick (measured primary + modelled prior)."""
    c = cfg()
    by = load(g, tag)
    p2st = province_state()
    st_need = {p2st[q] for q in by if q in p2st}
    try:
        import mapdata
        ctrl = mapdata.province_controller_map(g)
    except Exception:
        ctrl = None
    caps = capacity(g, tag, extra_states=st_need, ctrl=ctrl)
    healthy = c["healthy_pct"]
    provinces = build_province_rows(by, caps, c)
    states, saturated = build_state_saturation(provinces, healthy)
    overloaded = [r for r in provinces if r["over"] > 0]
    starving = [r for r in provinces if r["pct"] is not None and r["pct"] < c["starving_pct"]]
    cutoff = [r for r in provinces if r.get("isolated") and r["pct"] is not None and r["pct"] < healthy]
    moves = plan_evacuation_moves(overloaded, provinces, caps, by, p2st, adjacency(), saturated, c)

    pcts = [d["pct"] for d in by.values() if d["pct"] is not None]
    summary = {
        "divisions": sum(d["n"] for d in by.values()),
        "provinces_held": len(by),
        "provinces_over": len(overloaded),
        "divisions_over": int(round(sum(r["over"] for r in overloaded))),
        "provinces_starving": len(starving),
        "provinces_cut_off": len(cutoff),
        "avg_pct": round(sum(pcts) / max(1, len(pcts)), 3),
        "worst": provinces[0] if provinces else None,
        "max_stack": max([d["n"] for d in by.values()] or [0]),
    }
    res = {
        "ok": True,
        "mode": "shadow" if c["shadow"] else "live",
        "config": {k: c[k] for k in ("base_divs", "divs_per_infra", "hub_divs", "hard_margin", "healthy_pct")},
        "summary": summary, "provinces": provinces, "states": states,
        "overloaded": overloaded, "moves": moves, "cut_off": cutoff,
    }
    if apply_moves and not c["shadow"]:
        res["applied"] = _apply(g, moves, by)
    return res


def shadow_log(report, date=None, extra=None):
    """Append one line per game day for later supply coefficient calibration."""
    rows = [
        {
            "prov": r["prov"], "n": r["n"], "pct": r.get("pct"),
            "cap": r.get("cap_divs"), "infra": r.get("infra"),
            "rail": r.get("rail"), "vp": r.get("vp"),
            "hub": 1 if r.get("hub") else 0, "dist": r.get("dist"),
            "foreign": 1 if r.get("foreign") else 0,
        }
        for r in report.get("provinces", [])
        if r.get("n")
    ]
    rec = {"date": date, "summary": report.get("summary"), "provinces": rows}
    if extra:
        rec.update(extra)
    if date:
        if getattr(shadow_log, "_last_date", None) == date:
            return 0
        try:
            with open(SHADOW_LOG, "rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 65536))
                tail = f.read().decode("utf-8", "replace")
            for line in reversed(tail.splitlines()):
                if not line.strip():
                    continue
                try:
                    if json.loads(line).get("date") == date:
                        return 0
                except ValueError:
                    break
                break
        except OSError:
            tail = ""
    try:
        _SS.ensure_parent(SHADOW_LOG)
        with open(SHADOW_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if date:
            shadow_log._last_date = date
    except OSError:
        return 0
    return len(rows)


def _apply(g, moves, load_rows=None, max_moves=4):
    """Execute evacuation moves via move_divisions (never called in shadow mode)."""
    out = []
    for m in moves[:max_moves]:
        ptrs = list((load_rows or {}).get(m["from"], {}).get("ptrs", []))[:m["count"]]
        ptrs = [int(p, 16) if isinstance(p, str) else p for p in ptrs]
        if not ptrs:
            out.append({"move": m, "result": {"ok": False, "error": "no division pointers"}})
            continue
        try:
            r = g.move_divisions(divisions=ptrs, province=m["to"], force=False, wait=2.0)
        except Exception as e:
            r = {"ok": False, "error": repr(e)}
        out.append({"move": m, "result": r})
    return out


def calibrate(min_samples=25, write=False):
    """Fit the five capacity coefficients to measured engine supply ratios."""
    return fit_calibration(SHADOW_LOG, cfg(), min_samples, write, save_cfg)


def front_budget(g, enemy_tag, tag=None, margin=0.9):
    """How many divisions a front can actually hold (shared-state penalty + measured cap)."""
    c_cfg = cfg()
    try:
        mm = sys.modules.get("movemicro") or sys.modules.get("calling.movemicro")
        bp_fn = getattr(mm, "_border_provinces", None) if mm is not None else None
        if bp_fn is None:
            from micro._path_graph import _border_provinces as bp_fn
        border = bp_fn(g, str(enemy_tag).upper())
    except Exception:
        border = []
    caps = capacity(g, tag)
    try:
        live_load = load(g, tag) or {}
    except Exception:
        live_load = {}
    return compute_front_budget(enemy_tag, border, caps, live_load, c_cfg, margin)
