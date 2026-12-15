# -*- coding: utf-8 -*-
"""单个 CCountry 实例的纯只读内存封装（拆解自原 2,719 行 calling/api.py）。"""
from __future__ import annotations

import struct
import sys

import offsets as O


def _sdiv(a: int, b: int) -> int:
    q = abs(a) // abs(b)
    return q if (a < 0) == (b < 0) else -q


class Country:
    """Read wrapper around a single CCountry instance."""

    BLD_CIV, BLD_MIL, BLD_DOCK = 20013, 20002, 19446
    ST_CORES_ARR = 0xB0
    MP_OBJ = 0x328
    MP_RATIO = 0x10
    SM_OBJ = 0x830
    SM_AVAILABLE = 0x18
    SM_LOCKED = 0x1C
    SM_TOTAL = 0x20
    WIN_CO_COMMAND_POWER = 0x1F0
    STABILITY_PARTY_COEF = 0.15
    WAR_SUPPORT_TENSION_IMPACT = 0.4
    CM_ARRAYS = (0x5D0, 0x5E8)
    CM_PAIRS = 0x10
    CM_CAPACITY = 0x18
    CM_SIZE = 0x1C
    CM_MAX_ID = 65536
    IDEA_MOD_OFF = 0x90
    CMOD_LIST = 0x10
    CMOD_COUNT = 0x18
    CMOD_STRIDE = 16
    XPS_OBJ = 0x1588
    XP_OFF = {"army": 0x10, "navy": 0x28, "air": 0x40}
    XP_Q15 = 32768.0

    def __init__(self, game, tag: str, tag_id: int, ptr: int):
        self.game, self.tag, self.tag_id, self.ptr = game, tag, tag_id, ptr

    # ---- 子对象 ----
    @property
    def economy(self):
        return 0 if O.CO_ECONOMY is None else self.game.p.u64(self.ptr + O.CO_ECONOMY)

    @property
    def politics(self):
        return self.game.p.u64(self.ptr + O.CO_POLITICS)

    # ---- 工业与建筑 ----
    @property
    def military_factories(self) -> int:
        return self._win_building_counts()[1]

    @property
    def naval_dockyards(self) -> int:
        return self._win_building_counts()[2]

    @property
    def civilian_factories(self) -> int:
        return self._win_building_counts()[0]

    @property
    def total_factories(self) -> int:
        return self.civilian_factories + self.military_factories + self.naval_dockyards

    def _state_is_core_win(self, state_ptr):
        """判断 CState 是否属于本国核心州（纯只读 CState + 0xB0 CPdxArray<int32>）。"""
        p = self.game.p
        try:
            cores_d = p.u64(state_ptr + self.ST_CORES_ARR)
            cores_n = p.i32(state_ptr + self.ST_CORES_ARR + 0x0C)
            if not cores_d or cores_n <= 0:
                return False
            if cores_n > 128:
                return None
            return int(self.tag_id) in struct.unpack("<%di" % cores_n, p.read(cores_d, 4 * cores_n))
        except Exception:
            return None

    def _sum_state_buildings(self, p, state_ptr):
        dd, nn = p.u64(state_ptr + 0x158), p.i32(state_ptr + 0x164)
        if not dd or not (0 < nn < 400):
            return 0, 0, 0
        civ = mil = dock = 0
        for b in struct.unpack("<%dQ" % nn, p.read(dd, 8 * nn)):
            try:
                tid = p.i32(b + 0x08)
                lvl = struct.unpack("<h", p.read(b + 0x40, 2))[0]
            except OSError:
                continue
            if tid == self.BLD_CIV:
                civ += lvl
            elif tid == self.BLD_MIL:
                mil += lvl
            elif tid == self.BLD_DOCK:
                dock += lvl
        return civ, mil, dock

    def _win_building_counts(self, core_only=False):
        p = self.game.p
        d, n = p.u64(self.ptr + 0x460), p.i32(self.ptr + 0x46C)
        civ = mil = dock = core_reads = core_errors = 0
        if d and 0 < n < 2000:
            for s in struct.unpack("<%dQ" % n, p.read(d, 8 * n)):
                if core_only:
                    is_core = self._state_is_core_win(s)
                    if is_core is None:
                        core_errors += 1
                        continue
                    core_reads += 1
                    if not is_core:
                        continue
                sc, sm, sd = self._sum_state_buildings(p, s)
                civ += sc
                mil += sm
                dock += sd
        if core_only and n > 0 and core_reads == 0 and core_errors > 0:
            return None, None, None
        return civ, mil, dock

    # ---- 人力 ----
    def _win_manpower_parts(self):
        p = self.game.p
        d, n = p.u64(self.ptr + 0x460), p.i32(self.ptr + 0x46C)
        population = recruitable = available = 0
        if d and 0 < n < 2000:
            for s in struct.unpack("<%dQ" % n, p.read(d, 8 * n)):
                try:
                    tot = p.i32(s + self.SM_OBJ + self.SM_TOTAL)
                    locked = p.i32(s + self.SM_OBJ + self.SM_LOCKED)
                    avail = p.i32(s + self.SM_OBJ + self.SM_AVAILABLE)
                except OSError:
                    continue
                population += tot
                recruitable += tot - locked
                available += avail
        return available, recruitable, recruitable - available, population

    def _win_manpower(self):
        return self._win_manpower_parts()[0]

    def manpower(self):
        return self._win_manpower()

    @property
    def manpower_total(self):
        return self._win_manpower_parts()[1]

    @property
    def population(self):
        return self._win_manpower_parts()[3]

    # ---- 政治 / 稳定度 / 战争支持度 ----
    @property
    def political_power(self) -> int:
        return _sdiv(self.game.p.i64(self.politics + O.PO_POLITICAL_POWER), O.FIXED)

    @property
    def command_power(self):
        try:
            return round(self.game.p.i64(self.ptr + self.WIN_CO_COMMAND_POWER) / O.FIXED, 2)
        except Exception:
            return None

    @property
    def ruling_party_popularity(self) -> float:
        try:
            sub = self.game.p.u64(self.politics + O.PO_RULING_SUB)
            if not sub:
                return None
            v = self.game.p.i64(sub + 0x88) / (O.FIXED * 100)
            return v if 0.0 <= v <= 1.0 else None
        except Exception:
            return None

    def _read_party_stab_mod(self) -> float:
        if sys.platform != "win32":
            return 0.0
        for key in ("stability_popularity_factor", "party_popularity_stability_factor"):
            val = self._win_modifier_value(key)
            if val != 0.0:
                return val
        try:
            if (self.game.modifier_id("stability_popularity_factor") is None
                    and self.game.modifier_id("party_popularity_stability_factor") is None):
                return self._win_modifier_totals().get(0x90, 0) / O.FIXED
        except Exception:
            pass
        return 0.0

    def _read_extra_stability_terms(self):
        if sys.platform != "win32":
            return 0.0, 0.0
        p = getattr(self.game, "p", None)
        if p is None or not hasattr(p, "i64"):
            return 0.0, 0.0
        propaganda = coastal_prot = 0.0
        try:
            v_prop = int(p.i64(self.ptr + getattr(O, "CO_STABILITY_PROPAGANDA", 0x14C0))) / 32768.0
            if -1.0 <= v_prop <= 1.0:
                propaganda = v_prop
        except Exception:
            pass
        try:
            v_cp = int(p.i64(self.ptr + getattr(O, "CO_STABILITY_COASTAL_PROT", 0x1600))) / O.FIXED
            if -1.0 <= v_cp <= 1.0:
                coastal_prot = v_cp
        except Exception:
            pass
        return propaganda, coastal_prot

    @property
    def stability_parts(self) -> dict:
        """拆解稳定度各项构成，严格对齐 CCountry::GetStability。"""
        base = self.stability_base
        mods = self._win_modifier_value("stability_factor") if sys.platform == "win32" else 0.0
        party_mod = self._read_party_stab_mod()
        propaganda, coastal_prot = self._read_extra_stability_terms()
        pop = self.ruling_party_popularity
        party = None if pop is None else round(pop * (self.STABILITY_PARTY_COEF + party_mod), 6)
        total = max(0.0, min(1.0, base + mods + (party or 0.0) + propaganda + coastal_prot))
        return {
            "base": round(base, 6), "modifiers": round(mods, 6), "party_popularity": pop,
            "party_factor_mod": round(party_mod, 6), "party_term": party,
            "propaganda": round(propaganda, 6), "coastal_protection": round(coastal_prot, 6),
            "total": round(total, 6),
        }

    @property
    def stability_base(self) -> float:
        return self.game.p.i64(self.ptr + O.CO_STABILITY_BASE) / O.FIXED

    @property
    def war_support_base(self) -> float:
        return self.game.p.i64(self.ptr + O.CO_WARSUPPORT_BASE) / O.FIXED

    def stability(self) -> float:
        return self.stability_parts["total"]

    def war_support(self) -> float:
        return self.war_support_parts()["total"]

    def war_support_parts(self) -> dict:
        base = self.war_support_base
        mods = self._win_modifier_value("war_support_factor")
        try:
            tension = self.game.world_tension()
        except Exception:
            tension = None
        term = None if tension is None else tension * self.WAR_SUPPORT_TENSION_IMPACT
        total = max(0.0, min(1.0, base + mods + (term or 0.0)))
        return {
            "base": round(base, 6), "modifiers": round(mods, 6),
            "world_tension": None if tension is None else round(tension, 6),
            "tension_term": None if term is None else round(term, 6),
            "tension_known": tension is not None, "total": round(total, 6),
        }

    # ---- 身份与基础字段 ----
    @property
    def name(self) -> str:
        return self.game.p.stdstring(self.ptr + O.CO_NAME) or self.tag

    @property
    def adjective(self) -> str:
        return self.game.p.stdstring(self.ptr + O.CO_ADJECTIVE) or ""

    @property
    def is_player(self) -> bool:
        return self.game.player_tag_id() == self.tag_id

    @property
    def nukes(self) -> int:
        if O.CO_NUKES is None:
            return 0
        p = self.game.p
        data, size = p.u64(self.ptr + O.CO_NUKES), p.i32(self.ptr + O.CO_NUKES + 12)
        if not data or not (0 <= size <= 64):
            return 0
        return int(round(sum(p.i64(data + i * 0x48 + 0x18) for i in range(size)) / 100000000.0))

    @property
    def fuel(self) -> float:
        o = self.game.p.u64(self.ptr + O.CO_FUEL_STATUS)
        return self.game.p.i64(o + 0x08) / 32768.0 if o else 0.0

    @property
    def fuel_capacity(self):
        o = self.game.p.u64(self.ptr + O.CO_FUEL_STATUS)
        return self.game.p.i64(o + 0x10) / 32768.0 if o else 0.0

    @property
    def state_count(self) -> int:
        return self.game.p.i32(self.ptr + O.CO_STATES + O.PDXARRAY_SIZE)

    def state_ptrs(self):
        base, n = self.game.p.u64(self.ptr + O.CO_STATES), self.state_count
        return list(struct.unpack("<%dQ" % n, self.game.p.read(base, 8 * n))) if (base and n > 0) else []

    # ---- 国家修正 ----
    def _read_flat_modifier_totals(self, p):
        try:
            flat_off = getattr(O, "CO_MODIFIER_TOTALS", 0x5B8)
            fd, fn = p.u64(self.ptr + flat_off), p.i32(self.ptr + flat_off + 0x0C)
            if not fd or not (0 < fn < 4096):
                return {}
            fraw = p.try_read(fd, 16 * fn) if hasattr(p, "try_read") else p.read(fd, 16 * fn)
            if not fraw or len(fraw) < 16:
                return {}
            valid = {}
            for i in range(min(fn, len(fraw) // 16)):
                mid, val = struct.unpack_from("<i4xq", fraw, i * 16)
                if 0 <= mid < self.CM_MAX_ID:
                    valid[mid] = val
            return valid
        except Exception:
            return {}

    def _win_modifier_totals(self):
        p = self.game.p
        flat = self._read_flat_modifier_totals(p)
        if flat:
            return flat
        tot = {}
        for base in self.CM_ARRAYS:
            d, n = p.u64(self.ptr + base), p.i32(self.ptr + base + 0x0C)
            ptrs_raw = p.try_read(d, 8 * n) if (d and 0 < n < 2000) else None
            if not ptrs_raw:
                continue
            for cm in struct.unpack("<%dQ" % (len(ptrs_raw) // 8), ptrs_raw):
                self._accumulate_cmodifier(p, cm, tot)
        return tot

    def _accumulate_cmodifier(self, p, cm, tot):
        if not cm:
            return
        arr, cnt = p.u64(cm + self.CM_PAIRS), p.i32(cm + self.CM_SIZE)
        raw = p.try_read(arr, 16 * cnt) if (arr and 0 < cnt < 1000) else None
        if not raw:
            return
        for i in range(min(cnt, len(raw) // 16)):
            mid, val = struct.unpack_from("<i4xq", raw, i * 16)
            if 0 <= mid < self.CM_MAX_ID:
                tot[mid] = tot.get(mid, 0) + val

    def _win_modifier_value(self, name) -> float:
        mid = self.game.modifier_id(name)
        return 0.0 if mid is None else self._win_modifier_totals().get(mid, 0) / O.FIXED

    def modifier(self, name_or_id) -> float:
        mid = self.game.modifier_id(name_or_id) if isinstance(name_or_id, str) else int(name_or_id)
        if mid is None:
            raise KeyError("unknown modifier: %r" % (name_or_id,))
        return self._win_modifier_totals().get(mid, 0) / O.FIXED

    def modifiers(self) -> dict:
        return {self.game.modifier_name(mid) or ("modifier_%d" % mid): v / O.FIXED for mid, v in self._win_modifier_totals().items()}

    def _collect_idea_modifiers(self, p, key, ptr, out):
        try:
            data, n = p.u64(ptr + self.IDEA_MOD_OFF), p.i32(ptr + self.IDEA_MOD_OFF + 12)
        except Exception:
            return
        if not data or not (0 <= n <= 64):
            return
        for i in range(n):
            try:
                c = p.u64(data + i * 8)
                arr = p.u64(c + self.CMOD_LIST) if c else 0
                cnt = p.i32(c + self.CMOD_COUNT) if c else 0
            except Exception:
                continue
            if not arr or not (0 <= cnt <= 512):
                continue
            for j in range(cnt):
                try:
                    mid = p.i32(arr + j * self.CMOD_STRIDE)
                    val = p.i64(arr + j * self.CMOD_STRIDE + 8)
                except Exception:
                    break
                nm = self.game.modifier_name(mid)
                if nm and 0 < mid < 100000 and abs(val) <= 10 ** 8:
                    out.setdefault(nm, []).append({"source": key, "value": round(val / O.FIXED, 6)})

    def modifier_sources(self):
        """按生效民族精神/法案归因国家修正来源。"""
        if sys.platform != "win32":
            return {}
        out = {}
        try:
            rows = self.game.politics(self.tag).get("active_idea_ptrs") or []
        except Exception:
            return {}
        for row in rows:
            if row.get("key") and row.get("ptr"):
                self._collect_idea_modifiers(self.game.p, row["key"], row["ptr"], out)
        return out

    # ---- 三军经验与综合摘要 ----
    @property
    def experience(self) -> dict:
        p = self.game.p
        out = {"army": None, "navy": None, "air": None}
        try:
            o = p.u64(self.ptr + self.XPS_OBJ)
            if o:
                for k, off in self.XP_OFF.items():
                    out[k] = round(p.u32(o + off) / self.XP_Q15, 2)
        except Exception:
            pass
        return out

    def _read_effective_factories(self, raw_civ, raw_mil, raw_dock):
        civ_from_trade, civ_with_trade, source = 0, None, "raw_buildings"
        civ, mil, dock = raw_civ, raw_mil, raw_dock
        try:
            p = getattr(self.game, "p", None)
            prod = p.u64(self.ptr + O.CO_PRODUCTION_STATUS) if (p is not None and hasattr(p, "u64")) else 0
            if prod and prod > 0x10000:
                e_civ_all = int(p.i64(prod + getattr(O, "PS_CIV_TOTAL_FIXED", 0x390)) // O.FIXED)
                e_mil = int(p.i64(prod + getattr(O, "PS_MIL_TOTAL_FIXED", 0x2D0)) // O.FIXED)
                e_dock = int(p.i64(prod + getattr(O, "PS_DOCK_TOTAL_FIXED", 0x330)) // O.FIXED)
                try:
                    _tr = int(p.i32(prod + getattr(O, "PS_CIV_TRADE_EXPORT", 0x3E0)))
                    civ_from_trade = _tr if 0 <= _tr <= e_civ_all else 0
                except Exception:
                    civ_from_trade = 0
                if (0 <= e_civ_all <= 5000 and 0 <= e_mil <= 5000 and 0 <= e_dock <= 5000
                        and (e_civ_all + e_mil + e_dock > 0 or (raw_civ + raw_mil + raw_dock) == 0)):
                    return max(0, e_civ_all - civ_from_trade), e_mil, e_dock, civ_from_trade, e_civ_all, "engine_production_status"
        except Exception:
            pass
        return civ, mil, dock, civ_from_trade, civ_with_trade, source

    def summary(self) -> dict:
        rnd = lambda v, n=4: round(v, n) if isinstance(v, (int, float)) else None
        if sys.platform == "win32":
            raw_civ, raw_mil, raw_dock = self._win_building_counts()
            civ, mil, dock, civ_from_trade, civ_with_trade, factory_source = self._read_effective_factories(raw_civ, raw_mil, raw_dock)
            core_civ, core_mil, core_dock = self._win_building_counts(core_only=True)
        else:
            civ = raw_civ = self.civilian_factories
            mil = raw_mil = self.military_factories
            dock = raw_dock = self.naval_dockyards
            civ_from_trade, civ_with_trade, factory_source = 0, civ, "raw_buildings"
            core_civ = core_mil = core_dock = None
        wt_val = None
        if hasattr(self.game, "world_tension"):
            try:
                wt_val = self.game.world_tension()
            except Exception:
                wt_val = None
        return {
            "tag": self.tag, "name": self.name, "is_player": self.is_player, "experience": self.experience,
            "civilian_factories": civ, "military_factories": mil, "naval_dockyards": dock,
            "civilian_from_trade": civ_from_trade,
            "civilian_total_with_trade": civ_with_trade if civ_with_trade is not None else civ,
            "factory_source": factory_source,
            "raw_buildings": {"civilian": raw_civ, "military": raw_mil, "dockyards": raw_dock},
            "core_factories": {"civilian": core_civ, "military": core_mil, "dockyards": core_dock},
            "factories_note": (
                "civilian_factories/military_factories/naval_dockyards align with "
                "CProductionStatus effective totals (core + occupied x compliance + "
                "trade/offmap + subject tribute); raw built levels in raw_buildings"
            ),
            "political_power": self.political_power, "stability": rnd(self.stability()),
            "war_support": rnd(self.war_support()), "world_tension": rnd(wt_val),
            "manpower": self.manpower(), "fuel": rnd(self.fuel, 2), "nukes": self.nukes,
            "states": self.state_count, "ruling_party_popularity": rnd(self.ruling_party_popularity),
        }

    def __repr__(self):
        return "<Country %s @%#x>" % (self.tag, self.ptr)
