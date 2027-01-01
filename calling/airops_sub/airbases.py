# -*- coding: utf-8 -*-
"""纯只读空军基地链扫描：`airbase_wings`、`all_airbases` 与 `find_airbase`。"""
from __future__ import annotations

import struct

import fastmem as _fm
import offsets_win as _OW

from . import airbase_decode as AD
from . import constants as C
from session_state import make_facade_hook as _mk_facade_hook
air_hook = _mk_facade_hook(("airops_win", "calling.airops_win"))
def _empty_airbase_result(ok, state_provinces=None, tag=None, tag_id=None):
    """构造空机场扫描结果字典（兼容无进程/缺指针早退路径）。"""
    res = {
        "ok": bool(ok),
        "airbases": [],
        "by_wing_ptr": {},
        "state_provinces": state_provinces if state_provinces is not None else {},
    }
    if tag is not None:
        res["tag"] = tag
    if tag_id is not None:
        res["tag_id"] = tag_id
    return res


def _resolve_strat_air_mgr(p):
    """从全局 `CGameState` 解析 `CStrategicAirManager*`（失败返回 0）。"""
    try:
        gs = p.u64(p.base + _OW.G_GAMESTATE)
        if not C._heap_ptr(gs):
            return 0
        sam = p.u64(gs + C.GS_STRAT_AIR_MGR)
        return sam if C._heap_ptr(sam) else 0
    except Exception:
        return 0


def _read_land_airbase_provinces(p, sam):
    """读取引擎陆地空军基地省表 `sam + 0x48`（stride 0x18 per state_id，一次批量读）。"""
    state_provinces = {}
    try:
        lp_data = p.u64(sam + C.SAM_LAND_AIRBASE_PROVS)
        lp_sz = p.i32(sam + C.SAM_LAND_AIRBASE_PROVS + 0x0C)
        if not C._heap_ptr(lp_data) or not (0 < lp_sz <= 4096):
            return state_provinces
        blk = p.read(lp_data, lp_sz * 0x18)
        if not blk or len(blk) < lp_sz * 0x18:
            return {}
    except (OSError, struct.error, KeyError, TypeError, ValueError, RuntimeError):
        return {}
    req_meta, reqs = [], []
    for sid in range(lp_sz):
        base_off = sid * 0x18
        pdata = struct.unpack_from("<Q", blk, base_off)[0]
        psz = struct.unpack_from("<i", blk, base_off + 0x0C)[0]
        if C._heap_ptr(pdata) and 0 < psz <= 64:
            req_meta.append((sid, psz))
            reqs.append((pdata, psz * 4))
    for (sid, psz), pblk in zip(req_meta, _fm.read_batch_or_py(p, reqs)):
        if pblk and len(pblk) == psz * 4:
            provs = [pv for pv in struct.unpack("<%di" % psz, pblk) if pv > 0]
            if provs:
                state_provinces[sid] = provs
    return state_provinces


def _find_country_strat_air(p, sam, tid):
    """在 `sam + 0x30` 数组中定位指定 `tag_id` 对应的 `CStrategicAir*`。"""
    try:
        sa_data = p.u64(sam + C.SAM_STRAT_AIRS)
        sa_sz = p.i32(sam + C.SAM_STRAT_AIRS + 0x0C)
        if not C._heap_ptr(sa_data) or not (0 < sa_sz <= 1024):
            return 0
        if 0 <= tid < sa_sz:
            cand = p.u64(sa_data + 8 * tid)
            if C._heap_ptr(cand) and p.u32(cand + C.SA_OWNER) == tid:
                return cand
        cands = [x for x in _fm.read_u64_array(p, sa_data, sa_sz) if C._heap_ptr(x)]
        for cand, blk in zip(cands, _fm.read_batch_or_py(p, [(x + C.SA_OWNER, 4) for x in cands])):
            if blk and len(blk) >= 4 and struct.unpack("<I", blk[:4])[0] == tid:
                return cand
    except (OSError, struct.error, KeyError, TypeError, ValueError, RuntimeError):
        return 0
    return 0


def _read_airbase_ptrs(p, sa):
    """从 `CStrategicAir*` 沿 `CAirBaseManager + 0x90` 读出全部州机场指针元组。"""
    abm = p.u64(sa + C.SA_AIRBASE_MGR)
    if not C._heap_ptr(abm):
        return ()
    ab_data = p.u64(abm + C.ABM_AIRBASES)
    ab_sz = p.i32(abm + C.ABM_AIRBASES + 0x0C)
    if not C._heap_ptr(ab_data) or not (0 < ab_sz <= 4096):
        return ()
    return struct.unpack("<%dQ" % ab_sz, p.read(ab_data, ab_sz * 8))


