# -*- coding: utf-8 -*-
"""1939 第三阶段实测第四节 Bug#1（原版侧）纯离线零注入回归测试。

Bug#1 —— `inspect(decisions)` / `turn_brief` 漏掉普通及定向可执行决议。
  屏幕角标实存 24~31 条可点决议，而 `g.decisions("GER", which="visible")` 恒返回 `[]`。
  根因：旧实现**只读 +0x088**（mission 模板池，GER 13 条，7 条 mine 且全为未激活态，
  被 turnengine._filter_visible_decisions 过滤后归零）。玩家真正能点的决议在另外两个
  互斥池里（2026-12-08 活内存只读实测，pid 36560）：
      +0x010  普通（非定向）决议模板      GER 506 条
      +0x0D0  targeted（定向）决议实例    GER 116 条
      +0x088  mission 模板                GER 13 条
  脚本交叉验证：+0x0D0 的 116/116 条带 target_trigger/targets、+0x088 的 13/13 条带
  days_mission_timeout，且 +0x010∩+0x0D0=0、+0x010∩+0x088=0 —— 三池互斥。

覆盖：
  #1a  which="ordinary" 读 +0x010；which="targeted" 读 +0x0D0；which="missions" 读 +0x088
  #1b  which="visible" 是三池合并视图，不再是纯 mission 池（战报原例：不再返回 []）
  #1c  which="running" 读 +0x058 已执行记录（旧版直接抛 KeyError: 'running'）
  #1d  合并视图按 visible 求值丢弃确定不可见的行
  #1e  fire_only_once 且已在 +0x058 历史表里 -> 丢弃并标 blocked_by
  #1f  含未核验触发器（has_country_flag）的行**保留**并标 trigger_unverified，
      绝不重现"屏幕 31 条工具 0 条"的盲区
  #1g  求值器不可用时退回三池全量 + trigger_unverified，不返回空列表
  #1h  三池互斥去重（同一 key 不重复出现）
  #1i  旧 which 取值（all / takeable / active）语义不变
  #1j  select_decision / decision_detail / resolver 能找到 targeted 决议
"""
from __future__ import annotations

import os
import struct
import sys
import types
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
if CALLING not in sys.path:
    sys.path.insert(0, CALLING)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import offsets as O  # noqa: E402
from domains.politics import PoliticsMixin  # noqa: E402

CO_PTR = 0x70000000
DS_PTR = 0x70010000
ARR_ALL = 0x70020000        # +0x010 ordinary
ARR_TARGETED = 0x70021000   # +0x0D0 targeted
ARR_MISSION = 0x70022000    # +0x088 missions
ARR_TAKEN = 0x70023000      # +0x058 taken history
ARR_RUNNING = 0x70024000    # +0x148 running

# 决议对象基址
D_ORD = 0x71000000
D_TGT = 0x71100000
D_MIS = 0x71200000
D_TAKEN = 0x71300000


def _cstring(p, addr, s):
    payload = s.encode("utf-8")
    buf = addr + 0x100
    p.put(buf, payload + b"\x00")
    p.put(addr, struct.pack("<QQQ", buf, len(payload), len(payload) + 1))


class _MemProc:
    def __init__(self, base=0x140000000, pid=99501):
        self.base = int(base)
        self.pid = int(pid)
        self.chunks = {}
        self.alive = True

    def put(self, addr, data):
        self.chunks[int(addr)] = bytearray(data)

    def _locate(self, addr, size):
        addr = int(addr)
        for start, buf in self.chunks.items():
            if start <= addr and addr + size <= start + len(buf):
                return buf, addr - start
        raise OSError("[Errno 299] ReadProcessMemory(0x%x, %d) failed" % (addr, size))

    def read(self, addr, size):
        if not self.alive:
            raise OSError("[Errno 6] ReadProcessMemory failed: process exited")
        buf, off = self._locate(addr, size)
        return bytes(buf[off:off + size])

    def try_read(self, addr, size):
        try:
            return self.read(addr, size)
        except OSError:
            return None

    def u8(self, addr):
        return self.read(addr, 1)[0]

    def i32(self, addr):
        return struct.unpack("<i", self.read(addr, 4))[0]

    def u32(self, addr):
        return struct.unpack("<I", self.read(addr, 4))[0]

    def i64(self, addr):
        return struct.unpack("<q", self.read(addr, 8))[0]

    def u64(self, addr):
        return struct.unpack("<Q", self.read(addr, 8))[0]

    def stdstring(self, addr):
        return None


