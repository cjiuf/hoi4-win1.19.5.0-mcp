# -*- coding: utf-8 -*-
"""静态地图文件解析与缓存：省份定义、地形、河流、州归属、邻接图、质心、机场落点与球面距离。"""
from __future__ import annotations

import math
import os
import re
import struct
import sys

import config
import session_state as _SS

from session_state import make_facade_hook as _mk_facade_hook
md_hook = _mk_facade_hook(("mapdata", "calling.mapdata"))
_NP = None


def _np():
    """惰性加载 numpy：仅在冷建 BMP 地图/河流/质心缓存时导入，避免冷启动耗时 ~350 ms。"""
    global _NP
    cur = md_hook("_NP", _NP)
    if cur is not None:
        return cur
    import numpy as _numpy
    _NP = _numpy
    for mod_key in ("mapdata", "calling.mapdata"):
        mod = sys.modules.get(mod_key)
        if mod is not None and hasattr(mod, "_NP"):
            mod._NP = _numpy
    return _NP


GAME = config.game_dir(required=False)
# 保持与原 calling/mapdata.py 同目录基准（calling/），确保既有磁盘缓存路径完全一致
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(HERE, "mapadj.pkl")
TERRAIN_CACHE = os.path.join(HERE, "mapterrain.pkl")
RIVER_CACHE = os.path.join(HERE, "maprivers.pkl")
STATE_CACHE = os.path.join(HERE, "mapstates.pkl")
CENTROID_CACHE = _SS.state_path("mapcentroids.pkl")
AIRBASE_PROV_CACHE = _SS.state_path("mapairbases.pkl")
MAP_SCALE_PIXEL_TO_KM = 7.114

# 静态地图数据在单局内不会变化，按进程缓存避免微操每 tick 重复读盘（原耗时 ~65 ms）
_MEM = {}


def _resolve_game(game):
    """未显式传入游戏目录时，透传门面 mapdata.GAME（支持单测 monkey-patch）。"""
    return md_hook("GAME", GAME) if game is None else game


def _once(key, fn):
    """按进程缓存静态解析结果，与门面 mapdata._MEM 共享同一字典实例。"""
    mem = md_hook("_MEM", _MEM)
    if key not in mem:
        mem[key] = fn()
    return mem[key]


def _load_definitions_raw(game=None):
    """解析 map/definition.csv，返回 (rgb -> prov_id, prov_id -> type)。"""
    gdir = _resolve_game(game)
    col2id, ptype = {}, {}
    with open(os.path.join(gdir, "map", "definition.csv"), encoding="latin-1") as f:
        for line in f:
            parts = line.strip().split(";")
            if len(parts) < 8:
                continue
            try:
                pid, r, gg, b = int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3])
            except ValueError:
                continue
            col2id[(r, gg, b)] = pid
            ptype[pid] = parts[4]
    return col2id, ptype


def _load_terrain_raw(game=None):
    """解析 map/definition.csv 第 7 列，返回 prov_id -> 地形名称映射。"""
    gdir = _resolve_game(game)
    out = {}
    with open(os.path.join(gdir, "map", "definition.csv"), encoding="latin-1") as f:
        for line in f:
            parts = line.strip().split(";")
            if len(parts) < 8:
                continue
            try:
                out[int(parts[0])] = parts[6]
            except ValueError:
                continue
    return out


def _read_bmp_indexed(path):
    """读取 8-bit 调色板 BMP，返回 (h, w) uint8 索引二维数组。"""
    with open(path, "rb") as f:
        data = f.read()
    off = struct.unpack_from("<I", data, 10)[0]
    w = struct.unpack_from("<i", data, 18)[0]
    h = struct.unpack_from("<i", data, 22)[0]
    bpp = struct.unpack_from("<H", data, 28)[0]
    assert bpp == 8, "rivers.bmp must be 8-bit"
    flip = h > 0
    h = abs(h)
    row = (w + 3) // 4 * 4  # BMP 行宽按 4 字节对齐
    np = _np()
    arr = np.frombuffer(data, dtype=np.uint8, count=row * h, offset=off)
    arr = arr.reshape(h, row)[:, :w]
    return arr[::-1] if flip else arr


