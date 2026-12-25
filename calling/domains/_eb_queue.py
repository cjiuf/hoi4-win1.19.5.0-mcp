# -*- coding: utf-8 -*-
"""建造队列只读查询与批读解析子 Mixin（拆分自 economy_build.py）。"""
from __future__ import annotations

import struct

import offsets as O

from ._shared import (
    BG_LEVEL,
    BG_TYPE_ID,
    BL_BUILDING,
    BL_COST,
    BL_PROGRESS,
    BL_RATE,
    CO_PRODUCTION,
    CO_STATES,
    PS_CONSTRUCTION,
    ST_BUILDINGS,
    ST_ID,
    _arr,
    read_scoped,
)

# 指针合法区间上下界（用于批读前校验堆指针，避免越界读入垃圾地址）
_MIN_HEAP_PTR = 0x10000
_MIN_PROV_PTR = 0x100000000
_MAX_USER_PTR = 0x7F0000000000


def _parse_state_building_headers(state_ptrs, st_blks):
    """解析批读得到的 CState 头部块，汇总建筑数组批读请求与空数组州元信息。"""
    st_blk_map = {}
    arr_reqs = []
    arr_owners = []
    state_meta_list = []
    blk_len = ST_BUILDINGS + 0x10
    for s, sb in zip(state_ptrs, st_blks):
        if sb is None or len(sb) != blk_len:
            continue
        st_blk_map[s] = sb
        sid_b = int(struct.unpack_from("<i", sb, ST_ID)[0])
        b_data = struct.unpack_from("<Q", sb, ST_BUILDINGS)[0]
        b_cap = struct.unpack_from("<i", sb, ST_BUILDINGS + 8)[0]
        b_sz = struct.unpack_from("<i", sb, ST_BUILDINGS + O.PDXARRAY_SIZE)[0]
        if _MIN_HEAP_PTR < b_data < _MAX_USER_PTR and 0 < b_sz <= b_cap <= 512:
            arr_reqs.append((b_data, b_sz * 8))
            arr_owners.append((s, sid_b, b_sz))
        else:
            state_meta_list.append((s, sid_b, []))
    return st_blk_map, arr_reqs, arr_owners, state_meta_list


def _read_state_building_ptr_arrays(p, fm, arr_reqs, arr_owners, state_meta_list):
    """批读各州建筑指针数组，成功返回 (True, 全部建筑指针列表)，失败返回 (False, [])。"""
    if not arr_reqs:
        return True, []
    ab_blks = fm.read_batch(p, arr_reqs)
    if ab_blks is None or len(ab_blks) != len(arr_reqs):
        return False, []
    state_bptrs = []
    for (s, sid_b, b_sz), ab in zip(arr_owners, ab_blks):
        if ab is None or len(ab) != b_sz * 8:
            continue
        bps = list(struct.unpack("<%dQ" % b_sz, ab))
        state_meta_list.append((s, sid_b, bps))
        state_bptrs.extend(bp for bp in bps if bp)
    return True, state_bptrs


def _read_building_blocks(p, fm, state_bptrs):
    """去重并批读所有 CBuilding 对象头部块（用于解析类型 ID 与当前等级）。"""
    bld_blk_map = {}
    if not state_bptrs:
        return bld_blk_map
    uniq_bps = list(dict.fromkeys(state_bptrs))
    blk_len = BG_LEVEL + 2
    bp_blks = fm.read_batch(p, [(bp, blk_len) for bp in uniq_bps])
    if bp_blks is None or len(bp_blks) != len(uniq_bps):
        return bld_blk_map
    for bp, bb in zip(uniq_bps, bp_blks):
        if bb is not None and len(bb) == blk_len:
            bld_blk_map[bp] = bb
    return bld_blk_map


def _batch_read_state_buildings(p, state_ptrs):
    """P3.4 三段式 fastmem 批读州块、建筑数组与建筑块，失败时返回空集合回落纯 Python。"""
    if not state_ptrs:
        return {}, [], {}
    try:
        import fastmem as _fm
        st_blks = _fm.read_batch(p, [(s, ST_BUILDINGS + 0x10) for s in state_ptrs])
        if st_blks is None or len(st_blks) != len(state_ptrs):
            return {}, [], {}
        st_blk_map, arr_reqs, arr_owners, state_meta_list = _parse_state_building_headers(
            state_ptrs, st_blks
        )
        ok, state_bptrs = _read_state_building_ptr_arrays(
            p, _fm, arr_reqs, arr_owners, state_meta_list
        )
        if not ok:
            return {}, [], {}
        bld_blk_map = _read_building_blocks(p, _fm, state_bptrs)
        return st_blk_map, state_meta_list, bld_blk_map
    except Exception:
        return {}, [], {}


