# -*- coding: utf-8 -*-
"""密码破译模块（calling._crypto_win）单元测试。"""
import os
import sys
import unittest
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
CALLING = os.path.join(ROOT, "calling")
if CALLING not in sys.path:
    sys.path.insert(0, CALLING)

import _crypto_win as cw  # noqa: E402


class _FakeMem:
    def __init__(self, u64_map=None, i32_map=None, u8_map=None):
        self.u64_map = u64_map or {}
        self.i32_map = i32_map or {}
        self.u8_map = u8_map or {}

    def u64(self, addr):
        return self.u64_map.get(addr, 0)

    def i32(self, addr):
        return self.i32_map.get(addr, 0)

    def u8(self, addr):
        return self.u8_map.get(addr, 0)


def _fake_ow():
    return SimpleNamespace(
        CO_INTELLIGENCE_AGENCY=0xFC0,
        INTEL_AG_CREATED=0xC0,
        INTEL_AG_CRYPTO=0x138,
        CRYPTO_DEPT_ACTIVE=0x20,
        CRYPTO_STATES_DATA=0x28,
        CRYPTO_STATES_COUNT=0x34,
        CRYPTO_STATE_STRIDE=0x38,
        CRYPTO_ST_TARGET_TAG=0x08,
        CRYPTO_ST_ACTIVATED_DAYS=0x0C,
        CRYPTO_ST_BONUS_ACTIVE=0x10,
        CRYPTO_ST_HIDDEN=0x11,
        CRYPTO_ST_IS_DECRYPTING=0x12,
        CRYPTO_ST_PROGRESS_RAW=0x18,
        CRYPTO_VT_START_STOP=0x2AA7520,
        CRYPTO_CANEXEC_START_STOP=0x1ABEAE0,
        CRYPTO_SIZE_START_STOP=0x38,
        CRYPTO_VT_ACTIVATE=0x2AA75E0,
        CRYPTO_CANEXEC_ACTIVATE=0x1ABB9E0,
        CRYPTO_SIZE_ACTIVATE=0x30,
        CRYPTO_VT_HIDE=0x2AA76A0,
        CRYPTO_CANEXEC_HIDE=0x1ABC1F0,
        CRYPTO_SIZE_HIDE=0x30,
        CRYPTO_CMD_OFF_OWNER=0x28,
        CRYPTO_CMD_OFF_TARGET=0x2C,
        CRYPTO_CMD_OFF_START=0x30,
    )


class _FakeGame:
    def __init__(self, mem):
        self.p = mem
        self._tags = ["---", "GER", "ENG", "JAP"]
        self._tag2idx = {1: 0, 2: 1, 3: 2}

    def _load_tags(self):
        return None

    def player_tag(self):
        return "ENG"

    def country_ptrs(self):
        return [0x200000, 0x300000, 0x400000]


class _FakeCmdWin:
    def __init__(self, can_ok=True):
        self.can_ok = can_ok
        self.calls = []
        self.posted = 0
        self.attached = 0

    def build_by_vt(self, g, vt_rva, size, fields):
        self.calls.append((vt_rva, size, list(fields)))
        return 0x900000

    def can_exec(self, g, cmd, canexec_rva):
        return self.can_ok

    def attach_fake_vtable(self, g, cmd, vt_rva):
        self.attached += 1

    def post_drained(self, g, cmd):
        self.posted += 1
        return {"posted": 1, "drained": True}


