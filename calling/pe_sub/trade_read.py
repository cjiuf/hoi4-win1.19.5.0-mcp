"""Windows PE 1.19.5.0 资源贸易账本只读扫描、卖方推荐与战略资源指针收集模块。"""
from __future__ import annotations

import struct

import offsets_win as _OW

COUNTRY_RESOURCES = _OW.CO_RESOURCES
TRADE_BOOK = _OW.TRADE_BOOK
TRADE_BOOK_CAP = _OW.TRADE_BOOK_CAP
TRADE_BOOK_SIZE = _OW.TRADE_BOOK_SIZE
SLOT_STRIDE = _OW.TRADE_SLOT_STRIDE
EX_PARTNER = _OW.TRADE_EX_PARTNER
EX_RESOURCE = _OW.TRADE_EX_RESOURCE
EX_AMOUNT = _OW.TRADE_EX_AMOUNT
EX_SIZE = _OW.TRADE_EX_SIZE
RES_INDEX = _OW.TRADE_RES_INDEX
FIXED = 100000.0

RESOURCE_NAMES = ["oil", "aluminium", "rubber", "tungsten", "steel", "chromium", "coal"]

RES_ALIASES = {
    "oil": "oil",
    "aluminium": "aluminium",
    "aluminum": "aluminium",
    "rubber": "rubber",
    "tungsten": "tungsten",
    "steel": "steel",
    "chromium": "chromium",
    "coal": "coal",
}

COMMON_EXPORTERS = {
    "oil": ("ROM", "SOV", "VEN", "USA", "IRQ", "PER", "MEX", "INS"),
    "rubber": ("INS", "MAL", "SIA", "BRA", "ENG", "FRA"),
    "tungsten": ("POR", "SWE", "SOV", "USA", "CHI"),
    "steel": ("SWE", "FRA", "USA", "SOV", "ENG", "GER"),
    "aluminium": ("FRA", "HUN", "YUG", "USA", "SOV", "NOR"),
    "chromium": ("TUR", "SOV", "SAF", "CUB", "YUG", "GRE"),
    "coal": ("GER", "ENG", "USA", "SOV", "POL"),
}


def resource_name(slot: int) -> str:
    """1-based 贸易账本槽位转为资源键名（越界返回空串）。"""
    return RESOURCE_NAMES[slot - 1] if 1 <= slot <= len(RESOURCE_NAMES) else ""


def book_of(p, country_ptr: int):
    """读取单个国家的出口贸易账本头 `(res_ptr, outer_data, outer_size)`。"""
    try:
        res = p.u64(country_ptr + COUNTRY_RESOURCES)
        if not res:
            return None
        outer = p.u64(res + TRADE_BOOK)
        size = p.u32(res + TRADE_BOOK_SIZE)
        if not outer or not (0 < size <= 32):
            return None
        return res, outer, size
    except Exception:
        return None


def entries_of(p, country_ptr: int) -> list:
    """读取国家出口账本条目列表 `[(resource_index, partner_tag_id, amount_units, exchange_ptr), ...]`。"""
    b = book_of(p, country_ptr)
    if not b:
        return []
    _res, outer, size = b
    try:
        head = p.read(outer, size * SLOT_STRIDE)
    except Exception:
        return []
    out = []
    for i in range(size):
        base = i * SLOT_STRIDE
        data = struct.unpack_from("<Q", head, base)[0]
        n = struct.unpack_from("<i", head, base + 0x0C)[0]
        if not data or not (0 < n < 512):
            continue
        try:
            blk = p.read(data, n * 8)
        except Exception:
            continue
        for k in range(n):
            e = struct.unpack_from("<Q", blk, k * 8)[0]
            if not e or e < 0x10000000000:
                continue
            try:
                row = p.read(e + EX_PARTNER, 0x18)
            except Exception:
                continue
            partner = struct.unpack_from("<I", row, 0)[0]
            amount = struct.unpack_from("<I", row, EX_AMOUNT - EX_PARTNER)[0]
            out.append((i, partner, amount / FIXED, e))
    return out


def tag_id_map(g) -> dict:
    """构造 `{CCountryTag id (u32): 'GER'}` 全图映射。"""
    m = {}
    for t in g.tags():
        try:
            m[g._c(t).tag_id] = t
        except Exception:
            continue
    return m


def country_trades(g, tag=None, with_imports=True) -> dict:
    """读取指定国家的出口账本与（通过全图出口反推的）进口账本。"""
    c, p = g._c(tag), g.p
    ids, me = tag_id_map(g), c.tag_id
    exports = [
        {
            "resource": resource_name(ridx), "resource_index": ridx,
            "to": ids.get(partner, "#%d" % partner), "to_tag_id": partner,
            "amount": round(amount, 2),
        }
        for ridx, partner, amount, _e in entries_of(p, c.ptr)
    ]
    imports, scanned = [], 0
    if with_imports:
        for t in g.tags():
            try:
                other = g._c(t)
            except Exception:
                continue
            if other.tag_id == me:
                continue
            scanned += 1
            try:
                for ridx, partner, amount, _e in entries_of(p, other.ptr):
                    if partner == me:
                        imports.append({
                            "resource": resource_name(ridx), "resource_index": ridx,
                            "from": t, "from_tag_id": other.tag_id,
                            "amount": round(amount, 2),
                        })
            except Exception:
                continue
    return {"exports": exports, "imports": imports, "scanned_countries": scanned}


