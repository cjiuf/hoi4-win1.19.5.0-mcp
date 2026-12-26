"""战术学说数值引擎：基于游戏原生地形、堆叠、渡河、掘壕、包围与补给参数。

图论连通域与包围切口搜索已下沉至 `land_sub/doctrine_cuts.py`，本模块保留全部常量、
`Theatre` 战区只读快照、战斗修正/投入兵力计算及对外统一符号导出。
"""
from __future__ import annotations

import struct

from land_sub import doctrine_cuts as _DC
import mapdata
import offsets as O
import session_state as _SS

# common/terrain/00_terrain.txt (1.19.2)
TERRAIN = {
    "plains":   {"attack":  0.00, "width": 70, "support_width": 35, "move": 1.00},
    "desert":   {"attack":  0.00, "width": 70, "support_width": 35, "move": 1.05},
    "forest":   {"attack": -0.15, "width": 60, "support_width": 30, "move": 1.50},
    "hills":    {"attack": -0.25, "width": 70, "support_width": 35, "move": 1.50},
    "urban":    {"attack": -0.30, "width": 80, "support_width": 40, "move": 1.20},
    "jungle":   {"attack": -0.30, "width": 60, "support_width": 30, "move": 1.50},
    "marsh":    {"attack": -0.40, "width": 50, "support_width": 25, "move": 2.00},
    "mountain": {"attack": -0.50, "width": 50, "support_width": 25, "move": 2.00},
}
DEFAULT_TERRAIN = TERRAIN["plains"]

# common/defines/00_defines.lua
STACK_START     = 5
STACK_EXTRA     = 3
STACK_PENALTY   = -0.02
RIVER_PENALTY   = {"small": -0.30, "large": -0.60}
FORT_PENALTY    = -0.15
DIG_IN_FACTOR   = 0.02
ENCIRCLED_PEN   = -0.30
SUPPLY_GRACE_H  = _DC.SUPPLY_GRACE_H

# PE 1.19.5.0 偏移全部收敛至 offsets_win.py 单一真源
A_STR = O.COMBAT_A_STR
A_ORG = O.COMBAT_A_ORG
A_OOS = O.COMBAT_A_OOS
A_TMPL = O.COMBAT_A_TMPL
A_DIGIN = O.COMBAT_A_DIGIN
A_SUPPLY_RATIO = O.COMBAT_A_SUPPLY_RATIO
TMPL_COMBAT_BNS = O.TMPL_LINE_BNS
SUB_WIDTH = O.SUB_COMBAT_WIDTH
CO_ARMIES = O.CO_ARMIES
CO_CAPITAL_STATE = O.CO_CAPITAL_STATE
CARMY_PROVINCE = O.ORDER_CARMY_PROVINCE
PROV_ID = O.PROV_ID

FIND_CUT_MAX_CANDIDATES = _DC.FIND_CUT_MAX_CANDIDATES
FIND_CUT_MAX_TILES = _DC.FIND_CUT_MAX_TILES
FIND_CUT_TIME_BUDGET_MS = _DC.FIND_CUT_TIME_BUDGET_MS

components = _DC.components
find_pockets = _DC.find_pockets
cut_gain = _DC.cut_gain
cut_gain_set = _DC.cut_gain_set
_cut_candidates = _DC.cut_candidates


def _fx(p, a):
    return p.i64(a) / 1e5


def _clamp_supply_ratio(raw_pct):
    """将引擎百分制补给率（0~100+）夹紧防脏值，返回 (normalized_0_1, pct_0_100)。"""
    if raw_pct is None:
        return 1.0, 100.0
    try:
        val = float(raw_pct)
    except (TypeError, ValueError):
        return 1.0, 100.0
    if not (0.0 <= val <= 200.0):
        return 1.0, 100.0
    clamped = max(0.0, min(150.0, val))
    return round(clamped / 100.0, 4), round(clamped, 1)


_width_cache = {}
_SS.register_cache("doctrine._width_cache", container=_width_cache)


