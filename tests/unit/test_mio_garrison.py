# -*- coding: utf-8 -*-
"""MIO（军工机构）与驻军法案（Occupation Law）L1 服务离线单元测试。"""
from __future__ import annotations

import os
import struct
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from game_model import garrison as gar
from game_model import mio


class _FakeMem:
    """极简内存读写模拟，支持 `stdstring`、基础整型与堆对象写入。"""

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

    def i64(self, addr: int) -> int:
        return struct.unpack("<q", self.read(addr, 8))[0]

    def u64(self, addr: int) -> int:
        return struct.unpack("<Q", self.read(addr, 8))[0]

    def write_stdstring(self, addr: int, text: str) -> None:
        raw = text.encode("utf-8")
        assert len(raw) <= 15, "测试 helper 仅需 SSO 字符串"
        blob = bytearray(32)
        blob[: len(raw)] = raw
        struct.pack_into("<QQ", blob, 16, len(raw), 15)
        self.write(addr, bytes(blob))

    def stdstring(self, addr: int) -> str:
        length = self.u64(addr + 16)
        cap = self.u64(addr + 24)
        if cap <= 15:
            return self.read(addr, length).decode("utf-8")
        ptr = self.u64(addr)
        return self.read(ptr, length).decode("utf-8")


class _FakeCountry:
    def __init__(self, ptr: int, tag_id: int) -> None:
        self.ptr = ptr
        self.tag_id = tag_id


class _FakeGame:
    def __init__(self, mem: _FakeMem, country: _FakeCountry, org_ptrs: list[int], game_dir: str) -> None:
        self.p = mem
        self._country = country
        self._org_ptrs = org_ptrs
        self.game_dir = game_dir

    def player_tag(self) -> str:
        return "ENG"

    def _c(self, tag: str) -> _FakeCountry:
        return self._country

    def win_scan_class(self, cls_name: str) -> list[int]:
        return list(self._org_ptrs) if cls_name == "COrganisation" else []


class _FakeBackend:
    """拦截 `dispatch_command` 注入流程，记录分配、CanExecute 与投递字节。"""

    def __init__(self, mem: _FakeMem, allow_exec: bool = True) -> None:
        self.mem = mem
        self.allow_exec = allow_exec
        self._next = 0x500000
        self.last_cmd_ptr: int | None = None
        self.freed: list[int] = []
        self.posted: list[int] = []
        self.vtable_attached: list[tuple[int, int]] = []

    def alloc(self, game, size: int) -> int:
        addr = self._next
        self._next += (size + 0x100) & ~0xFF
        self.mem.map_block(addr, size)
        self.last_cmd_ptr = addr
        return addr

    def free(self, game, ptr: int) -> None:
        self.freed.append(ptr)

    def can_exec(self, game, cmd_ptr: int, rva: int) -> bool:
        return self.allow_exec

    def attach_fake_vtable(self, game, cmd_ptr: int, vt: int) -> None:
        self.vtable_attached.append((cmd_ptr, vt))

    def post_drained(self, game, cmd_ptr: int) -> dict:
        self.posted.append(cmd_ptr)
        return {"ok": True, "posted": True}


