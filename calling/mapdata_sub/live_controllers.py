# -*- coding: utf-8 -*-
"""实时逐省控制权读取（CControllerArea 逐省真源 + GS_STATES 回落）、边境计算与实时控制图入口。"""
from __future__ import annotations

import struct

from session_state import make_facade_hook as _mk_facade_hook
md_hook = _mk_facade_hook(("mapdata", "calling.mapdata"))
from .live_owners import PROV_ID, PROV_MAX_ID, province_owner_map
from .static_files import build_adjacency, load_definitions


def _load_tag_lookup(g):
    """安全加载国家标签表，返回 `(tags, tag2idx)`；失败时返回空表。"""
    try:
        g._load_tags()
        return g._tags, g._tag2idx
    except Exception:
        return [], {}


def _collect_ctrl_countries(g, tags, t2i):
    """收集具备有效 CCountry* 指针的 `(tag, cptr)` 列表。"""
    ptrs = g.country_ptrs() if hasattr(g, "country_ptrs") else []
    valid = []
    for tid_i, t in enumerate(tags):
        if not t or t == "---":
            continue
        try:
            ci = t2i[tid_i]
            if 0 <= ci < len(ptrs):
                cptr = int(ptrs[ci])
                if cptr > 0x10000:
                    valid.append((t, cptr))
        except Exception:
            continue
    return valid


def _unpack_pdx_array_headers(items, hdr_batch, pdx_data, pdx_size, min_hdr, max_count):
    """解包批读的 CPdxArray 头，提取有效的 `(data_ptr, byte_len)` 请求与 `(tag, count)` 元数据。"""
    reqs, meta = [], []
    for (tag, _ptr), raw in zip(items, hdr_batch):
        if not raw or len(raw) < min_hdr:
            continue
        d = struct.unpack_from("<Q", raw, pdx_data)[0]
        n = struct.unpack_from("<i", raw, pdx_size)[0]
        if d > 0x10000 and 0 < n <= max_count:
            reqs.append((d, 8 * n))
            meta.append((tag, n))
    return reqs, meta


def _unpack_tagged_ptrs(meta, arr_batch):
    """从批读的 uint64 指针数组解包所有有效 `(tag, ptr)` 对。"""
    out = []
    for (tag, n), raw in zip(meta, arr_batch):
        if not raw or len(raw) < 8 * n:
            continue
        for ptr in struct.unpack("<%dQ" % n, raw):
            if ptr > 0x10000:
                out.append((tag, ptr))
    return out


def _read_controller_areas_batched(p, valid_countries, hdr_batch, cfg):
    """通过 3 轮 fastmem 批读从 CControllerArea 提取全图逐省控制权映射。"""
    import fastmem as _fm

    pdx_data = cfg["pdx_data"]
    pdx_size = cfg["pdx_size"]
    min_hdr = cfg["min_hdr"]
    ca_provs = cfg["ca_provs"]
    prov_id_off = cfg["prov_id_off"]

    # Round 1: 读取各国 CControllerArea* 数组
    area_reqs, area_meta = _unpack_pdx_array_headers(
        valid_countries, hdr_batch, pdx_data, pdx_size, min_hdr, 2048
    )
    if not area_reqs:
        return {}
    area_ptrs = _unpack_tagged_ptrs(area_meta, _fm.read_batch(p, area_reqs) or ())
    if not area_ptrs:
        return {}

    # Round 2: 读取每个控制块的 CA_PROVINCES 头与 CProvince* 数组
    ah_batch = _fm.read_batch(p, [(ap + ca_provs, min_hdr) for _, ap in area_ptrs]) or ()
    prov_reqs_arr, prov_meta = _unpack_pdx_array_headers(
        area_ptrs, ah_batch, pdx_data, pdx_size, min_hdr, 20000
    )
    if not prov_reqs_arr:
        return {}
    prov_ptrs = _unpack_tagged_ptrs(prov_meta, _fm.read_batch(p, prov_reqs_arr) or ())
    if not prov_ptrs:
        return {}

    # Round 3: 批量读取所有 CProvince+PROV_ID
    pid_batch = _fm.read_batch(p, [(pr + prov_id_off, 4) for _, pr in prov_ptrs])
    out = {}
    if pid_batch is not None and len(pid_batch) == len(prov_ptrs):
        for (tag, _pr), raw in zip(prov_ptrs, pid_batch):
            if raw and len(raw) >= 4:
                pid_v = struct.unpack("<i", raw)[0]
                if 0 < pid_v < PROV_MAX_ID:
                    out[pid_v] = tag
    return out


