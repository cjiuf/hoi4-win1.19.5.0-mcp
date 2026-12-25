# -*- coding: utf-8 -*-
"""角色、顾问池、将领/元帅静态与动态槽读取及省份指针查询辅助模块（拆分自 military_leaders.py）。"""
from __future__ import annotations

import struct
import sys

import legality
import offsets as O

from ._shared import CH_KEY, CH_NAME, _arr, item_name

# 64 位有效堆指针上下界与对象字段偏移常量
_HEAP_PTR_LO = 0x10000000000
_HEAP_PTR_HI = 0x7F0000000000
_PTR_SCAN_LO = 0x10000
_PTR_SCAN_HI = 0x7FFFFFFFFFFF
_ARMY_LEADER_HANDLE_TYPE = 4713

_CO_COUNTRY_CHARACTERS = 0xFF0
_CC_CHAR_ARRAY = 0x10
_CC_ARMY_ARRAY = 0x70
_CC_NAVY_ARRAY = 0x88
_CC_MAX_CAP = 8192
_LEADER_KEY_OFF = 0x20
_LEADER_NAME_OFF = 0x40
_ADVISOR_KEY_OFF = 0x30


def _is_heap_ptr(val: int) -> bool:
    """判断整数值是否落入 64 位进程用户态堆地址范围。"""
    return _HEAP_PTR_LO < val < _HEAP_PTR_HI


def extract_char_key_and_name(game, ch: int):
    """读取 CCharacter 的 `(key, name)`，并在 1.19.x 布局漂移时执行兜底扫描。"""
    p = game.p
    key = item_name(p, ch + CH_KEY)
    name = item_name(p, ch + CH_NAME)
    if key and 2 < len(key) < 64 and "_" in key:
        return key, (name or key)
    found_key, found_name = None, None
    for off in range(0x10, 0x78, 8):
        s = item_name(p, ch + off)
        if not s or not s.isprintable() or not (3 <= len(s) <= 64):
            continue
        head = s.split("_", 1)[0]
        if "_" in s and 2 <= len(head) <= 4 and head.isalpha() and head.isupper():
            found_key = s
        elif found_name is None:
            found_name = s
    return found_key, (found_name or found_key or key)


def find_army_leader_ptr(game, ch: int) -> int:
    """在 CCharacter 的 +0x50..+0x150 区间按句柄类型 4713 定位 CArmyLeader* 指针。"""
    p = game.p
    raw = p.try_read(ch + 0x50, 0x100)
    if not raw:
        return 0
    for i in range(0, len(raw) - 7, 8):
        ptr = struct.unpack_from("<Q", raw, i)[0]
        if not (_PTR_SCAN_LO < ptr < _PTR_SCAN_HI):
            continue
        head = p.try_read(ptr + 8, 4)
        if head and struct.unpack("<i", head)[0] == _ARMY_LEADER_HANDLE_TYPE:
            return ptr
    return 0


def read_advisor_pool(game):
    """按进程 PID 缓存 `{character_key: CAdvisor*}` 映射表。"""
    p = game.p
    cache = getattr(game, "_adv_pool_cache", None)
    if cache and cache[0] == p.pid and cache[1]:
        return cache[1]
    found = {}
    for addr in game.win_scan_class("CAdvisor"):
        key = p.stdstring(addr + _ADVISOR_KEY_OFF)
        if key:
            found[key] = addr
    game._adv_pool_cache = (p.pid, found)
    return found


def lookup_advisor(game, key, tag=None):
    """按角色键、理念 token 或裸名查找对应的 CAdvisor* 指针。"""
    _ = tag
    pool = game._advisor_pool()
    if not pool:
        return 0
    k = (key or "").lower()
    for cand in (k, k.upper()):
        if pool.get(cand):
            return pool[cand]
    for name, addr in pool.items():
        nl = name.lower()
        if nl == k or nl.endswith("_" + k):
            return addr
    return 0


def read_province_ptr(game, province_id):
    """纯内存读取 `CCurrentGameState.GS_PROVINCES` 数组并返回目标 CProvince* 指针。"""
    p = game.p
    gs = p.u64(game.va(O.G_GAMESTATE))
    if not gs:
        return 0
    arr = _arr(p, gs, getattr(O, "GS_PROVINCES", 0x2B0))
    idx = int(province_id)
    if 0 <= idx < len(arr):
        return arr[idx]
    return 0


