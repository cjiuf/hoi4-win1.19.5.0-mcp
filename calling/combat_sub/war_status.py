# -*- coding: utf-8 -*-
"""纯只读战态检测模块：国家 ID 映射表、CWarRelation 读写、幽灵残骸过滤、交战敌国与宣战状态查询。"""
from __future__ import annotations

import struct
import sys

from combat_sub import constants as C
from combat_sub._facade import cb_hook


def _get_combats_fn():
    """通过门面动态解析 combats 函数，确保 war_status 不反向依赖 battles 且 100% 透传 mock。"""
    fn = cb_hook("combats", None)
    if fn is not None:
        return fn
    battles_mod = sys.modules.get("combat_sub.battles")
    if battles_mod is None:
        try:
            from combat_sub import battles as battles_mod
        except Exception:
            return None
    return getattr(battles_mod, "combats", None) if battles_mod is not None else None


def _load_tags_and_ptrs(g):
    """获取国家 TAG 列表及可选的底层 CCountry* 指针列表。"""
    tags = None
    ptrs = None
    if hasattr(g, "_load_tags") and hasattr(g, "country_ptrs"):
        try:
            g._load_tags()
            tags = getattr(g, "_tags", None)
            ptrs = g.country_ptrs() or []
        except Exception:
            tags, ptrs = None, None
    if tags is None:
        try:
            tags = list(g.tags() or ())
        except Exception:
            return None, None
    return tags, ptrs


def _read_country_ids_batch(p, ptrs):
    """优先使用 fastmem.read_batch 一次性批量读出全部 CCountry+0x08 (i32)。"""
    try:
        import fastmem as _fm
        raw_ids = _fm.read_batch(p, [(int(q) + 8, 4) for q in ptrs])
    except Exception:
        return None, None
    if raw_ids is None or len(raw_ids) != len(ptrs):
        return None, None
    ptr_ids = []
    id_set = set()
    for r in raw_ids:
        if r and len(r) >= 4:
            v = struct.unpack("<i", r)[0]
            ptr_ids.append(v)
            id_set.add(v)
        else:
            ptr_ids.append(None)
    return ptr_ids, id_set


def _build_id_map_from_batch(tags, t2i, ptr_ids, id_set):
    """结合 _tag2idx 与批量读出的国家 ID 构建 country_id -> TAG 映射。"""
    out = {}
    for tid, tag in enumerate(tags):
        if not tag or tag == "---":
            continue
        ci = t2i[tid] if tid < len(t2i) else -1
        if 0 <= ci < len(ptr_ids) and ptr_ids[ci] is not None:
            cid = ptr_ids[ci]
            if cid == tid:
                out[cid] = tag
            elif tid in id_set:
                out[tid] = tag
            else:
                out[cid] = tag
        elif tid in id_set:
            out[tid] = tag
    return out


def _build_id_map_fallback(g, p, tags):
    """批量路径不可用时，回退逐国读取 CCountry+0x08 构建映射。"""
    out = {}
    iter_tags = g.tags() if hasattr(g, "tags") else tags
    for t in iter_tags:
        if not t or t == "---":
            continue
        try:
            out[p.i32(g.country(t).ptr + 8)] = t
        except Exception:
            pass
    return out


def _country_id_map(g):
    """构建 country_id -> TAG 映射（纯只读，会话级缓存 + fastmem 批量冷构建）。"""
    p = getattr(g, "p", None)
    if p is None:
        return {}
    pid = getattr(p, "pid", None)
    base = getattr(p, "base", None)
    use_cache = isinstance(pid, int) and pid > 0 and base is not None

    tags, ptrs = _load_tags_and_ptrs(g)
    if tags is None:
        return {}

    n_tags = len(tags)
    n_ptrs = len(ptrs) if ptrs is not None else n_tags
    cache_key = (pid, base, C._SS.SESSION.save_epoch, n_tags, n_ptrs) if use_cache else None
    cache = cb_hook("_COUNTRY_ID_MAP_CACHE", C._COUNTRY_ID_MAP_CACHE)
    if cache_key is not None:
        hit = cache.get(cache_key)
        if hit is not None:
            return dict(hit)

    out = {}
    t2i = getattr(g, "_tag2idx", None)
    if ptrs and t2i is not None and len(ptrs) > 0:
        ptr_ids, id_set = _read_country_ids_batch(p, ptrs)
        if ptr_ids is not None:
            out = _build_id_map_from_batch(tags, t2i, ptr_ids, id_set)

    if not out:
        out = _build_id_map_fallback(g, p, tags)

    if cache_key is not None and out:
        if len(cache) >= 4:
            cache.clear()
        cache[cache_key] = dict(out)
    return out


