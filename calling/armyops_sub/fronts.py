# -*- coding: utf-8 -*-
"""前线识别（CFront）、连通敌区判定（0xD57D90）、画前线与进攻目标省计算。"""
from __future__ import annotations

import collections
import struct
import time

import cmdwin

from . import constants as C
from session_state import make_facade_hook as _mk_facade_hook
aw_hook = _mk_facade_hook(("armyops_win", "calling.armyops_win"))
from .groups import (
    _mkptrarray,
    _prov_ids,
    _ptrs,
    _tagbuf,
    orders_groups,
    owned_provinces,
    theatres,
)
from .orders_read import assign_to_order, orders


def fronts(g, country=None):
    """枚举国家全部战区的 CFront 及其分段与省份。"""
    p, out = g.p, []
    for th in aw_hook("theatres", theatres)(g, country):
        for f in _ptrs(p, th, C.CO_FRONTS):
            handle = list(struct.unpack("<ii", p.read(f + C.FRONT_HANDLE, 8)))
            secs = [
                {"ptr": s, "id": p.i32(s + C.SEC_ID), "provinces": _prov_ids(p, s, C.SEC_PROVS)}
                for s in _ptrs(p, f, C.FRONT_SECTIONS)
            ]
            out.append({
                "ptr": f, "handle": handle, "theatre": th,
                "provinces": _prov_ids(p, f, C.FRONT_PROVS), "sections": secs,
            })
    return out


def _read_province_areas(g, p, mine, theirs, own_u, enemy_u):
    """读取双方省的 CControllerArea* 并建立分桶映射。"""
    prov_area, area_groups, base_owner = {}, {}, {}
    for side_set, side_tag in ((mine, own_u), (theirs, enemy_u)):
        for pid in side_set:
            base_owner[pid] = side_tag
            if pid not in prov_area:
                try:
                    pr = g.province_ptr(int(pid))
                    prov_area[pid] = int(p.u64(pr + 0xD0)) if pr and pr > 0x10000 else 0
                except Exception:
                    prov_area[pid] = 0
            a = prov_area[pid]
            if a > 0x10000:
                area_groups.setdefault(a, []).append(pid)
    return prov_area, area_groups, base_owner


def _resolve_area_owners(g, area_groups, base_owner):
    """按「首都锚定优先 -> 多数票」判定每个 CControllerArea* 的唯一实时归属国。"""
    caps = {}
    try:
        import mapdata as _md_cap
        caps = _md_cap.capital_provinces(g) or {}
    except Exception:
        caps = {}
    area_owner = {}
    for a, pids in area_groups.items():
        cap_hits = collections.Counter(
            str(caps[x]).upper() for x in pids
            if caps.get(x) and str(caps[x]).upper() == base_owner.get(x)
        )
        if len(cap_hits) == 1:
            area_owner[a] = next(iter(cap_hits))
        else:
            votes = collections.Counter(base_owner[x] for x in pids if x in base_owner)
            if votes:
                area_owner[a] = votes.most_common(1)[0][0]
    return area_owner


def _live_side_provinces(g, own_tag, enemy_tag):
    """返回 (mine, theirs, prov_area_map)，融合实时战时双向占领态（CProvince+0xD0）。"""
    p = getattr(g, "p", None)
    own_u = str(own_tag or g.player_tag()).upper()
    enemy_u = str(enemy_tag or "").upper()
    _owned = aw_hook("owned_provinces", owned_provinces)
    mine = set(sum(_owned(g, own_u).values(), []))
    theirs = set(sum(_owned(g, enemy_u).values(), []))
    cmap_ok = False
    try:
        import mapdata as _md
        cmap = _md.province_controller_map(g) or {}
        if cmap:
            cmap_ok = True
            mine = {int(pid) for pid, t in cmap.items() if str(t or "").upper() == own_u}
            theirs = {int(pid) for pid, t in cmap.items() if str(t or "").upper() == enemy_u}
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('armyops_sub.fronts._live_side_provinces', _diag_e)
    if cmap_ok and (not mine or not theirs):
        return mine, theirs, {}
    if p is None or not hasattr(g, "province_ptr"):
        return mine, theirs, {}

    prov_area, area_groups, base_owner = _read_province_areas(g, p, mine, theirs, own_u, enemy_u)
    area_owner = _resolve_area_owners(g, area_groups, base_owner)
    if area_owner:
        new_mine = {pid for pid in (mine | theirs) if area_owner.get(prov_area.get(pid, 0), base_owner.get(pid)) == own_u}
        new_theirs = {pid for pid in (mine | theirs) if area_owner.get(prov_area.get(pid, 0), base_owner.get(pid)) == enemy_u}
        mine = new_mine or mine
        theirs = new_theirs or theirs
    return mine, theirs, prov_area


