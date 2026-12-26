"""扫描进程内存中的 RTTI vtable 指针，构建 class -> objects 对象索引。

底层扫描引擎与磁盘缓存逻辑已分别下沉至 `runtime_sub/objindex_scan.py` 与 `runtime_sub/objindex_cache.py`，
本模块保持 `ObjectIndex` 及所有历史模块级符号（`_NP` / `_np` / `_scan_regions_for_vptrs` 等）
100% 向后兼容。
"""
from __future__ import annotations

import bisect
import os
import re
import struct
import time as _time
from array import array

from runtime_sub import objindex_cache as _OC
from runtime_sub import objindex_scan as _SC

_NP = None


def _np():
    """惰性加载 numpy：仅在未启用 Rust fastmem 的扫描回落路径中按需导入。"""
    global _NP
    if _NP is None:
        import numpy as _numpy
        _NP = _numpy
    return _NP


_init_win_rss = _SC.init_win_rss
_read_chunk = _SC.read_chunk
_proc_start_ticks = _SC.proc_start_ticks
_plain_cls_name = _SC.plain_cls_name
_pack_regions = _SC.pack_regions
_unpack_regions = _SC.unpack_regions


def _try_refresh_maps(proc) -> bool:
    """尝试刷新进程内存映射；失败时记录诊断日志而不中断扫描。"""
    try:
        proc.refresh_maps()
        return True
    except (OSError, AttributeError, RuntimeError) as exc:
        try:
            import diag as _diag
            _diag.warn("objindex.refresh_maps", exc)
        except Exception:
            return False
        return False


def _scan_regions_for_vptrs(proc, region_list, want_vptrs, max_hits=5000, chunk_size=4 << 20):
    """复用固定缓冲扫描指定区域内任意个 8 字节对齐 vptr；可用时自动切至 Rust 多核扩展。"""
    return _SC.scan_regions_for_vptrs(
        proc, region_list, want_vptrs, _np,
        max_hits=max_hits, chunk_size=chunk_size,
    )


