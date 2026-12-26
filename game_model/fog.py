# -*- coding: utf-8 -*-
"""L1 战争迷雾公平层（`IntelVisibilityFilter`）：按观察国情报渗透度裁剪他国快照。

设计目标：
  - 杜绝 AI vs AI / 人类 vs LLM 敌国场景下的「全图透视」作弊；
  - 对本国 100% 透传，对他国严格移除内存指针、内部队列、秘密外交与事件，
    并按情报等级将工厂数、师数等精确指标量化为确定性区间估算。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Optional, Tuple


@dataclass(frozen=True)
class FogPolicy:
    """单个参赛国的战争迷雾过滤策略。"""

    mode: str = "realistic"  # "strict" | "realistic" | "open"
    default_enemy_intel: float = 0.35
    default_neutral_intel: float = 0.25
    default_ally_intel: float = 0.85
    intel_overrides: Mapping[str, float] = field(default_factory=dict)


def quantize_band(value: Optional[float], intel: float, *, min_step: int = 5) -> Optional[Dict[str, Any]]:
    """按情报渗透度 `[0.0, 1.0]` 将精确数值转为确定性模糊区间（绝不泄露精确底牌）。"""
    if value is None:
        return None
    val = max(0.0, float(value))
    clamped = max(0.0, min(1.0, float(intel)))
    if clamped >= 0.90:
        return {"approx": int(round(val)), "band": [int(round(val)), int(round(val))], "intel": round(clamped, 2)}
    # 误差半宽随情报提升线性收敛：intel=0.0 -> ±45%，intel=0.8 -> ±9%
    half_ratio = max(0.05, 0.45 * (1.0 - clamped))
    step = max(min_step, int(round(val * half_ratio)))
    bucket = int(round(val / step) * step) if step > 0 else int(round(val))
    lo = max(0, bucket - step)
    hi = bucket + step
    return {"band": [lo, hi], "intel": round(clamped, 2)}


def _effective_intel(
    observer_snap: Dict[str, Any],
    target_snap: Dict[str, Any],
    policy: FogPolicy,
    allies: Tuple[str, ...] = (),
) -> float:
    target_tag = str(target_snap.get("tag") or "").upper()
    if target_tag in policy.intel_overrides:
        base = float(policy.intel_overrides[target_tag])
    elif target_tag in allies:
        base = policy.default_ally_intel
    else:
        enemies = set((observer_snap.get("military") or {}).get("enemies") or ())
        base = policy.default_enemy_intel if target_tag in enemies else policy.default_neutral_intel

    if policy.mode == "strict":
        return min(base, 0.35)
    return max(0.0, min(1.0, base))


def _sanitize_self_snapshot(snap: Dict[str, Any]) -> Dict[str, Any]:
    """本国快照完整保留业务信息，仅剥离非语义裸内存指针。"""
    out = dict(snap)
    out.pop("country_ptr", None)
    return out


def _filter_foreign_snapshot(
    target_snap: Dict[str, Any],
    intel: float,
    *,
    is_ally: bool,
) -> Dict[str, Any]:
    econ = target_snap.get("economy") or {}
    mil = target_snap.get("military") or {}
    total_factories = None
    cic = econ.get("civilian_factories")
    mic = econ.get("military_factories")
    nav = econ.get("dockyards")
    if any(x is not None for x in (cic, mic, nav)):
        total_factories = float(cic or 0) + float(mic or 0) + float(nav or 0)

    view: Dict[str, Any] = {
        "tag": target_snap.get("tag"),
        "visibility": "ally" if is_ally else ("high" if intel >= 0.70 else "medium" if intel >= 0.35 else "low"),
        "intel_level": round(intel, 2),
        "at_war": bool(mil.get("at_war")),
        "enemies": list(mil.get("enemies") or []),
        "states_count": mil.get("states_count"),
        "estimated_divisions": quantize_band(mil.get("divisions_count"), intel, min_step=5),
        "estimated_total_factories": quantize_band(total_factories, intel, min_step=5),
    }
    if is_ally or intel >= 0.50:
        view["estimated_military_factories"] = quantize_band(mic, intel, min_step=3)
        view["estimated_civilian_factories"] = quantize_band(cic, intel, min_step=3)
    if is_ally or intel >= 0.60:
        view["current_focus"] = target_snap.get("current_focus")
    return view


class IntelVisibilityFilter:
    """将全局多国只读快照裁剪为指定观察国合法可见的迷雾视角。"""

    def __init__(self, policy: Optional[FogPolicy] = None) -> None:
        self.policy = policy or FogPolicy()

    def filter_world_for(
        self,
        world_snapshot: Dict[str, Any],
        observer_tag: str,
        *,
        allies: Tuple[str, ...] = (),
    ) -> Dict[str, Any]:
        obs = str(observer_tag).strip().upper()
        countries = world_snapshot.get("countries") or {}
        if obs not in countries:
            raise KeyError(f"全局快照中不存在观察国 {obs!r}")

        obs_snap = countries[obs]
        ally_set = {str(a).strip().upper() for a in allies}

        if self.policy.mode == "open":
            foreign = {
                t: _sanitize_self_snapshot(s)
                for t, s in countries.items()
                if t != obs
            }
        else:
            foreign = {}
            for t, s in countries.items():
                if t == obs:
                    continue
                is_ally = t in ally_set
                intel = _effective_intel(obs_snap, s, self.policy, tuple(ally_set))
                foreign[t] = _filter_foreign_snapshot(s, intel, is_ally=is_ally)

        return {
            "observer": obs,
            "date_raw": world_snapshot.get("date_raw"),
            "date": world_snapshot.get("date"),
            "fog_mode": self.policy.mode,
            "self": _sanitize_self_snapshot(obs_snap),
            "others": foreign,
        }
