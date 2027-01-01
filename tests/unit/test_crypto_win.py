# -*- coding: utf-8 -*-
"""密码破译服务（L1 `game_model.cryptology`）单元测试。"""
from __future__ import annotations

import struct
import unittest
from types import SimpleNamespace

from game_model import cryptology as cr_mod
from tests.fakes import FakeGame


class _FakeCmdBackend:
    def __init__(self, *, can_ok: bool = True):
        self.can_ok = can_ok
        self.posted: list[tuple[int, dict]] = []
        self.freed: list[int] = []
        self._ptr = 0x200000

    def alloc(self, game, size: int) -> int:
        ptr = game.p.alloc(size) if hasattr(game.p, "alloc") else self._ptr
        self._ptr += 0x1000
        return ptr

    def free(self, game, ptr: int) -> None:
        self.freed.append(int(ptr))

    def can_exec(self, game, cmd_ptr: int, fn_rva: int) -> bool:
        return self.can_ok

    def attach_fake_vtable(self, game, cmd_ptr: int, vt_rva: int, size=None) -> None:
        return None

    def post_drained(self, game, cmd_ptr: int, **kw):
        self.posted.append((int(cmd_ptr), dict(kw)))
        return {"ok": True, "posted": 1, "drained": True}


class _CryptoMem:
    def __init__(self, u64_map=None, i32_map=None, u8_map=None):
        self.base = 0x140000000
        self.pid = 4242
        self.u64_map = u64_map or {}
        self.i32_map = i32_map or {}
        self.u8_map = u8_map or {}
        self._writes: dict[int, bytes] = {}

    def u64(self, addr):
        return self.u64_map.get(int(addr), 0)

    def i32(self, addr):
        return self.i32_map.get(int(addr), 0)

    def u8(self, addr):
        return self.u8_map.get(int(addr), 0)

    def write(self, addr, data):
        self._writes[int(addr)] = bytes(data)
        return len(data)


class _CryptoGame:
    def __init__(self, mem):
        self.p = mem
        self._tags = ["---", "GER", "ENG", "JAP"]
        self._tag2idx = {1: 0, 2: 1, 3: 2}
        self._countries = {
            "GER": SimpleNamespace(tag="GER", tag_id=1, ptr=0x200000),
            "ENG": SimpleNamespace(tag="ENG", tag_id=2, ptr=0x300000),
            "JAP": SimpleNamespace(tag="JAP", tag_id=3, ptr=0x400000),
        }

    def _load_tags(self):
        return None

    def player(self):
        return self._countries["ENG"]

    def _c(self, tag=None):
        return self.country(tag) if tag else self.player()

    def country(self, tag):
        u = str(tag).upper()
        if u not in self._countries:
            raise ValueError(f"未知国家: {u}")
        return self._countries[u]


class TestCryptologyService(unittest.TestCase):
    def test_cryptology_status_reads_entries(self):
        ag, cr, arr = 0x500000, 0x600000, 0x700000
        e0, e1 = arr, arr + 0x38
        mem = _CryptoMem(
            u64_map={
                0x300000 + 0xFC0: ag,
                ag + 0x138: cr,
                cr + 0x28: arr,
                e0 + 0x18: 710000000,
                e1 + 0x18: 600000000,
            },
            i32_map={
                cr + 0x34: 2,
                e0 + 0x08: 3,
                e0 + 0x0C: -1,
                e1 + 0x08: 1,
                e1 + 0x0C: 30,
            },
            u8_map={
                ag + 0xC0: 1,
                cr + 0x20: 1,
                e0 + 0x12: 1,
                e1 + 0x10: 1,
            },
        )
        st = cr_mod.cryptology_status(_CryptoGame(mem), "ENG")
        self.assertTrue(st["ok"])
        self.assertTrue(st["department_active"])
        self.assertEqual(st["count"], 2)
        self.assertEqual(st["entries"][0]["target_tag"], "JAP")
        self.assertTrue(st["entries"][0]["is_decrypting"])
        self.assertIsNone(st["entries"][0]["activated_days"])
        self.assertEqual(st["entries"][1]["target_tag"], "GER")
        self.assertTrue(st["entries"][1]["bonus_active"])
        self.assertEqual(st["entries"][1]["activated_days"], 30)

        # 验证 try_read 整块连续读取分支与逐字段读取分支 100% 等价
        blob = bytearray(2 * 0x38)
        struct.pack_into("<iiBBBx", blob, 0x08, 3, -1, 0, 0, 1)
        struct.pack_into("<Q", blob, 0x18, 710000000)
        struct.pack_into("<iiBBBx", blob, 0x38 + 0x08, 1, 30, 1, 0, 0)
        struct.pack_into("<Q", blob, 0x38 + 0x18, 600000000)
        mem.try_read = lambda a, n: bytes(blob[:n]) if a == arr else None  # type: ignore[attr-defined]
        st_bulk = cr_mod.cryptology_status(_CryptoGame(mem), "ENG")
        self.assertEqual(st_bulk, st)

    def test_start_stop_activate_hide_via_unified_backend(self):
        countries = {
            "ENG": SimpleNamespace(tag="ENG", tag_id=2, ptr=0x300000),
            "GER": SimpleNamespace(tag="GER", tag_id=1, ptr=0x200000),
            "JAP": SimpleNamespace(tag="JAP", tag_id=3, ptr=0x400000),
        }
        def _get_country(t=None):
            u = str(t or "ENG").upper()
            if u not in countries:
                raise ValueError(f"未知国家: {u}")
            return countries[u]

        g = FakeGame(_c=_get_country, player=lambda: countries["ENG"], country=_get_country)
        g._tags = ["---", "GER", "ENG", "JAP"]
        be = _FakeCmdBackend()

        r1 = cr_mod.set_decryption(g, "JAP", start=True, tag="ENG", dry_run=True, backend=be)
        self.assertTrue(r1["ok"])
        self.assertTrue(r1["dry_run"])
        self.assertEqual(len(be.posted), 0)

        r2 = cr_mod.set_decryption(g, "JAP", start=False, tag="ENG", backend=be)
        self.assertTrue(r2["ok"])
        self.assertEqual(len(be.posted), 1)
        cmd_ptr = be.posted[-1][0]
        self.assertEqual(struct.unpack("<iiB", g.p.read(cmd_ptr + 0x28, 9)), (2, 3, 0))

        r3 = cr_mod.activate_decryption_bonus(g, "GER", tag="ENG", backend=be)
        self.assertTrue(r3["ok"])
        self.assertEqual(len(be.posted), 2)

        r4 = cr_mod.hide_decryption(g, "GER", tag="ENG", dry_run=True, backend=be)
        self.assertTrue(r4["ok"])
        self.assertEqual(len(be.posted), 2)

    def test_unknown_target_raises(self):
        countries = {"ENG": SimpleNamespace(tag="ENG", tag_id=2, ptr=0x300000)}
        def _get_country(t=None):
            u = str(t or "ENG").upper()
            if u not in countries:
                raise ValueError(f"未知国家: {u}")
            return countries[u]

        g = FakeGame(_c=_get_country, player=lambda: countries["ENG"], country=_get_country)
        g._tags = ["---", "GER", "ENG"]
        with self.assertRaises(ValueError):
            cr_mod.set_decryption(g, "ZZZ", tag="ENG", dry_run=True, backend=_FakeCmdBackend())


if __name__ == "__main__":
    unittest.main()
