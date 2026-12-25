# -*- coding: utf-8 -*-
"""特工任务命令目标解析与字段装配辅助（从 intel_win.py 拆分）。"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Set, Tuple
import struct


def resolve_mission_target(
    g: Any,
    target_tag: Optional[str],
    target_state: Optional[int],
) -> Tuple[Optional[int], int, Optional[Dict[str, Any]]]:
    """将目标国家/目标州解析为 (tag_id, CState* 指针, 错误字典)。"""
    tgt_id = 0
    tgt_state_ptr = 0
    if target_tag:
        try:
            tgt_id = int(g.country(str(target_tag).upper()).tag_id)
        except Exception as exc:
            return None, 0, {"ok": False, "error": "无效目标国家 %r: %s" % (target_tag, exc)}
    if target_state is not None:
        try:
            sid_int = int(target_state)
        except (TypeError, ValueError):
            return None, 0, {
                "ok": False,
                "blocked_by": "invalid_target_state",
                "error": "无效目标州 %r" % (target_state,),
            }
        sd = g.state_detail(sid_int) if hasattr(g, "state_detail") else None
        raw_ptr = sd.get("ptr") if isinstance(sd, dict) and sd.get("ok") else None
        if not raw_ptr:
            return None, 0, {
                "ok": False,
                "blocked_by": "invalid_target_state",
                "error": "无效目标州 %r" % (target_state,),
            }
        tgt_state_ptr = int(raw_ptr, 16) if isinstance(raw_ptr, str) else int(raw_ptr)
        if not tgt_id and isinstance(sd, dict) and sd.get("owner"):
            try:
                tgt_id = int(g.country(str(sd["owner"]).upper()).tag_id)
            except Exception as exc:
                return None, 0, {"ok": False, "error": "无效目标州所属国 %r: %s" % (sd.get("owner"), exc)}
    return tgt_id, tgt_state_ptr, None


def build_mission_fields(
    base_addr: int,
    vt_mission_target: int,
    tag_id: int,
    mission_type: int,
    target_tag_id: int,
    target_state_ptr: int,
    handle_array_fields: List[Tuple[int, str, Any]],
) -> List[Tuple[int, str, Any]]:
    """装配 CSetOperativeMissionCommand（size=0x68）字段，含 +0x48 嵌入子对象虚表。"""
    return [
        (0x28, "<i", int(tag_id)),
        (0x48, "<Q", int(base_addr) + int(vt_mission_target)),
        (0x50, "<i", int(mission_type)),
        (0x54, "<i", int(target_tag_id)),
        (0x58, "<Q", int(target_state_ptr)),
    ] + list(handle_array_fields)


def parse_operative_handles(
    operatives: List[Dict[str, Any]],
    operative_handles: List[Any],
    pack_fn: Any,
) -> List[int]:
    """将特工 key 或句柄列表解析为 packed u64 句柄列表。"""
    by_key = {
        str(o.get("key") or "").lower(): int(o["packed_handle"])
        for o in (operatives or ())
        if o.get("packed_handle")
    }
    packed: List[int] = []
    for raw in (operative_handles or ()):
        if isinstance(raw, str) and raw.lower() in by_key:
            packed.append(by_key[raw.lower()])
        else:
            ph = pack_fn(raw)
            if ph:
                packed.append(ph)
    return packed


def parse_mission_type(
    mission: Any,
    mission_map: Dict[str, int],
) -> Tuple[Optional[str], Optional[int], Optional[Dict[str, Any]]]:
    """解析任务名称或枚举整数，返回 (mission_name, mission_type, err)。"""
    if isinstance(mission, int) and not isinstance(mission, bool):
        mtype = int(mission)
        mname = next((k for k, v in mission_map.items() if v == mtype), "mission_%d" % mtype)
        return mname, mtype, None
    mname = str(mission or "").strip().lower()
    if mname not in mission_map:
        return None, None, {
            "ok": False,
            "blocked_by": "unknown_mission",
            "error": "未知特工任务 %r，可选值: %s" % (mission, sorted(mission_map)),
        }
    return mname, mission_map[mname], None


def read_operative_array(
    p: Any,
    base_addr: int,
    arr_off: int,
    *,
    op_handle_off: int,
    op_key_off: int,
    op_name_off: int,
    op_owner_off: int,
    default_owner_tid: int,
    is_heap_ptr: Callable[[int], bool],
    read_str: Callable[[Any, int], str],
    unpack_handle: Callable[[int], List[int]],
    max_items: int = 64,
) -> List[Dict[str, Any]]:
    """读取 CPdxArray<COperativeLeader*>（在役特工 / 本国候选池 / 外籍候选池通用）。"""
    out: List[Dict[str, Any]] = []
    try:
        data = int(p.u64(base_addr + arr_off) or 0)
        cap = int(p.i32(base_addr + arr_off + 8))
        cnt = int(p.i32(base_addr + arr_off + 0x0C))
        if not (is_heap_ptr(data) and 0 < cnt <= max(cap, cnt) <= max_items):
            return out
        ptrs = struct.unpack("<%dQ" % cnt, p.read(data, cnt * 8))
    except (OSError, ValueError, TypeError, struct.error):
        return out
    for op in ptrs:
        if not is_heap_ptr(op):
            continue
        try:
            h_raw = int(p.u64(op + op_handle_off) or 0)
            okey = read_str(p, op + op_key_off)
            oname = read_str(p, op + op_name_off)
            try:
                owner_tid = int(p.i32(op + op_owner_off))
            except (OSError, ValueError, TypeError):
                owner_tid = default_owner_tid
        except (OSError, ValueError, TypeError):
            continue
        out.append({
            "ptr": hex(int(op)),
            "handle": unpack_handle(h_raw),
            "packed_handle": h_raw,
            "handle_hex": hex(h_raw),
            "key": okey or None,
            "name": oname or okey or None,
            "owner_tag_id": owner_tid,
        })
    return out


def _read_u64_set(p: Any, base_addr: int, arr_off: int, is_heap_ptr: Callable[[int], bool]) -> Set[int]:
    try:
        data = int(p.u64(base_addr + arr_off) or 0)
        cap = int(p.i32(base_addr + arr_off + 8))
        cnt = int(p.i32(base_addr + arr_off + 0x0C))
        if not (is_heap_ptr(data) and 0 < cnt <= max(cap, cnt) <= 128):
            return set()
        return set(struct.unpack("<%dQ" % cnt, p.read(data, cnt * 8)))
    except (OSError, ValueError, TypeError, struct.error):
        return set()


def _has_network_from_owner(
    p: Any,
    entry_ptr: int,
    net_off: int,
    owner_tid: int,
    is_heap_ptr: Callable[[int], bool],
) -> bool:
    try:
        data = int(p.u64(entry_ptr + net_off) or 0)
        cap = int(p.i32(entry_ptr + net_off + 8))
        cnt = int(p.i32(entry_ptr + net_off + 0x0C))
        if not (is_heap_ptr(data) and 0 < cnt <= max(cap, cnt) <= 128):
            return False
        ptrs = struct.unpack("<%dQ" % cnt, p.read(data, cnt * 8))
    except (OSError, ValueError, TypeError, struct.error):
        return False
    for np in ptrs:
        if not is_heap_ptr(np):
            continue
        try:
            if int(p.i32(np + 0x08)) == owner_tid:
                return True
        except (OSError, ValueError, TypeError):
            continue
    return False


def _build_tag_id_map(g: Any) -> Dict[int, str]:
    """优先使用引擎原始 0-based `g._tags` 构造 `tag_id -> TAG` 映射，避免空槽过滤导致错位。"""
    if hasattr(g, "_load_tags") and callable(g._load_tags):
        try:
            g._load_tags()
        except (OSError, ValueError, TypeError, AttributeError):
            pass
    raw_internal = getattr(g, "_tags", None)
    if isinstance(raw_internal, (list, tuple)) and raw_internal:
        return {
            idx: str(t)
            for idx, t in enumerate(raw_internal)
            if t and str(t) != "---"
        }
    raw_tags = g.tags() if hasattr(g, "tags") else ()
    if isinstance(raw_tags, list):
        return {idx + 1: str(t) for idx, t in enumerate(raw_tags) if t}
    if isinstance(raw_tags, dict):
        return {int(v): str(k) for k, v in raw_tags.items() if isinstance(v, int)}
    return {}


def annotate_operative_missions(
    g: Any,
    owner_tid: int,
    operatives: List[Dict[str, Any]],
    *,
    gs_rva: int,
    opmgr_off: int,
    countries_off: int,
    net_off: int,
    ci_off: int,
    foreign_off: int,
    is_heap_ptr: Callable[[int], bool],
) -> None:
    """只读扫描 CGameState+opmgr_off，为每名在役特工标注当前任务与目标国家。"""
    if not operatives:
        return
    want = {int(o["packed_handle"]) for o in operatives if o.get("packed_handle")}
    if not want:
        return
    p = g.p
    tag_map: Dict[int, str] = {}
    try:
        gs = int(p.u64(p.base + gs_rva) or 0)
        op_mgr = int(p.u64(gs + opmgr_off) or 0) if is_heap_ptr(gs) else 0
        arr_ptr = int(p.u64(op_mgr + countries_off) or 0) if is_heap_ptr(op_mgr) else 0
        cnt = int(p.i32(op_mgr + countries_off + 0x0C)) if is_heap_ptr(op_mgr) else 0
        if not (is_heap_ptr(arr_ptr) and 0 < cnt <= 1024):
            return
        ptrs = struct.unpack("<%dQ" % cnt, p.read(arr_ptr, cnt * 8))
        tag_map = _build_tag_id_map(g)
    except (OSError, ValueError, TypeError, struct.error):
        return

    found: Dict[int, Dict[str, Any]] = {}
    for tid, entry in enumerate(ptrs):
        if len(found) >= len(want) or not is_heap_ptr(entry):
            continue
        ci_hits = want & _read_u64_set(p, entry, ci_off, is_heap_ptr)
        for h in ci_hits:
            found[h] = {
                "mission": "counter_intelligence",
                "mission_target_tag_id": tid,
                "mission_target_tag": tag_map.get(tid),
                "has_intel_network": False,
            }
        fg_hits = (want - set(found)) & _read_u64_set(p, entry, foreign_off, is_heap_ptr)
        if fg_hits:
            has_net = _has_network_from_owner(p, entry, net_off, owner_tid, is_heap_ptr)
            for h in fg_hits:
                found[h] = {
                    "mission": "foreign_mission",
                    "mission_target_tag_id": tid,
                    "mission_target_tag": tag_map.get(tid),
                    "has_intel_network": has_net,
                }

    for o in operatives:
        meta = found.get(int(o.get("packed_handle") or 0))
        if meta is not None:
            o.update(meta)
        else:
            o["mission"] = "idle"
            o["mission_target_tag_id"] = None
            o["mission_target_tag"] = None
            o["has_intel_network"] = False