def scan_vtable_objects(game, vt_off):
    """扫描可写堆中首字匹配 `va(vt_off)` 的全部活对象，并按 PID 缓存。"""
    p = game.p
    cache = getattr(game, "_vt_scan_cache", None)
    if cache and cache[0] == p.pid and vt_off in cache[1]:
        return cache[1][vt_off]
    import fastmem as _fm
    from objindex import _scan_regions_for_vptrs

    target = p.va(vt_off)
    raw_regs = _fm.enum_regions(p, writable=True, heap_only=True, merge_adjacent=True)
    if raw_regs is not None:
        regs = [{"start": s, "end": e} for s, e, _ in raw_regs]
    else:
        regs = p.regions(writable=True)
    found = _scan_regions_for_vptrs(
        p, regs, [target], max_hits=10_000_000, chunk_size=4 << 20
    )
    if not hasattr(game, "_vt_scan_cache") or game._vt_scan_cache[0] != p.pid:
        game._vt_scan_cache = (p.pid, {})
    game._vt_scan_cache[1][vt_off] = found
    return found


def list_characters(game, tag=None, limit=5000):
    """读取指定国家的全部角色列表（将领、海军上将、顾问与国家领袖）。"""
    c = game._c(tag)
    pref = (c.tag + "_").lower()
    chars = _collect_character_candidates(game, c.tag)
    out = []
    for ch in chars:
        k, nm = game._extract_char_key_and_name(ch)
        if k and k.lower().startswith(pref):
            out.append({"key": k, "name": nm, "ptr": hex(ch)})
            if len(out) >= limit:
                break
    return {"count": len(out), "characters": out}


def _collect_character_candidates(game, country_tag: str):
    """按优先级依次从 all_characters / ObjectIndex / vtable 扫描收集角色候选指针。"""
    try:
        chars = game.all_characters(country_tag)
    except Exception:
        chars = []
    if chars:
        return chars
    try:
        chars = list(game.oi.instances("CCharacter"))
    except Exception:
        chars = []
    if chars:
        return chars
    return game._scan_vtable(game.VT_CCHARACTER)


def read_country_leader_ptrs(game, tag=None):
    """在 PE 1.19.5.0 上直读 `CCountryCharacters+0x70/+0x88` 本国陆/海军将领指针。"""
    p = game.p
    c = game._c(tag)
    if sys.platform != "win32":
        return {"army": [], "navy": []}
    cc = p.u64(c.ptr + _CO_COUNTRY_CHARACTERS)
    if not cc or not _is_heap_ptr(cc):
        return {"army": [], "navy": []}
    army = [x for x in _arr(p, cc, _CC_ARMY_ARRAY) if _is_heap_ptr(x)]
    navy = [x for x in _arr(p, cc, _CC_NAVY_ARRAY) if _is_heap_ptr(x)]
    return {"army": army, "navy": navy}


def _unpack_cc_char_entries(p, cc: int, data: int, sz: int):
    """按 16 字节步长读取 `CCountryCharacters+0x10` 槽位，读失败时回退 `_arr` 去重提取。"""
    out = []
    seen = set()
    try:
        raw = p.read(data, sz * 16)
        for idx in range(sz):
            v0 = struct.unpack_from("<Q", raw, idx * 16)[0]
            if _is_heap_ptr(v0) and v0 not in seen:
                seen.add(v0)
                out.append(v0)
        return out
    except Exception:
        for v in _arr(p, cc, _CC_CHAR_ARRAY):
            if _is_heap_ptr(v) and v not in seen:
                seen.add(v)
                out.append(v)
        return out


def _read_win_country_characters(p, country_ptr: int):
    """从 Windows PE `CCountry+0xFF0` (`CCountryCharacters+0x10`) 读取本国去重角色指针。"""
    cc = p.u64(country_ptr + _CO_COUNTRY_CHARACTERS)
    if not cc or not _is_heap_ptr(cc):
        return []
    data = p.u64(cc + _CC_CHAR_ARRAY)
    cap = p.i32(cc + _CC_CHAR_ARRAY + 8)
    sz = p.i32(cc + _CC_CHAR_ARRAY + 12)
    if not data or not (0 < sz <= cap <= _CC_MAX_CAP):
        return []
    return _unpack_cc_char_entries(p, cc, data, sz)


