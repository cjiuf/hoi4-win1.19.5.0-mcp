"""2026-11-19 第二轮修复的离线行为回归测试。

从仓库根目录运行：
    python research/windows/test_fixes_20261119b.py

覆盖项：
  1. 国家修正总量读取 CPdxArray SIZE (+0x1C)，绝不误用 CAPACITY (+0x18) 且拦截越界 modifier id
  2. 建造队列读取 +0x38 累积进度并暴露 ic_per_day / days_left
  3. hoi4_focus_list(only_startable) 真实按已完成集合/前置组/互斥项过滤
  4. hoi4_set_focus 解释静默未切换原因
  5. loc.py 加载游戏本地化索引
  6. decisions_meta 解析 common/decisions（cost / one-shot / trigger slice）
  7. hoi4_decisions 返回携带 title + cost 的富对象行
  8. 空军联队重挂按内存状态幂等上报 already_attached，不重复注入
  9. 服务端检测游戏 PID 切换时立即触发后台科技扫描 _kick_tech_scan
 10. 科技 ID 磁盘缓存隔离、冷启动查表防护及冷扫期间保留临时映射表
"""
import os
import struct
import sys
import types as _types
from unittest import mock as _mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
for _p in (ROOT, os.path.join(ROOT, "calling")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS  %s" % name)
    else:
        fail += 1
        print("FAIL  %s %s" % (name, detail))


# --- 1. 国家修正读取 CM_SIZE (+0x1C)、上限校验与防误读 capacity ----------------
import api as _api_mod
import offsets as _O


class _FlatBufProc:
    """按地址区间提供读写能力的轻量离线内存桩。"""

    def __init__(self):
        self._mem = {}

    def put(self, addr, data: bytes):
        self._mem[int(addr)] = bytes(data)

    def try_read(self, addr, size):
        addr = int(addr)
        size = int(size)
        for base, blob in self._mem.items():
            if base <= addr and addr + size <= base + len(blob):
                off = addr - base
                return blob[off:off + size]
        return None

    def read(self, addr, size):
        raw = self.try_read(addr, size)
        if raw is None:
            return b"\x00" * int(size)
        return raw

    def u64(self, addr):
        return struct.unpack("<Q", self.read(addr, 8))[0]

    def i32(self, addr):
        return struct.unpack("<i", self.read(addr, 4))[0]

    def u8(self, addr):
        return self.read(addr, 1)[0]


_p1 = _FlatBufProc()
_co_ptr = 0x10000
_cm_list_addr = 0x20000
_cm_obj = 0x21000
_cm_pairs_addr = 0x22000

# 扁平修正表留空，确保 _win_modifier_totals 走 CM_ARRAYS -> _accumulate_cmodifier 路径
_flat_off = getattr(_O, "CO_MODIFIER_TOTALS", 0x5B8)
_p1.put(_co_ptr + _flat_off, struct.pack("<Qii", 0, 0, 0))
# CM_ARRAYS[0] (+0x5D0) 存放 1 个 CModifier* 指针，CM_ARRAYS[1] (+0x5E8) 为空
_p1.put(_co_ptr + _api_mod.Country.CM_ARRAYS[0], struct.pack("<Qii", _cm_list_addr, 1, 1))
_p1.put(_co_ptr + _api_mod.Country.CM_ARRAYS[1], struct.pack("<Qii", 0, 0, 0))
_p1.put(_cm_list_addr, struct.pack("<Q", _cm_obj))

# CModifier: +0x10=pairs_ptr, +0x18=CM_CAPACITY=5（故意大于 size）, +0x1C=CM_SIZE=3
_cm_blob = bytearray(0x28)
struct.pack_into("<Q", _cm_blob, _api_mod.Country.CM_PAIRS, _cm_pairs_addr)
struct.pack_into("<i", _cm_blob, _api_mod.Country.CM_CAPACITY, 5)
struct.pack_into("<i", _cm_blob, _api_mod.Country.CM_SIZE, 3)
_p1.put(_cm_obj, bytes(_cm_blob))

# pairs 共放 5 项：前 3 项在 size 内（含 1 合法 + 1 负 id + 1 超上限 id），后 2 项在 [size, capacity) 越界区
_pairs_blob = b"".join([
    struct.pack("<i4xq", 42, 1000),                           # 合法
    struct.pack("<i4xq", -5, 7777),                           # 非法负 id，应拦截
    struct.pack("<i4xq", _api_mod.Country.CM_MAX_ID, 8888),   # 等于上限，应拦截
    struct.pack("<i4xq", 77, 5555),                           # 超出 CM_SIZE=3（但在 capacity=5 内）
    struct.pack("<i4xq", 42, 2222),                           # 超出 CM_SIZE=3，绝不能叠加到 mid=42
])
_p1.put(_cm_pairs_addr, _pairs_blob)

_country_1 = _api_mod.Country(_types.SimpleNamespace(p=_p1), "GER", 1, _co_ptr)
_tot_1 = _country_1._win_modifier_totals()

# 同时校验扁平修正表路径也拦截越界 ID
_p1_flat = _FlatBufProc()
_p1_flat.put(_co_ptr + _flat_off, struct.pack("<Qii", 0x30000, 3, 3))
_p1_flat.put(0x30000, b"".join([
    struct.pack("<i4xq", 9, 250),
    struct.pack("<i4xq", -1, 999),
    struct.pack("<i4xq", _api_mod.Country.CM_MAX_ID + 1, 999),
]))
_tot_flat = _api_mod.Country(_types.SimpleNamespace(p=_p1_flat), "GER", 1, _co_ptr)._win_modifier_totals()

check("1a modifier size offset",
      _api_mod.Country.CM_SIZE == 0x1C and _tot_1.get(42) == 1000,
      repr(_tot_1))
check("1b modifier id sanity gate",
      _api_mod.Country.CM_MAX_ID == 65536
      and -5 not in _tot_1
      and _api_mod.Country.CM_MAX_ID not in _tot_1
      and _tot_flat == {9: 250},
      "tot=%r flat=%r" % (_tot_1, _tot_flat))
check("1c capacity no longer used as count",
      77 not in _tot_1 and _tot_1 == {42: 1000},
      repr(_tot_1))

import game as _game_mod
import offsets_win as _ow
from domains import _eb_queue as _eb_q

_Game = _game_mod.Game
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
# --- 8a. 行为断言：真实调用 attach_air_wings_to_armies 校验已挂联队幂等去重 ----
import armyops as _armyops_mod
import airops_win as _airops_mod

_og_8a = 0x40000
_w1_8a = 0x50000   # 已挂在 _og_8a+0x70 中
_w2_8a = 0x51000   # 尚未挂载
_w_arr_addr = 0x45000
_p_8a = _FlatBufProc()
# COrdersGroup: +OG_IS_GROUP=0（普通集团军）, +0x08=army handle, +0x70=CPdxArray<CAirWing*> 含 _w1_8a
_og_blob = bytearray(0x90)
struct.pack_into("<Q", _og_blob, 0x08, 0xAA0001)
struct.pack_into("<B", _og_blob, _armyops_mod.OG_IS_GROUP, 0)
struct.pack_into("<Qii", _og_blob, 0x70, _w_arr_addr, 1, 1)
_p_8a.put(_og_8a, bytes(_og_blob))
_p_8a.put(_w_arr_addr, struct.pack("<Q", _w1_8a))
# 两个联队的 packed handle (+0x18)
_w1_blob = bytearray(0x28)
struct.pack_into("<Q", _w1_blob, 0x18, 0xBB0001)
_w2_blob = bytearray(0x28)
struct.pack_into("<Q", _w2_blob, 0x18, 0xBB0002)
_p_8a.put(_w1_8a, bytes(_w1_blob))
_p_8a.put(_w2_8a, bytes(_w2_blob))

_g_air = object.__new__(_Game)
_g_air.p = _p_8a
_g_air._c = lambda tag=None: _types.SimpleNamespace(ptr=0x1000, tag="GER", tag_id=1)
_g_air._air_attach_broken = False

_air_rows = [
    {"id": 1, "ptr": hex(_w1_8a), "type": "fighter"},
    {"id": 2, "ptr": hex(_w2_8a), "type": "cas"},
]
_make_calls = []
with _mock.patch.object(_armyops_mod, "orders_groups", return_value=[_og_8a]), \
     _mock.patch.object(_airops_mod, "country_wings", return_value={"ok": True, "wings": _air_rows}), \
     _mock.patch.object(_airops_mod, "make_attach", side_effect=lambda g, hw, hog: (_make_calls.append((hw, hog)) or 0xC000)), \
     _mock.patch.object(_airops_mod, "can_exec", return_value=True), \
     _mock.patch.object(_airops_mod, "post", return_value={"posted": 1}):
    _air_res1 = _g_air.attach_air_wings_to_armies("GER")
    # 模拟第 2 架也已在内存中挂载完成，再次调用应全部幂等通过且 0 次注入
    struct.pack_into("<Qii", _og_blob, 0x70, _w_arr_addr, 2, 2)
    _p_8a.put(_og_8a, bytes(_og_blob))
    _p_8a.put(_w_arr_addr, struct.pack("<QQ", _w1_8a, _w2_8a))
    _air_res2 = _g_air.attach_air_wings_to_armies("GER")

_att1_by_id = {x["wing"]: x for x in _air_res1.get("attached") or []}
check(
    "8a air attach dedupe",
    _air_res1.get("ok") is True
    and _air_res1.get("attached_count") == 2
    and _att1_by_id.get(1, {}).get("already_attached") is True
    and not _att1_by_id.get(2, {}).get("already_attached")
    and len(_make_calls) == 1
    and _make_calls[0] == ([0xBB0002], 0xAA0001)
    and (_w1_8a, _og_8a) in _g_air._air_attached
    and (_w2_8a, _og_8a) in _g_air._air_attached
    and _air_res2.get("ok") is True
    and all(x.get("already_attached") is True for x in _air_res2.get("attached") or []),
    "res1=%r res2=%r calls=%r" % (_air_res1, _air_res2, _make_calls),
)

# --- 9a & 7a. 行为断言：真实调用 MCP _selfheal_check / game() 与 _decisions ---
_mcp_dir = os.path.join(ROOT, "mcp")
if _mcp_dir not in sys.path:
    sys.path.insert(0, _mcp_dir)
import server as _mcp_srv
from tools import runtime as _mcp_rt

_orig_sh_pid = _mcp_rt._selfheal_pid
_orig_sh_start = _mcp_rt._selfheal_start
_orig_srv_g = _mcp_srv._g
try:
    _mcp_rt._selfheal_pid = None
    _mcp_rt._selfheal_start = 0

    class _FakeHealGame:
        _VT_SCAN = {(111, "CTechnologyTemplate"): [0x1234]}

        def __init__(self, pid):
            self.p = _types.SimpleNamespace(pid=pid, base=0x140000000, read=lambda a, n: b"\x00" * n)
            self._tech_by_name = {"old_tech": 0x1}
            self._tech_by_id = {1: "old_tech"}
            self.kick_count = 0

        def reset_front_snapshot(self):
            pass

        def _kick_tech_scan(self):
            self.kick_count += 1
            return True

    _hg = _FakeHealGame(111)
    with _mock.patch.object(_mcp_rt, "_proc_start_ticks", side_effect=lambda pid: pid * 1000), \
         _mock.patch("session_state.invalidate") as _mock_inv, \
         _mock.patch("win_pipeline.clear_version_cache"):
        # 首次记录 pid=111，不应触发自愈重扫
        _mcp_srv._selfheal_check(_hg)
        _kicks_init = _hg.kick_count
        # 模拟游戏重启导致 PID 切换 111 -> 222
        _hg.p.pid = 222
        _mcp_srv._selfheal_check(_hg)
        _kicks_after = _hg.kick_count
        _inv_called = _mock_inv.called

    # 同时验证 server.game() 在旧进程退出重建 Game() 时也会触发 _kick_tech_scan()
    _fresh_g = _FakeHealGame(333)
    _mcp_srv._g = None
    with _mock.patch.object(_mcp_srv, "Game", return_value=_fresh_g), \
         _mock.patch.object(_mcp_srv, "_selfheal_check"), \
         _mock.patch.object(_mcp_srv, "_world_epoch_check"), \
         _mock.patch.object(_mcp_srv, "_date_backjump"), \
         _mock.patch("process.winject.resume_orphans", return_value={"found": False}):
        _mcp_srv.game()

    check(
        "9a tech scan kicked on pid change",
        _kicks_init == 0
        and _kicks_after == 1
        and _hg._tech_by_name is None
        and _hg._tech_by_id is None
        and not _FakeHealGame._VT_SCAN
        and _inv_called
        and _fresh_g.kick_count == 1,
        "init=%d after=%d fresh=%d" % (_kicks_init, _kicks_after, _fresh_g.kick_count),
    )
finally:
    _mcp_rt._selfheal_pid = _orig_sh_pid
    _mcp_rt._selfheal_start = _orig_sh_start
    _mcp_srv._g = _orig_srv_g

# 7a 行为断言：调用 _mcp_srv._decisions 校验默认返回富对象列表（含 title/cost）且支持 rich=False 降级
_fake_dec_rows = [
    {"key": "GER_plan_z", "title": "Plan Z", "cost": 50, "mine": True, "trigger_unverified": False},
    {"key": "ENG_home_defence", "title": "Home Defence", "cost": 25, "mine": False, "trigger_unverified": False},
]
_fake_dec_game = _types.SimpleNamespace(decisions=lambda tag=None, which="visible": list(_fake_dec_rows))
with _mock.patch.object(_mcp_srv, "game", return_value=_fake_dec_game):
    _dec_rich = _mcp_srv._decisions({"which": "visible"})
    _dec_plain = _mcp_srv._decisions({"which": "visible", "rich": False})
check(
    "7a decisions tool returns rich rows",
    isinstance(_dec_rich.get("decisions"), list)
    and len(_dec_rich["decisions"]) == 1
    and _dec_rich["decisions"][0].get("key") == "GER_plan_z"
    and _dec_rich["decisions"][0].get("title") == "Plan Z"
    and _dec_rich["decisions"][0].get("cost") == 50
    and _dec_rich.get("keys") == ["GER_plan_z"]
    and _dec_plain.get("decisions") == ["GER_plan_z"],
    "rich=%r plain=%r" % (_dec_rich, _dec_plain),
)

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
from domains._shared import TE_ID as _TE_ID

check("10a tech id cache path isolated and readable",
      os.path.normcase(os.path.dirname(os.path.abspath(_Game.TECH_IDS_CACHE)))
      == os.path.normcase(os.path.abspath(_ss.state_dir()))
      and os.path.basename(_Game.TECH_IDS_CACHE) == _ss.TECH_IDS_NAME)

# 10b 行为断言：冷启动表全为空（_tech_by_id=None, _tech_by_name=None）时查表安全无 AttributeError
_g_cold = object.__new__(_Game)
_g_cold._tech_by_name = None
_g_cold._tech_by_id = None
_g_cold._tech_scan_pending = True
_g_cold._tech_ids_from_disk = lambda: None
_g_cold._kick_tech_scan = lambda: True
_g_cold._win_vt_cache = lambda cls: None
_g_cold._c = lambda tag=None: _types.SimpleNamespace(ptr=0x1000, tag="GER", tag_id=1)
_g_cold.p = _types.SimpleNamespace(i32=lambda addr: 7)

_cold_name = _g_cold.tech_name(0x4000)
_cold_sr_err = None
# start_research 内部会传 wait_s=60，此处将 _load_tech_db stub 为保持冷态，直接验证 None.get 防护与 pending 报错路径
_g_cold._load_tech_db = lambda wait_s=0.0: None
try:
    _g_cold.start_research("infantry_weapons", tag="GER")
except RuntimeError as _re:
    _cold_sr_err = str(_re)

check(
    "10b cold lookups are guarded",
    _cold_name is None and _cold_sr_err is not None and "still loading" in _cold_sr_err,
    "name=%r sr_err=%r" % (_cold_name, _cold_sr_err),
)

# 10c 行为断言：后台模板冷扫尚未完成时，_load_tech_db 保留从磁盘载入的临时 id->name 表，不被空表覆盖
_g_prov = object.__new__(_Game)
_g_prov._tech_by_name = None
_g_prov._tech_by_id = None
_g_prov._tech_ids_from_disk = lambda: {7: "electronic_mechanical_engineering"}
_g_prov._save_tech_ids = lambda byid: None
_g_prov._kick_tech_scan = lambda: True
_g_prov._win_vt_cache = lambda cls: None
_g_prov.p = _types.SimpleNamespace(i32=lambda addr: 7 if addr == 0x5000 + _TE_ID else 0)

_g_prov._load_tech_db(wait_s=0.0)
_prov_resolved = _g_prov.tech_name(0x5000)
check(
    "10c cold scan keeps the provisional table",
    _g_prov._tech_by_id == {7: "electronic_mechanical_engineering"}
    and _g_prov._tech_by_name is None
    and _g_prov._tech_scan_pending is True
    and _prov_resolved == "electronic_mechanical_engineering",
    "by_id=%r by_name=%r resolved=%r" % (_g_prov._tech_by_id, _g_prov._tech_by_name, _prov_resolved),
)

print("\n%d passed, %d failed" % (ok, fail))
sys.exit(1 if fail else 0)