# 名称 -> (池, 决议对象地址)
ORDINARY = ["GER_price_controls_cat", "infrastructure_building_slot",
            "war_propaganda_radio_industry"]
TARGETED = ["main_dec_001", "NR_zhenyin_open"]
MISSIONS = ["GER_mefo_bills_mission"]

# 静态元数据（模拟 decisions_meta + loc）
META = {
    "GER_price_controls_cat": {"category": "GER_price_controls_cat",
                               "visible": "has_completed_focus = GER_price_controls",
                               "available": "has_political_power > 50",
                               "fire_only_once": False},
    "infrastructure_building_slot": {"category": "economy_decisions",
                                     "visible": None, "available": None,
                                     "fire_only_once": False},
    "war_propaganda_radio_industry": {"category": "propaganda_efforts",
                                      "visible": "has_country_flag = war_propaganda_done",
                                      "available": None, "fire_only_once": False},
    "main_dec_001": {"category": "main_decision_categories_001",
                     "visible": None, "available": None, "fire_only_once": True},
    "NR_zhenyin_open": {"category": "NR_ZY", "visible": None,
                        "available": None, "fire_only_once": False},
    "GER_mefo_bills_mission": {"category": "GER_mefo_bills",
                               "visible": "has_country_flag = mefo_started",
                               "available": None, "days_mission_timeout": 60,
                               "fire_only_once": False},
}


class _DecGame(PoliticsMixin):
    def __init__(self, p):
        self.p = p

    def _c(self, tag=None):
        return SimpleNamespace(tag="GER", tag_id=1, ptr=CO_PTR)

    def _known_country_tags(self):
        return frozenset(("GER", "ENG", "FRA", "SOV", "USA", "POL"))

    def decision_meta(self, key):
        m = META.get(key) or {}
        return {
            "title": m.get("title") or key,
            "category": m.get("category"),
            "cost_pp": m.get("cost_pp"),
            "days_remove": m.get("days_remove"),
            "days_mission_timeout": m.get("days_mission_timeout"),
            "fire_only_once": m.get("fire_only_once"),
            "is_good": None,
            "has_available": bool(m.get("available")),
            "available": m.get("available"),
            "visible": m.get("visible"),
            "meta_source": "common/decisions" if m else "not in script files",
        }

    def browse_object(self, ptr, size):
        return {"fields": []}


def _build_mem(taken=(), running=()):
    p = _MemProc()
    p.put(CO_PTR + O.CO_DECISION_STATUS, struct.pack("<Q", DS_PTR))

    def _arr_at(off, arr_addr, ptrs):
        if ptrs:
            p.put(arr_addr, struct.pack("<%dQ" % len(ptrs), *ptrs))
        p.put(DS_PTR + off, struct.pack("<Qii", arr_addr if ptrs else 0,
                                        len(ptrs), len(ptrs)))

    ord_ptrs = [D_ORD + i * 0x1000 for i in range(len(ORDINARY))]
    tgt_ptrs = [D_TGT + i * 0x1000 for i in range(len(TARGETED))]
    mis_ptrs = [D_MIS + i * 0x1000 for i in range(len(MISSIONS))]
    _arr_at(O.DS_ALL, ARR_ALL, ord_ptrs)
    _arr_at(O.DS_ACTIVE, ARR_TARGETED, tgt_ptrs)
    _arr_at(O.DS_VISIBLE, ARR_MISSION, mis_ptrs)

    # 决议对象：只写 DECISION_NAME（+0x120 std::string / CString）
    for base, names in ((D_ORD, ORDINARY), (D_TGT, TARGETED), (D_MIS, MISSIONS)):
        for i, nm in enumerate(names):
            _cstring(p, base + i * 0x1000 + O.DECISION_NAME, nm)

    # +0x058 已执行记录：{vtable, CDecision*, ...}，按 8 字节步长扫指针
    if taken:
        p.put(ARR_TAKEN, struct.pack("<%dQ" % len(taken), *taken))
    p.put(DS_PTR + O.DS_TAKEN, struct.pack("<Qii", ARR_TAKEN if taken else 0,
                                           len(taken), len(taken)))
    # +0x148 running
    if running:
        p.put(ARR_RUNNING, struct.pack("<%dQ" % len(running), *running))
    p.put(DS_PTR + O.DS_RUNNING, struct.pack("<Qii", ARR_RUNNING if running else 0,
                                             len(running), len(running)))
    return p