def _collect_fallback_characters(game, pref: str):
    """非 Windows 或 `CCountryCharacters` 为空时，从管理器/对象索引按国家前缀过滤角色。"""
    p = game.p
    mgr = game._character_manager()
    pool = _arr(p, mgr, _CC_CHAR_ARRAY) if mgr else []
    if not pool:
        try:
            pool = list(game.oi.instances("CCharacter"))
        except Exception:
            pool = []
    out = []
    for ch in pool:
        if not _is_heap_ptr(ch):
            continue
        k = item_name(p, ch + CH_KEY)
        if not k:
            k, _nm = game._extract_char_key_and_name(ch)
        if k and k.lower().startswith(pref):
            out.append(ch)
    return out


def read_all_characters(game, tag=None):
    """读取本国全量 `CCharacter*` 列表（Windows 优先按国家分桶直读，保留动态招募将领）。"""
    c = game._c(tag)
    if sys.platform == "win32":
        win_chars = _read_win_country_characters(game.p, c.ptr)
        if win_chars:
            return win_chars
    pref = (c.tag + "_").lower()
    return _collect_fallback_characters(game, pref)


def _build_leader_to_char_map(game, tag):
    """构建 `CArmyLeader*/CNavyLeader* -> CCharacter*` 反查表以回填 `character_ptr`。"""
    try:
        chars = game.all_characters(tag)
    except Exception:
        return {}
    p = game.p
    al_to_ch = {}
    for ch in chars:
        try:
            al0 = p.u64(ch + game.CH_ARMY_LEADER)
        except Exception:
            continue
        if _is_heap_ptr(al0):
            al_to_ch[al0] = ch
    return al_to_ch


def _resolve_leader_identity(game, ptr: int, ch, fallback_prefix: str):
    """从将领对象 `+0x20/+0x40` 解析 `(key, name)`，缺失时回退关联 CCharacter 或十六进制名。"""
    p = game.p
    k = item_name(p, ptr + _LEADER_KEY_OFF) or ""
    nm = item_name(p, ptr + _LEADER_NAME_OFF) or ""
    if (not k or not nm) and ch:
        ck, cnm = game._extract_char_key_and_name(ch)
        k = k or ck or ""
        nm = nm or cnm or ""
    if not k:
        k = nm or ("%s_%x" % (fallback_prefix, ptr))
    if not nm:
        nm = k
    return k, nm


def _build_win_army_row(game, al: int, ch, pref: str, static_defs: dict):
    """组装 Windows 直读路径的单条陆军将领记录（含静态/动态标记与四维技能）。"""
    p = game.p
    k, nm = _resolve_leader_identity(game, al, ch, "leader")
    rk = legality.RANKS.get(p.i32(al + legality.AL_RANK), "?")
    is_dyn = (k not in static_defs) and (not k.lower().startswith(pref))
    return {
        "key": k,
        "name": nm,
        "character_ptr": hex(ch) if ch else None,
        "leader_ptr": hex(al),
        "attack": p.i32(al + game.AL_ATTACK),
        "defense": p.i32(al + game.AL_DEFENSE),
        "planning": p.i32(al + game.AL_PLANNING),
        "logistics": p.i32(al + game.AL_LOGISTICS),
        "rank": rk,
        "dynamic": is_dyn,
    }


def _build_win_navy_row(game, nl: int, ch, pref: str, static_defs: dict):
    """组装 Windows 直读路径的单条海军将领记录。"""
    k, nm = _resolve_leader_identity(game, nl, ch, "admiral")
    is_dyn = (k not in static_defs) and (not k.lower().startswith(pref))
    return {
        "key": k,
        "name": nm,
        "character_ptr": hex(ch) if ch else None,
        "leader_ptr": hex(nl),
        "attack": None,
        "defense": None,
        "planning": None,
        "logistics": None,
        "rank": "admiral",
        "skills_verified": False,
        "dynamic": is_dyn,
    }


def _read_win_generals(game, tag, c, seen_leaders: set):
    """Windows 上优先 O(1) 直读 `CCountryCharacters+0x70/+0x88` 静态及动态将领。"""
    al_to_ch = _build_leader_to_char_map(game, tag)
    lptrs = game._country_leader_ptrs(tag)
    pref = (c.tag + "_").lower()
    static_defs = legality.character_defs(c.tag) if hasattr(legality, "character_defs") else {}
    out = []
    for al in lptrs.get("army") or []:
        if al in seen_leaders:
            continue
        seen_leaders.add(al)
        out.append(_build_win_army_row(game, al, al_to_ch.get(al), pref, static_defs))
    for nl in lptrs.get("navy") or []:
        if nl in seen_leaders:
            continue
        seen_leaders.add(nl)
        out.append(_build_win_navy_row(game, nl, al_to_ch.get(nl), pref, static_defs))
    return out


