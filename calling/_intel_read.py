# -*- coding: utf-8 -*-
"""情报机构（La Résistance）只读解析与升级目录/指针查找辅助模块（拆自 intel_win.py）。"""
from __future__ import annotations

import os
import re
import struct
from typing import Any, Callable, Dict, List, Optional, Tuple

import offsets_win as _OW

# 特工任务类型编码（PE 1.19.5.0 CSetOperativeMissionCommand::CanExecute 0x1ABE5DF switch 0..9）
OPERATIVE_MISSION_TYPES: Dict[str, int] = {
    "no_mission": 0,
    "build_intel_network": 1,
    "quiet_intel_network": 2,
    "counter_intelligence": 3,
    "root_out_resistance": 4,
    "boost_ideology": 5,
    "propaganda": 6,
    "control_trade": 7,
    "diplomatic_pressure": 8,
    "rescue_operative": 9,
}

# 高价值秘密行动摘要（配合 common/operations/*.txt 动态补充）
KNOWN_OPERATIONS: Dict[str, Dict[str, Any]] = {
    "operation_collaboration_government": {
        "name": "Prepare Collaboration Government",
        "operatives": 2,
        "notes": "战前对 FRA/SOV/POL 等关键敌国建立合作政府，显著降低投降门槛并提高战后顺从度",
    },
    "operation_infiltrate_civilian": {"name": "Infiltrate Civilian Administration", "operatives": 2},
    "operation_infiltrate_army": {"name": "Infiltrate Army", "operatives": 2},
    "operation_infiltrate_navy": {"name": "Infiltrate Navy", "operatives": 2},
    "operation_infiltrate_airforce": {"name": "Infiltrate Airforce", "operatives": 2},
    "operation_steal_tech_civilian": {"name": "Steal Industrial Blueprints", "operatives": 2},
    "operation_steal_tech_army": {"name": "Steal Army Blueprints", "operatives": 2},
    "operation_capture_cipher": {"name": "Capture Cipher", "operatives": 2},
    "operation_boost_resistance": {"name": "Boost Resistance", "operatives": 2},
    "operation_coordinated_strike": {"name": "Coordinated Strike", "operatives": 2},
}


def is_heap_ptr(addr: int) -> bool:
    return 0x10000 < int(addr or 0) < 0x7F0000000000


def read_msvc_str(p: Any, addr: int) -> str:
    try:
        n = int(p.u64(addr + 0x10))
        cap = int(p.u64(addr + 0x18))
        if not (0 < n <= cap < 256 and cap >= 15):
            return ""
        raw = p.read(addr, n) if cap <= 15 else p.read(int(p.u64(addr)), n)
        return raw.decode("utf-8", "replace")
    except (OSError, ValueError, TypeError, OverflowError):
        return ""


def pack_handle(h: Any) -> Optional[int]:
    """将 `[type, id]` / 64 位整数 / 十六进制串规范化为 64 位打包句柄。"""
    if h is None or isinstance(h, bool):
        return None
    if isinstance(h, (list, tuple)) and len(h) == 2:
        ht, hi = int(h[0]), int(h[1])
        if ht <= 0 or hi < 0:
            return None
        return ((hi & 0xFFFFFFFF) << 32) | (ht & 0xFFFFFFFF)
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


def read_upgrade_info(p: Any, up_ptr: int) -> Optional[Dict[str, Any]]:
    if not is_heap_ptr(up_ptr):
        return None
    try:
        key = read_msvc_str(p, up_ptr + _OW.INTEL_UPG_KEY)
        uid = int(p.i32(up_ptr + _OW.INTEL_UPG_ID))
        valid = bool(p.u8(up_ptr + _OW.INTEL_UPG_VALID))
        if not key:
            return None
        return {"key": key, "id": uid, "valid": valid, "ptr": hex(int(up_ptr))}
    except (OSError, ValueError, TypeError, OverflowError):
        return None


def _empty_agency_status(my_tag: str, tag_id: int) -> Dict[str, Any]:
    return {
        "ok": True,
        "tag": my_tag,
        "tag_id": tag_id,
        "agency_ptr": None,
        "created": False,
        "creating": False,
        "name": None,
        "logo": None,
        "completed_upgrades": [],
        "completed_upgrade_count": 0,
        "current_upgrade": None,
        "upgrade_progress_raw": 0,
        "queued_upgrades_count": 0,
        "operatives": [],
        "operative_count": 0,
        "operation_manager_ptr": None,
        "active_operations_count": 0,
    }


