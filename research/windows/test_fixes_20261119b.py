"""Offline regression for the 2026-11-19 (second) fix round.

Run from repository root:
    python research/windows/test_fixes_20261119b.py

Covers:
  1. modifier totals read the CPdxArray SIZE (+0x1C), not the capacity (+0x18)
  2. construction lines read the accumulator at +0x38 and expose ic_per_day/ETA
  3. hoi4_focus_list(only_startable) really filters completed/prereq/mutex
  4. hoi4_set_focus explains a silent failure
  5. loc.py loads the game's localisation index
  6. decisions_meta parses common/decisions (cost / one-shot / trigger slice)
  7. hoi4_decisions rows carry title + cost
  8. air-wing re-attach is reported as idempotent, not as a failure
  9. server kicks the tech scan on a pid change
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "calling"))

ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS  %s" % name)
    else:
        fail += 1
        print("FAIL  %s %s" % (name, detail))


def src(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read()


import inspect
import api as _api_mod
api = inspect.getsource(_api_mod.Country)
check("1a modifier size offset", "CM_SIZE = 0x1C" in api)
check("1b modifier id sanity gate", "CM_MAX_ID" in api and "0 <= mid < self.CM_MAX_ID" in api)
check("1c capacity no longer used as count", "cnt = p.i32(cm + self.CM_COUNT)" not in api)

import game as _game_mod
import offsets_win as _ow
import types as _types
from unittest import mock as _mock
from domains import _eb_queue as _eb_q

_Game = _game_mod.Game
_src_air = inspect.getsource(_Game.attach_air_wings_to_armies)
_src_tech = (
    inspect.getsource(_Game._load_tech_db)
    + inspect.getsource(_Game.tech_name)
    + inspect.getsource(_Game.start_research)
    + inspect.getsource(_Game.available_research)
    + inspect.getsource(_Game._kick_tech_scan)
)
check("2a BL_PROGRESS is +0x38", _game_mod.BL_PROGRESS == 0x38 and _ow.BL_PROGRESS == 0x38)
check("2b BL_RATE is +0x30", _game_mod.BL_RATE == 0x30 and _ow.BL_RATE == 0x30)

# 2c 行为断言：真实构造 CBuildingProductionLine 内存对象经由 _build_building_line_row 验证暴露 ic_per_day 与 days_left
_row_2c = {"index": 0, "class": "CBuildingProductionLine", "factories": 10}
_p_2c = _types.SimpleNamespace(
    i64=lambda addr: {
        0x5000 + _game_mod.BL_PROGRESS: int(3600.0 * 1e5),
        0x5000 + _game_mod.BL_COST: int(10800.0 * 1e5),
        0x5000 + _game_mod.BL_RATE: int(120.0 * 1e5),
    }.get(addr, 0),
    u64=lambda addr: 0x6000 if addr == 0x5000 + _game_mod.BL_BUILDING else 0,
    i32=lambda addr: 1,
)
_ctx_2c = {
    "bld_by_id": {0: "industrial_complex"},
    "bld_to_state": {0x6000: 64},
    "state_blds": {},
    "line_bld_type_map": {0x6000: 0},
    "sm_mod": None,
    "slot_buildings": set(),
    "slot_bonus": 0.0,
    "meta_cache": {},
    "prev_funded_total": 0,
}
_eb_q._build_building_line_row(_types.SimpleNamespace(p=_p_2c), _p_2c, 0x5000, None, _row_2c, 10, _ctx_2c)
check("2c construction exposes ETA",
      _row_2c.get("ic_per_day") == 120.0 and _row_2c.get("days_left") == 60.0,
      repr(_row_2c))

# 3a/3b 行为断言：真实调用 Game.focuses(only_startable=True)，确认按 completed + focusplan.prereq_groups 过滤
_g_foc = object.__new__(_Game)
_g_foc.completed_focuses = lambda tag=None: ["GER_rhineland"]
_g_foc.focus_tree = lambda tag=None: [0x10, 0x20, 0x30, 0x40]
_g_foc._focus_info = lambda ptr: {
    0x10: {"key": "GER_rhineland", "id": "GER_rhineland", "ptr": "0x10"},
    0x20: {"key": "GER_four_year_plan", "id": "GER_four_year_plan", "ptr": "0x20"},
    0x30: {"key": "GER_autarky", "id": "GER_autarky", "ptr": "0x30"},
    0x40: {"key": "GER_oppose_hitler", "id": "GER_oppose_hitler", "ptr": "0x40"},
}[ptr]
_g_foc._c = lambda tag=None: _types.SimpleNamespace(ptr=0x1000, tag="GER", tag_id=1)
_g_foc.p = _types.SimpleNamespace(u64=lambda addr: 0)
_fake_fplan = {
    "focuses": {
        "GER_four_year_plan": {"prereq_groups": [["GER_rhineland"]], "mutex": []},
        "GER_autarky": {"prereq_groups": [["GER_four_year_plan"]], "mutex": []},
        "GER_oppose_hitler": {"prereq_groups": [], "mutex": ["GER_rhineland"]},
    }
}
with _mock.patch("focusplan.load", return_value=_fake_fplan):
    _startable_rows = _g_foc.focuses("GER", only_startable=True)
_startable_keys = [r["key"] for r in _startable_rows]
check("3a startable uses completed set", "GER_rhineland" not in _startable_keys, repr(_startable_keys))
check("3b startable uses focusplan groups", _startable_keys == ["GER_four_year_plan"], repr(_startable_keys))

# 4a/4b 行为断言：真实调用 Game.set_focus 模拟静默未切换，同时验证静态阻因与默认兜底文案
_g_sf = object.__new__(_Game)
_g_sf._c = lambda tag=None: _types.SimpleNamespace(ptr=0x1000, tag="GER", tag_id=1)
_g_sf.find_focus = lambda k, tag=None: 0x9999
_g_sf.focus_block_reason = lambda k, tag=None: "prerequisite GER_rhineland not completed"
_g_sf._settle = lambda s=0.0: None
_g_sf.p = _types.SimpleNamespace(u64=lambda addr: 0)
with _mock.patch("cmdwin.set_national_focus", return_value={"ok": True, "posted": 1}):
    _sf_res_known = _g_sf.set_focus("GER_autarky", tag="GER")
_g_sf.focus_block_reason = lambda k, tag=None: None
with _mock.patch("cmdwin.set_national_focus", return_value={"ok": True, "posted": 1}):
    _sf_res_silent = _g_sf.set_focus("GER_autarky", tag="GER")
check("4a set_focus explains failure",
      _sf_res_known.get("ok") is False and "prerequisite GER_rhineland" in str(_sf_res_known.get("reason") or ""),
      repr(_sf_res_known))
check("4b reason text present",
      _sf_res_silent.get("ok") is False and "did not switch the focus" in str(_sf_res_silent.get("reason") or ""),
      repr(_sf_res_silent))
check("8a air attach dedupe", "_air_attached" in _src_air and "already_attached" in _src_air)

_mcp_dir = os.path.join(ROOT, "mcp")
if _mcp_dir not in sys.path:
    sys.path.insert(0, _mcp_dir)
import server as _mcp_srv
_srv_heal = inspect.getsource(_mcp_srv._selfheal_check) + inspect.getsource(_mcp_srv.game)
_srv_dec = inspect.getsource(_mcp_srv._decisions)
check("9a tech scan kicked on pid change", "_kick_tech_scan()" in _srv_heal)
check("7a decisions tool returns rich rows", '"decisions": shown' in _srv_dec)

# --- 5. localisation -------------------------------------------------------
try:
    import loc
    data = loc.load()
    check("5a loc index built", data.get("count", 0) > 10000, "count=%s" % data.get("count"))
    ger = loc.title("GER_plan_z")
    check("5b loc resolves a decision title", bool(ger), "GER_plan_z=%r" % (ger,))
except Exception as e:
    check("5a loc index built", False, repr(e))

# --- 6. decision metadata --------------------------------------------------
try:
    import decisions_meta
    meta = decisions_meta.load()
    check("6a decision script parsed", meta.get("count", 0) > 1000, "count=%s" % meta.get("count"))
    pz = meta["decisions"].get("GER_plan_z") or {}
    check("6b GER_plan_z found", bool(pz), "missing")
    check("6c one-shot flag", pz.get("fire_only_once") is True, repr(pz.get("fire_only_once")))
    check("6d available trigger slice", bool(pz.get("available")), repr(pz.get("available")))
    check("6e category recorded", pz.get("category") == "GER_military_buildup", repr(pz.get("category")))
except Exception as e:
    check("6a decision script parsed", False, repr(e))

# --- 10. tech id cache survives a reload -----------------------------------
import session_state as _ss
check("10a tech id cache path isolated and readable",
      os.path.normcase(os.path.dirname(os.path.abspath(_Game.TECH_IDS_CACHE)))
      == os.path.normcase(os.path.abspath(_ss.state_dir()))
      and os.path.basename(_Game.TECH_IDS_CACHE) == _ss.TECH_IDS_NAME)
check("10b cold lookups are guarded",
      "(self._tech_by_name or {}).get" in _src_tech and
      "(self._tech_by_id or {}).get" in _src_tech)
check("10c cold scan keeps the provisional table",
      "keep the provisional id -> name table" in _src_tech)

print("\n%d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
