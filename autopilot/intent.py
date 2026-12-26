# -*- coding: utf-8 -*-
"""L2 耐过期战略意图模型与多国黑板（解耦慢脑推理与快脑落令，通用锁步与实时对抗）。"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

SUPPORTED_INTENT_KINDS = frozenset({
    "queue_construction",
    "set_focus",
    "reply_diplomacy",
    "select_event",
    "set_game_speed",
    "set_factory_policy",
    "set_research_policy",
})

# 仅宿主/裁判可用的控制指令，严禁开放给参赛国 AI 大脑（防止 AI 自行改慢/加快游戏速度）
HOST_ONLY_INTENT_KINDS = frozenset({"set_game_speed"})
COUNTRY_AI_INTENT_KINDS = frozenset(SUPPORTED_INTENT_KINDS - HOST_ONLY_INTENT_KINDS)


@dataclass
class StrategicIntent:
    """单条耐过期高层战略意图（由慢脑 LLM 或策略函数下发，由快脑在最新帧翻译为 CCommand）。"""

    intent_id: str
    tag: str
    kind: str
    params: Dict[str, Any] = field(default_factory=dict)
    issued_date_raw: int = 0
    ttl_days: int = 30
    priority: int = 50
    dedup_key: Optional[str] = None
    created_monotonic: float = field(default_factory=time.monotonic)
    attempts: int = 0
    max_attempts: int = 3
    status: str = "pending"  # "pending" | "executed" | "expired" | "failed" | "superseded"
    last_reason: str = ""

    def is_expired(self, current_date_raw: Optional[int]) -> bool:
        if current_date_raw is None or self.issued_date_raw <= 0 or self.ttl_days <= 0:
            return False
        return (int(current_date_raw) - int(self.issued_date_raw)) > int(self.ttl_days) * 24

    def to_dict(self) -> Dict[str, Any]:
        return {
            "intent_id": self.intent_id,
            "tag": self.tag,
            "kind": self.kind,
            "params": dict(self.params),
            "issued_date_raw": self.issued_date_raw,
            "ttl_days": self.ttl_days,
            "priority": self.priority,
            "dedup_key": self.dedup_key,
            "attempts": self.attempts,
            "status": self.status,
            "last_reason": self.last_reason,
        }


def make_intent(
    tag: str,
    kind: str,
    params: Dict[str, Any],
    *,
    issued_date_raw: int = 0,
    ttl_days: int = 30,
    priority: int = 50,
    dedup_key: Optional[str] = None,
    intent_id: Optional[str] = None,
) -> StrategicIntent:
    """校验并创建标准化 `StrategicIntent`。"""
    norm_kind = str(kind).strip()
    if norm_kind not in SUPPORTED_INTENT_KINDS:
        raise ValueError(f"不支持的意图类型: {kind!r}（允许: {sorted(SUPPORTED_INTENT_KINDS)}）")
    norm_tag = str(tag).strip().upper()
    if not norm_tag:
        raise ValueError("意图必须指定非空国家 TAG")
    iid = intent_id or f"{norm_tag}:{norm_kind}:{int(time.monotonic() * 1e6)}"
    return StrategicIntent(
        intent_id=iid,
        tag=norm_tag,
        kind=norm_kind,
        params=dict(params or {}),
        issued_date_raw=int(issued_date_raw),
        ttl_days=int(ttl_days),
        priority=int(priority),
        dedup_key=dedup_key,
    )


class IntentBlackboard:
    """线程安全的单国战略意图黑板（支持后台慢脑异步写入 + 前台快脑按优先级消费）。"""

    def __init__(self, tag: str) -> None:
        self.tag = str(tag).strip().upper()
        self._lock = threading.Lock()
        self._items: List[StrategicIntent] = []
        self._history: List[Dict[str, Any]] = []
        self._last_thought: str = ""
        self._last_updated_date_raw: int = 0

    def publish(
        self,
        intents: Sequence[StrategicIntent],
        *,
        thought_summary: str = "",
        date_raw: int = 0,
    ) -> int:
        """慢脑批量发布新意图；同 `dedup_key` 的旧 pending 意图自动标记为 superseded。"""
        accepted = 0
        with self._lock:
            if thought_summary:
                self._last_thought = str(thought_summary)
            if date_raw:
                self._last_updated_date_raw = int(date_raw)
            for item in intents:
                if item.tag != self.tag:
                    raise ValueError(f"黑板属于 {self.tag}，拒绝写入 {item.tag} 的意图")
                if item.dedup_key:
                    for old in self._items:
                        if old.status == "pending" and old.dedup_key == item.dedup_key:
                            old.status = "superseded"
                            old.last_reason = "replaced_by_newer_intent"
                self._items.append(item)
                accepted += 1
        return accepted

    def drain_due(self, current_date_raw: Optional[int], *, limit: int = 16) -> List[StrategicIntent]:
        """按优先级取出当前未过期、待执行的意图（过期意图自动归档为 expired）。"""
        due: List[StrategicIntent] = []
        with self._lock:
            for item in self._items:
                if item.status != "pending":
                    continue
                if item.is_expired(current_date_raw):
                    item.status = "expired"
                    item.last_reason = f"ttl_exceeded_at_{current_date_raw}"
                    self._history.append(item.to_dict())
                    continue
                due.append(item)
            due.sort(key=lambda x: (-x.priority, x.created_monotonic))
        return due[: max(1, int(limit))]

    def mark_outcome(self, intent: StrategicIntent, *, status: str, reason: str = "") -> None:
        with self._lock:
            intent.attempts += 1
            intent.last_reason = str(reason)
            if status == "retry" and intent.attempts < intent.max_attempts:
                intent.status = "pending"
                return
            intent.status = "failed" if status == "retry" else str(status)
            self._history.append(intent.to_dict())
            if len(self._history) > 200:
                del self._history[:-200]

    def summary(self) -> Dict[str, Any]:
        with self._lock:
            pending = [i.to_dict() for i in self._items if i.status == "pending"]
            return {
                "tag": self.tag,
                "pending_count": len(pending),
                "pending": pending,
                "recent_history": list(self._history[-10:]),
                "last_thought": self._last_thought,
                "last_updated_date_raw": self._last_updated_date_raw,
            }
