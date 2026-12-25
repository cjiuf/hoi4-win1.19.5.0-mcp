# -*- coding: utf-8 -*-
"""海军扩展服务（海军指挥部、挂将、交战优先级、维修模式、自动补充、合并与分离维修）与专项计划元数据离线单测。"""
from __future__ import annotations

import os
import struct
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from game_model import navy_ext as ne
from game_model import special_projects_meta as spm


class _FakeMem:
    def __init__(self, base: int = 0x7FF600000000) -> None:
        self.base = base
        self.buf: dict[int, bytearray] = {}

    def map_block(self, addr: int, size: int) -> None:
        self.buf[addr] = bytearray(size)

    def _locate(self, addr: int) -> tuple[bytearray, int]:
        for start, data in self.buf.items():
            if start <= addr < start + len(data):
                return data, addr - start
        raise KeyError(f"unmapped addr {addr:#x}")

    def write(self, addr: int, raw: bytes) -> None:
        data, off = self._locate(addr)
        data[off : off + len(raw)] = raw

    def read(self, addr: int, n: int) -> bytes:
        data, off = self._locate(addr)
        return bytes(data[off : off + n])

    def u8(self, addr: int) -> int:
        return struct.unpack("<B", self.read(addr, 1))[0]

    def i32(self, addr: int) -> int:
        return struct.unpack("<i", self.read(addr, 4))[0]

    def u64(self, addr: int) -> int:
        return struct.unpack("<Q", self.read(addr, 8))[0]

    def write_stdstring(self, addr: int, text: str) -> None:
        raw = text.encode("utf-8")
        assert len(raw) <= 15
        blob = bytearray(32)
        blob[: len(raw)] = raw
        struct.pack_into("<QQ", blob, 16, len(raw), 15)
        self.write(addr, bytes(blob))

    def stdstring(self, addr: int) -> str:
        length = self.u64(addr + 16)
        return self.read(addr, length).decode("utf-8")


class _FakeCountry:
    def __init__(self, ptr: int, tag_id: int) -> None:
        self.ptr = ptr
        self.tag_id = tag_id


class _FakeGame:
    def __init__(self, mem: _FakeMem, country: _FakeCountry, fleet_ptr: int) -> None:
        self.p = mem
        self._country = country
        self._fleet_ptr = fleet_ptr

    def player_tag(self) -> str:
        return "USA"

    def _c(self, tag: str) -> _FakeCountry:
        return self._country

    def fleets(self, tag: str) -> list[dict]:
        return [{"name": "Pacific Fleet", "ptr": hex(self._fleet_ptr)}]


class _FakeBackend:
    def __init__(self, mem: _FakeMem) -> None:
        self.mem = mem
        self._next = 0x700000
        self.posted: list[int] = []

    def alloc(self, game, size: int) -> int:
        addr = self._next
        self._next += (size + 0x100) & ~0xFF
        self.mem.map_block(addr, size)
        return addr

    def free(self, game, ptr: int) -> None:
        return None

    def can_exec(self, game, cmd_ptr: int, rva: int) -> bool:
        return True

    def attach_fake_vtable(self, game, cmd_ptr: int, vt: int) -> None:
        return None

    def post_drained(self, game, cmd_ptr: int) -> dict:
        self.posted.append(cmd_ptr)
        return {"ok": True, "posted": True}


