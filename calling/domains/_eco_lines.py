# -*- coding: utf-8 -*-
"""装备类型表与军工/船坞产线只读查询子 Mixin（拆分自 economy.py）。"""
from __future__ import annotations

import os
import struct
import sys

import offsets as O

from ._shared import (
    CO_PRODUCTION,
    ET_ID,
    ET_NAME,
    EV_TYPE_ID,
    ML_EFF_COST,
    ML_FACTORIES,
    ML_MAX_EFFICIENCY,
    ML_OUTPUT,
    ML_PRIORITY,
    ML_UNIT_COST,
    ML_VARIANT,
    PS_LINES,
    PS_VARIANTS_ACTIVE,
    REPO_ROOT,
    _arr,
    item_name,
    read_scoped,
)


def _build_line_vtable_map(p):
    """构造已知产线虚表地址到类名的快速映射，避免冷启动触发 ObjectIndex 全堆扫描。"""
    vt_names = {}
    for cls_name, attr in (
        ("CMilitaryProductionLine", "VT_MIL_LINE"),
        ("CNavalProductionLine", "VT_NAV_LINE"),
    ):
        rva = getattr(O, attr, None)
        if rva:
            vt_names[p.base + rva] = cls_name
    return vt_names


def _collect_line_batch_reqs(line_ptrs, l_blks, vt_names):
    """解析第一批产线固定块，汇总产线块映射、变体指针列表与效率数组批读请求。"""
    line_blk_map = {}
    var_ptrs = []
    eff_reqs = []
    eff_owners = []
    for ln_ptr, lb in zip(line_ptrs, l_blks):
        if lb is None or len(lb) != 0x100:
            continue
        line_blk_map[ln_ptr] = lb
        vp = struct.unpack_from("<Q", lb, ML_VARIANT)[0]
        if vp:
            var_ptrs.append(vp)
        cls_b = vt_names.get(struct.unpack_from("<Q", lb, 0x00)[0])
        if cls_b != "CMilitaryProductionLine":
            continue
        fac_b = int(struct.unpack_from("<i", lb, ML_FACTORIES)[0])
        arr_d = int(struct.unpack_from("<Q", lb, O.ML_EFFICIENCY_ARR)[0])
        arr_sz = int(struct.unpack_from("<i", lb, O.ML_EFFICIENCY_ARR + 0x0C)[0])
        if 0x10000 < arr_d < 0x7F0000000000 and 0 < arr_sz <= 256:
            n_read = min(arr_sz, max(fac_b, 1))
            eff_reqs.append((arr_d, n_read * 8))
            eff_owners.append((ln_ptr, n_read))
    return line_blk_map, list(dict.fromkeys(var_ptrs)), eff_reqs, eff_owners


def _read_variant_heap_strings(p, fm, heap_reqs, heap_owners):
    """第三批 fastmem 批读，读取超出 SSO 容量的变体名堆字符串字节。"""
    var_heap_str = {}
    if not heap_reqs:
        return var_heap_str
    h_blks = fm.read_batch(p, heap_reqs)
    if h_blks is None or len(h_blks) != len(heap_reqs):
        return var_heap_str
    for vp, hb in zip(heap_owners, h_blks):
        if hb is not None:
            var_heap_str[vp] = hb
    return var_heap_str


