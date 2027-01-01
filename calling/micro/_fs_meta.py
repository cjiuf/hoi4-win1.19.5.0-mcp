# -*- coding: utf-8 -*-
"""前线态势基础元数据层：常量、缓存容器、门面透传钩子、VP/首都/模板与地形查询。"""
from __future__ import annotations

import os as _os
import re as _re
import sys
from typing import Any

import session_state as _SS

# 进攻、移动与止损的组织度/编制底线（原始游戏定点数换算后）
MIN_ATTACK_STR_PCT = 0.65
MIN_ATTACK_ORG = 32.0
MIN_ATTACK_ORG_PCT = 0.60
MOVE_ORG_PCT = 0.55
MOVE_STR_PCT = 0.65
HALT_STR_PCT = 0.55
HALT_ORG = 25.0

# 装甲/机动矛头模板关键字与地形基础战场宽度
SPEARHEAD_KEYS = (
    "panzer", "armor", "tank", "motor", "mechan", "mech",
    "semi_motor", "cavalry_armored",
)
WIDTH_BASE = {
    "plains": 70, "desert": 70, "forest": 60, "hills": 60,
    "mountain": 50, "marsh": 50, "jungle": 50, "urban": 80,
}

# CA-MOD 州级突破与规避权重（避免直撞马奇诺防线）
CA_PRIORITY_STATES = {
    "POL": {85: 240, 87: 220, 10: 260, 90: 160, 88: 160, 86: 140, 98: 180},
    "FRA": {29: 240, 785: 220, 16: 300, 15: 180},
    "BEL": {6: 220, 34: 220, 977: 220},
    "HOL": {7: 220, 35: 200, 36: 180},
    "SOV": {206: 220, 202: 220, 195: 220, 219: 260, 217: 200},
}
CA_AVOID_STATES = {
    "FRA": {28: -800, 17: -400, 18: -300, 27: -300, 735: -500, 21: -400},
    "SOV": {94: -350, 93: -250, 194: -350},
}

# 跨 tick 持久化缓存（原位注册至 session_state，切档/重启时统一清空）
_CAPITAL_CACHE = {}
_PEAK_ORG = {}
_PEAK_STR = {}
_TEMPLATE_CACHE = {}                 # (pid, tag) -> {模板名: 编制字典}
_SS.register_cache("movemicro._CAPITAL_CACHE", container=_CAPITAL_CACHE)
_SS.register_cache("movemicro._PEAK_ORG", container=_PEAK_ORG)
_SS.register_cache("movemicro._PEAK_STR", container=_PEAK_STR)
_SS.register_cache("movemicro._TEMPLATE_CACHE", container=_TEMPLATE_CACHE)

_VP_CACHE = None
_VP_RING_CACHE = None


def _fs_hook(name: str, default: Any) -> Any:
    """优先从 front_state 门面读取符号，确保测试对门面的 monkey-patch 自动透传。"""
    for mod_name in (
        f"{__package__}.front_state",
        "micro.front_state",
        "calling.micro.front_state",
    ):
        mod = sys.modules.get(mod_name)
        val = getattr(mod, name, default) if mod is not None else default
        if val is not default:
            return val
    return default


def _parse_state_vps(file_path: str) -> set[int]:
    """从单个 history/states/*.txt 文件中解析所有胜利点省份 ID。"""
    found: set[int] = set()
    try:
        with open(file_path, encoding="utf-8", errors="replace") as fh:
            txt = fh.read()
    except OSError:
        return found
    for match in _re.finditer(r"victory_points\s*=\s*\{([^}]*)\}", txt):
        nums = _re.findall(r"\d+", match.group(1))
        for idx in range(0, len(nums) - 1, 2):
            found.add(int(nums[idx]))
    return found


def _sync_vp_facades(attr: str, value: Any) -> None:
    """将缓存更新双向写回 front_state / movemicro 门面，避免标量重绑定造成门面陈旧。"""
    for mod_name in (
        f"{__package__}.front_state",
        "micro.front_state",
        "calling.micro.front_state",
        "movemicro",
        "calling.movemicro",
    ):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, attr):
            setattr(mod, attr, value)


def _vp_provinces():
    """扫描游戏安装目录的州脚本，返回全图胜利点省份集合并进程级缓存。"""
    global _VP_CACHE
    cur = _fs_hook("_VP_CACHE", _VP_CACHE)
    if cur is not None:
        return cur
    import mapdata
    out: set[int] = set()
    root = getattr(mapdata, "GAME", None)
    if root:
        state_dir = _os.path.join(root, "history", "states")
        try:
            for fn in _os.listdir(state_dir):
                if fn.endswith(".txt"):
                    out |= _parse_state_vps(_os.path.join(state_dir, fn))
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('micro._fs_meta._vp_provinces', _diag_e)
    _VP_CACHE = out
    _sync_vp_facades("_VP_CACHE", out)
    return out


def _vp_ring_bonus():
    """构造胜利点梯度加分表：VP 本体 +350，一跳邻省 +220，两跳邻省 +110。"""
    global _VP_RING_CACHE
    cur = _fs_hook("_VP_RING_CACHE", _VP_RING_CACHE)
    if cur is not None:
        return cur
    import mapdata
    adj = mapdata.build_adjacency()
    vps = _fs_hook("_vp_provinces", _vp_provinces)()
    bonus = {v: 350 for v in vps}
    ring1 = set()
    for v in vps:
        for n1 in adj.get(v, ()):
            if n1 not in bonus:
                bonus[n1] = 220
                ring1.add(n1)
    for n1 in ring1:
        for n2 in adj.get(n1, ()):
            if n2 not in bonus:
                bonus[n2] = 110
    _VP_RING_CACHE = bonus
    _sync_vp_facades("_VP_RING_CACHE", bonus)
    return bonus