def world_trades(g) -> list:
    """扫描全球全部国家的出口记录。"""
    p, ids, rows = g.p, tag_id_map(g), []
    for t in g.tags():
        try:
            c = g._c(t)
        except Exception:
            continue
        for ridx, partner, amount, _e in entries_of(p, c.ptr):
            rows.append({
                "from": t, "to": ids.get(partner, "#%d" % partner),
                "to_tag_id": partner, "resource": resource_name(ridx),
                "resource_index": ridx, "amount": round(amount, 2),
            })
    return rows


def resources_domestic(g, tag):
    try:
        return g.resources(tag, include_trade=False) or {}
    except TypeError:
        return g.resources(tag) or {}


def suggest_exporters(g, resource="oil", importer_tag=None, limit=3) -> list:
    """纯只读推荐当前非敌对且有该资源出口能力/盈余的真实国家 TAG 列表。"""
    rkey = RES_ALIASES.get(str(resource or "").strip().lower())
    if not rkey:
        return []
    try:
        me = str(importer_tag or g.player_tag() or "").upper()
    except Exception:
        me = str(importer_tag or "").upper()
    try:
        import combat as _cb
        enemies = {str(x).upper() for x in (_cb.enemy_tags(g, me) or ())}
    except Exception:
        enemies = set()
    try:
        all_tags = {str(t).upper() for t in (g.tags() or ())}
    except Exception:
        all_tags = set()

    active_export_amt = {}
    try:
        trade_rows = world_trades(g) or ()
    except Exception:
        trade_rows = ()
    for row in trade_rows:
        if row.get("resource") != rkey:
            continue
        src = str(row.get("from") or "").upper()
        if src and src != me and src not in enemies:
            active_export_amt[src] = active_export_amt.get(src, 0.0) + float(row.get("amount") or 0.0)

    cands = set(active_export_amt.keys())
    for t in COMMON_EXPORTERS.get(rkey, ()):
        if t != me and t not in enemies and (not all_tags or t in all_tags):
            cands.add(t)

    scored = []
    for t in cands:
        try:
            surplus = float((resources_domestic(g, t) or {}).get(rkey) or 0.0)
        except Exception:
            surplus = 0.0
        exp_amt = float(active_export_amt.get(t) or 0.0)
        if surplus >= 4.0 or exp_amt >= 8.0:
            scored.append((surplus + exp_amt * 0.25, surplus, exp_amt, t))
    scored.sort(key=lambda x: (-x[0], x[3]))
    return [t for _s, _sur, _exp, t in scored[:max(1, int(limit))]]


def _collect_res_ptrs_from_books(g, p, out: dict) -> None:
    for t in g.tags():
        if len(out) >= len(RESOURCE_NAMES):
            break
        try:
            co = g._c(t)
        except Exception:
            continue
        for ridx, _partner, _amt, ex_ptr in entries_of(p, co.ptr):
            rname = resource_name(ridx)
            if not rname or rname in out:
                continue
            try:
                rp = p.u64(ex_ptr + EX_RESOURCE)
                if 0x10000000000 < rp < 0x7F0000000000 and p.i32(rp + RES_INDEX) == ridx and p.u8(rp + 0x10) != 0:
                    out[rname] = rp
            except Exception:
                continue


def _collect_res_ptrs_from_scan(g, p, out: dict) -> None:
    if len(out) >= len(RESOURCE_NAMES) or not hasattr(g, "win_scan_class"):
        return
    try:
        for rp in g.win_scan_class("CStrategicResource"):
            try:
                ridx = p.i32(rp + RES_INDEX)
                rname = resource_name(ridx)
                if rname and rname not in out and p.u8(rp + 0x10) != 0:
                    out[rname] = rp
            except Exception:
                continue
    except Exception as err:
        import diag as _diag
        _diag.warn("trade_win.resource_pointers.scan", err)


def collect_resource_pointers(g, cache: dict, force: bool = False) -> dict:
    """收集全 7 种 `{resource_name: CStrategicResource*}` 并按 pid 缓存。"""
    p = g.p
    pid = getattr(p, "pid", None)
    if not force and pid is not None and len(cache.get(pid) or {}) >= len(RESOURCE_NAMES):
        return dict(cache[pid])
    out = dict(cache.get(pid) or {}) if (not force and pid is not None) else {}
    _collect_res_ptrs_from_books(g, p, out)
    _collect_res_ptrs_from_scan(g, p, out)
    if pid is not None and out:
        cache[pid] = dict(out)
    return out