def _read_bmp_rgb(path):
    """读取 24-bit RGB BMP，返回 (h, w, 3) uint8 RGB 数组。"""
    with open(path, "rb") as f:
        data = f.read()
    off = struct.unpack_from("<I", data, 10)[0]
    w = struct.unpack_from("<i", data, 18)[0]
    h = struct.unpack_from("<i", data, 22)[0]
    bpp = struct.unpack_from("<H", data, 28)[0]
    assert bpp == 24, "24-bit BMP only"
    flip = h > 0
    h = abs(h)
    row = (w * 3 + 3) & ~3
    np = _np()
    arr = np.frombuffer(data, dtype=np.uint8, count=row * h, offset=off)
    arr = arr.reshape(h, row)[:, : w * 3].reshape(h, w, 3)
    if flip:
        arr = arr[::-1]
    return arr[:, :, ::-1]  # BGR 转 RGB


def _rgb_to_province_ids(img, col2id, default_val=-1):
    """将 provinces.bmp RGB 矩阵按颜色查找表映射为 int32 省份 ID 二维矩阵。"""
    np = _np()
    key = (
        (img[:, :, 0].astype(np.uint32) << 16)
        | (img[:, :, 1].astype(np.uint32) << 8)
        | img[:, :, 2]
    )
    lut = {(r << 16) | (g << 8) | b: int(pid) for (r, g, b), pid in col2id.items()}
    uniq = np.unique(key)
    table = np.zeros(int(uniq.max()) + 1, dtype=np.int32)
    for k in uniq:
        table[int(k)] = lut.get(int(k), default_val)
    return table[key]


def _scan_river_edges(a, b, ra, rb, ba, bb, total, rivers, bigs):
    """统计相邻像素跨省边界上的总接触像素、涉河像素与大河像素数。"""
    am, bm = a.ravel(), b.ravel()
    ok = (am != bm) & (am >= 0) & (bm >= 0)
    rv = ra.ravel()[ok] | rb.ravel()[ok]
    bg = ba.ravel()[ok] | bb.ravel()[ok]
    for x, y, r_, g_ in zip(
        am[ok].tolist(), bm[ok].tolist(), rv.tolist(), bg.tolist()
    ):
        k = (x, y) if x < y else (y, x)
        total[k] = total.get(k, 0) + 1
        if r_:
            rivers[k] = rivers.get(k, 0) + 1
            if g_:
                bigs[k] = bigs.get(k, 0) + 1


def _build_rivers_raw(game=None, force=False, min_ratio=0.30, min_pixels=6):
    """计算省间跨河关系 `(a, b) -> 'small' | 'large'` 并落盘缓存。

    依据游戏 defines：rivers.bmp 调色板索引 0..6 为小河，7..11 为大河。
    采用保守阈值（至少 min_pixels 像素且占比 >= min_ratio）过滤省内尽头河噪点。
    """
    import safe_cache

    gdir = _resolve_game(game)
    cache_path = md_hook("RIVER_CACHE", RIVER_CACHE)
    if not force and safe_cache.exists(cache_path):
        return safe_cache.load(cache_path)
    col2id, _ = md_hook("load_definitions", load_definitions)(gdir)
    img = _read_bmp_rgb(os.path.join(gdir, "map", "provinces.bmp"))
    ids = _rgb_to_province_ids(img, col2id, default_val=-1)
    riv = _read_bmp_indexed(os.path.join(gdir, "map", "rivers.bmp"))
    if riv.shape != ids.shape:
        raise RuntimeError(
            "rivers.bmp and provinces.bmp differ in size: %s %s"
            % (riv.shape, ids.shape)
        )
    is_riv = riv <= 11
    is_big = (riv >= 7) & is_riv

    total, rivers, bigs = {}, {}, {}
    _scan_river_edges(
        ids[:, :-1], ids[:, 1:], is_riv[:, :-1], is_riv[:, 1:],
        is_big[:, :-1], is_big[:, 1:], total, rivers, bigs,
    )
    _scan_river_edges(
        ids[:-1, :], ids[1:, :], is_riv[:-1, :], is_riv[1:, :],
        is_big[:-1, :], is_big[1:, :], total, rivers, bigs,
    )

    out = {}
    for k, n in total.items():
        r = rivers.get(k, 0)
        if r >= min_pixels and r / n >= min_ratio:
            out[k] = "large" if bigs.get(k, 0) * 2 >= r else "small"
    safe_cache.save(cache_path, out, fmt="json")
    return out


