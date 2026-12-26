# -*- coding: utf-8 -*-
"""第二/三阶段实战推进 12 项问题（fix/plan-front @ 05da391）纯离线零注入回归测试。

覆盖项：
  #1  零注入 active_grand_doctrines + unlock_doctrine 防覆写护栏 + 清除“第二门 Grand Doctrine”误导文案
  #2  _scan_country_locked 首次遇到 org==0.0 / str==0.0 新模板不抛 KeyError
  #3  spearhead_tactical_step 双矛头对同一无守军空省跨军共享 2 师上限防过杀
  #4  纯矛头军二线滞留自动安全贴线前推（spearhead_front_advance）
  #5  move_divisions 支持集团军名解析 + 同省停攻打断移动/红泡进攻
  #6  零注入 active_character_advisors（CCountryCharacters+0x58）+ 槽满/未核验 flag 过滤 + service_by_requirement 严格大于
  #7  红点 Compact 动词 set_production、真实 PRESETS 键名、XP 消费宽限与 execute_plan 末尾 remaining_blocking 实时刷新
  #8  BT_EXTRA 补齐 rail_way(19649) 消除 ?#3~?#7 + 简报显示合并座数 ×N + 事件 $key$ 与国家占位符展开
  #9  CCountry+0x548 逐省真实控制图 + front_state 纳入 spearhead_rows + 禁止矛头互打友军省
  #10 move_divisions 多跳防原生最短路穿敌捷径自动下发安全中继跳（safe_relay）
  #11 La Resistance 旧加解密 6 项科技过滤/拦截 + 同州复排 add_construction 合并计数识别
  #12 零注入 CVariables 哈希表读取 + GER_inner_circle.01 动态核心圈顾问与 [GER.GetTheUSSRName] 解析
"""
import os
import struct
import sys
import types
import unittest
from unittest import mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CALLING = os.path.join(ROOT, "calling")
if CALLING not in sys.path:
    sys.path.insert(0, CALLING)


class _MemProc:
    """轻量纯内存模拟进程（用于零注入结构偏移单测）。"""

    def __init__(self, pid=42424, base=0x7FF600000000):
        self.pid = pid
        self.base = base
        self._buf = {}  # addr -> bytes

    def put(self, addr, data):
        self._buf[int(addr)] = bytes(data)

    def put_stdstring(self, addr, text):
        b = text.encode("utf-8")
        if len(b) < 16:
            buf = b.ljust(16, b"\x00") + struct.pack("<QQ", len(b), 15)
            self.put(addr, buf)
        else:
            heap = addr + 0x1000000
            self.put(heap, b + b"\x00")
            buf = struct.pack("<QQQQ", heap, 0, len(b), len(b) | 15)
            self.put(addr, buf)

    def read(self, addr, size):
        addr = int(addr)
        size = int(size)
        out = bytearray(size)
        for base_a, chunk in self._buf.items():
            end_a = base_a + len(chunk)
            lo = max(addr, base_a)
            hi = min(addr + size, end_a)
            if lo < hi:
                out[lo - addr : hi - addr] = chunk[lo - base_a : hi - base_a]
        return bytes(out)

    def try_read(self, addr, size):
        return self.read(addr, size)

    def u64(self, addr):
        return struct.unpack("<Q", self.read(addr, 8))[0]

    def i64(self, addr):
        return struct.unpack("<q", self.read(addr, 8))[0]

    def i32(self, addr):
        return struct.unpack("<i", self.read(addr, 4))[0]

    def u32(self, addr):
        return struct.unpack("<I", self.read(addr, 4))[0]

    def u8(self, addr):
        return self.read(addr, 1)[0]

    def stdstring(self, addr):
        raw = self.read(addr, 0x20)
        sz, cap = struct.unpack_from("<QQ", raw, 0x10)
        if sz > 512 or cap > 1024:
            return ""
        if cap < 16:
            return raw[:sz].decode("utf-8", "replace")
        ptr = struct.unpack_from("<Q", raw, 0)[0]
        return self.read(ptr, sz).decode("utf-8", "replace")


