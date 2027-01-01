# -*- coding: utf-8 -*-
"""低层纯只读内存解码、活内存装备数据库目录、国家经验值与底盘槽位表读取（0 注入）。"""
from __future__ import annotations

import struct
from typing import Any, Dict, List, Optional, Sequence, Tuple

import offsets as O
from domains._shared import _arr

from . import constants as C
from session_state import make_facade_hook as _mk_facade_hook
vw_hook = _mk_facade_hook(("variant_win", "calling.variant_win"))
# ---------------------------------------------------------------------------
# 低层内存辅助（全部纯只读，自动兼容 fastmem 与 HOI4_NO_FASTMEM=1）
# ---------------------------------------------------------------------------

def _batch_read_blocks(p: Any, addrs: Sequence[int], size: int) -> Dict[int, bytes]:
    """批量读取定长内存块；自动优先 fastmem，禁用时透明回落逐块 p.try_read。"""
    if not addrs or size <= 0:
        return {}
    fm = vw_hook("_fastmem_module", C._fastmem_module)()
    if fm is not None:
        try:
            reqs = [(int(a), int(size)) for a in addrs if a]
            got = fm.read_batch(p, reqs)
            if isinstance(got, list) and len(got) == len(reqs):
                return {
                    reqs[i][0]: got[i]
                    for i in range(len(reqs))
                    if got[i] and len(got[i]) >= size
                }
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('variant_sub.catalog._batch_read_blocks', _diag_e)
    out: Dict[int, bytes] = {}
    for a in addrs:
        if not a:
            continue
        raw = p.try_read(int(a), int(size))
        if raw and len(raw) >= size:
            out[int(a)] = raw
    return out


def _read_std_string_from_block(p: Any, buf: bytes, off: int) -> str:
    """从已预读缓冲区解码 MSVC std::string（短串 0 syscall，长串仅 1 次远程读）。"""
    if off + O.STDSTRING_SZ > len(buf):
        return ""
    sz, cap = struct.unpack_from("<QQ", buf, off + 16)
    if sz == 0:
        return ""
    if sz > 256 or cap < 15 or cap > 4096:
        return ""
    if cap < 16:
        raw = buf[off:off + sz]
    else:
        ptr = struct.unpack_from("<Q", buf, off)[0]
        if not ptr:
            return ""
        raw = p.try_read(ptr, int(sz)) or b""
    return raw.decode("utf-8", "replace")


def _read_std_string(p: Any, addr: int) -> str:
    """直接读取远程地址处的 MSVC std::string。"""
    raw = p.try_read(int(addr), O.STDSTRING_SZ)
    if not raw or len(raw) < O.STDSTRING_SZ:
        return ""
    return _read_std_string_from_block(p, raw, 0)


