"""编制编辑器兵种定义（CSubUnitDefinition*）读取与本国/全堆池扫描辅助模块。"""
from __future__ import annotations

import re
import struct
import sys

import session_state as _SS

_VALID_SUBUNIT_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{1,62}$")


def u64(b, o=0) -> int:
    return struct.unpack_from("<Q", b, o)[0]


def read_cstr(p, addr, n=48) -> str:
    try:
        return p.read(addr, n).split(b"\0")[0].decode("utf-8", "replace")
    except Exception:
        return ""


def is_valid_subunit_key(nm) -> bool:
    return bool(nm and _VALID_SUBUNIT_KEY_RE.match(nm))


def subunit_name(p, entry) -> str:
    """读取 Windows 1.19.5.0 MSVC std::string 布局的 CSubUnitDefinition 脚本键。"""
    try:
        n = u64(p.read(entry + 0x28, 8), 0)
        if not (0 < n < 64):
            return ""
        if n <= 15:
            s = p.read(entry + 0x18, n)
        else:
            q = u64(p.read(entry + 0x18, 8), 0)
            if q < 0x10000:
                return ""
            s = p.read(q, n)
        return s.decode("utf-8", "replace")
    except Exception:
        return ""


def batch_subunit_names_win(p, cands) -> list:
    """Windows 下通过 `fastmem.read_batch` 批量解码候选 CSubUnitDefinition 名称。"""
    import fastmem as _fm
    if not cands:
        return []
    hdrs = _fm.read_batch(p, [(c + 0x18, 24) for c in cands])
    if hdrs is None:
        return [subunit_name(p, c) for c in cands]

    names = [""] * len(cands)
    long_reqs = []
    for idx, raw in enumerate(hdrs):
        if not raw or len(raw) < 24:
            continue
        n = struct.unpack_from("<Q", raw, 16)[0]
        if not (0 < n < 64):
            continue
        if n <= 15:
            names[idx] = raw[:n].decode("utf-8", "replace")
        else:
            q = struct.unpack_from("<Q", raw, 0)[0]
            if q >= 0x10000:
                long_reqs.append((idx, q, n))

    if long_reqs:
        long_raws = _fm.read_batch(p, [(q, n) for _, q, n in long_reqs])
        if long_raws is not None:
            for (idx, _q, n), sraw in zip(long_reqs, long_raws):
                if sraw and len(sraw) == n:
                    names[idx] = sraw.decode("utf-8", "replace")
        else:
            for idx, _q, _n in long_reqs:
                names[idx] = subunit_name(p, cands[idx])
    return names


def _scan_pool_fastmem(p, needle: bytes, lo, hi):
    """优先使用 Rust fastmem 多核并行虚表扫描与批量名称解码；不可用时返回 None。"""
    try:
        import fastmem as _fm
        raw_regs = _fm.enum_regions(p, writable=True, heap_only=True, merge_adjacent=True)
        if raw_regs is None:
            return None
        sliced = []
        for start, end, _t in raw_regs:
            a = start if lo is None else max(lo, start)
            b = end if hi is None else min(hi, end)
            if a < b:
                sliced.append({"start": a, "end": b})
        if not sliced:
            return {}
        vt = struct.unpack("<Q", needle)[0]
        hits = _fm.scan_vptrs_flat(p, sliced, [vt], max_hits=500000, chunk_mb=4)
        if hits is None:
            return None
        if not hits:
            return {}
        names = batch_subunit_names_win(p, hits) if sys.platform == "win32" else [subunit_name(p, c) for c in hits]
        found = {}
        for cand, nm in zip(hits, names):
            if is_valid_subunit_key(nm) and nm not in found:
                found[nm] = cand
        return found
    except Exception:
        return None