def _populate_state_maps_from_batch(p, state_meta_list, bld_blk_map, bld_by_id, bld_to_state, state_blds):
    """利用批读缓存填充 CBuilding* -> state_id 反查表与州建筑等级表。"""
    for _s, sid, bps in state_meta_list:
        bmap = {}
        for bp in bps:
            bld_to_state[bp] = sid
            bb = bld_blk_map.get(bp)
            if bb is not None:
                tid_b = int(struct.unpack_from("<i", bb, BG_TYPE_ID)[0])
                lv_b = int(struct.unpack_from("<h", bb, BG_LEVEL)[0])
            else:
                tid_b = p.i32(bp + BG_TYPE_ID)
                lv_b = struct.unpack("<h", p.read(bp + BG_LEVEL, 2))[0]
            nm = bld_by_id.get(tid_b)
            if nm:
                bmap[nm] = lv_b
        state_blds[sid] = bmap


def _populate_state_maps_scalar(p, state_ptrs, bld_by_id, bld_to_state, state_blds):
    """纯 Python 标量读取回落路径，填充 CBuilding* -> state_id 与州建筑等级表。"""
    for s in state_ptrs:
        sid = p.i32(s + ST_ID)
        bmap = {}
        for bp in _arr(p, s, ST_BUILDINGS):
            bld_to_state[bp] = sid
            nm = bld_by_id.get(p.i32(bp + BG_TYPE_ID))
            if nm:
                bmap[nm] = struct.unpack("<h", p.read(bp + BG_LEVEL, 2))[0]
        state_blds[sid] = bmap


def _build_state_building_maps(p, c_obj, bld_by_id):
    """预建本国 CBuilding* -> state_id 反查表及各州建筑等级映射。"""
    # 2026-11-22 (P3-4): 仅遍历本国自有州（~24 州 / ~72 指针，< 1ms），
    # 精确补齐每条建造线的 state / state_name / slots_free。
    bld_to_state = {}
    state_blds = {}
    try:
        state_ptrs = list(_arr(p, c_obj.ptr, CO_STATES))
        st_blk_map, state_meta_list, bld_blk_map = _batch_read_state_buildings(p, state_ptrs)
        if st_blk_map and len(state_meta_list) == len(state_ptrs):
            _populate_state_maps_from_batch(
                p, state_meta_list, bld_blk_map, bld_by_id, bld_to_state, state_blds
            )
        else:
            _populate_state_maps_scalar(p, state_ptrs, bld_by_id, bld_to_state, state_blds)
    except Exception:
        return bld_to_state, state_blds
    return bld_to_state, state_blds


def _load_slot_context(c_obj):
    """加载占槽建筑集合与国家建筑槽位加成倍率，不可用时安全降级。"""
    slot_buildings = set()
    slot_bonus = None
    try:
        import statemeta as _sm
        slot_buildings = _sm._load_slot_buildings()
        try:
            slot_bonus = (c_obj.modifiers() or {}).get("global_building_slots_factor")
        except Exception:
            slot_bonus = None
    except Exception:
        _sm = None
    return _sm, slot_buildings, slot_bonus


def _collect_queue_line_blocks(line_ptrs, l_blks, vtb_abs):
    """解析第一批产线固定块，提取块映射与建筑线关联的 CBuilding 指针列表。"""
    line_blk_map = {}
    extra_b = []
    blk_len = BL_BUILDING + 8
    for line_ptr, lb in zip(line_ptrs, l_blks):
        if lb is None or len(lb) != blk_len:
            continue
        line_blk_map[line_ptr] = lb
        vp = struct.unpack_from("<Q", lb, 0x00)[0]
        if vtb_abs and vp == vtb_abs:
            bp = struct.unpack_from("<Q", lb, BL_BUILDING)[0]
            if bp:
                extra_b.append(bp)
    return line_blk_map, extra_b


