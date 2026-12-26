"""特别工程（Special Projects）实验设施、科学家池与工程实例只读扫描辅助模块。"""
from __future__ import annotations

import struct
from typing import Any, Dict, List, Optional

import offsets_win as _OW

CO_PROGRAM_STATUS = _OW.CO_PROGRAM_STATUS
CO_SCIENTIST_POOL = _OW.CO_SCIENTIST_POOL
LEADER_CH_NAME = _OW.LEADER_CH_NAME
LEADER_CH_KEY = _OW.LEADER_CH_KEY

VT_PROGRAM_STATUS = _OW.PROJECT_VT_PROGRAM_STATUS
VT_FACILITY = _OW.PROJECT_VT_FACILITY
VT_POOL = _OW.PROJECT_VT_POOL
VT_INSTANCE = _OW.PROJECT_VT_INSTANCE
VT_SCIENTIST = _OW.PROJECT_VT_SCIENTIST

PS_TAG = _OW.PROJECT_PS_TAG
PS_POOL = _OW.PROJECT_PS_POOL
PS_FACILITIES = _OW.PROJECT_PS_FACILITIES
PS_COMPLETED_TOKENS = _OW.PROJECT_PS_COMPLETED_TOKENS

FAC_HANDLE = _OW.PROJECT_FAC_HANDLE
FAC_OWNER_TAG = _OW.PROJECT_FAC_OWNER_TAG
FAC_PROVINCE = _OW.PROJECT_FAC_PROVINCE
FAC_TYPE_KEY = _OW.PROJECT_FAC_TYPE_KEY
FAC_SCIENTIST_HANDLE = _OW.PROJECT_FAC_SCIENTIST_HANDLE

POOL_ITEMS = _OW.PROJECT_POOL_ITEMS
ITEM_STRIDE = _OW.PROJECT_ITEM_STRIDE
ITEM_HANDLE = _OW.PROJECT_ITEM_HANDLE
ITEM_TAG = _OW.PROJECT_ITEM_TAG
ITEM_TOKEN = _OW.PROJECT_ITEM_TOKEN

CHAR_LIST = _OW.PROJECT_CHAR_LIST
CHAR_STRIDE = _OW.PROJECT_CHAR_STRIDE
CHAR_HANDLE = _OW.PROJECT_CHAR_HANDLE
CHAR_SCIENTIST_PTR = _OW.PROJECT_CHAR_SCIENTIST_PTR

FACILITY_BUILDING_KEYS = ("land_facility", "air_facility", "naval_facility", "nuclear_facility")


def heap_ptr(addr: int) -> bool:
    return 0x10000 < int(addr or 0) < 0x7F0000000000


def read_msvc_str(p: Any, addr: int) -> str:
    try:
        n = int(p.u64(addr + 0x10))
        cap = int(p.u64(addr + 0x18))
        if not (0 < n <= cap < 256 and cap >= 15):
            return ""
        raw = p.read(addr, n) if cap <= 15 else p.read(int(p.u64(addr)), n)
        return raw.decode("utf-8", "replace")
    except Exception:
        return ""


def pack_handle(h: Any) -> Optional[int]:
    if h is None:
        return None
    if isinstance(h, (list, tuple)) and len(h) == 2:
        ht, hi = int(h[0]), int(h[1])
        return (((hi & 0xFFFFFFFF) << 32) | (ht & 0xFFFFFFFF)) if (ht > 0 and hi >= 0) else None
    if isinstance(h, str):
        s = h.strip()
        if not s:
            return None
        try:
            val = int(s, 16) if s.lower().startswith("0x") else int(s)
        except ValueError:
            return None
        return val if val > 0 else None
    if isinstance(h, int):
        return h if h > 0 else None
    return None


def unpack_handle(packed: int) -> List[int]:
    v = int(packed or 0)
    return [v & 0xFFFFFFFF, (v >> 32) & 0xFFFFFFFF]