def division_width(g, d):
    """计算单个师的战斗宽度：遍历其模板战斗营数组求和（按 (pid, tmpl) 缓存）。"""
    p = g.p
    try:
        tmpl = int(p.u64(d + A_TMPL))
    except Exception:
        return 20.0
    if not tmpl:
        return 20.0
    key = (getattr(p, "pid", None), tmpl)
    if key in _width_cache:
        return _width_cache[key]
    w = 0.0
    try:
        from domains._shared import _arr
        for su in _arr(p, tmpl, TMPL_COMBAT_BNS):
            if not su:
                continue
            bw = _fx(p, su + SUB_WIDTH)
            if 0.0 < bw <= 20.0:
                w += bw
    except Exception:
        w = 0.0
    w = round(w if w > 0.0 else 20.0, 2)
    _width_cache[key] = w
    return w


def stack_limit(directions):
    """单方向 5 师、每增 1 进攻方向 +3 师的无堆叠惩罚上限。"""
    return STACK_START + STACK_EXTRA * max(0, directions - 1)


def width_limit(terrain_name, directions):
    t = TERRAIN.get(terrain_name, DEFAULT_TERRAIN)
    return t["width"] + t["support_width"] * max(0, directions - 1)


class Theatre:
    """战区拓扑与师级态只读快照。全程纯只读（0 注入），优先走 fastmem + read_scope。"""

    def __init__(
        self,
        g,
        enemies,
        *,
        controllers=None,
        adj=None,
        ptype=None,
        terrain=None,
        rivers=None,
        st2p=None,
    ):
        from read_scope import enter_read_scope
        import fastmem as _fm

        self.g, self.p = g, g.p
        self.enemies = {str(t).upper() for t in (enemies or ()) if t}
        self.me = g.player_tag()

        with enter_read_scope(g):
            ctrl = dict(controllers) if controllers is not None else (mapdata.province_controller_map(g) or {})
            self.controllers = ctrl
            self.owners = ctrl
            self.adj = adj if adj is not None else mapdata.build_adjacency()
            self.ptype = ptype if ptype is not None else mapdata.load_definitions()[1]
            self.terrain = terrain if terrain is not None else mapdata.load_terrain()
            self.rivers = rivers if rivers is not None else mapdata.build_rivers()

            self.my_divs, self.enemy_divs = {}, {}
            self.div_prov = {}
            self.oos, self.supply, self.supply_pct = {}, {}, {}

            self._load_my_divs(_fm)
            self._load_enemy_divs(_fm)
            self.enemy_land = {
                q for q, o in self.controllers.items()
                if o in self.enemies and self.ptype.get(q) == "land"
            }
            self.capitals = self._resolve_capitals(st2p)

    def _load_my_divs(self, fm):
        from domains._shared import _arr
        try:
            my_ptrs = list(_arr(self.p, self.g.player().ptr, CO_ARMIES) or ())
        except Exception:
            my_ptrs = []
        for d, pid, _oos in self._read_divs_batch(fm, my_ptrs, with_oos=False):
            if pid is not None:
                self.my_divs.setdefault(pid, []).append(d)
                self.div_prov[d] = pid

    def _load_enemy_divs(self, fm):
        from domains._shared import _arr
        all_enemy_ptrs = []
        for t in sorted(self.enemies):
            try:
                c = self.g.country(t)
                all_enemy_ptrs.extend(_arr(self.p, c.ptr, CO_ARMIES) or ())
            except Exception:
                continue
        valid_enemy_ptrs = []
        for d, pid, oos_val in self._read_divs_batch(fm, all_enemy_ptrs, with_oos=True):
            if pid is not None:
                self.enemy_divs.setdefault(pid, []).append(d)
                self.div_prov[d] = pid
                self.oos[d] = max(0, int(oos_val)) if (0 <= int(oos_val) <= 3650) else 0
                valid_enemy_ptrs.append(d)
        self._fill_enemy_supply(fm, valid_enemy_ptrs)

    def _resolve_capitals(self, st2p):
        if st2p is None:
            st2p, _ = mapdata.load_state_provinces()
        capitals = set()
        for t in sorted(self.enemies):
            try:
                cap_state = int(self.p.i32(self.g.country(t).ptr + CO_CAPITAL_STATE))
            except Exception:
                continue
            if 0 < cap_state < 100000:
                capitals |= {q for q in st2p.get(cap_state, ()) if q in self.enemy_land}
        if not capitals and self.enemy_land:
            comps = components(self.enemy_land, self.adj)
            if comps:
                capitals |= max(comps, key=len)
        return capitals

    def _read_divs_batch(self, fm, div_ptrs, *, with_oos=False):
        """优先调用 fastmem.read_divisions_batch，不可用或极简桩缺失 vtable 时自动回落纯 Python。"""
        if not div_ptrs:
            return []
        p = self.p
        try:
            rows = fm.read_divisions_batch(
                p, div_ptrs,
                off_prov_ptr=CARMY_PROVINCE,
                off_prov_id=PROV_ID,
                off_oos=A_OOS if with_oos else -1,
            )
        except Exception:
            rows = None
        if rows is not None and any(r is not None for r in rows):
            return [(r["ptr"], r.get("prov"), r.get("oos", 0)) for r in rows if r is not None]
        out = []
        for d in div_ptrs:
            pid = self._prov_of(d)
            oos_val = 0
            if with_oos and pid is not None:
                try:
                    oos_val = p.i32(d + A_OOS)
                except Exception:
                    oos_val = 0
            out.append((d, pid, oos_val))
        return out

    def _fill_enemy_supply(self, fm, enemy_ptrs):
        """批量读取敌师补给率（A_SUPPLY_RATIO，0~100 百分制）并夹紧归一化，带纯 Python 回落。"""
        if not enemy_ptrs:
            return
        p = self.p
        try:
            raw_batch = fm.read_batch(p, [(int(d) + A_SUPPLY_RATIO, 8) for d in enemy_ptrs])
        except Exception:
            raw_batch = None
        if raw_batch is not None and len(raw_batch) == len(enemy_ptrs):
            for d, raw in zip(enemy_ptrs, raw_batch):
                raw_pct = struct.unpack("<q", raw[:8])[0] / 1e5 if (raw and len(raw) >= 8) else None
                self.supply[d], self.supply_pct[d] = _clamp_supply_ratio(raw_pct)
            return
        for d in enemy_ptrs:
            try:
                raw_pct = _fx(p, d + A_SUPPLY_RATIO)
            except Exception:
                raw_pct = None
            self.supply[d], self.supply_pct[d] = _clamp_supply_ratio(raw_pct)

    def _prov_of(self, d):
        try:
            pr = self.p.u64(d + CARMY_PROVINCE)
            return self.p.i32(pr + PROV_ID) if pr else None
        except Exception:
            return None

    def terrain_of(self, pid):
        return self.terrain.get(pid, "plains")

    def river(self, a, b):
        return mapdata.river_between(self.rivers, a, b)


