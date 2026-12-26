# -*- coding: utf-8 -*-
"""L3 参赛国 Agent 抽象与 H3 原版 AI 部长静音编排。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Sequence, Tuple

from autopilot.intent import IntentBlackboard, StrategicIntent
from engine_abi.transport import MINISTER_ALL
from game_model._abi_offsets import resolve_country
from game_model.fog import FogPolicy, IntelVisibilityFilter


@dataclass
class BrainDecision:
    """单国慢脑一次战略思考的结构化输出。"""

    intents: List[StrategicIntent] = field(default_factory=list)
    thought_summary: str = ""
    diplomatic_messages: List[Dict[str, Any]] = field(default_factory=list)


BrainFn = Callable[[Dict[str, Any]], BrainDecision]


@dataclass
class CountryAgent:
    """一国一主受控 Agent（绑定迷雾策略、部长静音掩码、慢脑函数与独立黑板）。"""

    tag: str
    brain_fn: BrainFn
    minister_mask: int = MINISTER_ALL
    fog_policy: FogPolicy = field(default_factory=FogPolicy)
    allies: Tuple[str, ...] = ()
    think_interval_days: int = 7
    blackboard: IntentBlackboard = field(init=False)
    fog_filter: IntelVisibilityFilter = field(init=False)

    def __post_init__(self) -> None:
        self.tag = str(self.tag).strip().upper()
        self.allies = tuple(str(a).strip().upper() for a in self.allies)
        self.blackboard = IntentBlackboard(self.tag)
        self.fog_filter = IntelVisibilityFilter(self.fog_policy)

    def think(self, world_snapshot: Dict[str, Any]) -> BrainDecision:
        """按本国战争迷雾过滤全局快照并调用慢脑生成战略意图。"""
        view = self.fog_filter.filter_world_for(world_snapshot, self.tag, allies=self.allies)
        decision = self.brain_fn(view)
        if not isinstance(decision, BrainDecision):
            raise TypeError(f"{self.tag} brain_fn 必须返回 BrainDecision，收到 {type(decision)!r}")
        date_raw = int(world_snapshot.get("date_raw") or 0)
        self.blackboard.publish(
            decision.intents,
            thought_summary=decision.thought_summary,
            date_raw=date_raw,
        )
        return decision


def apply_ai_masks(
    game: Any,
    bridge_client: Any,
    agents: Sequence[CountryAgent],
    *,
    allow_mute_player: bool = False,
) -> Dict[str, Dict[str, Any]]:
    """按参赛国列表批量下发 H3 原版 AI 部长静音掩码（默认拒绝误静音人类玩家国）。"""
    player_tag = ""
    pt_fn = getattr(game, "player_tag", None)
    if callable(pt_fn):
        try:
            player_tag = str(pt_fn() or "").strip().upper()
        except (RuntimeError, ValueError, KeyError, OSError):
            # 旁观者模式（observe）下引擎无玩家国（tag index 0），视为无人类受保护国
            player_tag = ""

    applied: Dict[str, Dict[str, Any]] = {}
    for ag in agents:
        if not allow_mute_player and player_tag and ag.tag == player_tag:
            applied[ag.tag] = {"ok": False, "skipped": "is_human_player"}
            continue
        co, _ = resolve_country(game, ag.tag)
        ptr = int(getattr(co, "ptr", 0) or 0)
        if ptr <= 0:
            applied[ag.tag] = {"ok": False, "skipped": "null_country_ptr"}
            continue
        applied[ag.tag] = bridge_client.set_ai_mask(ptr, ag.minister_mask)
    return applied


def clear_ai_masks(bridge_client: Any) -> Dict[str, Any]:
    """清空全部 H3 AI 静音表，将所有国家交还原版 AI。"""
    return bridge_client.clear_all_ai_masks()