def scan_country_scientists(p: Any, co_ptr: int) -> List[Dict[str, Any]]:
    """0 注入枚举本国 CCharacterManager+0x10 中携带 CScientist* (ch+0xC0) 的科学家。"""
    out: List[Dict[str, Any]] = []
    base = int(getattr(p, "base", 0) or 0)
    want_vt = (base + VT_SCIENTIST) if base > 0 else None
    try:
        cm = int(p.u64(co_ptr + CO_SCIENTIST_POOL) or 0)
        if not heap_ptr(cm):
            return out
        c_data = int(p.u64(cm + CHAR_LIST) or 0)
        c_cap = int(p.i32(cm + CHAR_LIST + 8))
        c_cnt = int(p.i32(cm + CHAR_LIST + 0x0C))
        if not heap_ptr(c_data) or not (0 < c_cnt <= max(c_cap, c_cnt) <= 2048):
            return out
        raw = p.read(c_data, c_cnt * CHAR_STRIDE)
        if len(raw) != c_cnt * CHAR_STRIDE:
            return out
    except Exception:
        return out

    for i in range(c_cnt):
        ch = struct.unpack_from("<Q", raw, i * CHAR_STRIDE)[0]
        if not heap_ptr(ch):
            continue
        try:
            sci_ptr = int(p.u64(ch + CHAR_SCIENTIST_PTR) or 0)
            if not heap_ptr(sci_ptr):
                continue
            if want_vt is not None and int(p.u64(sci_ptr) or 0) != want_vt:
                continue
            h_raw = int(p.u64(ch + CHAR_HANDLE) or 0)
        except Exception:
            continue
        ckey = read_msvc_str(p, ch + LEADER_CH_KEY)
        cname = read_msvc_str(p, ch + LEADER_CH_NAME)
        out.append({
            "character_ptr": hex(int(ch)),
            "scientist_ptr": hex(int(sci_ptr)),
            "handle": unpack_handle(h_raw),
            "packed_handle": h_raw,
            "handle_hex": hex(h_raw),
            "key": ckey or None,
            "name": cname or ckey or None,
            "attached_facility": None,
        })
    return out


def _read_facilities(p: Any, ps: int, sci_by_handle: Dict[int, Dict[str, Any]]) -> List[Dict[str, Any]]:
    facilities: List[Dict[str, Any]] = []
    try:
        f_data = int(p.u64(ps + PS_FACILITIES) or 0)
        f_cap = int(p.i32(ps + PS_FACILITIES + 8))
        f_cnt = int(p.i32(ps + PS_FACILITIES + 0x0C))
        if not (heap_ptr(f_data) and 0 < f_cnt <= max(f_cap, f_cnt) <= 128):
            return facilities
        f_ptrs = struct.unpack("<%dQ" % f_cnt, p.read(f_data, f_cnt * 8))
    except Exception:
        return facilities
    for fp in f_ptrs:
        if not heap_ptr(fp):
            continue
        try:
            fh = int(p.u64(fp + FAC_HANDLE) or 0)
            ftag = int(p.i32(fp + FAC_OWNER_TAG))
            fprov = int(p.i32(fp + FAC_PROVINCE))
            sh = int(p.u64(fp + FAC_SCIENTIST_HANDLE) or 0)
        except Exception:
            continue
        ftype = read_msvc_str(p, fp + FAC_TYPE_KEY)
        sci_rec = sci_by_handle.get(sh) if sh else None
        if sci_rec is not None:
            sci_rec["attached_facility"] = unpack_handle(fh)
        facilities.append({
            "ptr": hex(int(fp)), "handle": unpack_handle(fh), "packed_handle": fh,
            "handle_hex": hex(fh), "type": ftype or None, "province": fprov,
            "owner_tag_id": ftag, "scientist_handle": unpack_handle(sh) if sh else None,
            "scientist_key": sci_rec.get("key") if sci_rec else None,
            "scientist_name": sci_rec.get("name") if sci_rec else None,
        })
    return facilities


