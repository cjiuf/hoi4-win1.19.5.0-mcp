# -*- coding: utf-8 -*-
"""待决外交提议读取与 CIncomingDiplomaticActionActingCommand 单元测试。"""
import os
import sys
import unittest
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
if CALLING not in sys.path:
    sys.path.insert(0, CALLING)

import _incoming_diplo as ind  # noqa: E402
import offsets_win as ow  # noqa: E402


class TestIncomingDiplo(unittest.TestCase):
    def test_decision_enum_mapping(self):
        self.assertEqual(ind.parse_decision("decline"), (ow.DIPLO_DECISION_DECLINE, "decline"))
        self.assertEqual(ind.parse_decision("reject"), (ow.DIPLO_DECISION_DECLINE, "decline"))
        self.assertEqual(ind.parse_decision(1), (1, "decline"))
        self.assertEqual(ind.parse_decision("accept"), (ow.DIPLO_DECISION_ACCEPT, "accept"))
        self.assertEqual(ind.parse_decision(2), (2, "accept"))
        for bad in (0, 3, -1, True, False, "maybe", ""):
            with self.assertRaises(ValueError):
                ind.parse_decision(bad)

    def test_build_fields_layout(self):
        fields = ind.build_incoming_action_fields(
            tag_id=68,
            handle=0xC0A900001269,
            decision="accept",
            process_ai_response=False,
        )
        fmap = {off: (fmt, val) for off, fmt, val in fields}
        self.assertEqual(fmap[0x28], ("<i", 68))
        self.assertEqual(fmap[0x2C], ("<Q", 0xC0A900001269))
        self.assertEqual(fmap[0x34], ("<i", 2))
        self.assertEqual(fmap[0x38], ("<B", 0))
        with self.assertRaises(ValueError):
            ind.build_incoming_action_fields(tag_id=68, handle=0, decision="accept")
        with self.assertRaises(ValueError):
            ind.build_incoming_action_fields(tag_id=0, handle=0x1, decision="decline")

    def test_list_and_dry_run_respond(self):
        import struct

        base = 0x140000000
        co_ptr = 0x10000
        q_ptr = 0x20000
        arr_ptr = 0x30000
        item_ptr = 0x40000
        act_ptr = 0x50000
        mem = {}

        def write(addr, data):
            for i, b in enumerate(data):
                mem[addr + i] = b

        write(co_ptr + ow.CO_INCOMING_DIPLO_QUEUE, struct.pack("<Q", q_ptr))
        write(q_ptr + ow.DIPLO_INCOMING_Q_DATA, struct.pack("<Q", arr_ptr))
        write(q_ptr + ow.DIPLO_INCOMING_Q_CAP, struct.pack("<ii", 4, 1))
        write(arr_ptr, struct.pack("<Q", item_ptr))
        write(item_ptr + ow.DIPLO_INCOMING_ITEM_HANDLE, struct.pack("<Q", 0xC0A900001269))
        write(item_ptr + ow.DIPLO_INCOMING_ITEM_ACTION, struct.pack("<Q", act_ptr))
        write(act_ptr, struct.pack("<Q", base + ow.DIPLO_INCOMING_VT_OFFER_JOIN_FACTION))
        write(act_ptr + ow.DIPLO_ACTION_TOKEN, struct.pack("<i", 0x2FD4))
        write(act_ptr + ow.DIPLO_ACTION_SENDER, struct.pack("<i", 1))
        write(act_ptr + ow.DIPLO_ACTION_RECIPIENT, struct.pack("<i", 2))

        fake_p = SimpleNamespace(
            base=base,
            read=lambda addr, n: bytes(mem.get(addr + i, 0) for i in range(n)),
        )
        fake_g = SimpleNamespace(
            p=fake_p,
            _c=lambda tag: SimpleNamespace(tag="USA", tag_id=2, ptr=co_ptr),
            tags=lambda: ["ENG", "USA"],
        )

        listed = ind.list_incoming_diplomatic_actions(fake_g, "USA")
        self.assertTrue(listed["ok"])
        self.assertEqual(listed["count"], 1)
        row = listed["actions"][0]
        self.assertEqual(row["sender"], "ENG")
        self.assertEqual(row["recipient"], "USA")
        self.assertEqual(row["action_class"], "COfferJoinFactionAction")

        dry = ind.respond_incoming_diplomatic_action(
            fake_g, "0xc0a900001269", "accept", tag="USA", dry_run=True
        )
        self.assertTrue(dry["ok"])
        self.assertEqual(dry["decision_code"], 2)
        self.assertEqual(dry["target_action"]["sender"], "ENG")

        miss = ind.respond_incoming_diplomatic_action(
            fake_g, "0xdeadbeef", "decline", tag="USA", dry_run=True
        )
        self.assertFalse(miss["ok"])
        self.assertEqual(miss["blocked_by"], "handle_not_found")

        # 0-based _tags 含空槽 None 时，sender_id=3 仍精准映成 FRA 而非错位
        write(act_ptr + ow.DIPLO_ACTION_SENDER, struct.pack("<i", 3))
        fake_g_zero = SimpleNamespace(
            p=fake_p,
            _tags=["---", None, "USA", "FRA"],
            _load_tags=lambda: None,
            _c=lambda tag: SimpleNamespace(tag="USA", tag_id=2, ptr=co_ptr),
        )
        listed_z = ind.list_incoming_diplomatic_actions(fake_g_zero, "USA")
        self.assertEqual(listed_z["actions"][0]["sender"], "FRA")

    def test_live_reject_frees_cmd_and_err_buf_while_enqueued_only_frees_err_buf(self):
        import struct

        base = 0x140000000
        co_ptr, q_ptr, arr_ptr, item_ptr, act_ptr = 0x10000, 0x20000, 0x30000, 0x40000, 0x50000
        mem = {}

        def write(addr, data):
            for i, b in enumerate(data):
                mem[addr + i] = b

        write(co_ptr + ow.CO_INCOMING_DIPLO_QUEUE, struct.pack("<Q", q_ptr))
        write(q_ptr + ow.DIPLO_INCOMING_Q_DATA, struct.pack("<Q", arr_ptr))
        write(q_ptr + ow.DIPLO_INCOMING_Q_CAP, struct.pack("<ii", 4, 1))
        write(arr_ptr, struct.pack("<Q", item_ptr))
        write(item_ptr + ow.DIPLO_INCOMING_ITEM_HANDLE, struct.pack("<Q", 0xC0A900001269))
        write(item_ptr + ow.DIPLO_INCOMING_ITEM_ACTION, struct.pack("<Q", act_ptr))
        write(act_ptr, struct.pack("<Q", base + ow.DIPLO_INCOMING_VT_OFFER_JOIN_FACTION))
        write(act_ptr + ow.DIPLO_ACTION_SENDER, struct.pack("<i", 1))
        write(act_ptr + ow.DIPLO_ACTION_RECIPIENT, struct.pack("<i", 2))

        fake_p = SimpleNamespace(
            base=base,
            read=lambda addr, n: bytes(mem.get(addr + i, 0) for i in range(n)),
            write=lambda addr, data: write(addr, data),
            u64=lambda addr: 0,
        )

        class _FakeCW:
            def __init__(self):
                self._n = 0x700000
                self.freed = []

            def alloc(self, g, sz):
                a = self._n
                self._n += 0x100
                return a

            def build_by_vt(self, g, vt, sz, fields):
                return self.alloc(g, sz)

            def post_drained(self, g, cmd, seconds=2.0):
                write(q_ptr + ow.DIPLO_INCOMING_Q_CAP, struct.pack("<ii", 4, 0))
                return {"posted": 1, "drained": True}

            def free(self, g, ptr):
                self.freed.append(ptr)

        g_rej = SimpleNamespace(
            _inj=object(), p=fake_p, _tags=["---", "ENG", "USA"], _load_tags=lambda: None,
            _c=lambda tag: SimpleNamespace(tag="USA", tag_id=2, ptr=co_ptr),
            call=lambda addr, args, **kw: 0,
        )
        cw_rej = _FakeCW()
        rej = ind.respond_incoming_diplomatic_action(g_rej, "0xc0a900001269", "decline", tag="USA", cmdwin_mod=cw_rej)
        self.assertFalse(rej["ok"])
        self.assertEqual(len(cw_rej.freed), 2)

        g_ok = SimpleNamespace(
            _inj=object(), p=fake_p, _tags=["---", "ENG", "USA"], _load_tags=lambda: None,
            _c=lambda tag: SimpleNamespace(tag="USA", tag_id=2, ptr=co_ptr),
            call=lambda addr, args, **kw: 1,
        )
        cw_ok = _FakeCW()
        ok = ind.respond_incoming_diplomatic_action(g_ok, "0xc0a900001269", "accept", tag="USA", cmdwin_mod=cw_ok)
        self.assertTrue(ok["ok"])
        self.assertTrue(ok["removed_from_queue"])
        self.assertEqual(len(cw_ok.freed), 1)


if __name__ == "__main__":
    unittest.main()
