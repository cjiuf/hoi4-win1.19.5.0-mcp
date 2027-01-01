# -*- coding: utf-8 -*-
"""战争目标（CWarGoal / CWarGoalType）读取、检索与外交动作目录。"""
from __future__ import annotations

import os
import struct
import sys
import time

import offsets as O
from session_state import make_facade_hook as _mk_facade_hook
dip_hook = _mk_facade_hook(("diplomacy", "calling.diplomacy"))
CO_TAG_INDEX = 0x08     # CCountry 内的 CCountryTag 索引（GER=1, POL=10 ...）

WARGOAL_NEEDS_STATES = (
    "take_state",
    "take_core_state",
    "take_claimed_state",
    "take_state_focus",
)

# CWarGoal 内部字段偏移（PE 1.19.5 与 1.19.4.1 实测一致）
WG_OWNER = 0x38
WG_TARGET = 0x3C
WG_TYPE = 0x40
WG_ID = 0x08

# CDiplomacyStatus+0x80 为该国当前所有活跃 CWarGoal* 的 CPdxArray（0.2ms O(1) 直读）
DP_WARGOALS = 0x80

_PTR_MIN = 0x10000
_PTR_MAX = 0x7F0000000000


def _is_valid_ptr(addr):
    """校验地址是否落在合理的用户态堆指针区间内。"""
    return _PTR_MIN < addr < _PTR_MAX


def _read_wargoal_type_name(p, w):
    """按当前平台布局读取单个 CWarGoalType* 的名称字符串。"""
    if sys.platform == "win32":
        # 1.19.5 PE: MSVC std::string 位于 +0x18（buffer）、+0x28（size）、+0x30（cap）
        sz = p.i64(w + 0x28)
        cap = p.i64(w + 0x30)
        if cap >= 16:
            if not (0 < sz < 200):
                return ""
            return p.read(p.u64(w + 0x18), sz).decode("utf-8", "replace")
        return p.read(w + 0x18, max(0, min(sz, 15))).decode("utf-8", "replace")
    return p.cstr(p.u64(w + 0x10))


def wargoal_types(g):
    """返回游戏中所有战争目标类型映射：name -> CWarGoalType*。"""
    p = g.p
    out = {}
    hits = list(g.oi.instances("CWarGoalType"))
    if not hits:
        # 刚重附着的进程可能尚未建索引，回退一次深扫避免报 unknown wargoal
        try:
            hits = list(g.oi.deep_instances("CWarGoalType"))
        except Exception:
            hits = []
    for w in hits:
        try:
            n = _read_wargoal_type_name(p, w)
        except Exception:
            continue
        if n and n.isprintable():
            out[n] = w
    return out


def tag_index(g, tag):
    """读取某国家对象内部的 CCountryTag 整数索引。"""
    return g.p.i32(g.country(tag).ptr + CO_TAG_INDEX)


def justify_wargoal(g, target_tag, wargoal="take_state", states=(), source_tag=None,
                    dry_run=False):
    """发起战争目标正当化（Windows PE 请使用 cmdwin.justify_wargoal）。"""
    return False, "diplomacy.justify_wargoal uses Linux ELF offsets; use cmdwin.justify_wargoal on Windows PE"


def _ensure_tags_map(g):
    """确保国家 tag_id -> TAG 映射就绪（兼容新实例尚未 _load_tags 的情况）。"""
    try:
        if hasattr(g, "_load_tags"):
            g._load_tags()
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('diplomacy_sub.wargoals._ensure_tags_map', _diag_e)
    tags = getattr(g, "_tags", None) or []
    id2tag = {}
    try:
        import combat
        if getattr(g, "p", None) is not None:
            id2tag = combat._country_id_map(g) or {}
    except Exception:
        id2tag = {}

    def _resolve(i):
        if i in id2tag:
            return id2tag[i]
        if 0 <= i < len(tags):
            return tags[i]
        return None

    return _resolve


def _ref_country_states_readable(g, p, count_fn, co_states, owner_tag):
    """核验参考国 CO_STATES 是否可读且计数 > 0，用于区分真实灭亡与离线轻量 mock。"""
    ref_tag = owner_tag
    if not ref_tag and hasattr(g, "player_tag"):
        try:
            ref_tag = g.player_tag()
        except Exception:
            ref_tag = None
    if not ref_tag:
        return True
    rc = g.country(ref_tag)
    rptr = getattr(rc, "ptr", None)
    if not rptr or not _is_valid_ptr(int(rptr)):
        return False
    return int(count_fn(p, int(rptr), co_states)) > 0


