# -*- coding: utf-8 -*-
"""军工/船坞产线 MIO 制造机构挂载服务（CSetIndustrialManufacturerCommand，L1 独立组合模块）。

PE 1.19.5.0 反汇编（`can=0x1A32C00`, `exec=0x1A31F80 -> CProductionLine::SetManufacturer 0x19C4A10`）
与活档实证：`CMilitaryProductionLine` 与 `CNavalProductionLine` 共享基类 `CProductionLine+0x90` MIO 句柄：
  - `CProductionStatus + MIO_PS_MIL_LINES (0x58)` -> `CPdxArray<CProductionLine*>`
  - `CProductionLine + MIO_LINE_HANDLE (0x08)` -> `u64 handle {56, id}`
  - `CProductionLine + MIO_LINE_ORG_HANDLE (0x90)` -> `u64 MIO handle {79, id}`（0=未分配）
  - `CSetIndustrialManufacturerCommand`（`vt=0x2A9C430`, `size=0x40`）：
    * `+0x28` `i32 tag_id`，`+0x2C` `u64` 产线句柄，`+0x34` `u64` MIO 句柄（`0` 表示解除分配）
"""
from __future__ import annotations

import struct
from typing import Any, Dict, List, Optional, Tuple

from engine_abi.command import dispatch_command

from ._abi_offsets import build_base_init_bytes, load_scalars, resolve_command_spec, resolve_country
from ._mio_meta import pack_handle_u64, parse_handle
from .mio import list_mios


def _unpack(h: int) -> List[int]:
    v = int(h or 0)
    return [v & 0xFFFFFFFF, (v >> 32) & 0xFFFFFFFF]


def _pack(h: Any) -> Optional[int]:
    if h is None or h == 0 or h == "":
        return 0
    if isinstance(h, bool):
        return None
    parsed = parse_handle(h)
    if parsed is not None:
        return pack_handle_u64(parsed)
    if isinstance(h, int) and h >= 0:
        return h
    return None


def _classify_line(p: Any, lp: int, sc: Dict[str, int]) -> Optional[str]:
    base = int(getattr(p, "base", 0) or 0)
    if not base:
        return None
    vt = int(p.u64(lp) or 0)
    mil_vt = sc.get("VT_MIL_LINE")
    nav_vt = sc.get("VT_NAV_LINE")
    if mil_vt and vt == base + int(mil_vt):
        return "CMilitaryProductionLine"
    if nav_vt and vt == base + int(nav_vt):
        return "CNavalProductionLine"
    return None


def _read_prod_line_ptrs(g: Any, co_ptr: int, sc: Dict[str, int]) -> List[int]:
    p = g.p
    ps = int(p.u64(co_ptr + int(sc["CO_PRODUCTION_STATUS"])) or 0)
    if ps <= 0x10000:
        return []
    data, cap, cnt = struct.unpack("<Qii", p.read(ps + int(sc.get("MIO_PS_MIL_LINES", 0x58)), 16))
    if not (data > 0x10000 and 0 < cnt <= max(cap, cnt) <= 256):
        return []
    return list(struct.unpack(f"<{cnt}Q", p.read(data, cnt * 8)))


def _resolve_mio_handle(g: Any, spec: Any, tag: Optional[str]) -> Tuple[Optional[int], Optional[str]]:
    if spec is None or spec == 0 or (isinstance(spec, str) and spec.strip().lower() in ("", "none", "clear")):
        return 0, None
    parsed = parse_handle(spec)
    if parsed is not None:
        return pack_handle_u64(parsed), f"{parsed[0]}:{parsed[1]}"
    if isinstance(spec, int) and not isinstance(spec, bool) and spec > 0:
        return spec, str(spec)
    if not isinstance(spec, str):
        return None, None
    want = spec.strip().lower()
    ms = list_mios(g, tag, include_traits=False, include_policies=False)
    rows = ms.get("mios") or ms.get("organisations") or []
    for m in rows:
        if str(m.get("key") or "").lower() == want or str(m.get("name") or "").lower() == want:
            mh = _pack(m.get("handle"))
            if mh:
                return mh, m.get("key")
    hits = [
        m for m in rows
        if want in str(m.get("key") or "").lower() or want in str(m.get("name") or "").lower()
    ]
    if len(hits) == 1:
        mh = _pack(hits[0].get("handle"))
        if mh:
            return mh, hits[0].get("key")
    return None, None


def _resolve_line_ptr(
    g: Any,
    line: Any,
    ptrs: List[int],
    h_off: int,
    eff_tag: str,
) -> Tuple[int, Optional[str]]:
    if isinstance(line, bool):
        return 0, None
    if isinstance(line, int) and 0 <= line < len(ptrs):
        return ptrs[line], None
    if isinstance(line, str) and line.strip().isdigit() and 0 <= int(line.strip()) < len(ptrs):
        return ptrs[int(line.strip())], None
    parsed_h = parse_handle(line)
    if parsed_h is not None:
        want_h = pack_handle_u64(parsed_h)
        return next((x for x in ptrs if int(g.p.u64(x + h_off) or 0) == want_h), 0), None
    if isinstance(line, str):
        want_eq = line.strip().lower()
        hits: List[Tuple[int, int]] = []
        for row in (g.production_lines(eff_tag) or []):
            if not isinstance(row, dict):
                continue
            idx = row.get("index")
            if not (isinstance(idx, int) and 0 <= idx < len(ptrs)):
                continue
            if str(row.get("equipment") or "").lower() == want_eq or str(row.get("variant_name") or "").lower() == want_eq:
                hits.append((idx, ptrs[idx]))
        if len(hits) == 1:
            return hits[0][1], None
        if len(hits) > 1:
            hit_idxs = [i for i, _ in hits[:8]]
            return 0, f"产线 {line!r} 匹配不唯一（命中索引 {hit_idxs}），请改用索引或句柄（如 '56:id'）"
    return 0, None


