# -*- coding: utf-8 -*-
"""CResourceManager 实时可用/消耗/真实缺额账本单元测试。"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
if CALLING not in sys.path:
    sys.path.insert(0, CALLING)

import _resource_balance as rb  # noqa: E402
import offsets as O  # noqa: E402
import offsets_win as ow  # noqa: E402


class _FakeProc:
    def __init__(self, values):
        self._v = values

    def i64(self, addr):
        return self._v[addr]


class TestResourceBalance(unittest.TestCase):
    def test_read_resource_ledger_reports_shortages(self):
        names = ("oil", "aluminium", "rubber", "tungsten", "steel", "chromium", "coal")
        fixed = int(O.FIXED)
        stride = int(ow.RES_STRIDE)
        base = 0x10000
        imp = [0.0, 10.14, 56.0, 0.0, 43.14, 40.0, 0.0]
        avail = [207.0, 82.14, 56.0, 57.0, 254.14, 40.0, 222.0]
        cons = [0.0, -107.0, -55.0, -45.0, -248.0, -40.0, -214.0]
        mem = {}
        for i in range(7):
            d = i * stride
            mem[base + ow.RES_IMPORTS_ARRAY + d] = int(round(imp[i] * fixed))
            mem[base + ow.RES_AVAILABLE_ARRAY + d] = int(round(avail[i] * fixed))
            mem[base + ow.RES_CONSUMPTION_ARRAY + d] = int(round(cons[i] * fixed))
        ledger = rb.read_resource_ledger(_FakeProc(mem), base, names)
        self.assertIsNotNone(ledger)
        self.assertEqual(ledger["consumption"]["oil"], 0.0)
        self.assertEqual(ledger["balance"]["aluminium"], -24.86)
        self.assertEqual(ledger["shortages"], {"aluminium": -24.86})
        self.assertTrue(ledger["has_shortage"])
        self.assertEqual(ledger["balance_source"], "engine_resource_manager")

    def test_read_resource_ledger_rejects_positive_consumption(self):
        names = ("oil", "aluminium", "rubber", "tungsten", "steel", "chromium", "coal")
        fixed = int(O.FIXED)
        stride = int(ow.RES_STRIDE)
        base = 0x10000
        mem = {}
        for i in range(7):
            d = i * stride
            mem[base + ow.RES_IMPORTS_ARRAY + d] = 0
            mem[base + ow.RES_AVAILABLE_ARRAY + d] = 100 * fixed
            mem[base + ow.RES_CONSUMPTION_ARRAY + d] = 50 * fixed
        self.assertIsNone(rb.read_resource_ledger(_FakeProc(mem), base, names))

    def test_resources_include_trade_and_include_ledger_contract(self):
        from types import SimpleNamespace
        from calling.domains._eco_factories import EconomyFactoriesMixin

        fixed = int(O.FIXED)
        stride = int(ow.RES_STRIDE)
        res_ptr = 0x20000
        mem = {}
        for i in range(7):
            d = i * stride
            mem[res_ptr + ow.RES_ARRAY + d] = (10 + i) * fixed
            mem[res_ptr + ow.RES_IMPORTS_ARRAY + d] = 8 * fixed
            mem[res_ptr + ow.RES_AVAILABLE_ARRAY + d] = (18 + i) * fixed
            mem[res_ptr + ow.RES_CONSUMPTION_ARRAY + d] = -(25 * fixed if i == 1 else 5 * fixed)

        class _Proc:
            def u64(self, a):
                return res_ptr

            def i64(self, a):
                return mem[a]

        class _DummyEco(EconomyFactoriesMixin):
            def __init__(self):
                self.p = _Proc()

            def _c(self, tag):
                return SimpleNamespace(ptr=0x1000)

        eco = _DummyEco()
        # 1) include_trade=False 且未传 include_ledger -> 仅纯本土产值，不混入含贸易 ledger
        dom_only = eco.resources("USA", include_trade=False)
        self.assertNotIn("balance_source", dom_only)
        self.assertNotIn("shortages", dom_only)
        self.assertEqual(dom_only["aluminium"], 11.0)
        self.assertEqual(dom_only["production"]["aluminium"], 11.0)

        # 2) include_trade=False, include_ledger=True -> 跳过全图贸易扫描，但附带引擎实时账本
        with_ledger = eco.resources("USA", include_trade=False, include_ledger=True)
        self.assertEqual(with_ledger["balance_source"], "engine_resource_manager")
        self.assertEqual(with_ledger["shortages"], {"aluminium": -6.0})
        self.assertFalse(with_ledger["trade_included"])
        self.assertEqual(with_ledger["aluminium"], 11.0)
        self.assertEqual(with_ledger["available"]["aluminium"], 19.0)


if __name__ == "__main__":
    unittest.main()