def _target_country_exists(g, target_tag, owner_tag=None):
    """O(1) 纯只读判定目标国家是否仍然存在（拥有 >= 1 州）；离线未填 CO_STATES 的 mock 保守返回 True。"""
    if not target_tag:
        return True
    p = getattr(g, "p", None)
    if p is None or not hasattr(g, "country"):
        return True
    try:
        from domains._shared import _count, CO_STATES
        if not _ref_country_states_readable(g, p, _count, CO_STATES, owner_tag):
            return True
        c = g.country(target_tag)
        cptr = getattr(c, "ptr", None)
        if not cptr or not _is_valid_ptr(int(cptr)):
            return True
        return int(_count(p, int(cptr), CO_STATES)) > 0
    except Exception:
        return True


def _decode_wargoal_obj(p, w, inv_types, resolve_tag, exists_fn=None):
    """把单个 CWarGoal* 指针解码为标准化字典。"""
    wid = p.u64(w + WG_ID)
    owner = p.i32(w + WG_OWNER)
    target = p.i32(w + WG_TARGET)
    tptr = p.u64(w + WG_TYPE)
    tname = inv_types.get(tptr)
    ow_tag = resolve_tag(owner)
    tg_tag = resolve_tag(target)
    tgt_exists = True if (exists_fn is None or not tg_tag) else bool(exists_fn(tg_tag))
    rec = {
        "ptr": hex(w),
        "id": wid,
        "owner_index": owner,
        "target_index": target,
        "owner_tag": ow_tag,
        "target_tag": tg_tag,
        "wargoal": tname,
        "target_exists": tgt_exists,
    }
    rec["valid"] = (
        bool(wid) and tname is not None
        and 0 <= owner < 4096 and 0 <= target < 4096
        and tgt_exists
    )
    if not tgt_exists:
        rec["invalid_reason"] = "target_annexed"
    rec["tags_resolved"] = bool(ow_tag and tg_tag)
    return rec


def _collect_wargoal_country_ptrs(g, tag):
    """收集需读取战争目标的国家对象指针列表。"""
    if tag:
        try:
            return [g.country(tag).ptr]
        except Exception:
            return []
    try:
        return list(g.country_ptrs() or [])
    except Exception:
        return []


def _read_dip_wargoal_ptrs(p, cptr, co_dip_off):
    """读取单个国家 CDiplomacyStatus+0x80 的 CWarGoal* 指针元组，返回 (ptrs, dip_ok)。"""
    try:
        dip_s = p.u64(cptr + co_dip_off)
        if not _is_valid_ptr(dip_s):
            return (), False
        data, _cap, sz = struct.unpack("<Qii", p.read(dip_s + DP_WARGOALS, 16))
        if not _is_valid_ptr(data) or sz <= 0 or sz > 256:
            return (), True
        return struct.unpack("<%dQ" % sz, p.read(data, sz * 8)), True
    except Exception:
        return (), False


def _decode_direct_ptrs(p, ptrs, seen, inv, resolve_tag, exists_fn, valid_only, out):
    """解码并过滤直读得到的 CWarGoal* 指针集合。"""
    decode_fn = dip_hook("_decode_wargoal_obj", _decode_wargoal_obj)
    for w in ptrs:
        if not _is_valid_ptr(w) or w in seen:
            continue
        seen.add(w)
        try:
            rec = decode_fn(p, w, inv, resolve_tag, exists_fn=exists_fn)
            rec["source"] = "CDiplomacyStatus+0x80"
            if valid_only and not rec["valid"]:
                continue
            out.append(rec)
        except Exception:
            continue


def country_wargoals_direct(g, tag=None, valid_only=True):
    """Windows 1.19.5 O(1) 权威纯只读直读：CCountry+0xF88 (CDiplomacyStatus) -> +0x80 CPdxArray<CWarGoal*>。

    返回 (records, ok)。ok=True 表示引擎结构直读成功（即使列表为空也证明确实无 CB）；
    ok=False 表示非 Windows 或底层指针不可读，应由调用方决定是否回退旧路径。
    """
    if sys.platform != "win32":
        return [], False
    p = getattr(g, "p", None)
    if p is None:
        return [], False

    c_ptrs = _collect_wargoal_country_ptrs(g, tag)
    if not c_ptrs:
        return [], False

    resolve_tag = dip_hook("_ensure_tags_map", _ensure_tags_map)(g)
    try:
        types = dip_hook("wargoal_types", wargoal_types)(g)
    except Exception:
        types = {}
    inv = {v: k for k, v in (types or {}).items()}
    exists_cache = {}
    exists_impl = dip_hook("_target_country_exists", _target_country_exists)

    def _exists(t):
        if t not in exists_cache:
            exists_cache[t] = exists_impl(g, t, owner_tag=tag)
        return exists_cache[t]

    co_dip_off = O.CO_DIPLOMACY_STATUS
    out = []
    seen = set()
    read_any_dip = False
    for cptr in c_ptrs:
        ptrs, dip_ok = _read_dip_wargoal_ptrs(p, cptr, co_dip_off)
        if dip_ok:
            read_any_dip = True
        if ptrs:
            _decode_direct_ptrs(p, ptrs, seen, inv, resolve_tag, _exists, valid_only, out)
    return out, read_any_dip