class TestNavyExtAndProjectsMeta(unittest.TestCase):
    def setUp(self) -> None:
        from game_model._abi_offsets import load_scalars
        sc = load_scalars()
        mem = _FakeMem()
        self.mem = mem
        c_ptr, col_ptr, items_ptr = 0x100000, 0x110000, 0x120000
        ch_mgr, ch_arr, ch_ptr, nl_ptr = 0x130000, 0x140000, 0x150000, 0x160000
        fl_ptr, tf_arr, tf_ptr = 0x200000, 0x210000, 0x220000
        for addr, sz in ((c_ptr, 0x1100), (col_ptr, 0x80), (items_ptr, 0xA0), (ch_mgr, 0x40), (ch_arr, 0x20), (ch_ptr, 0x100), (nl_ptr, 0x1000), (fl_ptr, 0x100), (tf_arr, 0x20), (tf_ptr, 0x520)):
            mem.map_block(addr, sz)

        mem.write(c_ptr + sc["NHQ_CO_COLLECTION"], struct.pack("<Q", col_ptr))
        mem.write(col_ptr + sc["NHQ_COL_ITEMS"], struct.pack("<Qii", items_ptr, 1, 1))
        mem.write(items_ptr, struct.pack("<Qii", mem.base + sc["NHQ_VT_ITEM"], 4713, 1035))

        mem.write(c_ptr + sc["CO_SCIENTIST_POOL"], struct.pack("<Q", ch_mgr))
        mem.write(ch_mgr + sc["PROJECT_CHAR_LIST"], struct.pack("<Qii", ch_arr, 1, 1))
        mem.write(ch_arr, struct.pack("<Q", ch_ptr))
        mem.write(ch_ptr + sc["NHQ_CHAR_NAVY_LEADER"], struct.pack("<Q", nl_ptr))
        mem.write_stdstring(ch_ptr + sc["LEADER_CH_KEY"], "USA_nimitz")
        mem.write_stdstring(ch_ptr + sc["LEADER_CH_NAME"], "Nimitz")
        mem.write(nl_ptr, struct.pack("<Qii", mem.base + sc["NHQ_VT_NAVY_LEADER"], 4713, 988))
        mem.write(nl_ptr + sc["NHQ_LEADER_CHAR_HANDLE"], struct.pack("<ii", 73, 5060))

        mem.write(fl_ptr + sc["NAVAL_FLEET_HANDLE_OFF"], struct.pack("<ii", 61, 57))
        mem.write(fl_ptr + sc["NAVAL_FLEET_TF_ARRAY_OFF"], struct.pack("<Qii", tf_arr, 1, 1))
        mem.write(tf_arr, struct.pack("<Q", tf_ptr))
        mem.write(tf_ptr + sc["NAVAL_TF_HANDLE_OFF"], struct.pack("<ii", 51, 2278))
        mem.write(tf_ptr + sc["NAVAL_TF_SHIP_COUNT_OFF"], struct.pack("<i", 12))
        mem.write(tf_ptr + sc["NAVAL_TF_MISSION_TYPE_OFF"], struct.pack("<i", 2))
        mem.write(tf_ptr + sc["NAVY_TF_ENGAGEMENT_OFF"], struct.pack("<i", 3))
        mem.write(tf_ptr + sc["NAVY_TF_REPAIR_PRIO_OFF"], struct.pack("<i", 2))
        mem.write(tf_ptr + sc["NAVY_TF_AUTO_SPLIT_OFF"], struct.pack("<B", 1))

        self.game = _FakeGame(mem, _FakeCountry(c_ptr, 68), fl_ptr)

    def test_navy_hq_and_settings_and_commands(self) -> None:
        hqs = ne.list_naval_headquarters(self.game)
        self.assertEqual(hqs["hq_count"], 1)
        self.assertEqual(hqs["headquarters"][0]["handle"], [4713, 1035])
        self.assertEqual(hqs["admirals"][0]["key"], "USA_nimitz")

        st = ne.list_fleet_settings(self.game)
        tf = st["fleets"][0]["task_forces"][0]
        self.assertEqual(tf["engagement_name"], "high_risk")
        self.assertEqual(tf["repair_priority_name"], "medium")
        self.assertTrue(tf["auto_split_repair"])

        bk = _FakeBackend(self.mem)
        r_hq = ne.assign_admiral_to_hq(self.game, "4713:1035", "USA_nimitz", backend=bk)
        self.assertTrue(r_hq["ok"])
        cp = bk.posted[-1]
        self.assertEqual((self.mem.i32(cp + 0x28), self.mem.i32(cp + 0x2C)), (4713, 1035))
        self.assertEqual((self.mem.i32(cp + 0x30), self.mem.i32(cp + 0x34)), (4713, 988))

        r_fl = ne.set_fleet_leader(self.game, "61:57", "nimitz", backend=bk)
        self.assertTrue(r_fl["ok"])
        cp2 = bk.posted[-1]
        self.assertEqual((self.mem.i32(cp2 + 0x28), self.mem.i32(cp2 + 0x2C)), (4713, 988))
        self.assertEqual((self.mem.i32(cp2 + 0x30), self.mem.i32(cp2 + 0x34)), (61, 57))

        r_eng = ne.set_engagement(self.game, ["51:2278"], "always_engage", backend=bk)
        self.assertTrue(r_eng["ok"])
        cp3 = bk.posted[-1]
        self.assertEqual(self.mem.i32(cp3 + 0x34), 1)
        self.assertEqual(self.mem.i32(cp3 + 0x40), 4)

        r_rep = ne.set_repair_mode(self.game, ["51:2278"], priority="high", auto_split=False, backend=bk)
        self.assertTrue(r_rep["ok"])
        cp4 = bk.posted[-1]
        self.assertEqual((self.mem.u8(cp4 + 0x40), self.mem.i32(cp4 + 0x44)), (1, 3))
        self.assertEqual((self.mem.u8(cp4 + 0x48), self.mem.u8(cp4 + 0x49)), (1, 0))

        r_ar = ne.set_auto_reinforce(self.game, ["51:2278"], True, backend=bk)
        self.assertTrue(r_ar["ok"])
        self.assertEqual(self.mem.u8(bk.posted[-1] + 0x40), 1)

        with self.assertRaises(ValueError):
            ne.merge_task_forces(self.game, ["51:2278"], dry_run=True)
        r_mg = ne.merge_task_forces(self.game, ["51:2278", "51:2279"], backend=bk)
        self.assertTrue(r_mg["ok"])
        self.assertEqual(self.mem.i32(bk.posted[-1] + 0x34), 2)

        r_dt = ne.detach_ships_and_repair(self.game, "51:2278", ["52:100"], backend=bk)
        self.assertTrue(r_dt["ok"])
        self.assertEqual((self.mem.i32(bk.posted[-1] + 0x40), self.mem.i32(bk.posted[-1] + 0x44)), (51, 2278))

    def test_special_project_defs_parser(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sp_dir = os.path.join(td, "common", "special_projects", "projects")
            os.makedirs(sp_dir, exist_ok=True)
            with open(os.path.join(sp_dir, "naval_projects.txt"), "w", encoding="utf-8") as fh:
                fh.write("# sp_comment = {}\nsp_naval_radar = {\n\tfacility = naval_facility\n}\n")
            defs = spm.load_special_project_defs(game_dir=td)
            self.assertEqual(len(defs), 1)
            self.assertEqual(defs[0]["key"], "sp_naval_radar")
            self.assertEqual(defs[0]["facility_type"], "naval_facility")


if __name__ == "__main__":
    unittest.main()