def _war_relation_ptrs(g):
    """扫描 PE 进程中全部存活的 CWarRelation*（按进程缓存，仅在快速路径失败时兜底）。"""
    wr_cache = cb_hook("_WR_CACHE", C._WR_CACHE)
    key = (g.p.pid, g.p.base)
    if key in wr_cache:
        return wr_cache[key]
    needle = struct.pack("<Q", g.p.base + C.WR_WIN_VTABLE)
    try:
        hits = list(g.p.scan_value(needle, g.p.regions(writable=False)))
    except Exception:
        hits = []
    wr_cache[key] = hits
    return hits


def _enemy_is_annexed_ghost(g, p, enemy_tag):
    """D-06：过滤和平条约刚落地帧内已彻底吞并（0 控制州、0 拥有州、0 师且曾分配过容量）的幽灵敌国残骸。"""
    try:
        ec = g.country(enemy_tag)
        if not ec or not getattr(ec, "ptr", None):
            return False
        ctrl_n = p.i32(ec.ptr + C.O.CO_STATES + C.O.PDXARRAY_SIZE)
        own_n = p.i32(ec.ptr + C.O.CO_STATES_B + C.O.PDXARRAY_SIZE)
        army_n = p.i32(ec.ptr + C.O.CO_ARMIES + C.O.PDXARRAY_SIZE)
        if ctrl_n == 0 and own_n == 0 and army_n == 0:
            ctrl_cap = p.i32(ec.ptr + C.O.CO_STATES + C.O.PDXARRAY_CAP)
            own_cap = p.i32(ec.ptr + C.O.CO_STATES_B + C.O.PDXARRAY_CAP)
            army_cap = p.i32(ec.ptr + C.O.CO_ARMIES + C.O.PDXARRAY_CAP)
            if ctrl_cap > 0 or own_cap > 0 or army_cap > 0:
                return True
    except Exception:
        return False
    return False


def _harvest_war_relations(g, p, ptrs, me_id, me_tag, id2tag):
    """从一组 CWarRelation* 指针中解析我方交战敌国列表并过滤幽灵残骸。"""
    got = []
    for a in ptrs:
        try:
            atk = p.i32(a + C.WR_WIN_A2) or p.i32(a + C.WR_WIN_A)
            dfd = p.i32(a + C.WR_WIN_B2) or p.i32(a + C.WR_WIN_B)
        except Exception:
            continue
        if not atk or not dfd or atk == dfd:
            continue
        if atk == me_id:
            enemy_id = dfd
        elif dfd == me_id:
            enemy_id = atk
        else:
            continue
        enemy = id2tag.get(enemy_id)
        if not enemy or enemy == me_tag:
            continue
        if _enemy_is_annexed_ghost(g, p, enemy):
            continue
        got.append({"enemy": enemy, "me": me_tag, "threat": None, "_ptr": a})
    return got


def _read_diplomacy_war_ptrs(g, p, me_ptr):
    """快速路径：读取本国 CDiplomacyStatus 关系数组并按 RTTI 类名筛出战争关系指针。"""
    from game import _arr

    arr_ok = False
    try:
        dip = p.u64(me_ptr + C.CO_DIPLOMACY_STATUS)
        arr = _arr(p, dip, C.DS_WAR_RELATIONS) if dip else []
        # P1-3：可读但为空的数组表示和平国家确实无关系对象，不得触发 28s 全内存扫描
        arr_ok = bool(dip)
    except Exception:
        arr = []
    wars = []
    for a in arr:
        try:
            cls = g.oi.class_of(a) or ""
        except Exception:
            cls = ""
        if cls and "War" not in cls:
            continue
        wars.append(a)
    return wars, arr_ok


def _war_relations_win(g, me_tag, refresh=False):
    """Windows 战态直读：优先读本国 CDiplomacyStatus 关系数组，读取失败时回退虚表扫描。"""
    p = g.p
    if refresh:
        cb_hook("_WR_CACHE", C._WR_CACHE).clear()
    try:
        me = g.country(me_tag)
        me_id = p.i32(me.ptr + 8)
    except Exception:
        return []
    id2tag = cb_hook("_country_id_map", _country_id_map)(g)
    wars, arr_ok = _read_diplomacy_war_ptrs(g, p, me.ptr)
    out = _harvest_war_relations(g, p, wars, me_id, me_tag, id2tag)
    if out or arr_ok:
        return out
    ptrs = cb_hook("_war_relation_ptrs", _war_relation_ptrs)(g)
    return _harvest_war_relations(g, p, ptrs, me_id, me_tag, id2tag)


def war_relations(g, tag=None, refresh=False):
    """纯只读获取指定国家当前参与的全部战争关系（涵盖已宣战但尚未接敌的战争）。"""
    me_tag = tag or g.player_tag()
    return cb_hook("_war_relations_win", _war_relations_win)(g, me_tag, refresh=refresh)


