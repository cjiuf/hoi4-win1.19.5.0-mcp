# -*- coding: utf-8 -*-
"""集团军防御线与区域防卫 4 个原生命令封装单元测试（含实发堆释放与回读验真）。"""
import os
import struct
import sys
import unittest
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
if CALLING not in sys.path:
    sys.path.insert(0, CALLING)

import _defense_orders as do  # noqa: E402
import game as game_mod  # noqa: E402


class _FakeGame:
    def __init__(self, can_ok=True, handle=None):
        self._inj = object()
        self._can_ok = can_ok
        self._handle = [53, 480] if handle is None else handle
        self._orders_cnt = 1
        self._mem = {}
        self._order_ptr = 0x90000
        self._states_buf = 0x91000
        self.p = SimpleNamespace(
            base=0x140000000,
            write=self._write,
            read=self._read,
        )
        # 预填区域防卫订单内存：states=[378, 385], flags=0x1D
        self._set_order_mem([378, 385], 0x1D)

    def _write(self, addr, blob):
        for i, b in enumerate(blob):
            self._mem[addr + i] = b

    def _read(self, addr, n):
        return bytes(self._mem.get(addr + i, 0) for i in range(n))

    def _set_order_mem(self, states, flags):
        self._write(self._states_buf, struct.pack("<%di" % len(states), *states) if states else b"")
        self._write(self._order_ptr + 0xE0, struct.pack("<Qii", self._states_buf, max(4, len(states)), len(states)))
        self._write(self._order_ptr + 0xF8, struct.pack("<I", flags))

    def _c(self, tag):
        return SimpleNamespace(tag=tag or "USA", tag_id=68)

    def order_groups(self, tag):
        return {
            "groups": [
                {
                    "name": "第1集团军",
                    "ptr": "0x10000",
                    "handle": self._handle,
                    "divisions": 24,
                    "orders": self._orders_cnt,
                },
            ]
        }

    def orders(self, og):
        return [{"id": 1, "ptr": hex(self._order_ptr), "type": 5}]

    def call(self, addr, args, **kw):
        return 1 if self._can_ok else 0


class _FakeCmdWin:
    def __init__(self, game, post_ok=True, on_post=None):
        self.game = game
        self.post_ok = post_ok
        self.on_post = on_post
        self._next = 0x500000
        self.freed = []
        self.built = []

    def alloc(self, g, size):
        addr = self._next
        self._next += 0x100
        return addr

    def build_by_vt(self, g, vt, size, fields):
        ptr = self.alloc(g, size)
        self.built.append((vt, size, list(fields)))
        return ptr

    def post_drained(self, g, cmd, seconds=2.0):
        if self.post_ok and callable(self.on_post):
            self.on_post()
        return {"posted": 1 if self.post_ok else 0, "drained": self.post_ok}

    def free(self, g, ptr):
        self.freed.append(ptr)