def _read_line_building_type_ids(p, fm, extra_b):
    """批读建造线关联 CBuilding 的 BG_TYPE_ID 字段。"""
    type_map = {}
    if not extra_b:
        return type_map
    uniq_eb = list(dict.fromkeys(extra_b))
    eb_blks = fm.read_batch(p, [(bp + BG_TYPE_ID, 4) for bp in uniq_eb])
    if eb_blks is None or len(eb_blks) != len(uniq_eb):
        return type_map
    for bp, ebb in zip(uniq_eb, eb_blks):
        if ebb is not None and len(ebb) == 4:
            type_map[bp] = int(struct.unpack_from("<i", ebb, 0)[0])
    return type_map


def _batch_read_queue_lines(p, line_ptrs, vtb_abs):
    """批读建造队列产线头部块与建筑类型 ID，失败时返回空映射回落标量路径。"""
    if not line_ptrs:
        return {}, {}
    try:
        import fastmem as _fm
        l_blks = _fm.read_batch(p, [(line_ptr, BL_BUILDING + 8) for line_ptr in line_ptrs])
        if l_blks is None or len(l_blks) != len(line_ptrs):
            return {}, {}
        line_blk_map, extra_b = _collect_queue_line_blocks(line_ptrs, l_blks, vtb_abs)
        line_bld_type_map = _read_line_building_type_ids(p, _fm, extra_b)
        return line_blk_map, line_bld_type_map
    except Exception:
        return {}, {}


def _classify_queue_line(game, p, line_ptr, lb, vtb_abs):
    """通过虚表指针快速判定建造线类别并读取分配民工数，避免冷启动触发 ObjectIndex。"""
    # 2026-11-22: 先比对虚表指针识别 CBuildingProductionLine，避免 oi.class_of()
    # 触发全堆扫描（约 50s）。
    if lb is not None:
        vp = struct.unpack_from("<Q", lb, 0x00)[0]
        cls = "CBuildingProductionLine" if (vtb_abs and vp == vtb_abs) else game.oi.class_of(line_ptr)
        fac = int(struct.unpack_from("<i", lb, 0x18)[0])
        return cls, fac
    cls = "CBuildingProductionLine" if (vtb_abs and p.u64(line_ptr) == vtb_abs) else game.oi.class_of(line_ptr)
    fac = p.i32(line_ptr + 0x18)
    return cls, fac


def _safe_read_i32(p, addr, default):
    """安全读取 32 位整数，读取失败时返回默认值。"""
    try:
        return int(p.i32(addr))
    except Exception:
        return default


def _safe_read_u64(p, addr, default):
    """安全读取 64 位无符号整数，读取失败时返回默认值。"""
    try:
        return int(p.u64(addr))
    except Exception:
        return default


def _read_building_line_fields(p, line_ptr, lb):
    """解析 CBuildingProductionLine 的进度、花费、日产、建筑指针、座数与省份指针。"""
    bl_count_off = getattr(O, "BL_COUNT", 0x48)
    bl_prov_off = getattr(O, "BL_PROVINCE", 0x70)
    if lb is not None:
        prog = struct.unpack_from("<q", lb, BL_PROGRESS)[0] / O.FIXED
        cost = struct.unpack_from("<q", lb, BL_COST)[0] / O.FIXED
        rate = struct.unpack_from("<q", lb, BL_RATE)[0] / O.FIXED
        b_ptr = struct.unpack_from("<Q", lb, BL_BUILDING)[0]
        raw_cnt = struct.unpack_from("<i", lb, bl_count_off)[0] if len(lb) >= bl_count_off + 4 else 1
        prov_ptr = struct.unpack_from("<Q", lb, bl_prov_off)[0] if len(lb) >= bl_prov_off + 8 else 0
    else:
        prog = p.i64(line_ptr + BL_PROGRESS) / O.FIXED
        cost = p.i64(line_ptr + BL_COST) / O.FIXED
        rate = p.i64(line_ptr + BL_RATE) / O.FIXED
        b_ptr = p.u64(line_ptr + BL_BUILDING)
        raw_cnt = _safe_read_i32(p, line_ptr + bl_count_off, 1)
        prov_ptr = _safe_read_u64(p, line_ptr + bl_prov_off, 0)
    levels = raw_cnt if (1 <= raw_cnt <= 256) else 1
    return prog, cost, rate, b_ptr, levels, prov_ptr


