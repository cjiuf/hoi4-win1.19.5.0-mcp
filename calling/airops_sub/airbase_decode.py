# -*- coding: utf-8 -*-
"""空军机场联队批量读取（fastmem 加速 + 纯 Python 回落）与单联队/单机场解码汇总。"""
from __future__ import annotations

import struct

from . import constants as C
from session_state import make_facade_hook as _mk_facade_hook
air_hook = _mk_facade_hook(("airops_win", "calling.airops_win"))
def _extract_batch_wing_maps(uniq_w, blks, wing_head_map, wing_range_map):
    """从批读返回缓冲中拆分联队头块、航程块并收集目标 `CStrategicRegion*`。"""
    sr_ptrs = []
    for idx, w in enumerate(uniq_w):
        hblk = blks[idx * 2]
        rblk = blks[idx * 2 + 1]
        if hblk is not None and len(hblk) == 0xC8:
            wing_head_map[w] = hblk
            sr_p = struct.unpack_from("<Q", hblk, C.WING_TARGET_REGION_PTR)[0]
            if C._heap_ptr(sr_p):
                sr_ptrs.append(sr_p)
        if rblk is not None and len(rblk) == 8:
            wing_range_map[w] = rblk
    return sr_ptrs


def _batch_read_strat_regions(fm, p, sr_ptrs, sr_id_map):
    """二次批读目标 `CStrategicRegion + 0x58` 空域 ID 写入 `sr_id_map`。"""
    uniq_sr = list(dict.fromkeys(sr_ptrs))
    sr_blks = fm.read_batch(p, [(srp + C.STRAT_REGION_ID, 4) for srp in uniq_sr])
    if sr_blks is None or len(sr_blks) != len(uniq_sr):
        return
    for srp, sb in zip(uniq_sr, sr_blks):
        if sb is not None and len(sb) == 4:
            sr_id_map[srp] = struct.unpack_from("<i", sb, 0)[0]


def _batch_read_wing_blocks(p, all_wing_ptrs):
    """使用 `fastmem.read_batch` 批量读取联队固定头块、航程及目标战略空域 ID。"""
    wing_head_map = {}
    wing_range_map = {}
    sr_id_map = {}
    if not all_wing_ptrs:
        return wing_head_map, wing_range_map, sr_id_map
    try:
        import fastmem as _fm
        uniq_w = list(dict.fromkeys(all_wing_ptrs))
        reqs = []
        for w in uniq_w:
            reqs.append((w, 0xC8))
            reqs.append((w + C.WING_RANGE, 8))
        blks = _fm.read_batch(p, reqs)
        if blks is None or len(blks) != len(reqs):
            return {}, {}, {}
        sr_ptrs = _extract_batch_wing_maps(uniq_w, blks, wing_head_map, wing_range_map)
        if sr_ptrs:
            _batch_read_strat_regions(_fm, p, sr_ptrs, sr_id_map)
    except Exception:
        return {}, {}, {}
    return wing_head_map, wing_range_map, sr_id_map


def _decode_target_region_from_block(p, hblk, sr_id_map):
    """从联队头块解析目标战略空域 ID（优先现役空域，回退转场预设空域）。"""
    sr_ptr = struct.unpack_from("<Q", hblk, C.WING_TARGET_REGION_PTR)[0]
    if C._heap_ptr(sr_ptr):
        rid = sr_id_map.get(sr_ptr)
        if rid is None:
            try:
                rid = int(p.i32(sr_ptr + C.STRAT_REGION_ID))
            except Exception:
                rid = None
        if rid is not None and 0 < rid < 10000:
            return int(rid)
    tr_h = struct.unpack_from("<Q", hblk, C.WING_TRANSFER_TARGET)[0]
    if tr_h:
        tr_rid = int(struct.unpack_from("<i", hblk, C.WING_TRANSFER_REGION)[0])
        if 0 < tr_rid < 10000:
            return tr_rid
    return None


