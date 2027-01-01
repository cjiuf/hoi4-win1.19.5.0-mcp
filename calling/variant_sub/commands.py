# -*- coding: utf-8 -*-
"""装备变体四大引擎命令二进制构造、句柄解析及过时/重命名投递执行。"""
from __future__ import annotations

import struct
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import offsets as O
from commands import BASE_INIT
from domains._shared import _arr

from . import catalog as CAT
from . import constants as C
from . import inspect as INSP
from session_state import make_facade_hook as _mk_facade_hook
vw_hook = _mk_facade_hook(("variant_win", "calling.variant_win"))
# ---------------------------------------------------------------------------
# 底层命令内存写入原语
# ---------------------------------------------------------------------------

def _write_base_init(p: Any, cmd: int) -> None:
    """按 CCommand 通用基类初始化表写入 +0x08..+0x24 字段。"""
    for off, fmt, val in BASE_INIT:
        p.write(cmd + off, struct.pack(fmt, val))


def _alloc_cmd_with_vtable(g: Any, size: int, vt_rva: int) -> int:
    """在游戏堆分配清零的命令缓冲，填充基类字段与虚表指针。"""
    import cmdwin
    p = g.p
    cmd = cmdwin.alloc(g, size)
    p.write(cmd, b"\x00" * size)
    _write_base_init(p, cmd)
    p.write(cmd, struct.pack("<Q", p.base + vt_rva))
    return int(cmd)


def _write_msvc_string(g: Any, addr: int, text: str) -> None:
    """在命令对象内部偏移 ``addr`` 处写入 MSVC std::string（<=15B SSO，>15B 走 game.alloc）。"""
    import cmdwin
    p = g.p
    raw = str(text or "").encode("utf-8")
    n = len(raw)
    if n <= 15:
        buf = bytearray(O.STDSTRING_SZ)
        buf[0:n] = raw
        struct.pack_into("<QQ", buf, 16, n, 15)
        p.write(addr, bytes(buf))
    else:
        heap = cmdwin.alloc(g, n + 1)
        p.write(heap, raw + b"\x00")
        p.write(addr, struct.pack("<QQQQ", int(heap), 0, n, n))


def _write_pdx_array(g: Any, addr: int, raw_bytes: bytes, elem_count: int) -> int:
    """在 ``addr`` 处写入 24 字节 CPdxArray 头并把元素缓冲分配在游戏堆中。"""
    import cmdwin
    p = g.p
    alloc_ptr = p.base + O.G_DEFAULT_ALLOC
    if elem_count <= 0 or not raw_bytes:
        p.write(addr, struct.pack("<QiiQ", 0, 0, 0, alloc_ptr))
        return 0
    buf = cmdwin.alloc(g, len(raw_bytes))
    p.write(buf, raw_bytes)
    p.write(addr, struct.pack("<QiiQ", int(buf), int(elem_count), int(elem_count), alloc_ptr))
    return int(buf)


def _pack_slot_module_pairs(slot_module_pairs: Sequence[Tuple[int, int]]) -> bytes:
    """将 (slot_id, CEquipmentModule*) 序列打包为 stride=0x10 原始字节流。"""
    mod_buf = bytearray()
    for slot_id, mod_ptr in slot_module_pairs:
        mod_buf += struct.pack("<IIQ", int(slot_id), 0, int(mod_ptr))
    return bytes(mod_buf)


# ---------------------------------------------------------------------------
# 父变体升级实例深拷贝（_copy_parent_upgrades_to_cmd 拆解）
# ---------------------------------------------------------------------------