def _collect_variant_and_eff_blks(p, fm, uniq_v, eff_reqs, eff_owners):
    """执行第二、三批 fastmem 批读，获取变体头部块、堆字符串字节与效率数组原始字节。"""
    var_blk_map = {}
    eff_raw_map = {}
    reqs2 = [(vp, 0x48) for vp in uniq_v] + eff_reqs
    if not reqs2:
        return var_blk_map, {}, eff_raw_map
    blks2 = fm.read_batch(p, reqs2)
    if blks2 is None or len(blks2) != len(reqs2):
        return var_blk_map, {}, eff_raw_map

    nv = len(uniq_v)
    heap_reqs, heap_owners = [], []
    for vp, vb in zip(uniq_v, blks2[:nv]):
        if vb is None or len(vb) != 0x48:
            continue
        var_blk_map[vp] = vb
        s_len = struct.unpack_from("<Q", vb, O.VARIANT_NAME + 0x10)[0]
        s_cap = struct.unpack_from("<Q", vb, O.VARIANT_NAME + 0x18)[0]
        if 0 < s_len <= s_cap < 256 and s_cap > 15:
            s_ptr = struct.unpack_from("<Q", vb, O.VARIANT_NAME)[0]
            if 0x10000 < s_ptr < 0x7F0000000000:
                heap_reqs.append((s_ptr, s_len))
                heap_owners.append(vp)
    for (ln_ptr, n_read), eb in zip(eff_owners, blks2[nv:]):
        if eb is not None and len(eb) == n_read * 8:
            eff_raw_map[ln_ptr] = (n_read, eb)
    var_heap_str = _read_variant_heap_strings(p, fm, heap_reqs, heap_owners)
    return var_blk_map, var_heap_str, eff_raw_map


def _batch_read_production_lines(p, line_ptrs, vt_names):
    """P3.4 批量读取产线块、关联变体头部与实时效率数组，不可用时自动回落空映射。"""
    empty = ({}, {}, {}, {})
    if not line_ptrs:
        return empty
    try:
        import fastmem as _fm

        l_blks = _fm.read_batch(p, [(ln_ptr, 0x100) for ln_ptr in line_ptrs])
        if l_blks is None or len(l_blks) != len(line_ptrs):
            return empty
        line_blk_map, uniq_v, eff_reqs, eff_owners = _collect_line_batch_reqs(
            line_ptrs, l_blks, vt_names
        )
        var_blk_map, var_heap_str, eff_raw_map = _collect_variant_and_eff_blks(
            p, _fm, uniq_v, eff_reqs, eff_owners
        )
        return line_blk_map, var_blk_map, var_heap_str, eff_raw_map
    except Exception:
        return empty


def _read_handle_pair(game, v):
    """安全调用 handle_of 读取对象句柄二元组 [type, id]，失败返回 None。"""
    try:
        vh = game.handle_of(v)
        if isinstance(vh, dict) and vh.get("type"):
            return [int(vh["type"]), int(vh["id"])]
    except Exception:
        return None
    return None


def _decode_variant_name_from_blk(p, v, vb, var_heap_str):
    """从批读变体块解析 MSVC std::string 变体名（SSO <= 15 切片，堆串查批读表）。"""
    try:
        s_len = struct.unpack_from("<Q", vb, O.VARIANT_NAME + 0x10)[0]
        s_cap = struct.unpack_from("<Q", vb, O.VARIANT_NAME + 0x18)[0]
        if not (0 < s_len <= s_cap < 256 and s_cap >= 15):
            return None
        if s_cap <= 15:
            raw_s = vb[O.VARIANT_NAME:O.VARIANT_NAME + s_len]
            return raw_s.decode("utf-8", "replace") or None
        if v in var_heap_str:
            return var_heap_str[v].decode("utf-8", "replace") or None
        return item_name(p, v + O.VARIANT_NAME) or None
    except Exception:
        return None


def _read_variant_info_direct(game, p, v):
    """非批读路径直接从内存读取变体装备类型 ID、自定义名称与句柄。"""
    if not v:
        return None, None, None
    eid = p.i32(v + EV_TYPE_ID)
    vname = None
    try:
        raw_vn = item_name(p, v + O.VARIANT_NAME)
        if raw_vn:
            vname = raw_vn
    except Exception:
        vname = None
    vhandle = _read_handle_pair(game, v)
    return eid, vname, vhandle