def _decode_wing_from_block(p, w, hblk, rblk, sr_id_map):
    """从批读内存块解码单支联队的 9 项核心运行字段。"""
    handle = struct.unpack_from("<Q", hblk, 0x18)[0]
    planes = int(struct.unpack_from("<I", hblk, C.WING_PLANES)[0])
    mission = int(struct.unpack_from("<I", hblk, C.WING_MISSION)[0])
    mission_on = bool(struct.unpack_from("<I", hblk, C.WING_MISSION_ON)[0])
    busy_flag = int(hblk[C.WING_BUSY_0x79])
    min_c = int(struct.unpack_from("<i", hblk, C.WING_MIN_0x60)[0])
    cur_c = int(struct.unpack_from("<i", hblk, C.WING_CUR_0x64)[0])
    if rblk is not None:
        rng_raw = int(struct.unpack_from("<q", rblk, 0)[0])
        rng = round(rng_raw / 100000.0, 1) if (0 < rng_raw < 10_000_000_000) else None
    else:
        rng = C._read_wing_range_km(p, w)
    tgt_reg = _decode_target_region_from_block(p, hblk, sr_id_map)
    return handle, planes, mission, mission_on, busy_flag, min_c, cur_c, rng, tgt_reg


def _decode_wing_scalar(p, w):
    """纯 Python 逐字段读取回落：解码单支联队的 9 项核心运行字段。"""
    try:
        return (
            p.u64(w + 0x18),
            int(p.u32(w + C.WING_PLANES)),
            int(p.u32(w + C.WING_MISSION)),
            bool(p.u32(w + C.WING_MISSION_ON)),
            int(p.u8(w + C.WING_BUSY_0x79)),
            int(p.i32(w + C.WING_MIN_0x60)),
            int(p.i32(w + C.WING_CUR_0x64)),
            C._read_wing_range_km(p, w),
            C._read_wing_target_region(p, w),
        )
    except Exception:
        return None


def _build_airbase_entry(p, sid, provs, main_prov, pool_wings, head_map, range_map, sr_id_map, by_wing_ptr):
    """将单个机场下的全部联队解码、登记进 `by_wing_ptr` 并汇总机场运输机与伞降能力。"""
    mname_fn = air_hook("mission_name", C.mission_name)
    ab_wings = []
    transport_planes = 0
    avail_paradrop_planes = 0
    max_transport_range = None

    for wtype, can_para, w in pool_wings:
        hblk = head_map.get(w)
        decoded = (
            _decode_wing_from_block(p, w, hblk, range_map.get(w), sr_id_map)
            if hblk is not None
            else _decode_wing_scalar(p, w)
        )
        if decoded is None:
            continue
        handle, planes, mission, mission_on, busy_flag, min_c, cur_c, rng, tgt_reg = decoded
        para_ready = bool(
            can_para and planes > 0 and mission == 0
            and busy_flag == 0 and cur_c >= min_c
        )
        if can_para or str(wtype).startswith("transport"):
            transport_planes += planes
            if para_ready:
                avail_paradrop_planes += planes
                if rng is not None:
                    max_transport_range = max(max_transport_range or 0.0, rng)
            elif rng is not None and max_transport_range is None:
                max_transport_range = rng
        wmeta = {
            "ptr": hex(w),
            "handle": hex(handle),
            "id": handle >> 32,
            "type": wtype,
            "planes": planes,
            "mission": mission,
            "mission_name": mname_fn(mission),
            "mission_on": mission_on,
            "target_region": tgt_reg,
            "range_km": rng,
            "air_base_state": sid,
            "air_base_province": main_prov,
            "air_base_provinces": provs,
            "can_paradrop": can_para,
            "paradrop_ready": para_ready,
        }
        by_wing_ptr[int(w)] = wmeta
        ab_wings.append(wmeta)

    if not ab_wings:
        return None
    return {
        "state_id": sid,
        "province": main_prov,
        "provinces": provs,
        "wing_count": len(ab_wings),
        "total_planes": sum(x["planes"] for x in ab_wings),
        "transport_planes": transport_planes,
        "available_paradrop_planes": avail_paradrop_planes,
        "max_transport_range_km": max_transport_range,
        "wings": ab_wings,
    }
