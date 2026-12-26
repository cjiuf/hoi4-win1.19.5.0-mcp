# -*- coding: utf-8 -*-
"""L2 0-Token 持久战略策略引擎：
  - 溢出军工/船坞 3 层优先级自动分配（L1 战备赤字急诊 → L2 慢脑权重最大欠配 → L3 战略资源防爆顺延）
  - 空科研槽 3 层优先级自动续研（L1 慢脑显式清单 → L2 战略路线与超前惩罚打分 → L3 零空转兜底）

纯逻辑模块：零 Win32 调用、零 calling/ 依赖、100% 离线可测。
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

_EQUIPMENT_ALIASES: Dict[str, Tuple[str, ...]] = {
    "fighter": ("fighter", "small_plane_airframe", "cv_small_plane_airframe"),
    "cas": ("cas", "small_plane_cas", "tac_bomber", "medium_plane_airframe"),
    "bomber": ("bomber", "large_plane_airframe", "medium_plane_airframe"),
    "medium_tank": ("medium_tank", "modern_tank"),
    "light_tank": ("light_tank",),
    "heavy_tank": ("heavy_tank", "super_heavy_tank"),
    "tank": ("tank", "armor", "mechanized"),
    "artillery": ("artillery", "rocket_artillery"),
    "anti_tank": ("anti_tank", "tank_destroyer"),
    "anti_air": ("anti_air",),
    "infantry": ("infantry_equipment",),
    "support": ("support_equipment",),
    "motorized": ("motorized", "mechanized", "train"),
    "convoy": ("convoy",),
    "submarine": ("submarine", "ship_hull_submarine"),
    "destroyer": ("destroyer", "ship_hull_light"),
    "cruiser": ("cruiser", "ship_hull_cruiser"),
    "capital": ("battleship", "carrier", "ship_hull_heavy", "ship_hull_carrier"),
}

_RESOURCE_SENSITIVITY: Tuple[Tuple[Tuple[str, ...], Tuple[str, ...]], ...] = (
    (("plane", "fighter", "cas", "bomber"), ("aluminium", "rubber")),
    (("motorized", "mechanized"), ("rubber",)),
    (("medium_tank", "heavy_tank", "modern_tank"), ("chromium", "tungsten", "steel")),
    (("artillery", "anti_tank"), ("tungsten", "steel")),
    (("battleship", "carrier", "ship_hull_heavy", "ship_hull_carrier"), ("chromium", "steel")),
)

_TRACK_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "industry": ("industry", "cat_production", "construction", "excavation"),
    "electronics": ("electronics", "computing", "radar", "decryption", "encryption"),
    "air": ("air_equipment", "light_air", "medium_air", "heavy_air", "air_doctrine", "air"),
    "armor": ("armor", "cat_medium_armor", "cat_light_armor", "cat_heavy_armor", "tank"),
    "infantry": ("infantry_weapons", "infantry_tech", "support_tech", "motorized", "infantry"),
    "artillery": ("artillery", "cat_anti_tank", "cat_anti_air"),
    "naval": ("naval_equipment", "dd_tech", "cl_tech", "ca_tech", "bb_tech", "ss_tech", "naval"),
}


@dataclass(frozen=True)
class FactoryOverflowPolicy:
    """单国溢出军工/船坞的持久分配策略（慢脑下发、快脑 0-Token 持续消费空闲厂）。"""

    mil_weights: Dict[str, float] = field(
        default_factory=lambda: {
            "fighter": 0.30,
            "medium_tank": 0.22,
            "artillery": 0.16,
            "infantry": 0.16,
            "support": 0.10,
            "motorized": 0.06,
        }
    )
    dock_weights: Dict[str, float] = field(
        default_factory=lambda: {
            "convoy": 0.35,
            "destroyer": 0.30,
            "submarine": 0.20,
            "cruiser": 0.10,
            "capital": 0.05,
        }
    )
    max_per_line: int = 50
    respect_resources: bool = True
    deficit_threshold: int = -100
    updated_date_raw: int = 0


@dataclass(frozen=True)
class ResearchAutoPolicy:
    """单国空科研槽的持久自动续研策略。"""

    queue: Tuple[str, ...] = ()
    tracks: Tuple[str, ...] = ("industry", "electronics", "air", "armor", "infantry", "artillery")
    max_ahead_years: float = 0.5
    updated_date_raw: int = 0


def _line_text(line: Mapping[str, Any]) -> str:
    eq = str(line.get("equipment") or "").lower()
    arch = str(line.get("archetype") or "").lower()
    return f"{eq} {arch}".strip()


def _match_weight_key(line: Mapping[str, Any], weights: Mapping[str, float]) -> Tuple[Optional[str], float]:
    txt = _line_text(line)
    if not txt:
        return None, 0.0
    best_key: Optional[str] = None
    best_w = 0.0
    for raw_k, raw_w in weights.items():
        w = float(raw_w or 0.0)
        if w <= 0.0:
            continue
        k = str(raw_k).strip().lower()
        pats = _EQUIPMENT_ALIASES.get(k, (k,))
        if any(p in txt for p in pats) and w > best_w:
            best_key = k
            best_w = w
    return best_key, best_w


def _line_resource_blocked(line: Mapping[str, Any], shortages: Mapping[str, float]) -> bool:
    if not shortages:
        return False
    txt = _line_text(line)
    for eq_pats, res_names in _RESOURCE_SENSITIVITY:
        if any(p in txt for p in eq_pats):
            for rn in res_names:
                val = shortages.get(rn)
                if val is not None and float(val) < -2.0:
                    return True
    return False


def _line_cap(line: Mapping[str, Any], *, is_naval: bool, max_per_line: int) -> int:
    explicit = line.get("line_cap") if line.get("line_cap") is not None else line.get("max_dockyards")
    if explicit is not None and int(explicit) > 0:
        return int(explicit)
    if not is_naval:
        return max(1, int(max_per_line))
    txt = _line_text(line)
    if "convoy" in txt:
        return 15
    if any(k in txt for k in ("battleship", "carrier", "heavy_cruiser", "ship_hull_heavy", "ship_hull_carrier")):
        return 5
    return 10


def _is_line_in_pool(line: Mapping[str, Any], *, is_naval: bool) -> bool:
    cls = str(line.get("class") or "")
    if is_naval:
        return cls in ("CNavalProductionLine", "CShipRefitProductionLine") or "naval" in cls.lower()
    return (not cls) or cls == "CMilitaryProductionLine"


def _pick_one_factory_target(
    pool: List[Dict[str, Any]],
    sim_facs: Dict[int, int],
    *,
    is_naval: bool,
    policy: FactoryOverflowPolicy,
    stockpile: Mapping[str, float],
    shortages: Mapping[str, float],
) -> Optional[Tuple[int, str]]:
    weights = policy.dock_weights if is_naval else policy.mil_weights
    w_sum = sum(max(0.0, float(v)) for v in weights.values()) or 1.0
    total_fac = sum(sim_facs.values()) or 1

    avail = [ln for ln in pool if sim_facs[int(ln["index"])] < _line_cap(ln, is_naval=is_naval, max_per_line=policy.max_per_line)]
    if not avail:
        return None

    clean = [ln for ln in avail if not (policy.respect_resources and _line_resource_blocked(ln, shortages))]
    candidates = clean or avail

    # 第 1 优先级：严重战备赤字急诊（仅陆/空装备）
    if not is_naval and stockpile:
        urgent: List[Tuple[float, int]] = []
        for ln in candidates:
            eq = str(ln.get("equipment") or "")
            bal = stockpile.get(eq)
            if bal is not None and float(bal) <= float(policy.deficit_threshold):
                urgent.append((float(bal), int(ln["index"])))
        if urgent:
            urgent.sort(key=lambda x: x[0])
            return urgent[0][1], "L1_deficit_emergency"

    # 第 2 优先级：慢脑目标权重最大欠配优先（Largest-Deficit-First）
    best_idx: Optional[int] = None
    best_gap = -1e9
    for ln in candidates:
        _k, w = _match_weight_key(ln, weights)
        if w <= 0.0:
            continue
        idx = int(ln["index"])
        target_share = w / w_sum
        actual_share = sim_facs[idx] / float(total_fac)
        gap = target_share - actual_share
        if gap > best_gap:
            best_gap = gap
            best_idx = idx
    if best_idx is not None:
        return best_idx, ("L2_weight_target" if clean else "L3_resource_fallback")

    # 第 3 优先级：无权重命中时的均衡兜底（优先非过时、厂数最少）
    candidates.sort(key=lambda ln: (bool(ln.get("obsolete")), sim_facs[int(ln["index"])], int(ln["index"])))
    return int(candidates[0]["index"]), "L3_balanced_fallback"


def plan_factory_overflow(
    lines: Sequence[Mapping[str, Any]],
    idle_count: int,
    *,
    is_naval: bool = False,
    policy: Optional[FactoryOverflowPolicy] = None,
    stockpile_totals: Optional[Mapping[str, float]] = None,
    resource_shortages: Optional[Mapping[str, float]] = None,
    max_actions: int = 8,
) -> List[Dict[str, Any]]:
    """纯函数规划溢出军工/船坞分配清单，返回 `[{line_index, delta, reason, equipment}]`。"""
    free = int(idle_count or 0)
    if free <= 0:
        return []
    pol = policy or FactoryOverflowPolicy()
    pool = [dict(ln) for ln in lines if isinstance(ln, Mapping) and ln.get("index") is not None and _is_line_in_pool(ln, is_naval=is_naval)]
    if not pool:
        return []

    sim_facs = {int(ln["index"]): max(0, int(ln.get("factories") or 0)) for ln in pool}
    by_idx = {int(ln["index"]): ln for ln in pool}
    alloc_deltas: Dict[int, int] = {}
    alloc_reasons: Dict[int, str] = {}
    stock = stockpile_totals or {}
    short = resource_shortages or {}

    for _ in range(min(free, 200)):
        picked = _pick_one_factory_target(
            pool, sim_facs, is_naval=is_naval, policy=pol, stockpile=stock, shortages=short
        )
        if picked is None:
            break
        idx, reason = picked
        sim_facs[idx] += 1
        alloc_deltas[idx] = alloc_deltas.get(idx, 0) + 1
        alloc_reasons.setdefault(idx, reason)

    plan = [
        {
            "line_index": idx,
            "delta": delta,
            "reason": alloc_reasons[idx],
            "equipment": by_idx[idx].get("equipment"),
            "is_naval": bool(is_naval),
        }
        for idx, delta in sorted(alloc_deltas.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    return plan[: max(1, int(max_actions))]


def _score_tech_by_tracks(tech: Mapping[str, Any], policy: ResearchAutoPolicy) -> float:
    cats = [str(c).lower() for c in (tech.get("categories") or [])]
    folder = str(tech.get("folder") or "").lower()
    key = str(tech.get("key") or "").lower()
    blob = " ".join(cats + [folder, key])

    score = float(tech.get("score") or 0.0)
    for rank, tr in enumerate(policy.tracks):
        pats = _TRACK_KEYWORDS.get(str(tr).strip().lower(), (str(tr).strip().lower(),))
        if any(p in blob for p in pats):
            score += max(100.0, 650.0 - rank * 110.0)
            break
    if any(k in blob for k in ("industry", "electronics", "computing")):
        score += 180.0
    cost_days = float(tech.get("cost_days") or 150.0)
    ahead = max(0.0, float(tech.get("ahead_years") or 0.0))
    return score - cost_days * 0.4 - ahead * 500.0


def plan_research_assignments(
    slots: Sequence[Mapping[str, Any]],
    available_techs: Sequence[Mapping[str, Any]],
    policy: Optional[ResearchAutoPolicy] = None,
    *,
    existing_techs: Optional[Iterable[str]] = None,
) -> List[Dict[str, Any]]:
    """纯函数为所有空科研槽规划 3 层优先级续研清单（含已研/在研/同批 XOR 互斥拦截）。"""
    pol = policy or ResearchAutoPolicy()
    empty_slots = [int(s["slot"]) for s in slots if isinstance(s, Mapping) and not s.get("slot_busy") and s.get("slot") is not None]
    if not empty_slots or not available_techs:
        return []

    existing_set = {str(k).strip() for k in (existing_techs or ()) if str(k).strip()}
    for s in slots:
        if isinstance(s, Mapping) and s.get("researching"):
            existing_set.add(str(s["researching"]).strip())

    by_key = {str(t.get("key")): t for t in available_techs if isinstance(t, Mapping) and t.get("key")}
    picked_keys: set = set()
    blocked_xor: set = set()
    for k, t in by_key.items():
        xor_peers = {str(x).strip() for x in (t.get("xor") or ()) if str(x).strip()}
        if (k in existing_set) or (xor_peers & existing_set):
            blocked_xor.add(k)
    assignments: List[Dict[str, Any]] = []

    def _can_pick(k: str) -> bool:
        return (k in by_key) and (k not in picked_keys) and (k not in blocked_xor)

    def _commit(slot_idx: int, k: str, reason: str) -> None:
        picked_keys.add(k)
        for xk in by_key[k].get("xor") or []:
            blocked_xor.add(str(xk))
        assignments.append({"slot": slot_idx, "tech_key": k, "reason": reason})

    for slot_idx in empty_slots:
        # 第 1 优先级：慢脑显式科研队列
        chosen_q = next((qk for qk in pol.queue if _can_pick(str(qk))), None)
        if chosen_q is not None:
            _commit(slot_idx, str(chosen_q), "L1_explicit_queue")
            continue

        # 第 2 优先级：未超前惩罚 + 战略路线打分
        eligible = [
            t for k, t in by_key.items()
            if _can_pick(k) and float(t.get("ahead_years") or 0.0) <= float(pol.max_ahead_years) + 1e-6
        ]
        if eligible:
            eligible.sort(key=lambda t: _score_tech_by_tracks(t, pol), reverse=True)
            _commit(slot_idx, str(eligible[0]["key"]), "L2_track_scored")
            continue

        # 第 3 优先级：零空转兜底（选超前年数最少且耗时最短的合法科技）
        fallback = [t for k, t in by_key.items() if _can_pick(k)]
        if not fallback:
            break
        fallback.sort(key=lambda t: (float(t.get("ahead_years") or 0.0), float(t.get("cost_days") or 999.0)))
        _commit(slot_idx, str(fallback[0]["key"]), "L3_zero_idle_fallback")

    return assignments


class StandingPolicyStore:
    """线程安全的多国持久策略仓储（承载慢脑下发的溢出工厂配比与自动科研偏好）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._factory: Dict[str, FactoryOverflowPolicy] = {}
        self._research: Dict[str, ResearchAutoPolicy] = {}

    def get_factory_policy(self, tag: str) -> FactoryOverflowPolicy:
        with self._lock:
            return self._factory.get(str(tag).strip().upper(), FactoryOverflowPolicy())

    def set_factory_policy(self, tag: str, params: Mapping[str, Any], *, date_raw: int = 0) -> FactoryOverflowPolicy:
        norm = str(tag).strip().upper()
        base = self.get_factory_policy(norm)
        mil_w = {str(k): float(v) for k, v in (params.get("mil_weights") or base.mil_weights).items()}
        dock_w = {str(k): float(v) for k, v in (params.get("dock_weights") or base.dock_weights).items()}
        pol = FactoryOverflowPolicy(
            mil_weights=mil_w or dict(base.mil_weights),
            dock_weights=dock_w or dict(base.dock_weights),
            max_per_line=max(5, min(150, int(params.get("max_per_line", base.max_per_line)))),
            respect_resources=bool(params.get("respect_resources", base.respect_resources)),
            deficit_threshold=int(params.get("deficit_threshold", base.deficit_threshold)),
            updated_date_raw=int(date_raw),
        )
        with self._lock:
            self._factory[norm] = pol
        return pol

    def get_research_policy(self, tag: str) -> ResearchAutoPolicy:
        with self._lock:
            return self._research.get(str(tag).strip().upper(), ResearchAutoPolicy())

    def set_research_policy(self, tag: str, params: Mapping[str, Any], *, date_raw: int = 0) -> ResearchAutoPolicy:
        norm = str(tag).strip().upper()
        base = self.get_research_policy(norm)
        raw_q = params.get("queue")
        queue = tuple(str(x).strip() for x in raw_q if str(x).strip()) if isinstance(raw_q, (list, tuple)) else base.queue
        raw_tr = params.get("tracks")
        tracks = tuple(str(x).strip().lower() for x in raw_tr if str(x).strip()) if isinstance(raw_tr, (list, tuple)) else base.tracks
        pol = ResearchAutoPolicy(
            queue=queue,
            tracks=tracks or base.tracks,
            max_ahead_years=max(0.0, min(5.0, float(params.get("max_ahead_years", base.max_ahead_years)))),
            updated_date_raw=int(date_raw),
        )
        with self._lock:
            self._research[norm] = pol
        return pol