# ---------------------------------------------------------------- 进攻与兵力投入数学
def attack_modifier(th, tile, from_provinces, n_divisions, fort_level=0):
    """计算进攻方的地形、渡河、要塞与堆叠综合修正倍率。"""
    t = TERRAIN.get(th.terrain_of(tile), DEFAULT_TERRAIN)
    mult = 1.0 + t["attack"]
    parts = ["terrain %s %+.0f%%" % (th.terrain_of(tile), t["attack"] * 100)]

    best_river = None
    for src in from_provinces:
        r = th.river(src, tile)
        pen = RIVER_PENALTY.get(r, 0.0)
        if best_river is None or pen > best_river[1]:
            best_river = (r, pen)
    if best_river and best_river[1] < 0:
        mult += best_river[1]
        parts.append("river(%s) %+.0f%%" % (best_river[0], best_river[1] * 100))

    if fort_level:
        mult += FORT_PENALTY * fort_level
        parts.append("fort x%d %+.0f%%" % (fort_level, FORT_PENALTY * fort_level * 100))

    lim = stack_limit(len(from_provinces))
    if n_divisions > lim:
        over = n_divisions - lim
        mult += STACK_PENALTY * over
        parts.append("stacking %d>%d %+.0f%%" % (n_divisions, lim, STACK_PENALTY * over * 100))

    return max(mult, 0.05), parts


