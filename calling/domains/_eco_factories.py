# -*- coding: utf-8 -*-
"""工厂分配账本、装备库存与战略资源只读子 Mixin（拆分自 economy.py）。"""
from __future__ import annotations

import struct
import sys

import fastmem as _fm
import offsets as O

from ._shared import (
    CO_PRODUCTION,
    CO_RESOURCES,
    EV_TYPE_ID,
    ML_FACTORIES,
    PS_MIL_LINES,
    PS_VARIANTS_ACTIVE,
    RESOURCE_NAMES,
    RES_ARRAY,
    RES_STRIDE,
    _arr,
    read_scoped,
)


def _sum_resource_trade_rows(rows):
    """按资源名累加贸易账本行金额（单行坏数据跳过，不打断整次读取）。"""
    out = {}
    for row in rows or ():
        try:
            nm = row.get("resource")
            amt = float(row.get("amount") or 0.0)
        except Exception:
            continue
        if nm:
            out[nm] = round(out.get(nm, 0.0) + amt, 2)
    return out


def _sum_production_lines_factories(game, p, lines):
    """按句柄类型（56 军工 / 57 造船 / 71 改装）汇总所有产线的已分配与请求工厂数。"""
    mil_used = nav_used = refit_used = 0
    mil_req = nav_req = refit_req = 0
    is_win = sys.platform == "win32"
    for ln in lines:
        try:
            ht = game.handle_of(ln)["type"]
            used = max(0, int(p.i32(ln + ML_FACTORIES))) + max(0, int(p.i32(ln + 0x1C)))
            req = max(0, int(p.i32(ln + 0xE8))) if is_win else used
        except Exception:
            continue
        if ht == 56:
            mil_used += used
            mil_req += req
        elif ht == 57:
            nav_used += used
            nav_req += req
        elif ht == 71:
            refit_used += used
            refit_req += req
    return mil_used, nav_used, refit_used, mil_req, nav_req, refit_req