def _format_enemy_records(enemies, me_tag):
    """将敌国 TAG 列表包装为与 war_relations 一致的记录格式。"""
    return [{"enemy": t, "me": me_tag, "threat": None, "_ptr": None} for t in enemies]


def _country_ptr_to_tag(g):
    """构建 {CCountry*: TAG} 反向映射。"""
    ptr2tag = {}
    for t in g.tags():
        try:
            ptr2tag[g.country(t).ptr] = t
        except Exception:
            continue
    return ptr2tag


def _enemies_from_active_combats(g, p, me_tag, ptr2tag):
    """阶段 1：从活跃陆战双方参战师所属国家指针提取敌国 TAG。"""
    combats_fn = _get_combats_fn()
    if combats_fn is None:
        return []
    try:
        recs = combats_fn(g, only_mine=True)
    except Exception:
        return []
    enemies = []
    for rec in recs:
        try:
            sides = (rec.get("_us", {}), rec.get("_them", {}))
        except Exception:
            continue
        for side in sides:
            for d in side.get("_all", []):
                cp = p.u64(d + C.A_TAG)
                tag = ptr2tag.get(cp)
                if tag and tag != me_tag and tag not in enemies:
                    enemies.append(tag)
    return enemies


def _collect_country_provinces(p, armies):
    """采集一组师当前所在省份 ID 集合。"""
    provs = set()
    for a in armies:
        try:
            pr = p.u64(a + C.ATTACK_PROV)
            if pr:
                provs.add(p.i32(pr + C.PROV_ID))
        except Exception:
            continue
    return provs


def _enemies_from_shared_provinces(g, p, me_tag, arr_fn):
    """阶段 2：按地理同省反推敌国（找出与我方陆军处于同一省份的其他国家）。"""
    enemies = []
    try:
        our_provs = _collect_country_provinces(p, arr_fn(p, g.country(me_tag).ptr, C.O.CO_ARMIES))
        if not our_provs:
            return []
        for t in g.tags():
            if t == me_tag:
                continue
            try:
                armies = arr_fn(p, g.country(t).ptr, C.O.CO_ARMIES)
            except Exception:
                continue
            if armies and (_collect_country_provinces(p, armies) & our_provs):
                enemies.append(t)
    except Exception:
        pass
    return enemies


def _enemies_from_world_counter(g, p, me_tag, arr_fn):
    """阶段 3：兜底使用交战师计数器与所属国家指针比对筛选敌国。"""
    try:
        mine = {p.u64(a + C.A_TAG) for a in arr_fn(p, g.country(me_tag).ptr, C.O.CO_ARMIES)}
    except Exception:
        return []
    enemies = []
    for t in g.tags():
        if t == me_tag:
            continue
        try:
            c = g.country(t)
            if p.i32(c.ptr + C.CO_ARMIES_IN_COMBAT) <= 0:
                continue
            armies = arr_fn(p, c.ptr, C.O.CO_ARMIES)
        except Exception:
            continue
        for a in armies:
            if p.u64(a + C.A_TAG) in mine:
                enemies.append(t)
                break
    return enemies


def _enemies_from_armies(g, me_tag):
    """通过正在与我军交战的部队反推敌国列表（依次尝试活跃战斗、地理同省、交战计数兜底）。"""
    p = g.p
    try:
        from game import _arr
    except Exception:
        return []
    ptr2tag = _country_ptr_to_tag(g)
    enemies = _enemies_from_active_combats(g, p, me_tag, ptr2tag)
    if enemies:
        return _format_enemy_records(enemies, me_tag)
    enemies = _enemies_from_shared_provinces(g, p, me_tag, _arr)
    if enemies:
        return _format_enemy_records(enemies, me_tag)
    enemies = _enemies_from_world_counter(g, p, me_tag, _arr)
    return _format_enemy_records(enemies, me_tag)


def at_war(g, tag=None):
    """纯只读战争状态检测（按序：外交战争关系 -> 交战师计数 -> 活跃战斗列表，零注入）。"""
    p = g.p
    try:
        if cb_hook("war_relations", war_relations)(g, tag):
            return True
    except Exception:
        pass
    if sys.platform != "win32":
        try:
            c = g.country(tag) if tag else g.player()
            if p.i32(c.ptr + C.CO_ARMIES_IN_COMBAT) > 0:
                return True
        except Exception:
            pass
    try:
        combats_fn = _get_combats_fn()
        return bool(combats_fn(g, only_mine=True)) if combats_fn is not None else False
    except Exception:
        return False


def enemy_tags(g, tag=None, refresh=False):
    """纯只读返回当前处于交战状态的全部敌国 TAG 排序列表。"""
    rels = cb_hook("war_relations", war_relations)(g, tag, refresh=refresh)
    return sorted({w["enemy"] for w in rels})