class TestStage2And3Fixes20261206(unittest.TestCase):
    """覆盖第二/三阶段实战推进报告中的全部 12 项问题。"""

    # ------------------------------------------------------------------ #1
    def test_01_active_grand_doctrines_and_overwrite_guard(self):
        import offsets as O
        from domains.overview import OverviewMixin
        from domains.research import ResearchMixin

        p = _MemProc()
        gs = 0x20000000
        doc_mgr = 0x21000000
        mgr_base = 0x22000000
        arr_data = 0x23000000
        tpl_army = 0x24000000
        tpl_air = 0x24001000
        p.put(gs + O.GS_DOCTRINE_MGR, struct.pack("<Q", doc_mgr))
        p.put(doc_mgr + O.DOC_MGR_BASE, struct.pack("<Q", mgr_base))
        p.put(doc_mgr + O.DOC_MGR_COUNT, struct.pack("<i", 10))
        entry = mgr_base + 1 * O.DOC_ENTRY_STRIDE
        p.put(entry + O.DOC_ACTIVE_ARR, struct.pack("<Q", arr_data))
        p.put(entry + O.DOC_ACTIVE_COUNT, struct.pack("<i", 4))
        p.put(arr_data + 0 * O.DOC_ACTIVE_STRIDE + O.DOC_ACTIVE_TPL, struct.pack("<Q", tpl_army))
        p.put(arr_data + 2 * O.DOC_ACTIVE_STRIDE + O.DOC_ACTIVE_TPL, struct.pack("<Q", tpl_air))
        p.put_stdstring(tpl_army + O.DOC_TPL_KEY, "GRAND_DOCTRINE_MOBILE_WARFARE")
        p.put_stdstring(tpl_air + O.DOC_TPL_KEY, "GRAND_DOCTRINE_BATTLEFIELD_SUPPORT")

        class _FakeG(ResearchMixin, OverviewMixin):
            def __init__(self):
                self.p = p
                self.gamestate = gs
                self._tag2idx = [0, 1, 2]

            def _c(self, tag=None):
                return types.SimpleNamespace(tag="GER", tag_id=1, experience={"army": 300.0, "navy": 200.0, "air": 300.0})

            def _doctrine_templates(self):
                return {
                    "GRAND_DOCTRINE_MOBILE_WARFARE": tpl_army,
                    "GRAND_DOCTRINE_SUPERIOR_FIREPOWER": 0x24002000,
                    "GRAND_DOCTRINE_FLEET_IN_BEING": 0x24003000,
                }

        g = _FakeG()
        ad = g.active_grand_doctrines("GER")
        self.assertTrue(ad["ok"])
        self.assertEqual(ad["by_service"]["army"], "mobile_warfare")
        self.assertIsNone(ad["by_service"]["navy"])
        self.assertEqual(ad["by_service"]["air"], "battlefield_support")

        # 覆盖切换另一门陆军大宗派 -> 默认硬拒绝
        r_blk = g.unlock_doctrine("superior_firepower")
        self.assertFalse(r_blk["ok"])
        self.assertEqual(r_blk["blocked_by"], "grand_doctrine_already_assigned")
        self.assertEqual(r_blk["current_doctrine"], "mobile_warfare")

        # 重复解锁当前已激活大宗派 -> 幂等返回 already_active=True
        r_same = g.unlock_doctrine("mobile_warfare")
        self.assertTrue(r_same["ok"])
        self.assertTrue(r_same["already_active"])

        # 显式 force_switch=True -> 放行到 cmdwin
        fake_cw = types.SimpleNamespace(
            can_unlock_doctrine=mock.MagicMock(side_effect=[True, False]),
            make_unlock_doctrine=mock.MagicMock(return_value=0x5555),
            post_drained=mock.MagicMock(return_value={"posted": 1, "drained": True}),
        )
        with mock.patch.dict(sys.modules, {"cmdwin": fake_cw}):
            r_sw = g.unlock_doctrine("superior_firepower", force_switch=True)
        self.assertTrue(r_sw["ok"])
        self.assertTrue(r_sw["assigned"])
        self.assertEqual(r_sw["switched_from"], "mobile_warfare")

        # overview 不再包含“第二门 Grand Doctrine”误导文案
        self.assertNotIn("第二门", OverviewMixin.SPEND_HINT["army"])
        alerts = g._light_alerts(
            "GER",
            {"political_power": 50, "experience": {"army": 220.0, "navy": 180.0, "air": 250.0}},
            [],
            "some_focus",
            _cons=[{"factories": 15}],
            _slots=[{"slot": 0, "slot_busy": True}],
            _fcounts={"mil_free": 0, "dock_total": 0, "dock_free": 0},
        )
        joined = "\n".join(alerts)
        self.assertNotIn("第二门", joined)
        self.assertIn("已有主宗派勿覆盖", joined)
        self.assertIn("初始海军大宗派", joined)

    # ------------------------------------------------------------------ #2
    def test_02_scan_country_locked_zero_org_new_template_no_keyerror(self):
        from micro import front_state as FS

        p = _MemProc(pid=99887)
        cptr = 0x30000000
        d_arr = 0x30001000
        d_ptr = 0x30002000
        pr_ptr = 0x30003000
        tmpl_ptr = 0x30009999
        # CCountry+0x290 (CO_ARMIES): 1 division
        p.put(cptr + 0x290, struct.pack("<Qii", d_arr, 1, 1))
        p.put(d_arr, struct.pack("<Q", d_ptr))
        p.put(d_ptr + 0x100, struct.pack("<Q", pr_ptr))
        p.put(pr_ptr + 0xA4, struct.pack("<i", 1234))
        # org = 0.0, str = 0.0, oos = 0, template = tmpl_ptr
        p.put(d_ptr + 0x428, struct.pack("<q", 0))
        p.put(d_ptr + 0x420, struct.pack("<q", 0))
        p.put(d_ptr + 0x498, struct.pack("<i", 0))
        p.put(d_ptr + 0x3B8, struct.pack("<Q", tmpl_ptr))

        g = types.SimpleNamespace(
            p=p,
            _c=lambda tag=None: types.SimpleNamespace(ptr=cptr, tag="SOV"),
            player=lambda: types.SimpleNamespace(ptr=cptr, tag="SOV"),
        )
        FS._PEAK_ORG.pop((p.pid, tmpl_ptr), None)
        FS._PEAK_STR.pop((p.pid, tmpl_ptr), None)
        with mock.patch("fastmem.read_batch", return_value=None):
            rows = FS._scan_country_locked(g, "SOV")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["org"], 0.0)
        self.assertEqual(rows[0]["org_pct"], 0.0)
        self.assertEqual(rows[0]["str_pct"], 0.0)

    # ------------------------------------------------------------------ #3 & #4 & #9(tactics)
    def test_03_04_09_spearhead_empty_tile_cap_rear_advance_and_no_friendly_fire(self):
        from micro import tactics as TAC

        # 场景 A (#3): 双矛头军 (army_a 3师, army_b 5师) 同拍邻接同一个无守军空省 9533
        sp_rows = [
            {"ptr": 0x1000 + i, "prov": 100, "moving": False, "org_pct": 0.9, "str_pct": 0.95, "str": 200.0, "oos": 0, "army_key": "army_a", "army_ptr": 0xA}
            for i in range(3)
        ] + [
            {"ptr": 0x2000 + i, "prov": 101, "moving": False, "org_pct": 0.9, "str_pct": 0.95, "str": 200.0, "oos": 0, "army_key": "army_b", "army_ptr": 0xB}
            for i in range(5)
        ]
        st = {
            "target_tag": "SOV",
            "owners": {100: "GER", 101: "GER", 9533: "SOV"},
            "own_tags": {"GER"},
            "enemy_provs": {9533},
            "border": [100, 101],
            "adj": {100: [9533], 101: [9533], 9533: [100, 101]},
            "ptype": {100: "land", 101: "land", 9533: "land"},
            "terrain": {},
            "ours_by": {},
            "theirs_by": {},
            "spearhead_rows": sp_rows,
            "friendly_occupied_provs": {100, 101},
        }
        tasks = [
            {"key": "army_a", "ptr": "0xa", "mode": "encircle", "max_tiles": 2},
            {"key": "army_b", "ptr": "0xb", "mode": "encircle", "max_tiles": 2},
        ]
        with mock.patch("divreserve.get_spearhead_tasks", return_value=tasks), \
             mock.patch("doctrine.Theatre", side_effect=RuntimeError("offline")):
            res = TAC.spearhead_tactical_step(mock.MagicMock(), st, dry_run=True)
        total_to_9533 = sum(
            1 for t in res["tasks"] for m in t["moves"] if m.get("to") == 9533 and m.get("kind") == "spearhead_attack"
        )
        self.assertEqual(total_to_9533, 2, "空省跨军叠加必须封顶为 2 师")
        self.assertEqual(res["tasks"][1]["summary"][0]["status"], "skipped_already_claimed")

        # 场景 B (#4): 纯矛头军滞留二线 10 (10 -> 11 -> 12 邻接敌省 20)
        rear_rows = [
            {"ptr": 0x3000 + i, "prov": 10, "moving": False, "org_pct": 0.9, "str_pct": 0.95, "str": 200.0, "oos": 0, "army_key": "army_7", "army_ptr": 0x7}
            for i in range(4)
        ]
        st_rear = {
            "target_tag": "SOV",
            "owners": {10: "GER", 11: "GER", 12: "GER", 20: "SOV"},
            "own_tags": {"GER"},
            "enemy_provs": {20},
            "border": [12],
            "adj": {10: [11], 11: [10, 12], 12: [11, 20], 20: [12]},
            "ptype": {10: "land", 11: "land", 12: "land", 20: "land"},
            "terrain": {},
            "ours_by": {},
            "theirs_by": {},
            "spearhead_rows": rear_rows,
            "friendly_occupied_provs": {10},
        }
        with mock.patch("divreserve.get_spearhead_tasks", return_value=[{"key": "army_7", "ptr": "0x7", "mode": "breakthrough", "max_tiles": 2}]), \
             mock.patch("doctrine.Theatre", side_effect=RuntimeError("offline")), \
             mock.patch("mapdata.build_adjacency", return_value=st_rear["adj"]), \
             mock.patch("mapdata.load_definitions", return_value=({}, st_rear["ptype"])):
            res_r = TAC.spearhead_tactical_step(mock.MagicMock(), st_rear, dry_run=True)
        self.assertEqual(res_r["tasks"][0]["status"], "advancing_to_front")
        self.assertEqual(len(res_r["tasks"][0]["moves"]), 4)
        self.assertTrue(all(m["kind"] == "spearhead_front_advance" and m["to"] == 12 for m in res_r["tasks"][0]["moves"]))

        # 场景 C (#9 防友军乒乓互打): 3701 和 3704 即使误标在 enemy_provs 中，只要友军矛头驻守且无敌军，绝不互打
        ff_rows = [
            {"ptr": 0x4001, "prov": 3701, "moving": False, "org_pct": 0.9, "str_pct": 0.9, "str": 200.0, "oos": 0, "army_key": "a7", "army_ptr": 0x7},
            {"ptr": 0x4002, "prov": 3704, "moving": False, "org_pct": 0.9, "str_pct": 0.9, "str": 200.0, "oos": 0, "army_key": "a8", "army_ptr": 0x8},
        ]
        st_ff = {
            "target_tag": "SOV",
            "owners": {3701: "SOV", 3704: "SOV"},
            "own_tags": {"GER"},
            "enemy_provs": {3701, 3704},
            "border": [],
            "adj": {3701: [3704], 3704: [3701]},
            "ptype": {3701: "land", 3704: "land"},
            "terrain": {},
            "ours_by": {},
            "theirs_by": {},
            "spearhead_rows": ff_rows,
            "friendly_occupied_provs": {3701, 3704},
        }
        with mock.patch("divreserve.get_spearhead_tasks", return_value=[
            {"key": "a7", "ptr": "0x7", "mode": "encircle"},
            {"key": "a8", "ptr": "0x8", "mode": "encircle"},
        ]), mock.patch("doctrine.Theatre", side_effect=RuntimeError("offline")):
            res_ff = TAC.spearhead_tactical_step(mock.MagicMock(), st_ff, dry_run=True)
        self.assertEqual(res_ff["orders"], 0, "绝不允许矛头对友军驻守省下发乒乓进攻")

    # ------------------------------------------------------------------ #5 & #10
    def test_05_10_move_divisions_army_name_halt_and_safe_relay(self):
        from micro import pathing

        # #5a: 集团军中文名解析
        g = types.SimpleNamespace(
            p=_MemProc(),
            _inj=object(),
            cmd=types.SimpleNamespace(post=mock.MagicMock(return_value=1)),
            player=lambda: types.SimpleNamespace(tag="GER", ptr=0x1000),
            faction_members=lambda: {"members": ["GER"]},
            _resolve_orders_group=lambda name, tag=None: (0x1B4FE03AB90, None, []) if name == "第7集团军" else (None, "not found", []),
        )
        with mock.patch("armyops.group_divisions", return_value=[0xD1]) as m_gd, \
             mock.patch("unitorders.province_of", return_value=11670), \
             mock.patch("unitorders.movement", return_value=[6727]), \
             mock.patch("unitorders.build_move", return_value=(0x9999, None)) as m_bm:
            # #5b: 正在强攻 6727 的师，对同省 11670 调 move_divisions -> 发送停攻指令而非跳过
            res = pathing.move_divisions(g, orders_group="第7集团军", province=11670, wait=0.0, force=True)
        m_gd.assert_called_once_with(g, 0x1B4FE03AB90)
        self.assertTrue(res["ok"])
        self.assertEqual(res["accepted"], 1)
        self.assertTrue(res["divisions"][0]["halted"])
        self.assertEqual(res["divisions"][0]["cancelled_target"], 6727)
        self.assertEqual(m_bm.call_args[0][2], 11670)

        # 未移动的师同省仍跳过
        with mock.patch("unitorders.province_of", return_value=11670), \
             mock.patch("unitorders.movement", return_value=[]):
            res_idle = pathing.move_divisions(g, divisions=[0xD1], province=11670, wait=0.0, force=True)
        self.assertEqual(res_idle["accepted"], 0)
        self.assertEqual(res_idle["divisions"][0]["note"], "already in the target province")

        # 未知集团军名返回清晰错误而非 TypeError
        res_bad = pathing.move_divisions(g, orders_group="不存在军", province=100, wait=0.0, force=True)
        self.assertFalse(res_bad["ok"])
        self.assertEqual(res_bad["blocked_by"], "invalid_orders_group")

        # #10: 存在原生穿敌近路时自动选最远安全中继跳
        # 拓扑: 1 - 99(SOV敌省) - 4 (最短2跳穿敌!)
        # 安全绕路: 1 - 2(GER) - 3(GER) - 4(GER) (3跳安全)
        adj = {
            1: [99, 2],
            99: [1, 4],
            2: [1, 3],
            3: [2, 4],
            4: [99, 3],
        }
        ptype = {k: "land" for k in adj}
        owners = {1: "GER", 2: "GER", 3: "GER", 4: "GER", 99: "SOV"}
        relay, used, rem = pathing._pick_safe_relay(1, [2, 3, 4], owners, {"GER"}, adj, ptype)
        self.assertTrue(used)
        self.assertEqual(relay, 3)  # 1->2->3 无穿敌近路（经过99要 1-99-4-3 3跳 > 2跳）
        self.assertEqual(rem, 1)

        # 纯安全腹地（无敌省捷径）直发终点
        owners_safe = {1: "GER", 2: "GER", 3: "GER", 4: "GER", 99: "GER"}
        relay2, used2, rem2 = pathing._pick_safe_relay(1, [2, 3, 4], owners_safe, {"GER"}, adj, ptype)
        self.assertFalse(used2)
        self.assertEqual(relay2, 4)

        with mock.patch("mapdata.build_adjacency", return_value=adj), \
             mock.patch("mapdata.load_definitions", return_value=({}, ptype)), \
             mock.patch("mapdata.province_controller_map", return_value=owners), \
             mock.patch("unitorders.province_of", return_value=1), \
             mock.patch("unitorders.movement", return_value=[2, 3]), \
             mock.patch("unitorders.build_move", return_value=(0x8888, None)) as m_bm2:
            res_rel = pathing.move_divisions(g, divisions=[0xD1], province=4, wait=0.0, force=True)
        self.assertTrue(res_rel["ok"])
        self.assertEqual(m_bm2.call_args[0][2], 3, "应下发安全中继省 3 而非直接发 4")
        self.assertTrue(res_rel["divisions"][0]["safe_relay"])
        self.assertEqual(res_rel["divisions"][0]["relay_hop"], 3)
        self.assertEqual(res_rel["divisions"][0]["final_target"], 4)

    # ------------------------------------------------------------------ #6
    def test_06_active_character_advisors_slot_full_and_law_strict_gt(self):
        import offsets as O
        from domains.politics import PoliticsMixin

        p = _MemProc()
        cptr = 0x40000000
        cc = 0x41000000
        arr = 0x42000000
        adv1 = 0x43000000  # ludwig_beck / army_chief
        adv2 = 0x43001000  # erwin_rommel / high_command
        p.put(cptr + O.CO_CHARACTERS, struct.pack("<Q", cc))
        p.put(cc + O.CC_ACTIVE_ADVISORS, struct.pack("<Qii", arr, 2, 2))
        p.put(arr, struct.pack("<QQ", adv1, adv2))
        p.put_stdstring(adv1 + O.ADV_TOKEN, "ludwig_beck")
        p.put_stdstring(adv1 + O.ADV_SLOT, "army_chief")
        p.put_stdstring(adv2 + O.ADV_TOKEN, "erwin_rommel")
        p.put_stdstring(adv2 + O.ADV_SLOT, "high_command")

        class _FakePol(PoliticsMixin):
            def __init__(self, ws=0.60):
                self.p = p
                self._ws = ws

            def _c(self, tag=None):
                return types.SimpleNamespace(
                    ptr=cptr, tag="GER", political_power=300,
                    summary=lambda: {"political_power": 300, "war_support": self._ws},
                )

            def politics(self, tag=None):
                return {"political_power": 300, "ruling_ideology": "fascism", "active_ideas": ["extensive_conscription"]}

            def _idea_entries(self, tag=None, which="all"):
                return [{"key": "service_by_requirement", "ptr": 0x1, "category": 0x2}]

        g60 = _FakePol(ws=0.60)
        ca = g60.active_character_advisors("GER")
        self.assertEqual(ca["source"], "memory_zero_inject")
        self.assertTrue(ca["slots"]["army_chief"]["full"])
        self.assertFalse(ca["slots"]["high_command"]["full"])

        fake_adv_rows = [
            {"character": "GER_erwin_rommel", "idea_token": "erwin_rommel", "slot": "high_command", "cost": 150, "traits": []},
            {"character": "GER_walther_von_brauchitsch", "idea_token": "walther_von_brauchitsch", "slot": "army_chief", "cost": 150, "traits": []},
            {"character": "GER_albert_speer", "idea_token": "speer", "slot": "political_advisor", "cost": 150, "traits": [],
             "visible_block": "has_country_flag = GER_reinstated_nazi_leadership"},
        ]
        with mock.patch("advisors.load_advisors", return_value=fake_adv_rows), \
             mock.patch("combat.at_war", return_value=True), \
             mock.patch("legality._state", return_value={"focuses": set(), "ideology": "fascism"}):
            cat = g60.idea_catalog("GER")
        by_k = {x["key"]: x for x in cat["items"]}
        self.assertTrue(by_k["GER_erwin_rommel"]["active"])
        self.assertFalse(by_k["GER_walther_von_brauchitsch"]["available"])
        self.assertTrue(by_k["GER_walther_von_brauchitsch"]["slot_full"])
        self.assertFalse(by_k["GER_albert_speer"]["available"])
        self.assertTrue(by_k["GER_albert_speer"]["trigger_unverified"])
        # service_by_requirement 严格大于 0.60 -> 0.60 不可用
        self.assertFalse(by_k["service_by_requirement"]["available"])

        g61 = _FakePol(ws=0.61)
        with mock.patch("advisors.load_advisors", return_value=[]), \
             mock.patch("combat.at_war", return_value=True):
            cat61 = g61.idea_catalog("GER")
        sbr = [x for x in cat61["items"] if x["key"] == "service_by_requirement"][0]
        self.assertTrue(sbr["available"])

    # ------------------------------------------------------------------ #7
    def test_07_reddots_presets_verbs_xp_grace_and_plan_refresh(self):
        import designmeta
        from autopilot.reddots import engine as reddots
        from mcp_server.compact import runner as turnengine

        reddots.reset_state()
        presets = set(designmeta.PRESETS.keys())
        self.assertIn("med_tank_1940", presets)
        self.assertIn("fighter_1940_meta", presets)
        self.assertIn("cas_1938", presets)
        self.assertIn("dd_cheap_screen", presets)
        self.assertIn("sub_raider_1940", presets)

        xp_box = {"army": 430.0, "navy": 200.0, "air": 435.0}
        mil_idle_box = [2]

        def _make_g():
            return types.SimpleNamespace(
                p=types.SimpleNamespace(pid=77701),
                player_tag=lambda: "GER",
                player=lambda: types.SimpleNamespace(
                    tag="GER", political_power=50, civilian_factories=10,
                    military_factories=10, naval_dockyards=4, experience=dict(xp_box),
                ),
                date=lambda: {"text": "1941.07.17.01", "raw": 17000000},
                current_focus=lambda: "GER_focus_x",
                research_slots=lambda: [{"slot": 0, "slot_busy": True}],
                production_lines=lambda *a, **kw: [],
                construction_queue=lambda *a, **kw: [{"factories": 10}],
                factory_allocation=lambda *a, **kw: {
                    "source": "engine_production_status",
                    "military_available": 10, "military_used": 10 - mil_idle_box[0], "military_idle": mil_idle_box[0],
                    "naval_available": 4, "naval_used": 2, "naval_idle": 2,
                },
                unassigned_divisions=lambda *a, **kw: [],
                equipment_stockpile=lambda *a, **kw: {"totals_by_equipment": {}},
                conveyors=lambda *a, **kw: [],
                decisions=lambda *a, **kw: [],
                active_grand_doctrines=lambda *a, **kw: {
                    "ok": True, "by_service": {"army": "mobile_warfare", "navy": "convoy_raiding", "air": "battlefield_support"},
                },
            )

        g = _make_g()
        with mock.patch("peacewin.live_conference_readonly", return_value=None), \
             mock.patch("events_win.pending", return_value=[]), \
             mock.patch("macros._pick_template_for_role", return_value=("Inf", None)), \
             mock.patch("macros._read_template_comp", return_value={"line": {"infantry": 9, "artillery_brigade": 3}}), \
             mock.patch("autopilot.reddots.engine._is_at_war", return_value=False):
            ev1 = reddots.evaluate(g, fast=True)
            by_code = {x["code"]: x for x in ev1["blocking"]}
            self.assertIn("set_production(", by_code["IDLE_MIL"]["suggested_actions"][0])
            self.assertIn("med_tank_1940", by_code["ARMY_XP_CAP"]["suggested_actions"][0])
            self.assertIn("fighter_1940_meta", by_code["AIR_XP_CAP"]["suggested_actions"][0])
            self.assertIn("cas_1938", by_code["AIR_XP_CAP"]["suggested_actions"][0])
            self.assertIn("dd_cheap_screen", by_code["NAVY_XP_CAP"]["suggested_actions"][0])
            # 三军均已有大宗派，绝不建议 unlock_doctrine
            for xc in ("ARMY_XP_CAP", "NAVY_XP_CAP", "AIR_XP_CAP"):
                self.assertFalse(any("unlock_doctrine" in a for a in by_code[xc]["suggested_actions"]))

            # 消耗空军 XP: 435 -> 335（仍 >= 280，但单次消费 100 >= 40）-> 自动 7 天宽限，不再立刻二次阻断
            xp_box["air"] = 335.0
            ev2 = reddots.evaluate(g, fast=True)
            self.assertNotIn("AIR_XP_CAP", {x["code"] for x in ev2["blocking"]})

        # execute_plan 末尾实时刷新 remaining_blocking
        with mock.patch("mcp_server.compact.runner._version_guard", return_value=(True, None)), \
             mock.patch("mcp_server.compact.runner._process_alive", return_value=True), \
             mock.patch("mcp_server.compact.runner._window_guard", return_value=(True, None, {})), \
             mock.patch("mcp_server.compact.runner._dispatch_action", side_effect=[
                 {"ok": True, "remaining_blocking": ["AIR_XP_CAP"]},
                 {"ok": True, "spent": 100},
             ]), \
             mock.patch("autopilot.reddots.engine.evaluate", return_value={"ok": True, "blocking": []}):
            out_p = turnengine.execute_plan(
                g,
                {"actions": [
                    {"op": "ack_red_dot", "args": {"code": "PP_CAP", "reason": "留着切法案"}},
                    {"op": "design_equipment_preset", "args": {"preset": "fighter_1940_meta"}},
                ]},
                persist_state=False,
            )
        self.assertEqual(out_p["remaining_blocking"], [])
        self.assertEqual(out_p["results"][0]["raw"]["remaining_blocking"], [])

    # ------------------------------------------------------------------ #8 & #12
    def test_08_12_building_names_cvariables_and_event_scripted_loc(self):
        import events_win
        import offsets as O
        from domains.politics import PoliticsMixin

        # #8: BT_EXTRA 包含 rail_way 等 3 个补齐建筑
        self.assertEqual(O.BT_EXTRA[19649], "rail_way")
        self.assertEqual(O.BT_EXTRA[31319], "energy_infrastructure")
        self.assertEqual(O.BT_EXTRA[31370], "industrial_infrastructure")

        # #12: 零注入读取 CVariables 哈希表
        p = _MemProc()
        cptr = 0x50000000
        cvar = 0x51000000
        tbl = 0x52000000
        p.put(cptr + O.CO_VARIABLES, struct.pack("<Q", cvar))
        p.put(cvar + O.CVAR_TABLE, struct.pack("<Q", tbl))
        p.put(cvar + O.CVAR_COUNT, struct.pack("<i", 4))
        p.put(cvar + O.CVAR_MASK, struct.pack("<i", 7))
        vars_to_write = [
            (0, "ger_ascending_advisor", 1 * 100000),   # Todt
            (2, "ger_ascended_advisor_1", 6 * 100000),  # Hess
            (4, "ger_ascended_advisor_2", 4 * 100000),  # Himmler
            (6, "ger_ascended_advisor_3", 5 * 100000),  # Goebbels
        ]
        for slot_i, kname, raw_v in vars_to_write:
            b = tbl + slot_i * O.CVAR_STRIDE
            p.put(b, struct.pack("<II", 0x1234, 1))
            p.put_stdstring(b + O.CVAR_KEY_OFF, kname)
            p.put(b + O.CVAR_VAL_OFF, struct.pack("<q", raw_v))

        class _FakeVarG(PoliticsMixin):
            def __init__(self):
                self.p = p

            def _c(self, tag=None):
                return types.SimpleNamespace(ptr=cptr, tag="GER")

            def player_tag(self):
                return "GER"

            def politics(self, tag=None):
                return {"ruling_ideology": "communism" if tag == "SOV" else "fascism"}

        gv = _FakeVarG()
        cv = gv.country_variables("GER")
        self.assertEqual(cv["ger_ascending_advisor"], 1.0)
        self.assertEqual(cv["ger_ascended_advisor_1"], 6.0)
        self.assertEqual(cv["ger_ascended_advisor_2"], 4.0)
        self.assertEqual(cv["ger_ascended_advisor_3"], 5.0)

        # 脚本本地化与 $key$ 递归展开（纯离线注入假字典避免依赖安装目录）
        fake_loc = {
            "TOA_ven_blockade.1.t": "[FROM.GetName]封锁石油运输",
            "GER_fritz_todt": "$todt$",
            "todt": "弗里茨·托特",
            "GER_rudolf_hess": "鲁道夫·赫斯",
            "GER_heinrich_himmler": "海因里希·希姆莱",
            "GER_joseph_goebbels": "约瑟夫·戈培尔",
            "SOV_THE_USSR_NAME_COMMUNIST": "苏联",
        }
        with mock.patch.object(events_win, "_load_full_loc", return_value=fake_loc):
            self.assertEqual(
                events_win.resolve_loc_text("$TOA_ven_blockade.1.t$", lang="zh", g=gv, event_id="TOA_ven_blockade.2"),
                "委内瑞拉封锁石油运输",
            )
            self.assertEqual(
                events_win.resolve_loc_text("[JAP.GetNameDefCap]索要法属印度支那", lang="zh", g=gv),
                "日本索要法属印度支那",
            )
            self.assertEqual(
                events_win.resolve_loc_text("对[GER.GetTheUSSRName]作战", lang="zh", g=gv, root_tag="GER"),
                "对苏联作战",
            )
            self.assertEqual(
                events_win.resolve_loc_text("[GetAscendingAdvisorName]的崛起", lang="zh", g=gv, root_tag="GER"),
                "弗里茨·托特的崛起",
            )
            self.assertEqual(
                events_win.resolve_loc_text("替换[GetAscendedAdvisorName1]", lang="zh", g=gv, root_tag="GER"),
                "替换鲁道夫·赫斯",
            )
            ic = events_win.ger_inner_circle_slots(gv, lang="zh")
            self.assertEqual(ic["ascending"]["name"], "弗里茨·托特")
            self.assertEqual(ic["slot_2"]["name"], "海因里希·希姆莱")

    # ------------------------------------------------------------------ #9 (mapdata)
    def test_09_win_controller_map_reads_per_province_controller_areas(self):
        import mapdata
        import offsets_win as OW

        p = _MemProc()
        c_ger, c_sov = 0x60000000, 0x60010000
        a_ger_arr, a_sov_arr = 0x61000000, 0x61001000
        area_ger, area_sov = 0x62000000, 0x62001000
        p_ger_arr, p_sov_arr = 0x63000000, 0x63001000
        pr_11514, pr_441 = 0x64000000, 0x64001000

        # GER 实控省 11514；SOV 实控省 441（同一争议州 201 内）
        p.put(c_ger + OW.CO_CONTROLLER_AREAS, struct.pack("<Qii", a_ger_arr, 1, 1))
        p.put(a_ger_arr, struct.pack("<Q", area_ger))
        p.put(area_ger + OW.CA_PROVINCES, struct.pack("<Qii", p_ger_arr, 1, 1))
        p.put(p_ger_arr, struct.pack("<Q", pr_11514))
        p.put(pr_11514 + OW.PROV_ID, struct.pack("<i", 11514))

        p.put(c_sov + OW.CO_CONTROLLER_AREAS, struct.pack("<Qii", a_sov_arr, 1, 1))
        p.put(a_sov_arr, struct.pack("<Q", area_sov))
        p.put(area_sov + OW.CA_PROVINCES, struct.pack("<Qii", p_sov_arr, 1, 1))
        p.put(p_sov_arr, struct.pack("<Q", pr_441))
        p.put(pr_441 + OW.PROV_ID, struct.pack("<i", 441))

        g = types.SimpleNamespace(
            p=p,
            _tags=["---", "GER", "SOV"],
            _tag2idx=[0, 1, 2],
            _load_tags=lambda: None,
            country_ptrs=lambda: [0, c_ger, c_sov],
            gamestate=0,
        )
        with mock.patch("fastmem.read_batch", return_value=None):
            ctrl = mapdata._win_controller_map(g)
        self.assertEqual(ctrl[11514], "GER")
        self.assertEqual(ctrl[441], "SOV")

    # ------------------------------------------------------------------ #11
    def test_11_lar_crypto_filter_and_merged_construction_levels(self):
        import techdata
        from domains.economy_build import EconomyBuildMixin
        from domains.research import ResearchMixin

        # #11a: techdata 解析 allow_branch NOT has_dlc
        sample = """
            decryption = 1
            allow_branch = {
                NOT = { has_dlc = "La Resistance" }
            }
            research_cost = 1.5
            start_year = 1938
            folder = { name = electronics_folder position = { x = 0 y = 6 } }
            categories = { electronics decryption_tech }
        """
        parsed = techdata._parse_block(sample)
        self.assertIn("La Resistance", parsed["disabled_by_dlcs"])

        class _FakeRes(ResearchMixin):
            def __init__(self):
                self._tech_by_name = {"basic_decryption": 0x1, "radio": 0x2}

            def _load_tech_db(self, wait_s=0.0):
                pass

            def _c(self, tag=None):
                return types.SimpleNamespace(tag="GER", tag_id=1)

            def date(self):
                return {"year": 1941, "month": 10, "day": 6}

            def researched(self, tag=None):
                return []

            def research_slots(self, tag=None):
                return [{"slot": 0, "slot_busy": False}]

            def _has_la_resistance_dlc(self, tag=None):
                return True

        fake_defs = {
            "basic_decryption": {"category": "computing", "folder": "electronics_folder", "year": 1938,
                                 "categories": ["electronics"], "parents": [], "disabled_by_dlcs": ["La Resistance"]},
            "radio": {"category": "computing", "folder": "electronics_folder", "year": 1936,
                      "categories": ["electronics"], "parents": [], "disabled_by_dlcs": []},
        }
        gr = _FakeRes()
        with mock.patch("techdata.load", return_value=fake_defs):
            avail = gr.available_research("GER")
            self.assertNotIn("basic_decryption", avail)
            self.assertIn("radio", avail)
            r_start = gr.start_research("basic_decryption", slot=0)
            self.assertFalse(r_start["ok"])
            self.assertEqual(r_start["blocked_by"], "disabled_by_dlc")

        # #11b: 同州复排合并到已有 CBuildingProductionLine (len 不变但 levels 1 -> 3)
        queues = [
            [{"index": 0, "state": 66, "building": "arms_factory", "levels": 1, "factories": 15, "stalled": False, "state_slots_free": 13, "state_slots_free_after_queue": 12}],
            [{"index": 0, "state": 66, "building": "arms_factory", "levels": 3, "factories": 15, "stalled": False, "state_slots_free": 13, "state_slots_free_after_queue": 10}],
        ]

        class _FakeBld(EconomyBuildMixin):
            def __init__(self, qs):
                self._qs = list(qs)
                self._bld_by_key = {"arms_factory": {"id": 20002, "name": "arms_factory", "province_level": False}}
                self._bld_by_id = {20002: "arms_factory"}

            def _c(self, tag=None):
                return types.SimpleNamespace(tag="GER", tag_id=1)

            def _settle(self, s=0.1):
                pass

            def construction_queue(self, tag=None):
                return self._qs.pop(0)

        gb = _FakeBld(queues)
        fake_cw = types.SimpleNamespace(add_construction=mock.MagicMock(return_value={"ok": True, "cmd": 0x1234}))
        with mock.patch.dict(sys.modules, {"cmdwin": fake_cw}), \
             mock.patch("session.is_paused", return_value=True):
            rb = gb.add_construction(66, "arms_factory", level=2)
        self.assertTrue(rb["ok"])
        self.assertTrue(rb["merged_into_existing_line"])
        self.assertEqual(rb["levels_queued"], 2)
        self.assertEqual(rb["state_building_levels_before"], 1)
        self.assertEqual(rb["state_building_levels_after"], 3)

        # 满槽拒绝返回清晰 state_slots_free_after_queue=0 诊断
        q_full = [
            [{"index": 0, "state": 66, "building": "arms_factory", "levels": 13, "factories": 15, "stalled": False, "state_slots_free": 13, "state_slots_free_after_queue": 0}],
            [{"index": 0, "state": 66, "building": "arms_factory", "levels": 13, "factories": 15, "stalled": False, "state_slots_free": 13, "state_slots_free_after_queue": 0}],
        ]
        gb_full = _FakeBld(q_full)
        with mock.patch.dict(sys.modules, {"cmdwin": fake_cw}), \
             mock.patch("session.is_paused", return_value=False):
            rb_f = gb_full.add_construction(66, "arms_factory", level=1)
        self.assertFalse(rb_f["ok"])
        self.assertEqual(rb_f["state_slots_free_after_queue"], 0)
        self.assertIn("占满", rb_f["error"])

        # rail_way 仍被 add_construction 安全拒绝（仅在 BT_EXTRA 用于队列命名）
        with self.assertRaises(KeyError):
            gb_full.add_construction(66, "rail_way")


if __name__ == "__main__":
    unittest.main()