def _read_win_civ_factories(p, prod, raw_civ):
    """读取 Windows CProductionStatus 中的民用工厂有效总数与贸易出口占用。"""
    civ_tot = raw_civ
    civ_trade = 0
    civ_with_trade = raw_civ
    try:
        ct = int(p.i64(prod + getattr(O, "PS_CIV_TOTAL_FIXED", 0x390)) // 100000)
        if 0 <= ct <= 5000 and (ct > 0 or raw_civ == 0):
            civ_with_trade = ct
            try:
                tr = int(p.i32(prod + getattr(O, "PS_CIV_TRADE_EXPORT", 0x3E0)))
                if 0 <= tr <= ct:
                    civ_trade = tr
            except Exception:
                civ_trade = 0
            civ_tot = max(0, ct - civ_trade)
    except Exception:
        return raw_civ, 0, raw_civ
    return civ_tot, civ_trade, civ_with_trade


def _read_repair_dockyards(game, p, tag_id):
    """从 CStrategicNavyManager+0x08[tag_idx]+0x1A4 精确读取舰船修理占用船坞数。"""
    # 复测 8 B-12: self._tag2idx 真实类型为 list，兼容 dict/list/tuple 避免抛错归零。
    try:
        gs = game.gamestate
        snm = p.u64(gs + 0x698) if gs else 0
        if not snm:
            return 0
        arr_d = p.u64(snm + 0x08)
        arr_n = int(p.i32(snm + 0x14))
        game._load_tags()
        t2i = getattr(game, "_tag2idx", None)
        if isinstance(t2i, dict):
            tidx = int(t2i.get(tag_id, tag_id))
        elif isinstance(t2i, (list, tuple)) and 0 <= tag_id < len(t2i):
            tidx = int(t2i[tag_id])
        else:
            tidx = int(tag_id)
        if arr_d and 0 <= tidx < arr_n:
            sn = p.u64(arr_d + tidx * 8)
            if sn and 0x10000 < sn < 0x7FFFFFFFFFFF:
                rd = int(p.i32(sn + 0x1A4))
                if 0 <= rd <= 500:
                    return rd
    except Exception:
        return 0
    return 0


def _read_engine_factory_allocation(game, p, c, prod, line_stats, raw_counts):
    """读取 Windows 1.19.5.0 CProductionStatus 权威工厂账本，越界或失败返回 None。"""
    _, nav_used, refit_used, mil_req, nav_req, refit_req = line_stats
    raw_mil, raw_dock, raw_civ = raw_counts
    try:
        mil_tot = int(p.i64(prod + getattr(O, "PS_MIL_TOTAL_FIXED", 0x2D0)) // 100000)
        mil_res = max(0, int(p.i32(prod + 0x308)))
        mil_used_eng = max(0, int(p.i32(prod + 0x2F0)))
        dock_tot = int(p.i64(prod + getattr(O, "PS_DOCK_TOTAL_FIXED", 0x330)) // 100000)
        dock_res = max(0, int(p.i32(prod + 0x368)))
        dock_used_eng = max(0, int(p.i32(prod + 0x350)))
        civ_tot, civ_trade, civ_with_trade = _read_win_civ_factories(p, prod, raw_civ)
        repair_dockyards = _read_repair_dockyards(game, p, c.tag_id)
        if not (
            0 <= mil_tot <= 5000
            and 0 <= dock_tot <= 5000
            and mil_used_eng <= mil_tot + 64
            and dock_used_eng <= dock_tot + 64
        ):
            return None
        mil_avail = max(0, mil_tot - mil_res)
        mil_idle = max(0, mil_avail - mil_used_eng)
        dock_avail = max(0, dock_tot - dock_res - repair_dockyards)
        dock_idle = max(0, dock_avail - dock_used_eng)
        return {
            "source": "engine_production_status",
            "civilian_factories": civ_tot,
            "civilian_total_effective": civ_tot,
            "civilian_from_trade": civ_trade,
            "civilian_total_with_trade": civ_with_trade,
            "civilian_raw_buildings": raw_civ,
            "military_raw_buildings": raw_mil,
            "military_total_effective": mil_tot,
            "military_available": mil_avail,
            "military_used": mil_used_eng,
            "military_requested": mil_req,
            "military_reserved": mil_res,
            "military_idle": mil_idle,
            "naval_raw_buildings": raw_dock,
            "naval_total_effective": dock_tot,
            "naval_available": dock_avail,
            "naval_used": dock_used_eng,
            "naval_build_used": nav_used,
            "naval_refit_used": refit_used,
            "naval_repair_dockyards": repair_dockyards,
            "naval_reserved": dock_res,
            "naval_requested": nav_req + refit_req,
            "naval_idle": dock_idle,
        }
    except Exception:
        return None


class EconomyFactoriesMixin:
    """工厂分配账本、装备库存与战略资源只读子 Mixin。"""

    PS_STOCKPILE = 0x220  # CPdxArray<{CEquipmentVariant*; int64 count x1e5}>

    @read_scoped("factory_allocation", key_fn=lambda self, tag=None: (self._rs_tag_key(tag),))
    def factory_allocation(self, tag=None):
        """引擎精确口径的军工 / 船坞分配账本（纯只读）。

        直接读取引擎实时维护的有效可用工厂数（已计入核心+占领合规+傀儡上供+
        离岸工厂+受损预留+舰船改装线 type 71 + 修理船坞 CStrategicNavy+0x1A4）。
        """
        p = self.p
        c = self._c(tag)
        try:
            prod = p.u64(c.ptr + CO_PRODUCTION)
            lines = _arr(p, prod, PS_MIL_LINES) if prod else []
        except Exception:
            prod, lines = 0, []

        line_stats = _sum_production_lines_factories(self, p, lines)
        from api_country import Country as _BaseCountry
        c_cls = type(c)
        wc_fn = getattr(c, "_win_building_counts", None)
        props_unpatched = issubclass(c_cls, _BaseCountry) and all(
            getattr(c_cls, attr, None) is getattr(_BaseCountry, attr, None)
            and type(getattr(c_cls, attr, None)) is property
            for attr in ("civilian_factories", "military_factories", "naval_dockyards")
        )
        if callable(wc_fn) and props_unpatched and sys.platform == "win32":
            raw_civ, raw_mil, raw_dock = wc_fn()
        else:
            raw_mil = int(getattr(c, "military_factories", 0) or 0)
            raw_dock = int(getattr(c, "naval_dockyards", 0) or 0)
            raw_civ = int(getattr(c, "civilian_factories", 0) or 0)

        if sys.platform == "win32" and prod:
            engine_res = _read_engine_factory_allocation(
                self, p, c, prod, line_stats, (raw_mil, raw_dock, raw_civ)
            )
            if engine_res is not None:
                return engine_res

        mil_used, nav_used, refit_used, mil_req, nav_req, refit_req = line_stats
        nav_used_sum = nav_used + refit_used
        return {
            "source": "lines_sum_fallback",
            "civilian_factories": raw_civ,
            "military_raw_buildings": raw_mil,
            "military_available": raw_mil,
            "military_used": mil_used,
            "military_requested": mil_req,
            "military_reserved": 0,
            "military_idle": max(0, raw_mil - mil_used),
            "naval_raw_buildings": raw_dock,
            "naval_total_effective": raw_dock,
            "naval_available": raw_dock,
            "naval_used": nav_used_sum,
            "naval_build_used": nav_used,
            "naval_refit_used": refit_used,
            "naval_repair_dockyards": 0,
            "naval_reserved": 0,
            "naval_requested": nav_req + refit_req,
            "naval_idle": max(0, raw_dock - nav_used_sum),
        }

    @read_scoped(
        "equipment_stockpile",
        key_fn=lambda self, tag=None, limit=120: (self._rs_tag_key(tag), int(limit)),
    )
    def equipment_stockpile(self, tag=None, limit=120):
        """按装备变体粒度读取库存明细，并同步输出按原型聚合的 totals_by_equipment。"""
        p = self.p
        self._load_equipment()
        ps = p.u64(self._c(tag).ptr + CO_PRODUCTION)
        n = p.i32(ps + self.PS_STOCKPILE + O.PDXARRAY_SIZE)
        base = p.u64(ps + self.PS_STOCKPILE + O.PDXARRAY_DATA)
        out = []
        totals = {}
        if base and n:
            raw = p.try_read(base, 16 * n) or b""
            lim = min(n, len(raw) // 16, limit)
            pairs = [struct.unpack_from("<Qq", raw, i * 16) for i in range(lim)]
            valid_vps = list({vp for vp, _cnt in pairs if vp})
            vp_type = {}
            for vp, blk in zip(valid_vps, _fm.read_batch_or_py(p, [(vp + EV_TYPE_ID, 4) for vp in valid_vps])):
                if blk and len(blk) >= 4:
                    vp_type[vp] = struct.unpack("<i", blk[:4])[0]
            for vp, cnt in pairs:
                tid = vp_type.get(vp) if vp else None
                if vp and tid is None:
                    tid = p.i32(vp + EV_TYPE_ID)
                nm = self._eq_by_id.get(tid) if tid is not None else None
                val = round(cnt / O.FIXED, 1)
                out.append({
                    "equipment": nm,
                    "variant_ptr": hex(vp) if vp else None,
                    "count": val,
                })
                if nm:
                    totals[nm] = round(totals.get(nm, 0.0) + val, 1)
        out.sort(key=lambda r: (str(r.get("equipment")), -float(r.get("count") or 0)))
        active_vs = _arr(p, ps, PS_VARIANTS_ACTIVE)[:limit]
        av_blks = _fm.read_batch_or_py(p, [(v + EV_TYPE_ID, 4) for v in active_vs])
        variants = []
        for v, blk in zip(active_vs, av_blks):
            tid = struct.unpack("<i", blk[:4])[0] if (blk and len(blk) >= 4) else p.i32(v + EV_TYPE_ID)
            nm = self._eq_by_id.get(tid)
            if nm:
                variants.append({"equipment": nm, "variant_ptr": hex(v)})
        return {
            "stockpile": out,
            "totals_by_equipment": totals,
            "available_variants": variants,
            "note": (
                "one row per VARIANT; several rows can share an "
                "`equipment` name (captured / lend-lease / obsolete). "
                "Use totals_by_equipment for the real count."
            ),
        }

    def resources(self, tag=None, include_trade=True, include_ledger=None):
        """战略资源净可得量 = 本土基础产值 + 贸易进口 - 出口（默认并入贸易与实时账本）。

        返回的七个资源键仍是 float；`production` 保留本土产值，`imports` / `exports`
        为贸易账本汇总，`trade_included` 表示贸易扫描是否成功。贸易读取失败一律降级
        为纯本土产值，不抛异常。
        - `include_trade=False`（且未传 `include_ledger`）时仅读纯本土产值，语义纯净；
        - `include_trade=False, include_ledger=True` 可跳过全图贸易扫描，仅 O(1) 附带
          引擎 `CResourceManager` 的含贸易实时账本（`imports_live/available/consumption/balance/shortages`）。
        """
        p = self.p
        r = p.u64(self._c(tag).ptr + CO_RESOURCES)
        if not r:
            return {}
        raw_res = p.try_read(r + RES_ARRAY, len(RESOURCE_NAMES) * RES_STRIDE) if hasattr(p, "try_read") else None
        if raw_res and len(raw_res) == len(RESOURCE_NAMES) * RES_STRIDE:
            out = {
                nm: round(struct.unpack_from("<q", raw_res, i * RES_STRIDE)[0] / O.FIXED, 2)
                for i, nm in enumerate(RESOURCE_NAMES)
            }
        else:
            out = {
                nm: round(p.i64(r + RES_ARRAY + i * RES_STRIDE) / O.FIXED, 2)
                for i, nm in enumerate(RESOURCE_NAMES)
            }
        out["production"] = dict(out)
        out["imports"] = {}
        out["exports"] = {}
        out["trade_included"] = False
        want_ledger = bool(include_trade) if include_ledger is None else bool(include_ledger)
        if want_ledger:
            import _resource_balance as _rb

            ledger = _rb.read_resource_ledger(p, r, RESOURCE_NAMES)
            if ledger is not None:
                out.update(ledger)
        if not include_trade:
            return out
        try:
            import trade_win as TW

            info = TW.country_trades(self, tag, with_imports=True)
            imports = _sum_resource_trade_rows(info.get("imports") or [])
            exports = _sum_resource_trade_rows(info.get("exports") or [])
        except Exception:
            return out
        for nm in RESOURCE_NAMES:
            base_v = out["production"].get(nm, 0.0)
            out[nm] = round(base_v + imports.get(nm, 0.0) - exports.get(nm, 0.0), 2)
        out["imports"] = imports
        out["exports"] = exports
        out["trade_included"] = True
        out["trade_note"] = (
            "resource keys are net available = domestic production + imports - exports; "
            "read `production` for the raw domestic base. imports are derived by scanning "
            "every other country's export book (a deal is stored on the SUPPLIER's side only)."
        )
        return out


__all__ = ["EconomyFactoriesMixin"]