def _fallback_row_from_char(game, ch: int, seen_leaders: set):
    """回退路径中从单个 CCharacter 解析其关联的陆军或海军将领记录。"""
    p = game.p
    al = p.u64(ch + game.CH_ARMY_LEADER) or game._find_army_leader_ptr(ch)
    if not al or al in seen_leaders:
        return None
    seen_leaders.add(al)
    if sys.platform == "win32":
        cls = game.oi.class_of(al)
        if cls == "CNavyLeader":
            key, nm = game._extract_char_key_and_name(ch)
            return {
                "key": key,
                "name": nm,
                "character_ptr": hex(ch),
                "leader_ptr": hex(al),
                "attack": None,
                "defense": None,
                "planning": None,
                "logistics": None,
                "rank": "admiral",
                "skills_verified": False,
            }
        if cls != "CArmyLeader":
            return None
    key, nm = game._extract_char_key_and_name(ch)
    return {
        "key": key,
        "name": nm,
        "character_ptr": hex(ch),
        "leader_ptr": hex(al),
        "attack": p.i32(al + game.AL_ATTACK),
        "defense": p.i32(al + game.AL_DEFENSE),
        "planning": p.i32(al + game.AL_PLANNING),
        "logistics": p.i32(al + game.AL_LOGISTICS),
        "rank": legality.RANKS.get(p.i32(al + legality.AL_RANK), "?"),
    }


def _read_fallback_generals(game, tag, seen_leaders: set):
    """非 Windows 或直读为空时的回退扫描：由角色列表反查 `CArmyLeader*`/`CNavyLeader*`。"""
    try:
        chars = game.all_characters(tag)
    except Exception:
        chars = []
    if not chars:
        chars = [
            int(row["ptr"], 16)
            for row in game.characters(tag, limit=5000)["characters"]
        ]
    out = []
    for ch in chars:
        row = _fallback_row_from_char(game, ch, seen_leaders)
        if row is not None:
            out.append(row)
    return out


def _mark_leader_availability(game, rows, tag):
    """按玩家可见性规则标注每名将领当前是否可任命及不可用原因。"""
    for row in rows:
        ok, why = legality.leader_available(game, row["key"], tag)
        row["available"] = ok
        if not ok:
            row["unavailable_reason"] = why


def read_generals(game, tag=None):
    """读取本国全部陆/海军将领，标注可用状态并统计可用数量。"""
    c = game._c(tag)
    seen_leaders = set()
    out = _read_win_generals(game, tag, c, seen_leaders) if sys.platform == "win32" else []
    if not out:
        out = _read_fallback_generals(game, tag, seen_leaders)
    _mark_leader_availability(game, out, tag)
    avail = [r for r in out if r["available"]]
    return {"count": len(out), "available_count": len(avail), "generals": out}


def _leader_skill_sum(row: dict) -> int:
    """计算将领四维技能之和，兼容技能字段为 None 的海军将领。"""
    return sum(
        v or 0
        for v in (
            row.get("attack"),
            row.get("defense"),
            row.get("planning"),
            row.get("logistics"),
        )
    )


def read_available_generals(game, tag=None, rank=None):
    """筛选当前可任命的将领，支持按军衔过滤并按四维总和降序排列。"""
    rows = [r for r in game.generals(tag)["generals"] if r["available"]]
    if rank:
        rows = [r for r in rows if r["rank"] == rank]
    rows.sort(key=lambda r: -_leader_skill_sum(r))
    return {"count": len(rows), "generals": rows}


def read_country_characters(game, tag=None):
    """列出国家全部角色及是否为军事将领的标记。"""
    p = game.p
    out = []
    for ch in game.all_characters(tag):
        out.append({
            "key": item_name(p, ch + CH_KEY),
            "name": item_name(p, ch + CH_NAME),
            "is_military_leader": bool(p.u64(ch + game.CH_ARMY_LEADER)),
            "ptr": hex(ch),
        })
    return {"count": len(out), "characters": out}
