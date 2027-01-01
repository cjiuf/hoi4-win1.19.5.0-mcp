# -*- coding: utf-8 -*-
"""L3 多国竞技场遥测事件总线、国力曲线缓冲与秘密外交电报箱。"""
from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Dict, List, Optional


class ArenaTelemetry:
    """线程安全的多国对局遥测中心（供 Web/OBS 观战台实时拉取与可选 JSONL 存档）。"""

    def __init__(
        self,
        *,
        match_id: str = "siliconokw-arena",
        mode: str = "lockstep",
        max_points: int = 512,
        max_events: int = 240,
        log_jsonl_path: Optional[str] = None,
    ) -> None:
        self.match_id = str(match_id)
        self.mode = str(mode)
        self._max_points = max(16, int(max_points))
        self._max_events = max(32, int(max_events))
        self._log_path = log_jsonl_path
        self._lock = threading.Lock()
        self._io_lock = threading.Lock()
        self._started_at = time.time()
        self._meta: Dict[str, Any] = {
            "date": "",
            "date_raw": 0,
            "turn": 0,
            "tick": 0,
            "paused": True,
            "h3_skip_count": 0,
            "frame_seq": 0,
            "status": "idle",
        }
        self._roster: Dict[str, Dict[str, Any]] = {}
        self._timeline: List[Dict[str, Any]] = []
        self._thoughts: List[Dict[str, Any]] = []
        self._diplomacy: List[Dict[str, Any]] = []
        self._executions: List[Dict[str, Any]] = []
        self._latest_countries: Dict[str, Dict[str, Any]] = {}

    def _append_jsonl(self, record: Dict[str, Any]) -> None:
        if not self._log_path:
            return
        with self._io_lock:
            parent = os.path.dirname(os.path.abspath(self._log_path))
            if parent and not os.path.isdir(parent):
                os.makedirs(parent, exist_ok=True)
            with open(self._log_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def register_country(
        self,
        tag: str,
        *,
        model_label: str,
        provider: str,
        role: str = "ai",
        color: str = "#60a5fa",
    ) -> None:
        norm = str(tag).strip().upper()
        with self._lock:
            self._roster[norm] = {
                "tag": norm,
                "model_label": str(model_label),
                "provider": str(provider),
                "role": str(role),
                "color": str(color),
            }

    def update_status(
        self,
        *,
        status: Optional[str] = None,
        turn: Optional[int] = None,
        tick: Optional[int] = None,
        paused: Optional[bool] = None,
        h3_skip_count: Optional[int] = None,
        frame_seq: Optional[int] = None,
    ) -> None:
        with self._lock:
            if status is not None:
                self._meta["status"] = str(status)
            if turn is not None:
                self._meta["turn"] = int(turn)
            if tick is not None:
                self._meta["tick"] = int(tick)
            if paused is not None:
                self._meta["paused"] = bool(paused)
            if h3_skip_count is not None:
                self._meta["h3_skip_count"] = int(h3_skip_count)
            if frame_seq is not None:
                self._meta["frame_seq"] = int(frame_seq)

    def record_world_snapshot(self, world: Dict[str, Any]) -> None:
        """从 L1 多国快照提取国力与军力曲线采样点（绝不保留裸指针）。"""
        date_text = str(world.get("date") or "")
        date_raw = int(world.get("date_raw") or 0)
        point_countries: Dict[str, Dict[str, Any]] = {}
        for tag, snap in (world.get("countries") or {}).items():
            econ = snap.get("economy") or {}
            mil = snap.get("military") or {}
            civ = int(econ.get("civilian_factories") or 0)
            mic = int(econ.get("military_factories") or 0)
            nav = int(econ.get("dockyards") or 0)
            point_countries[tag] = {
                "tag": tag,
                "is_player": bool(snap.get("is_player")),
                "pp": econ.get("political_power"),
                "stability": econ.get("stability"),
                "war_support": econ.get("war_support"),
                "manpower": econ.get("manpower"),
                "civ": civ,
                "mic": mic,
                "dockyards": nav,
                "total_factories": civ + mic + nav,
                "cq_len": int(econ.get("construction_queue_len") or 0),
                "divisions": int(mil.get("divisions_count") or 0),
                "states": int(mil.get("states_count") or 0),
                "at_war": bool(mil.get("at_war")),
                "enemies": list(mil.get("enemies") or []),
            }

        entry = {
            "ts": round(time.time(), 2),
            "date": date_text,
            "date_raw": date_raw,
            "countries": point_countries,
        }
        is_new_point = False
        with self._lock:
            self._meta["date"] = date_text
            self._meta["date_raw"] = date_raw
            self._latest_countries = point_countries
            if not self._timeline or self._timeline[-1].get("date_raw") != date_raw:
                self._timeline.append(entry)
                is_new_point = True
                if len(self._timeline) > self._max_points:
                    del self._timeline[: len(self._timeline) - self._max_points]
            else:
                self._timeline[-1] = entry
        if is_new_point:
            self._append_jsonl({"type": "world_point", **entry})

    def record_thought(
        self,
        tag: str,
        report: Dict[str, Any],
        *,
        date: str = "",
        date_raw: int = 0,
    ) -> None:
        norm = str(tag).strip().upper()
        with self._lock:
            label = (self._roster.get(norm) or {}).get("model_label", norm)
            item = {
                "ts": round(time.time(), 2),
                "date": date or self._meta.get("date", ""),
                "date_raw": int(date_raw or self._meta.get("date_raw") or 0),
                "tag": norm,
                "model_label": label,
                "ok": bool(report.get("ok")),
                "intents_count": int(report.get("intents_count") or 0),
                "think_ms": report.get("think_ms"),
                "thought_summary": str(report.get("thought_summary") or ""),
                "error": report.get("error"),
            }
            self._thoughts.append(item)
            if len(self._thoughts) > self._max_events:
                del self._thoughts[: len(self._thoughts) - self._max_events]

            new_cables: List[Dict[str, Any]] = []
            for raw_msg in report.get("diplomatic_messages") or []:
                if not isinstance(raw_msg, dict):
                    continue
                to_tag = str(raw_msg.get("to") or "").strip().upper()
                content = str(raw_msg.get("content") or "").strip()
                if not to_tag or not content:
                    continue
                cable = {
                    "ts": round(time.time(), 2),
                    "date": item["date"],
                    "date_raw": item["date_raw"],
                    "from": norm,
                    "to": to_tag,
                    "content": content,
                }
                self._diplomacy.append(cable)
                new_cables.append(cable)
            if len(self._diplomacy) > self._max_events:
                del self._diplomacy[: len(self._diplomacy) - self._max_events]
        self._append_jsonl({"type": "thought", **item})
        for cable in new_cables:
            self._append_jsonl({"type": "diplomacy", **cable})

    def record_executions(
        self, exec_reports: Dict[str, List[Dict[str, Any]]], *, date: str = ""
    ) -> None:
        new_rows: List[Dict[str, Any]] = []
        with self._lock:
            cur_date = date or self._meta.get("date", "")
            for tag, items in (exec_reports or {}).items():
                for it in items or []:
                    det = it.get("detail") or {}
                    row = {
                        "ts": round(time.time(), 2),
                        "date": cur_date,
                        "tag": str(tag).upper(),
                        "kind": it.get("kind"),
                        "status": it.get("status"),
                        "elapsed_us": det.get("elapsed_us"),
                        "state_id": det.get("state_id"),
                        "reason": det.get("reason") or det.get("aborted_reason") or det.get("error"),
                    }
                    self._executions.append(row)
                    new_rows.append(row)
            if len(self._executions) > self._max_events:
                del self._executions[: len(self._executions) - self._max_events]
        for row in new_rows:
            self._append_jsonl({"type": "execution", **row})

    def record_human_cable(
        self,
        from_tag: str,
        to_tag: str,
        content: str,
        *,
        date: str = "",
        date_raw: int = 0,
    ) -> Dict[str, Any]:
        """写入人类玩家/观战者通过悬浮窗或观战台发送的外交电报（支持 `ALL` 广播）。"""
        sender = str(from_tag or "HUMAN").strip().upper() or "HUMAN"
        target = str(to_tag or "").strip().upper()
        body = str(content or "").strip()[:300]
        if not target or not body:
            raise ValueError("外交电报必须指定目标国家与非空正文")
        with self._lock:
            cable = {
                "ts": round(time.time(), 2),
                "date": date or self._meta.get("date", ""),
                "date_raw": int(date_raw or self._meta.get("date_raw") or 0),
                "from": sender,
                "to": target,
                "content": body,
                "human": True,
            }
            self._diplomacy.append(cable)
            if len(self._diplomacy) > self._max_events:
                del self._diplomacy[: len(self._diplomacy) - self._max_events]
        self._append_jsonl({"type": "diplomacy", **cable})
        return cable

    def inbox_for(self, tag: str, *, limit: int = 8) -> List[Dict[str, Any]]:
        """返回发给目标国家（含 `ALL` 广播）的最近秘密外交电报，不泄露无关第三国密电。"""
        norm = str(tag).strip().upper()
        with self._lock:
            matched = [
                c for c in self._diplomacy
                if c.get("to") in (norm, "ALL") and c.get("from") != norm
            ]
            return list(matched[-max(1, int(limit)) :])

    def snapshot(self) -> Dict[str, Any]:
        """返回供 Web/OBS 观战台与桌面悬浮窗渲染的完整只读 JSON 状态包。"""
        with self._lock:
            return {
                "source": "arena",
                "match_id": self.match_id,
                "mode": self.mode,
                "uptime_s": round(time.time() - self._started_at, 1),
                "meta": dict(self._meta),
                "roster": dict(self._roster),
                "latest_countries": dict(self._latest_countries),
                "timeline": list(self._timeline[-160:]),
                "thoughts": list(self._thoughts[-40:]),
                "diplomacy": list(self._diplomacy[-40:]),
                "executions": list(self._executions[-40:]),
            }