def _batch_airbase_country_pools(p, valid_abs, tid):
    """三步批量过滤全图州机场中本国存在停驻池的 `CAirBase*` -> `pools` 列表。"""
    c_blks = _fm.read_batch_or_py(p, [(ab + C.AB_COUNTRIES, 16) for _sid, ab in valid_abs])
    abc_meta, abc_reqs = [], []
    for (sid, _ab), blk in zip(valid_abs, c_blks):
        if not blk or len(blk) < 16:
            continue
        c_data, c_sz = struct.unpack_from("<Q4xi", blk, 0)
        if C._heap_ptr(c_data) and 0 <= tid < c_sz <= 1024:
            abc_meta.append(sid)
            abc_reqs.append((c_data + 8 * tid, 8))
    if not abc_reqs:
        return {}
    abc_ptrs = []
    for sid, blk in zip(abc_meta, _fm.read_batch_or_py(p, abc_reqs)):
        if blk and len(blk) >= 8:
            abc = struct.unpack("<Q", blk[:8])[0]
            if C._heap_ptr(abc):
                abc_ptrs.append((sid, abc))
    if not abc_ptrs:
        return {}
    pool_hdrs = _fm.read_batch_or_py(p, [(abc + C.ABC_POOLS, 16) for _sid, abc in abc_ptrs])
    pool_meta, pool_reqs = [], []
    for (sid, _abc), blk in zip(abc_ptrs, pool_hdrs):
        if not blk or len(blk) < 16:
            continue
        p_data, p_sz = struct.unpack_from("<Q4xi", blk, 0)
        if C._heap_ptr(p_data) and 0 < p_sz <= 128:
            pool_meta.append((sid, p_sz))
            pool_reqs.append((p_data, p_sz * 8))
    pools_by_sid = {}
    for (sid, p_sz), blk in zip(pool_meta, _fm.read_batch_or_py(p, pool_reqs)):
        if blk and len(blk) == p_sz * 8:
            pools_by_sid[sid] = struct.unpack("<%dQ" % p_sz, blk)
    return pools_by_sid


def _collect_airbase_pool_wings(p, ab_ptrs, tid, state_provinces):
    """遍历各州 `CAirBase*` 收集机场分组与去重前的全部联队指针（三步批量过滤跳过空机场）。"""
    valid_abs = [(sid, ab) for sid, ab in enumerate(ab_ptrs) if C._heap_ptr(ab)]
    if not valid_abs:
        return [], []
    pools_by_sid = _batch_airbase_country_pools(p, valid_abs, tid)
    wt_fn = air_hook("wing_type", C.wing_type)
    collected_abs, all_wing_ptrs = [], []
    for sid, pools in pools_by_sid.items():
        pool_wings = []
        for pool in pools:
            if not C._heap_ptr(pool):
                continue
            try:
                wtype = wt_fn(p, pool)
                dptr = p.u64(pool + C.AWP_DEF)
                mflags = p.u64(dptr + C.AWDEF_MISSION_FLAGS) if C._heap_ptr(dptr) else 0
                can_para = bool(mflags & C.AWDEF_PARADROP_BIT)
                w_data = p.u64(pool + C.AWP_WINGS)
                w_sz = p.i32(pool + C.AWP_WINGS + 0x0C)
                if not C._heap_ptr(w_data) or not (0 < w_sz <= 256):
                    continue
                w_ptrs = struct.unpack("<%dQ" % w_sz, p.read(w_data, w_sz * 8))
            except (OSError, struct.error, KeyError, TypeError, ValueError, RuntimeError):
                continue
            for w in w_ptrs:
                if C._heap_ptr(w):
                    pool_wings.append((wtype, can_para, w))
        if not pool_wings:
            continue
        provs = list(state_provinces.get(sid) or ())
        collected_abs.append((sid, provs, provs[0] if provs else None, pool_wings))
        for _wt, _cp, w in pool_wings:
            all_wing_ptrs.append(w)
    return collected_abs, all_wing_ptrs