def defender_modifier(th, tile, pocketed_divs):
    """计算防守方的掘壕加成与断补包围惩罚倍率。"""
    p = th.p
    defs_ = th.enemy_divs.get(tile, ())
    mult, parts = 1.0, []
    if defs_:
        dig = max((_fx(p, d + A_DIGIN) for d in defs_), default=0.0)
        if dig > 0:
            mult += DIG_IN_FACTOR * dig
            parts.append("entrenchment %.1f %+.0f%%" % (dig, DIG_IN_FACTOR * dig * 100))
    cut = [d for d in defs_ if d in pocketed_divs and th.oos.get(d, 0) > 0]
    if cut:
        days = max(th.oos.get(d, 0) for d in cut)
        mult += ENCIRCLED_PEN
        parts.append("out_of_supply %dd %+.0f%%" % (days, ENCIRCLED_PEN * 100))
    return max(mult, 0.05), parts


def commit(th, tile, candidates, power_of):
    """按多方向优先、严格不超堆叠上限与战斗宽度的原则挑选进攻师。"""
    by_dir = {}
    for d in candidates:
        by_dir.setdefault(th.div_prov.get(d), []).append(d)
    for v in by_dir.values():
        v.sort(key=power_of, reverse=True)

    dirs = [k for k in by_dir if k is not None]
    chosen, used_w = [], 0.0
    for k in sorted(dirs, key=lambda kk: power_of(by_dir[kk][0]), reverse=True):
        d = by_dir[k][0]
        w = division_width(th.g, d)
        ndirs = len({th.div_prov[x] for x in chosen} | {k})
        if len(chosen) + 1 > stack_limit(ndirs) or used_w + w > width_limit(th.terrain_of(tile), ndirs):
            continue
        chosen.append(d)
        used_w += w
    rest = sorted((d for k in by_dir for d in by_dir[k][1:]), key=power_of, reverse=True)
    ndirs = len({th.div_prov[x] for x in chosen}) or 1
    for d in rest:
        w = division_width(th.g, d)
        if len(chosen) + 1 > stack_limit(ndirs) or used_w + w > width_limit(th.terrain_of(tile), ndirs):
            break
        chosen.append(d)
        used_w += w
    return chosen, used_w, len({th.div_prov[x] for x in chosen})


def find_cut(
    th,
    already_pocketed,
    max_tiles=FIND_CUT_MAX_TILES,
    max_candidates=FIND_CUT_MAX_CANDIDATES,
    depth=3,
    time_budget_ms=FIND_CUT_TIME_BUDGET_MS,
):
    return _DC.find_cut(
        th, already_pocketed, TERRAIN, DEFAULT_TERRAIN,
        max_tiles=max_tiles, max_candidates=max_candidates,
        depth=depth, time_budget_ms=time_budget_ms,
    )


def find_cuts(
    th,
    already_pocketed,
    *,
    max_results=3,
    min_trapped=1,
    max_tiles=FIND_CUT_MAX_TILES,
    max_candidates=FIND_CUT_MAX_CANDIDATES,
    depth=3,
    time_budget_ms=FIND_CUT_TIME_BUDGET_MS,
):
    return _DC.find_cuts(
        th, already_pocketed, TERRAIN, DEFAULT_TERRAIN,
        max_results=max_results, min_trapped=min_trapped,
        max_tiles=max_tiles, max_candidates=max_candidates,
        depth=depth, time_budget_ms=time_budget_ms,
    )
