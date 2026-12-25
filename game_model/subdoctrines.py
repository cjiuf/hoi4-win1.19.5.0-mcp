# -*- coding: utf-8 -*-
"""1.19.5 子学说（Subdoctrine）与精通（Mastery）L1 纯净组合服务。

全部结构体偏移与命令虚表均收口于 `engine_abi/spec/abi_spec.json` 与 `defaults_1.19.5.0.json`，
零 `calling/` 依赖、零裸 RVA：
  - `CCountryDoctrineStatus + DOC_ACTIVE_ARR (0x10)` -> `SActiveGrandDoctrine`（`stride=0x50`）
    * `+0x08`: `CDoctrineFolder*`（`CUnlockSubDoctrineCommand + 0x28` 匹配目标，`0x1465220`）
    * `+0x10`: `CGrandDoctrineTemplate*`（`+0x28` 为 `GRAND_DOCTRINE_*` 键名）
    * `+0x18`: `CPdxArray<CTrackStatus>`（`stride=0x60`）
  - `CTrackStatus`：
    * `+0x08`: `CSubDoctrineTemplate*`（空槽为 0；`+0x28` 为 `SUBDOCTRINE_*` 键名）
    * `+0x10`: `i32` 节点/标志
    * `+0x18`: `i64 fixed(1e5)` 当前子学说精通 `mastery`
    * `+0x20`: `i64 fixed(1e5)` 轨道暂存精通 `pooled_mastery`
    * `+0x28`: `i64 fixed(1e5)` 第三精通值
    * `+0x30`: `CPdxArray<...>` 已解锁里程碑数组
  - `CSubDoctrineTemplate`（`vt RVA=0x27972A0`）：
    * `+0x08`: `i32 token_id`
    * `+0x20`: `i32 cost_xp`（实测 `100`）
    * `+0x24`: `i32 service_type`（`1=land, 2=navy, 3=air`）
    * `+0x28`: MSVC `std::string key` (`SUBDOCTRINE_*`)
  - `CUnlockSubDoctrineCommand`（`vt=0x2AAA960`, `size=0x40`, `can=0x1B10530`, `exec=0x1B10140`）：
    * `+0x28`: `CDoctrineFolder*`（来自 `SActiveGrandDoctrine+0x08`，严禁传 `+0x10`）
    * `+0x30`: `CSubDoctrineTemplate*`
    * `+0x38`: `i32 track_index (0..3)`
    * `+0x3C`: `i32 tag_id`
"""
from __future__ import annotations

import struct
from typing import Any, Dict, List, Optional, Tuple

from engine_abi.command import dispatch_command

from ._abi_offsets import build_base_init_bytes, load_scalars, read_stdstring_safe, resolve_command_spec, resolve_country

_SERVICE_NAMES = {0: "land", 1: "navy", 2: "air", 3: "special_forces"}
_SERVICE_BY_NAME = {v: k for k, v in _SERVICE_NAMES.items()}
_SERVICE_TYPE_ENUM = {1: "land", 2: "navy", 3: "air", 4: "special_forces"}
_SUBDOC_CACHE: Dict[Tuple[int, int], Dict[str, Dict[str, Any]]] = {}


def clear_subdoctrine_cache() -> None:
    """清空子学说模板指针缓存（供会话重建/读档复位调用）。"""
    _SUBDOC_CACHE.clear()


def _bind_cache_to_session(g: Any) -> None:
    """若存在 `game.session`（SessionState），登记 `_SUBDOC_CACHE` 以便跨读档自动清理。"""
    sess = getattr(g, "session", None)
    reg = getattr(sess, "register_cache", None) if sess is not None else None
    if callable(reg):
        reg("subdoctrine_templates", _SUBDOC_CACHE)


def _heap_ptr(addr: int) -> bool:
    return 0x10000 < int(addr or 0) < 0x7F0000000000