def _parse_state_file(path):
    """解析单个 history/states/*.txt 文件，返回 (state_id, set(provs)) 或 None。"""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            txt = f.read()
    except OSError:
        return None
    m = re.search(r"\bid\s*=\s*(\d+)", txt)
    if not m:
        return None
    pm = re.search(r"provinces\s*=\s*\{([^}]*)\}", txt)
    if not pm:
        return None
    return int(m.group(1)), {int(x) for x in re.findall(r"\d+", pm.group(1))}


def _load_state_provinces_raw(game=None, force=False):
    """从 history/states/*.txt 解析 (state_id -> set(prov_ids), prov_id -> state_id) 并缓存。"""
    import safe_cache

    gdir = _resolve_game(game)
    cache_path = md_hook("STATE_CACHE", STATE_CACHE)
    if not force and safe_cache.exists(cache_path):
        return safe_cache.load(cache_path)
    state_dir = os.path.join(gdir, "history", "states")
    st2p, p2st = {}, {}
    for fn in os.listdir(state_dir):
        if not fn.endswith(".txt"):
            continue
        parsed = _parse_state_file(os.path.join(state_dir, fn))
        if parsed is None:
            continue
        sid, provs = parsed
        st2p[sid] = provs
        for q in provs:
            p2st[q] = sid
    out = (st2p, p2st)
    safe_cache.save(cache_path, out, fmt="json")
    return out


def river_between(rivers, a, b):
    """查询两省之间是否存在跨河标记（'small' / 'large' / None）。"""
    return rivers.get((a, b) if a < b else (b, a))


def _add_adj_pairs(adj, a, b):
    """将两片相邻像素矩阵中不同省份 ID 的边界对加入无向邻接表。"""
    am, bm = a.ravel(), b.ravel()
    ok = (am != bm) & (am >= 0) & (bm >= 0)
    for x, y in zip(am[ok].tolist(), bm[ok].tolist()):
        adj.setdefault(x, set()).add(y)
        adj.setdefault(y, set()).add(x)


def _build_adjacency_raw(game=None, force=False):
    """从 provinces.bmp 构建省份无向邻接图 `{prov_id: set(neighbour_ids)}` 并落盘缓存。"""
    import safe_cache

    gdir = _resolve_game(game)
    cache_path = md_hook("CACHE", CACHE)
    if not force and safe_cache.exists(cache_path):
        return safe_cache.load(cache_path)
    col2id, _ = md_hook("load_definitions", load_definitions)(gdir)
    img = _read_bmp_rgb(os.path.join(gdir, "map", "provinces.bmp"))
    ids = _rgb_to_province_ids(img, col2id, default_val=-1)
    adj = {}
    _add_adj_pairs(adj, ids[:, :-1], ids[:, 1:])
    _add_adj_pairs(adj, ids[:-1, :], ids[1:, :])
    # 地图东西向首尾回绕相接
    _add_adj_pairs(adj, ids[:, -1:], ids[:, :1])
    safe_cache.save(cache_path, adj, fmt="json")
    return adj


