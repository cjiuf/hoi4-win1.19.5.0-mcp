# -*- coding: utf-8 -*-
"""CDeployAirWingCommand 新建空军联队布局与前置校验单元测试。"""
import os
import sys
import unittest
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
if CALLING not in sys.path:
    sys.path.insert(0, CALLING)

import _air_deploy as ad  # noqa: E402
import offsets_win as ow  # noqa: E402


class _FakeGame:
    def _c(self, tag):
        return SimpleNamespace(tag=tag or "USA", tag_id=68)

    def airbases(self, tag):
        return {
            "airbases": [
                {"state_id": 358, "packed_handle": 0x11900000041, "free_capacity": 1930, "wing_count": 2},
            ]
        }

    def equipment_stockpile(self, tag):
        return {
            "stockpile": [
                {"equipment": "small_plane_airframe_2", "variant_ptr": "0x1c728763120", "count": 865.0},
            ]
        }


class TestAirDeploy(unittest.TestCase):
    def test_build_deploy_fields_layout_and_guard(self):
        fields = ad.build_deploy_fields(
            0x140000000,
            tag_id=68,
            exile_tag_id=0,
            airbase_handle=0x11900000041,
            req_totals_ptr=0x55540000,
            req_variants_ptr=0x55550000,
            req_vt_rva=ow.AIR_VT_DEPLOY_EQ_REQ,
            alloc_rva=ow.G_DEFAULT_ALLOC,
        )
        fmap = {off: (fmt, val) for off, fmt, val in fields}
        self.assertEqual(fmap[0x28], ("<i", 68))
        self.assertEqual(fmap[0x2C], ("<i", 0))
        self.assertEqual(fmap[0x30], ("<Q", 0x11900000041))
        self.assertEqual(fmap[0x38], ("<Q", 0x140000000 + ow.AIR_VT_DEPLOY_EQ_REQ))
        self.assertEqual(fmap[0x40], ("<Q", 0x55540000))
        self.assertEqual(fmap[0x58], ("<Q", 0x55550000))
        self.assertEqual(fmap[0x78], ("<B", 1))
        with self.assertRaises(ValueError):
            ad.build_deploy_fields(
                0x140000000, tag_id=68, airbase_handle=0x11900000041,
                req_totals_ptr=0, req_variants_ptr=0x55550000,
                req_vt_rva=ow.AIR_VT_DEPLOY_EQ_REQ, alloc_rva=ow.G_DEFAULT_ALLOC,
            )

    def test_deploy_air_wing_dry_run_and_validation(self):
        g = _FakeGame()
        ok = ad.deploy_air_wing(g, "USA", state_id=358, equipment="small_plane_airframe_2", amount=100, dry_run=True)
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["airbase_handle"], "0x11900000041")
        self.assertEqual(ok["variant_ptr"], "0x1c728763120")

        low = ad.deploy_air_wing(g, "USA", state_id=358, equipment="small_plane_airframe_2", amount=2000, dry_run=True)
        self.assertFalse(low["ok"])
        self.assertEqual(low["blocked_by"], "airbase_full")

        no_eq = ad.deploy_air_wing(g, "USA", state_id=358, equipment="small_plane_airframe_2", amount=900, dry_run=True)
        self.assertFalse(no_eq["ok"])
        self.assertEqual(no_eq["blocked_by"], "invalid_variant")

    def test_live_memory_free_on_reject_vs_enqueued(self):
        class _LiveGame(_FakeGame):
            def __init__(self, can_ok):
                self._inj = object()
                self._can_ok = can_ok
                self._deployed = False
                self._buf = {}
                self.p = SimpleNamespace(
                    base=0x140000000,
                    write=lambda a, b: self._buf.__setitem__(a, bytes(b)),
                    u64=lambda a: 0,
                    read=lambda a, n: b"\x00" * n,
                )

            def airbases(self, tag):
                cnt = 3 if self._deployed else 2
                return {"airbases": [{"state_id": 358, "packed_handle": 0x11900000041, "free_capacity": 1930, "wing_count": cnt, "current_planes": cnt * 100}]}

            def call(self, addr, args, **kw):
                return 1 if self._can_ok else 0

        class _FakeCW:
            def __init__(self, game):
                self.game = game
                self._next = 0x600000
                self.freed = []

            def alloc(self, g, sz):
                a = self._next
                self._next += 0x100
                return a

            def build_by_vt(self, g, vt, sz, fields):
                return self.alloc(g, sz)

            def post_drained(self, g, cmd, seconds=2.0):
                self.game._deployed = True
                return {"posted": 1, "drained": True}

            def free(self, g, ptr):
                self.freed.append(ptr)

        # CanExecute=False: 必须释放 err_buf + cmd + variants_buf + totals_buf 共 4 块
        g_rej = _LiveGame(can_ok=False)
        cw_rej = _FakeCW(g_rej)
        rej = ad.deploy_air_wing(g_rej, "USA", state_id=358, equipment="small_plane_airframe_2", amount=100, cmdwin_mod=cw_rej)
        self.assertFalse(rej["ok"])
        self.assertEqual(len(cw_rej.freed), 4)

        # 正常入队: 仅释放 err_buf（1 块），严禁释放已入队 cmd 与子数组防 UAF
        g_ok = _LiveGame(can_ok=True)
        cw_ok = _FakeCW(g_ok)
        ok = ad.deploy_air_wing(g_ok, "USA", state_id=358, equipment="small_plane_airframe_2", amount=100, cmdwin_mod=cw_ok)
        self.assertTrue(ok["ok"])
        self.assertEqual(len(cw_ok.freed), 1)


if __name__ == "__main__":
    unittest.main()