def _read_controller_areas_scalar(p, valid_countries, cfg):
    """纯 Python 回落：当 fastmem 关闭或 mock 进程不支持批读时逐块读取逐省控制权。"""
    from domains._shared import _arr as _arr_ctrl

    co_ctrl_areas = cfg["co_ctrl_areas"]
    ca_provs = cfg["ca_provs"]
    prov_id_off = cfg["prov_id_off"]
    out = {}
    for tag, cp in valid_countries:
        try:
            for ap in _arr_ctrl(p, cp, co_ctrl_areas):
                if not ap or ap < 0x10000:
                    continue
                for pr in _arr_ctrl(p, ap, ca_provs):
                    if not pr or pr < 0x10000:
                        continue
                    pid_v = p.i32(pr + prov_id_off)
                    if 0 < pid_v < PROV_MAX_ID:
                        out[pid_v] = tag
        except Exception:
            continue
    return out


def _read_controller_areas(g, p, tags, t2i, cfg):
    """优先读取 CCountry+CO_CONTROLLER_AREAS -> CControllerArea+CA_PROVINCES -> PROV_ID。"""
    import fastmem as _fm

    try:
        valid_countries = _collect_ctrl_countries(g, tags, t2i)
        if not valid_countries:
            return {}
        hdr_reqs = [(cp + cfg["co_ctrl_areas"], cfg["min_hdr"]) for _, cp in valid_countries]
        hdr_batch = _fm.read_batch(p, hdr_reqs)
        if hdr_batch is not None and len(hdr_batch) == len(valid_countries):
            return _read_controller_areas_batched(p, valid_countries, hdr_batch, cfg)
        return _read_controller_areas_scalar(p, valid_countries, cfg)
    except Exception:
        return {}


def _read_state_controllers_scalar(p, arr, count, tag_of, cfg):
    """州级回落纯 Python 逐州读取循环。"""
    st_owner = cfg["st_owner"]
    st_ctrl = cfg["st_ctrl"]
    st_provs = cfg["st_provs"]
    pdx_size = cfg["pdx_size"]
    prov_id_off = cfg["prov_id_off"]
    out = {}
    for i in range(count):
        try:
            st = p.u64(arr + 8 * i)
            if not st:
                continue
            ctl = p.i32(st + st_ctrl) or p.i32(st + st_owner)
            t = tag_of(ctl)
            if not t:
                continue
            pa = p.u64(st + st_provs)
            pn = p.i32(st + st_provs + pdx_size)
            if not pa or not (0 < pn <= 400):
                continue
            for k in range(pn):
                pr = p.u64(pa + 8 * k)
                if pr:
                    out[p.i32(pr + prov_id_off)] = t
        except Exception:
            continue
    return out


def _read_state_controllers_fallback(g, p, tag_of, cfg):
    """逐省实控表为空时的无缝回落：经 GS_STATES 批量或逐州读取州级控制映射。"""
    import fastmem as _fm

    try:
        gs = g.gamestate
        arr = p.u64(gs + cfg["gs_states"])
        n = p.i32(gs + cfg["gs_states"] + cfg["pdx_size"])
    except Exception:
        return {}
    if not arr or n <= 0:
        return {}
    count = max(0, min(n, 4000))
    try:
        rows = _fm.read_state_provinces_batch(
            p,
            arr,
            count,
            off_owner=cfg["st_owner"],
            off_controller=cfg["st_ctrl"],
            off_prov_arr=cfg["st_provs"],
            off_prov_count=cfg["st_provs"] + cfg["pdx_size"],
            off_prov_id=cfg["prov_id_off"],
            max_states=4000,
            max_provs_per_state=400,
        )
    except Exception as _e:
        try:
            import diag as _diag

            _diag.warn("mapdata.win_controller_map.batch_fallback", _e)
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('mapdata_sub.live_controllers._read_state_controllers_fallback', _diag_e)
        rows = None
    if rows is None:
        return _read_state_controllers_scalar(p, arr, count, tag_of, cfg)
    out = {}
    for _st, _sid, owner_idx, ctrl_idx, pids in rows:
        t = tag_of(ctrl_idx or owner_idx)
        if not t:
            continue
        for pid in pids:
            out[pid] = t
    return out