def _read_project_pool(g: Any, p: Any, ps: int, tag_id: int, project_limit: int, only_mine: bool):
    projects: List[Dict[str, Any]] = []
    try:
        pool = int(p.u64(ps + PS_POOL) or 0)
        if not heap_ptr(pool):
            return projects, 0
        p_data = int(p.u64(pool + POOL_ITEMS) or 0)
        p_cap = int(p.i32(pool + POOL_ITEMS + 8))
        p_cnt = int(p.i32(pool + POOL_ITEMS + 0x0C))
        if not (heap_ptr(p_data) and 0 < p_cnt <= max(p_cap, p_cnt) <= 512):
            return projects, 0
    except Exception:
        return projects, 0

    lim = min(p_cnt, max(1, int(project_limit or 64)))
    from _projects_rewards import enrich_project_entry
    from game_model.special_projects_meta import load_special_project_defs
    sp_defs = load_special_project_defs(g)
    mapped_sp = len(sp_defs) == p_cnt
    for i in range(p_cnt):
        ip = p_data + i * ITEM_STRIDE
        try:
            ptag = int(p.i32(ip + ITEM_TAG))
            if only_mine and ptag != tag_id:
                continue
            ph = int(p.u64(ip + ITEM_HANDLE) or 0)
            ptok = int(p.i32(ip + ITEM_TOKEN))
        except Exception:
            continue
        sd = sp_defs[i] if mapped_sp else {}
        projects.append(enrich_project_entry(p, ip, {
            "index": i, "ptr": hex(ip), "handle": unpack_handle(ph),
            "packed_handle": ph, "handle_hex": hex(ph), "owner_tag_id": ptag,
            "token_id": ptok, "key": sd.get("key"), "facility_type": sd.get("facility_type"),
        }))
        if len(projects) >= lim:
            break
    return projects, p_cnt


def _read_completed_tokens(p: Any, ps: int) -> List[int]:
    completed: List[int] = []
    try:
        c_data = int(p.u64(ps + PS_COMPLETED_TOKENS) or 0)
        c_cap = int(p.i32(ps + PS_COMPLETED_TOKENS + 8))
        c_cnt = int(p.i32(ps + PS_COMPLETED_TOKENS + 0x0C))
        if not (heap_ptr(c_data) and 0 < c_cnt <= max(c_cap, c_cnt) <= 256):
            return completed
        for i in range(c_cnt):
            tok = int(p.i32(c_data + i * 8))
            if tok > 0:
                completed.append(tok)
    except Exception:
        return completed
    return completed


def special_projects_status(g: Any, tag: Optional[str] = None,
                            project_limit: int = 64,
                            only_mine: bool = True) -> Dict[str, Any]:
    """100% 纯只读 0 注入：读取实验设施、本国科学家与特别工程槽位总览。"""
    p = getattr(g, "p", None)
    co = g._c(tag)
    my_tag = str(co.tag or "").upper()
    tag_id = int(co.tag_id)
    if p is None:
        return {"ok": False, "tag": my_tag, "error": "no process handle"}

    scientists = scan_country_scientists(p, co.ptr)
    sci_by_handle = {int(s["packed_handle"]): s for s in scientists if s.get("packed_handle")}
    try:
        ps = int(p.u64(co.ptr + CO_PROGRAM_STATUS) or 0)
    except Exception as exc:
        return {"ok": False, "tag": my_tag, "error": "cannot read CProgramStatus*: %s" % exc}

    if not heap_ptr(ps):
        return {
            "ok": True, "tag": my_tag, "tag_id": tag_id, "program_status_ptr": None,
            "facilities": [], "facility_count": 0,
            "scientists": scientists, "scientist_count": len(scientists),
            "projects": [], "project_count": 0,
            "completed_project_tokens": [], "buildable_facility_keys": list(FACILITY_BUILDING_KEYS),
        }

    facilities = _read_facilities(p, ps, sci_by_handle)
    projects, total_projects = _read_project_pool(g, p, ps, tag_id, project_limit, only_mine)
    completed_tokens = _read_completed_tokens(p, ps)
    return {
        "ok": True, "tag": my_tag, "tag_id": tag_id, "program_status_ptr": hex(ps),
        "facilities": facilities, "facility_count": len(facilities),
        "scientists": scientists, "scientist_count": len(scientists),
        "projects": projects, "project_count": total_projects,
        "completed_project_tokens": completed_tokens,
        "completed_project_count": len(completed_tokens),
        "buildable_facility_keys": list(FACILITY_BUILDING_KEYS),
    }