def list_production_manufacturers(g: Any, tag: Optional[str] = None) -> Dict[str, Any]:
    """0 注入读取本国全部军工/船坞产线及其当前挂载的 MIO 句柄/键名。"""
    co, eff_tag = resolve_country(g, tag)
    sc = load_scalars(g)
    h_off = int(sc.get("MIO_LINE_HANDLE", 0x08))
    m_off = int(sc.get("MIO_LINE_ORG_HANDLE", 0x90))
    ptrs = _read_prod_line_ptrs(g, co.ptr, sc)

    mio_by_h: Dict[int, str] = {}
    ms = list_mios(g, eff_tag, include_traits=False, include_policies=False)
    for m in (ms.get("mios") or ms.get("organisations") or []):
        mh = _pack(m.get("handle"))
        if mh:
            mio_by_h[mh] = str(m.get("key") or "")

    pl_meta = {l.get("index"): l for l in (g.production_lines(eff_tag) or []) if isinstance(l, dict)}
    lines: List[Dict[str, Any]] = []
    for idx, lp in enumerate(ptrs):
        lh = int(g.p.u64(lp + h_off) or 0)
        mh = int(g.p.u64(lp + m_off) or 0)
        meta = pl_meta.get(idx) or {}
        line_cls = meta.get("class") or _classify_line(g.p, lp, sc)
        lines.append({
            "index": idx,
            "ptr": hex(lp),
            "class": line_cls,
            "handle": _unpack(lh),
            "handle_str": "%d:%d" % (lh & 0xFFFFFFFF, (lh >> 32) & 0xFFFFFFFF),
            "equipment": meta.get("equipment"),
            "variant_name": meta.get("variant_name"),
            "factories": meta.get("factories"),
            "mio_handle": _unpack(mh) if mh else None,
            "mio_key": mio_by_h.get(mh) if mh else None,
        })
    return {"ok": True, "tag": eff_tag, "count": len(lines), "lines": lines}


def set_production_manufacturer(
    g: Any,
    line: Any,
    mio: Any,
    tag: Optional[str] = None,
    dry_run: bool = False,
    backend: Any = None,
) -> Dict[str, Any]:
    """为指定产线（索引 / `'56:id'` 或 `[56,id]` 句柄 / 装备键名）分配或清除 MIO 制造机构。"""
    co, eff_tag = resolve_country(g, tag)
    sc = load_scalars(g)
    h_off = int(sc.get("MIO_LINE_HANDLE", 0x08))
    m_off = int(sc.get("MIO_LINE_ORG_HANDLE", 0x90))
    ptrs = _read_prod_line_ptrs(g, co.ptr, sc)

    lp, line_err = _resolve_line_ptr(g, line, ptrs, h_off, eff_tag)
    if not lp:
        return {"ok": False, "error": line_err or f"未找到军工/船坞产线: {line!r}"}

    mio_h, mio_key = _resolve_mio_handle(g, mio, eff_tag)
    if mio_h is None:
        return {"ok": False, "error": f"无效的 MIO: {mio!r}"}

    line_h = int(g.p.u64(lp + h_off) or 0)
    before_h = int(g.p.u64(lp + m_off) or 0)
    spec = resolve_command_spec(g, "CSetIndustrialManufacturerCommand", "MIO_SET_MANUFACTURER", scalars=sc)
    fields = ((0x28, "<i", int(co.tag_id)), (0x2C, "<Q", line_h), (0x34, "<Q", mio_h))
    if dry_run:
        return dispatch_command(
            g, spec, field_writes=fields, dry_run=True,
            extra_meta={
                "tag": eff_tag, "line_handle": _unpack(line_h),
                "before_mio_handle": _unpack(before_h) if before_h else None,
                "requested_mio_handle": _unpack(mio_h) if mio_h else None,
                "requested_mio_key": mio_key,
            },
        )

    res = dispatch_command(
        g, spec, field_writes=fields, base_init=build_base_init_bytes(spec.size), backend=backend,
    )
    after_h = int(g.p.u64(lp + m_off) or 0)
    matched = after_h == mio_h
    res.update(
        tag=eff_tag, line_handle=_unpack(line_h),
        before_mio_handle=_unpack(before_h) if before_h else None,
        after_mio_handle=_unpack(after_h) if after_h else None,
        mio_key=mio_key, readback_match=matched,
    )
    if res.get("ok") and not matched:
        res["ok"] = False
        res["error"] = "CSetIndustrialManufacturerCommand readback mismatch"
    return res