class TestCryptoWin(unittest.TestCase):
    def test_cryptology_status_reads_entries(self):
        ow = _fake_ow()
        ag = 0x500000
        cr = 0x600000
        arr = 0x700000
        e0 = arr
        e1 = arr + 0x38
        mem = _FakeMem(
            u64_map={
                0x300000 + ow.CO_INTELLIGENCE_AGENCY: ag,
                ag + ow.INTEL_AG_CRYPTO: cr,
                cr + ow.CRYPTO_STATES_DATA: arr,
                e0 + ow.CRYPTO_ST_PROGRESS_RAW: 710000000,
                e1 + ow.CRYPTO_ST_PROGRESS_RAW: 600000000,
            },
            i32_map={
                cr + ow.CRYPTO_STATES_COUNT: 2,
                e0 + ow.CRYPTO_ST_TARGET_TAG: 3,
                e0 + ow.CRYPTO_ST_ACTIVATED_DAYS: -1,
                e1 + ow.CRYPTO_ST_TARGET_TAG: 1,
                e1 + ow.CRYPTO_ST_ACTIVATED_DAYS: 30,
            },
            u8_map={
                ag + ow.INTEL_AG_CREATED: 1,
                cr + ow.CRYPTO_DEPT_ACTIVE: 1,
                e0 + ow.CRYPTO_ST_IS_DECRYPTING: 1,
                e1 + ow.CRYPTO_ST_BONUS_ACTIVE: 1,
            },
        )
        st = cw.cryptology_status(_FakeGame(mem), "ENG", ow_mod=ow)
        self.assertTrue(st["ok"])
        self.assertTrue(st["department_active"])
        self.assertEqual(st["count"], 2)
        self.assertEqual(st["entries"][0]["target_tag"], "JAP")
        self.assertTrue(st["entries"][0]["is_decrypting"])
        self.assertIsNone(st["entries"][0]["activated_days"])
        self.assertEqual(st["entries"][1]["target_tag"], "GER")
        self.assertTrue(st["entries"][1]["bonus_active"])
        self.assertEqual(st["entries"][1]["activated_days"], 30)

    def test_start_stop_activate_hide_fields(self):
        ow = _fake_ow()
        g = _FakeGame(_FakeMem())
        cmdwin = _FakeCmdWin(can_ok=True)
        r1 = cw.set_decryption(g, "JAP", start=True, tag="ENG", cmdwin_mod=cmdwin, ow_mod=ow, dry_run=True)
        self.assertTrue(r1["ok"])
        self.assertEqual(cmdwin.posted, 0)
        self.assertEqual(cmdwin.calls[-1], (0x2AA7520, 0x38, [(0x28, "<i", 2), (0x2C, "<i", 3), (0x30, "<B", 1)]))

        r2 = cw.set_decryption(g, "JAP", start=False, tag="ENG", cmdwin_mod=cmdwin, ow_mod=ow)
        self.assertTrue(r2["ok"])
        self.assertEqual(cmdwin.posted, 1)
        self.assertEqual(cmdwin.calls[-1][2][-1], (0x30, "<B", 0))

        r3 = cw.activate_decryption_bonus(g, "GER", tag="ENG", cmdwin_mod=cmdwin, ow_mod=ow)
        self.assertTrue(r3["ok"])
        self.assertEqual(cmdwin.calls[-1], (0x2AA75E0, 0x30, [(0x28, "<i", 2), (0x2C, "<i", 1)]))

        r4 = cw.hide_decryption(g, "GER", tag="ENG", cmdwin_mod=cmdwin, ow_mod=ow, dry_run=True)
        self.assertTrue(r4["ok"])
        self.assertEqual(cmdwin.calls[-1], (0x2AA76A0, 0x30, [(0x28, "<i", 2), (0x2C, "<i", 1)]))

    def test_missing_cmdwin_and_unknown_tag(self):
        ow = _fake_ow()
        g = _FakeGame(_FakeMem())
        with self.assertRaises(RuntimeError):
            cw.set_decryption(g, "JAP", tag="ENG", cmdwin_mod=None, ow_mod=ow)
        with self.assertRaises(ValueError):
            cw.set_decryption(g, "ZZZ", tag="ENG", cmdwin_mod=_FakeCmdWin(), ow_mod=ow)

    def test_list_tag2idx_supported(self):
        ow = _fake_ow()
        g = _FakeGame(_FakeMem())
        g._tag2idx = [-1, 0, 1, 2]
        res = cw.set_decryption(g, "JAP", start=True, tag="ENG", cmdwin_mod=_FakeCmdWin(), ow_mod=ow, dry_run=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["target_tag"], "JAP")


if __name__ == "__main__":
    unittest.main()