def _resolve_line_building_type(p, b_ptr, line_bld_type_map, bld_by_id):
    """解析建造线目标建筑的类型键名与类型 ID。"""
    # 2026-11-22: 直接按 BG_TYPE_ID 查表即已验证指针有效，不再调用 oi.class_of(b)。
    if not b_ptr:
        return None, None
    bld_name = None
    bld_tid = None
    if b_ptr in line_bld_type_map:
        bld_tid = line_bld_type_map[b_ptr]
        bld_name = bld_by_id.get(bld_tid)
    else:
        try:
            bld_tid = p.i32(b_ptr + BG_TYPE_ID)
            bld_name = bld_by_id.get(bld_tid)
        except Exception:
            bld_name = None
    if bld_name is None and bld_tid is not None:
        bld_name = getattr(O, "BT_EXTRA", {}).get(bld_tid)
    return bld_name, bld_tid


def _resolve_line_state_and_prov(game, p, b_ptr, prov_ptr, bld_to_state):
    """定位建造线所属州 ID，并对省级建筑回退通过 CProvince 反查州 ID。"""
    sid = bld_to_state.get(b_ptr) if b_ptr else None
    prov_id_line = None
    if sid is not None or not (_MIN_PROV_PTR < prov_ptr < _MAX_USER_PTR):
        return sid, prov_id_line
    try:
        if game.oi.class_of(prov_ptr) == "CProvince":
            prov_id_line = int(p.i32(prov_ptr + getattr(O, "PROV_ID", 0xA4)))
            import mapdata as _md_bld
            _, p2st = _md_bld.load_state_provinces()
            if prov_id_line in p2st:
                sid = int(p2st[prov_id_line])
    except Exception:
        return sid, prov_id_line
    return sid, prov_id_line


def _lookup_state_meta(sid, sm_mod, state_blds, slot_bonus, meta_cache):
    """带缓存查询州名与剩余建筑槽数。"""
    if sid is None or sm_mod is None:
        return None, None
    if sid not in meta_cache:
        try:
            meta_cache[sid] = sm_mod.state_meta(sid, state_blds.get(sid), slot_bonus)
        except Exception:
            meta_cache[sid] = {}
    meta = meta_cache[sid]
    return meta.get("name"), meta.get("slots_free")


def _classify_line_status(fac, sid, bld_name, sfree, slot_buildings, prev_funded_total):
    """区分正在建造、排队等待民工、满槽停滞与队列头部无民工停滞四种状态。"""
    # 当国家可用民工已被前面建造线吃满而本州仍有空槽时，0 厂属正常队列等待，不应误判卡死。
    no_slot = bld_name in slot_buildings and sfree is not None and int(sfree) <= 0
    if fac > 0:
        return "building", False, None
    if no_slot:
        return "stalled_no_slot", True, "state %s has no free building slots" % sid
    if prev_funded_total > 0:
        return "queued", False, None
    return "stalled_no_cic", True, "no civilian factories allocated to queue head"


def _build_building_line_row(game, p, line_ptr, lb, row, fac, ctx):
    """组装 CBuildingProductionLine 对应的建造队列条目字典。"""
    prog, cost, rate, b_ptr, levels, prov_ptr = _read_building_line_fields(p, line_ptr, lb)
    bld_name, bld_tid = _resolve_line_building_type(
        p, b_ptr, ctx["line_bld_type_map"], ctx["bld_by_id"]
    )
    sid, prov_id_line = _resolve_line_state_and_prov(
        game, p, b_ptr, prov_ptr, ctx["bld_to_state"]
    )
    sname, sfree = _lookup_state_meta(
        sid, ctx["sm_mod"], ctx["state_blds"], ctx["slot_bonus"], ctx["meta_cache"]
    )
    status, stalled, stall_reason = _classify_line_status(
        fac, sid, bld_name, sfree, ctx["slot_buildings"], ctx["prev_funded_total"]
    )
    row.update({
        "state": sid,
        "state_name": sname,
        "state_slots_free": sfree,
        "building": bld_name,
        "levels": levels,
        "progress": round(prog / cost, 4) if cost > 0 else 0.0,
        "progress_ic": round(prog, 2),
        "cost_ic": round(cost, 2),
        "ic_per_day": round(rate, 2),
        "days_left": round(max(0.0, (cost - prog) / rate), 1) if rate > 0 else None,
        "status": status,
        "stalled": stalled,
    })
    if prov_id_line is not None:
        row["province"] = prov_id_line
    if bld_name is None and bld_tid is not None:
        row["building_type_id"] = int(bld_tid)
    if status == "queued":
        row["waiting_for_cic"] = True
    if stall_reason:
        row["stall_reason"] = stall_reason
    return row