def _section_row_for_enemy(f, si, s, f_ctx, matched_enemy_provs, mine, theirs, adj):
    """计算一条 CFront 分段对指定敌国的精确边界交集与 0..100000 切片区间。"""
    sec_provs = list(s["provinces"])
    touch = [x for x in sec_provs if x in mine and any(n in theirs for n in adj.get(x, ()))]
    if not touch:
        return None
    touch_set, n_sec = set(touch), len(sec_provs)
    idxs = [i for i, pv in enumerate(sec_provs) if pv in touch_set]
    if idxs and n_sec > 0:
        sub_from = max(0, min(C.FULL, int(C.FULL * min(idxs) / n_sec)))
        sub_to = max(sub_from, min(C.FULL, int(C.FULL * (max(idxs) + 1) / n_sec)))
    else:
        sub_from, sub_to = 0, C.FULL
    row = {
        "front": f["ptr"], "front_handle": f["handle"], "section": s["id"],
        "section_index": si, "section_provinces": sec_provs, "enemy_border_indices": idxs,
        "slice_from": sub_from, "slice_to": sub_to, "border_provinces": sorted(touch),
    }
    if f_ctx > 0x10000:
        row["front_area"] = hex(f_ctx)
    if matched_enemy_provs is not None:
        row["matched_enemy_provs"] = int(matched_enemy_provs)
    return row


def fronts_towards(g, enemy_tag, own_tag=None):
    """返回真正接壤 `enemy_tag` 的全部 CFront 分段及精准切片区间。"""
    import mapdata
    own_tag = str(own_tag or g.player_tag()).upper()
    enemy_tag = str(enemy_tag or "").upper()
    mine, theirs, prov_area = _live_side_provinces(g, own_tag, enemy_tag)
    adj = mapdata.build_adjacency()
    p = getattr(g, "p", None)
    enemy_areas = {a for pid in theirs for a in (prov_area.get(pid),) if a and a > 0x10000}
    og_sample = None
    try:
        ogs0 = aw_hook("orders_groups", orders_groups)(g, g.country(own_tag))
        og_sample = ogs0[0] if ogs0 else None
    except Exception:
        og_sample = None

    out = []
    for f in aw_hook("fronts", fronts)(g, g.country(own_tag)):
        fptr = int(f.get("ptr") or 0)
        f_ctx = 0
        if p is not None and fptr > 0x10000:
            try:
                f_ctx = int(p.u64(fptr + 0x70))
            except Exception:
                f_ctx = 0
        matched_enemy_provs = None
        if f_ctx > 0x10000 and enemy_areas:
            matched_areas = {a for a in enemy_areas if area_matches_front(p, f_ctx, a, og=og_sample)}
            if not matched_areas:
                continue
            matched_enemy_provs = sum(1 for pid in theirs if prov_area.get(pid) in matched_areas)
        for si, s in enumerate(f["sections"]):
            row = _section_row_for_enemy(f, si, s, f_ctx, matched_enemy_provs, mine, theirs, adj)
            if row is not None:
                out.append(row)
    return out


def _stores_vtable(g, rva, vt, span=0x180):
    """校验镜像偏移 rva 处是否为合法函数入口且写入预期虚表 vt。"""
    try:
        blob = g.p.read(g.p.base + int(rva), span)
    except Exception:
        return False
    if not any(blob.startswith(pr) for pr in C._PROLOGUES):
        return False
    for i in range(len(blob) - 7):
        if blob[i:i + 3] == b"\x48\x8d\x05" and int(rva) + i + 7 + struct.unpack_from("<i", blob, i + 3)[0] == vt:
            return True
        if blob[i:i + 3] == b"\x48\xc7\x01" and struct.unpack_from("<I", blob, i + 3)[0] == vt:
            return True
        if blob[i:i + 2] == b"\x48\xb8" and struct.unpack_from("<Q", blob, i + 2)[0] == vt:
            return True
    return False


