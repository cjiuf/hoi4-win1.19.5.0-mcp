# -*- coding: utf-8 -*-
"""1939 第三阶段实测第四节 Bug#4 / Bug#5 纯离线零注入回归测试。

Bug#4 —— `g.resources()` 未计入贸易进口净额：
  实机证据：YUG 进口 28 铬、INS 进口 16 橡胶后屏幕红矿已消除，但 `g.resources("GER")`
  仍只返回 `{'chromium': 13.0, 'rubber': 13.0}`（纯本土基础产值）。
  覆盖：
   #4a 净额 = 本土产值 + 进口 - 出口，7 个资源键全部算对
   #4b `production` 保留纯本土产值，`imports`/`exports`/`trade_included` 一并透出
   #4c include_trade=False 严格保持旧行为（只有 7 个资源键 + production）
   #4d 贸易扫描失败（trade_win 不可导入 / country_trades 抛异常）-> 降级为本土产值，
       trade_included=False，绝不抛异常
   #4e 无进口无出口时净额 == 本土产值
   #4f resources 指针为空 -> 返回 {}（旧契约）

Bug#5 —— `totaler_krieg_economy` 在和平期虚报 available=true：
  脚本真值（common/ideas/_economic.txt）：
      available = { has_completed_focus = GER_totaler_krieg
                    has_war_with_major = yes
                    has_war_support > 0.8
                    any_enemy_country = { ic_ratio = { tag = ROOT ratio > 0.5 } } }
  而 `_LAW_GATE` 旧元组 need_war=False，和平期照样放行。
  覆盖：
   #5a 和平期（未开战）-> _idea_block_reason 给出 "needs a war" 理由，recommended_ideas 拒绝
   #5b 只与次要国家交战（非 major）-> 仍拒绝，理由点名 has_war_with_major
   #5c 与主要国家交战 -> 通过战争门禁
   #5d 读不到主要国家集合 -> 保守拒绝（不虚报 available）
   #5e 门禁表与脚本逐条一致：extensive_conscription / limited_exports 也已修正
   #5f 战支严格大于门禁保持不变（ws == 0.80 仍拒绝）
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
from domains.economy import EconomyMixin  # noqa: E402
from domains.politics import PoliticsMixin  # noqa: E402

CO_PTR = 0x70000000
RES_PTR = 0x70010000


class _MemProc:
    """轻量内存模拟器（严格模拟 ReadProcessMemory 不可读异常）。"""

    def __init__(self, base=0x140000000, pid=99401):
        self.base = int(base)
        self.pid = int(pid)
        self.chunks = {}
        self.alive = True

    def put(self, addr, data: bytes):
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


class _ResGame(EconomyMixin):
    def __init__(self, p, res_ptr=RES_PTR):
        self.p = p
        self._res_ptr = res_ptr

    def _c(self, tag=None):
        return SimpleNamespace(tag="GER", tag_id=1, ptr=CO_PTR)


def _build_res_mem(production):
    """production: {resource_name: float} -> CCountryResources+RES_ARRAY 7 个 int64。"""
    names = ["oil", "aluminium", "rubber", "tungsten", "steel", "chromium", "coal"]
    p = _MemProc()
    p.put(CO_PTR + O.CO_RESOURCES, struct.pack("<Q", RES_PTR))
    for i, nm in enumerate(names):
        val = int(round(float(production.get(nm, 0.0)) * O.FIXED))
        p.put(RES_PTR + O.RES_ARRAY + i * O.RES_STRIDE, struct.pack("<q", val))
    return p


def _fake_trade_win(imports=None, exports=None, raise_on=None):
    def _ct(g, tag=None, with_imports=True):
        if raise_on:
            raise raise_on
        return {"exports": list(exports or []), "imports": list(imports or []),
                "scanned_countries": 3}
    return types.SimpleNamespace(country_trades=_ct, RESOURCE_NAMES=[
        "oil", "aluminium", "rubber", "tungsten", "steel", "chromium", "coal"])


# ======================================================================== Bug#4
class TestBug4ResourcesTradeNet(unittest.TestCase):

    def test_4a_net_equals_production_plus_imports_minus_exports(self):
        """战报原例：铬本土 13 + YUG 进口 28 = 41；橡胶本土 13 + INS 进口 16 = 29。"""
        p = _build_res_mem({"chromium": 13.0, "rubber": 13.0, "steel": 40.0})
        g = _ResGame(p)
        tw = _fake_trade_win(
            imports=[{"resource": "chromium", "from": "YUG", "amount": 28.0},
                     {"resource": "rubber", "from": "INS", "amount": 16.0}],
            exports=[{"resource": "steel", "to": "ITA", "amount": 5.0}],
        )
        with mock.patch.dict(sys.modules, {"trade_win": tw}):
            r = g.resources("GER")

        self.assertTrue(r["trade_included"])
        self.assertEqual(r["chromium"], 41.0)      # 13 + 28
        self.assertEqual(r["rubber"], 29.0)        # 13 + 16
        self.assertEqual(r["steel"], 35.0)         # 40 - 5
        self.assertEqual(r["oil"], 0.0)            # 无本土无贸易
        # 旧实现会返回 13.0 / 13.0 / 40.0 —— 断言它确实被改掉了
        self.assertNotEqual(r["chromium"], 13.0)

    def test_4b_production_imports_exports_breakdown_exposed(self):
        p = _build_res_mem({"chromium": 13.0, "rubber": 13.0})
        g = _ResGame(p)
        tw = _fake_trade_win(
            imports=[{"resource": "chromium", "from": "YUG", "amount": 28.0},
                     {"resource": "chromium", "from": "TUR", "amount": 4.0}],
        )
        with mock.patch.dict(sys.modules, {"trade_win": tw}):
            r = g.resources("GER")

        self.assertEqual(r["production"]["chromium"], 13.0)
        self.assertEqual(r["production"]["rubber"], 13.0)
        self.assertEqual(r["imports"]["chromium"], 32.0)   # 同资源多来源累加
        self.assertEqual(r["exports"], {})
        self.assertIn("trade_note", r)

    def test_4c_include_trade_false_keeps_legacy_behaviour(self):
        p = _build_res_mem({"chromium": 13.0, "rubber": 13.0})
        g = _ResGame(p)
        tw = _fake_trade_win(imports=[{"resource": "chromium", "amount": 28.0}])
        with mock.patch.dict(sys.modules, {"trade_win": tw}):
            r = g.resources("GER", include_trade=False)

        self.assertFalse(r["trade_included"])
        self.assertEqual(r["chromium"], 13.0)
        self.assertEqual(r["production"]["chromium"], 13.0)
        self.assertEqual(r["imports"], {})

    def test_4d_trade_scan_failure_degrades_without_raising(self):
        """trade_win 不可导入 / country_trades 抛异常 -> 纯本土产值 + trade_included=False。"""
        p = _build_res_mem({"chromium": 13.0})
        g = _ResGame(p)

        # 情形 1：country_trades 抛异常
        tw_boom = _fake_trade_win(raise_on=RuntimeError("book unreadable"))
        with mock.patch.dict(sys.modules, {"trade_win": tw_boom}):
            r1 = g.resources("GER")
        self.assertFalse(r1["trade_included"])
        self.assertEqual(r1["chromium"], 13.0)

        # 情形 2：trade_win 整个模块导入失败
        real_import = __builtins__["__import__"] if isinstance(__builtins__, dict) else __builtins__.__import__

        def _blocked(name, *a, **kw):
            if name == "trade_win":
                raise ImportError("no trade_win")
            return real_import(name, *a, **kw)

        with mock.patch("builtins.__import__", side_effect=_blocked):
            r2 = g.resources("GER")
        self.assertFalse(r2["trade_included"])
        self.assertEqual(r2["chromium"], 13.0)

    def test_4e_no_trade_means_net_equals_production(self):
        p = _build_res_mem({"steel": 40.0, "coal": 12.0})
        g = _ResGame(p)
        with mock.patch.dict(sys.modules, {"trade_win": _fake_trade_win()}):
            r = g.resources("GER")
        self.assertTrue(r["trade_included"])
        self.assertEqual(r["steel"], 40.0)
        self.assertEqual(r["coal"], 12.0)

    def test_4f_null_resources_pointer_returns_empty(self):
        p = _MemProc()
        p.put(CO_PTR + O.CO_RESOURCES, struct.pack("<Q", 0))
        g = _ResGame(p, res_ptr=0)
        self.assertEqual(g.resources("GER"), {})

    def test_4g_resource_keys_stay_numeric_for_legacy_callers(self):
        """7 个资源键必须仍是 float —— housekeep/trade_win/turnengine 都按数值读。"""
        p = _build_res_mem({"steel": 40.0})
        g = _ResGame(p)
        with mock.patch.dict(sys.modules, {"trade_win": _fake_trade_win()}):
            r = g.resources("GER")
        for nm in ("oil", "aluminium", "rubber", "tungsten", "steel", "chromium", "coal"):
            self.assertIsInstance(r[nm], float, nm)


# ======================================================================== Bug#5
class _FakeCountry:
    tag = "GER"

    def __init__(self, pp=500, ws=0.967):
        self.political_power = pp
        self._ws = ws

    def summary(self):
        return {"political_power": self.political_power, "war_support": self._ws}


class _LawGame(PoliticsMixin):
    """只实现 _idea_block_reason / recommended_ideas 所需最小子集。"""

    def __init__(self, ws=0.967, pp=500, enemies=(), majors=()):
        self._co = _FakeCountry(pp=pp, ws=ws)
        self._enemies = list(enemies)
        self._majors = list(majors)

    def _c(self, tag=None):
        return self._co

    def politics(self, tag=None):
        return {"political_power": self._co.political_power,
                "active_ideas": ["war_economy"]}

    def _idea_entries(self, tag=None, which="all"):
        if which == "active":
            return [{"key": "war_economy", "category": "economy"}]
        return [{"key": "totaler_krieg_economy", "category": "economy", "ptr": 0x1111},
                {"key": "war_economy", "category": "economy", "ptr": 0x2222}]

    def _active_idea_in_category(self, category, tag=None):
        return {"key": "war_economy", "category": category, "ptr": 0x2222}

    def _at_war_with_major(self, tag=None):
        if not self._enemies:
            return False
        if not self._majors:
            return None
        return bool({str(e).upper() for e in self._enemies}
                    & {str(m).upper() for m in self._majors})


class TestBug5TotalerKriegWarGate(unittest.TestCase):

    def test_5a_peacetime_is_rejected(self):
        """和平期：旧实现 need_war=False 会放行；现在必须给出理由。"""
        g = _LawGame(ws=0.967, pp=500, enemies=())
        reason = g._idea_block_reason("totaler_krieg_economy", g._co, "GER", at_war=False)
        self.assertIsNotNone(reason)
        self.assertIn("needs a war", reason)

    def test_5b_war_with_minor_only_still_rejected(self):
        """只与次要国家交战（如 POL）不满足 has_war_with_major = yes。"""
        g = _LawGame(ws=0.967, pp=500, enemies=["POL"], majors=["ENG", "FRA", "SOV", "USA"])
        reason = g._idea_block_reason("totaler_krieg_economy", g._co, "GER", at_war=True)
        self.assertIsNotNone(reason)
        self.assertIn("MAJOR", reason)

    def test_5c_war_with_major_passes_war_gate(self):
        g = _LawGame(ws=0.967, pp=500, enemies=["ENG"], majors=["ENG", "FRA", "SOV", "USA"])
        reason = g._idea_block_reason("totaler_krieg_economy", g._co, "GER", at_war=True)
        # 战支 0.967 > 0.80 且 PP 500 >= 150 -> 战争门禁不再是阻碍
        self.assertIsNone(reason)

    def test_5d_unreadable_major_set_is_conservatively_rejected(self):
        """读不到主要国家集合时绝不能虚报 available（战报里就是这么误导 agent 的）。"""
        g = _LawGame(ws=0.967, pp=500, enemies=["ENG"], majors=())
        reason = g._idea_block_reason("totaler_krieg_economy", g._co, "GER", at_war=True)
        self.assertIsNotNone(reason)
        self.assertIn("MAJOR", reason)

    def test_5e_gate_table_matches_scripts(self):
        """门禁表与 common/ideas 脚本逐条一致（2026-12-08 修正的 3 项）。"""
        gate = PoliticsMixin._LAW_GATE
        # totaler_krieg_economy：脚本 has_war_with_major = yes
        self.assertTrue(gate["totaler_krieg_economy"][1], "totaler_krieg must require war")
        self.assertIn("totaler_krieg_economy", PoliticsMixin._LAWS_NEED_WAR_WITH_MAJOR)
        # extensive_conscription：非法西斯/共产主义需 has_war
        self.assertTrue(gate["extensive_conscription"][3], "extensive_conscription non_auto_war")
        self.assertTrue(gate["extensive_conscription"][2], "extensive_conscription strict >")
        # limited_exports：民主国家需 has_war
        self.assertTrue(gate["limited_exports"][3], "limited_exports non_auto_war")
        # 未被本次改动触及的条目保持原值
        self.assertEqual(gate["war_economy"], (0.50, False, True, True))
        self.assertEqual(gate["tot_economic_mobilisation"], (0.80, True, True, False))
        self.assertEqual(gate["civilian_economy"], (0.0, False, False, False))

    def test_5f_strict_greater_war_support_still_enforced(self):
        """ws == 0.80 不通过（脚本是 > 0.8，严格大于）。"""
        g = _LawGame(ws=0.80, pp=500, enemies=["ENG"], majors=["ENG"])
        reason = g._idea_block_reason("totaler_krieg_economy", g._co, "GER", at_war=True)
        self.assertIsNotNone(reason)
        self.assertIn("strictly greater", reason)

    def test_5g_recommended_ideas_blocks_totaler_krieg_in_peace(self):
        g = _LawGame(ws=0.967, pp=500, enemies=())
        import combat as _cb
        import advisors as _adv
        with mock.patch.object(_cb, "at_war", return_value=False), \
             mock.patch.object(_adv, "load_ideas_catalog", return_value={
                 "totaler_krieg_economy": {"slot": "economy", "is_law": True, "cost": 150},
                 "war_economy": {"slot": "economy", "is_law": True, "cost": 150},
             }), \
             mock.patch.object(_adv, "load_advisors", return_value=[]), \
             mock.patch.object(_LawGame, "active_character_advisors",
                               return_value={"active": [], "slots": {}, "source": "memory_zero_inject"}):
            res = g.recommended_ideas("GER")
        ids = [i["id"] for i in res["ideas"]]
        blocked = {b["id"]: b["why"] for b in res["blocked"]}
        self.assertNotIn("totaler_krieg_economy", ids)
        self.assertIn("totaler_krieg_economy", blocked)
        self.assertIn("war", blocked["totaler_krieg_economy"].lower())

    def test_4e_mcp_resources_all_zero_warning_still_fires_with_trade_metadata(self):
        """7 种资源全 0 时，即使带 production/trade_included 元数据也必须触发 warning。"""
        import importlib.util
        mcp_dir = os.path.join(ROOT, "mcp")
        if mcp_dir not in sys.path:
            sys.path.insert(0, mcp_dir)
        srv = sys.modules.get("server")
        if srv is None:
            spec = importlib.util.spec_from_file_location("server", os.path.join(mcp_dir, "server.py"))
            srv = importlib.util.module_from_spec(spec)
            sys.modules["server"] = srv
            spec.loader.exec_module(srv)
        zero_payload = {
            "oil": 0.0, "aluminium": 0.0, "rubber": 0.0, "tungsten": 0.0,
            "steel": 0.0, "chromium": 0.0, "coal": 0.0,
            "production": {"oil": 0.0}, "imports": {}, "exports": {},
            "trade_included": True, "trade_note": "net",
        }
        fake_g = types.SimpleNamespace(resources=lambda tag=None, include_trade=True: zero_payload)
        with mock.patch.object(srv, "game", return_value=fake_g):
            out = srv.HANDLERS["hoi4_resources"]({})
        self.assertIn("warning", out)


if __name__ == "__main__":
    unittest.main()
