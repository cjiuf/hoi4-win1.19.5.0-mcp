"""ObjectIndex 磁盘缓存校验、相对地址编解码与会话指纹辅助模块。"""
from __future__ import annotations

import sys
import time as _time
from array import array

from . import objindex_scan as _SC


def to_rel(base_int: int, m, np_mod=None) -> dict:
    """将运行时地址转为相对 image_base 偏移（仅在 numpy 已载入时走向量化，避免热命中拉起 numpy）。"""
    out = {}
    for k, v in (m or {}).items():
        if not len(v):
            out[int(k) - base_int] = array("q")
        elif np_mod is not None:
            rel_arr = array("q")
            np_rel = np_mod.asarray(v, dtype=np_mod.int64) - np_mod.int64(base_int)
            rel_arr.frombytes(np_rel.tobytes())
            out[int(k) - base_int] = rel_arr
        else:
            out[int(k) - base_int] = array("q", (int(x) - base_int for x in v))
    return out


def from_rel(base_int: int, rel, np_mod=None) -> dict:
    """将相对 image_base 偏移恢复为当前进程运行时绝对地址。"""
    out = {}
    for k, v in (rel or {}).items():
        if not len(v):
            out[int(k) + base_int] = array("q")
        elif np_mod is not None:
            abs_arr = array("q")
            np_abs = np_mod.asarray(v, dtype=np_mod.int64) + np_mod.int64(base_int)
            abs_arr.frombytes(np_abs.tobytes())
            out[int(k) + base_int] = abs_arr
        else:
            out[int(k) + base_int] = array("q", (int(x) + base_int for x in v))
    return out


def game_session_sig(proc):
    """读取极轻量的对局会话指纹（仅 3-4 次内存读，<0.1 ms），防止同 PID 读档/重开新局沿用旧缓存。"""
    if sys.platform != "win32":
        return None, None
    try:
        import offsets_win as _ow
        gs_rva = getattr(_ow, "G_GAMESTATE", None)
        if not gs_rva:
            return None, None
        gs = int(proc.u64(int(proc.base) + int(gs_rva)))
        if not (0x10000 < gs < 0x7FFFFFFFFFFF):
            return None, None
        c_rva = getattr(_ow, "GS_COUNTRIES", None)
        c_data = int(proc.u64(gs + int(c_rva))) if c_rva else 0
        clk_off = getattr(_ow, "GS_CLOCK", None)
        clk = int(proc.i32(gs + int(clk_off))) if clk_off else None
        return (gs, c_data), clk
    except Exception:
        return None, None


def _cache_identity_valid(oi, data: dict, want_full: bool, start_ticks_fn) -> bool:
    """校验缓存元数据与当前二进制、进程、对局会话及 TTL 是否一致。"""
    sig = data.get("sig")
    if sig is not None and tuple(sig) != tuple(oi.sig):
        return False
    if data.get("pid") != oi.p.pid:
        return False
    if data.get("base") is not None and int(data["base"]) != int(oi.p.base):
        return False
    cur_start = start_ticks_fn(oi.p.pid)
    cached_start = data.get("proc_start")
    if cached_start and cur_start and int(cached_start) != int(cur_start):
        return False
    cur_sess, cur_clk = oi._game_session_sig()
    cached_sess = data.get("session_sig")
    if cached_sess is not None and cur_sess is not None and tuple(cached_sess) != tuple(cur_sess):
        return False
    cached_clk = data.get("clock_tick")
    if cached_clk is not None and cur_clk is not None and int(cur_clk) < int(cached_clk):
        return False
    if want_full and not bool(data.get("full", True)):
        return False
    ts = data.get("ts")
    if oi.ttl_s and ts and (_time.time() - ts) > oi.ttl_s:
        return False
    return True


def load_cache(oi, want_full: bool = False, start_ticks_fn=None):
    """加载并校验磁盘缓存，命中时回填 `oi` 索引元数据并返回绝对地址映射。"""
    if not oi.cache_path:
        return None
    try:
        import safe_cache
        if not safe_cache.exists(oi.cache_path):
            return None
        data = safe_cache.load(oi.cache_path)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    if not _cache_identity_valid(oi, data, want_full, start_ticks_fn or _SC.proc_start_ticks):
        return None
    rel = data.get("rel")
    if rel is None:
        return None
    seen_raw = data.get("seen_regions_bin")
    if seen_raw is None:
        if data.get("regions") is not None and data.get("regions") != oi._regions_digest():
            return None
        oi._seen_regions = set()
    else:
        oi._seen_regions = _SC.unpack_regions(seen_raw)

    cached_full = bool(data.get("full", True))
    oi.built_at = data.get("ts")
    oi.regions_digest = data.get("regions")
    oi._is_full = cached_full
    idx_rvas = data.get("indexed_rvas")
    if idx_rvas is not None:
        oi._indexed_vptrs = {int(r) + int(oi.p.base) for r in idx_rvas}
    elif cached_full:
        oi._indexed_vptrs = set(oi._vptr_class.keys())
    else:
        oi._indexed_vptrs = {int(k) + int(oi.p.base) for k in rel.keys()}
    return oi._from_rel(rel)


def save_cache(oi, start_ticks_fn=None) -> None:
    """将当前 ObjectIndex 状态序列化到 json.gz 磁盘缓存。"""
    if not oi.cache_path:
        return
    try:
        import safe_cache
        base_int = int(oi.p.base)
        sess_sig, clk_tick = oi._game_session_sig()
        ticks_fn = start_ticks_fn or _SC.proc_start_ticks
        payload = {
            "sig": oi.sig,
            "pid": oi.p.pid,
            "base": base_int,
            "proc_start": ticks_fn(oi.p.pid),
            "session_sig": sess_sig,
            "clock_tick": clk_tick,
            "full": bool(oi._is_full),
            "ts": _time.time(),
            "regions": oi.regions_digest,
            "seen_regions_bin": _SC.pack_regions(oi._seen_regions),
            "indexed_rvas": None if oi._is_full else sorted(
                int(vp) - base_int for vp in oi._indexed_vptrs
            ),
            "n": len(oi._byvptr or {}),
            "rel": oi._to_rel(oi._byvptr),
        }
        safe_cache.save(oi.cache_path, payload, fmt="json.gz")
    except Exception as _e:
        try:
            import diag as _diag
            _diag.warn("objindex.save_cache", _e, detail=oi.cache_path)
        except Exception:
            return
