"""Game 运行期缓存管理、对象索引重建与 PE RTTI/数组探针无状态辅助模块。"""
from __future__ import annotations

import os
import threading
import time

from objindex import ObjectIndex
import offsets as O
import session_state as _SS

_DATE_CACHE_ATTRS = (
    "_date_exact_cache", "_date_addr", "_date_last", "_date_high",
    "_date_static", "_date_verified", "_date_pid", "_date_unverified",
    "_win_date", "_win_date_pid", "_win_date_last",
)

_WORLD_CACHE_ATTRS = (
    "_oi", "_oi_pid", "_oi_world", "_tech_by_name", "_tech_by_id",
    "_idea_by_name", "_decision_by_name", "_eq_by_id", "_bld_by_key",
    "_bld_by_id", "_adv_pool_cache", "_faction_objects_cache",
    "_tags", "_tag2idx", "_tags_pid", "_moddefs", "_cmds",
)


def get_object_index(game, rtti_mod, cache_path) -> ObjectIndex:
    """获取或重建当前世界对应的 ObjectIndex（用 pid + CCurrentGameState 指针防同进程重开复用死指针）。"""
    try:
        pid = game.p.pid
    except (AttributeError, OSError):
        pid = None
    try:
        world = game.p.u64(game.va(O.G_GAMESTATE))
    except Exception:
        world = None
    _SS.sync(pid=pid, world_ptr=world)
    if (
        game._oi is None
        or getattr(game, "_oi_pid", None) != pid
        or (world and getattr(game, "_oi_world", None) and world != game._oi_world)
    ):
        game._oi = ObjectIndex(game.p, rtti_mod.build()["vtables"], cache_path)
        game._oi.build()
        game._oi_pid = pid
        game._oi_world = world
        type(game)._VT_SCAN.clear()
        game._tech_by_name = None
        game._tech_by_id = None
    return game._oi


def reset_game_caches(game) -> dict:
    """清空全部依赖对局世界的缓存（供游戏内重启或读档后调用）。"""
    type(game)._VT_SCAN.clear()
    cleared_caches = _SS.invalidate(reason="reset_caches")
    for attr in _WORLD_CACHE_ATTRS:
        setattr(game, attr, None)
    game._date_retry_at = 0
    for attr in _DATE_CACHE_ATTRS:
        try:
            setattr(game, attr, None)
        except (AttributeError, TypeError):
            continue
    try:
        game._dead_date_addrs = set()
    except (AttributeError, TypeError):
        return {"cleared": True, "cleared_caches": cleared_caches}
    return {"cleared": True, "cleared_caches": cleared_caches}


def win_vt_cache(game, class_name: str):
    """查询类级 RTTI vtable 扫描缓存，严格按 pid 隔离并拒绝空列表缓存。"""
    cache = getattr(type(game), "_VT_SCAN", None) or {}
    pid = getattr(getattr(game, "p", None), "pid", None)
    if pid is not None:
        direct = cache.get((pid, class_name))
        if direct:
            return direct
    for k, v in list(cache.items()):
        if not (isinstance(k, tuple) and k and k[-1] == class_name):
            continue
        if len(k) >= 2 and isinstance(k[0], int) and pid is not None and k[0] != pid:
            continue
        if v:
            return v
    return None


def kick_tech_scan(game) -> bool:
    """在后台线程启动 CTechnologyTemplate 扫描，避免阻塞主调用路径。"""
    if game._win_vt_cache("CTechnologyTemplate") is not None:
        return False
    pid = getattr(getattr(game, "p", None), "pid", None)
    run_key = (pid, "CTechnologyTemplate")
    flag = getattr(type(game), "_VT_SCAN_RUNNING", None)
    if flag is None:
        flag = set()
        type(game)._VT_SCAN_RUNNING = flag
    if run_key in flag:
        return False

    def _work():
        try:
            game.win_scan_class("CTechnologyTemplate")
        except Exception as exc:
            try:
                import diag as _diag
                _diag.warn("game.kick_tech_scan", exc)
            except Exception:
                return
        finally:
            flag.discard(run_key)

    flag.add(run_key)
    threading.Thread(target=_work, daemon=True).start()
    return True