def _read_completed_upgrades(p: Any, ag: int) -> List[Dict[str, Any]]:
    completed: List[Dict[str, Any]] = []
    try:
        u_data = int(p.u64(ag + _OW.INTEL_AG_UPGRADES) or 0)
        u_cap = int(p.i32(ag + _OW.INTEL_AG_UPGRADES + 8))
        u_cnt = int(p.i32(ag + _OW.INTEL_AG_UPGRADES + 0x0C))
        stride = int(_OW.INTEL_AG_UPGRADE_STRIDE)
        if is_heap_ptr(u_data) and 0 < u_cnt <= max(u_cap, u_cnt) <= 256:
            raw_u = p.read(u_data, u_cnt * stride)
            if len(raw_u) == u_cnt * stride:
                for i in range(u_cnt):
                    up_ptr, lv = struct.unpack_from("<Qi", raw_u, i * stride)
                    info = read_upgrade_info(p, up_ptr)
                    if info:
                        info["level"] = int(lv)
                        completed.append(info)
    except (OSError, ValueError, TypeError, struct.error):
        return completed
    return completed


def _read_op_manager(p: Any, country_ptr: int) -> Tuple[int, int]:
    try:
        om = int(p.u64(country_ptr + _OW.CO_OPERATIONS_REAL) or 0)
        if is_heap_ptr(om):
            oc = int(p.i32(om + 0x1C))
            return om, oc if 0 <= oc <= 128 else 0
    except (OSError, ValueError, TypeError):
        return 0, 0
    return 0, 0


def _read_operatives_bundle(g: Any, p: Any, ag: int, tag_id: int):
    import _intel_mission as _im

    op_kw = dict(
        op_handle_off=_OW.INTEL_OP_HANDLE,
        op_key_off=_OW.INTEL_OP_KEY,
        op_name_off=_OW.INTEL_OP_NAME,
        op_owner_off=_OW.INTEL_OP_OWNER_TAG,
        default_owner_tid=tag_id,
        is_heap_ptr=is_heap_ptr,
        read_str=read_msvc_str,
        unpack_handle=unpack_handle,
    )
    operatives = _im.read_operative_array(p, ag, _OW.INTEL_AG_OPERATIVES, **op_kw)
    domestic = _im.read_operative_array(p, ag, _OW.INTEL_AG_DOMESTIC_POOL, **op_kw)
    foreign = _im.read_operative_array(p, ag, _OW.INTEL_AG_FOREIGN_POOL, **op_kw)
    _im.annotate_operative_missions(
        g, tag_id, operatives,
        gs_rva=_OW.G_GAMESTATE,
        opmgr_off=_OW.INTEL_GS_OP_MGR,
        countries_off=_OW.INTEL_OPMGR_COUNTRIES,
        net_off=_OW.INTEL_OPMGR_NET_LIST,
        ci_off=_OW.INTEL_OPMGR_CI_LIST,
        foreign_off=_OW.INTEL_OPMGR_FOREIGN_LIST,
        is_heap_ptr=is_heap_ptr,
    )
    return operatives, domestic, foreign


def agency_status(g: Any, tag: Optional[str] = None) -> Dict[str, Any]:
    """100% 纯只读 0 注入：读取指定国家情报机构、已完成/研发中升级、在役特工与行动管理器状态。"""
    p = getattr(g, "p", None)
    co = g._c(tag)
    my_tag = str(co.tag or "").upper()
    tag_id = int(co.tag_id)
    if p is None:
        return {"ok": False, "tag": my_tag, "error": "no process handle"}
    try:
        ag = int(p.u64(co.ptr + _OW.CO_INTELLIGENCE_AGENCY) or 0)
    except Exception as exc:
        return {"ok": False, "tag": my_tag, "error": "cannot read CIntelligenceAgency*: %s" % exc}
    if not is_heap_ptr(ag):
        return _empty_agency_status(my_tag, tag_id)

    try:
        prog_raw = int(p.i32(ag + _OW.INTEL_AG_UPGRADE_PROGRESS))
    except (OSError, ValueError, TypeError):
        prog_raw = 0
    try:
        cur_ptr = int(p.u64(ag + _OW.INTEL_AG_CUR_UPGRADE) or 0)
        cur_upg = read_upgrade_info(p, cur_ptr) if is_heap_ptr(cur_ptr) else None
    except (OSError, ValueError, TypeError):
        cur_upg = None
    try:
        q_c = int(p.i32(ag + _OW.INTEL_AG_QUEUE + 0x0C))
        q_cnt = q_c if 0 <= q_c <= 64 else 0
    except (OSError, ValueError, TypeError):
        q_cnt = 0

    completed = _read_completed_upgrades(p, ag)
    operatives, domestic_candidates, foreign_candidates = _read_operatives_bundle(g, p, ag, tag_id)
    op_mgr_ptr, active_ops_cnt = _read_op_manager(p, co.ptr)
    return {
        "ok": True,
        "tag": my_tag,
        "tag_id": tag_id,
        "agency_ptr": hex(ag),
        "created": bool(p.u8(ag + _OW.INTEL_AG_CREATED)),
        "creating": bool(p.u8(ag + _OW.INTEL_AG_CREATING)),
        "name": read_msvc_str(p, ag + _OW.INTEL_AG_NAME) or None,
        "logo": read_msvc_str(p, ag + _OW.INTEL_AG_LOGO) or None,
        "completed_upgrades": completed,
        "completed_upgrade_count": len(completed),
        "current_upgrade": cur_upg,
        "upgrade_progress_raw": prog_raw,
        "queued_upgrades_count": q_cnt,
        "operatives": operatives,
        "operative_count": len(operatives),
        "domestic_candidates": domestic_candidates,
        "foreign_candidates": foreign_candidates,
        "operation_manager_ptr": hex(op_mgr_ptr) if op_mgr_ptr else None,
        "active_operations_count": active_ops_cnt,
    }