def _build_province_centroids_raw(game=None, force=False):
    """计算全图每个省在 provinces.bmp 中的像素质心 (cx, cy) 与地图尺寸 (w, h)。

    供 Windows PE 伞降只读目标枚举 (paradrop_targets) 零注入计算航程。
    使用 numpy 向量化 bincount 一次完成（~0.4s），结果持久化至磁盘 JSON 缓存。
    """
    import safe_cache

    gdir = _resolve_game(game)
    cache_path = md_hook("CENTROID_CACHE", CENTROID_CACHE)
    if not force and safe_cache.exists(cache_path):
        cached = safe_cache.load(cache_path)
        if isinstance(cached, dict) and cached.get("centroids"):
            return cached
    np = _np()
    col2id, _ = md_hook("load_definitions", load_definitions)(gdir)
    img = _read_bmp_rgb(os.path.join(gdir, "map", "provinces.bmp"))
    h, w, _ = img.shape
    ids = _rgb_to_province_ids(img, col2id, default_val=0)
    max_pid = int(ids.max())
    flat = ids.ravel()
    ys, xs = np.divmod(np.arange(flat.size, dtype=np.int64), w)
    cnt = np.bincount(flat, minlength=max_pid + 1)
    sum_x = np.bincount(flat, weights=xs, minlength=max_pid + 1)
    sum_y = np.bincount(flat, weights=ys, minlength=max_pid + 1)
    centroids = {}
    for pid in np.nonzero(cnt)[0].tolist():
        if pid <= 0:
            continue
        c = float(cnt[pid])
        centroids[int(pid)] = [round(float(sum_x[pid]) / c, 2), round(float(sum_y[pid]) / c, 2)]
    out = {"width": int(w), "height": int(h), "centroids": centroids}
    safe_cache.save(cache_path, out, fmt="json")
    return out


def _nearest_land_province(st_provs, ptype, cents, px, py):
    """兜底：在州内全部陆地省中选择距给定像素坐标 (px, py) 最近的省 ID。"""
    best_p, best_d2 = None, None
    for cand in st_provs:
        if ptype.get(cand) != "land":
            continue
        xy = cents.get(cand) or cents.get(str(cand))
        if not xy:
            continue
        d2 = (xy[0] - px) ** 2 + (xy[1] - py) ** 2
        if best_d2 is None or d2 < best_d2:
            best_p, best_d2 = int(cand), d2
    return best_p


def _parse_air_base_line(line):
    """解析 buildings.txt 中单行 air_base 记录，返回 (state_id, bx, bz) 或 None。"""
    if ";air_base;" not in line:
        return None
    parts = line.strip().split(";")
    if len(parts) < 5:
        return None
    try:
        return int(parts[0]), float(parts[2]), float(parts[4])
    except ValueError:
        return None


def _load_air_base_provinces_raw(game=None, force=False):
    """解析 map/buildings.txt 中每个州的 air_base 精确像素落点省 ID -> {state_id: prov_id}。"""
    import safe_cache

    gdir = _resolve_game(game)
    cache_path = md_hook("AIRBASE_PROV_CACHE", AIRBASE_PROV_CACHE)
    if not force and safe_cache.exists(cache_path):
        cached = safe_cache.load(cache_path)
        if isinstance(cached, dict) and cached:
            return {int(k): int(v) for k, v in cached.items()}
    bp = os.path.join(gdir, "map", "buildings.txt")
    if not os.path.exists(bp):
        return {}
    col2id, ptype = md_hook("load_definitions", load_definitions)(gdir)
    img = _read_bmp_rgb(os.path.join(gdir, "map", "provinces.bmp"))
    h, w, _ = img.shape
    st2p, _ = md_hook("load_state_provinces", load_state_provinces)(gdir)
    cdata = md_hook("province_centroids", province_centroids)(gdir)
    cents = cdata.get("centroids") or {}
    out = {}
    with open(bp, encoding="utf-8", errors="replace") as f:
        for line in f:
            parsed = _parse_air_base_line(line)
            if parsed is None:
                continue
            sid, bx, bz = parsed
            px = max(0, min(w - 1, int(round(bx))))
            py = max(0, min(h - 1, int(round(h - 1 - bz))))
            rgb = (int(img[py, px, 0]), int(img[py, px, 1]), int(img[py, px, 2]))
            pid = col2id.get(rgb)
            st_provs = st2p.get(sid) or set()
            if pid and (not st_provs or pid in st_provs) and ptype.get(pid) == "land":
                out[sid] = int(pid)
            elif st_provs:
                best_p = _nearest_land_province(st_provs, ptype, cents, px, py)
                if best_p is not None:
                    out[sid] = best_p
    if out:
        safe_cache.save(cache_path, {str(k): v for k, v in out.items()}, fmt="json")
    return out