def _build_other_line_row(row, cls):
    """组装非建筑建造线（如 CRailwayProductionLine）的占位条目字典。"""
    row.update({
        "state": None,
        "state_name": None,
        "progress": None,
        "progress_ic": None,
        "cost_ic": None,
        "ic_per_day": None,
        "days_left": None,
        "building": "railway" if cls == "CRailwayProductionLine" else None,
        "status": "unknown",
        "layout_verified": False,
    })
    return row


def _annotate_queued_slot_totals(rows, slot_buildings):
    """统计每州已排队的占槽建筑总座数，补充 state_slots_queued 与 state_slots_free_after_queue。"""
    # 2026-12-06 (#11b): 避免同州合并排队多座后仍仅显示 slots_free 误导重复下单。
    if not slot_buildings:
        return
    queued_slots_by_state = {}
    for row in rows:
        sid_q = row.get("state")
        bn_q = row.get("building")
        if sid_q is not None and bn_q in slot_buildings:
            queued_slots_by_state[sid_q] = queued_slots_by_state.get(sid_q, 0) + int(
                row.get("levels") or 1
            )
    for row in rows:
        sid_q = row.get("state")
        sf_q = row.get("state_slots_free")
        if sid_q is not None and sf_q is not None:
            qtot = int(queued_slots_by_state.get(sid_q, 0))
            row["state_slots_queued"] = qtot
            row["state_slots_free_after_queue"] = max(0, int(sf_q) - qtot)


class EconomyBuildQueueMixin:
    """建造队列只读查询子 Mixin。"""

    @read_scoped("construction_queue", key_fn=lambda self, tag=None: (self._rs_tag_key(tag),))
    def construction_queue(self, tag=None):
        """读取指定国家的建造队列，包含建筑类型、州归属、进度、民工分配与停滞诊断。"""
        p = self.p
        self._load_buildings()
        c_obj = self._c(tag)
        ps = p.u64(c_obj.ptr + CO_PRODUCTION)
        bld_to_state, state_blds = _build_state_building_maps(p, c_obj, self._bld_by_id)
        sm_mod, slot_buildings, slot_bonus = _load_slot_context(c_obj)

        # 注意：PS_CONSTRUCTION 数组中混有 CBuildingProductionLine 与 CRailwayProductionLine，
        # 后者 +0x70 并非建筑指针，必须先按类区分后再解包字段。
        line_ptrs = list(_arr(p, ps, PS_CONSTRUCTION))
        vtb = getattr(O, "VT_BUILDING_LINE", None)
        vtb_abs = (p.base + vtb) if vtb else None
        line_blk_map, line_bld_type_map = _batch_read_queue_lines(p, line_ptrs, vtb_abs)

        ctx = {
            "bld_by_id": self._bld_by_id,
            "bld_to_state": bld_to_state,
            "state_blds": state_blds,
            "line_bld_type_map": line_bld_type_map,
            "sm_mod": sm_mod,
            "slot_buildings": slot_buildings,
            "slot_bonus": slot_bonus,
            "meta_cache": {},
            "prev_funded_total": 0,
        }
        out = []
        for idx, line_ptr in enumerate(line_ptrs):
            lb = line_blk_map.get(line_ptr)
            cls, fac = _classify_queue_line(self, p, line_ptr, lb, vtb_abs)
            row = {"index": idx, "class": cls, "factories": fac}
            if cls == "CBuildingProductionLine":
                _build_building_line_row(self, p, line_ptr, lb, row, fac, ctx)
            else:
                _build_other_line_row(row, cls)
            ctx["prev_funded_total"] += max(0, fac)
            out.append(row)
        _annotate_queued_slot_totals(out, slot_buildings)
        return out