def _apply_divisions_overlay(out, divisions):
    """叠加可选 divisions 单方驻军覆盖：某省仅有单一 tag 驻军时强制覆盖控制者。"""
    seen = {}
    for r in divisions:
        pv, tag = r.get("prov"), r.get("tag")
        if pv is not None and tag:
            seen.setdefault(pv, set()).add(tag)
    for pv, ts in seen.items():
        if len(ts) == 1:
            out[pv] = next(iter(ts))


def _win_controller_map(g, divisions=None):
    """1.19.5 实时逐省控制图（0 注入，优先 CControllerArea 逐省真源，空时回落 GS_STATES）。

    优先 3 轮 `fastmem.read_batch` 批量读取 `CCountry+CO_CONTROLLER_AREAS ->
    CControllerArea+CA_PROVINCES -> CProvince+PROV_ID`（精确到单省，含争议州与孤立飞地）；
    在离线桩未填充 `CO_CONTROLLER_AREAS` 时自动回落 `GS_STATES` 州级控制映射，最后叠加可选
    `divisions` 单方驻军覆盖。
    """
    import offsets_win as _ow

    p = g.p
    tags, t2i = _load_tag_lookup(g)

    def tag_of(idx):
        try:
            return tags[t2i[idx]]
        except Exception:
            return None

    pdx_data = getattr(_ow, "PDXARRAY_DATA", 0)
    pdx_size = getattr(_ow, "PDXARRAY_SIZE", 0x0C)
    cfg = {
        "pdx_data": pdx_data,
        "pdx_size": pdx_size,
        "min_hdr": max(pdx_data + 8, pdx_size + 4),
        "prov_id_off": getattr(_ow, "PROV_ID", PROV_ID),
        "co_ctrl_areas": getattr(_ow, "CO_CONTROLLER_AREAS", 0x548),
        "ca_provs": getattr(_ow, "CA_PROVINCES", 0x30),
        "gs_states": getattr(_ow, "GS_STATES", 0x2C8),
        "st_owner": getattr(_ow, "CS_OWNER", 0xC8),
        "st_ctrl": getattr(_ow, "CS_CONTROLLER", 0xCC),
        "st_provs": getattr(_ow, "ST_PROVINCES", 0x18),
    }

    out = _read_controller_areas(g, p, tags, t2i, cfg)
    if not out:
        out = _read_state_controllers_fallback(g, p, tag_of, cfg)
    if divisions:
        _apply_divisions_overlay(out, divisions)
    return out


def province_controller_map(g, divisions=None):
    """实时逐省控制者映射 `{province_id: controller_tag}`（含战时与内战占领省）。"""
    return md_hook("_win_controller_map", _win_controller_map)(g, divisions)


def border_provinces(g, own_tag, enemy_tag, owner_by_id=None, adj=None):
    """计算 own_tag 与 enemy_tag 直接陆地接壤的己方省 ID 升序列表。"""
    if owner_by_id is None:
        owner_by_id = md_hook("province_controller_map", province_controller_map)(g)
    if adj is None:
        adj = md_hook("build_adjacency", build_adjacency)()
    _, ptype = md_hook("load_definitions", load_definitions)()
    out = []
    for pid, t in owner_by_id.items():
        if t != own_tag or ptype.get(pid) != "land":
            continue
        for n in adj.get(pid, ()):
            if owner_by_id.get(n) == enemy_tag and ptype.get(n) == "land":
                out.append(pid)
                break
    return sorted(out)


def live_province_map(g):
    """返回实时逐省控制图（优先 `province_controller_map`，为空或异常时回落 `province_owner_map`）。

    统一供寻路、作战计划、牵制目标与止损撤退复用，避免战时争议州或后方孤立口袋
    被州级 `province_owner_map` 整包错判为己方/敌方控制。
    """
    try:
        ctrl = md_hook("province_controller_map", province_controller_map)(g)
        if ctrl:
            return ctrl
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('mapdata_sub.live_controllers.live_province_map', _diag_e)
    try:
        owners, _ = md_hook("province_owner_map", province_owner_map)(g)
        return owners or {}
    except Exception:
        return {}