def _cached_loader(tag, game, force, raw_name, raw_fn, **kw):
    """统一的进程内缓存加载封装，支持 force 刷新与门面 _MEM/raw 函数透传。"""
    gdir = _resolve_game(game)
    mem = md_hook("_MEM", _MEM)
    key = (tag, gdir)
    if force:
        mem.pop(key, None)
        return _once(key, lambda: md_hook(raw_name, raw_fn)(gdir, True, **kw))
    return _once(key, lambda: md_hook(raw_name, raw_fn)(gdir, **kw))


def load_definitions(game=None):
    """按进程缓存加载省份颜色与类型定义。"""
    gdir = _resolve_game(game)
    return _once(("defs", gdir), lambda: md_hook("_load_definitions_raw", _load_definitions_raw)(gdir))


def load_terrain(game=None):
    """按进程缓存加载省份地形名称映射。"""
    gdir = _resolve_game(game)
    return _once(("terrain", gdir), lambda: md_hook("_load_terrain_raw", _load_terrain_raw)(gdir))


def build_adjacency(game=None, force=False):
    """按进程缓存加载省份邻接图，force=True 时强制重建。"""
    return _cached_loader("adj", game, force, "_build_adjacency_raw", _build_adjacency_raw)


def build_rivers(game=None, force=False, **kw):
    """按进程缓存加载跨河映射，force=True 时强制重建。"""
    return _cached_loader("riv", game, force, "_build_rivers_raw", _build_rivers_raw, **kw)


def load_state_provinces(game=None, force=False):
    """按进程缓存加载州与省份双向映射，force=True 时强制重建。"""
    return _cached_loader("states", game, force, "_load_state_provinces_raw", _load_state_provinces_raw)


def province_centroids(game=None, force=False):
    """按进程缓存加载省份像素质心与地图尺寸，force=True 时强制重建。"""
    return _cached_loader("centroids", game, force, "_build_province_centroids_raw", _build_province_centroids_raw)


def load_air_base_provinces(game=None, force=False):
    """按进程缓存加载各州机场精确落点省 ID，force=True 时强制重建。"""
    return _cached_loader("airbases", game, force, "_load_air_base_provinces_raw", _load_air_base_provinces_raw)


def province_distance_km(pid_a, pid_b, centroids_data=None, game=None):
    """两省像素质心之间的地图距离（公里，含东西经度回绕，比例 7.114 km/px）。"""
    if centroids_data is not None:
        cd = centroids_data
    else:
        cd = md_hook("province_centroids", province_centroids)(_resolve_game(game))
    cents = (cd or {}).get("centroids") or {}
    w = float((cd or {}).get("width") or 5632)
    a = cents.get(int(pid_a)) or cents.get(str(int(pid_a)))
    b = cents.get(int(pid_b)) or cents.get(str(int(pid_b)))
    if not a or not b:
        return None
    dx = abs(float(a[0]) - float(b[0]))
    if w > 0 and dx > w * 0.5:
        dx = w - dx
    dy = float(a[1]) - float(b[1])
    return round(math.hypot(dx, dy) * MAP_SCALE_PIXEL_TO_KM, 1)