def front_context(g, root_order):
    """调用引擎 0x10BB5A0(root_order) 获取前线关联的 frontCtx 令牌。"""
    if not root_order:
        return 0
    try:
        return int(g.call(g.p.base + C.FN_ORDER_FRONT_CTX, (int(root_order),), absolute=True, force=True) or 0)
    except Exception:
        return 0


def _area_component(p, area_ptr, idx):
    """复现引擎 0xD57DD6：取 CControllerArea 在国家/战区索引 idx 下的敌对连通组件指针。"""
    if not area_ptr or area_ptr < 0x10000 or idx < 0:
        return 0
    try:
        e0_cnt = int(p.i32(area_ptr + 0xEC))
        e0_data = int(p.u64(area_ptr + 0xE0)) if 0 < idx < e0_cnt <= 4096 or (idx == 0 < e0_cnt <= 4096) else 0
        if e0_data < 0x10000:
            return 0
        slot = int(p.i32(e0_data + 4 * idx))
        c8_cnt = int(p.i32(area_ptr + 0xD4))
        c8_data = int(p.u64(area_ptr + 0xC8)) if 0 <= slot < c8_cnt <= 4096 else 0
        return int(p.u64(c8_data + 8 * slot)) if c8_data >= 0x10000 else 0
    except Exception:
        return 0


def _og_area_index(p, og):
    """复现引擎 0xC450A0(og) -> *arg3 战区索引。"""
    if not og:
        return 0
    try:
        th = int(p.u64(int(og) + C.OG_THEATRE))
        if th > 0x10000:
            v110 = int(p.i32(th + 0x110))
            if v110 > 0:
                return v110
            v48 = int(p.i32(th + 0x48))
            if v48 > 0:
                return v48
        return max(0, int(p.i32(int(og) + 0x3C)))
    except Exception:
        return 0


def area_matches_front(p, root_area, prov_area, og=None):
    """100% 纯只读复现引擎 0xD57D90(root_area, prov_area, 0xC450A0(og))。"""
    if not root_area or not prov_area:
        return False
    if int(root_area) == int(prov_area):
        return True
    idx = _og_area_index(p, og)
    ca = _area_component(p, int(root_area), idx)
    if not ca:
        return False
    cb = _area_component(p, int(prov_area), idx)
    return bool(cb and ca == cb)


def front_context_readonly(g, root_order):
    """纯只读获取前线订单对应的敌方 CControllerArea*（优先走 CFront+0x70）。"""
    p = g.p
    if not root_order:
        return 0
    try:
        fh = list(struct.unpack("<ii", p.read(int(root_order) + 0x258, 8)))
        if fh[0] == C.HANDLE_FRONT and fh[1] > 0:
            for f in aw_hook("fronts", fronts)(g):
                if f.get("handle") == fh:
                    ctx = int(p.u64(int(f["ptr"]) + 0x70))
                    if ctx > 0x10000:
                        return ctx
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('armyops_sub.fronts.front_context_readonly', _diag_e)
    return 0


def filter_front_provinces(g, provinces, ctx, og=None):
    """仅保留被引擎 0xD57D90 接受的敌方目标省。"""
    p = g.p
    if not ctx:
        return list(provinces)
    out = []
    for pid in provinces or []:
        try:
            pa = p.u64(g.province_ptr(int(pid)) + 0xD0)
            if area_matches_front(p, ctx, pa, og=og):
                out.append(int(pid))
        except Exception:
            continue
    return out


def _assign_after_front_draw(g, og, divisions, before):
    """等待新画的 type-2 前线订单落地并立刻通过 COrderAssignCommand 挂载师。"""
    oid, deadline = 0, time.time() + 4.0
    _orders = aw_hook("orders", orders)
    while time.time() < deadline:
        fresh = [o for o in _orders(g, og) if o["id"] not in before and o["type"] == 2]
        if fresh:
            oid = fresh[-1]["id"]
            break
        time.sleep(0.1)
    if oid:
        aok, aerr = aw_hook("assign_to_order", assign_to_order)(g, og, oid, [int(d) for d in divisions])
    else:
        aok, aerr = False, "the engine never created the order"
    g._last_front_assign = {"order_id": oid, "ok": bool(aok), "error": aerr}


