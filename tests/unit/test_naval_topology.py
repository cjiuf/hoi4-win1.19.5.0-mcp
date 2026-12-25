# -*- coding: utf-8 -*-
"""轻量海军局势拓扑图（naval_topology）单元测试。"""
import os
import struct
import sys
import unittest
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
if CALLING not in sys.path:
    sys.path.insert(0, CALLING)

import _naval_topology as nt  # noqa: E402
import offsets_win as ow  # noqa: E402


def _put_region(mem, base, arr_ptr, rid, rptr, dptr, eptr, thresh, cap, entries):
    def write(addr, blob):
        for i, b in enumerate(blob):
            mem[addr + i] = b

    write(arr_ptr + rid * 8, struct.pack("<Q", rptr))
    write(rptr + ow.NAVAL_SR_DOMINANCE_OFF, struct.pack("<Q", dptr))
    write(dptr + ow.NAVAL_DOM_THRESHOLD_OFF, struct.pack("<q", int(round(thresh * 100000))))
    write(dptr + ow.NAVAL_DOM_ENTRIES_PTR, struct.pack("<Q", eptr))
    write(dptr + ow.NAVAL_DOM_ENTRIES_CAP, struct.pack("<i", cap))
    write(dptr + ow.NAVAL_DOM_ENTRIES_CNT, struct.pack("<i", len(entries)))
    stride = ow.NAVAL_DOM_ENTRY_STRIDE
    for idx, (tid, eff_dom, tgt_dom, share) in enumerate(entries):
        off = eptr + idx * stride
        write(off + ow.NAVAL_DOM_ENTRY_BASE_OFF, struct.pack("<Q", base + ow.NAVAL_DOM_ENTRY_VT))
        write(off + ow.NAVAL_DOM_ENTRY_TAG_OFF, struct.pack("<i", tid))
        write(off + ow.NAVAL_DOM_ENTRY_RAW_POWER, struct.pack("<q", int(round(eff_dom * 100000))))
        write(off + ow.NAVAL_DOM_ENTRY_DOM_VALUE, struct.pack("<q", int(round(tgt_dom * 100000))))
        write(off + ow.NAVAL_DOM_ENTRY_MAX_DOM, struct.pack("<q", int(round(max(eff_dom, tgt_dom) * 100000))))
        write(off + ow.NAVAL_DOM_ENTRY_SHARE, struct.pack("<q", int(round(share * 100000))))


