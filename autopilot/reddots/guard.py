# -*- coding: utf-8 -*-
"""闸门 C：红点后台纯只读急刹守护线程与状态摘要。"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, Optional

from .rules import CONFIG, _LOCK, _force_pause_safe, _is_paused_fast


class RedDotGuard:
    """轻量纯只读后台急刹守护线程。

    只在游戏未暂停（运行中）时每 ~1.5s 轻扫一次；一旦命中尚未急刹过的阻塞红点，
    立即直写 1 字节暂停位物理停表，绝不抢窗口焦点、绝不调用引擎注入、绝不重复按暂停。
    """

    def __init__(self, evaluate_fn: Callable[..., Dict[str, Any]], get_state_fn: Callable[[Any], Dict[str, Any]]) -> None:
        self._evaluate = evaluate_fn
        self._get_state = get_state_fn
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._game_getter: Optional[Callable[[], Any]] = None
        self._busy_check: Optional[Callable[[], bool]] = None
        self.last_pause: Optional[Dict[str, Any]] = None
        self.ticks = 0
        self.brakes = 0

    def start(self, game_getter: Callable[[], Any], busy_check: Optional[Callable[[], bool]] = None) -> bool:
        with self._lock:
            self._game_getter = game_getter
            self._busy_check = busy_check
            if self._thread is not None and self._thread.is_alive():
                return True
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="hoi4-reddot-guard", daemon=True)
            self._thread.start()
            return True

    def stop(self) -> bool:
        with self._lock:
            self._stop.set()
            t, self._thread = self._thread, None
        if t is not None and t.is_alive():
            t.join(timeout=2.5)
        return True

    def is_running(self) -> bool:
        t = self._thread
        return bool(t is not None and t.is_alive() and not self._stop.is_set())

    def poll_once(self, g: Any, *, pause_fn: Any = None, is_paused_fn: Any = None) -> Optional[Dict[str, Any]]:
        if not CONFIG.get("enabled", True) or not CONFIG.get("guard_enabled", True):
            return None
        check_paused = is_paused_fn or _is_paused_fast
        if check_paused(g) is not False:
            return None
        ev = self._evaluate(g, fast=True)
        if not ev.get("has_blocking"):
            return None
        with _LOCK:
            st = self._get_state(g)
            fresh = [it for it in ev["blocking"] if st["braked_sigs"].get(it["code"]) != it["signature"]]
            if not fresh:
                return None
            do_pause = pause_fn or _force_pause_safe
            did_pause = do_pause(g)
            for it in fresh:
                st["braked_sigs"][it["code"]] = it["signature"]
            rec = {
                "at_unix": round(time.time(), 1),
                "date": ev.get("date"),
                "paused": did_pause,
                "codes": [x["code"] for x in fresh],
                "titles": [x["title"] for x in fresh[:4]],
            }
            self.last_pause = rec
            self.brakes += 1
            return rec

    def _loop(self) -> None:
        while not self._stop.is_set():
            if self._stop.wait(max(0.5, float(CONFIG.get("guard_poll_seconds", 1.5)))):
                break
            if not CONFIG.get("enabled", True) or not CONFIG.get("guard_enabled", True):
                continue
            try:
                if (self._busy_check and self._busy_check()) or self._game_getter is None:
                    continue
                g = self._game_getter()
                if g is not None:
                    self.ticks += 1
                    self.poll_once(g)
            except Exception:
                continue
