# -*- coding: utf-8 -*-
"""陆军新兵训练传送带只读查询与特种部队上限诊断子 Mixin（拆分自 military_land.py）。"""
from __future__ import annotations

import struct
import sys

import offsets as O

from ._shared import (
    CO_ARMIES,
    DT_NAME,
    _CONV_PROGRESS,
    _arr,
    item_name,
    read_scoped,
)


def _batch_read_conveyor_lines(fm, p, conv_ptrs):
    """批量读取 Win32 传送带结构体及各自排线指针数组。"""
    conv_blk_map = {}
    line_ptrs_map = {}
    c_blks = fm.read_batch(p, [(cv, 0x90) for cv in conv_ptrs])
    if c_blks is None or len(c_blks) != len(conv_ptrs):
        return conv_blk_map, line_ptrs_map, []

    arr_reqs = []
    arr_owners = []
    for cv, cb in zip(conv_ptrs, c_blks):
        if cb is None or len(cb) != 0x90:
            continue
        conv_blk_map[cv] = cb
        l_data = struct.unpack_from("<Q", cb, 0x78)[0]
        l_cap = struct.unpack_from("<i", cb, 0x80)[0]
        l_sz = struct.unpack_from("<i", cb, 0x78 + O.PDXARRAY_SIZE)[0]
        if 0x10000 < l_data < 0x7F0000000000 and 0 < l_sz <= l_cap <= 512:
            arr_reqs.append((l_data, l_sz * 8))
            arr_owners.append((cv, l_sz))

    all_lns = []
    if arr_reqs:
        a_blks = fm.read_batch(p, arr_reqs)
        if a_blks is not None and len(a_blks) == len(arr_reqs):
            for (cv, l_sz), ab in zip(arr_owners, a_blks):
                if ab is not None and len(ab) == l_sz * 8:
                    lps = list(struct.unpack("<%dQ" % l_sz, ab))
                    line_ptrs_map[cv] = lps
                    all_lns.extend(lp for lp in lps if lp)
    return conv_blk_map, line_ptrs_map, all_lns


def _batch_read_line_deployments(fm, p, all_lns):
    """批量读取 Win32 训练排线结构体及对应的 CMilitaryDeployment 字段块。"""
    line_blk_map = {}
    md_blk_map = {}
    if not all_lns:
        return line_blk_map, md_blk_map

    uniq_lns = list(dict.fromkeys(all_lns))
    ln_blks = fm.read_batch(p, [(lp, 0x38) for lp in uniq_lns])
    all_mds = []
    if ln_blks is not None and len(ln_blks) == len(uniq_lns):
        for lp, lb in zip(uniq_lns, ln_blks):
            if lb is None or len(lb) != 0x38:
                continue
            line_blk_map[lp] = lb
            md_p = struct.unpack_from("<Q", lb, 0x30)[0]
            if md_p >= 0x10000000000:
                all_mds.append(md_p)

    if all_mds:
        uniq_mds = list(dict.fromkeys(all_mds))
        md_blks = fm.read_batch(p, [(mp + 0x60, 0x58) for mp in uniq_mds])
        if md_blks is not None and len(md_blks) == len(uniq_mds):
            for mp, mb in zip(uniq_mds, md_blks):
                if mb is not None and len(mb) == 0x58:
                    md_blk_map[mp] = mb
    return line_blk_map, md_blk_map


def _conveyors_read_batch_win(p, conv_ptrs):
    """P3.4：Win32 下批量读取传送带/排线/部署固定偏移块，不可用时静默回落空映射。"""
    if sys.platform != "win32" or not conv_ptrs:
        return {}, {}, {}, {}
    try:
        import fastmem as _fm
        conv_blk_map, line_ptrs_map, all_lns = _batch_read_conveyor_lines(_fm, p, conv_ptrs)
        line_blk_map, md_blk_map = _batch_read_line_deployments(_fm, p, all_lns)
        return conv_blk_map, line_ptrs_map, line_blk_map, md_blk_map
    except Exception:
        return {}, {}, {}, {}