def agency_upgrade_catalog(
    g: Any = None,
    tag: Optional[str] = None,
    *,
    find_game_dir_fn: Callable[[], Optional[str]],
    status_fn: Callable[..., Dict[str, Any]] = agency_status,
) -> Dict[str, Any]:
    """纯只读枚举情报机构升级目录（静态解析游戏脚本 + 叠加本国活档已完成等级）。"""
    completed_levels: Dict[str, int] = {}
    if g is not None:
        try:
            st = status_fn(g, tag=tag)
            for row in (st.get("completed_upgrades") or ()):
                if row.get("key"):
                    completed_levels[str(row["key"])] = int(row.get("level") or 1)
        except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
            completed_levels = {}

    items: List[Dict[str, Any]] = []
    seen = set()
    gd = find_game_dir_fn()
    if gd:
        upg_dir = os.path.join(gd, "common", "intelligence_agency_upgrades")
        if os.path.isdir(upg_dir):
            pat = re.compile(r"^\s*(upgrade_[a-zA-Z0-9_]+)\s*=\s*\{")
            for fn in sorted(os.listdir(upg_dir)):
                if not fn.endswith(".txt"):
                    continue
                try:
                    with open(os.path.join(upg_dir, fn), "r", encoding="utf-8", errors="replace") as fh:
                        for line in fh:
                            m = pat.match(line)
                            if m and m.group(1) not in seen:
                                k = m.group(1)
                                seen.add(k)
                                items.append({
                                    "key": k,
                                    "level": completed_levels.get(k, 0),
                                    "completed": k in completed_levels,
                                })
                except OSError:
                    continue
    for k, lv in sorted(completed_levels.items()):
        if k not in seen:
            items.append({"key": k, "level": lv, "completed": True})
    return {
        "ok": True,
        "count": len(items),
        "completed_count": len(completed_levels),
        "upgrades": items,
    }


def resolve_upgrade_ptr(
    g: Any,
    upgrade_key: str,
    tag: Optional[str] = None,
    *,
    status_fn: Callable[..., Dict[str, Any]] = agency_status,
) -> Tuple[int, Optional[Dict[str, Any]]]:
    """0 注入查找指定 upgrade_key 对应的活内存 CAgencyUpgrade* 指针。"""
    want = str(upgrade_key or "").strip()
    if not want:
        return 0, None
    if want.lower().startswith("0x"):
        try:
            ptr_i = int(want, 16)
            if is_heap_ptr(ptr_i):
                return ptr_i, read_upgrade_info(g.p, ptr_i) or {"key": want, "ptr": hex(ptr_i)}
        except ValueError:
            return 0, None

    st = status_fn(g, tag=tag)
    for row in (st.get("completed_upgrades") or ()):
        if row.get("key") == want and row.get("ptr"):
            return int(row["ptr"], 16), row
    cur = st.get("current_upgrade")
    if isinstance(cur, dict) and cur.get("key") == want and cur.get("ptr"):
        return int(cur["ptr"], 16), cur

    if hasattr(g, "win_scan_class"):
        try:
            for ptr in (g.win_scan_class("CAgencyUpgrade") or ()):
                info = read_upgrade_info(g.p, int(ptr))
                if info and info.get("key") == want:
                    return int(ptr), info
        except (OSError, RuntimeError, ValueError, TypeError):
            return 0, None
    return 0, None