def _build_up1_levels_bytes(
    p: Any, parent_var_ptr: int, override_upgrades: Optional[Dict[str, int]], catalog: Dict[str, Any]
) -> Tuple[bytes, int]:
    """读取父变体升级等级数组并按覆写映射生成新的 up1 原始字节与元素数量。"""
    if not parent_var_ptr:
        return b"", 0
    d1 = p.u64(parent_var_ptr + C.VARIANT_UP_LEVELS + O.PDXARRAY_DATA)
    n1 = p.i32(parent_var_ptr + C.VARIANT_UP_LEVELS + O.PDXARRAY_SIZE)
    if not d1 or not (0 < n1 <= 32):
        return b"", 0
    raw1 = p.try_read(d1, n1 * 16) or b""
    actual = min(n1, len(raw1) // 16)
    u_by_ptr = catalog.get("upgrades_by_ptr") or {}
    ov = {str(k): int(v) for k, v in (override_upgrades or {}).items()}
    up1_bytes = bytearray()
    for i in range(actual):
        up_ptr = struct.unpack_from("<Q", raw1, i * 16)[0]
        lv = raw1[i * 16 + 8]
        uk = u_by_ptr.get(int(up_ptr))
        if uk and uk in ov:
            lv = max(0, min(255, int(ov[uk])))
        up1_bytes += struct.pack("<QB7x", int(up_ptr), int(lv))
    return bytes(up1_bytes), actual


def _read_upgrade_ptr_array(p: Any, parent_var_ptr: int, src_off: int) -> Tuple[bytes, int]:
    """读取父变体的 8 字节升级指针数组（locked/enabled）。"""
    if not parent_var_ptr:
        return b"", 0
    dn = p.u64(parent_var_ptr + src_off + O.PDXARRAY_DATA)
    nn = p.i32(parent_var_ptr + src_off + O.PDXARRAY_SIZE)
    if not dn or not (0 < nn <= 32):
        return b"", 0
    raw_ptrs = p.try_read(dn, nn * 8) or b""
    cnt = min(nn, len(raw_ptrs) // 8)
    return raw_ptrs[:cnt * 8], cnt


def _copy_parent_upgrades_to_cmd(
    g: Any, cmd_upgrades_addr: int, parent_var_ptr: int,
    override_upgrades: Optional[Dict[str, int]], catalog: Dict[str, Any],
) -> None:
    """从父变体深拷贝 CEquipmentUpgradesInstance(0x50B) 到命令对象，并按需覆写等级字节。"""
    p = g.p
    p.write(cmd_upgrades_addr, struct.pack("<Q", p.base + C.VARIANT_UPGRADES_VT))
    up1_bytes, up1_cnt = _build_up1_levels_bytes(p, parent_var_ptr, override_upgrades, catalog)
    _write_pdx_array(g, cmd_upgrades_addr + 0x08, up1_bytes, up1_cnt)
    for dst_off, src_off in ((0x20, C.VARIANT_UP_LOCKED), (0x38, C.VARIANT_UP_ENABLED)):
        raw_ptrs, cnt = _read_upgrade_ptr_array(p, parent_var_ptr, src_off)
        _write_pdx_array(g, cmd_upgrades_addr + dst_off, raw_ptrs, cnt)


# ---------------------------------------------------------------------------
# 四大装备变体命令构造器
# ---------------------------------------------------------------------------

def build_create_variant_cmd(
    g: Any, *, tag_id: int, eq_type_ptr: int, parent_var_ptr: int,
    parent_packed_handle: Optional[int], name: str,
    slot_module_pairs: Sequence[Tuple[int, int]],
    upgrades: Optional[Dict[str, int]] = None, xp_cost: float = 0.0,
    icon: int = 0, mio_handle: int = 0, auto_upgrade_lines: bool = False,
    catalog: Optional[Dict[str, Any]] = None,
) -> int:
    """在游戏堆分配并按 PE 1.19.5.0 精确布局填充 ``CCreateEquipmentVariantCommand`` (size 0x190)。"""
    p = g.p
    cat = catalog or vw_hook("load_live_equipment_catalog", CAT.load_live_equipment_catalog)(g)
    cmd = _alloc_cmd_with_vtable(g, C.DESIGN_SIZE_CREATE, C.DESIGN_VT_CREATE)

    # +0x28 eq_type_ptr, +0x30 tag_id, +0x34..+0x3C std::optional<CEquipmentVariantHandle>
    p.write(cmd + 0x28, struct.pack("<Qi", int(eq_type_ptr), int(tag_id)))
    if parent_packed_handle:
        p.write(cmd + 0x34, struct.pack("<QB", int(parent_packed_handle), 1))
    else:
        p.write(cmd + 0x34, struct.pack("<QB", C._OPTIONAL_EMPTY_TAG, 0))

    # +0x40 name, +0x60 CEquipmentUpgradesInstance, +0xB0 modules array
    _write_msvc_string(g, cmd + 0x40, name)
    vw_hook("_copy_parent_upgrades_to_cmd", _copy_parent_upgrades_to_cmd)(
        g, cmd + 0x60, parent_var_ptr, upgrades, cat
    )
    _write_pdx_array(g, cmd + 0xB0, _pack_slot_module_pairs(slot_module_pairs), len(slot_module_pairs))

    # +0xC8 icon, +0xD0..+0x148 空 optional, +0x150 xp_cost, +0x158 flags, +0x15C mio_handle
    p.write(cmd + 0xC8, struct.pack("<i", int(icon)))
    p.write(cmd + 0xD0, bytes([C._OPTIONAL_EMPTY_TAG]))
    p.write(cmd + 0x148, bytes([0]))
    xp_fixed = max(0, int(round(float(xp_cost) * O.FIXED)))
    p.write(cmd + 0x150, struct.pack("<q", xp_fixed))
    p.write(cmd + 0x158, struct.pack("<BBB", 0, 0, 0))
    p.write(cmd + 0x15C, struct.pack("<Q", int(mio_handle)))

    # +0x168..+0x18C 尾部嵌套对象
    p.write(cmd + 0x168, struct.pack("<Q", p.base + C.DESIGN_VT_CREATE_TAIL))
    _write_pdx_array(g, cmd + 0x170, b"", 0)
    p.write(cmd + 0x188, struct.pack("<iB", 0, 1 if auto_upgrade_lines else 0))
    return cmd


def build_update_variant_cmd(
    g: Any, *, target_packed_handle: int, eq_type_ptr: int, target_var_ptr: int,
    name: str, slot_module_pairs: Sequence[Tuple[int, int]],
    upgrades: Optional[Dict[str, int]] = None, xp_cost: float = 0.0,
    mio_handle: int = 0, catalog: Optional[Dict[str, Any]] = None,
) -> int:
    """构建 ``CUpdateEquipmentVariantCommand`` (size 0x180)。"""
    p = g.p
    cat = catalog or vw_hook("load_live_equipment_catalog", CAT.load_live_equipment_catalog)(g)
    cmd = _alloc_cmd_with_vtable(g, C.DESIGN_SIZE_UPDATE, C.DESIGN_VT_UPDATE)
    p.write(cmd + 0x28, struct.pack("<QQ", int(target_packed_handle), int(eq_type_ptr)))
    _write_msvc_string(g, cmd + 0x38, name)
    vw_hook("_copy_parent_upgrades_to_cmd", _copy_parent_upgrades_to_cmd)(
        g, cmd + 0x58, target_var_ptr, upgrades, cat
    )
    _write_pdx_array(g, cmd + 0xA8, _pack_slot_module_pairs(slot_module_pairs), len(slot_module_pairs))
    p.write(cmd + 0xC0, bytes([C._OPTIONAL_EMPTY_TAG]))
    p.write(cmd + 0x138, bytes([0]))
    xp_fixed = max(0, int(round(float(xp_cost) * O.FIXED)))
    p.write(cmd + 0x140, struct.pack("<q", xp_fixed))
    p.write(cmd + 0x148, struct.pack("<BBB", 0, 0, 0))
    p.write(cmd + 0x14C, struct.pack("<Q", int(mio_handle)))
    p.write(cmd + 0x158, struct.pack("<Q", p.base + C.DESIGN_VT_CREATE_TAIL))
    _write_pdx_array(g, cmd + 0x160, b"", 0)
    p.write(cmd + 0x178, struct.pack("<i", 0))
    return cmd


def build_set_obsolete_cmd(g: Any, packed_variant_handle: int, obsolete: bool = True) -> int:
    """构建 ``CSetObsoleteEquipmentVariantCommand`` (size 0x38)。"""
    cmd = _alloc_cmd_with_vtable(g, C.DESIGN_SIZE_SET_OBSOLETE, C.DESIGN_VT_SET_OBSOLETE)
    g.p.write(cmd + 0x28, struct.pack("<QB", int(packed_variant_handle), 1 if obsolete else 0))
    return cmd


def build_rename_variant_cmd(g: Any, packed_variant_handle: int, new_name: str) -> int:
    """构建 ``CRenameEquipmentVariantCommand`` (size 0x50)。"""
    cmd = _alloc_cmd_with_vtable(g, C.DESIGN_SIZE_RENAME, C.DESIGN_VT_RENAME)
    g.p.write(cmd + 0x28, struct.pack("<Q", int(packed_variant_handle)))
    _write_msvc_string(g, cmd + 0x30, new_name)
    return cmd


# ---------------------------------------------------------------------------
# 本国变体查找与句柄解析
# ---------------------------------------------------------------------------

def _find_parent_variant_for_chassis(
    g: Any, tag: str, chassis: str, *, catalog: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """在国家 ``PS_VARIANTS_ALL`` 中寻找指定底盘最适合作为父模板的变体（优先空白底盘）。"""
    p = g.p
    c = g._c(tag)
    ps = p.u64(c.ptr + O.CO_PRODUCTION_STATUS)
    all_ptrs = _arr(p, ps, O.PS_VARIANTS_ALL)
    active_set = set(_arr(p, ps, O.PS_VARIANTS_ACTIVE))
    read_detail_fn = vw_hook("read_variant_detail", INSP.read_variant_detail)
    best = None
    for vp in all_ptrs:
        if not vp:
            continue
        rec = read_detail_fn(
            g, vp, catalog=catalog, active_ptrs=active_set, db=None, estimate_stats=False
        )
        if rec["chassis"] != chassis:
            continue
        if rec["is_blank_chassis"]:
            return rec
        if best is None or (rec["is_active"] and not best["is_active"]):
            best = rec
    return best


def _parse_variant_query(variant: Any) -> Tuple[Optional[Tuple[int, int]], Optional[int], Optional[str]]:
    """解析调用方传入的变体查询条件为 (want_handle, want_ptr, want_name)。"""
    if isinstance(variant, (list, tuple)) and len(variant) == 2:
        return (int(variant[0]), int(variant[1])), None, None
    if isinstance(variant, int):
        if variant > 0x10000000000:
            return None, int(variant), None
        return CAT._unpack_handle(int(variant)), None, None
    if isinstance(variant, str):
        s = variant.strip()
        if s.lower().startswith("0x"):
            try:
                return None, int(s, 16), None
            except ValueError:
                return None, None, s
        return None, None, s
    return None, None, None


def _resolve_variant_handle_in_country(
    g: Any, tag: str, variant: Any, *, catalog: Optional[Dict[str, Any]] = None
) -> Optional[Dict[str, Any]]:
    """按句柄 ``[70, id]`` / 打包 u64 / 变体指针 / 自定义名解析本国 ``CEquipmentVariant``。"""
    p = g.p
    c = g._c(tag)
    ps = p.u64(c.ptr + O.CO_PRODUCTION_STATUS)
    cat = catalog or vw_hook("load_live_equipment_catalog", CAT.load_live_equipment_catalog)(g)
    all_ptrs = _arr(p, ps, O.PS_VARIANTS_ALL)
    active_set = set(_arr(p, ps, O.PS_VARIANTS_ACTIVE))
    want_handle, want_ptr, want_name = _parse_variant_query(variant)
    want_name_lo = want_name.lower() if want_name is not None else None
    read_detail_fn = vw_hook("read_variant_detail", INSP.read_variant_detail)

    matches: List[Dict[str, Any]] = []
    for vp in all_ptrs:
        if not vp:
            continue
        rec = read_detail_fn(
            g, vp, catalog=cat, active_ptrs=active_set, db=None, estimate_stats=False
        )
        if want_ptr is not None and rec["ptr_int"] == want_ptr:
            return rec
        if want_handle is not None and tuple(rec["handle"]) == want_handle:
            return rec
        if want_name_lo is not None and rec["name"] and rec["name"].lower() == want_name_lo:
            matches.append(rec)
    if matches:
        matches.sort(key=lambda r: (not r["is_obsolete"], r["handle"][1]), reverse=True)
        return matches[0]
    return None


# ---------------------------------------------------------------------------
# 过时状态切换与重命名投递执行
# ---------------------------------------------------------------------------

def _check_obsolete_done(g: Any, vp: int, want_obs: bool) -> bool:
    """轮询检查变体过时标志位是否已更新为目标值。"""
    try:
        return bool(g.p.u8(vp + C.VARIANT_OBSOLETE)) == want_obs
    except Exception:
        return False


def _readback_obsolete(g: Any, vp: int, want_obs: bool) -> Dict[str, Any]:
    """回读验证变体过时标志位并生成三态核验字段。"""
    after_obs = bool(g.p.u8(vp + C.VARIANT_OBSOLETE))
    ok_rb = after_obs == want_obs
    return {
        "ok": ok_rb,
        "status": "verified" if ok_rb else "unverified",
        "after_obsolete": after_obs,
        "error": "" if ok_rb else f"obsolete remained {after_obs}",
    }


def _check_rename_done(g: Any, vp: int, clean_name: str) -> bool:
    """轮询检查变体名称是否已更新为目标字符串。"""
    try:
        return CAT._read_std_string(g.p, vp + C.VARIANT_NAME) == clean_name
    except Exception:
        return False


def _readback_rename(g: Any, vp: int, clean_name: str) -> Dict[str, Any]:
    """回读验证变体名称并生成三态核验字段。"""
    after_nm = CAT._read_std_string(g.p, vp + C.VARIANT_NAME)
    ok_rb = after_nm == clean_name
    return {
        "ok": ok_rb,
        "status": "verified" if ok_rb else "unverified",
        "after_name": after_nm,
        "error": "" if ok_rb else f"name remained {after_nm!r}",
    }


def _run_simple_variant_cmd(
    g: Any, out: Dict[str, Any], *, build_fn: Callable[[Any], int],
    vt_rva: int, can_exec_rva: int, done_fn: Callable[[], bool],
    readback_fn: Callable[[Any, int, Any], Dict[str, Any]], dry_run: bool,
) -> Dict[str, Any]:
    """通过 L0 CommandPipeline 执行简单变体命令并规范化返回状态。"""
    import cmdwin as _cw
    from engine_abi.pipeline import CommandPipeline
    pipe = CommandPipeline(g, require_exact_version=True, only_if_live=True, backend=_cw)
    res = pipe.run(
        build_fn=build_fn, vt_rva=vt_rva, can_exec_rva=can_exec_rva,
        drain=True, seconds=2.0, done_fn=done_fn,
        dry_run=dry_run, readback_fn=readback_fn,
    )
    d = res.to_dict()
    out.update(d)
    if dry_run:
        out["status"] = "can_execute_ok" if d.get("can_execute") else "rejected"
    elif d.get("blocked_by") == "can_execute_refused":
        out["status"] = "rejected"
    return out


def set_variant_obsolete(
    g: Any, variant: Any, obsolete: bool = True, *,
    tag: Optional[str] = None, dry_run: bool = False, probe_can_execute: bool = False,
) -> Dict[str, Any]:
    """将指定变体标记为过时（或恢复启用），经 ``CommandPipeline`` + 回读 ``+0x424`` 验真。"""
    c = g._c(tag)
    rec = vw_hook("_resolve_variant_handle_in_country", _resolve_variant_handle_in_country)(
        g, c.tag, variant
    )
    if not rec:
        return {
            "ok": False, "status": "rejected", "blocked_by": "variant_not_found",
            "error": f"未在 {c.tag} 中找到变体: {variant!r}",
        }
    before_obs = bool(rec["is_obsolete"])
    want_obs = bool(obsolete)
    out: Dict[str, Any] = {
        "tag": c.tag, "variant_name": rec["name"], "chassis": rec["chassis"],
        "variant_handle": rec["handle"], "before_obsolete": before_obs,
        "target_obsolete": want_obs, "dry_run": bool(dry_run),
    }
    if before_obs == want_obs:
        out.update(ok=True, status="verified", after_obsolete=before_obs, note="already in target obsolete state")
        return out
    if dry_run and not probe_can_execute:
        out.update(ok=True, status="dry_run", after_obsolete=before_obs)
        return out

    vp, packed = rec["ptr_int"], rec["packed_handle"]
    return _run_simple_variant_cmd(
        g, out,
        build_fn=lambda _g: vw_hook("build_set_obsolete_cmd", build_set_obsolete_cmd)(_g, packed, want_obs),
        vt_rva=C.DESIGN_VT_SET_OBSOLETE,
        can_exec_rva=C.DESIGN_CANEXEC_SET_OBSOLETE,
        done_fn=lambda: _check_obsolete_done(g, vp, want_obs),
        readback_fn=lambda _g, _cmd, _post: _readback_obsolete(_g, vp, want_obs),
        dry_run=bool(dry_run),
    )


def rename_equipment_variant(
    g: Any, variant: Any, new_name: str, *,
    tag: Optional[str] = None, dry_run: bool = False, probe_can_execute: bool = False,
) -> Dict[str, Any]:
    """重命名已有装备变体，经 ``CommandPipeline`` + 回读 ``+0x28`` 验真。"""
    c = g._c(tag)
    clean_name = str(new_name or "").strip()
    if not clean_name:
        return {"ok": False, "status": "rejected", "blocked_by": "empty_name", "error": "新变体名不能为空"}
    rec = vw_hook("_resolve_variant_handle_in_country", _resolve_variant_handle_in_country)(
        g, c.tag, variant
    )
    if not rec:
        return {
            "ok": False, "status": "rejected", "blocked_by": "variant_not_found",
            "error": f"未在 {c.tag} 中找到变体: {variant!r}",
        }
    out: Dict[str, Any] = {
        "tag": c.tag, "chassis": rec["chassis"], "variant_handle": rec["handle"],
        "before_name": rec["name"], "target_name": clean_name, "dry_run": bool(dry_run),
    }
    if dry_run and not probe_can_execute:
        out.update(ok=True, status="dry_run", after_name=rec["name"])
        return out

    vp, packed = rec["ptr_int"], rec["packed_handle"]
    return _run_simple_variant_cmd(
        g, out,
        build_fn=lambda _g: vw_hook("build_rename_variant_cmd", build_rename_variant_cmd)(_g, packed, clean_name),
        vt_rva=C.DESIGN_VT_RENAME,
        can_exec_rva=C.DESIGN_CANEXEC_RENAME,
        done_fn=lambda: _check_rename_done(g, vp, clean_name),
        readback_fn=lambda _g, _cmd, _post: _readback_rename(_g, vp, clean_name),
        dry_run=bool(dry_run),
    )