def _populate_conveyor_header_win(p, conv, cb, row):
    """读取 Win32 PE 1.19.5.0 下 CMilitaryDeploymentConveyor 的表头字段。"""
    t_off, prio_off, arr_off = 0x20, 0x50, 0x78
    if cb is not None:
        row["deploy_province"] = int(struct.unpack_from("<i", cb, 0x4C)[0])
        ser = int(struct.unpack_from("<i", cb, 0x48)[0])
        if 0 <= ser <= 1000:
            row["series"] = ser
            row["infinite"] = (ser == 0)
        row["priority"] = int(struct.unpack_from("<i", cb, prio_off)[0])
        tpl_ptr = struct.unpack_from("<Q", cb, t_off)[0]
        row["template"] = item_name(p, tpl_ptr + DT_NAME)
        arr_cap = int(struct.unpack_from("<i", cb, arr_off + 8)[0])
        arr_size = int(struct.unpack_from("<i", cb, arr_off + O.PDXARRAY_SIZE)[0])
        return arr_off, arr_cap, arr_size

    row["deploy_province"] = p.i32(conv + 0x4C)
    try:
        ser = int(p.i32(conv + 0x48))
        if 0 <= ser <= 1000:
            row["series"] = ser
            row["infinite"] = (ser == 0)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('domains._ml_conveyors_read._populate_conveyor_header_win', _diag_e)
    row["priority"] = p.i32(conv + prio_off)
    row["template"] = item_name(p, p.u64(conv + t_off) + DT_NAME)
    arr_cap = p.i32(conv + arr_off + 8)
    arr_size = p.i32(conv + arr_off + O.PDXARRAY_SIZE)
    return arr_off, arr_cap, arr_size


def _populate_conveyor_header(p, conv, cb, row):
    """按平台读取 CMilitaryDeploymentConveyor 字段并返回 `(arr_off, arr_cap, arr_size)`。

    字段布局依构建而异：
      - Linux 1.19.4.1: +0x18 template, +0x48 lines, +0x70 line array, +0x88 priority
      - PE    1.19.5.0: +0x20 template, +0x48 series, +0x4C deploy province (int32),
                        +0x50 priority, +0x78 line array
    """
    if sys.platform == "win32":
        return _populate_conveyor_header_win(p, conv, cb, row)
    t_off, prio_off, arr_off = 0x18, 0x88, 0x70
    row["priority"] = p.i32(conv + prio_off)
    row["template"] = item_name(p, p.u64(conv + t_off) + DT_NAME)
    arr_cap = p.i32(conv + arr_off + 8)
    arr_size = p.i32(conv + arr_off + O.PDXARRAY_SIZE)
    return arr_off, arr_cap, arr_size


def _read_line_md_fallback(p, ln, md, eq_vals):
    """纯逐字段回落路径读取单条训练线的进度、装备率与人力。"""
    pr = p.u32(md + 0x60) / 1e5
    lrow = {"line_ptr": hex(ln), "progress": round(pr, 3), "done": pr >= 0.999}
    if sys.platform == "win32":
        try:
            eq_raw = int(p.i64(md + 0x68))
            if 0 <= eq_raw <= 105000:
                eq_r = round(eq_raw / 1e5, 3)
                lrow["equipment_ratio"] = eq_r
                eq_vals.append(eq_r)
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('domains._ml_conveyors_read._read_line_md_fallback', _diag_e)
        try:
            mp_v = int(p.i32(md + 0xB0))
            if 0 <= mp_v <= 100000:
                lrow["manpower"] = mp_v
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('domains._ml_conveyors_read._read_line_md_fallback', _diag_e)
    return pr, lrow


def _read_line_handle(p, ln, lb, lrow):
    """读取单条训练排线的 `{type, id}` 句柄并写入 `lrow`。"""
    if lb is not None and sys.platform == "win32":
        lt, li = struct.unpack_from("<ii", lb, 0x08)
    else:
        try:
            lt, li = struct.unpack("<ii", p.read(ln + 0x08, 8))
        except Exception:
            return
    if lt > 0 and li >= 0:
        lrow["handle"] = [lt, li]
        lrow["packed_handle"] = (li << 32) | (lt & 0xFFFFFFFF)


def _read_single_conveyor_line(p, ln, line_blk_map, md_blk_map, eq_vals):
    """读取单条训练排线详情，返回 `(pr, lrow)`；部署对象指针无效时返回 `(None, None)`。"""
    lb = line_blk_map.get(ln)
    if lb is not None and sys.platform == "win32":
        md = struct.unpack_from("<Q", lb, 0x30)[0]
    else:
        md = p.u64(ln + 0x30 if sys.platform == "win32" else ln + 0x28)
    if not md or md < 0x10000000000:
        return None, None

    mb = md_blk_map.get(md)
    if mb is not None and sys.platform == "win32":
        pr = struct.unpack_from("<I", mb, 0x00)[0] / 1e5
        lrow = {"line_ptr": hex(ln), "progress": round(pr, 3), "done": pr >= 0.999}
        eq_raw = int(struct.unpack_from("<q", mb, 0x08)[0])
        if 0 <= eq_raw <= 105000:
            eq_r = round(eq_raw / 1e5, 3)
            lrow["equipment_ratio"] = eq_r
            eq_vals.append(eq_r)
        mp_v = int(struct.unpack_from("<i", mb, 0x50)[0])
        if 0 <= mp_v <= 100000:
            lrow["manpower"] = mp_v
    else:
        pr, lrow = _read_line_md_fallback(p, ln, md, eq_vals)

    _read_line_handle(p, ln, lb, lrow)
    return pr, lrow


