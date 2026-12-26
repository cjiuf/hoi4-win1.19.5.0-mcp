# -*- coding: utf-8 -*-
"""L3 双时钟驱动层（v2.1 架构的唯一分叉层）：
  - `LockstepDriver`：AI vs AI 锁步观海竞技场（主动停表 → 多国并发慢脑 → 暂停态 H1 即时落令 → 步进推进）
  - `RealtimeAsyncDriver`：人类不暂停实时对抗 LLM 敌国（绝不替人类停表 → 后台异步慢脑 → 快脑非阻塞落令）
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Protocol, Sequence, Tuple

from arena.agent import BrainDecision, CountryAgent, apply_ai_masks, clear_ai_masks
from autopilot.fast_executor import FastIntentExecutor
from game_model._abi_offsets import load_scalars
from game_model.country_snapshot import collect_multi_country_snapshot


class PauseController(Protocol):
    """游戏暂停与时钟读取抽象（支持离线注入假时钟做全确定性单测）。"""

    def is_paused(self) -> bool: ...
    def set_paused(self, paused: bool) -> None: ...
    def date_raw(self) -> int: ...


class IdlerPauseController:
    """基于 `G_IDLER + SESSION_IDLER_PAUSED` 的单机真实暂停控制器。"""

    def __init__(self, game: Any) -> None:
        self.game = game
        sc = load_scalars(game)
        self._g_idler_rva = int(sc["G_IDLER"])
        self._paused_off = int(sc["SESSION_IDLER_PAUSED"])

    def _idler_ptr(self) -> int:
        p = self.game.p
        ptr = int(p.u64(p.base + self._g_idler_rva))
        if not ptr:
            raise RuntimeError("G_IDLER 为空（当前未进入游戏对局）")
        return ptr

    def is_paused(self) -> bool:
        return bool(self.game.p.u8(self._idler_ptr() + self._paused_off))

    def set_paused(self, paused: bool) -> None:
        self.game.p.write(self._idler_ptr() + self._paused_off, b"\x01" if paused else b"\x00")

    def date_raw(self) -> int:
        return int(self.game.date_raw())


def _all_observed_tags(agents: Sequence[CountryAgent], extra_tags: Sequence[str]) -> List[str]:
    ordered: List[str] = []
    for t in [a.tag for a in agents] + [str(x).strip().upper() for x in extra_tags]:
        if t and t not in ordered:
            ordered.append(t)
    return ordered


class LockstepDriver:
    """AI vs AI 锁步观海竞技场驱动器。"""

    def __init__(
        self,
        game: Any,
        bridge_client: Any,
        executor: FastIntentExecutor,
        agents: Sequence[CountryAgent],
        *,
        observer_tags: Sequence[str] = (),
        pause_ctrl: Optional[PauseController] = None,
    ) -> None:
        self.game = game
        self.bridge = bridge_client
        self.executor = executor
        self.agents = list(agents)
        self.observer_tags = _all_observed_tags(self.agents, observer_tags)
        self.pause_ctrl: PauseController = pause_ctrl or IdlerPauseController(game)
        self.turn_index: int = 0

    def _parallel_think(self, world: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        results: Dict[str, Dict[str, Any]] = {}
        if not self.agents:
            return results
        workers = min(8, max(1, len(self.agents)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {ag.tag: (ag, time.perf_counter(), pool.submit(ag.think, world)) for ag in self.agents}
            for tag, (_ag, t0, fut) in futs.items():
                try:
                    dec: BrainDecision = fut.result()
                    results[tag] = {
                        "ok": True,
                        "intents_count": len(dec.intents),
                        "thought_summary": dec.thought_summary,
                        "diplomatic_messages": list(dec.diplomatic_messages),
                        "think_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                    }
                except Exception as exc:
                    results[tag] = {
                        "ok": False,
                        "error": str(exc),
                        "think_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                    }
        return results

    def _advance_hours(
        self,
        hours: int,
        *,
        timeout_s: float,
        poll_interval_s: float,
        early_stop_fn: Optional[Callable[[int], Optional[str]]],
        auto_unpause_popups: bool = True,
    ) -> Dict[str, Any]:
        start_raw = self.pause_ctrl.date_raw()
        target_raw = start_raw + max(0, int(hours))
        if hours <= 0:
            return {"start_raw": start_raw, "end_raw": start_raw, "delta_hours": 0, "stop_reason": "zero_step"}

        stop_reason = "reached_target"
        unpause_recoveries = 0
        t0 = time.perf_counter()
        self.pause_ctrl.set_paused(False)
        try:
            while True:
                cur = self.pause_ctrl.date_raw()
                if cur >= target_raw:
                    break
                if early_stop_fn is not None:
                    reason = early_stop_fn(cur)
                    if reason:
                        stop_reason = str(reason)
                        break
                if (time.perf_counter() - t0) >= timeout_s:
                    stop_reason = "timeout"
                    break
                if auto_unpause_popups and self.pause_ctrl.is_paused():
                    self.pause_ctrl.set_paused(False)
                    unpause_recoveries += 1
                time.sleep(poll_interval_s)
        finally:
            self.pause_ctrl.set_paused(True)
        end_raw = self.pause_ctrl.date_raw()
        return {
            "start_raw": start_raw,
            "end_raw": end_raw,
            "delta_hours": end_raw - start_raw,
            "elapsed_s": round(time.perf_counter() - t0, 3),
            "stop_reason": stop_reason,
            "unpause_recoveries": unpause_recoveries,
        }

    def run_turn(
        self,
        *,
        step_days: int = 7,
        advance_timeout_s: float = 30.0,
        poll_interval_s: float = 0.04,
        early_stop_fn: Optional[Callable[[int], Optional[str]]] = None,
    ) -> Dict[str, Any]:
        """执行一个完整锁步回合：暂停 → 并行慢脑 → 暂停态 H1 即时落令 → 步进推进 → 重暂停。"""
        self.turn_index += 1
        self.pause_ctrl.set_paused(True)
        masks = apply_ai_masks(self.game, self.bridge, self.agents)

        world = collect_multi_country_snapshot(
            self.game, self.observer_tags, include_queues=True, include_diplomacy=True, realtime_safe=False
        )
        t_think = time.perf_counter()
        think_reports = self._parallel_think(world)
        think_wall_ms = round((time.perf_counter() - t_think) * 1000.0, 2)

        exec_reports = self.executor.flush_all(
            [ag.blackboard for ag in self.agents],
            world.get("date_raw"),
        )
        advance = self._advance_hours(
            int(step_days) * 24,
            timeout_s=advance_timeout_s,
            poll_interval_s=poll_interval_s,
            early_stop_fn=early_stop_fn,
        )
        return {
            "turn": self.turn_index,
            "mode": "lockstep",
            "date_before": world.get("date"),
            "date_raw_before": world.get("date_raw"),
            "masks": masks,
            "think_wall_ms": think_wall_ms,
            "think_reports": think_reports,
            "exec_reports": exec_reports,
            "advance": advance,
        }

    def cleanup(self) -> Dict[str, Any]:
        return clear_ai_masks(self.bridge)


class RealtimeAsyncDriver:
    """人类不暂停实时对抗 LLM 敌国驱动器（绝不替人类停表，慢脑后台异步、快脑实时落令）。"""

    def __init__(
        self,
        game: Any,
        bridge_client: Any,
        executor: FastIntentExecutor,
        enemy_agents: Sequence[CountryAgent],
        *,
        observer_tags: Sequence[str] = (),
        pause_ctrl: Optional[PauseController] = None,
    ) -> None:
        self.game = game
        self.bridge = bridge_client
        self.executor = executor
        self.agents = list(enemy_agents)
        self.observer_tags = _all_observed_tags(self.agents, observer_tags)
        self.pause_ctrl: PauseController = pause_ctrl or IdlerPauseController(game)
        self._pool = ThreadPoolExecutor(max_workers=min(4, max(1, len(self.agents))))
        self._inflight_lock = threading.Lock()
        self._inflight: Dict[str, Tuple[float, Future]] = {}
        self._last_think_raw: Dict[str, int] = {}
        self._stop_evt = threading.Event()
        self._bg_thread: Optional[threading.Thread] = None
        self.tick_count: int = 0
        self.last_error: Optional[str] = None
        self.background_errors: List[str] = []

    def arm_ai_masks(self) -> Dict[str, Dict[str, Any]]:
        """仅静音受控 LLM 敌国，强制拒绝误静音人类玩家国。"""
        return apply_ai_masks(self.game, self.bridge, self.agents, allow_mute_player=False)

    def _collect_completed_futures(self) -> Dict[str, Dict[str, Any]]:
        finished: List[Tuple[str, float, Future]] = []
        with self._inflight_lock:
            for tag in list(self._inflight):
                t0, fut = self._inflight[tag]
                if fut.done():
                    self._inflight.pop(tag, None)
                    finished.append((tag, t0, fut))

        done_reports: Dict[str, Dict[str, Any]] = {}
        for tag, t0, fut in finished:
            think_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            try:
                dec: BrainDecision = fut.result()
                done_reports[tag] = {
                    "ok": True,
                    "intents_count": len(dec.intents),
                    "thought_summary": dec.thought_summary,
                    "diplomatic_messages": list(dec.diplomatic_messages),
                    "think_ms": think_ms,
                }
            except Exception as exc:
                done_reports[tag] = {"ok": False, "error": str(exc), "think_ms": think_ms}
        return done_reports

    def step_once_nonblocking(self) -> Dict[str, Any]:
        """非阻塞单次节拍：绝不暂停游戏；按游戏日异步触发到期慢脑，同时快脑立即落令。"""
        self.tick_count += 1
        cur_raw = self.pause_ctrl.date_raw()
        completed = self._collect_completed_futures()

        dispatched: List[str] = []
        with self._inflight_lock:
            due_agents = (
                []
                if self._stop_evt.is_set()
                else [
                    ag
                    for ag in self.agents
                    if ag.tag not in self._inflight
                    and (
                        ag.tag not in self._last_think_raw
                        or (cur_raw - self._last_think_raw[ag.tag]) >= max(1, ag.think_interval_days) * 24
                    )
                ]
            )
        if due_agents:
            world = collect_multi_country_snapshot(
                self.game, self.observer_tags, include_queues=True, include_diplomacy=True, realtime_safe=True
            )
            with self._inflight_lock:
                if not self._stop_evt.is_set():
                    for ag in due_agents:
                        if ag.tag in self._inflight:
                            continue
                        self._last_think_raw[ag.tag] = cur_raw
                        self._inflight[ag.tag] = (time.perf_counter(), self._pool.submit(ag.think, world))
                        dispatched.append(ag.tag)

        exec_reports = self.executor.flush_all(
            [ag.blackboard for ag in self.agents],
            cur_raw,
        )
        return {
            "tick": self.tick_count,
            "mode": "realtime_async",
            "date_raw": cur_raw,
            "dispatched_slow_brains": dispatched,
            "completed_slow_brains": completed,
            "exec_reports": exec_reports,
        }

    def start_background(self, *, poll_interval_s: float = 0.25) -> None:
        """在后台线程按节拍非阻塞驱动敌国慢脑与快脑，完全不阻塞人类操作。"""
        if self._bg_thread is not None and self._bg_thread.is_alive():
            return
        self.arm_ai_masks()
        self._stop_evt.clear()

        def _loop() -> None:
            while not self._stop_evt.is_set():
                try:
                    self.step_once_nonblocking()
                except (OSError, ValueError, RuntimeError) as exc:
                    msg = f"{type(exc).__name__}: {exc}"
                    self.last_error = msg
                    self.background_errors.append(msg)
                    if len(self.background_errors) > 32:
                        self.background_errors = self.background_errors[-32:]
                self._stop_evt.wait(max(0.05, float(poll_interval_s)))

        self._bg_thread = threading.Thread(target=_loop, name="siliconokw-realtime-arena", daemon=True)
        self._bg_thread.start()

    def stop(self, *, clear_masks: bool = True) -> Dict[str, Any]:
        self._stop_evt.set()
        if self._bg_thread is not None:
            self._bg_thread.join(timeout=3.0)
            self._bg_thread = None
        drain_errors: Dict[str, str] = {}
        with self._inflight_lock:
            pending = list(self._inflight.items())
            self._inflight.clear()
        for tag, (_t0, fut) in pending:
            try:
                fut.result(timeout=2.0)
            except Exception as exc:
                drain_errors[tag] = f"{type(exc).__name__}: {exc}"
        self._pool.shutdown(wait=False)
        if clear_masks:
            res = clear_ai_masks(self.bridge)
            if drain_errors:
                res["drain_errors"] = drain_errors
            return res
        return {"ok": True, "masks_cleared": False, "drain_errors": drain_errors}