def _read_variant_info_batched(game, p, v, vb, var_heap_str):
    """从批读变体块读取装备类型 ID、自定义名称与句柄，缺失时自动回落单次读。"""
    if vb is None:
        return _read_variant_info_direct(game, p, v)
    eid = int(struct.unpack_from("<i", vb, EV_TYPE_ID)[0])
    vname = _decode_variant_name_from_blk(p, v, vb, var_heap_str)
    ht, hi = struct.unpack_from("<ii", vb, O.VARIANT_HANDLE)
    if ht > 0 and hi >= 0:
        vhandle = [int(ht), int(hi)]
    else:
        vhandle = _read_handle_pair(game, v)
    return eid, vname, vhandle


def _read_line_core_fields(game, p, ln_ptr, lb, vt_names, var_blk_map, var_heap_str):
    """解析单条产线的核心数值与关联变体字段（支持批读块与逐字段回落路径）。"""
    if lb is not None:
        v = struct.unpack_from("<Q", lb, ML_VARIANT)[0]
        vb = var_blk_map.get(v) if v else None
        eid, vname, vhandle = _read_variant_info_batched(game, p, v, vb, var_heap_str)
        cost = struct.unpack_from("<q", lb, ML_UNIT_COST)[0] / O.FIXED
        icpd = struct.unpack_from("<q", lb, ML_OUTPUT)[0] / O.FIXED
        cls_name = vt_names.get(struct.unpack_from("<Q", lb, 0x00)[0]) or game.oi.class_of(ln_ptr)
        fac = int(struct.unpack_from("<i", lb, ML_FACTORIES)[0])
        max_eff = int(struct.unpack_from("<i", lb, ML_MAX_EFFICIENCY)[0])
        unit_prog_ic = round(struct.unpack_from("<q", lb, ML_EFF_COST)[0] / O.FIXED, 3)
        prio = int(struct.unpack_from("<i", lb, ML_PRIORITY)[0])
        return eid, vname, vhandle, cost, icpd, cls_name, fac, max_eff, unit_prog_ic, prio

    v = p.u64(ln_ptr + ML_VARIANT)
    eid, vname, vhandle = _read_variant_info_direct(game, p, v)
    cost = p.i64(ln_ptr + ML_UNIT_COST) / O.FIXED
    icpd = p.i64(ln_ptr + ML_OUTPUT) / O.FIXED
    cls_name = vt_names.get(p.u64(ln_ptr)) or game.oi.class_of(ln_ptr)
    fac = p.i32(ln_ptr + ML_FACTORIES)
    max_eff = p.i32(ln_ptr + ML_MAX_EFFICIENCY)
    unit_prog_ic = round(p.i64(ln_ptr + ML_EFF_COST) / O.FIXED, 3)
    prio = p.i32(ln_ptr + ML_PRIORITY)
    return eid, vname, vhandle, cost, icpd, cls_name, fac, max_eff, unit_prog_ic, prio


def _read_mil_line_efficiency(p, ln_ptr, lb, fac, eff_raw_map):
    """读取 CMilitaryProductionLine+0xC0 各工厂槽位实时生产效率（ratio 与 pct）。"""
    try:
        if ln_ptr in eff_raw_map:
            n_read, raw_e = eff_raw_map[ln_ptr]
        else:
            if lb is not None:
                arr_d = int(struct.unpack_from("<Q", lb, O.ML_EFFICIENCY_ARR)[0])
                arr_sz = int(struct.unpack_from("<i", lb, O.ML_EFFICIENCY_ARR + 0x0C)[0])
            else:
                arr_d = int(p.u64(ln_ptr + O.ML_EFFICIENCY_ARR))
                arr_sz = int(p.i32(ln_ptr + O.ML_EFFICIENCY_ARR + 0x0C))
            if 0x10000 < arr_d < 0x7F0000000000 and 0 < arr_sz <= 256:
                n_read = min(arr_sz, max(fac, 1))
                raw_e = p.read(arr_d, n_read * 8)
            else:
                return None, None
        if n_read <= 0 or len(raw_e) != n_read * 8:
            return None, None
        vals_e = struct.unpack("<%dq" % n_read, raw_e)
        active_e = vals_e[:fac] if fac > 0 else vals_e[:1]
        pct_val = (sum(active_e) / float(len(active_e))) / float(O.ML_EFFICIENCY_Q15_SCALE)
        if 0.0 <= pct_val <= 300.0:
            return round(pct_val / 100.0, 4), round(pct_val, 2)
    except Exception:
        return None, None
    return None, None