def airbase_wings(g, tag=None):
    """纯只读 0 注入：沿引擎 `CStrategicAirManager` 链映射本国所有机场停驻联队与精确省 ID。

    伞降就绪判据（精确复现 0xCA9F40 / 0xFE2B90）：
      `def+0x5A8 & 0x100000` (支持伞降) && `wing+0xA0 == 0` (空闲未挂任务)
      && `wing+0x79 == 0` && `[wing+0x64] >= [wing+0x60]` && `planes > 0`。
    """
    p = getattr(g, "p", None)
    if p is None:
        return _empty_airbase_result(False)
    c = g._c(tag)
    tid = int(c.tag_id)
    sam = _resolve_strat_air_mgr(p)
    if not sam:
        return _empty_airbase_result(False, tag=c.tag, tag_id=tid)

    state_provinces = _read_land_airbase_provinces(p, sam)
    sa = _find_country_strat_air(p, sam, tid)
    if not C._heap_ptr(sa):
        return _empty_airbase_result(bool(state_provinces), state_provinces, c.tag, tid)

    try:
        ab_ptrs = _read_airbase_ptrs(p, sa)
    except Exception:
        return _empty_airbase_result(bool(state_provinces), state_provinces, c.tag, tid)
    if not ab_ptrs:
        return _empty_airbase_result(True, state_provinces, c.tag, tid)

    collected_abs, all_wing_ptrs = _collect_airbase_pool_wings(p, ab_ptrs, tid, state_provinces)
    head_map, range_map, sr_id_map = AD._batch_read_wing_blocks(p, all_wing_ptrs)

    airbases = []
    by_wing_ptr = {}
    for sid, provs, main_prov, pool_wings in collected_abs:
        entry = AD._build_airbase_entry(
            p, sid, provs, main_prov, pool_wings, head_map, range_map, sr_id_map, by_wing_ptr,
        )
        if entry is not None:
            airbases.append(entry)

    airbases.sort(key=lambda r: (-r["available_paradrop_planes"], -r["transport_planes"], r["state_id"]))
    return {
        "ok": True,
        "tag": c.tag,
        "tag_id": tid,
        "airbases": airbases,
        "by_wing_ptr": by_wing_ptr,
        "state_provinces": state_provinces,
    }


def _resolve_tag_index(g, tag_id):
    """尝试通过 `g._tag2idx` 将 `CCountryTag id` 映射为数组下标，失败时回退原值。"""
    tidx = int(tag_id)
    try:
        g._load_tags()
        t2i = getattr(g, "_tag2idx", None)
        if isinstance(t2i, dict):
            return int(t2i.get(tag_id, tag_id))
        if isinstance(t2i, (list, tuple)) and 0 <= tag_id < len(t2i):
            return int(t2i[tag_id])
    except (OSError, AttributeError, TypeError, ValueError):
        return tidx
    return tidx


def _resolve_airbase_array(g, p, c):
    """沿 `gamestate -> sam -> sa -> abm` 解析本国 `CAirBase*` 数组 `(ab_data, ab_sz)`。"""
    try:
        gs = g.gamestate
        if not C._heap_ptr(gs):
            return 0, 0
        sam = p.u64(gs + C.GS_STRAT_AIR_MGR)
        if not C._heap_ptr(sam):
            return 0, 0
        tidx = _resolve_tag_index(g, c.tag_id)
        sa_data = p.u64(sam + C.SAM_STRAT_AIRS)
        sa_sz = p.i32(sam + C.SAM_STRAT_AIRS + 0x0C)
        if not C._heap_ptr(sa_data) or not (0 <= tidx < sa_sz):
            return 0, 0
        sa = p.u64(sa_data + 8 * tidx)
        if not C._heap_ptr(sa):
            return 0, 0
        abm = p.u64(sa + C.SA_AIRBASE_MGR)
        if not C._heap_ptr(abm):
            return 0, 0
        ab_data = p.u64(abm + C.ABM_AIRBASES)
        ab_sz = p.i32(abm + C.ABM_AIRBASES + 0x0C)
        if not C._heap_ptr(ab_data) or not (0 < ab_sz <= 4096):
            return 0, 0
        return ab_data, ab_sz
    except Exception:
        return 0, 0


def _enrich_airbase_state_detail(g, sid, tag, rec):
    """为本国控制机场补充州名、机场等级、容量与空闲容量。"""
    try:
        det = g.state_detail(sid, tag) or {}
        if det.get("name"):
            rec["state_name"] = det["name"]
        lv = int((det.get("buildings") or {}).get("air_base") or 0)
        if lv > 0:
            rec["level"] = lv
            rec["capacity"] = lv * 200
            rec["free_capacity"] = max(0, lv * 200 - rec["current_planes"])
    except (OSError, KeyError, AttributeError, TypeError, ValueError):
        return None