def _doctrine_entry(g: Any, tag: Optional[str] = None) -> Tuple[int, str, int, Dict[str, int]]:
    co, eff_tag = resolve_country(g, tag)
    p = g.p
    sc = load_scalars(g)
    gs = int(p.u64(p.base + int(sc["G_GAMESTATE"])) or 0)
    mgr = int(p.u64(gs + int(sc["GS_DOCTRINE_MGR"])) or 0)
    base = int(p.u64(mgr + int(sc["DOC_MGR_BASE"])) or 0)
    cnt = int(p.i32(mgr + int(sc["DOC_MGR_COUNT"])) or 0)
    tag_id = int(co.tag_id)
    if not (_heap_ptr(base) and 0 <= tag_id < cnt):
        raise RuntimeError(f"无法定位 {eff_tag} 的 CCountryDoctrineStatus (tag_id={tag_id}, cnt={cnt})")
    return base + tag_id * int(sc["DOC_ENTRY_STRIDE"]), eff_tag, tag_id, sc


def _read_holders(p: Any, entry: int, sc: Dict[str, int]) -> List[Dict[str, Any]]:
    arr_data = int(p.u64(entry + int(sc["DOC_ACTIVE_ARR"])) or 0)
    arr_cnt = int(p.i32(entry + int(sc["DOC_ACTIVE_COUNT"])) or 0)
    h_stride = int(sc["DOC_ACTIVE_STRIDE"])
    t_off = int(sc.get("DOC_HOLDER_TRACKS_ARR", 0x18))
    t_stride = int(sc.get("DOC_TRACK_STRIDE", 0x60))
    sub_off = int(sc.get("DOC_TRACK_SUB_TPL", 0x08))
    m_off = int(sc.get("DOC_TRACK_MASTERY", 0x18))
    pm_off = int(sc.get("DOC_TRACK_POOLED_MASTERY", 0x20))
    tm_off = int(sc.get("DOC_TRACK_THIRD_MASTERY", 0x28))
    rw_off = int(sc.get("DOC_TRACK_REWARDS_ARR", 0x30))
    sub_key_off = int(sc.get("DOC_SUB_KEY", 0x28))
    gd_key_off = int(sc.get("DOC_TPL_KEY", 0x28))
    folder_off = int(sc.get("DOC_HOLDER_FOLDER_PTR", 0x08))
    gd_off = int(sc["DOC_ACTIVE_TPL"])

    holders: List[Dict[str, Any]] = []
    if not (_heap_ptr(arr_data) and 0 < arr_cnt <= 8):
        return holders
    for i in range(arr_cnt):
        hp = arr_data + i * h_stride
        folder_ptr = int(p.u64(hp + folder_off) or 0)
        gd_tpl = int(p.u64(hp + gd_off) or 0)
        gd_key = read_stdstring_safe(p, gd_tpl + gd_key_off) if _heap_ptr(gd_tpl) else ""
        t_data, _t_cap, t_cnt = struct.unpack("<Qii", p.read(hp + t_off, 16))
        tracks: List[Dict[str, Any]] = []
        if _heap_ptr(t_data) and 0 < t_cnt <= 16:
            for ti in range(t_cnt):
                tp = t_data + ti * t_stride
                sub_tpl = int(p.u64(tp + sub_off) or 0)
                sub_key = read_stdstring_safe(p, sub_tpl + sub_key_off) if _heap_ptr(sub_tpl) else ""
                m_val = int(p.i64(tp + m_off) or 0) / 100000.0
                pm_val = int(p.i64(tp + pm_off) or 0) / 100000.0
                tm_val = int(p.i64(tp + tm_off) or 0) / 100000.0
                rw_cnt = int(p.i32(tp + rw_off + 0x0C) or 0)
                tracks.append({
                    "track_index": ti,
                    "subdoctrine": sub_key or None,
                    "subdoctrine_ptr": hex(sub_tpl) if _heap_ptr(sub_tpl) else None,
                    "mastery": round(m_val, 2),
                    "pooled_mastery": round(pm_val, 2),
                    "third_mastery": round(tm_val, 2),
                    "unlocked_milestones": rw_cnt,
                })
        holders.append({
            "service": _SERVICE_NAMES.get(i, f"slot_{i}"),
            "service_index": i,
            "folder_ptr": hex(folder_ptr) if _heap_ptr(folder_ptr) else None,
            "grand_doctrine_ptr": hex(gd_tpl) if _heap_ptr(gd_tpl) else None,
            "grand_doctrine": gd_key or None,
            "tracks": tracks,
        })
    return holders