def _fill_sf_cap_stall(row, sf_info):
    """填充特种部队上限卡死诊断文案（D-23）。"""
    row["stall_reason"] = "special_forces_cap_reached"
    if sf_info:
        row["stall_detail"] = (
            "template %r is special forces and field special-forces battalions (%d) "
            "have reached/exceeded the estimated cap (%d of %d total field battalions); "
            "cancel these lines with cancel_training(conveyor=%r, cancel_all=true) or grow regular army first"
            % (
                row.get("template"),
                sf_info["special_forces_battalions"],
                sf_info["estimated_cap"],
                sf_info["total_field_battalions"],
                row["ptr"],
            )
        )
    else:
        row["stall_detail"] = (
            "template %r is special forces with 0.0 training progress; "
            "likely blocked by special-forces battalion cap" % row.get("template")
        )


def _diagnose_conveyor_stall(row, get_sf_info, name_hints):
    """D-23：对 progress==0.0 的训练带做零注入根因诊断（无部署地 / 缺装备 / 特种兵上限）。"""
    if not row.get("deploy_province"):
        row["stall_reason"] = "no_deploy_location"
        row["stall_detail"] = "conveyor has no deployment province set"
        return

    tpl_l = str(row.get("template") or "").lower()
    eq_avg = row.get("equipment_ratio")
    sf_info = get_sf_info()
    by_name = (sf_info.get("by_name") or {}) if sf_info else {}
    if tpl_l in by_name:
        tpl_sf = bool(by_name[tpl_l].get("is_special_forces"))
    else:
        tpl_sf = any(h in tpl_l for h in name_hints)

    if eq_avg is not None and eq_avg < 0.90:
        row["stall_reason"] = "waiting_for_equipment"
        row["stall_detail"] = (
            "equipment fulfillment is %.1f%% (< 90%%); training cannot progress without equipment"
            % (eq_avg * 100.0)
        )
    elif tpl_sf and (sf_info is None or sf_info.get("at_or_over_cap")):
        _fill_sf_cap_stall(row, sf_info)
    else:
        row["stall_reason"] = "stalled_zero_progress"
        row["stall_detail"] = (
            "progress is 0.0 (equipment_ratio=%s, deploy_province=%s); "
            "check equipment stockpile, manpower, or special-forces cap"
            % (eq_avg, row.get("deploy_province"))
        )


def _summarize_conveyor_lines(row, rows, arr_size, done, best, eq_vals):
    """汇总单条传送带的排线进度、装备满足率与部署状态字段。"""
    row["lines_detail"] = rows
    if len(rows) != arr_size:
        row["lines_mismatch"] = {"array_size": arr_size, "detail_count": len(rows)}
    row["progress"] = round(best, 3)
    row["min_progress"] = round(min(r["progress"] for r in rows), 3) if rows else 0.0
    if eq_vals:
        row["equipment_ratio"] = round(sum(eq_vals) / len(eq_vals), 3)
        row["min_equipment_ratio"] = round(min(eq_vals), 3)
    row["lines_done"] = done
    if not row.get("deploy_province"):
        row["deployment_state"] = "no_location"
    elif rows and done >= len(rows):
        row["deployment_state"] = "ready"
    else:
        row["deployment_state"] = "training"