def _collect_rtti_wargoal_hits(g, deep):
    """从对象索引收集 live_instances 及可选 deep_instances 命中的 CWarGoal*。"""
    try:
        hits = list(g.oi.live_instances("CWarGoal"))
    except Exception:
        hits = []
    if not deep:
        return hits
    try:
        for a in g.oi.deep_instances("CWarGoal"):
            if a not in hits:
                hits.append(a)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('diplomacy_sub.wargoals._collect_rtti_wargoal_hits', _diag_e)
    return hits


def _append_rtti_wargoals(g, p, hits, seen, inv, resolve_tag, want_owner, valid_only, out):
    """解码 RTTI 扫描命中的 CWarGoal* 并按所有者和有效性过滤后追加到 out。"""
    decode_fn = dip_hook("_decode_wargoal_obj", _decode_wargoal_obj)
    exists_impl = dip_hook("_target_country_exists", _target_country_exists)
    exists_cache = {}

    def _exists(t):
        if t not in exists_cache:
            exists_cache[t] = exists_impl(g, t)
        return exists_cache[t]

    for w in hits:
        if w in seen:
            continue
        seen.add(w)
        try:
            rec = decode_fn(p, w, inv, resolve_tag, exists_fn=_exists)
            if want_owner is not None and rec["owner_index"] != want_owner:
                continue
            if valid_only and not rec["valid"]:
                continue
            out.append(rec)
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('diplomacy_sub.wargoals._append_rtti_wargoals', _diag_e)


def wargoals(g, tag=None, deep=None, valid_only=False):
    """读取所有活跃 CWarGoal 对象（Windows 1.19.5 优先 O(1) 直读 CDiplomacyStatus+0x80）。"""
    p = g.p
    resolve_tag = dip_hook("_ensure_tags_map", _ensure_tags_map)(g)
    direct_fn = dip_hook("country_wargoals_direct", country_wargoals_direct)
    direct_rows, direct_ok = direct_fn(g, tag=tag, valid_only=valid_only)
    if direct_ok and deep is not True:
        return direct_rows

    types = dip_hook("wargoal_types", wargoal_types)(g)
    inv = {v: k for k, v in types.items()}
    out = list(direct_rows)
    seen = {int(r["ptr"], 16) for r in out if isinstance(r.get("ptr"), str)}

    want_owner = dip_hook("tag_index", tag_index)(g, tag) if tag else None
    hits = _collect_rtti_wargoal_hits(g, deep)
    _append_rtti_wargoals(g, p, hits, seen, inv, resolve_tag, want_owner, valid_only, out)

    if deep is None and not direct_ok and not any(x["valid"] for x in out):
        # 快速 arena 扫描无有效命中时补做一次全可写内存深扫
        return dip_hook("wargoals", wargoals)(g, tag=tag, deep=True, valid_only=valid_only)
    return out


def _match_wargoal(rows, i_src, i_tgt):
    """从战争目标列表中匹配指定 (owner_index, target_index) 的首条记录。"""
    for w in rows:
        if w["owner_index"] == i_src and w["target_index"] == i_tgt:
            return w
    return None