def subdoctrine_status(g: Any, tag: Optional[str] = None) -> Dict[str, Any]:
    """0 注入读取本国全部军种轨道的子学说与精通值。"""
    if getattr(g, "p", None) is None:
        return {"ok": False, "error": "no process handle", "services": []}
    entry, eff_tag, tag_id, sc = _doctrine_entry(g, tag)
    holders = _read_holders(g.p, entry, sc)
    return {"ok": True, "tag": eff_tag, "tag_id": tag_id, "entry_ptr": hex(entry), "services": holders}


def scan_subdoctrine_templates(
    g: Any,
    force_refresh: bool = False,
    tag: Optional[str] = None,
) -> Dict[str, Dict[str, Any]]:
    """按虚表 `DOC_VT_SUB_TEMPLATE` 扫描全部 `SUBDOCTRINE_*` 模板（按 PID 缓存）。"""
    _bind_cache_to_session(g)
    p = g.p
    sc = load_scalars(g)
    pid = int(getattr(p, "pid", 0) or 0)
    base_va = int(getattr(p, "base", 0) or 0)
    ck = (pid, base_va)
    if not force_refresh and ck in _SUBDOC_CACHE and _SUBDOC_CACHE[ck]:
        return dict(_SUBDOC_CACHE[ck])

    vt_rva = int(sc.get("DOC_VT_SUB_TEMPLATE") or 0)
    if vt_rva <= 0:
        return {}
    vt_va = base_va + vt_rva
    needle = struct.pack("<Q", vt_va)
    key_off = int(sc.get("DOC_SUB_KEY", 0x28))
    cost_off = int(sc.get("DOC_SUB_COST_XP", 0x20))
    svc_off = int(sc.get("DOC_SUB_SERVICE", 0x24))
    tok_off = 0x08

    # 若目标国家已有已解锁子学说，优先围绕其地址 ±64MB 快速扫描，扫不到再扩至全堆
    entry, _t, _tid, _ = _doctrine_entry(g, tag)
    holders = _read_holders(p, entry, sc)
    anchor = 0
    for h in holders:
        for tr in h["tracks"]:
            if tr.get("subdoctrine_ptr"):
                anchor = int(tr["subdoctrine_ptr"], 16)
                break
        if anchor:
            break

    def _do_scan(lo: Optional[int], hi: Optional[int]) -> Dict[str, Dict[str, Any]]:
        found: Dict[str, Dict[str, Any]] = {}
        for m in p.regions(writable=True):
            a = m["start"] if lo is None else max(lo, m["start"])
            b = m["end"] if hi is None else min(hi, m["end"])
            if a >= b:
                continue
            cur = a
            while cur < b:
                n = min(4 << 20, b - cur)
                buf = p.try_read(cur, n)
                if buf:
                    idx = 0
                    while True:
                        idx = buf.find(needle, idx)
                        if idx < 0:
                            break
                        sp = cur + idx
                        key = read_stdstring_safe(p, sp + key_off)
                        if key.startswith("SUBDOCTRINE_"):
                            svc_id = int(p.i32(sp + svc_off) or 0)
                            found[key] = {
                                "key": key,
                                "ptr": hex(sp),
                                "token_id": int(p.i32(sp + tok_off) or 0),
                                "cost_xp": int(p.i32(sp + cost_off) or 0),
                                "service_id": svc_id,
                                "service": _SERVICE_TYPE_ENUM.get(svc_id, "unknown"),
                            }
                        idx += 8
                cur += n
        return found

    found = _do_scan(max(0x10000, anchor - 0x4000000), anchor + 0x4000000) if anchor else {}
    if len(found) < 40:
        found = _do_scan(None, None)
    if found:
        _SUBDOC_CACHE[ck] = dict(found)
    return found


