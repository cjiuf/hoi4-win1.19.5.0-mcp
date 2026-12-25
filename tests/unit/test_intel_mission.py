# -*- coding: utf-8 -*-
"""特工任务命令目标解析与嵌入虚表布局单元测试。"""
import os
import sys
import unittest
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
if CALLING not in sys.path:
    sys.path.insert(0, CALLING)

import _intel_mission as im  # noqa: E402
import offsets_win as ow  # noqa: E402


class _FakeGame:
    def __init__(self, states=None, countries=None):
        self._states = states or {}
        self._countries = countries or {}

    def country(self, tag):
        if tag not in self._countries:
            raise KeyError(tag)
        return SimpleNamespace(tag_id=self._countries[tag])

    def state_detail(self, state_id):
        return self._states.get(state_id, {"ok": False})


class TestIntelMission(unittest.TestCase):
    def test_build_mission_fields_sets_embedded_vtable_and_state_ptr(self):
        fields = im.build_mission_fields(
            base_addr=0x140000000,
            vt_mission_target=ow.INTEL_VT_MISSION_TARGET,
            tag_id=68,
            mission_type=1,
            target_tag_id=19,
            target_state_ptr=0x23150AE8A90,
            handle_array_fields=[(0x30, "<Q", 0x9999)],
        )
        fmap = {off: (fmt, val) for off, fmt, val in fields}
        self.assertEqual(fmap[0x28], ("<i", 68))
        self.assertEqual(fmap[0x48], ("<Q", 0x140000000 + 0x29D24E0))
        self.assertEqual(fmap[0x50], ("<i", 1))
        self.assertEqual(fmap[0x54], ("<i", 19))
        self.assertEqual(fmap[0x58], ("<Q", 0x23150AE8A90))
        self.assertEqual(fmap[0x30], ("<Q", 0x9999))

    def test_resolve_target_state_derives_ptr_and_owner_tag(self):
        g = _FakeGame(
            states={64: {"ok": True, "id": 64, "owner": "GER", "ptr": "0x23150ae8a90"}},
            countries={"GER": 19, "USA": 68},
        )
        tid, sptr, err = im.resolve_mission_target(g, None, 64)
        self.assertIsNone(err)
        self.assertEqual(tid, 19)
        self.assertEqual(sptr, 0x23150AE8A90)

        tid2, sptr2, err2 = im.resolve_mission_target(g, "USA", None)
        self.assertIsNone(err2)
        self.assertEqual(tid2, 68)
        self.assertEqual(sptr2, 0)

        _, _, err3 = im.resolve_mission_target(g, None, 99999)
        self.assertIsNotNone(err3)
        self.assertEqual(err3.get("blocked_by"), "invalid_target_state")

    def test_annotate_operative_missions_maps_list_tags(self):
        import struct

        mem = {}
        base = 0x10000000
        gs = 0x20000000
        op_mgr = 0x20001000
        arr_ptr = 0x20002000
        e_usa = 0x20003000
        e_eng = 0x20004000
        ci_buf = 0x20005000
        fg_buf = 0x20006000
        net_buf = 0x20007000
        net_obj = 0x20008000
        h_ci = 0x2EC400001269
        h_fg = 0x3B6400001269

        mem[base + 0x100] = gs
        mem[gs + 0x6A0] = op_mgr
        mem[op_mgr + 0x08] = arr_ptr
        mem[op_mgr + 0x14] = 3
        mem[arr_ptr] = struct.pack("<QQQ", 0, e_eng, e_usa)
        mem[e_usa + 0x28] = ci_buf
        mem[e_usa + 0x30] = 1
        mem[e_usa + 0x34] = 1
        mem[ci_buf] = struct.pack("<Q", h_ci)
        mem[e_eng + 0x40] = fg_buf
        mem[e_eng + 0x48] = 1
        mem[e_eng + 0x4C] = 1
        mem[fg_buf] = struct.pack("<Q", h_fg)
        mem[e_eng + 0x10] = net_buf
        mem[e_eng + 0x18] = 1
        mem[e_eng + 0x1C] = 1
        mem[net_buf] = struct.pack("<Q", net_obj)
        mem[net_obj + 0x08] = 2

        class _P:
            def __init__(self, b, m):
                self.base = b
                self._m = m

            def u64(self, a):
                return self._m.get(a, 0)

            def i32(self, a):
                return self._m.get(a, 0)

            def read(self, a, n):
                return self._m.get(a, b"\x00" * n)

        g = SimpleNamespace(p=_P(base, mem), tags=lambda: ["ENG", "USA"])
        ops = [
            {"key": "Mary Ector", "packed_handle": h_ci},
            {"key": "Agent X", "packed_handle": h_fg},
            {"key": "Idle Y", "packed_handle": 0x1111},
        ]
        im.annotate_operative_missions(
            g, 2, ops,
            gs_rva=0x100, opmgr_off=0x6A0, countries_off=0x08,
            net_off=0x10, ci_off=0x28, foreign_off=0x40,
            is_heap_ptr=lambda addr: addr >= 0x20000000,
        )
        self.assertEqual((ops[0]["mission"], ops[0]["mission_target_tag"]), ("counter_intelligence", "USA"))
        self.assertEqual((ops[1]["mission"], ops[1]["mission_target_tag"], ops[1]["has_intel_network"]), ("foreign_mission", "ENG", True))
        self.assertEqual((ops[2]["mission"], ops[2]["mission_target_tag"]), ("idle", None))


if __name__ == "__main__":
    unittest.main()
