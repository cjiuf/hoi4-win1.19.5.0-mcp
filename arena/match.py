# -*- coding: utf-8 -*-
"""L3 多国竞技场对局编排器（统一驱动 2–6 大国异构模型锁步观海 & 人类实时对抗）。"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from arena.agent import CountryAgent
from arena.clocks import LockstepDriver, PauseController, RealtimeAsyncDriver
from arena.providers import HttpPostFn, ModelSpec, build_llm_brain
from arena.telemetry import ArenaTelemetry
from autopilot.fast_executor import FastIntentExecutor
from autopilot.intent import make_intent
from engine_abi.transport import MINISTER_ALL
from game_model.country_snapshot import collect_multi_country_snapshot
from game_model.fog import FogPolicy

_COUNTRY_COLORS = {
    "GER": "#94a3b8",
    "SOV": "#ef4444",
    "USA": "#3b82f6",
    "ENG": "#f59e0b",
    "FRA": "#60a5fa",
    "ITA": "#22c55e",
    "JAP": "#f43f5e",
    "CHI": "#eab308",
}


@dataclass(frozen=True)
class CountrySlot:
    """单个参战国席位配置（一国一主）。"""

    tag: str
    model: ModelSpec = field(default_factory=ModelSpec)
    minister_mask: int = MINISTER_ALL
    fog_policy: FogPolicy = field(default_factory=FogPolicy)
    allies: Tuple[str, ...] = ()
    think_interval_days: int = 7
    color: str = ""
    fallback_to_heuristic: bool = False


@dataclass
class ArenaMatchConfig:
    """多国对局配置（支持 2–6 大国异构模型锁步，或人类实时对抗多国 LLM 敌国）。"""

    match_id: str = "siliconokw-arena"
    mode: str = "lockstep"  # "lockstep" | "realtime"
    slots: List[CountrySlot] = field(default_factory=list)
    observer_tags: List[str] = field(default_factory=list)
    step_days: int = 7
    advance_timeout_s: float = 30.0
    dry_run: bool = False
    log_jsonl_path: Optional[str] = None


def _color_for_tag(tag: str, custom: str) -> str:
    if custom:
        return custom
    return _COUNTRY_COLORS.get(tag.upper(), "#a78bfa")


class ArenaMatchRunner:
    """把异构模型大脑、双时钟驱动器与 `ArenaTelemetry` 串接为开箱即用的多国竞技场。"""

    def __init__(
        self,
        game: Any,
        bridge_client: Any,
        profile: Dict[str, Any],
        config: ArenaMatchConfig,
        *,
        pause_ctrl: Optional[PauseController] = None,
        http_post: Optional[HttpPostFn] = None,
        telemetry: Optional[ArenaTelemetry] = None,
    ) -> None:
        if config.mode not in ("lockstep", "realtime"):
            raise ValueError(f"不支持的对局模式: {config.mode!r}")
        if not config.slots:
            raise ValueError("ArenaMatchConfig.slots 至少需配置 1 个受控国")

        self.game = game
        self.bridge = bridge_client
        self.profile = profile
        self.config = config
        self._ctrl_lock = threading.Lock()
        self._turn_active = False
        self.telemetry = telemetry or ArenaTelemetry(
            match_id=config.match_id,
            mode=config.mode,
            log_jsonl_path=config.log_jsonl_path,
        )
        self.executor = FastIntentExecutor(game, bridge_client, profile, dry_run=config.dry_run)

        self.agents: List[CountryAgent] = []
        seen_tags: List[str] = []
        for slot in config.slots:
            tag = str(slot.tag).strip().upper()
            if tag in seen_tags:
                raise ValueError(f"违反「一国一主」原则：重复配置国家 {tag}")
            seen_tags.append(tag)
            brain_fn = build_llm_brain(
                tag,
                slot.model,
                inbox_fn=self.telemetry.inbox_for,
                http_post=http_post,
                fallback_to_heuristic=slot.fallback_to_heuristic,
            )
            self.agents.append(
                CountryAgent(
                    tag=tag,
                    brain_fn=brain_fn,
                    minister_mask=slot.minister_mask,
                    fog_policy=slot.fog_policy,
                    allies=slot.allies,
                    think_interval_days=slot.think_interval_days,
                )
            )
            self.telemetry.register_country(
                tag,
                model_label=slot.model.display_label(),
                provider=slot.model.provider,
                role="ai",
                color=_color_for_tag(tag, slot.color),
            )

        for obs in config.observer_tags:
            otag = str(obs).strip().upper()
            if otag and otag not in seen_tags:
                self.telemetry.register_country(
                    otag,
                    model_label="Human / Observer",
                    provider="human",
                    role="human",
                    color=_color_for_tag(otag, ""),
                )

        if config.mode == "lockstep":
            self.driver: Any = LockstepDriver(
                game,
                bridge_client,
                self.executor,
                self.agents,
                observer_tags=config.observer_tags,
                pause_ctrl=pause_ctrl,
            )
        else:
            self.driver = RealtimeAsyncDriver(
                game,
                bridge_client,
                self.executor,
                self.agents,
                observer_tags=config.observer_tags,
                pause_ctrl=pause_ctrl,
            )
        self.telemetry.update_status(status="ready")

    def _observed_tags(self) -> List[str]:
        return list(self.driver.observer_tags)

    def sync_world_telemetry(self, *, realtime_safe: bool) -> Dict[str, Any]:
        with self._ctrl_lock:
            world = collect_multi_country_snapshot(
                self.game,
                self._observed_tags(),
                include_queues=True,
                include_diplomacy=False,
                realtime_safe=realtime_safe,
            )
        self.telemetry.record_world_snapshot(world)
        return world

    def run_lockstep_turn(
        self,
        *,
        step_days: Optional[int] = None,
        advance_timeout_s: Optional[float] = None,
        early_stop_fn: Optional[Callable[[int], Optional[str]]] = None,
    ) -> Dict[str, Any]:
        if self.config.mode != "lockstep":
            raise RuntimeError("当前对局不是 lockstep 模式")
        self.telemetry.update_status(status="running")
        self._turn_active = True
        try:
            rep = self.driver.run_turn(
                step_days=int(step_days if step_days is not None else self.config.step_days),
                advance_timeout_s=float(
                    advance_timeout_s if advance_timeout_s is not None else self.config.advance_timeout_s
                ),
                early_stop_fn=early_stop_fn,
            )
        finally:
            self._turn_active = False
        date_str = str(rep.get("date_before") or "")
        date_raw = int(rep.get("date_raw_before") or 0)
        for tag, tr in (rep.get("think_reports") or {}).items():
            self.telemetry.record_thought(tag, tr, date=date_str, date_raw=date_raw)
        self.telemetry.record_executions(rep.get("exec_reports") or {}, date=date_str)
        self.sync_world_telemetry(realtime_safe=False)
        self.telemetry.update_status(
            status="paused_between_turns",
            turn=rep.get("turn"),
            paused=True,
        )
        return rep

    def run_lockstep_campaign(
        self,
        *,
        turns: int,
        step_days: Optional[int] = None,
        on_turn: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> List[Dict[str, Any]]:
        reports: List[Dict[str, Any]] = []
        for _ in range(max(1, int(turns))):
            rep = self.run_lockstep_turn(step_days=step_days)
            reports.append(rep)
            if callable(on_turn):
                on_turn(rep)
        self.telemetry.update_status(status="finished")
        return reports

    def step_realtime_once(self) -> Dict[str, Any]:
        if self.config.mode != "realtime":
            raise RuntimeError("当前对局不是 realtime 模式")
        with self._ctrl_lock:
            rep = self.driver.step_once_nonblocking()
            paused_now = bool(self.driver.pause_ctrl.is_paused())
        for tag, tr in (rep.get("completed_slow_brains") or {}).items():
            self.telemetry.record_thought(tag, tr, date_raw=int(rep.get("date_raw") or 0))
        self.telemetry.record_executions(rep.get("exec_reports") or {})
        self.sync_world_telemetry(realtime_safe=True)
        self.telemetry.update_status(
            status="realtime_running",
            tick=rep.get("tick"),
            paused=paused_now,
        )
        return rep

    def _handle_pause_action(self, act: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        if self.config.mode == "lockstep" and self._turn_active:
            return {"ok": False, "action": act, "error": "lockstep_turn_in_progress"}
        if act == "set_pause":
            raw_p = payload.get("paused")
            if not isinstance(raw_p, bool):
                raise ValueError("paused 必须为布尔值")
            want = raw_p
        else:
            want = None
        with self._ctrl_lock:
            pctrl = self.driver.pause_ctrl
            cur = bool(pctrl.is_paused())
            target = (not cur) if want is None else want
            pctrl.set_paused(target)
            self.telemetry.update_status(paused=target)
            return {"ok": True, "action": act, "paused": target}

    def _handle_speed_action(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        raw_spd = payload.get("speed")
        if isinstance(raw_spd, bool) or not isinstance(raw_spd, int):
            raise ValueError("speed 必须为 1..5 的整数")
        if raw_spd < 1 or raw_spd > 5:
            raise ValueError("speed 必须在 1..5 之间")
        if self.bridge is None and not self.config.dry_run:
            return {"ok": False, "action": "set_speed", "error": "bridge_unavailable"}
        with self._ctrl_lock:
            tag = self.agents[0].tag if self.agents else "GER"
            res = self.executor.execute_one(make_intent(tag, "set_game_speed", {"speed": raw_spd}))
        status = res[0] if isinstance(res, tuple) and res else None
        ok = status in ("applied", "dry_run") if status is not None else bool(res)
        return {"ok": ok, "action": "set_speed", "speed": raw_spd, "status": status, "result": res}

    def handle_control_action(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """处理来自悬浮窗或本地观战台的安全交互控制请求。"""
        act = str(payload.get("action") or "").strip().lower()
        if act in ("toggle_pause", "set_pause"):
            return self._handle_pause_action(act, payload)
        if act == "set_speed":
            return self._handle_speed_action(payload)
        if act == "send_cable":
            default_from = (
                self.config.observer_tags[0]
                if self.config.observer_tags
                else "HUMAN"
            )
            cable = self.telemetry.record_human_cable(
                str(payload.get("from") or default_from),
                str(payload.get("to") or ""),
                str(payload.get("content") or ""),
            )
            return {"ok": True, "action": act, "cable": cable}
        if act == "refresh":
            world = self.sync_world_telemetry(realtime_safe=(self.config.mode == "realtime"))
            return {"ok": True, "action": act, "date": world.get("date")}
        raise ValueError(f"不支持的控制动作: {act!r}")

    def cleanup(self) -> Dict[str, Any]:
        self.telemetry.update_status(status="stopped")
        with self._ctrl_lock:
            if self.config.mode == "realtime":
                return self.driver.stop(clear_masks=True)
            return self.driver.cleanup()