def list_subdoctrines(g: Any, service: Optional[str] = None, tag: Optional[str] = None) -> Dict[str, Any]:
    """列出可用 `SUBDOCTRINE_*` 模板（可按 `land`/`navy`/`air` 过滤）。"""
    all_subs = scan_subdoctrine_templates(g, tag=tag)
    want = str(service).strip().lower() if service else None
    items = [v for v in all_subs.values() if not want or v.get("service") == want]
    items.sort(key=lambda x: (x.get("service") or "", x["key"]))
    return {"ok": True, "count": len(items), "subdoctrines": items}


def unlock_subdoctrine(
    g: Any,
    service: Any,
    track_index: int,
    subdoctrine_key: str,
    tag: Optional[str] = None,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """合规解锁指定军种轨道的子学说（`CUnlockSubDoctrineCommand`）。"""
    svc_key = str(service).strip().lower()
    svc_idx = _SERVICE_BY_NAME.get(svc_key, int(service) if str(service).isdigit() else -1)
    if svc_idx < 0:
        return {"ok": False, "error": f"无效军种: {service!r}（可选 land/navy/air/special_forces）"}

    entry, eff_tag, tag_id, sc = _doctrine_entry(g, tag)
    holders = _read_holders(g.p, entry, sc)
    if not (0 <= svc_idx < len(holders)):
        return {"ok": False, "error": f"军种槽越界: {svc_idx}"}
    holder = holders[svc_idx]
    # CRITICAL: CUnlockSubDoctrineCommand+0x28 必须传 SActiveGrandDoctrine+0x08（folder_ptr），
    # 误传 +0x10（grand_doctrine_ptr）会导致 0x1465220 返回 NULL 并在 CanExecute 0x1B1078A 崩溃！
    folder_ptr = int(holder["folder_ptr"], 16) if holder.get("folder_ptr") else 0
    if not _heap_ptr(folder_ptr):
        return {"ok": False, "error": f"{eff_tag} 的 {holder['service']} 缺少有效 folder_ptr (+0x08)"}
    ti = int(track_index)
    if not (0 <= ti < len(holder["tracks"])):
        return {"ok": False, "error": f"轨道索引越界: {ti}（0..{len(holder['tracks']) - 1}）"}

    subs = scan_subdoctrine_templates(g, tag=eff_tag)
    want_key = str(subdoctrine_key).strip()
    sub_rec = subs.get(want_key) or subs.get(want_key.upper())
    if not sub_rec:
        return {"ok": False, "error": f"未知子学说: {subdoctrine_key!r}"}
    sub_ptr = int(sub_rec["ptr"], 16)
    if not _heap_ptr(sub_ptr):
        return {"ok": False, "error": f"子学说指针无效: {sub_rec['key']}"}

    spec = resolve_command_spec(g, "CUnlockSubDoctrineCommand", "DOC_UNLOCK_SUB", scalars=sc)
    fields = ((0x28, "<Q", folder_ptr), (0x30, "<Q", sub_ptr), (0x38, "<i", ti), (0x3C, "<i", tag_id))
    if dry_run:
        return dispatch_command(
            g, spec, field_writes=fields, dry_run=True,
            extra_meta={
                "tag": eff_tag, "service": holder["service"], "track_index": ti,
                "subdoctrine": sub_rec["key"], "cost_xp": sub_rec["cost_xp"],
            },
        )

    res = dispatch_command(
        g, spec, field_writes=fields, base_init=build_base_init_bytes(spec.size), backend=backend,
    )
    after_holders = _read_holders(g.p, entry, sc)
    after_sub = None
    if 0 <= svc_idx < len(after_holders):
        trks = after_holders[svc_idx].get("tracks") or []
        if 0 <= ti < len(trks):
            after_sub = trks[ti].get("subdoctrine")
    matched = after_sub == sub_rec["key"]
    res.update(
        tag=eff_tag, service=holder["service"], track_index=ti,
        subdoctrine=sub_rec["key"], after_subdoctrine=after_sub, readback_match=matched,
    )
    if res.get("ok") and not matched:
        res["ok"] = False
        res["error"] = "CUnlockSubDoctrineCommand readback mismatch"
    return res