def _build_production_line_row(game, p, idx, ln_ptr, vt_names, batch_data):
    """构造单条产线对外字典记录，兼容军工实时效率与海军单舰船坞硬上限字段。"""
    line_blk_map, var_blk_map, var_heap_str, eff_raw_map = batch_data
    lb = line_blk_map.get(ln_ptr)
    (
        eid, vname, vhandle, cost, icpd, cls_name, fac, max_eff, unit_prog_ic, prio,
    ) = _read_line_core_fields(game, p, ln_ptr, lb, vt_names, var_blk_map, var_heap_str)

    eff_ratio, eff_pct = (None, None)
    if cls_name == "CMilitaryProductionLine":
        eff_ratio, eff_pct = _read_mil_line_efficiency(p, ln_ptr, lb, fac, eff_raw_map)

    row = {
        "index": idx,
        "ptr": hex(ln_ptr),
        "equipment": game._eq_by_id.get(eid),
        "variant_name": vname,
        "variant_handle": vhandle,
        "factories": fac,
        # 空转（0 厂）产线是玩家留下的真实空线而非读数故障，显式标注避免误判。
        "idle": fac == 0,
        "unit_cost": round(cost, 3),
        # +0x38 为当前在造单件已投入 IC 进度，而非单件折后造价。
        "unit_progress_ic": unit_prog_ic,
        # +0x30 为整线日产 IC（非日产件数）。
        "output_per_day": round(icpd, 3),
        "output_units_per_day": (round(icpd / cost, 4) if cost > 0 else None),
        "efficiency": eff_ratio,
        "efficiency_pct": eff_pct,
        "max_efficiency": max_eff,
        "priority": prio,
        "class": cls_name,
    }
    # P2-9: CNavalProductionLine+0xC8 为引擎单舰船坞硬上限（主力/重巡 5，轻巡/驱逐/潜艇 10，运输船 15）。
    if cls_name == "CNavalProductionLine" and 1 <= max_eff <= 25:
        row["max_dockyards"] = max_eff
    return row


def _enrich_obsolete_analysis(game, p, ps, rows):
    """调用 equipmeta 为产线附加过时判定、升级目标与换线回本天数分析。"""
    try:
        import equipmeta as _em

        avail = []
        seen_v = set()
        for v in _arr(p, ps, PS_VARIANTS_ACTIVE):
            nm = game._eq_by_id.get(p.i32(v + EV_TYPE_ID))
            if nm and nm not in seen_v:
                seen_v.add(nm)
                avail.append(nm)
        analysis = _em.analyze_production_lines(rows, avail)
        for row in rows:
            info = analysis.get(row["index"])
            if not info:
                continue
            row["archetype"] = info.get("archetype")
            row["variant_year"] = info.get("variant_year")
            row["obsolete"] = bool(info.get("obsolete"))
            row["upgrade_to"] = info.get("upgrade_to")
            if info.get("obsolete"):
                row["upgrade_to_year"] = info.get("upgrade_to_year")
                row["upgrade_gain"] = info.get("upgrade_gain")
                row["retool_cost"] = info.get("retool_cost")
                row["payback_days"] = info.get("payback_days")
                row["suggested_action"] = info.get("suggested_action")
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('domains._eco_lines._enrich_obsolete_analysis', _diag_e)