class MilitaryConveyorsReadMixin:
    """陆军新兵训练传送带只读查询与特种部队上限诊断子 Mixin。"""

    _SPECIAL_FORCES_SUBUNITS = frozenset({
        "paratrooper", "mountaineers", "marine", "marine_commando",
        "penal_battalion", "rangers", "camelry",
    })
    _SPECIAL_FORCES_NAME_HINTS = ("paratroop", "fallschirm", "gebirg", "mountain", "marine")

    def _build_template_sf_index(self, tmpls):
        """把模板编制列表整理为按指针/名称索引的特种兵营数统计表。"""
        by_ptr = {}
        by_name = {}
        sf_set = self._SPECIAL_FORCES_SUBUNITS
        for t in tmpls:
            if not isinstance(t, dict):
                continue
            line_map = t.get("line") or {}
            tot_bat = sum(int(v or 0) for v in line_map.values())
            sf_bat = sum(int(v or 0) for k, v in line_map.items() if str(k).lower() in sf_set)
            rec = {
                "name": t.get("name"),
                "total_battalions": tot_bat,
                "sf_battalions": sf_bat,
                "is_special_forces": sf_bat > 0,
            }
            if t.get("ptr"):
                by_ptr[str(t["ptr"]).lower()] = rec
            if t.get("name"):
                by_name[str(t["name"]).lower()] = rec
        return by_ptr, by_name

    def _estimate_special_forces_cap(self, tag=None):
        """纯只读估算本国特种部队营数占用与上限（0 注入，用于诊断 0.0 卡死训练带，D-23）。"""
        try:
            import divreserve as _dr_sf
            co = self._c(tag)
            p = self.p
            by_ptr, by_name = self._build_template_sf_index(self.template_composition(co.tag) or [])
            total_field_bat = 0
            sf_field_bat = 0
            for d_ptr in (_arr(p, co.ptr, CO_ARMIES) or ()):
                try:
                    ref_ptr = int(p.u64(int(d_ptr) + _dr_sf.CDIV_TEMPLATE) or 0)
                except Exception:
                    ref_ptr = 0
                rec = by_ptr.get(hex(ref_ptr).lower()) if ref_ptr else None
                if rec:
                    total_field_bat += rec["total_battalions"]
                    sf_field_bat += rec["sf_battalions"]
            # HOI4 基础规则：特种部队营上限 = max(24, floor(总营数 * 5%))
            est_cap = max(24, int(total_field_bat * 0.05))
            return {
                "total_field_battalions": total_field_bat,
                "special_forces_battalions": sf_field_bat,
                "estimated_cap": est_cap,
                "at_or_over_cap": sf_field_bat >= est_cap,
                "by_name": by_name,
            }
        except Exception:
            return None

    def _build_conveyor_row(self, p, conv, batch_maps, get_sf_info):
        """组装单条训练传送带的结果行；句柄无法读取时返回 None。"""
        conv_blk_map, line_ptrs_map, line_blk_map, md_blk_map = batch_maps
        cb = conv_blk_map.get(conv)
        if cb is not None:
            h_type, h_id = struct.unpack_from("<ii", cb, 0x08)
        else:
            try:
                h_type, h_id = struct.unpack("<ii", p.read(conv + 0x08, 8))
            except Exception:
                return None

        row = {
            "ptr": hex(conv),
            "handle": [h_type, h_id],
            "packed_handle": (h_id << 32) | (h_type & 0xFFFFFFFF),
        }
        try:
            arr_off, arr_cap, arr_size = _populate_conveyor_header(p, conv, cb, row)
            row["lines"] = arr_size
            row["lines_capacity"] = arr_cap
            rows, done, best, eq_vals = [], 0, 0.0, []
            line_list = line_ptrs_map[conv] if conv in line_ptrs_map else _arr(p, conv, arr_off)
            for ln in line_list:
                pr, lrow = _read_single_conveyor_line(p, ln, line_blk_map, md_blk_map, eq_vals)
                if lrow is None:
                    continue
                rows.append(lrow)
                best = max(best, pr)
                if pr >= 0.999:
                    done += 1
            _summarize_conveyor_lines(row, rows, arr_size, done, best, eq_vals)
            if rows and best <= 0.001:
                _diagnose_conveyor_stall(row, get_sf_info, self._SPECIAL_FORCES_NAME_HINTS)
            prev = _CONV_PROGRESS.get((p.pid, conv))
            if prev is not None and best + 0.01 < prev and best < 0.25:
                row["new_batch"] = True
                row["previous_progress"] = prev
            _CONV_PROGRESS[(p.pid, conv)] = best
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('domains._ml_conveyors_read._build_conveyor_row', _diag_e)
        return row

    @read_scoped("conveyors", key_fn=lambda self, tag=None: (self._rs_tag_key(tag),))
    def conveyors(self, tag=None):
        """实时读取师训练传送带列表（含批次 series、装备满足率与 D-23 零进度诊断）。"""
        p = self.p
        c = self._c(tag)
        dep = p.u64(c.ptr + O.CO_DEPLOYMENT_STATUS)
        if not dep:
            return []

        sf_info_cache = [False, None]

        def _get_sf_info():
            if not sf_info_cache[0]:
                sf_info_cache[0] = True
                sf_info_cache[1] = self._estimate_special_forces_cap(c.tag)
            return sf_info_cache[1]

        conv_ptrs = list(_arr(p, dep, O.CO_DEPLOYMENT_CONVEYORS))
        batch_maps = _conveyors_read_batch_win(p, conv_ptrs)
        out = []
        for conv in conv_ptrs:
            row = self._build_conveyor_row(p, conv, batch_maps, _get_sf_info)
            if row is not None:
                out.append(row)
        return out