def draw_front_line(g, og, front, section=None, frm=0, to=C.FULL, divisions=None, submit=True):
    """为集团军绘制一条 CFront 分段前线订单并在 submit=True 时自动分派师。"""
    p = g.p
    if isinstance(front, dict):
        front = front["ptr"]
    if not front:
        return False, "no CFront", 0
    if section is None:
        secs = _ptrs(p, front, C.FRONT_SECTIONS)
        if not secs:
            return False, "the front has no sections", 0
        section = p.i32(secs[0] + C.SEC_ID)
    own = g._inj is None
    if own:
        g.attach()
    try:
        hp = _tagbuf(g, p.read(front + C.FRONT_HANDLE, 8))
        darr = _mkptrarray(g, [int(d) for d in divisions]) if divisions else 0
        cmd = cmdwin.alloc(g, C.NR_SIZE)
        p.write(cmd, b"\0" * C.NR_SIZE)
        g.call(p.base + C.FN_NEW_ROOT_CMD, (cmd, og, hp, int(section), int(frm), int(to), darr, 0), absolute=True, force=True)
        if p.i32(cmd + 0x50) != int(section):
            return False, "section field +0x50 = %d, expected %d" % (p.i32(cmd + 0x50), int(section)), cmd
        if p.read(cmd + 0x48, 8) != p.read(front + C.FRONT_HANDLE, 8):
            return False, "front handle was not copied into +0x48", cmd
        if not g.call(p.base + C.NR_CANEXE, (cmd, 0), absolute=True, force=True) & 0xFF:
            return False, "CanExecute false", cmd
        if submit:
            before = {o["id"] for o in aw_hook("orders", orders)(g, og)}
            cmdwin.attach_fake_vtable(g, cmd, C.NR_VT)
            pr = cmdwin.post_drained(g, cmd, seconds=2.0)
            if not (pr.get("posted") if isinstance(pr, dict) else pr):
                return False, "Post refused the command", cmd
            if divisions:
                _assign_after_front_draw(g, og, divisions, before)
        g._last_front_cmd = cmd
        return True, "", cmd
    finally:
        if own:
            g.detach()


def target_provinces(g, enemy_tag, depth=2, own_tag=None):
    """计算距边界至少 depth 步的敌国纵深目标省列表（不足则自动逐级降级至 0）。"""
    import mapdata
    own_tag = str(own_tag or g.player_tag()).upper()
    enemy_tag = str(enemy_tag or "").upper()
    mine, theirs, _ = _live_side_provinces(g, own_tag, enemy_tag)
    if not theirs:
        return []
    adj = mapdata.build_adjacency()
    dist = {x: 0 for x in theirs if any(n in mine for n in adj.get(x, ()))}
    q = collections.deque(dist)
    while q:
        u = q.popleft()
        for v in adj.get(u, ()):
            if v in theirs and v not in dist:
                dist[v] = dist[u] + 1
                q.append(v)
    if not dist:
        return []
    for d_try in range(max(0, int(depth)), -1, -1):
        hits = sorted(x for x, d in dist.items() if d >= d_try)
        if hits:
            return hits
    return []


def target_line(g, enemy_tag, depth="full", own_tag=None):
    """计算敌国领土内用于进攻线的目标省份列表。"""
    import mapdata
    if own_tag is None:
        own_tag = g.player().tag
    owners = mapdata.live_province_map(g)
    adj = mapdata.build_adjacency()
    _, ptype = mapdata.load_definitions()
    enemy = {pid for pid, t in owners.items() if t == enemy_tag and ptype.get(pid) == "land"}
    if not enemy:
        return []
    start = [pid for pid in enemy if any(owners.get(n) == own_tag and ptype.get(n) == "land" for n in adj.get(pid, ()))]
    dist = {p0: 0 for p0 in (start or sorted(enemy)[:1])}
    q = collections.deque(dist)
    while q:
        cur = q.popleft()
        for n in adj.get(cur, ()):
            if n in enemy and n not in dist:
                dist[n] = dist[cur] + 1
                q.append(n)
    if depth == "full":
        top = max(dist.values())
        return sorted(p0 for p0, d in dist.items() if d == top)
    d_int = int(depth)
    return sorted(p0 for p0, d in dist.items() if d == d_int) or sorted(dist, key=dist.get)[-1:]