class TestDefenseOrders(unittest.TestCase):
    def test_field_builders_and_guards(self):
        fb = do.build_fallback_fields(
            orders_group_handle=0x1E000000035,
            div_ptr=0, div_cnt=0,
            prov_ptr=0x50000, prov_cnt=3,
            alloc_ptr=0x140001000,
        )
        fmap = {off: (fmt, val) for off, fmt, val in fb}
        self.assertEqual(fmap[0x28], ("<Q", 0x1E000000035))
        self.assertEqual(fmap[0x48], ("<Q", 0x50000))
        self.assertEqual(fmap[0x50], ("<i", 3))
        self.assertEqual(fmap[0x54], ("<i", 3))
        with self.assertRaises(ValueError):
            do.build_fallback_fields(
                orders_group_handle=0x1E000000035, div_ptr=0, div_cnt=0,
                prov_ptr=0, prov_cnt=0, alloc_ptr=0x140001000,
            )

        ad = do.build_create_area_defense_fields(
            orders_group_handle=0x1E000000035, state_ptr=0x60000, state_cnt=2,
            alloc_ptr=0x140001000, flags=0x1F,
        )
        amap = {off: (fmt, val) for off, fmt, val in ad}
        self.assertEqual(amap[0x48], ("<I", 0x1F))
        with self.assertRaises(ValueError):
            do.build_create_area_defense_fields(
                orders_group_handle=0, state_ptr=0x60000, state_cnt=1, alloc_ptr=0, flags=0,
            )
        with self.assertRaises(ValueError):
            do.build_create_area_defense_fields(
                orders_group_handle=0x1E000000035, state_ptr=0, state_cnt=0, alloc_ptr=0, flags=0x1F,
            )

    def test_dry_run_handle_list_mode_and_input_validation(self):
        g = _FakeGame()
        # [53, 480] 列表句柄必须可正常解析（不再抛 ValueError）
        r_fb = do.create_fallback_line(g, [53, 480], [10265, 12068], division_handles=[[51, 9]], dry_run=True)
        self.assertTrue(r_fb["ok"])
        self.assertEqual(r_fb["orders_group_handle"], "0x1e000000035")
        self.assertEqual(r_fb["division_count"], 1)
        self.assertFalse(do.create_fallback_line(g, "第1集团军", [], dry_run=True)["ok"])
        self.assertFalse(do.create_fallback_line(g, "第1集团军", [True], dry_run=True)["ok"])
        self.assertFalse(do.create_fallback_line(g, "第1集团军", [10265], division_handles=[0], dry_run=True)["ok"])

        # create_area_defense 拒绝空州列表防静默丢 flags
        r_ad = do.create_area_defense(g, [53, 480], [378, 386], flags=0x1F, dry_run=True)
        self.assertTrue(r_ad["ok"])
        self.assertEqual(r_ad["state_ids"], [378, 386])
        self.assertFalse(do.create_area_defense(g, [53, 480], [], flags=0x1F, dry_run=True)["ok"])

        # edit_area_defense_states 明确区分 mode='replace' 与 'toggle'
        r_rep = do.edit_area_defense_states(g, "第1集团军", 1, [378, 385], mode="replace", dry_run=True)
        self.assertTrue(r_rep["ok"])
        self.assertEqual(r_rep["mode"], "replace")
        self.assertTrue(r_rep["replace"])

        r_tog = do.edit_area_defense_states(g, "第1集团军", 0, [378], mode="toggle", dry_run=True)
        self.assertTrue(r_tog["ok"])
        self.assertEqual(r_tog["mode"], "toggle")
        self.assertFalse(r_tog["replace"])
        self.assertFalse(do.edit_area_defense_states(g, "第1集团军", 0, [378], mode="replace", dry_run=True)["ok"])
        self.assertFalse(do.edit_area_defense_states(g, "第1集团军", 1, [-5], mode="replace", dry_run=True)["ok"])
        self.assertFalse(do.edit_area_defense_states(g, "第1集团军", 1, [], mode="toggle", dry_run=True)["ok"])
        self.assertFalse(do.edit_area_defense_states(g, "第1集团军", 1, [378], mode="invalid", dry_run=True)["ok"])

        # set_area_defense_setting 校验 order_id 与非零 mask
        r_fl = do.set_area_defense_setting(g, [53, 480], 1, 0x2, True, dry_run=True)
        self.assertTrue(r_fl["ok"])
        self.assertEqual(r_fl["flag_mask"], "0x2")
        self.assertFalse(do.set_area_defense_setting(g, [53, 480], 0, 0x2, True, dry_run=True)["ok"])
        self.assertFalse(do.set_area_defense_setting(g, [53, 480], 1, 0, True, dry_run=True)["ok"])

        # 集团军 handle 为 0 时 dry_run 也必须拦截
        g_zero = _FakeGame(handle=0)
        self.assertFalse(do.create_area_defense(g_zero, "第1集团军", [378], dry_run=True)["ok"])

    def test_live_heap_free_on_reject_and_verify_on_success(self):
        # 1) Fallback CanExecute=False: 释放 cmd + dp + pp 共 3 块
        g_rej = _FakeGame(can_ok=False)
        cw_rej = _FakeCmdWin(g_rej)
        rej = do.create_fallback_line(g_rej, [53, 480], [10265], division_handles=[[51, 9]], cmdwin_mod=cw_rej)
        self.assertFalse(rej["ok"])
        self.assertEqual(len(cw_rej.freed), 3)

        # 2) AreaDefense CanExecute=False: 释放 cmd + sp 共 2 块
        cw_ad_rej = _FakeCmdWin(g_rej)
        rej_ad = do.create_area_defense(g_rej, [53, 480], [378, 386], cmdwin_mod=cw_ad_rej)
        self.assertFalse(rej_ad["ok"])
        self.assertEqual(len(cw_ad_rej.freed), 2)

        # 3) Fallback 成功入队: 0 释放防 UAF，并回读订单数增长
        g_ok = _FakeGame(can_ok=True)
        cw_ok = _FakeCmdWin(g_ok, on_post=lambda: setattr(g_ok, "_orders_cnt", 2))
        ok_fb = do.create_fallback_line(g_ok, [53, 480], [10265, 12068], cmdwin_mod=cw_ok)
        self.assertTrue(ok_fb["ok"])
        self.assertEqual(cw_ok.freed, [])
        self.assertTrue(ok_fb["verified"]["created"])

        # 4) EditAreaDefense replace 成功: 回读州列表 matched=True
        cw_ed = _FakeCmdWin(g_ok, on_post=lambda: g_ok._set_order_mem([378, 386], 0x1D))
        ok_ed = do.edit_area_defense_states(g_ok, [53, 480], 1, [378, 386], mode="replace", cmdwin_mod=cw_ed)
        self.assertTrue(ok_ed["ok"])
        self.assertEqual(cw_ed.freed, [])
        self.assertTrue(ok_ed["verified"]["matched"])

        # 5) SetAreaDefenseSetting 成功: 回读 +0xF8 位掩码 matched=True
        cw_fl = _FakeCmdWin(g_ok, on_post=lambda: g_ok._set_order_mem([378, 386], 0x1F))
        ok_fl = do.set_area_defense_setting(g_ok, [53, 480], 1, 0x2, True, cmdwin_mod=cw_fl)
        self.assertTrue(ok_fl["ok"])
        self.assertEqual(cw_fl.freed, [])
        self.assertEqual(ok_fl["verified"]["flags_after"], "0x1f")
        self.assertTrue(ok_fl["verified"]["matched"])

    def test_game_facade_exposes_defense_methods(self):
        for name in (
            "order_new_fallback",
            "create_area_defense",
            "edit_area_defense_states",
            "set_area_defense_setting",
        ):
            self.assertTrue(hasattr(game_mod.Game, name), f"Game 缺少公开方法 {name}")


if __name__ == "__main__":
    unittest.main()