class EconomyLinesMixin:
    """装备类型加载、可产变体清单与军工/船坞产线查询子 Mixin。"""

    def _win_equipment_types(self):
        """读取 PE 构建的 {装备原型 ID: 脚本键名} 映射，优先走本地安全缓存。"""
        import safe_cache

        path = os.path.join(REPO_ROOT, "research", "windows", "eqtypes_win.pkl")
        try:
            if safe_cache.exists(path):
                data = safe_cache.load(path)
                if len(data) > 100:
                    return data
        except (safe_cache.UnsafePickleError, safe_cache.CacheIntegrityError):
            raise
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('domains._eco_lines._win_equipment_types', _diag_e)
        data = {}
        for t in self.win_scan_class("CEquipmentType"):
            nm = item_name(self.p, t + 0x18)
            if nm:
                data[self.p.i32(t + 0x08)] = nm
        if len(data) > 100:
            try:
                safe_cache.save(path, data, fmt="json")
            except Exception as _diag_e:
                import diag as _diag; _diag.warn('domains._eco_lines._win_equipment_types', _diag_e)
        return data

    def _load_equipment(self):
        """惰性加载装备类型 ID <-> 脚本键名映射（Windows 优先走本地小缓存避免冷启动扫堆）。"""
        if getattr(self, "_eq_by_id", None) is not None:
            return
        p = self.p
        if sys.platform == "win32":
            byid = self._win_equipment_types()
            if byid:
                self._eq_by_id = byid
                self._eq_by_name = {v: k for k, v in byid.items()}
                return
        db = self.oi.singleton("CEquipmentDatabase")
        if not db and sys.platform == "win32":
            byid = self._win_equipment_types()
            self._eq_by_id = byid
            self._eq_by_name = {v: k for k, v in byid.items()}
            return
        if not db:
            self._eq_by_id, self._eq_by_name = {}, {}
            return
        byid, byname = {}, {}
        # CEquipmentDatabase+0x68 为 CPdxArray<CEquipmentArchetype*>（1.19.5 布局）。
        for off in (0x68,):
            for t in _arr(p, db, off):
                if not t:
                    continue
                nm = item_name(p, t + ET_NAME)
                if nm:
                    byid[p.i32(t + ET_ID)] = nm
                    byname[nm] = t
        self._eq_by_id, self._eq_by_name = byid, byname

    def equipment_types(self, filter_text=""):
        """按关键字过滤并返回排序后的全部装备原型脚本名列表。"""
        self._load_equipment()
        flt = filter_text.lower()
        return sorted(n for n in self._eq_by_name if not flt or flt in n.lower())

    @read_scoped("_active_variant_names", key_fn=lambda self, tag=None: (self._rs_tag_key(tag),))
    def _active_variant_names(self, tag=None):
        """纯内存读取本国已解锁可生产的装备型号名列表（< 1ms）。"""
        p = self.p
        self._load_equipment()
        ps = p.u64(self._c(tag).ptr + CO_PRODUCTION)
        out = []
        seen = set()
        for v in _arr(p, ps, PS_VARIANTS_ACTIVE):
            nm = self._eq_by_id.get(p.i32(v + EV_TYPE_ID))
            if nm and nm not in seen:
                seen.add(nm)
                out.append(nm)
        return out

    @read_scoped(
        "production_lines",
        key_fn=lambda self, tag=None, include_obsolete=True: (
            self._rs_tag_key(tag), bool(include_obsolete),
        ),
    )
    def production_lines(self, tag=None, include_obsolete=True):
        """只读获取国家全部军工/海军产线详情、实时效率与过时升级分析。"""
        p = self.p
        self._load_equipment()
        ps = p.u64(self._c(tag).ptr + CO_PRODUCTION)
        vt_names = _build_line_vtable_map(p)
        line_ptrs = list(_arr(p, ps, PS_LINES))
        batch_data = _batch_read_production_lines(p, line_ptrs, vt_names)
        out = [
            _build_production_line_row(self, p, idx, ln_ptr, vt_names, batch_data)
            for idx, ln_ptr in enumerate(line_ptrs)
        ]
        if include_obsolete and out:
            _enrich_obsolete_analysis(self, p, ps, out)
        return out


__all__ = ["EconomyLinesMixin"]