def _read_pdx_i32_array(p: Any, base_ptr: int, off: int) -> List[int]:
    """读取 CPdxArray<int32> 为 Python 整数列表。"""
    data = p.u64(base_ptr + off + O.PDXARRAY_DATA)
    sz = p.i32(base_ptr + off + O.PDXARRAY_SIZE)
    if not data or sz <= 0 or sz > 4096:
        return []
    raw = p.try_read(data, sz * 4) or b""
    n = min(sz, len(raw) // 4)
    return list(struct.unpack_from(f"<{n}i", raw, 0))


def _pack_handle(h_type: int, h_id: int) -> int:
    """将 (type, id) 句柄打包为 64 位无符号整数。"""
    return ((int(h_id) & 0xFFFFFFFF) << 32) | (int(h_type) & 0xFFFFFFFF)


def _unpack_handle(packed: int) -> Tuple[int, int]:
    """将 64 位打包句柄拆解为 (type, id) 二元组。"""
    return (int(packed) & 0xFFFFFFFF, (int(packed) >> 32) & 0xFFFFFFFF)


# ---------------------------------------------------------------------------
# 活内存装备数据库目录读取（load_live_equipment_catalog 拆解）
# ---------------------------------------------------------------------------

def _resolve_equipment_db_ptr(p: Any) -> int:
    """读取全局单例 CEquipmentDatabase 指针并校验虚表。"""
    try:
        cand = p.u64(p.base + C.G_EQUIPMENT_DB)
        if cand and p.u64(cand) == p.base + C.DESIGN_VT_EQ_DB:
            return int(cand)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('variant_sub.catalog._resolve_equipment_db_ptr', _diag_e)
    return 0


def _collect_catalog_ptrs(g: Any, db_ptr: int) -> Tuple[List[int], List[int], List[int]]:
    """收集活内存模块、升级与装备类型对象指针列表；db_ptr 失效时走虚表扫描回落。"""
    p = g.p
    if db_ptr:
        return (
            _arr(p, db_ptr, C.DESIGN_DB_MODULES),
            _arr(p, db_ptr, C.DESIGN_DB_UPGRADES),
            _arr(p, db_ptr, C.DESIGN_DB_EQ_TYPES),
        )
    mod_ptrs: List[int] = []
    upg_ptrs: List[int] = []
    fm = vw_hook("_fastmem_module", C._fastmem_module)()
    if fm is not None:
        try:
            mod_ptrs = list(fm.scan_vptrs_flat(p, p.base + C.DESIGN_VT_MODULE) or ())
            upg_ptrs = list(fm.scan_vptrs_flat(p, p.base + C.DESIGN_VT_UPGRADE) or ())
        except Exception:
            mod_ptrs, upg_ptrs = [], []
    if not mod_ptrs and hasattr(g, "win_scan_class"):
        try:
            mod_ptrs = list(g.win_scan_class("CEquipmentModule") or ())
        except Exception:
            mod_ptrs = []
    return mod_ptrs, upg_ptrs, []


def _parse_live_modules(p: Any, mod_ptrs: Sequence[int]) -> Tuple[Dict[str, Dict[str, Any]], Dict[int, str]]:
    """批量解码活内存 CEquipmentModule 对象集合。"""
    modules_by_key: Dict[str, Dict[str, Any]] = {}
    modules_by_ptr: Dict[int, str] = {}
    mod_vt_abs = p.base + C.DESIGN_VT_MODULE
    mod_blocks = _batch_read_blocks(p, mod_ptrs, C.DESIGN_MOD_CAT_ID + 4)
    for mp in mod_ptrs:
        buf = mod_blocks.get(mp)
        if not buf or struct.unpack_from("<Q", buf, 0)[0] != mod_vt_abs:
            continue
        if not buf[C.DESIGN_MOD_VALID]:
            continue
        mid = struct.unpack_from("<i", buf, C.DESIGN_MOD_ID)[0]
        mcat = struct.unpack_from("<i", buf, C.DESIGN_MOD_CAT_ID)[0]
        mkey = _read_std_string_from_block(p, buf, C.DESIGN_MOD_KEY)
        if mkey:
            modules_by_key[mkey] = {"ptr": int(mp), "id": int(mid), "cat_id": int(mcat), "key": mkey}
            modules_by_ptr[int(mp)] = mkey
    return modules_by_key, modules_by_ptr


def _parse_live_upgrades(p: Any, upg_ptrs: Sequence[int]) -> Tuple[Dict[str, Dict[str, Any]], Dict[int, str]]:
    """批量解码活内存 CEquipmentUpgrade 对象集合。"""
    upgrades_by_key: Dict[str, Dict[str, Any]] = {}
    upgrades_by_ptr: Dict[int, str] = {}
    upg_vt_abs = p.base + C.DESIGN_VT_UPGRADE
    upg_blocks = _batch_read_blocks(p, upg_ptrs, C.DESIGN_UPG_KEY + O.STDSTRING_SZ)
    for up in upg_ptrs:
        buf = upg_blocks.get(up)
        if not buf or struct.unpack_from("<Q", buf, 0)[0] != upg_vt_abs:
            continue
        uid = struct.unpack_from("<i", buf, C.DESIGN_UPG_ID)[0]
        ukey = _read_std_string_from_block(p, buf, C.DESIGN_UPG_KEY)
        if ukey:
            upgrades_by_key[ukey] = {"ptr": int(up), "id": int(uid), "key": ukey}
            upgrades_by_ptr[int(up)] = ukey
    return upgrades_by_key, upgrades_by_ptr


def _parse_live_eq_types(p: Any, et_ptrs: Sequence[int]) -> Tuple[Dict[str, Dict[str, Any]], Dict[int, Dict[str, Any]]]:
    """批量解码活内存 CEquipmentType 对象集合。"""
    eq_types_by_key: Dict[str, Dict[str, Any]] = {}
    eq_types_by_id: Dict[int, Dict[str, Any]] = {}
    et_blocks = _batch_read_blocks(p, et_ptrs, O.ET_NAME + O.STDSTRING_SZ)
    for etp in et_ptrs:
        buf = et_blocks.get(etp)
        if not buf:
            continue
        eid = struct.unpack_from("<i", buf, O.ET_ID)[0]
        ekey = _read_std_string_from_block(p, buf, O.ET_NAME)
        if ekey:
            rec = {"ptr": int(etp), "id": int(eid), "key": ekey}
            eq_types_by_key[ekey] = rec
            eq_types_by_id[int(eid)] = rec
    return eq_types_by_key, eq_types_by_id


def load_live_equipment_catalog(g: Any, *, force_reload: bool = False) -> Dict[str, Any]:
    """纯只读加载活内存 ``CEquipmentDatabase`` 的模块/升级/装备类型指针字典（< 20ms，0 注入）。

    主路径直接读取全局单例 ``G_EQUIPMENT_DB``，若不可用则回落到
    ``fastmem.scan_vptrs_flat(DESIGN_VT_MODULE)`` 扫描（保留纯 Python 回落）。
    """
    p = g.p
    key = C._proc_key(p)
    if not force_reload and key in C._CATALOG_CACHE:
        return C._CATALOG_CACHE[key]

    db_ptr = _resolve_equipment_db_ptr(p)
    mod_ptrs, upg_ptrs, et_ptrs = _collect_catalog_ptrs(g, db_ptr)
    modules_by_key, modules_by_ptr = _parse_live_modules(p, mod_ptrs)
    upgrades_by_key, upgrades_by_ptr = _parse_live_upgrades(p, upg_ptrs)
    eq_types_by_key, eq_types_by_id = _parse_live_eq_types(p, et_ptrs)

    cat = {
        "db_ptr": int(db_ptr),
        "modules_by_key": modules_by_key,
        "modules_by_ptr": modules_by_ptr,
        "upgrades_by_key": upgrades_by_key,
        "upgrades_by_ptr": upgrades_by_ptr,
        "eq_types_by_key": eq_types_by_key,
        "eq_types_by_id": eq_types_by_id,
    }
    if modules_by_key:
        C._CATALOG_CACHE[key] = cat
    return cat


def read_country_xp(g: Any, tag: Optional[str] = None) -> Dict[str, float]:
    """纯只读查询国家实时陆/海/空军经验值（CCountryExperienceStatus Q15 固定点）。"""
    p = g.p
    c = g._c(tag)
    exp = p.u64(c.ptr + O.CO_EXPERIENCE_STATUS)
    if not exp:
        return {"army": 0.0, "navy": 0.0, "air": 0.0}
    scale = float(C.DESIGN_XP_Q15_SCALE)
    return {
        "army": round(p.i64(exp + C.DESIGN_XP_ARMY_Q15) / scale, 2),
        "navy": round(p.i64(exp + C.DESIGN_XP_NAVY_Q15) / scale, 2),
        "air": round(p.i64(exp + C.DESIGN_XP_AIR_Q15) / scale, 2),
    }


def read_eq_type_slots(g: Any, eq_type_ptr: int) -> List[Dict[str, Any]]:
    """纯只读解析活内存 ``CEquipmentType`` 的模块槽位列表（保持引擎原始槽位顺序）。"""
    p = g.p
    ckey = (getattr(p, "pid", None), int(eq_type_ptr))
    if ckey in C._SLOTS_CACHE:
        return C._SLOTS_CACHE[ckey]
    if not eq_type_ptr:
        return []
    data = p.u64(eq_type_ptr + C.DESIGN_ET_SLOTS + O.PDXARRAY_DATA)
    cnt = p.i32(eq_type_ptr + C.DESIGN_ET_SLOTS + O.PDXARRAY_SIZE)
    if not data or cnt <= 0 or cnt > 64:
        return []
    stride = C.DESIGN_SLOT_STRIDE
    raw = p.try_read(data, cnt * stride) or b""
    actual = min(cnt, len(raw) // stride)
    slots: List[Dict[str, Any]] = []
    for i in range(actual):
        base_off = i * stride
        slot_id = struct.unpack_from("<i", raw, base_off + C.DESIGN_SLOT_ID)[0]
        slot_key = _read_std_string_from_block(p, raw, base_off + C.DESIGN_SLOT_KEY)
        cats = _read_pdx_i32_array(p, data + base_off, C.DESIGN_SLOT_CATS)
        slots.append({
            "index": i,
            "slot_id": int(slot_id),
            "slot_key": slot_key or f"slot_{slot_id}",
            "allowed_cat_ids": cats,
        })
    if slots:
        C._SLOTS_CACHE[ckey] = slots
    return slots