class TestMioAndGarrison(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.gdir = self.tmp.name
        # 创建最小化脚本夹具
        pol_dir = os.path.join(self.gdir, "common", "military_industrial_organization", "policies")
        occ_dir = os.path.join(self.gdir, "common", "occupation_laws")
        os.makedirs(pol_dir, exist_ok=True)
        os.makedirs(occ_dir, exist_ok=True)
        with open(os.path.join(pol_dir, "_general_policies.txt"), "w", encoding="utf-8") as fh:
            fh.write(
                "mio_policy_general_alpha = {\n}\n"
                "mio_policy_NOR_skip_me = {\n}\n"
                "mio_policy_general_beta = {\n}\n"
            )
        with open(os.path.join(occ_dir, "occupation_laws.txt"), "w", encoding="utf-8") as fh:
            fh.write(
                "# example_comment = {\n# }\n"
                "missing_garrison_scaled_effect = {\n\tmissing_garrison_law = yes\n}\n"
                "local_police_force_garrison = {\n\tstate_modifier = {\n\t\tresistance_target = -0.15\n\t\trequired_garrison_factor = -0.35\n\t}\n}\n"
                "martial_law_occupation = {\n\tstate_modifier = {\n\t\tresistance_target = -0.6\n\t}\n}\n"
            )

        mem = _FakeMem()
        self.mem = mem
        # 国家对象 + 生产状态 + 驻军状态
        c_ptr, ps_ptr, occ_ptr, law_ptr = 0x100000, 0x110000, 0x120000, 0x130000
        mem.map_block(c_ptr, 0x1100)
        mem.map_block(ps_ptr, 0x200)
        mem.map_block(occ_ptr, 0x200)
        mem.map_block(law_ptr, 0x80)
        mem.write(c_ptr + 0xF68, struct.pack("<Q", ps_ptr))
        mem.write(c_ptr + 0xFD0, struct.pack("<Q", occ_ptr))
        mem.write(occ_ptr + 0x118, struct.pack("<Q", law_ptr))
        mem.write_stdstring(law_ptr + 0x10, "martial_law")

        # 政策数组（2 个通用政策，跳过 NOR）
        pol_arr, p0, p1 = 0x140000, 0x141000, 0x142000
        mem.map_block(pol_arr, 0x20)
        mem.map_block(p0, 0x80)
        mem.map_block(p1, 0x80)
        mem.write(pol_arr, struct.pack("<QQ", p0, p1))
        mem.write(p0 + 0x08, struct.pack("<i", 36266))
        mem.write(p0 + 0x48, struct.pack("<ii", 25, 180))
        mem.write(p1 + 0x08, struct.pack("<i", 36267))
        mem.write(p1 + 0x48, struct.pack("<ii", 25, 180))
        mem.write(ps_ptr + 0x148, struct.pack("<Qii", pol_arr, 2, 2))

        # COrganisation + 模板 + 特质数组 + allowed_policies
        org_ptr, tpl_ptr, trait_arr, ap_arr = 0x200000, 0x210000, 0x220000, 0x230000
        mem.map_block(org_ptr, 0x200)
        mem.map_block(tpl_ptr, 0x100)
        mem.map_block(trait_arr, 0x3D8 * 2)
        mem.map_block(ap_arr, 0x20)
        mem.write(org_ptr + 0x08, struct.pack("<ii", 79, 33))
        mem.write_stdstring(org_ptr + 0x80, "test_shipyard")
        mem.write(org_ptr + 0x110, struct.pack("<Q", tpl_ptr))
        mem.write(org_ptr + 0x120, struct.pack("<i", 2))
        mem.write(org_ptr + 0x128, struct.pack("<q", 500000))
        mem.write(org_ptr + 0x130, struct.pack("<ii", 3, 2))  # size=3, points=2
        mem.write(org_ptr + 0x138, struct.pack("<B", 1))
        mem.write(org_ptr + 0x188, struct.pack("<i", 19479))  # undefined
        mem.write(ap_arr, struct.pack("<ii", 36266, 36267))
        mem.write(org_ptr + 0x170, struct.pack("<Qii", ap_arr, 2, 2))

        mem.write(tpl_ptr + 0x30, struct.pack("<Qii", trait_arr, 2, 2))
        mem.write(trait_arr + 0x08, struct.pack("<i", 34491))
        mem.write_stdstring(trait_arr + 0x18, "flared_bow")
        mem.write_stdstring(trait_arr + 0x38, "GFX_bow")
        mem.write(trait_arr + 0x3D8 + 0x08, struct.pack("<i", 34494))
        mem.write_stdstring(trait_arr + 0x3D8 + 0x18, "super_charges")

        self.game = _FakeGame(mem, _FakeCountry(c_ptr, 2), [org_ptr], self.gdir)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_mio_list_and_command_dispatch(self) -> None:
        res = mio.list_mios(self.game)
        self.assertTrue(res["ok"])
        self.assertEqual(res["count"], 1)
        self.assertEqual(res["mios_with_points"], 1)
        org = res["mios"][0]
        self.assertEqual(org["key"], "test_shipyard")
        self.assertEqual(org["points"], 2)
        self.assertEqual([t["key"] for t in org["traits"]], ["flared_bow", "super_charges"])
        self.assertEqual([p["key"] for p in org["allowed_policies"]], ["mio_policy_general_alpha", "mio_policy_general_beta"])

        # dry_run 零注入
        dry = mio.add_trait_to_queue(self.game, "79:33", "flared_bow", dry_run=True)
        self.assertTrue(dry["ok"] and dry["dry_run"])

        # 实写字节布局校验：+0x30 trait_ref, +0x40 handle
        bk = _FakeBackend(self.mem, allow_exec=True)
        out = mio.add_trait_to_queue(self.game, "test_shipyard", "flared_bow", backend=bk)
        self.assertTrue(out["ok"])
        cmd_ptr = bk.posted[0]
        self.assertEqual(self.mem.i32(cmd_ptr + 0x38), 34491)
        self.assertEqual((self.mem.i32(cmd_ptr + 0x40), self.mem.i32(cmd_ptr + 0x44)), (79, 33))

        # CanExecute=False 拦截并释放
        bk_deny = _FakeBackend(self.mem, allow_exec=False)
        rej = mio.attach_policy(self.game, "79:33", "mio_policy_general_beta", backend=bk_deny)
        self.assertFalse(rej["ok"])
        self.assertEqual(rej["rejected"], "can_execute_false")
        self.assertEqual(len(bk_deny.freed), 1)

        # set_auto_update 写 +0x28 handle, +0x30 enabled
        bk2 = _FakeBackend(self.mem)
        upd = mio.set_auto_update(self.game, [79, 33], False, backend=bk2)
        self.assertTrue(upd["ok"])
        self.assertEqual(self.mem.u8(bk2.posted[0] + 0x30), 0)

    def test_garrison_laws_and_long_stdstring_command(self) -> None:
        info = gar.list_occupation_laws(self.game)
        self.assertTrue(info["ok"])
        self.assertEqual(info["current_default_law"], "martial_law")
        keys = [row["key"] for row in info["laws"]]
        self.assertEqual(keys, ["local_police_force_garrison", "martial_law_occupation"])

        with self.assertRaises(ValueError):
            gar.set_default_occupation_policy(self.game, "non_existent_law", dry_run=True)

        bk = _FakeBackend(self.mem)
        out = gar.set_default_occupation_policy(self.game, "local_police_force_garrison", backend=bk)
        self.assertTrue(out["ok"])
        cmd_ptr = bk.posted[0]
        self.assertEqual(self.mem.i32(cmd_ptr + 0x28), 2)
        # 长字符串走堆分配，stdstring 必须精确还原
        self.assertEqual(self.mem.stdstring(cmd_ptr + 0x30), "local_police_force_garrison")

        bk_st = _FakeBackend(self.mem)
        st = gar.set_state_occupation_policy(self.game, 126, "", backend=bk_st)
        self.assertTrue(st["ok"])
        self.assertEqual(self.mem.i32(bk_st.posted[0] + 0x2C), 126)
        self.assertEqual(self.mem.stdstring(bk_st.posted[0] + 0x30), "")


if __name__ == "__main__":
    unittest.main()