def read_stdstring_at(proc, addr: int) -> str:
    """按指针+长度读取 std::string / CString 内容。"""
    try:
        ptr, ln = proc.u64(addr), proc.u64(addr + 8)
        if ptr and 0 < ln < 512:
            return (proc.try_read(ptr, ln) or b"").decode("utf-8", "replace")
    except Exception:
        return ""
    return ""


def rtti_classes(game_cls) -> dict:
    """惰性加载 PE MSVC RTTI 类型描述符映射表。"""
    if game_cls._VT_RTTI is None:
        import safe_cache
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        game_cls._VT_RTTI = safe_cache.load(
            os.path.join(root, "research", "windows", "rtti_win.pkl")
        )["classes"]
    return game_cls._VT_RTTI


def rtti_vt_rvas(game_cls, class_name: str) -> list:
    """查询类名的全部 vtable RVA，兼容带命名空间修饰的 MSVC RTTI 键。"""
    cls = rtti_classes(game_cls)
    out = list(cls.get(".?AV%s@@" % class_name) or [])
    if not out:
        pref = ".?AV%s@" % class_name
        for k, v in cls.items():
            if k.startswith(pref):
                out.extend(v)
    return out


def win_scan_class(game, game_cls, class_name: str, use_cache: bool = True) -> list:
    """扫描 PE 进程中 vtable 属于 `class_name` 的全部存活对象（空结果仅 2s 防抖，不永久缓存）。"""
    p = game.p
    key = (p.pid, class_name)
    if use_cache:
        cached = game_cls._VT_SCAN.get(key)
        if cached:
            return cached
        empty_at = getattr(game_cls, "_VT_SCAN_EMPTY_AT", {}).get(key)
        if empty_at and (time.monotonic() - empty_at) < 2.0:
            return []
    rvas = game._rtti_vt_rvas(class_name)
    if not rvas:
        return []
    import fastmem as _fm
    from objindex import _scan_regions_for_vptrs
    want = [p.base + r for r in rvas]
    raw_regs = _fm.enum_regions(p, writable=True, heap_only=True, merge_adjacent=True)
    regs = (
        [{"start": s, "end": e} for s, e, _ in raw_regs]
        if raw_regs is not None
        else p.regions(writable=True)
    )
    hits = _scan_regions_for_vptrs(p, regs, want, max_hits=10_000_000, chunk_size=8 << 20)
    if hits:
        game_cls._VT_SCAN[key] = hits
        getattr(game_cls, "_VT_SCAN_EMPTY_AT", {}).pop(key, None)
    else:
        game_cls._VT_SCAN.pop(key, None)
        if not hasattr(game_cls, "_VT_SCAN_EMPTY_AT"):
            game_cls._VT_SCAN_EMPTY_AT = {}
        game_cls._VT_SCAN_EMPTY_AT[key] = time.monotonic()
    return hits


def win_arrays(game, obj: int, span: int = 0x800, limit: int = 400000) -> list:
    """枚举 PE 对象内部疑似 CPdxArray（data/cap/size）字段及其首元素类名。"""
    p = game.p
    out = []
    for off in range(0, span, 8):
        try:
            data = p.u64(obj + off)
        except Exception:
            break
        if not (0x10000 < data < 0x7FFFFFFFFFFF):
            continue
        try:
            cap = p.i32(obj + off + 8)
            size = p.i32(obj + off + 12)
        except Exception:
            continue
        if not (0 <= size <= cap <= limit) or size == 0:
            continue
        elem = None
        try:
            elem = game.oi.class_of(data)
            if not elem:
                e0 = p.u64(data)
                if 0x10000 < e0 < 0x7FFFFFFFFFFF:
                    elem = game.oi.class_of(e0)
        except Exception:
            elem = None
        out.append({"offset": off, "size": size, "cap": cap, "elem": elem})
    return out