def scan_pool_range(p, needle, lo=None, hi=None) -> dict:
    """按 vtable 字节模式扫描堆区中的 CSubUnitDefinition 实例，返回 {key: ptr}。"""
    if isinstance(needle, (bytes, bytearray)) and len(needle) == 8:
        fast = _scan_pool_fastmem(p, needle, lo, hi)
        if fast is not None:
            return fast

    found = {}
    for m in p.regions(writable=True):
        a = m["start"] if lo is None else max(lo, m["start"])
        b = m["end"] if hi is None else min(hi, m["end"])
        cur = a
        while cur < b:
            n = min(8 << 20, b - cur)
            try:
                buf = p.try_read(cur, n)
            except Exception:
                buf = None
            if buf:
                i = buf.find(needle, 0)
                while i >= 0:
                    cand = cur + i
                    nm = subunit_name(p, cand)
                    if is_valid_subunit_key(nm) and nm not in found:
                        found[nm] = cand
                    i = buf.find(needle, i + 8)
            cur += n
    return found


def _find_subunit_anchor(g, p):
    for t in g.division_templates(None):
        try:
            tp = int(t["ptr"], 16)
        except (KeyError, TypeError, ValueError):
            continue
        for off in (0x68, 0x88):
            try:
                data, _cap, size = struct.unpack("<Qii", p.read(tp + off, 16))
                if not (data > 0x10000 and 0 < size < 40):
                    continue
                sp = u64(p.read(data, 8), 0)
                if sp > 0x10000 and is_valid_subunit_key(subunit_name(p, sp)):
                    return sp
            except Exception:
                continue
    return None


def live_pool(g, live_cache: dict, scan_fn=scan_pool_range, max_span=0x10000000) -> dict:
    """重建当前进程的 {subunit_key: CSubUnitDefinition*} 映射并按 PID 缓存。"""
    _SS.sync(g)
    p = g.p
    cached = live_cache["by_name"]
    if live_cache["pid"] == p.pid and cached:
        k0 = next(iter(cached))
        if subunit_name(p, cached[k0]) == k0:
            return dict(cached)

    anchor = _find_subunit_anchor(g, p)
    if not anchor:
        return dict(cached)

    needle = struct.pack("<Q", u64(p.read(anchor, 8), 0))
    found = scan_fn(p, needle, lo=max(0x10000, anchor - max_span), hi=anchor + max_span)
    if len(found) < 140 or "logistics_company" not in found or "signal_company" not in found:
        full_found = scan_fn(p, needle, lo=None, hi=None)
        if len(full_found) > len(found):
            found = full_found
    if len(found) < len(cached):
        found.update({k: v for k, v in cached.items() if k not in found})
    live_cache["pid"] = p.pid
    live_cache["by_name"] = dict(found)
    return dict(found)


def country_subunit_pool(g, country_cache: dict, tag=None):
    """O(1) 读取当前国家已解锁且带本国科技加成的权威 CSubUnitDefinition* 池。"""
    _SS.sync(g)
    p = getattr(g, "p", None)
    if p is None or not hasattr(g, "_c"):
        return None
    try:
        co = g._c(tag)
        tag_u = str(getattr(co, "tag", None) or tag or "PLAYER").upper()
    except Exception:
        return None
    cache_key = (getattr(p, "pid", None), tag_u)
    cached = country_cache.get(cache_key)
    if cached:
        k0 = next(iter(cached))
        try:
            if subunit_name(p, cached[k0]) == k0:
                return dict(cached)
        except Exception:
            country_cache.pop(cache_key, None)
    try:
        import offsets as O
        dep = p.u64(co.ptr + getattr(O, "CO_DEPLOYMENT_STATUS", 0xF70))
        if not (dep and dep > 0x10000):
            return None
        data, cap, size = struct.unpack("<Qii", p.read(dep + getattr(O, "CO_DEPLOYMENT_SUBUNITS", 0x20), 16))
        if not (data > 0x10000 and 0 < size <= cap <= 2048):
            return None
        ptrs = struct.unpack("<%dQ" % size, p.read(data, size * 8))
        valid_ptrs = [sp for sp in ptrs if sp > 0x10000]
        if not valid_ptrs:
            return None
        names = batch_subunit_names_win(p, valid_ptrs) if sys.platform == "win32" else [subunit_name(p, sp) for sp in valid_ptrs]
        out = {}
        for sp, nm in zip(valid_ptrs, names):
            if is_valid_subunit_key(nm) and nm not in out:
                out[nm] = sp
        if len(out) >= 10:
            country_cache[cache_key] = dict(out)
            return out
    except Exception:
        return None
    return None
