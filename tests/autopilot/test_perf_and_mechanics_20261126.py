# -*- coding: utf-8 -*-
"""2026-11-26 性能审计（p1–p5）、实测机制修复（b1–b9）与伞降 PE 偏移构建器单测。"""
from __future__ import annotations

import os
import struct
import sys
import types
import unittest
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if not sys.path or sys.path[0] != _ROOT:
    if _ROOT in sys.path:
        sys.path.remove(_ROOT)
    sys.path.insert(0, _ROOT)

from tests.autopilot._fixtures import (  # noqa: E402
    API,
    DIP,
    OW,
    TE,
    AutopilotTestBase,
    FakeCountry,
    FakeProcess,
)


class TestAutopilotPerfAndMechanics20261126(AutopilotTestBase):
    """覆盖 2026-11-26 性能短路（p1–p5）、前线/战备/节油/清单（b1–b9）与伞降 PE 布局。"""

    # 1. 重构审计 #1: justifying() 0 正当化不穿透 3.8 GB 全堆扫描 + wargoal_quote 走 justifying_fast
    def test_perf20261126_p1_justifying_and_wargoal_quote_no_heap_scan(self):
        from domains.diplomacy_war import DiplomacyWarMixin

        scan_hits = []

        class _BombOI:
            live_instances = lambda self, cls: (scan_hits.append(("live", cls)) or [])  # noqa: E731
            deep_instances = lambda self, cls: (scan_hits.append(("deep", cls)) or [])  # noqa: E731

        cptr, dip_ptr, pol_ptr = 0x200000, 0x210000, 0x220000
        proc = FakeProcess(base=0x140000000, pid=77701, default_zero=True)
        proc.put_u64(cptr + DIP.WIN_CO_DIPLO_STATUS, dip_ptr)
        proc.put_u64(cptr + DIP.WIN_CO_POL_STATUS, pol_ptr)
        proc.put_i32(cptr + 8, 1)

        fake_g = types.SimpleNamespace(
            p=proc, oi=_BombOI(), tags=lambda: ["GER"],
            country=lambda t: FakeCountry(tag=t, ptr=cptr, pp=100.0),
        )

        # Windows 权威空: justifying() 直接短路返回 []，绝不触碰 live_instances / deep_instances
        with mock.patch("sys.platform", "win32"):
            self.assertEqual(DIP.justifying(fake_g), [])
        self.assertEqual(scan_hits, [])

        # include_queued=True 时允许显式诊断队列残留
        with mock.patch("sys.platform", "win32"):
            self.assertEqual(DIP.justifying(fake_g, include_queued=True), [])
        self.assertEqual(scan_hits, [("deep", "CGenerateWarGoalAction")])

        # wargoal_quote 在 Windows 下调用 justifying_fast(self, tag=src)，绝不调 justifying(self)
        called = []

        class _QuoteG(DiplomacyWarMixin):
            player = lambda self: FakeCountry(tag="GER")  # noqa: E731
            country = lambda self, t: FakeCountry(tag=t, pp=80.0)  # noqa: E731
            states = lambda self, t: [{"id": 7}]  # noqa: E731

        with mock.patch("sys.platform", "win32"), \
             mock.patch.object(DIP, "justifying", side_effect=AssertionError("must not call full justifying")), \
             mock.patch.object(DIP, "justifying_fast", side_effect=lambda g, tag=None: (called.append(tag) or [])):
            q = _QuoteG().wargoal_quote("HOL")
        self.assertTrue(q["ok"])
        self.assertEqual(called, ["GER"])
        self.assertEqual(q["estimated_days"], 200.0)
        self.assertEqual(q["estimated_upfront_pp"], 40.0)

    # 2. 重构审计 #2: combat._country_id_map 会话级缓存 + combats() 0 战斗立即短路
    def test_perf20261126_p2_country_id_map_cache_and_combats_short_circuit(self):
        import combat as _cb
        import session_state as _ss

        reads = [0]
        combat_meta_addrs = {0x500000 + _cb.GS_COMBATS + 8, 0x500000 + _cb.GS_COMBATS + 12}

        class _CountingProc(FakeProcess):
            def i32(self, addr):
                if addr not in combat_meta_addrs:
                    reads[0] += 1
                return super().i32(addr)

        proc = _CountingProc(base=0x140000000, pid=77702, default_zero=True)
        proc.put_u64(proc.base + _cb.G_GAMESTATE, 0x500000)
        proc.put_u64(0x500000 + _cb.GS_COMBATS, 0x600000)
        proc.put_i32(0x500000 + _cb.GS_COMBATS + 8, 16)
        proc.put_i32(0x500000 + _cb.GS_COMBATS + 12, 0)  # 0 active combats
        proc.put_i32(0x300008, 1)
        proc.put_i32(0x310008, 2)

        g = types.SimpleNamespace(
            p=proc, tags=lambda: ["GER", "ENG"],
            country=lambda t: FakeCountry(tag=t, ptr=0x300000 if t == "GER" else 0x310000),
        )

        _ss.invalidate("test_p2_init")
        m1 = _cb._country_id_map(g)
        self.assertEqual(m1, {1: "GER", 2: "ENG"})
        after_first = reads[0]
        self.assertEqual(after_first, 2)

        # 二次调用命中缓存，0 额外内存读取
        m2 = _cb._country_id_map(g)
        self.assertEqual(m2, {1: "GER", 2: "ENG"})
        self.assertEqual(reads[0], after_first)

        # session_state.invalidate 立即清空缓存
        _ss.invalidate("test_p2_clear")
        m3 = _cb._country_id_map(g)
        self.assertEqual(m3, {1: "GER", 2: "ENG"})
        self.assertGreater(reads[0], after_first)

        # 0 战斗短路：严禁遍历 tags()
        zero_g = types.SimpleNamespace(
            p=proc,
            tags=lambda: (_ for _ in ()).throw(AssertionError("combats() must short-circuit when size == 0")),
        )
        with mock.patch("sys.platform", "win32"):
            self.assertEqual(_cb.combats(zero_g), [])

    # 3. 重构审计 #3: Windows CO_CAPITAL_STATE=0x1018 + 过滤亡国 + 缓存注册
    def test_perf20261126_p3_windows_capital_state_offset_and_dead_country_filter(self):
        import mapdata as _md
        import session_state as _ss

        self.assertEqual(OW.CO_CAPITAL_STATE, 0x1018)
        self.assertEqual(OW.CO_ORIGINAL_CAPITAL_STATE, 0x101C)

        # 模拟 GER(活, cap=64)、CHI(活/迁都, cap=1037)、AUS(已吞并亡国, cap=4, owned=0, ctrl=0)
        # 在 +0xFF0 故意写入负数垃圾值，确认不会再误读 Linux 偏移
        ptrs = [0x400000, 0x410000, 0x420000, 0x430000]  # 0=dummy, 1=GER, 2=AUS, 3=CHI
        cap_vals = {ptrs[1]: 64, ptrs[2]: 4, ptrs[3]: 1037}
        owned_vals = {ptrs[1]: 36, ptrs[2]: 0, ptrs[3]: 10}
        ctrl_vals = {ptrs[1]: 36, ptrs[2]: 0, ptrs[3]: 28}

        proc = FakeProcess(base=0x140000000, pid=77703, default_zero=True)
        for cp in ptrs[1:]:
            proc.put_i32(cp + 0x1018, cap_vals[cp])
            proc.put_i32(cp + 0xFF0, -123456789)
            proc.put_i32(cp + OW.CO_STATES + OW.PDXARRAY_SIZE, owned_vals[cp])
            proc.put_i32(cp + OW.CO_STATES_B + OW.PDXARRAY_SIZE, ctrl_vals[cp])

        g_cap = types.SimpleNamespace(
            p=proc, _tags=["---", "GER", "AUS", "CHI"], _tag2idx=[0, 1, 2, 3],
            _load_tags=lambda: None, country_ptrs=lambda: ptrs,
            date=lambda: {"text": "1940.01.01.11"},
        )
        fake_st2p = {64: [6521], 4: [11666], 1037: [6999]}
        _ss.invalidate("test_p3_init")
        with mock.patch.object(_md, "load_state_provinces", return_value=(fake_st2p, {})):
            caps = _md.capital_provinces(g_cap)
        self.assertEqual(caps.get(6521), "GER")
        self.assertEqual(caps.get(6999), "CHI")
        self.assertNotIn(11666, caps)  # 已灭亡的 AUS 不得占用维也纳
        self.assertTrue(_md._CAP_PROV_CACHE)
        _ss.invalidate("test_p3_clear")
        self.assertEqual(_md._CAP_PROV_CACHE, {})

    # 4. 重构审计 #4: country_stats 跳过空 SCOPE_CALL_ALLOW + staff_army 直读 manpower
    def test_perf20261126_p4_country_stats_short_circuit_and_staff_army_manpower(self):
        import combat as _cb
        import staff_army as _sa
        import stats as _st
        from domains.stats_vars import StatsVarsMixin

        fake_co = FakeCountry(tag="GER", ptr=0x555000, manpower=820000.0, mil=70)

        class _StatsG(StatsVarsMixin):
            p = FakeProcess()
            gamestate = 0x600000
            _c = lambda self, tag=None: fake_co  # noqa: E731

            def __enter__(self):
                raise AssertionError("country_stats must not enter `with self:` when SCOPE_CALL_ALLOW is empty")

            def __exit__(self, *a):
                pass

            def wars(self, tag=None):
                raise AssertionError("country_stats must use combat.at_war instead of heavy self.wars()")

        with mock.patch.object(API, "SCOPE_CALL_ALLOW", set()), \
             mock.patch.object(_st, "build", side_effect=AssertionError("must not call stats.build")), \
             mock.patch.object(_cb, "at_war", return_value=False), \
             mock.patch("domains.stats_vars._arr", side_effect=lambda p, ptr, off: [0x555000] if ptr == 0x600000 else [1, 2, 3]):
            res = _StatsG().country_stats("GER")
        self.assertEqual(res["divisions"], 3)
        self.assertFalse(res["at_war"])
        self.assertTrue(res["is_major"])
        self.assertEqual(res["manpower"], 820000)

        # staff_army.state() 直读 g._c(tag).manpower()，绝不调重接口 country_stats()
        army_g = types.SimpleNamespace(
            _c=lambda tag=None: fake_co,
            country_stats=lambda tag=None: (_ for _ in ()).throw(
                AssertionError("staff_army.state must not call country_stats when _c().manpower() works")
            ),
            division_detail=lambda tag=None, limit=400: {"divisions": []},
            template_composition=lambda tag=None: [],
            equipment_stockpile=lambda tag=None: {"stockpile": []},
            production_lines=lambda tag=None: [],
            order_groups=lambda tag=None: [],
            unassigned_divisions=lambda tag=None: [],
            conveyors=lambda tag=None: [],
        )
        snap = _sa.state(army_g, "GER")
        self.assertEqual(snap["manpower"], 820000)

    # 5. 重构审计 #5: _world_epoch_check 接入 session_state.sync + 4 处缓存注册全覆盖
    def test_perf20261126_p5_world_epoch_sync_and_cache_registrations(self):
        import combat as _cb
        import equipmeta as _em
        import mapdata as _md
        import session_state as _ss
        import staff_industry as _si
        from tools import runtime as _rt

        reg = set(_ss.snapshot()["registered_caches"])
        for expected in (
            "combat._COUNTRY_ID_MAP_CACHE",
            "equipmeta._SEEN_OBSOLETE",
            "mapdata._CAP_PROV_CACHE",
            "staff_industry._CACHE",
        ):
            self.assertIn(expected, reg, f"missing session_state cache registration: {expected}")

        proc = FakeProcess(base=0x140000000, pid=77705, default_zero=True)
        proc.put_u64(proc.base + OW.G_GAMESTATE, 0x20000000)
        front_reset = [0]

        class _EpochG:
            _VT_SCAN = {"dummy": [1]}
            p = proc

            def __init__(self):
                self._oi = object()
                self._tags = ["GER"]
                self._last_overview_hb = (1.0, {})
                self._div_tagmap = {"x": 1}

            def reset_front_snapshot(self):
                front_reset[0] += 1

        # 基线初始化（同 PID，world=0x20000000）
        _ss.invalidate("test_p5_base", pid=77705, world_ptr=0x20000000)
        g = _EpochG()
        self.assertFalse(_rt._world_epoch_check(g))

        # 写入四处模块缓存脏数据
        _cb._COUNTRY_ID_MAP_CACHE[("k",)] = {1: "GER"}
        _em._SEEN_OBSOLETE[(77705, "GER")] = {("x",)}
        _md._CAP_PROV_CACHE[("k",)] = {6521: "GER"}
        _si._CACHE[(77705, _ss.SESSION.save_epoch, "GER", "1936.01.01")] = {"ok": True}

        # 同 PID 内读档/重开新局 -> CCurrentGameState* 变化 -> 自动触发全量清理
        proc.put_u64(proc.base + OW.G_GAMESTATE, 0x30000000)
        self.assertTrue(_rt._world_epoch_check(g))
        self.assertEqual(_cb._COUNTRY_ID_MAP_CACHE, {})
        self.assertEqual(_em._SEEN_OBSOLETE, {})
        self.assertEqual(_md._CAP_PROV_CACHE, {})
        self.assertEqual(_si._CACHE, {})
        self.assertIsNone(g._oi)
        self.assertIsNone(g._tags)
        self.assertIsNone(g._last_overview_hb)
        self.assertFalse(hasattr(g, "_div_tagmap"))
        self.assertEqual(_EpochG._VT_SCAN, {})
        self.assertEqual(front_reset[0], 1)

    # 6. 实测 B1: fronts_towards 核验 CFront+0x70 剔除蹭角点邻国前线 + 融合 CProvince+0xD0 实时占领态
    def test_20261126_b1_fronts_towards_filters_third_country_front_and_tracks_occupation(self):
        import armyops_win as _aw

        AREA_GER, AREA_HOL, AREA_BEL = 0x264334CB770, 0x264334D1170, 0x264334CF430
        FRONT_HOL, FRONT_BEL = 0x2642DB0CAF0, 0x2642DB0CA60

        # 9522 三国角点省；9335 战前属 HOL 但战中 +0xD0 已翻成 AREA_GER；
        # 1002 战前属 GER 但被 HOL 反推占领（+0xD0 已翻成 AREA_HOL）—— 绝不可错判成我方
        prov_ptrs = {
            1001: 0x30010000, 1002: 0x30015000, 9522: 0x30020000,
            9335: 0x30030000, 391: 0x30040000, 392: 0x30045000, 6537: 0x30050000,
        }
        proc = FakeProcess(default_zero=True)
        for addr, val in (
            (FRONT_HOL + 0x70, AREA_HOL), (FRONT_BEL + 0x70, AREA_BEL),
            (0x30010000 + 0xD0, AREA_GER), (0x30015000 + 0xD0, AREA_HOL),
            (0x30020000 + 0xD0, AREA_GER), (0x30030000 + 0xD0, AREA_GER),
            (0x30040000 + 0xD0, AREA_HOL), (0x30045000 + 0xD0, AREA_HOL),
            (0x30050000 + 0xD0, AREA_BEL),
        ):
            proc.put_u64(addr, val)

        g_fr = types.SimpleNamespace(
            p=proc, player_tag=lambda: "GER",
            country=lambda tag: FakeCountry(tag=tag, ptr=0x1000),
            province_ptr=lambda pid: prov_ptrs[int(pid)],
        )
        adj = {
            1001: {1002, 9335}, 1002: {1001, 391}, 9522: {9335, 391, 6537},
            9335: {1001, 9522, 391}, 391: {1002, 9335, 9522, 392}, 392: {391}, 6537: {9522},
        }
        fake_fronts = [
            {"ptr": FRONT_HOL, "handle": [66, 7], "sections": [{"id": 1, "provinces": [1001, 9335, 9522]}]},
            {"ptr": FRONT_BEL, "handle": [66, 8], "sections": [{"id": 2, "provinces": [9522]}]},
        ]
        cmap = {1001: "GER", 1002: "GER", 9522: "GER", 9335: "HOL", 391: "HOL", 392: "HOL", 6537: "BEL"}

        with mock.patch.object(_aw, "owned_provinces", side_effect=lambda g, t: {1: [1001, 1002, 9522]} if t == "GER" else {2: [9335, 391, 392]}), \
             mock.patch.object(_aw, "fronts", return_value=fake_fronts), \
             mock.patch.object(_aw, "orders_groups", return_value=[]), \
             mock.patch("mapdata.province_controller_map", return_value=cmap), \
             mock.patch("mapdata.capital_provinces", return_value={1001: "GER", 391: "HOL"}), \
             mock.patch("mapdata.build_adjacency", return_value=adj):
            segs = _aw.fronts_towards(g_fr, "HOL", "GER")
            # 比利时前线 [66,8] 因 +0x70=AREA_BEL 不匹配 HOL 实控省被彻底剔除，只剩真 HOL 前线 [66,7]
            self.assertEqual([s["front_handle"] for s in segs], [[66, 7]])
            # 已被占领的 9335 实时归入 mine 并成为贴着 391 的我方边境省
            self.assertIn(9335, segs[0]["border_provinces"])
            # target_provinces 不得再把已占领的 9335 当成敌方目标，但保留纵深省 392
            tgts = _aw.target_provinces(g_fr, "HOL", depth=1, own_tag="GER")
            self.assertNotIn(9335, tgts)
            self.assertIn(392, tgts)

    # 7. 实测 B2: plan_front_allocation 对已交战目标不再误判 suicidal
    def test_20261126_b2_plan_front_allocation_not_suicidal_when_already_at_war(self):
        import macros as _mc

        fake_diplo = {
            "diplomatic_blockers": ["already at war with HOL"],
            "diplomatic_warnings": [],
            "co_belligerents": ["INS"],
            "guaranteed_by": [],
            "co_belligerent_borders": [],
            "total_enemy_divisions_est": 8,
        }
        war_g = types.SimpleNamespace(
            _c=lambda tag=None: FakeCountry(tag=(tag or "GER").upper()),
            date=lambda: {"year": 1936, "month": 10, "day": 14, "text": "1936.10.14.03"},
            divisions=lambda tag=None, limit=1, deep=False: {"count": 34 if (tag or "GER").upper() == "GER" else 8},
            _border_divisions=lambda tgt, tag=None: {"border_provinces": 6, "divisions_on_border": 10},
            _supply_front_guard=lambda tgt, tag=None: {"capacity": 24.0, "measured_capped_provinces": []},
            war_escalation_forecast=lambda tgt, tag=None: fake_diplo,
        )
        with mock.patch("diplomacy.war_escalation_forecast", return_value=fake_diplo), \
             mock.patch("diplomacy.divisions_on_border", return_value={"border_provinces": 6, "divisions_on_border": 10}), \
             mock.patch("staff_supply.front_budget", return_value={"capacity": 24.0, "measured_capped_provinces": []}):
            res = _mc.plan_front_allocation(war_g, "HOL", execute=False)
        self.assertTrue(res["ok"])
        self.assertTrue(res["already_at_war"])
        self.assertEqual(res["blockers"], [])
        self.assertNotEqual(res["verdict"], "suicidal")

    # 8. 实测 B7: purge_empty_orders 遇到引擎级联删单时实时回读跳过已消失订单，不报假失败
    def test_20261126_b7_purge_empty_orders_skips_cascade_deleted_ids(self):
        import armyops as _ao
        import armyops_win as _aw
        from domains.battleplan_orders import BattleplanOrdersMixin

        live_roots = [{"id": 10, "assigned_divisions": 0}]
        live_kids = [{"id": 11, "root": 10, "assigned": 0}, {"id": 12, "root": 10, "assigned": 0}]
        del_calls = []

        class _PurgeG(BattleplanOrdersMixin):
            p = FakeProcess(default_zero=True)
            _c = lambda self, tag=None: FakeCountry(tag="GER", ptr=0x100)  # noqa: E731

            def delete_order(self, og, oid, allow_child=False):
                del_calls.append((oid, allow_child))
                # 删 11 时模拟引擎级联把 12 也顺带删掉
                live_kids[:] = [k for k in live_kids if k["id"] not in (oid, 12 if oid == 11 else -1)]
                live_roots[:] = [r for r in live_roots if r["id"] != oid]
                return {"ok": True, "error": ""}

        with mock.patch.object(sys, "platform", "win32"), \
             mock.patch.object(_ao, "orders_groups", return_value=[0x50000]), \
             mock.patch.object(_aw, "orders", side_effect=lambda g, og: list(live_roots)), \
             mock.patch.object(_aw, "order_children", side_effect=lambda g, og: list(live_kids)):
            res = _PurgeG().purge_empty_orders("GER")
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["failed_count"], 0)
        self.assertEqual(res["orders_left"], [])
        # 12 已被级联清除，不应再发起实际 delete_order(12)
        self.assertNotIn((12, True), del_calls)
        self.assertTrue(any(r["order"] == 12 and r.get("already_removed") for r in res["removed"]))

    # 9. 实测 B5 & B9: 和平期海空节油跳过高油耗任务 + Plan DSL 补齐海空/前线/伞降动词
    def test_20261126_b5_b9_peacetime_fuel_conserve_and_plan_dsl_verbs(self):
        from housekeep import HousekeepMixin

        class _HKG(HousekeepMixin):
            def __init__(self, at_war=False):
                self._at_war = at_war
                self.air_missions_called = 0
                self.air_attach_called = 0

            _current_fuel = lambda self, tag=None: 80000.0  # noqa: E731
            wars = lambda self, tag=None: {"enemies": ["HOL"] if self._at_war else []}  # noqa: E731

            def set_air_missions(self, tag=None):
                self.air_missions_called += 1
                return {"ok": True}

            def attach_air_wings_to_armies(self, tag=None):
                self.air_attach_called += 1
                return {"ok": True, "attached_count": 4}

        with mock.patch("combat.at_war", side_effect=lambda g, t=None: g._at_war):
            # 和平期：默认 conserve -> 跳过空军作战任务（仅执行 0 油耗 attach）与海军巡逻
            gp = _HKG(at_war=False)
            ra = gp.housekeep_air("GER")
            rn = gp.housekeep_navy("GER")
            self.assertTrue(ra["ok"])
            self.assertEqual(ra["skipped_reason"], "peacetime_fuel_conservation")
            self.assertEqual(gp.air_missions_called, 0)
            self.assertEqual(gp.air_attach_called, 1)
            self.assertTrue(rn["ok"])
            self.assertEqual(rn["skipped_reason"], "peacetime_fuel_conservation")

            # 战时：正常挂空军作战任务
            gw = _HKG(at_war=True)
            ra_war = gw.housekeep_air("GER")
            self.assertTrue(ra_war["ok"])
            self.assertEqual(gw.air_missions_called, 1)

        # Plan DSL 新动词校验（offensive_line / air_mission / naval_mission / paradrop + inspect paradrop_targets）
        ok, errs = TE.validate_plan({
            "actions": [
                {"op": "offensive_line", "args": {"orders_group": "0x1234", "parent_order_id": 18, "enemy_tag": "HOL"}},
                {"op": "air_mission", "args": {"wings": "all", "mission": 0}},
                {"op": "naval_mission", "args": {"stand_down": True}},
                {"op": "paradrop", "args": {"orders_group": "0x1234", "target": 391, "dry_run": True}},
            ],
            "inspect": [{"topic": "paradrop_targets", "target": "HOL"}],
        })
        self.assertTrue(ok, errs)

    # 10. 伞降 PE 1.19.5.0: 偏移真源一致 + 双命令结构精准落位 + 只读目标航程过滤
    def test_20261126_paradrop_pe_offsets_builders_and_readonly_targets(self):
        import armyops_win as _aw
        import offsets as _O

        self.assertEqual(OW.ORDER_VT_PARADROP_SOURCE, 0x2A86420)
        self.assertEqual(OW.ORDER_SIZE_PARADROP_SOURCE, 0x50)
        self.assertEqual(OW.ORDER_VT_PARADROP_TARGET, 0x2A864E0)
        self.assertEqual(OW.ORDER_SIZE_PARADROP_TARGET, 0x38)
        for name in (
            "ORDER_VT_PARADROP_SOURCE", "ORDER_SIZE_PARADROP_SOURCE",
            "ORDER_CANEXEC_PARADROP_SOURCE", "ORDER_EXEC_PARADROP_SOURCE",
            "ORDER_VT_PARADROP_TARGET", "ORDER_SIZE_PARADROP_TARGET",
            "ORDER_CANEXEC_PARADROP_TARGET", "ORDER_EXEC_PARADROP_TARGET",
            "ORDER_FN_PARADROP_SRC_VALID", "ORDER_FN_PARADROP_TGT_VALID",
        ):
            self.assertEqual(getattr(_O, name), getattr(OW, name))
            self.assertIn(name, _O.__all__)

        # 验证双命令构造器写入的偏移与字节完全对齐 PE 反汇编布局
        captured = []
        proc = FakeProcess(base=0x140000000, default_zero=True)
        proc.put_u64(0x50000 + _aw.OG_HANDLE, 0x0000000500000035)
        proc.put_bytes(0x777000, struct.pack("<QiiQ", 0x999000, 2, 2, 0x1430FD000))
        build_g = types.SimpleNamespace(p=proc)

        with mock.patch("cmdwin.build_by_vt", side_effect=lambda g, vt, sz, fields: captured.append((vt, sz, dict((o, v) for o, _f, v in fields))) or 0x888000), \
             mock.patch.object(_aw, "_mkhandlearray", return_value=0x777000):
            _aw._build_paradrop_source_cmd(build_g, 0x50000, 6521, order_id=0, valid_divs=[0x60001, 0x60002])
            _aw._build_paradrop_target_cmd(build_g, 0x50000, 19, 391)

        vt_s, sz_s, f_s = captured[0]
        self.assertEqual((vt_s, sz_s), (0x2A86420, 0x50))
        self.assertEqual(f_s[0x30], 0)
        self.assertEqual(f_s[0x34], 6521)
        self.assertEqual(f_s[0x44], 2)

        vt_t, sz_t, f_t = captured[1]
        self.assertEqual((vt_t, sz_t), (0x2A864E0, 0x38))
        self.assertEqual(f_t[0x30], 19)
        self.assertEqual(f_t[0x34], 391)

        # 验证 paradrop_targets 纯只读 0 注入按航程与陆地属性精确筛选
        pt_g = types.SimpleNamespace(
            _c=lambda tag=None: FakeCountry(tag="GER"),
            researched=lambda tag=None: ["early_transport_plane"],
        )
        fake_srcs = {
            "ok": True, "tag": "GER", "range_km": 1000.0, "min_planes_required": 50,
            "transport_wings": [{"id": 1, "planes": 100}], "total_transport_planes": 100,
            "has_enough_transports": True,
            "sources": [{"state_id": 51, "province": 6469, "air_base_level": 6}],
        }
        fake_cd = {"width": 5632, "height": 2048, "centroids": {6469: [2900, 500], 391: [2870, 490], 9999: [2880, 495], 8888: [1000, 500]}}
        fake_ptype = {6469: "land", 391: "land", 9999: "sea", 8888: "land"}
        fake_ctrl = {6469: "GER", 391: "HOL", 8888: "HOL"}

        with mock.patch.object(_aw, "paradrop_sources", return_value=fake_srcs), \
             mock.patch("mapdata.province_centroids", return_value=fake_cd), \
             mock.patch("mapdata.load_definitions", return_value=({}, fake_ptype)), \
             mock.patch("mapdata.province_controller_map", return_value=fake_ctrl), \
             mock.patch("mapdata.load_state_provinces", return_value=({}, {391: 7, 8888: 99})):
            pt = _aw.paradrop_targets(pt_g, target_tag="HOL")
        self.assertTrue(pt["ok"])
        self.assertEqual(pt["source_province"], 6469)
        self.assertEqual(pt["provinces"], [391])  # 剔除了海洋省 9999 与超航程省 8888


if __name__ == "__main__":
    unittest.main()