def _capital_province(g):
    """查询本国首都所在省份 ID，并按游戏进程 pid 缓存以避免重复遍历州表。"""
    try:
        pid = g.p.pid
    except Exception:
        return None
    if pid in _CAPITAL_CACHE:
        return _CAPITAL_CACHE[pid] or None
    out = None
    try:
        import mapdata
        sid = int(g._homeland_state_id())
        st2p, _ = mapdata.load_state_provinces()
        provs = [p for p in (st2p.get(sid) or ()) if p]
        vps = _fs_hook("_vp_provinces", _vp_provinces)()
        vp_provs = [p for p in provs if p in vps]
        best = vp_provs if vp_provs else provs
        if best:
            out = sorted(best)[0]
    except Exception:
        out = None
    _CAPITAL_CACHE[pid] = out or 0
    return out


def _template_meta(g):
    """按 (pid, tag) 缓存当前国家的师编制字典（一线营与支援连）。"""
    try:
        tag = g.player().tag
        pid = g.p.pid
    except Exception:
        tag, pid = None, None
    key = (pid, tag)
    if key in _TEMPLATE_CACHE:
        return _TEMPLATE_CACHE[key]
    out = {}
    try:
        for row in g.template_composition(tag) or []:
            out[row.get("name")] = {
                "line": row.get("line") or {},
                "support": row.get("support") or {},
            }
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('micro._fs_meta._template_meta', _diag_e)
    _TEMPLATE_CACHE[key] = out
    return out


def _division_width(comp):
    """根据实际营编制估算单师战场宽度（炮兵 3 宽，其余 2 宽，限幅 10..28）。"""
    n = 0
    for k, c in (comp or {}).get("line", {}).items():
        n += int(c) * (3 if "artillery" in k else 2)
    return max(10, min(28, n or 20))


def _terrain_name(st, q):
    """提取省份 q 的地形名称字符串（兼容字符串与字典两种地形表格式）。"""
    t = st["terrain"].get(q)
    if isinstance(t, str):
        return t
    if isinstance(t, dict):
        return t.get("name") or t.get("type")
    return None


def _terrain_width(st, q, directions):
    """计算从 directions 个方向进攻省份 q 时的可用战场总宽度。"""
    name = (_fs_hook("_terrain_name", _terrain_name)(st, q) or "").lower()
    base = 70
    for k, v in WIDTH_BASE.items():
        if k in name:
            base = v
            break
    return base + 35 * max(0, int(directions) - 1)


def _state_of_province():
    """返回省份 ID -> 州 ID 的映射字典。"""
    import mapdata
    return mapdata.load_state_provinces()[1]


def _is_front_src(st, p):
    """判断源省 p 是否为前线省（位于 border 或邻接敌控/敌军驻守省）。"""
    if p in st["border"]:
        return True
    target = st["target_tag"]
    owners = st["owners"]
    theirs_by = st["theirs_by"]
    return any(owners.get(q) == target or theirs_by.get(q) for q in st["adj"].get(p, ()))


def _own_or_held(st, p):
    """判断省份 p 是否由己方/盟友控制，或已有我方师驻守。"""
    return st["owners"].get(p) in st["own_tags"] or bool(st["ours_by"].get(p))


def _enemy_state(st, q):
    """汇总目标省 q 内敌军的师数、平均组织度、断补深度与有补给师数。"""
    rows = st["theirs_by"].get(q, [])
    if not rows:
        return {"count": 0, "avg_org": 0.0, "avg_org_pct": 0.0, "oos": 0, "supplied": 0}
    n = len(rows)
    org = sum(r["org"] for r in rows)
    org_pct = sum(r["org_pct"] for r in rows)
    return {
        "count": n,
        "avg_org": round(org / n, 1),
        "avg_org_pct": round(org_pct / n, 3),
        "oos": max(int(r["oos"]) for r in rows),
        "supplied": sum(1 for r in rows if r["oos"] < 5),
    }


def _classify_roles(g, st):
    """法则 1：按编制将我方师分为 spearhead（装甲/摩步/机步）与 line_holder（步兵）。"""
    from domains._shared import DT_NAME, item_name
    p = g.p
    meta = _fs_hook("_template_meta", _template_meta)(g)
    div_width = _fs_hook("_division_width", _division_width)
    counts = {"spearhead": 0, "line_holder": 0}
    by_template = {}
    for r in st["ours"]:
        tmpl = r.get("template") or 0
        name = item_name(p, tmpl + DT_NAME) if tmpl else ""
        comp = meta.get(name) or {}
        text = (name + " " + " ".join((comp.get("line") or {}).keys())).lower()
        role = "spearhead" if any(k in text for k in SPEARHEAD_KEYS) else "line_holder"
        r["role"] = role
        r["template_name"] = name
        r["width"] = div_width(comp)
        counts[role] += 1
        by_template[name] = {"role": role, "width": r["width"]}
    st["role_of"] = {r["ptr"]: r["role"] for r in st["ours"]}
    return {
        "counts": counts,
        "templates": by_template,
        "spearhead_divisions": counts["spearhead"],
        "line_holder_divisions": counts["line_holder"],
    }