class ObjectIndex:
    # 业务层实际查询的核心类集合（覆盖全部数据库、动态实体、海陆空、外交与角色类）。
    # 默认精简模式仅索引此集合（~4 万对象 / <500 KB 缓存），未收录的任意类在调用
    # `instances()` 时自动按需单类扫描并并入缓存；`counts()` / `build(full=True)` 走全量。
    CORE_CLASSES = frozenset({
        # 游戏静态/全局数据库（含 game.DATABASE_ARRAYS）
        "CBuildingDatabase",
        "CTechnologyDatabase",
        "CIdeaDatabase",
        "CDecisionDatabase",
        "CEquipmentDatabase",
        "CNationalFocusDatabase",
        "CCharacterTemplateDatabase",
        "CScriptedDiplomaticActionTemplateDatabase",
        "CWarGoalDatabase",
        "COccupationLawDatabase",
        # 角色/学说/国策/科研
        "CCharacter",
        "CCharacterManager",
        "CScientist",
        "CGrandDoctrineTemplate",
        "CContinuousNationalFocus",
        # 地图/势力/会话
        "CProvince",
        "CFaction",
        "CSession",
        # 陆海空/外交/战争动态类
        "CAirWing",
        "CFront",
        "COrdersGroup",
        "CMilitaryDeploymentConveyor",
        "CWar",
        "CWarRelation",
        "CWarGoal",
        "CWarGoalType",
        "CTimedWargoalActivity",
        "CGenerateWarGoalAction",
    })

    # 局中动态创建的类：索引快照无法看到新对象，查询时实时扫堆区
    DYNAMIC_CLASSES = {
        "CWarGoal", "CTimedWargoalActivity", "CFront", "CAirWing",
        "CMilitaryDeploymentConveyor", "COrdersGroup", "CWar",
    }

    def __init__(self, proc, rtti_map, cache_path=None):
        self.p = proc
        self.rtti = rtti_map                 # {class_name: [vaddr,...]}
        self.cache_path = cache_path
        self._byvptr = None                  # {vptr_runtime: array('q') of addr_runtime}
        self._vptr_class = {}                # {vptr_runtime: class_name}
        for cls, vps in rtti_map.items():
            for v in vps:
                self._vptr_class[proc.va(v)] = cls
        flat = sorted(v for vps in rtti_map.values() for v in vps)
        self.sig = (len(flat), sum(flat))
        self.ttl_s = 600
        self.built_at = None
        self.regions_digest = None
        self._seen_regions = set()
        self._is_full = False
        self._indexed_vptrs = set()

    def _default_full_mode(self) -> bool:
        v = (os.environ.get("HOI4_OI_FULL") or "").strip().lower()
        return v in ("1", "true", "yes")

    def _target_vptrs(self, full: bool):
        """决定本次扫描覆盖的 vtable 集合：全量模式扫全表，精简模式仅扫核心业务类。"""
        if full or len(self._vptr_class) <= 64:
            return list(self._vptr_class.keys()), True
        want_cls = set(self.CORE_CLASSES)
        extra = os.environ.get("HOI4_OI_EXTRA_CLASSES") or ""
        for item in extra.split(","):
            s = item.strip()
            if s:
                want_cls.add(_plain_cls_name(s))
        picked = [
            vp for vp, nm in self._vptr_class.items()
            if _plain_cls_name(nm) in want_cls
        ]
        if not picked:
            return list(self._vptr_class.keys()), True
        return picked, False

    def _regions_digest(self):
        """可写内存映射轻量摘要：(区域数, 总字节数, 最高结束地址)。"""
        try:
            regs = self.p.regions(writable=True)
        except Exception:
            return None
        if not regs:
            return None
        return (len(regs), sum(r["end"] - r["start"] for r in regs), max(r["end"] for r in regs))

    # ------------------------------------------------------------------ 缓存薄转发
    def _to_rel(self, m):
        return _OC.to_rel(int(self.p.base), m, np_mod=_NP)

    def _from_rel(self, rel):
        return _OC.from_rel(int(self.p.base), rel, np_mod=_NP)

    def _game_session_sig(self):
        return _OC.game_session_sig(self.p)

    def _load_cache(self, want_full=False):
        return _OC.load_cache(self, want_full=want_full, start_ticks_fn=_proc_start_ticks)

    def _save_cache(self):
        _OC.save_cache(self, start_ticks_fn=_proc_start_ticks)

    # ------------------------------------------------------------------ 扫描与增量刷新
    def _rss_mb(self):
        return _SC.rss_mb()

    @staticmethod
    def _trim():
        _SC.trim_heap()

    @staticmethod
    def _merge_hits(out, base_addr, cand_idx, vals, targets, max_per_class=None):
        return _SC.merge_hits(out, base_addr, cand_idx, vals, targets, _np(), max_per_class)

    def _try_cache_hit(self, want_full: bool):
        cached = self._load_cache(want_full=want_full)
        if cached is None:
            return None
        self._byvptr = cached
        if self._seen_regions:
            try:
                cur_regs = self.p.regions(writable=True)
                if any((r["start"], r["end"]) not in self._seen_regions for r in cur_regs):
                    self.refresh(refresh_maps=False)
            except Exception:
                return self._byvptr
        return self._byvptr

    def build(self, force=False, max_per_class=200000, progress=None, mem_limit_mb=1200, full=None):
        want_full = self._default_full_mode() if full is None else bool(full)
        if self._byvptr is not None and not force and (not want_full or self._is_full):
            return self._byvptr
        if not force:
            hit = self._try_cache_hit(want_full)
            if hit is not None:
                return hit
        if not self._vptr_class:
            self._byvptr = {}
            self._is_full = True
            self._indexed_vptrs = set()
            self.built_at = _time.time()
            self.regions_digest = self._regions_digest()
            return self._byvptr

        target_list, is_full = self._target_vptrs(want_full)
        regions = self.p.regions(writable=True)
        self._seen_regions = {(r["start"], r["end"]) for r in regions}
        out, _added, aborted = _SC.scan_vtables_into(
            self.p, regions, target_list, _np,
            out=None, max_per_class=max_per_class,
            progress=progress, mem_limit_mb=mem_limit_mb,
            rss_fn=self._rss_mb, trim_fn=self._trim,
        )
        self._byvptr = out
        self._is_full = is_full
        self._indexed_vptrs = set(target_list)
        self.built_at = _time.time()
        self.regions_digest = self._regions_digest()
        if not aborted:
            self._save_cache()
        return self._byvptr

    def refresh(self, refresh_maps=True):
        """增量补充上次扫描之后新分配的可写内存区域，避免整份缓存作废重扫。"""
        if self._byvptr is None:
            return self.build()
        if not self._vptr_class:
            return self._byvptr
        if refresh_maps:
            _try_refresh_maps(self.p)
        target_list = (
            list(self._vptr_class.keys())
            if self._is_full or not self._indexed_vptrs
            else list(self._indexed_vptrs)
        )
        try:
            regions = self.p.regions(writable=True)
        except Exception:
            return self._byvptr
        new_regs = [r for r in regions if (r["start"], r["end"]) not in self._seen_regions]
        added = 0
        if new_regs:
            _, added, _ = _SC.scan_vtables_into(
                self.p, new_regs, target_list, _np, out=self._byvptr,
            )
        self._seen_regions.update((r["start"], r["end"]) for r in new_regs)
        self.regions_digest = self._regions_digest()
        self.stats = getattr(self, "stats", {})
        self.stats["refresh_added"] = self.stats.get("refresh_added", 0) + added
        self.stats["refresh_regions"] = len(new_regs)
        if new_regs:
            self._save_cache()
        return self._byvptr

    # ------------------------------------------------------------------ 查询接口
    def _rtti_keys(self, class_name: str):
        if class_name in self.rtti:
            return [class_name]
        plain = re.sub(r"^\d+", "", class_name)
        if plain in self.rtti:
            return [plain]
        cands = [c for c in self.rtti if re.fullmatch(r"\d+" + re.escape(plain), c)]
        return cands[:1]

    def live_instances(self, class_name: str, max_hits: int = 5000):
        """单类实时扫描（2 秒短缓存），优先扫已知热堆区，空则全量回退。"""
        cache = getattr(self, "_live_cache", None)
        if cache is None:
            cache = self._live_cache = {}
        hit = cache.get(class_name)
        if hit and _time.time() - hit[0] < 2.0:
            return list(hit[1])
        out = self._live_scan(class_name, max_hits)
        cache[class_name] = (_time.time(), list(out))
        return out

    def _live_scan(self, class_name: str, max_hits: int = 5000):
        keys = self._rtti_keys(class_name)
        if not keys:
            return []
        vptrs = [int(self.p.va(v)) for k in keys for v in self.rtti.get(k, [])]
        if not vptrs:
            return []
        want = set(vptrs)
        known = []
        m = self.build()
        for vp in want:
            known.extend(m.get(vp, []))
        regs = self.p.regions(writable=True)
        hot = []
        if known:
            known_sorted = sorted(known)
            n_known = len(known_sorted)
            for r in regs:
                i = bisect.bisect_left(known_sorted, r["start"])
                if i < n_known and known_sorted[i] < r["end"]:
                    hot.append(r)
        hits = _scan_regions_for_vptrs(self.p, hot, want, max_hits) if hot else []
        if not hits:
            if _try_refresh_maps(self.p):
                try:
                    regs = self.p.regions(writable=True)
                except (OSError, AttributeError, RuntimeError):
                    regs = regs
            hits = _scan_regions_for_vptrs(self.p, regs, want, max_hits)
        return sorted(set(hits))

    def deep_instances(self, class_name: str, max_hits: int = 20000, ttl: float = 5.0):
        """扫描全部可写区域以查找指定类的全部实例（带 TTL 缓存）。"""
        cache = getattr(self, "_deep_cache", None)
        if cache is None:
            cache = self._deep_cache = {}
        hit = cache.get(class_name)
        if hit and _time.time() - hit[0] < ttl:
            return list(hit[1])
        keys = self._rtti_keys(class_name)
        if not keys:
            return []
        want = [self.p.va(v) for k in keys for v in self.rtti.get(k, [])]
        if not want:
            return []
        _try_refresh_maps(self.p)
        hits = _scan_regions_for_vptrs(self.p, self.p.regions(writable=True), want, max_hits)
        out = sorted(set(hits))
        cache[class_name] = (_time.time(), list(out))
        return out

    def _sanitised(self):
        """若首次拿到的是进档前的半成品空索引，则强制重建一次。"""
        m = self.build()
        if getattr(self, "_sane", False):
            self._maybe_refresh()
            return m
        self._sane = True
        if self._is_full:
            if len(self._vptr_class) >= 8000 and len(m) < 8000:
                m = self.build(force=True, full=True)
        elif len(self._vptr_class) > 64 and not m:
            m = self.build(force=True, full=False)
        return m

    def _maybe_refresh(self):
        if not self.ttl_s or not self.built_at:
            return
        age = _time.time() - self.built_at
        if age < self.ttl_s / 2:
            return
        try:
            if age >= self.ttl_s:
                self.build(force=True, full=self._is_full)
            else:
                self.refresh()
        except Exception:
            self.built_at = _time.time()

    def _backfill_missing_vptrs(self, m: dict, missing: list) -> None:
        regs = self.p.regions(writable=True)
        fast_map = _SC._try_fastmem_arrays(self.p, regs, missing, max_per_class=200000, chunk_mb=4)
        if fast_map is not None:
            for vp in missing:
                if vp in fast_map:
                    m[vp] = fast_map[vp]
        else:
            for vp in missing:
                hits = _scan_regions_for_vptrs(self.p, regs, [vp], max_hits=200000)
                if hits:
                    m[vp] = array("q", hits)
        self._indexed_vptrs.update(missing)
        self._save_cache()

    def instances(self, class_name: str):
        """接受修饰名（'22CNationalFocusDatabase'）或纯类名。"""
        plain = re.sub(r"^\d+", "", class_name)
        if plain in self.DYNAMIC_CLASSES:
            return self.live_instances(plain)
        m = self._sanitised()
        vptrs = [self.p.va(v) for key in self._rtti_keys(class_name) for v in self.rtti.get(key, [])]
        if not vptrs:
            return []
        missing = [vp for vp in vptrs if not self._is_full and vp not in self._indexed_vptrs]
        if missing:
            self._backfill_missing_vptrs(m, missing)
        res = []
        for vp in vptrs:
            res.extend(m.get(vp, []))
        return sorted(set(res))

    def singleton(self, class_name: str):
        inst = self.instances(class_name)
        return inst[0] if inst else None

    def class_of(self, addr: int):
        """通过对象首字 vptr 解析其类名。"""
        v = self.p.try_read(addr, 8)
        if not v or len(v) < 8:
            return None
        vp = struct.unpack("<Q", v)[0]
        c = self._vptr_class.get(vp)
        return re.sub(r"^\d+", "", c) if c else None

    def counts(self, pattern=""):
        m = self.build(full=True)
        out = {}
        for vp, addrs in m.items():
            c = self._vptr_class.get(vp)
            if not c:
                continue
            name = re.sub(r"^\d+", "", c)
            if pattern and pattern.lower() not in name.lower():
                continue
            out[name] = out.get(name, 0) + len(addrs)
        return dict(sorted(out.items(), key=lambda kv: -kv[1]))