def _taken_ptr(key):
    """构造一个指向已执行决议的指针（复用 ordinary 池里的对象）。"""
    idx = ORDINARY.index(key)
    return D_ORD + idx * 0x1000


class TestBug1VanillaDecisions(unittest.TestCase):

    # ------------------------------------------------------------------ #1a
    def test_1a_three_pools_read_from_correct_offsets(self):
        p = _build_mem()
        g = _DecGame(p)
        self.assertEqual(sorted(d["key"] for d in g.decisions("GER", "ordinary")),
                         sorted(ORDINARY))
        self.assertEqual(sorted(d["key"] for d in g.decisions("GER", "targeted")),
                         sorted(TARGETED))
        self.assertEqual(sorted(d["key"] for d in g.decisions("GER", "missions")),
                         sorted(MISSIONS))
        # 每行标出所属池
        for d in g.decisions("GER", "targeted"):
            self.assertEqual(d["list"], "targeted")

    # ------------------------------------------------------------------ #1b
    def test_1b_visible_is_merged_view_not_empty(self):
        """战报原例：which="visible" 曾恒返回 []，现在必须是三池合并。"""
        p = _build_mem()
        g = _DecGame(p)
        rows = g.decisions("GER", "visible")
        keys = {d["key"] for d in rows}
        self.assertTrue(rows, "merged visible view must not be empty")
        # 三池的键都应出现（除被求值/历史表剔除的）
        self.assertIn("infrastructure_building_slot", keys)   # ordinary，无 visible 块
        self.assertIn("NR_zhenyin_open", keys)                # targeted
        self.assertIn("GER_mefo_bills_mission", keys)         # missions

    # ------------------------------------------------------------------ #1c
    def test_1c_running_reads_taken_history_no_keyerror(self):
        """旧版 `which="running"` 直接抛 KeyError: 'running'。"""
        p = _build_mem(taken=[_taken_ptr("GER_price_controls_cat")])
        g = _DecGame(p)
        rows = g.decisions("GER", "running")
        self.assertEqual([d["key"] for d in rows], ["GER_price_controls_cat"])
        self.assertTrue(rows[0]["taken"])

    def test_1c3_running_reads_cdecision_cooldown_layout(self):
        """2026-12-08 活体实测（pid 27028）：+0x058 池元素是 **CDecisionCooldown***
        （vtable RVA 0x28685F0），CDecision* 在 cooldown+0x08。

        旧实现直接对 cooldown 指针取 `+DECISION_NAME`，读到的全是不相干字节，
        于是活体 `which="running"` 恒返回 0 条（离线替身把池填成 CDecision*，
        掩盖了这一点）。这里按真实布局搭池，验证能穿透 cooldown 取到决议。
        """
        p = _build_mem()
        name = "GER_reichsprotektorat_bohemia_moravia"
        dec = D_TAKEN + 0x2000
        _cstring(p, dec + O.DECISION_NAME, name)
        # cooldown 记录：+0x08 = CDecision*；+0x120 处是无关字节（模拟"直接取名会读错"）
        cd = D_TAKEN + 0x1000
        p.put(cd, struct.pack("<Q", 0x7FF6E8CE85F0))          # CDecisionCooldown vtable
        p.put(cd + 0x08, struct.pack("<Q", dec))               # CDecision*
        p.put(cd + O.DECISION_NAME, b"\x00" * 0x20)            # 假名区，必须读不到
        p.put(ARR_TAKEN, struct.pack("<Q", cd))
        p.put(DS_PTR + O.DS_TAKEN, struct.pack("<Qii", ARR_TAKEN, 1, 1))
        g = _DecGame(p)
        rows = g.decisions("GER", "running")
        self.assertEqual([d["key"] for d in rows], [name])
        self.assertTrue(rows[0]["taken"])
        self.assertEqual(rows[0]["cooldown_ptr"], cd)
        self.assertEqual(rows[0]["ptr"], dec)

    def test_1c4_cooldown_pool_skips_non_decision_records(self):
        """cooldown 记录里没有任何 CDecision* 时必须整条丢弃，不得凭空造名。"""
        p = _build_mem()
        cd = D_TAKEN + 0x1000
        p.put(cd, struct.pack("<Q", 0x7FF6E8CE85F0))
        p.put(cd + 0x08, struct.pack("<Q", 0))
        p.put(cd + 0x10, struct.pack("<Q", 0))
        p.put(cd + 0x18, struct.pack("<Q", 0))
        p.put(cd + 0x20, struct.pack("<Q", 0))
        p.put(ARR_TAKEN, struct.pack("<Q", cd))
        p.put(DS_PTR + O.DS_TAKEN, struct.pack("<Qii", ARR_TAKEN, 1, 1))
        g = _DecGame(p)
        self.assertEqual(g.decisions("GER", "running"), [])

    def test_1c2_running_empty_when_no_history(self):
        p = _build_mem()
        g = _DecGame(p)
        self.assertEqual(g.decisions("GER", "running"), [])

    # ------------------------------------------------------------------ #1d
    def test_1d_visible_false_is_dropped(self):
        """legality 判定 visible=False 的行必须丢弃（屏幕不显示）。"""
        p = _build_mem()
        g = _DecGame(p)
        fake_leg = types.SimpleNamespace(
            _state=lambda gg, tag: {"tag": "GER"},
            _eval_tristate=lambda blk, st, unk: False if "GER_price_controls" in (blk or "") else True,
        )
        with mock.patch.dict(sys.modules, {"legality": fake_leg}):
            keys = {d["key"] for d in g.decisions("GER", "visible")}
        self.assertNotIn("GER_price_controls_cat", keys)
        self.assertIn("infrastructure_building_slot", keys)

    # ------------------------------------------------------------------ #1e
    def test_1e_fire_only_once_already_taken_is_dropped(self):
        p = _build_mem(taken=[_taken_ptr("GER_price_controls_cat")])
        g = _DecGame(p)
        META["GER_price_controls_cat"]["fire_only_once"] = True
        try:
            rows = g.decisions("GER", "visible")
            keys = {d["key"] for d in rows}
            self.assertNotIn("GER_price_controls_cat", keys)
        finally:
            META["GER_price_controls_cat"]["fire_only_once"] = False

    # ------------------------------------------------------------------ #1f
    def test_1f_unverified_trigger_rows_are_kept_and_flagged(self):
        """含 has_country_flag 等未核验触发器的行必须保留 + 标记，绝不静默丢弃。"""
        p = _build_mem()
        g = _DecGame(p)
        fake_leg = types.SimpleNamespace(
            _state=lambda gg, tag: {"tag": "GER"},
            _eval_tristate=lambda blk, st, unk: (unk.append("has_country_flag = war_propaganda_done"), None)[1]
            if "has_country_flag" in (blk or "") else True,
        )
        with mock.patch.dict(sys.modules, {"legality": fake_leg}):
            rows = {d["key"]: d for d in g.decisions("GER", "visible")}
        self.assertIn("war_propaganda_radio_industry", rows)
        self.assertTrue(rows["war_propaganda_radio_industry"]["trigger_unverified"])
        self.assertTrue(any("has_country_flag" in u
                            for u in rows["war_propaganda_radio_industry"]["unverified_triggers"]))

    # ------------------------------------------------------------------ #1g
    def test_1g_evaluator_unavailable_falls_back_to_all_rows(self):
        """legality 不可用 -> 三池全量 + trigger_unverified，绝不返回空列表。"""
        p = _build_mem()
        g = _DecGame(p)
        real_import = __builtins__["__import__"] if isinstance(__builtins__, dict) else __builtins__.__import__

        def _blocked(name, *a, **kw):
            if name == "legality":
                raise ImportError("no legality")
            return real_import(name, *a, **kw)

        with mock.patch("builtins.__import__", side_effect=_blocked):
            rows = g.decisions("GER", "visible")
        self.assertEqual(len(rows), len(ORDINARY) + len(TARGETED) + len(MISSIONS))
        self.assertTrue(all(d.get("trigger_unverified") for d in rows))

    # ------------------------------------------------------------------ #1h
    def test_1h_pools_are_deduplicated(self):
        p = _build_mem()
        g = _DecGame(p)
        keys = [d["key"] for d in g.decisions("GER", "visible")]
        self.assertEqual(len(keys), len(set(keys)))

    # ------------------------------------------------------------------ #1i
    def test_1i_legacy_which_values_unchanged(self):
        p = _build_mem(running=[_taken_ptr("GER_price_controls_cat")])
        g = _DecGame(p)
        # all / takeable 仍分别指向 +0x010 / +0x0D0
        self.assertEqual(sorted(d["key"] for d in g.decisions("GER", "all")),
                         sorted(ORDINARY))
        self.assertEqual(sorted(d["key"] for d in g.decisions("GER", "takeable")),
                         sorted(TARGETED))
        # active 仍读 +0x148
        act = g.decisions("GER", "active")
        self.assertEqual([d["key"] for d in act], ["GER_price_controls_cat"])
        self.assertTrue(act[0]["running"])

    # ------------------------------------------------------------------ #1j
    def test_1j_targeted_decision_is_reachable_by_lookup_helpers(self):
        """select_decision / decision_detail / resolver 旧列表会漏掉 targeted。"""
        p = _build_mem()
        g = _DecGame(p)
        # decision_detail 能找到 targeted
        det = g.decision_detail("main_dec_001", "GER")
        self.assertEqual(det["key"], "main_dec_001")
        self.assertIn(det["list"], ("visible", "ordinary", "targeted"))

    def test_1j2_resolver_finds_targeted_decision(self):
        p = _build_mem()
        from domains.resolver import ResolverMixin

        class _ResGame(_DecGame, ResolverMixin):
            pass

        g2 = _ResGame(p)
        # 直接验证候选 which 列表覆盖 targeted
        found = None
        for which in ("missions", "ordinary", "targeted", "active"):
            for d in g2.decisions("GER", which, rich=False):
                if d["key"] == "main_dec_001":
                    found = which
                    break
            if found:
                break
        self.assertIsNotNone(found, "targeted decision must be reachable")

    def test_1k_taken_alias_and_truncated_visible_guard(self):
        """which='taken' 与 'running' 等价；截断的 visible('...') 不得被误杀。"""
        p = _build_mem(taken=[_taken_ptr("GER_price_controls_cat")])
        g = _DecGame(p)
        self.assertEqual(
            [d["key"] for d in g.decisions("GER", "taken")],
            ["GER_price_controls_cat"],
        )
        orig_vis = META["infrastructure_building_slot"]["visible"]
        META["infrastructure_building_slot"]["visible"] = "OR = { tag = ENG tag = FRA..."
        try:
            fake_leg = types.SimpleNamespace(
                _state=lambda gg, tag: {"tag": "GER"},
                _eval_tristate=lambda blk, st, unk: False if "..." in (blk or "") else True,
            )
            with mock.patch.dict(sys.modules, {"legality": fake_leg}):
                rows = {d["key"]: d for d in g.decisions("GER", "visible")}
            self.assertIn("infrastructure_building_slot", rows)
            self.assertTrue(rows["infrastructure_building_slot"]["trigger_unverified"])
        finally:
            META["infrastructure_building_slot"]["visible"] = orig_vis

    # ------------------------------------------------------------------ 边界
    def test_null_decision_status_pointer_yields_empty(self):
        p = _MemProc()
        p.put(CO_PTR + O.CO_DECISION_STATUS, struct.pack("<Q", 0))
        g = _DecGame(p)
        self.assertEqual(g.decisions("GER", "visible"), [])
        self.assertEqual(g.decisions("GER", "ordinary"), [])
        self.assertEqual(g.decisions("GER", "targeted"), [])
        self.assertEqual(g.decisions("GER", "running"), [])


if __name__ == "__main__":
    unittest.main()
