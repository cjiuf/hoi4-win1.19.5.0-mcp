"""单元测试：陆军演习/训练命令服务 (`game_model/army_training.py`)。"""
import struct
import unittest
from unittest.mock import patch

from game_model import army_training as AT


class _FakeProc:
    def __init__(self, og_ptr, handle):
        en_off, sh_off = AT._training_offsets()
        self.og_ptr = og_ptr
        self.en_off = en_off
        self.sh_off = sh_off
        self.mem = {
            og_ptr + AT.OG_HANDLE_OFF: bytearray(struct.pack("<Q", handle)),
            og_ptr + AT.OG_IS_ARMY_GROUP_OFF: bytearray(b"\x00"),
            og_ptr + en_off: bytearray(b"\x00"),
            og_ptr + sh_off: bytearray(b"\x00"),
        }

    def u64(self, addr):
        return struct.unpack("<Q", self.mem[addr])[0]

    def read(self, addr, n):
        return bytes(self.mem[addr][:n])


class _FakeGame:
    def __init__(self, og_ptr, handle):
        self.p = _FakeProc(og_ptr, handle)
        self._og_ptr = og_ptr

    def order_groups(self, tag=None):
        return {"count": 1, "groups": [{"ptr": hex(self._og_ptr), "divisions": 24}]}


class TestArmyTraining(unittest.TestCase):
    def test_status_and_dry_run(self):
        og_ptr = 0x266248F33A0
        handle = (480 << 32) | 53
        g = _FakeGame(og_ptr, handle)

        st = AT.get_training_status(g)
        self.assertTrue(st["ok"])
        self.assertEqual(st["groups"][0]["handle"], [53, 480])
        self.assertFalse(st["groups"][0]["training_enabled"])

        dry = AT.set_army_training(g, 0, enabled=True, stop_at_regular=True, dry_run=True)
        self.assertTrue(dry["ok"])
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["requested"], {"enabled": True, "shift": True})

    def test_exec_updates_and_verifies_readback(self):
        og_ptr = 0x266248F33A0
        handle = (480 << 32) | 53
        g = _FakeGame(og_ptr, handle)

        def _fake_exec(game, spec, *, field_writes=(), base_init=None, backend=None, **kw):
            self.assertEqual(spec.cls, "COrderSetTrainingCommand")
            self.assertEqual(tuple(field_writes), ((0x28, "<Q", handle), (0x30, "<B", 1), (0x31, "<B", 1)))
            self.assertIsInstance(base_init, bytes)
            game.p.mem[og_ptr + game.p.en_off][0] = 1
            game.p.mem[og_ptr + game.p.sh_off][0] = 1
            return {"ok": True, "can_execute": True}

        with patch.object(AT, "dispatch_command", side_effect=_fake_exec):
            res = AT.set_army_training(g, [53, 480], enabled=True, stop_at_regular=True)
        self.assertTrue(res["ok"])
        self.assertTrue(res["readback_match"])
        self.assertEqual(res["after"], {"enabled": True, "shift": True})

        # enable=False 强制 shift=False（规避引擎 assert）
        with patch.object(AT, "dispatch_command") as m_exec:
            m_exec.return_value = {"ok": True}
            AT.set_army_training(g, hex(og_ptr), enabled=False, stop_at_regular=True)
            got_fields = m_exec.call_args.kwargs["field_writes"]
            self.assertEqual(tuple(got_fields[1:]), ((0x30, "<B", 0), (0x31, "<B", 0)))


if __name__ == "__main__":
    unittest.main()