def _decode_airbase_record(g, p, sid, abp, state_provs, wings_cnt, planes_cnt, tag, only_controlled, raw_handle=None):
    """解码单个 `CAirBase*` 的句柄、驻机统计及可选州详情。"""
    try:
        blob = raw_handle if (raw_handle and len(raw_handle) >= 8) else p.read(abp + 0x08, 8)
        ht, hi = struct.unpack("<ii", blob[:8])
    except (OSError, struct.error, TypeError, ValueError):
        return None
    if ht <= 0 or hi < 0:
        return None
    packed = (hi << 32) | (ht & 0xFFFFFFFF)
    provs = list(state_provs.get(sid) or ())
    rec = {
        "state_id": sid,
        "province": provs[0] if provs else None,
        "provinces": provs,
        "airbase_ptr": hex(abp),
        "handle": [ht, hi],
        "packed_handle": packed,
        "handle_hex": hex(packed),
        "wing_count": wings_cnt.get(sid, 0),
        "current_planes": planes_cnt.get(sid, 0),
    }
    if only_controlled:
        _enrich_airbase_state_detail(g, sid, tag, rec)
    return rec


def all_airbases(g, tag=None, only_controlled=True):
    """纯只读枚举空军基地（CAirBaseManager+0x90[state_id] -> CAirBase*），含句柄、省 ID、等级容量与驻机数。"""
    p = getattr(g, "p", None)
    if p is None or not hasattr(p, "u64"):
        return []
    try:
        c = g._c(tag)
    except Exception:
        return []
    ab_data, ab_sz = _resolve_airbase_array(g, p, c)
    if not ab_data:
        return []

    ab_wings = air_hook("airbase_wings", airbase_wings)(g, c.tag) or {}
    state_provs = ab_wings.get("state_provinces") or {}
    ab_rows = ab_wings.get("airbases") or ()
    planes_by_state = {
        int(x["state_id"]): int(x.get("total_planes") or 0)
        for x in ab_rows if x.get("state_id") is not None
    }
    wings_cnt_by_state = {
        int(x["state_id"]): int(x.get("wing_count") or 0)
        for x in ab_rows if x.get("state_id") is not None
    }

    allowed_states = None
    if only_controlled:
        try:
            allowed_states = {int(s["id"]) for s in (g.states(c.tag) or []) if s.get("id")}
            allowed_states.update(planes_by_state.keys())
        except Exception:
            allowed_states = None

    raw_ptrs = p.read(ab_data, 8 * ab_sz)
    cand_abs = []
    for sid in range(ab_sz):
        if allowed_states is not None and sid not in allowed_states:
            continue
        abp = struct.unpack_from("<Q", raw_ptrs, 8 * sid)[0]
        if C._heap_ptr(abp):
            cand_abs.append((sid, abp))
    h_blks = _fm.read_batch_or_py(p, [(abp + 0x08, 8) for _sid, abp in cand_abs])
    out = []
    for (sid, abp), hblk in zip(cand_abs, h_blks):
        rec = _decode_airbase_record(
            g, p, sid, abp, state_provs, wings_cnt_by_state, planes_by_state, c.tag, only_controlled, hblk,
        )
        if rec is not None:
            out.append(rec)
    out.sort(key=lambda r: (-int(r.get("level") or 0), -int(r.get("current_planes") or 0), r["state_id"]))
    return out


def find_airbase(g, state_id=None, province_id=None, tag=None):
    """按 state_id 或 province_id 精确查找目标 `CAirBase` 记录（含 type-65 句柄与容量）。"""
    want_state = int(state_id) if state_id is not None else None
    want_prov = int(province_id) if province_id is not None else None
    if want_state is None and want_prov is None:
        return None
    all_ab_fn = air_hook("all_airbases", all_airbases)
    # 先查本国控制机场（附带 level/capacity/name），若未命中再查全球机场（支持盟友机场）
    for only_ctrl in (True, False):
        for ab in all_ab_fn(g, tag=tag, only_controlled=only_ctrl):
            if want_state is not None and ab.get("state_id") == want_state:
                return ab
            if want_prov is not None:
                if ab.get("province") == want_prov or want_prov in (ab.get("provinces") or ()):
                    return ab
    # 若传了 province_id 但该省不是机场主省，按 mapdata 省->州映射反查所在州的机场
    if want_prov is not None and want_state is None:
        try:
            import mapdata as _md_ab
            _, p2s = _md_ab._load_state_provinces_raw()
            sid = (p2s or {}).get(want_prov)
            if sid:
                return air_hook("find_airbase", find_airbase)(g, state_id=int(sid), province_id=None, tag=tag)
        except (OSError, ImportError, KeyError, AttributeError, TypeError, ValueError):
            return None
    return None
