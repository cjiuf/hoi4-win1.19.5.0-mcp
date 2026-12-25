"""单元测试：MIO 产线挂载服务 (`game_model/mio_assign.py`)。"""
import struct
import unittest
from unittest.mock import patch

from game_model import mio_assign as MA


class _FakeCountry:
    def __init__(self, tag="USA", tag_id=68, ptr=0x100000):
        self.tag = tag
        self.tag_id = tag_id
        self.ptr = ptr


class _FakeProc:
    def __init__(self):
        self.mem = {}

    def put_u64(self, addr, val):
        self.mem[addr] = struct.pack("<Q", val)

    def put_arr(self, addr, ptrs):
        data = addr + 0x1000
        self.mem[addr] = struct.pack("<Qii", data, len(ptrs), len(ptrs))
        for i, v in enumerate(ptrs):
            self.put_u64(data + i * 8, v)

    def read(self, addr, n):
        out = bytearray(n)
        for o in range(n):
            a = addr + o
            for k, v in self.mem.items():
                if k <= a < k + len(v):
                    out[o] = v[a - k]
                    break
        return bytes(out)

    def u64(self, addr):
        return struct.unpack("<Q", self.read(addr, 8))[0]


class _FakeGame:
    def __init__(self):
        self.p = _FakeProc()
        self._co = _FakeCountry()

    def _c(self, tag=None):
        return self._co

    def player_tag(self):
        return "USA"

    def production_lines(self, tag=None):
        return [{"index": 0, "equipment": "medium_tank_chassis_1", "variant_name": "M4 Sherman 38", "factories": 8}]


class TestMioAssign(unittest.TestCase):
    def test_set_and_verify_manufacturer(self):
        g = _FakeGame()
        ps, lp = 0x200000, 0x300000
        line_h = (1091 << 32) | 56
        mio_h = (761 << 32) | 79
        sc = {
            "CO_PRODUCTION_STATUS": 0x100,
            "MIO_PS_MIL_LINES": 0x58,
            "MIO_LINE_HANDLE": 0x08,
            "MIO_LINE_ORG_HANDLE": 0x90,
            "MIO_VT_SET_MANUFACTURER": 0x2A9C430,
            "MIO_SIZE_SET_MANUFACTURER": 0x40,
            "MIO_CANEXEC_SET_MANUFACTURER": 0x1A32C00,
            "MIO_EXEC_SET_MANUFACTURER": 0x1A31F80,
        }
        g.p.put_u64(g._co.ptr + 0x100, ps)
        g.p.put_arr(ps + 0x58, [lp])
        g.p.put_u64(lp + 0x08, line_h)
        g.p.put_u64(lp + 0x90, 0)

        fake_mios = {"ok": True, "mios": [{"key": "chrysler", "handle": [79, 761]}]}

        def _fake_dispatch(game, spec, *, field_writes=(), **kw):
            self.assertEqual(spec.cls, "CSetIndustrialManufacturerCommand")
            self.assertEqual(tuple(field_writes), ((0x28, "<i", 68), (0x2C, "<Q", line_h), (0x34, "<Q", mio_h)))
            game.p.put_u64(lp + 0x90, mio_h)
            return {"ok": True, "can_execute": True}

        with patch.object(MA, "load_scalars", return_value=sc), \
             patch.object(MA, "list_mios", return_value=fake_mios), \
             patch.object(MA, "dispatch_command", side_effect=_fake_dispatch):
            res = MA.set_production_manufacturer(g, "medium_tank_chassis_1", "chrysler", tag="USA")
        self.assertTrue(res["ok"])
        self.assertTrue(res["readback_match"])
        self.assertEqual(res["after_mio_handle"], [79, 761])

    def test_set_production_manufacturer_rejects_ambiguous_equipment_name(self):
        g = _FakeGame()
        g.production_lines = lambda tag=None: [
            {"index": 0, "equipment": "ship_hull_destroyer_1", "variant_name": "Farragut A"},
            {"index": 1, "equipment": "ship_hull_destroyer_1", "variant_name": "Farragut B"},
        ]
        ps, lp0, lp1 = 0x200000, 0x300000, 0x300100
        sc = {"CO_PRODUCTION_STATUS": 0x100, "MIO_PS_MIL_LINES": 0x58, "MIO_LINE_HANDLE": 0x08, "MIO_LINE_ORG_HANDLE": 0x90}
        g.p.put_u64(g._co.ptr + 0x100, ps)
        g.p.put_arr(ps + 0x58, [lp0, lp1])
        with patch.object(MA, "load_scalars", return_value=sc):
            res = MA.set_production_manufacturer(g, "ship_hull_destroyer_1", "chrysler", tag="USA", dry_run=True)
        self.assertFalse(res["ok"])
        self.assertIn("匹配不唯一", res["error"])
        self.assertIn("[0, 1]", res["error"])


if __name__ == "__main__":
    unittest.main()
