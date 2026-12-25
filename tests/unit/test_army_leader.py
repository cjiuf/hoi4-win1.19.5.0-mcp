# -*- coding: utf-8 -*-
"""CSetArmyLeaderCommand 安全封装单元测试（防 ctor 句柄解引用崩溃与堆释放）。"""
import os
import sys
import unittest
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
if CALLING not in sys.path:
    sys.path.insert(0, CALLING)

import _army_leader as al  # noqa: E402


class _FakeGame:
    def __init__(self, can_exec_ret=1, after_ptr="0x20000", after_name="马克·W·克拉克"):
        self._inj = object()
        self.p = SimpleNamespace(base=0x140000000)
        self._can_exec_ret = can_exec_ret
        self._after_ptr = after_ptr
        self._after_name = after_name
        self._posted = False

    def _c(self, tag):
        return SimpleNamespace(tag=tag or "USA", tag_id=68)

    def order_groups(self, tag):
        return {
            "groups": [
                {
                    "name": "第3集团军",
                    "ptr": "0x10000",
                    "handle": [53, 5338],
                    "leader": self._after_name if self._posted else None,
                    "leader_ptr": self._after_ptr if self._posted else None,
                },
            ]
        }

    def generals(self, tag):
        return {
            "generals": [
                {"name": "马克·W·克拉克", "key": "USA_mark_clark", "leader_ptr": "0x20000", "leader_handle": 0x3C700001269},
            ]
        }

    def call(self, addr, args, **kw):
        return self._can_exec_ret


class _FakeCmdWin:
    def __init__(self, game, post_ok=True):
        self.game = game
        self.post_ok = post_ok
        self.freed = []
        self.built = []

    def build_by_vt(self, g, vt, size, fields):
        ptr = 0x55500000
        self.built.append((vt, size, list(fields)))
        return ptr

    def post_drained(self, g, cmd, seconds=2.0):
        if self.post_ok:
            self.game._posted = True
        return {"posted": 1 if self.post_ok else 0, "drained": self.post_ok}

    def free(self, g, ptr):
        self.freed.append(ptr)


class TestArmyLeader(unittest.TestCase):
    def test_build_fields_layout_and_zero_group_guard(self):
        fields = al.build_set_leader_fields(leader_handle=0x3C700001269, orders_group_handle=0x14DA00000035, flag=0)
        fmap = {off: (fmt, val) for off, fmt, val in fields}
        self.assertEqual(fmap[0x28], ("<Q", 0x3C700001269))
        self.assertEqual(fmap[0x30], ("<Q", 0x14DA00000035))
        self.assertEqual(fmap[0x38], ("<B", 0))
        with self.assertRaises(ValueError):
            al.build_set_leader_fields(leader_handle=0x1, orders_group_handle=0)

    def test_dry_run_resolve_handle_list_and_unassign(self):
        g = _FakeGame()
        ok = al.set_army_leader(g, "USA", orders_group=[53, 5338], leader="马克·W·克拉克", dry_run=True)
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["orders_group_handle"], "0x14da00000035")
        self.assertEqual(ok["leader_handle"], "0x3c700001269")

        un = al.set_army_leader(g, "USA", orders_group="第3集团军", leader=None, dry_run=True)
        self.assertTrue(un["ok"])
        self.assertEqual(un["leader_handle"], "0x0")

        miss_g = al.set_army_leader(g, "USA", orders_group="不存在", leader="马克·W·克拉克", dry_run=True)
        self.assertFalse(miss_g["ok"])
        self.assertEqual(miss_g["blocked_by"], "invalid_orders_group")

        miss_l = al.set_army_leader(g, "USA", orders_group="第3集团军", leader="无名", dry_run=True)
        self.assertFalse(miss_l["ok"])
        self.assertEqual(miss_l["blocked_by"], "invalid_leader")

    def test_live_canexec_reject_frees_cmd_and_ptr_verify_authoritative(self):
        # CanExecute=False 必须释放 cmd
        g_rej = _FakeGame(can_exec_ret=0)
        cw_rej = _FakeCmdWin(g_rej)
        rej = al.set_army_leader(g_rej, "USA", orders_group="第3集团军", leader="0x20000", cmdwin_mod=cw_rej)
        self.assertFalse(rej["ok"])
        self.assertFalse(rej["can_execute"])
        self.assertEqual(cw_rej.freed, [0x55500000])

        # 实发成功：按 leader_ptr 验真（即使 leader 名称回填为空也判 True），且不释放已入队 cmd
        g_ok = _FakeGame(can_exec_ret=1, after_ptr="0x20000", after_name=None)
        cw_ok = _FakeCmdWin(g_ok, post_ok=True)
        res = al.set_army_leader(g_ok, "USA", orders_group="第3集团军", leader="0x20000", cmdwin_mod=cw_ok)
        self.assertTrue(res["ok"])
        self.assertEqual(res["leader_ptr_after"], "0x20000")
        self.assertEqual(cw_ok.freed, [])

        # 实发但 leader_ptr 未匹配：必须判 ok=False
        g_bad = _FakeGame(can_exec_ret=1, after_ptr="0x99999", after_name="马克·W·克拉克")
        cw_bad = _FakeCmdWin(g_bad, post_ok=True)
        res_bad = al.set_army_leader(g_bad, "USA", orders_group="第3集团军", leader="0x20000", cmdwin_mod=cw_bad)
        self.assertFalse(res_bad["ok"])


if __name__ == "__main__":
    unittest.main()
