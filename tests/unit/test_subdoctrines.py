"""单元测试：1.19.5 子学说与精通服务 (`game_model/subdoctrines.py`)。"""
import struct
import unittest
from unittest.mock import patch

from game_model import subdoctrines as SD


class _FakeCountry:
    def __init__(self, tag="USA", tag_id=68):
        self.tag = tag
        self.tag_id = tag_id


class _FakeMem:
    def __init__(self):
        self.base = 0x140000000
        self.pid = 9999
        self.mem = {}

    def put_u64(self, addr, val):
        self.mem[addr] = struct.pack("<Q", val)

    def put_i64(self, addr, val):
        self.mem[addr] = struct.pack("<q", val)

    def put_i32(self, addr, val):
        self.mem[addr] = struct.pack("<i", val)

    def put_str(self, addr, s):
        raw = s.encode("utf-8")
        if len(raw) <= 15:
            buf = bytearray(32)
            buf[:len(raw)] = raw
            struct.pack_into("<QQ", buf, 16, len(raw), 15)
            self.mem[addr] = bytes(buf)
        else:
            heap = addr + 0x100
            self.mem[heap] = raw
            self.mem[addr] = struct.pack("<QQQQ", heap, 0, len(raw), len(raw) + 1)

    def read(self, addr, n):
        # 组装连续切片
        out = bytearray(n)
        for off in range(n):
            a = addr + off
            for k, v in self.mem.items():
                if k <= a < k + len(v):
                    out[off] = v[a - k]
                    break
        return bytes(out)

    def u64(self, addr):
        return struct.unpack("<Q", self.read(addr, 8))[0]

    def i64(self, addr):
        return struct.unpack("<q", self.read(addr, 8))[0]

    def i32(self, addr):
        return struct.unpack("<i", self.read(addr, 4))[0]

    def stdstring(self, addr):
        n = self.u64(addr + 0x10)
        cap = self.u64(addr + 0x18)
        if not (0 < n <= cap < 256 and cap >= 15):
            return ""
        raw = self.read(addr, n) if cap <= 15 else self.read(self.u64(addr), n)
        return raw.decode("utf-8", "replace")


class _FakeGame:
    def __init__(self, p):
        self.p = p

    def _c(self, tag=None):
        return _FakeCountry(tag or "USA", 68)

    def player_tag(self):
        return "USA"


class TestSubdoctrines(unittest.TestCase):
    def _build_fixture(self):
        p = _FakeMem()
        sc = {
            "G_GAMESTATE": 0x1000,
            "GS_DOCTRINE_MGR": 0x400,
            "DOC_MGR_BASE": 0x08,
            "DOC_MGR_COUNT": 0x10,
            "DOC_ENTRY_STRIDE": 0xA0,
            "DOC_ACTIVE_ARR": 0x10,
            "DOC_ACTIVE_COUNT": 0x1C,
            "DOC_ACTIVE_STRIDE": 0x50,
            "DOC_ACTIVE_TPL": 0x10,
            "DOC_HOLDER_FOLDER_PTR": 0x08,
            "DOC_HOLDER_TRACKS_ARR": 0x18,
            "DOC_TRACK_STRIDE": 0x60,
            "DOC_TRACK_SUB_TPL": 0x08,
            "DOC_TRACK_MASTERY": 0x18,
            "DOC_TRACK_POOLED_MASTERY": 0x20,
            "DOC_TRACK_THIRD_MASTERY": 0x28,
            "DOC_TRACK_REWARDS_ARR": 0x30,
            "DOC_TPL_KEY": 0x28,
            "DOC_SUB_KEY": 0x28,
            "DOC_SUB_COST_XP": 0x20,
            "DOC_SUB_SERVICE": 0x24,
            "DOC_VT_SUB_TEMPLATE": 0x27972A0,
            "DOC_VT_UNLOCK_SUB": 0x2AAA960,
            "DOC_SIZE_UNLOCK_SUB": 0x40,
            "DOC_CANEXEC_UNLOCK_SUB": 0x1B10530,
            "DOC_EXEC_UNLOCK_SUB": 0x1B10140,
        }
        gs, mgr, base = 0x200000, 0x210000, 0x220000
        entry = base + 68 * 0xA0
        holders, tracks = 0x230000, 0x240000
        folder_navy, gd_navy, sub_cb = 0x248000, 0x250000, 0x260000

        p.put_u64(p.base + 0x1000, gs)
        p.put_u64(gs + 0x400, mgr)
        p.put_u64(mgr + 0x08, base)
        p.put_i32(mgr + 0x10, 440)
        p.put_u64(entry + 0x10, holders)
        p.put_i32(entry + 0x1C, 2)

        # index 1 = navy (+0x08 folder_ptr 用于命令匹配, +0x10 grand_doctrine_ptr 用于键名)
        hp_navy = holders + 0x50
        p.put_u64(hp_navy + 0x08, folder_navy)
        p.put_u64(hp_navy + 0x10, gd_navy)
        p.put_str(gd_navy + 0x28, "GRAND_DOCTRINE_BASE_STRIKE")
        p.put_u64(hp_navy + 0x18, tracks)
        p.put_i32(hp_navy + 0x20, 4)
        p.put_i32(hp_navy + 0x24, 4)

        p.put_u64(tracks + 2 * 0x60 + 0x08, 0)
        p.put_i64(tracks + 2 * 0x60 + 0x20, 310000)

        p.put_str(sub_cb + 0x28, "SUBDOCTRINE_CARRIER_BATTLEGROUPS")
        p.put_i32(sub_cb + 0x20, 100)
        p.put_i32(sub_cb + 0x24, 2)
        return _FakeGame(p), sc, folder_navy, sub_cb, tracks

    def test_status_and_unlock_readback(self):
        g, sc, gd_navy, sub_cb, tracks = self._build_fixture()
        with patch.object(SD, "load_scalars", return_value=sc):
            st = SD.subdoctrine_status(g, "USA")
            self.assertTrue(st["ok"])
            navy = st["services"][1]
            self.assertEqual(navy["grand_doctrine"], "GRAND_DOCTRINE_BASE_STRIKE")
            self.assertEqual(navy["tracks"][2]["pooled_mastery"], 3.1)

            cat = {"SUBDOCTRINE_CARRIER_BATTLEGROUPS": {
                "key": "SUBDOCTRINE_CARRIER_BATTLEGROUPS", "ptr": hex(sub_cb),
                "cost_xp": 100, "service": "navy", "service_id": 2, "token_id": 123,
            }}

            def _fake_dispatch(game, spec, *, field_writes=(), **kw):
                self.assertEqual(spec.cls, "CUnlockSubDoctrineCommand")
                self.assertEqual(tuple(field_writes), (
                    (0x28, "<Q", gd_navy), (0x30, "<Q", sub_cb), (0x38, "<i", 2), (0x3C, "<i", 68),
                ))
                game.p.put_u64(tracks + 2 * 0x60 + 0x08, sub_cb)
                return {"ok": True, "can_execute": True}

            with patch.object(SD, "scan_subdoctrine_templates", return_value=cat), \
                 patch.object(SD, "dispatch_command", side_effect=_fake_dispatch):
                res = SD.unlock_subdoctrine(g, "navy", 2, "SUBDOCTRINE_CARRIER_BATTLEGROUPS")
            self.assertTrue(res["ok"])
            self.assertTrue(res["readback_match"])
            self.assertEqual(res["after_subdoctrine"], "SUBDOCTRINE_CARRIER_BATTLEGROUPS")


if __name__ == "__main__":
    unittest.main()
