# -*- coding: utf-8 -*-
"""Autopilot 离线单测共享夹具：复用 tests.fakes，提供可编程假游戏与基础测试基类。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from contextlib import contextmanager
from unittest import mock

# 始终保持仓库根目录 ROOT 位于 sys.path[0]，严禁插入 tests/ 目录以免遮蔽顶层 autopilot 包
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
MCP_DIR = os.path.join(ROOT, "mcp")
if not sys.path or sys.path[0] != ROOT:
    if ROOT in sys.path:
        sys.path.remove(ROOT)
    sys.path.insert(0, ROOT)
for _p in (CALLING, MCP_DIR):
    if _p not in sys.path:
        sys.path.append(_p)

import api as API  # noqa: E402
import autopilot as AP  # noqa: E402
import diplomacy as DIP  # noqa: E402
import events_win as EW  # noqa: E402
import offsets_win as OW  # noqa: E402
import session as SESS  # noqa: E402
from autopilot.reddots import engine as RD  # noqa: E402
from autopilot.turnloop import loop as TL  # noqa: E402
from mcp_server.compact import runner as TE  # noqa: E402
from tests.fakes import FakeCountry, FakeProcess  # noqa: E402

__all__ = [
    "API", "AP", "CALLING", "DIP", "EW", "MCP_DIR", "OW", "RD", "ROOT", "SESS", "TE", "TL",
    "AutopilotFakeGame", "AutopilotTestBase", "FakeCountry", "FakeProcess",
]


class _BoundFakeCountry(FakeCountry):
    """继承共享 FakeCountry，并与 AutopilotFakeGame 动态字段保持实时同步。"""

    _SYNC_FIELDS = (
        ("pp", "pp"), ("pp_daily", "pp_daily"), ("stability", "stability_val"),
        ("war_support", "war_support_val"), ("civ", "civ"), ("mil", "mil"),
        ("dock", "dock"), ("manpower_val", "manpower_val"), ("fuel", "fuel_val"),
    )

    def __init__(self, game: "AutopilotFakeGame", tag: str = "GER", name: str = "Germany"):
        super().__init__(tag=tag, ptr=0x1000)
        self._g = game
        self.name = name

    @property
    def political_power(self) -> float:
        return self._g.pp

    @property
    def civilian_factories(self) -> int:
        return self._g.civ

    @property
    def military_factories(self) -> int:
        return self._g.mil

    @property
    def naval_dockyards(self) -> int:
        return self._g.dock

    def manpower(self) -> float:
        return self._g.manpower_val

    @property
    def experience(self) -> dict:
        return dict(self._g.xp_map)

    def summary(self) -> dict:
        for dst, src in self._SYNC_FIELDS:
            setattr(self, dst, getattr(self._g, src))
        self.xp = dict(self._g.xp_map)
        out = super().summary()
        out["name"] = self.name
        return out


class AutopilotFakeGame:
    """支持全子系统读写状态流转的可编程离线 HOI4 模拟游戏状态机。"""

    def __init__(self, pid: int = 42424, tag: str = "GER"):
        self.p = FakeProcess(base=0x140000000, pid=pid, default_zero=True)
        self.p.h = None  # 无真实 OS 句柄 -> 离线测试自动跳过前台窗口拦截
        self.p.map_bytes(self.p.base, b"MZ\x90\x00")
        self.p.put_u64(self.p.base + OW.G_GAMESTATE, 0x20000000)

        self._tag = tag
        self._country = _BoundFakeCountry(self, tag=tag)
        self._init_core_state()
        self._init_focus_and_research()
        self._init_economy_and_military()
        self._init_politics_and_events()

    def _init_core_state(self) -> None:
        self.ymd = (1936, 1, 1)
        self.paused = True
        self.speed = 2
        self.pp, self.pp_daily = 100.0, 1.5
        self.stability_val, self.war_support_val = 0.70, 0.60
        self.manpower_val, self.fuel_val = 600000.0, 25000.0
        self.civ, self.mil, self.dock = 35, 20, 10
        self.wt_val = None
        self.xp_map = {"army": 0.0, "navy": 0.0, "air": 0.0}
        self.ruling_ideo = "fascism"
        self.active_ideas = ["partial_economic_mobilisation", "limited_conscription", "export_focus"]
        self.enemies = []
        self.peace_open = False
        self.wargoals = []
        self.justifying_list = []

    def _init_focus_and_research(self) -> None:
        self.cur_focus = None
        self.done_focuses = set()
        self.all_focus_keys = [
            "GER_remilitarize_the_rhineland", "GER_the_four_year_plan",
            "GER_anschluss", "GER_autarky_efforts", "GER_oppose_hitler",
        ]
        self.selectable_focus_rows = [
            {"key": "GER_remilitarize_the_rhineland", "id": "GER_remilitarize_the_rhineland",
             "tier": "S0_opening", "score": 1850, "reason": "opening"},
            {"key": "GER_the_four_year_plan", "id": "GER_the_four_year_plan",
             "tier": "S0_opening", "score": 1840, "reason": "industry"},
            {"key": "GER_autarky_efforts", "id": "GER_autarky_efforts",
             "tier": "B_industry", "score": 150, "reason": "industry"},
        ]
        self.blocked_focuses = ["GER_anschluss (wait: divs 34/54, year 1936/1937)"]
        self.fail_focus_set = False

        self._tech_by_name = {
            "basic_machine_tools": 1, "construction1": 2,
            "electronic_mechanical_engineering": 3, "improved_machine_tools": 4,
            "concentrated_industry": 5, "dispersed_industry": 6,
            "advanced_machine_tools": 7, "radio": 8,
        }
        self.tech_meta_override = {
            "basic_machine_tools": {"start_year": 1936, "cost_days": 150.0, "category": "industry", "xor": [], "score": 480},
            "construction1": {"start_year": 1936, "cost_days": 150.0, "category": "industry", "xor": [], "score": 470},
            "electronic_mechanical_engineering": {"start_year": 1936, "cost_days": 120.0, "category": "computing", "xor": [], "score": 460},
            "improved_machine_tools": {"start_year": 1937, "cost_days": 150.0, "category": "industry", "xor": [], "score": 100},
            "concentrated_industry": {"start_year": 1936, "cost_days": 150.0, "category": "industry", "xor": ["dispersed_industry"], "score": 450},
            "dispersed_industry": {"start_year": 1936, "cost_days": 150.0, "category": "industry", "xor": ["concentrated_industry"], "score": 440},
            "advanced_machine_tools": {"start_year": 1939, "cost_days": 150.0, "category": "industry", "xor": [], "score": -1000},
            "radio": {"start_year": 1936, "cost_days": 100.0, "category": "computing", "xor": [], "score": 300},
        }
        self.researched_set = set()
        self.slots = [
            {"slot": 0, "researching": None, "slot_busy": False, "slot_done": False},
            {"slot": 1, "researching": None, "slot_busy": False, "slot_done": False},
        ]
        self.fail_research_techs = set()
        self.fail_research_slots = set()

    def _init_economy_and_military(self) -> None:
        self.templates_map = {
            "Infanterie-Division": {
                "name": "Infanterie-Division", "line": {"infantry": 9},
                "support": {"engineer": 1, "artillery": 1},
            },
        }
        self.unlocked_doctrines = []
        self.state_rows = {
            64: {"ok": True, "id": 64, "name": "Brandenburg", "slots_free": 3, "is_core_of_owner": True, "buildings": {"infrastructure": 5}},
            59: {"ok": True, "id": 59, "name": "Hannover", "slots_free": 7, "is_core_of_owner": True, "buildings": {"infrastructure": 3}},
            52: {"ok": True, "id": 52, "name": "Oberbayern", "slots_free": 5, "is_core_of_owner": True, "buildings": {"infrastructure": 4}},
            99: {"ok": True, "id": 99, "name": "FullState", "slots_free": 0, "is_core_of_owner": True, "buildings": {"infrastructure": 5}},
        }
        self.const_queue = []
        self.fail_construction_states = set()
        self.add_construction_calls = []

        self.prod_lines = [
            {"index": 0, "equipment": "infantry_equipment_0", "factories": 8, "class": "CMilitaryProductionLine",
             "obsolete": True, "upgrade_to": "infantry_equipment_1", "payback_days": 30, "output_units_per_day": 50.0},
            {"index": 1, "equipment": "artillery_equipment_1", "factories": 2, "class": "CMilitaryProductionLine", "obsolete": False},
            {"index": 2, "equipment": "light_tank_chassis_1", "factories": 2, "class": "CMilitaryProductionLine",
             "obsolete": True, "upgrade_to": "light_tank_chassis_2", "payback_days": 25, "output_units_per_day": 10.0},
            {"index": 3, "equipment": "fighter_equipment_0", "factories": 2, "class": "CMilitaryProductionLine", "obsolete": False},
            {"index": 4, "equipment": "submarine_1", "factories": 8, "class": "CNavalProductionLine"},
        ]
        self.stockpile_totals = {
            "infantry_equipment_0": 5000.0,  # 100 天库存 >= 30 天 -> 允许换代
            "light_tank_chassis_1": 50.0,    # 5 天库存 < 30 天 -> 拒绝换代保护前线
        }
        self.dock_alloc_called = 0
        self.conveyor_rows = [{"ptr": "0xc01", "progress": 1.0, "deployment_state": "ready"}]
        self.deploy_called = 0
        self.unassigned = [
            {"ptr": "0xd1", "template": "Panzer-Division"},
            {"ptr": "0xd2", "template": "Infanterie-Division"},
            {"ptr": "0xd3", "template": "Fallschirmjager-Division"},  # 伞兵必须豁免
        ]
        self.order_group_rows = [
            {"ptr": "0xa1", "divisions": 10, "is_army_group": False, "leader_ptr": "0x2000", "role": "default"},
        ]
        self.generals_pool = [
            {"key": "GER_inf_gen", "leader_ptr": "0x2001", "rank": "corps_commander",
             "attack": 4, "defense": 4, "planning": 4, "logistics": 4, "skill": 4, "traits": ["infantry_officer"]},
            {"key": "GER_heinz_guderian", "leader_ptr": "0x2002", "rank": "corps_commander",
             "attack": 4, "defense": 3, "planning": 4, "logistics": 3, "skill": 4, "traits": ["panzer_leader", "trickster"]},
        ]

    def _init_politics_and_events(self) -> None:
        self.catalog_items = [
            {"key": "war_economy", "kind": "law", "slot": "economy", "cost": 150, "active": False, "available": True, "mutually_exclusive_with": ["partial_economic_mobilisation"]},
            {"key": "partial_economic_mobilisation", "kind": "law", "slot": "economy", "cost": 150, "active": True, "available": True, "mutually_exclusive_with": ["war_economy"]},
            {"key": "GER_martin_bormann", "kind": "advisor", "slot": "political_advisor", "cost": 150, "active": False, "available": True, "traits": ["silent_workhorse"], "mutually_exclusive_with": []},
            {"key": "GER_hjalmar_schacht", "kind": "advisor", "slot": "political_advisor", "cost": 150, "active": False, "available": True, "traits": ["captain_of_industry"], "mutually_exclusive_with": []},
        ]
        self.hired_advisors = set()
        self.taken_decisions = set()
        self.events_pending = []
        self.events_answered = []

    # ---- 时钟与基础接口 ----
    def advance_days(self, days):
        raw = API.parts_to_date(*self.ymd) + int(days) * 24
        yr, mo, day, _hr = API.date_to_parts(raw)
        self.ymd = (yr, mo, day)
        return self.date()

    def date(self):
        raw = API.parts_to_date(*self.ymd)
        return {"year": self.ymd[0], "month": self.ymd[1], "day": self.ymd[2],
                "raw": raw, "text": "%04d.%02d.%02d.12" % self.ymd, "source": "fake"}

    def date_raw(self): return self.date()["raw"]
    def player_tag(self): return self._tag
    def player(self): return self._country
    def country(self, tag=None): return self._country
    def _c(self, tag=None): return self._country
    def world_tension(self): return self.wt_val
    def game_speed(self): return {"speed": self.speed, "ui_speed": self.speed + 1}

    def set_game_speed(self, speed, measure_seconds=None):
        self.speed = min(3, max(0, int(speed)))
        return {"ok": True, "speed": self.speed}

    # ---- 政治、顾问与决议 ----
    def politics(self, tag=None):
        return {
            "political_power": self.pp, "ruling_ideology": self.ruling_ideo,
            "active_ideas": list(self.active_ideas), "available_idea_count": len(self.catalog_items),
        }

    def idea_catalog(self, tag=None, slot=None, filter_text="", include_advisors=True, limit=120):
        items = []
        for it in self.catalog_items:
            row = dict(it)
            row["active"] = (row["key"] in self.active_ideas) or (row["key"] in self.hired_advisors)
            if slot and str(row.get("slot") or "").lower() != str(slot).lower():
                continue
            if filter_text and filter_text.lower() not in row["key"].lower():
                continue
            items.append(row)
        return {"tag": self._tag, "political_power": self.pp, "active_ideas": list(self.active_ideas), "total": len(items), "items": items[:limit]}

    def add_idea(self, key, tag=None):
        rec = next((x for x in self.catalog_items if x["key"] == key), None)
        cost = int((rec or {}).get("cost") or 150)
        if self.pp < cost:
            return {"ok": False, "error": "not enough pp"}
        self.pp -= cost
        for ex in (rec or {}).get("mutually_exclusive_with") or ():
            if ex in self.active_ideas:
                self.active_ideas.remove(ex)
        if key not in self.active_ideas:
            self.active_ideas.append(key)
        return {"ok": True, "idea": key, "pp_after": self.pp}

    def hire_advisor(self, key, tag=None, slot_override=None):
        rec = next((x for x in self.catalog_items if x["key"] == key), None)
        cost = int((rec or {}).get("cost") or 150)
        if self.pp < cost:
            return {"ok": False, "error": "not enough pp"}
        self.pp -= cost
        self.hired_advisors.add(key)
        return {"ok": True, "advisor": key, "pp_after": self.pp}

    def decisions(self, tag=None, which="visible", rich=True):
        return [{"key": "improved_worker_conditions", "mine": True, "cost_pp": 100}]

    def select_decision(self, key, tag=None):
        if self.pp < 50:
            return {"ok": False, "error": "not enough pp"}
        self.pp -= 50
        self.taken_decisions.add(key)
        return {"ok": True, "decision": key}

    # ---- 国策 ----
    def current_focus(self, tag=None): return {"key": self.cur_focus, "name": self.cur_focus} if self.cur_focus else None
    def focus_progress(self, tag=None): return {"progress": 10.0, "days_left": 60.0, "percent": 14.3} if self.cur_focus else {}
    def completed_focuses(self, tag=None): return sorted(self.done_focuses)
    def focuses(self, tag=None): return [{"key": k} for k in self.all_focus_keys]

    def selectable_focuses(self, tag=None):
        rows = [r for r in self.selectable_focus_rows if r["key"] not in self.done_focuses and r["key"] != self.cur_focus]
        return {"selectable": rows, "focuses": [r["key"] for r in rows], "blocked": list(self.blocked_focuses)}

    def set_focus(self, key, tag=None):
        if self.fail_focus_set:
            return {"ok": False, "reason": "simulated engine refusal"}
        self.cur_focus = key
        return {"ok": True, "focus": key}

    # ---- 科研 ----
    def researched(self, tag=None): return sorted(self.researched_set)
    def research_slots(self, tag=None): return [dict(s) for s in self.slots]
    def available_research(self, tag=None): return [r["key"] for r in self.available_research_detailed(tag)]

    def available_research_detailed(self, tag=None, max_ahead_years=None):
        cur_frac = self.ymd[0] + (self.ymd[1] - 1) / 12.0 + (self.ymd[2] - 1) / 365.0
        active = {s["researching"] for s in self.slots if s.get("researching") and not s.get("slot_done")}
        out = []
        for k, m in self.tech_meta_override.items():
            if k in self.researched_set or k in active:
                continue
            ahead = round(max(0.0, float(m["start_year"]) - cur_frac), 2)
            if max_ahead_years is not None and ahead > float(max_ahead_years) + 1e-6:
                continue
            out.append({
                "key": k, "start_year": m["start_year"], "ahead_years": ahead,
                "cost_days": m["cost_days"], "category": m["category"],
                "xor": list(m["xor"]), "score": m["score"],
            })
        out.sort(key=lambda r: (-r["score"], r["start_year"], r["key"]))
        return out

    def start_research(self, tech, slot=None, tag=None):
        if slot is None:
            free = [s["slot"] for s in self.slots if not s["slot_busy"] or s.get("slot_done")]
            if not free:
                return {"ok": False, "error": "no free slot"}
            slot = free[0]
        if slot in self.fail_research_slots:
            return {"ok": False, "tech": tech, "slot": slot, "blocked_by": "can_execute_refused",
                    "failure_class": "content", "error": "simulated slot_done refusal"}
        if tech in self.fail_research_techs:
            return {"ok": False, "tech": tech, "slot": slot, "blocked_by": "can_execute_refused",
                    "failure_class": "content", "error": "CSetResearchCommand::CanExecute refused"}
        self.slots[slot] = {"slot": slot, "researching": tech, "slot_busy": True, "slot_done": False}
        return {"ok": True, "tech": tech, "slot": slot}

    # ---- 编制、学说、建造、产线与部队 ----
    def division_templates(self, tag=None): return [{"name": k} for k in self.templates_map]

    def template_composition(self, tag=None, only=None):
        if only:
            return [dict(self.templates_map[only])] if only in self.templates_map else []
        return [dict(v) for v in self.templates_map.values()]

    def template_edit(self, name, line=None, support=None, dry_run=False, tag=None):
        if name not in self.templates_map:
            return {"ok": False, "error": "unknown template"}
        if not dry_run:
            self.templates_map[name] = {"name": name, "line": dict(line or {}), "support": dict(support or {})}
            self.xp_map["army"] = max(0.0, float(self.xp_map.get("army", 0.0)) - 35.0)
        return {"ok": True, "template": name}

    def unlock_doctrine(self, doctrine, tag=None):
        self.unlocked_doctrines.append(doctrine)
        return {"ok": True, "doctrine": doctrine}

    def building_types(self):
        return {k: {"id": i} for i, k in enumerate(("industrial_complex", "arms_factory", "dockyard", "infrastructure", "synthetic_refinery"))}

    def states(self, tag=None): return [{"id": sid} for sid in self.state_rows]
    def state_detail(self, sid, tag=None): return dict(self.state_rows[int(sid)])
    def construction_queue(self, tag=None): return [dict(x) for x in self.const_queue]

    def add_construction(self, sid, building, level=1, province=0, tag=None):
        self.add_construction_calls.append((int(sid), building))
        if int(sid) in self.fail_construction_states:
            return {"ok": False, "error": "queue did not grow -- state has no free building slot for this type"}
        sd = self.state_rows.get(int(sid))
        if not sd or int(sd.get("slots_free", 0)) <= 0:
            return {"ok": False, "error": "state full"}
        self.const_queue.append({"index": len(self.const_queue), "state": int(sid), "building": building, "factories": 15 if not self.const_queue else 0})
        return {"ok": True, "state": int(sid), "building": building}

    def production_lines(self, tag=None, include_obsolete=True): return [dict(x) for x in self.prod_lines]
    def equipment_stockpile(self, tag=None, limit=40): return {"totals_by_equipment": dict(self.stockpile_totals)}

    def factory_allocation(self, tag=None):
        mil_used = sum(int(x["factories"]) for x in self.prod_lines if x["class"] == "CMilitaryProductionLine")
        nav_used = sum(int(x["factories"]) for x in self.prod_lines if x["class"] == "CNavalProductionLine")
        return {
            "source": "engine_production_status", "civilian_factories": self.civ,
            "military_available": self.mil, "military_used": mil_used, "military_idle": max(0, self.mil - mil_used),
            "naval_available": self.dock, "naval_used": nav_used, "naval_idle": max(0, self.dock - nav_used),
        }

    def set_production_amount(self, line_idx, amount, tag=None, auto_reclaim=True):
        for ln in self.prod_lines:
            if ln["index"] == int(line_idx):
                ln["factories"] = int(amount)
                return {"ok": True, "after": int(amount)}
        return {"ok": False, "error": "line not found"}

    def set_production_line_equipment(self, line_idx, eq, tag=None, dry_run=False):
        for ln in self.prod_lines:
            if ln["index"] == int(line_idx):
                if not dry_run:
                    ln["equipment"] = eq
                    ln["obsolete"] = False
                    ln["upgrade_to"] = None
                return {"ok": True, "equipment": eq}
        return {"ok": False, "error": "line not found"}

    def _housekeep_dockyards(self, tag=None):
        self.dock_alloc_called += 1
        for ln in self.prod_lines:
            if ln["class"] == "CNavalProductionLine":
                before = ln["factories"]
                add = max(0, self.dock - before)
                if add > 0:
                    ln["factories"] = self.dock
                    return [{"line": ln["index"], "before": before, "after": self.dock, "granted": add, "ok": True}]
        return []

    def conveyors(self, tag=None): return [dict(c) for c in self.conveyor_rows]

    def deploy_ready_conveyors(self, tag=None, min_progress=0.995):
        self.deploy_called += 1
        self.conveyor_rows = []
        return {"ok": True, "deployed": 1}

    def divisions(self, tag=None, limit=1):
        return {"count": sum(int(x.get("divisions") or 0) for x in self.order_group_rows) + len(self.unassigned)}

    def unassigned_divisions(self, tag=None): return list(self.unassigned)
    def order_groups(self, tag=None): return {"groups": [dict(x) for x in self.order_group_rows]}
    def available_generals(self, tag=None): return {"count": len(self.generals_pool), "generals": [dict(x) for x in self.generals_pool]}

    def add_divisions_to_army(self, og, divisions=None, tag=None, **kw):
        og_s = hex(og) if isinstance(og, int) else str(og)
        for grp in self.order_group_rows:
            if grp["ptr"] == og_s:
                ptrs = set(divisions or ())
                self.unassigned = [d for d in self.unassigned if d["ptr"] not in ptrs]
                grp["divisions"] += len(ptrs)
                return {"ok": True, "added": len(ptrs)}
        return {"ok": False, "error": "army not found"}

    def create_army(self, divisions, tag=None):
        ptrs = set(divisions or ())
        self.unassigned = [d for d in self.unassigned if d["ptr"] not in ptrs]
        new_ptr = "0xa%d" % (len(self.order_group_rows) + 1)
        self.order_group_rows.append({"ptr": new_ptr, "divisions": len(ptrs), "is_army_group": False, "leader_ptr": None})
        return {"ok": True, "ptr": new_ptr}

    def assign_commander(self, og, leader_ptr=None, character_key=None, **kw):
        og_s = hex(og) if isinstance(og, int) else str(og)
        lp_s = hex(leader_ptr) if isinstance(leader_ptr, int) else str(leader_ptr)
        for grp in self.order_group_rows:
            if grp["ptr"] == og_s:
                grp["leader_ptr"] = lp_s
                grp["leader_key"] = character_key
                return {"ok": True, "commander": character_key}
        return {"ok": False, "error": "army not found"}

    def overview(self, tag=None):
        fa = self.factory_allocation(tag)
        return {
            "date": self.date()["text"], "country": self._country.summary(),
            "factories": {
                "civ_total": fa["civilian_factories"], "construction_queue_len": len(self.const_queue),
                "mil_total": fa["military_available"], "mil_free": fa["military_idle"], "dock_total": fa["naval_available"],
            },
            "states": len(self.state_rows),
            "army_summary": {"total_divisions": self.divisions()["count"], "unassigned_divisions": len(self.unassigned)},
            "focus": {"current": self.cur_focus, "name": self.cur_focus},
            "research": self.research_slots(tag), "construction": self.construction_queue(tag),
            "production": self.production_lines(tag), "candidates": {"available_decisions": self.decisions(tag)},
            "alerts": [],
        }


class AutopilotTestBase(unittest.TestCase):
    """Autopilot 离线测试统一基类：隔离持久化状态路径、外部子系统桩与事件选择桩。"""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self._orig_state_path = AP.STATE_PATH
        self._orig_te_path = TE.STATE_PATH
        AP.STATE_PATH = os.path.join(self._td.name, "autopilot_state.json")
        TE.STATE_PATH = os.path.join(self._td.name, "turn_state.json")
        AP._clear_autopilot_caches()
        self.g = AutopilotFakeGame()

        self._orig_justifying_fast = DIP.justifying_fast
        self._peace_patch = mock.patch("peacewin.live_conference_readonly", side_effect=lambda g: bool(g.peace_open))
        self._patches = [
            mock.patch("combat.enemy_tags", side_effect=lambda g, tag=None: list(g.enemies)),
            mock.patch("combat.combats", side_effect=lambda g, **kw: []),
            self._peace_patch,
            mock.patch.object(DIP, "country_wargoals_fast", side_effect=lambda g, tag=None, valid_only=True: (list(g.wargoals), True)),
            mock.patch.object(DIP, "justifying_fast", side_effect=lambda g, tag=None: list(g.justifying_list)),
            mock.patch.object(SESS, "is_paused", side_effect=lambda g: bool(g.paused)),
            mock.patch.object(SESS, "pause", side_effect=lambda g, paused=True: (setattr(g, "paused", bool(paused)) or (True, bool(paused)))),
            mock.patch.object(EW, "pending", side_effect=lambda g: list(g.events_pending)),
            mock.patch.object(EW, "open_events", side_effect=lambda g, **kw: {"ok": True, "open": len(g.events_pending), "events": list(g.events_pending)}),
            mock.patch.object(EW, "select_option", side_effect=self._mock_select_event_option),
        ]
        for pt in self._patches:
            pt.start()

    def tearDown(self):
        for pt in reversed(self._patches):
            pt.stop()
        AP._clear_autopilot_caches()
        AP.STATE_PATH = self._orig_state_path
        TE.STATE_PATH = self._orig_te_path
        self._td.cleanup()

    @contextmanager
    def _unpatch_peace_readonly(self):
        """临时恢复 peacewin.live_conference_readonly 真实实现以便直测内存布局解析。"""
        self._peace_patch.stop()
        try:
            yield
        finally:
            self._peace_patch.start()

    def _mock_select_event_option(self, g, index=None, event_id=None, write=False, **kw):
        ev = next((x for x in g.events_pending if x.get("event_id") == event_id), None)
        if not ev:
            return {"ok": False, "error": "not found"}
        opts = ev.get("options") or []
        unresolved = bool(ev.get("unresolved_scope"))
        if write:
            if unresolved:
                return {"ok": False, "blocked_by": "unresolved_scope"}
            g.events_answered.append((event_id, index))
            g.events_pending = [x for x in g.events_pending if x.get("event_id") != event_id]
            return {"ok": True, "event_id": event_id, "chosen": index}
        return {
            "ok": True, "event_id": event_id, "options": opts,
            "recommended": ev.get("recommended"),
            "recommendation_basis": ev.get("recommendation_basis"),
            "auto_resolve_option": ev.get("auto_resolve_option"),
            "unresolved_scope": unresolved,
            "recommendation_blocked": bool(ev.get("recommendation_blocked")),
        }
