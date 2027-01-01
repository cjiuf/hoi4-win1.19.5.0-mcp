# -*- coding: utf-8 -*-
"""单个 CCountry 实例的纯只读内存封装（拆解自原 2,719 行 calling/api.py）。"""
from __future__ import annotations

import struct
import sys

import fastmem as _fm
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
        c, m, d = self._win_building_counts()
        return c + m + d

    def _batch_state_cores_and_blds(self, p, states, need_cores):
        """单趟批量收集所有州的核心标志与建筑指针，压缩跨进程 ReadProcessMemory 次数。"""
        hdr_reqs = [(s + 0x158, 16) for s in states]
        if need_cores:
            hdr_reqs.extend((s + self.ST_CORES_ARR, 16) for s in states)
        hdr_blks = _fm.read_batch_or_py(p, hdr_reqs)
        n_st = len(states)
        arr_reqs, bld_idx, core_idx = [], {}, {}
        core_flags, core_reads, core_errors = [False] * n_st, 0, 0
        for i in range(n_st):
            b_blk = hdr_blks[i]
            if b_blk and len(b_blk) >= 16:
                dd, nn = struct.unpack_from("<Q4xi", b_blk, 0)
                if dd and 0 < nn < 400:
                    bld_idx[i] = (len(arr_reqs), nn)
                    arr_reqs.append((dd, 8 * nn))
            if not need_cores:
                continue
            c_blk = hdr_blks[n_st + i]
            if not c_blk or len(c_blk) < 16:
                core_errors += 1
                continue
            cd, cn = struct.unpack_from("<Q4xi", c_blk, 0)
            if not cd or cn <= 0:
                core_reads += 1
            elif cn > 128:
                core_errors += 1
            else:
                core_idx[i] = (len(arr_reqs), cn)
                arr_reqs.append((cd, 4 * cn))
        arr_blks = _fm.read_batch_or_py(p, arr_reqs)
        for i, (ridx, cn) in core_idx.items():
            raw = arr_blks[ridx]
            if raw and len(raw) == 4 * cn:
                core_reads += 1
                core_flags[i] = int(self.tag_id) in struct.unpack("<%di" % cn, raw)
            else:
                core_errors += 1
        return bld_idx, arr_blks, core_flags, core_reads, core_errors

    def _win_building_counts_both(self, include_core=True):
        """单趟批量计算全州建筑与核心州建筑计数，避免全图扫描两遍。"""
        p = self.game.p
        d, n = p.u64(self.ptr + 0x460), p.i32(self.ptr + 0x46C)
        if not d or not (0 < n < 2000):
            return (0, 0, 0), (0, 0, 0)
        states = _fm.read_u64_array(p, d, n)
        bld_idx, arr_blks, core_flags, c_reads, c_errs = self._batch_state_cores_and_blds(p, states, include_core)
        bld_reqs, bld_is_core = [], []
        for i, (ridx, nn) in bld_idx.items():
            raw = arr_blks[ridx]
            if raw and len(raw) >= 8 * nn:
                ic = core_flags[i]
                for b in struct.unpack("<%dQ" % nn, raw[:8 * nn]):
                    bld_reqs.append((b + 0x08, 0x3A))
                    bld_is_core.append(ic)
        civ = mil = dock = cc = cm = cd = 0
        for blk, ic in zip(_fm.read_batch_or_py(p, bld_reqs), bld_is_core):
            if not blk or len(blk) < 0x3A:
                continue
            tid, lvl = struct.unpack_from("<i", blk, 0)[0], struct.unpack_from("<h", blk, 0x38)[0]
            if tid == self.BLD_CIV:
                civ, cc = civ + lvl, cc + (lvl if ic else 0)
            elif tid == self.BLD_MIL:
                mil, cm = mil + lvl, cm + (lvl if ic else 0)
            elif tid == self.BLD_DOCK:
                dock, cd = dock + lvl, cd + (lvl if ic else 0)
        core_res = (None, None, None) if (include_core and n > 0 and c_reads == 0 and c_errs > 0) else (cc, cm, cd)
        return (civ, mil, dock), core_res

    def _win_building_counts(self, core_only=False):
        raw_res, core_res = self._win_building_counts_both(include_core=core_only)
        return core_res if core_only else raw_res

    # ---- 人力 ----
    def _win_manpower_parts(self):
        p = self.game.p
        d, n = p.u64(self.ptr + 0x460), p.i32(self.ptr + 0x46C)
        population = recruitable = available = 0
        if d and 0 < n < 2000:
            states = _fm.read_u64_array(p, d, n)
            off = self.SM_OBJ + self.SM_AVAILABLE
            for blk in _fm.read_batch_or_py(p, [(s + off, 12) for s in states]):
                if not blk or len(blk) < 12:
                    continue
                avail, locked, tot = struct.unpack("<iii", blk[:12])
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
        except (OSError, KeyError, AttributeError, TypeError, ValueError):
            return 0.0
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
        except (OSError, struct.error, KeyError, TypeError, ValueError, RuntimeError):
            propaganda = 0.0
        try:
            v_cp = int(p.i64(self.ptr + getattr(O, "CO_STABILITY_COASTAL_PROT", 0x1600))) / O.FIXED
            if -1.0 <= v_cp <= 1.0:
                coastal_prot = v_cp
        except (OSError, struct.error, KeyError, TypeError, ValueError, RuntimeError):
            coastal_prot = 0.0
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
            ptrs = _fm.read_u64_array(p, data, n) if (data and 0 <= n <= 64) else []
        except (OSError, struct.error, KeyError, TypeError, ValueError, RuntimeError):
            return
        for c in ptrs:
            if not c:
                continue
            try:
                arr, cnt = p.u64(c + self.CMOD_LIST), p.i32(c + self.CMOD_COUNT)
            except (OSError, struct.error, KeyError, TypeError, ValueError, RuntimeError):
                continue
            if not arr or not (0 < cnt <= 512):
                continue
            raw = p.try_read(arr, cnt * self.CMOD_STRIDE) if hasattr(p, "try_read") else None
            if raw and len(raw) >= self.CMOD_STRIDE:
                pairs = [struct.unpack_from("<i4xq", raw, j * self.CMOD_STRIDE) for j in range(min(cnt, len(raw) // self.CMOD_STRIDE))]
            else:
                pairs = []
                for j in range(cnt):
                    try:
                        pairs.append((p.i32(arr + j * self.CMOD_STRIDE), p.i64(arr + j * self.CMOD_STRIDE + 8)))
                    except (OSError, struct.error, KeyError, TypeError, ValueError, RuntimeError):
                        break
            for mid, val in pairs:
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
        except (OSError, KeyError, AttributeError, TypeError, ValueError, RuntimeError):
            return {}
        for row in rows:
            if row.get("key") and row.get("ptr"):
                self._collect_idea_modifiers(self.game.p, row["key"], row["ptr"], out)
        return out

    @property
    def experience(self) -> dict:
        p, out = self.game.p, {"army": None, "navy": None, "air": None}
        try:
            o = p.u64(self.ptr + self.XPS_OBJ)
            if o:
                for k, off in self.XP_OFF.items():
                    out[k] = round(p.u32(o + off) / self.XP_Q15, 2)
        except (OSError, struct.error, KeyError, TypeError, ValueError, RuntimeError):
            return out
        return out

    def _read_effective_factories(self, raw_civ, raw_mil, raw_dock):
        p = getattr(self.game, "p", None)
        try:
            prod = p.u64(self.ptr + O.CO_PRODUCTION_STATUS) if (p is not None and hasattr(p, "u64")) else 0
            if prod and prod > 0x10000:
                e_civ = int(p.i64(prod + getattr(O, "PS_CIV_TOTAL_FIXED", 0x390)) // O.FIXED)
                e_mil = int(p.i64(prod + getattr(O, "PS_MIL_TOTAL_FIXED", 0x2D0)) // O.FIXED)
                e_dock = int(p.i64(prod + getattr(O, "PS_DOCK_TOTAL_FIXED", 0x330)) // O.FIXED)
                try:
                    _tr = int(p.i32(prod + getattr(O, "PS_CIV_TRADE_EXPORT", 0x3E0)))
                    tr = _tr if 0 <= _tr <= e_civ else 0
                except (OSError, struct.error, KeyError, TypeError, ValueError, RuntimeError):
                    tr = 0
                if (0 <= e_civ <= 5000 and 0 <= e_mil <= 5000 and 0 <= e_dock <= 5000
                        and (e_civ + e_mil + e_dock > 0 or (raw_civ + raw_mil + raw_dock) == 0)):
                    return max(0, e_civ - tr), e_mil, e_dock, tr, e_civ, "engine_production_status"
        except (OSError, struct.error, KeyError, AttributeError, TypeError, ValueError, RuntimeError):
            return raw_civ, raw_mil, raw_dock, 0, None, "raw_buildings"
        return raw_civ, raw_mil, raw_dock, 0, None, "raw_buildings"

    def summary(self) -> dict:
        rnd = lambda v, n=4: round(v, n) if isinstance(v, (int, float)) else None
        if sys.platform == "win32":
            unpatched = "_win_building_counts" not in self.__dict__ and type(self)._win_building_counts is Country._win_building_counts
            if unpatched:
                (raw_civ, raw_mil, raw_dock), (core_civ, core_mil, core_dock) = self._win_building_counts_both(include_core=True)
            else:
                raw_civ, raw_mil, raw_dock = self._win_building_counts()
                core_civ, core_mil, core_dock = self._win_building_counts(core_only=True)
            civ, mil, dock, civ_from_trade, civ_with_trade, factory_source = self._read_effective_factories(raw_civ, raw_mil, raw_dock)
        else:
            civ = raw_civ = self.civilian_factories
            mil = raw_mil = self.military_factories
            dock = raw_dock = self.naval_dockyards
            civ_from_trade, civ_with_trade, factory_source = 0, civ, "raw_buildings"
            core_civ = core_mil = core_dock = None
        try:
            wt_val = self.game.world_tension() if hasattr(self.game, "world_tension") else None
        except (OSError, struct.error, KeyError, AttributeError, TypeError, ValueError, RuntimeError):
            wt_val = None
        return {
            "tag": self.tag, "name": self.name, "is_player": self.is_player, "experience": self.experience,
            "civilian_factories": civ, "military_factories": mil, "naval_dockyards": dock,
            "civilian_from_trade": civ_from_trade,
            "civilian_total_with_trade": civ_with_trade if civ_with_trade is not None else civ,
            "factory_source": factory_source,
            "raw_buildings": {"civilian": raw_civ, "military": raw_mil, "dockyards": raw_dock},
            "core_factories": {"civilian": core_civ, "military": core_mil, "dockyards": core_dock},
            "factories_note": "civilian_factories/military_factories/naval_dockyards align with CProductionStatus effective totals (core + occupied x compliance + trade/offmap + subject tribute); raw built levels in raw_buildings",
            "political_power": self.political_power, "stability": rnd(self.stability()),
            "war_support": rnd(self.war_support()), "world_tension": rnd(wt_val),
            "manpower": self.manpower(), "fuel": rnd(self.fuel, 2), "nukes": self.nukes,
            "states": self.state_count, "ruling_party_popularity": rnd(self.ruling_party_popularity),
        }

    def __repr__(self):
        return "<Country %s @%#x>" % (self.tag, self.ptr)