def find_wargoal(g, target_tag, source_tag=None, deep=None):
    """查找发起国针对 target_tag 的有效宣战理由（CB），未找到返回 None。"""
    src = str(source_tag or g.player().tag).upper()
    tgt = str(target_tag).upper()
    ti_fn = dip_hook("tag_index", tag_index)
    i_src, i_tgt = ti_fn(g, src), ti_fn(g, tgt)

    direct_rows, direct_ok = dip_hook("country_wargoals_direct", country_wargoals_direct)(
        g, tag=src, valid_only=True
    )
    if direct_ok:
        hit = _match_wargoal(direct_rows, i_src, i_tgt)
        if hit is not None or deep is not True:
            return hit

    wg_fn = dip_hook("wargoals", wargoals)
    hit = _match_wargoal(wg_fn(g, tag=src, deep=deep, valid_only=True), i_src, i_tgt)
    if hit is not None or deep is False:
        return hit
    if deep is not True:
        now = time.time()
        if now - getattr(g, "_deep_wargoal_at", 0.0) <= 120.0:
            return None
        g._deep_wargoal_at = now
        return _match_wargoal(wg_fn(g, tag=src, deep=True, valid_only=True), i_src, i_tgt)
    return None


def declare_war(g, target_tag, wargoal_ptr=None, flag=0, dry_run=False):
    """宣战旧接口（Windows PE 请改用 cmdwin.declare_war）。"""
    return False, "diplomacy.declare_war uses Linux ELF offsets; use cmdwin.declare_war on Windows PE"


def _load_action_cache():
    """读取预生成的 diploactions 缓存（位于 calling/diploactions.json）。"""
    import safe_cache
    calling_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cache = os.path.join(calling_dir, "diploactions.pkl")
    if not safe_cache.exists(cache):
        return {}
    return safe_cache.load(cache)


def _pick_action_ctor(ctors):
    """从候选构造函数列表中优先选出带尺寸信息的 (addr, size)。"""
    for c in ctors:
        sizes = c.get("sizes") or []
        if sizes:
            return c.get("addr"), sizes[0]
    if ctors:
        return ctors[0].get("addr"), 112
    return None


def action_catalog():
    """返回所有外交动作类目录：{name: {vtable, ctor, size}}。"""
    raw = dip_hook("_load_action_cache", _load_action_cache)()
    out = {}
    allmap = raw.get("_all") if isinstance(raw, dict) else None
    if isinstance(allmap, dict):
        for name, info in allmap.items():
            pick = _pick_action_ctor(info.get("ctors") or [])
            if pick and pick[0]:
                out[name] = {"vtable": info.get("vtable"), "ctor": pick[0], "size": pick[1]}
    for name, info in (raw or {}).items():
        if name == "_all" or not isinstance(info, dict):
            continue
        if "ctor" in info and "size" in info:
            out[name] = {"vtable": info.get("vtable"), "ctor": info["ctor"], "size": info["size"]}
    return out


def build_action(g, action_class, target_tag, source_tag=None):
    """已停用的 Linux ELF 路径；Windows PE 请改用 cmdwin.send_diplomatic_action。"""
    return None, "diplomacy.build_action uses Linux ELF offsets; use cmdwin on Windows PE"


def send_action(g, action_class, target_tag, source_tag=None, dry_run=False):
    """已停用的 Linux ELF 路径；Windows PE 请改用 cmdwin.send_diplomatic_action。"""
    return False, "diplomacy.send_action uses Linux ELF offsets; use cmdwin on Windows PE"


def _filter_mock_wargoals(custom, tag, valid_only):
    """处理离线单测通过 g._mock_wargoals 注入的战争目标数据。"""
    raw = custom(tag) if callable(custom) else list(custom)
    want = str(tag).upper() if tag else None
    out = []
    for r in (raw or []):
        if not isinstance(r, dict):
            continue
        if want and str(r.get("owner_tag") or "").upper() != want:
            continue
        if valid_only and r.get("valid") is False:
            continue
        out.append(dict(r))
    return out


def country_wargoals_fast(g, tag=None, valid_only=True):
    """供 1.5s 轮询与红点 fast 巡检使用的 O(1) 纯只读 CB 查询（绝不触发全堆 deep_instances 慢扫）。

    返回 (rows, ok)。支持离线单测通过 `g._mock_wargoals` 注入。
    """
    custom = getattr(g, "_mock_wargoals", None)
    if custom is not None:
        return _filter_mock_wargoals(custom, tag, valid_only), True
    rows, ok = dip_hook("country_wargoals_direct", country_wargoals_direct)(
        g, tag=tag, valid_only=valid_only
    )
    return (rows, True) if ok else ([], False)


def wargoal_quote(g, target_tag, wargoal="take_state", state_ptrs=(), state_ids=(),
                  source_tag=None):
    """已停用的 Linux ptrace 询价路径；Windows PE 请调用 Game.wargoal_quote。"""
    return {"ok": False, "error": "diplomacy.wargoal_quote uses Linux ELF offsets; use Game.wargoal_quote on Windows PE"}