class TestNavalTopology(unittest.TestCase):
    def setUp(self):
        nt._LAST_SNAPSHOT.clear()

    def test_build_naval_topology_alerts_delta_and_cap_vs_cnt(self):
        base = 0x140000000
        arr_ptr = 0x10000
        mem = {}
        # cap=4, cnt=2 验证按 +0x4C 读取真实元素数而非 +0x48 capacity
        _put_region(
            mem, base, arr_ptr, 76, 0x20000, 0x30000, 0x40000, 100.0, 4,
            [(1, 400.0, 400.0, 0.40), (2, 600.0, 600.0, 0.60)],
        )
        fake_p = SimpleNamespace(
            pid=1001, base=base,
            read=lambda addr, n: bytes(mem.get(addr + i, 0) for i in range(n)),
        )
        tfs_map = {
            0x50000: [{"ships": 60, "activity": 0, "regions": 0, "mission_name": "none"}],
            0x60000: [{"ships": 20, "activity": 1, "regions": 2, "mission_name": "none"}],
            0x70000: [{"ships": 15, "activity": 2, "regions": 0, "mission_name": "none"}],  # 改装中
            0x80000: [{"ships": 30, "activity": 0, "regions": 0, "mission": 8, "mission_name": "reserve", "is_reserve": True}],
        }
        fake_nw = SimpleNamespace(
            region_table=lambda _g: (305, arr_ptr, 0),
            fleet_task_forces=lambda _g, fp: tfs_map.get(fp, []),
        )
        fake_g = SimpleNamespace(
            p=fake_p,
            _c=lambda tag: SimpleNamespace(tag="USA", tag_id=1),
            faction=lambda tag: {"members": ["USA"]},
            wars=lambda tag: {"enemies": ["JAP"]},
            tags=lambda: ["USA", "JAP"],
            date=lambda: {"raw": 1000},
            fleets=lambda tag: [
                {"name": "Atlantic Fleet", "ptr": "0x50000"},
                {"name": "Battle Force", "ptr": "0x60000"},
                {"name": "Refit Squadron", "ptr": "0x70000"},
                {"name": "Reserve Fleet", "ptr": "0x80000"},
            ],
        )

        res1 = nt.build_naval_topology(fake_g, "USA", regions=[76], nw_mod=fake_nw)
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["regions"][0]["status"], "red")
        self.assertEqual(res1["summary"]["red_regions"], [76])
        self.assertEqual(res1["summary"]["idle_major_fleets"], ["Atlantic Fleet"])
        self.assertEqual(res1["summary"]["active_ships"], 95)
        self.assertEqual(res1["summary"]["reserve_ships"], 30)
        self.assertEqual(res1["summary"]["in_repair"], 20)
        self.assertTrue(any("闲置主力" in a for a in res1["summary"]["alerts"]))
        self.assertTrue(any("红海" in a for a in res1["summary"]["alerts"]))

        # 正常合编（总船数不变）：不应误报掉船，标记 reorganized=True
        tfs_map[0x50000] = [{"ships": 70, "activity": 0, "regions": 0, "mission_name": "none"}]
        tfs_map[0x60000] = [{"ships": 10, "activity": 1, "regions": 2, "mission_name": "none"}]
        res_reorg = nt.build_naval_topology(fake_g, "USA", regions=[76], nw_mod=fake_nw)
        self.assertEqual(res_reorg["delta"]["total_delta"], 0)
        self.assertEqual(res_reorg["delta"]["losses"], [])
        self.assertTrue(res_reorg["delta"]["reorganized"])

        # 真实掉船 10 艘
        tfs_map[0x50000] = [{"ships": 60, "activity": 0, "regions": 0, "mission_name": "none"}]
        res2 = nt.build_naval_topology(fake_g, "USA", regions=[76], nw_mod=fake_nw)
        self.assertEqual(res2["delta"]["total_delta"], -10)
        self.assertEqual(res2["delta"]["losses"][0]["fleet"], "Atlantic Fleet")
        self.assertTrue(any("掉船" in a for a in res2["summary"]["alerts"]))

        # 读档日期回跳：基线自动重置，不误报
        fake_g.date = lambda: {"raw": 500}
        res_reload = nt.build_naval_topology(fake_g, "USA", regions=[76], nw_mod=fake_nw)
        self.assertFalse(res_reload["delta"]["has_baseline"])

    def test_zero_based_tags_status_thresholds_and_over_260_scan(self):
        base = 0x140000000
        arr_ptr = 0x10000
        mem = {}
        # 0-based _tags 含空槽 None：tid=2->USA, tid=3->JAP, tid=4->SPR(中立)
        # r42: 仅有中立国 SPR -> 必须判 neutral_only，绝非 green
        _put_region(mem, base, arr_ptr, 42, 0x21000, 0x31000, 0x41000, 250.0, 2, [(4, 300.0, 300.0, 0.55)])
        # r47: 仅有我方 USA=280 < 1.5*250(375) -> 必须判 insufficient，绝非 green
        _put_region(mem, base, arr_ptr, 47, 0x22000, 0x32000, 0x42000, 250.0, 2, [(2, 280.0, 280.0, 0.528)])
        # r279 (>260 突破硬截断): 我方 450 + 中立 500 + 敌方 50 -> 对敌占比 90% 且 >= 150 -> 必须判 green（不被中立污染）
        _put_region(
            mem, base, arr_ptr, 279, 0x23000, 0x33000, 0x43000, 100.0, 4,
            [(2, 450.0, 450.0, 0.45), (4, 500.0, 500.0, 0.50), (3, 50.0, 50.0, 0.05)],
        )
        # r280: 我方 400 无敌军（战时我方绿海，自动扫描不得遗漏）
        _put_region(mem, base, arr_ptr, 280, 0x24000, 0x34000, 0x44000, 200.0, 2, [(2, 400.0, 400.0, 0.667)])

        fake_p = SimpleNamespace(
            pid=2002, base=base,
            read=lambda addr, n: bytes(mem.get(addr + i, 0) for i in range(n)),
        )
        fake_nw = SimpleNamespace(
            region_table=lambda _g: (305, arr_ptr, 0),
            valid_regions=lambda _g: [42, 47, 279, 280],
            fleet_task_forces=lambda _g, fp: [],
        )
        fake_g = SimpleNamespace(
            p=fake_p,
            _tags=["---", None, "USA", "JAP", "SPR"],
            _load_tags=lambda: None,
            _c=lambda tag: SimpleNamespace(tag="USA", tag_id=2),
            faction=lambda tag: {"members": ["USA"]},
            wars=lambda tag: {"enemies": ["JAP"]},
            fleets=lambda tag: [],
        )

        # 指定读取全部 4 个区域校验状态机
        res_all = nt.build_naval_topology(fake_g, "USA", regions=[42, 47, 279, 280], nw_mod=fake_nw)
        by_id = {r["region_id"]: r for r in res_all["regions"]}
        self.assertEqual(by_id[42]["status"], "neutral_only")
        self.assertEqual(by_id[47]["status"], "insufficient")
        self.assertTrue(by_id[47]["below_threshold"])
        self.assertEqual(by_id[279]["status"], "green")
        self.assertEqual(by_id[279]["ally_vs_enemy_share"], 0.9)
        self.assertEqual(by_id[279]["neutral_power"], 500.0)
        self.assertEqual(by_id[280]["status"], "green")

        # 自动扫描（regions=None）：突破 260，包含 47/279/280，跳过纯中立 42
        res_auto = nt.build_naval_topology(fake_g, "USA", nw_mod=fake_nw)
        auto_ids = [r["region_id"] for r in res_auto["regions"]]
        self.assertEqual(auto_ids, [47, 279, 280])
        self.assertEqual(res_auto["summary"]["green_regions"], [279, 280])
        self.assertEqual(res_auto["summary"]["insufficient_regions"], [47])


if __name__ == "__main__":
    unittest.main()
