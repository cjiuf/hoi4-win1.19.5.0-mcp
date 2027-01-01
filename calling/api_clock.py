# -*- coding: utf-8 -*-
"""实时时钟读取、单调防倒退护栏与日期结构化报告 Mixin（拆解自 calling/api.py）。"""
from __future__ import annotations

import struct
import time
from typing import Optional

import offsets as O

from api_clock_scan import (
    ClockScanMixin,
    date_bookmark_shape,
    date_plausible,
    date_to_parts,
    parts_to_date,
)
from api_country import _sdiv


class ClockMixin(ClockScanMixin):
    """封装 CCurrentGameState+0x468 精确时钟、防停滞回落与 date() 语义报告。"""

    def dismiss_popups_and_unpause(self):
        """清除 CInGameIdler 暂停标志以恢复时钟（绝不使用合成按键注入）。"""
        try:
            import session as _sess
            from engine_abi.version_gate import ensure_live_version
            ensure_live_version(self, only_if_live=True)
            idl = self.p.u64(self.va(_sess.G_IDLER))
            if idl and self.p.u8(idl + _sess.IDLER_PAUSED) != 0:
                self.p.write(idl + _sess.IDLER_PAUSED, b"\x00")
        except Exception as _ue:
            import diag as _diag
            _diag.warn("api.dismiss_unpause.write_pause", _ue)
        return True

    def _gs_clock_raw(self):
        """直读 CCurrentGameState+0x468 精确时钟并与 +0x478/+0x484/+0x488 三重自洽校验。"""
        off, base, offv = getattr(O, "GS_CLOCK", None), getattr(O, "G_GAMESTATE", None), getattr(O, "GS_CLOCK_OFF", None)
        if off is None or base is None or offv is None:
            return None
        try:
            gs = self.p.u64(self.p.base + base)
            if not gs:
                return None
            tick = self.p.i32(gs + off)
            if not (0 < tick < 0x7FFFFFFF):
                return None
            val = int(tick) - int(offv)
            try:
                y, doy, m1 = self.p.i32(gs + 0x478), self.p.i32(gs + 0x484), self.p.i32(gs + 0x488)
                days = val // 24
                if not (1800 <= y <= 2200 and abs(days - (y * 365 + doy)) <= 1 and 0 <= m1 <= 11):
                    self._gs_clock_reject = {"year": y, "doy": doy, "month0": m1, "decoded": [days // 365, days % 365]}
                    return None
                self._gs_clock_reject = None
            except (OSError, struct.error, KeyError, AttributeError, TypeError, ValueError, RuntimeError):
                self._gs_clock_reject = None
            return val
        except (OSError, struct.error, KeyError, AttributeError, TypeError, ValueError, RuntimeError):
            return None

    def _handle_implausible_date(self, v, logd):
        if isinstance(getattr(self, "_date_debug", None), dict):
            self._date_debug["gated_midnight_bookmark"] = v
        self._date_verified = False
        try:
            import session as _sess_d
            running = not bool(_sess_d.is_paused(self))
        except (OSError, ImportError, AttributeError, TypeError, ValueError, RuntimeError):
            running = False
        if running and time.time() - getattr(self, "_gate_rescan_at", 0.0) > 120.0:
            self._gate_rescan_at = time.time()
            bad = getattr(self, "_win_date", None)
            if bad and hasattr(getattr(self, "_dead_date_addrs", None), "add"):
                self._dead_date_addrs.add(bad)
            self._win_date = self._win_date_pid = self._date_exact_cache = self._date_addr = None
        if getattr(self, "_date_high", None) and logd and self._date_high > logd:
            self._date_high = int(logd)
        if logd:
            self._date_last = int(logd)
            return int(logd)
        return v

    def date_raw(self) -> int:
        """获取权威实时小时计数（优先 CCurrentGameState+0x468，回退时施加书签硬门禁）。"""
        exact = self._gs_clock_raw()
        if exact is not None:
            self._gs_clock_ok = True
            self._date_verified = True
            self._date_addr = self._win_date = None
            dbg = dict(getattr(self, "_date_debug", None) or {})
            dbg.update({"gs_clock": True, "pick_reason": None})
            self._date_debug = dbg
            return int(exact)
        if isinstance(getattr(self, "_date_debug", None), dict):
            self._date_debug.pop("gs_clock", None)
        v = self._date_raw_inner()
        if getattr(self, "_date_debug", None):
            self._date_debug.pop("gated_midnight_bookmark", None)
        logd = self._safe_log_date()
        if v and not date_plausible(v, logd, self._log_age_s()):
            return self._handle_implausible_date(v, logd)
        return v

    def _scan_date(self, force=False):
        """限流重定位日期地址（每 120 秒最多全扫一次，避免拖爆工具超时）。"""
        now = time.time()
        if getattr(self, "_date_addr", None) and not force:
            return self._date_addr
        if now - getattr(self, "_date_scan_at", 0.0) <= 120.0:
            return None
        self._date_scan_at = now
        try:
            return self.find_date_address(force=True)
        except Exception:
            return None

    def _reset_date_state_if_pid_changed(self):
        try:
            pid = self.p.pid
        except Exception:
            pid = None
        if getattr(self, "_date_pid", None) == pid:
            return
        self._date_pid = pid
        self._date_addr = self._date_last = self._date_static = self._date_high = None
        self._date_retry_at = 0
        self._date_exact_cache = self._win_date = self._win_date_pid = self._win_date_last = None
        self._dead_date_addrs = set()

    def _try_verified_addr_fastpath(self, addr, lo, hi):
        """校验已认证 CDate 地址；合格直接返回小时值，否则标死并回落。"""
        v = self.p.i32(addr)
        lrv = self._log_date()
        if lo <= v <= hi and lrv and lo <= lrv <= hi and v > lrv + 24 * 60:
            self._blacklist_date_addr(addr)
            return None, None
        if lo <= v <= hi and not (lrv and v < lrv - 48):
            self._date_last = v
            self._date_static = (v, time.time())
            hi0 = getattr(self, "_date_high", None)
            self._date_high = v if (not hi0 or v >= hi0) else hi0
            return v, addr
        if lo <= v <= hi:
            self._blacklist_date_addr(addr)
            return None, None
        return None, addr

    def _blacklist_date_addr(self, addr):
        dead = getattr(self, "_dead_date_addrs", None)
        if hasattr(dead, "add"):
            dead.add(addr)
        self._date_addr = None
        self._date_verified = False

    def _try_rescan_value(self, lo, hi, cond):
        self._date_addr = None
        try:
            a2 = self._scan_date(force=True)
            v2 = self.p.i32(a2) if a2 else 0
            if lo <= v2 <= hi and cond(v2):
                return v2
        except (OSError, struct.error, KeyError, AttributeError, TypeError, ValueError, RuntimeError):
            return None
        return None

    def _apply_date_monotonic_guards(self, v, lo, hi):
        """依次应用日志下界、历史防倒退、高水位单调与单步跳变保护。"""
        log_ref = self._log_date()
        if log_ref and lo <= log_ref <= hi and v < log_ref - 48:
            v = self._try_rescan_value(lo, hi, lambda x: x > v) or v
            v = max(v, log_ref) if v < log_ref - 48 else v

        prev = getattr(self, "_date_last", None)
        if prev and lo <= prev <= hi and v < prev - 240:
            v = self._try_rescan_value(lo, hi, lambda x: x >= prev - 240) or prev

        hi_mark = getattr(self, "_date_high", None)
        lrhi = self._log_date()
        if hi_mark is not None and lrhi and lo <= lrhi <= hi and hi_mark > lrhi + 24 * 550:
            hi_mark = self._date_high = lrhi
        if hi_mark is None:
            seed = v if not getattr(self, "_date_unverified", False) else (lrhi or v)
            lr = self._safe_log_date()
            if lr and lo <= lr <= hi and lr > seed:
                seed = lr
            hi_mark = self._date_high = seed
        if v < hi_mark:
            v = self._try_rescan_value(lo, hi, lambda x: x >= hi_mark) or hi_mark
        if v > hi_mark and not getattr(self, "_date_unverified", False):
            self._date_high = v

        lr2 = self._log_date()
        if lr2 and lo <= lr2 <= hi and v > lr2 + 24 * 550:
            self._date_addr = None
            v = self._date_high = lr2
        prev2 = getattr(self, "_date_last", None)
        if prev2 and lo <= prev2 <= hi and v - prev2 > 24 * 30:
            lr3 = self._log_date()
            if not (lr3 and lo <= lr3 <= hi and abs(v - lr3) < 24 * 15):
                v = self._date_high = prev2
        return v

    def _check_static_clock_rescan(self, v, now, lo, hi):
        seen = getattr(self, "_date_static", None)
        if seen is None or v != seen[0]:
            self._date_static = (v, now)
            return v
        if now - seen[1] <= 3.0:
            return v
        try:
            import session
            paused = session.is_paused(self)
        except Exception:
            paused = True
        if not paused:
            if getattr(self, "_dead_date_addrs", None) is not None and self._date_addr:
                self._dead_date_addrs.add(self._date_addr)
            self._date_addr = None
            addr = self._scan_date(force=True)
            v2 = self.p.i32(addr) if addr else 0
            if lo <= v2 <= hi:
                v = v2
            lr3 = self._log_date()
            if lr3 and lo <= lr3 <= hi and v > lr3 + 24 * 60:
                v = self._date_high = lr3
            self._date_static = (v, now)
        return v

    def _fallback_log_date(self, lo, hi, default_v):
        lr = self._log_date()
        last = getattr(self, "_date_last", None)
        if last and lr and lo <= lr <= hi and last > lr + 24 * 90:
            last = None
        cands = [x for x in (last, lr, self._scan_logs_date()) if x and lo <= x <= hi]
        if lr and lo <= lr <= hi:
            cands = [x for x in cands if x >= lr - 48] or [lr]
        if cands:
            best = max(cands)
            self._date_last = best
            return best
        return default_v

    def _date_raw_inner(self) -> int:
        """CDate 回落扫描链路：校验、重扫、防倒退高水位与停滞剔除。"""
        lo, hi = parts_to_date(1935, 1, 1), parts_to_date(1965, 1, 1)
        self._reset_date_state_if_pid_changed()
        addr = self._scan_date()
        if addr and getattr(self, "_date_verified", False):
            fast_v, addr = self._try_verified_addr_fastpath(addr, lo, hi)
            if fast_v is not None:
                return fast_v

        v = self.p.i32(addr) if addr else 0
        if not (lo <= v <= hi):
            if addr:
                self._date_addr = None
            v = self._try_rescan_value(lo, hi, lambda _x: True) or 0
        if lo <= v <= hi and addr and getattr(self, "_date_last", None) is None:
            v = self._verify_first_read_ticks(addr, v)
        if not (lo <= v <= hi):
            return self._fallback_log_date(lo, hi, v)

        v = self._apply_date_monotonic_guards(v, lo, hi)
        v = self._check_static_clock_rescan(v, time.time(), lo, hi)
        hi2, lr5 = getattr(self, "_date_high", None), self._log_date()
        if hi2 and lr5 and lo <= lr5 <= hi and hi2 > lr5 + 24 * 90:
            hi2 = self._date_high = lr5
        if hi2 and lo <= hi2 <= hi and v < hi2:
            v = hi2
        if lr5 and lo <= lr5 <= hi and lr5 > v:
            v = lr5
            if not hi2 or lr5 > hi2:
                self._date_high = lr5
        self._date_last = v
        return v

    def _verify_first_read_ticks(self, addr, v):
        try:
            import session as _sess0
            running = not _sess0.is_paused(self)
        except Exception:
            running = True
        if not running:
            return v
        time.sleep(0.3)
        if self.p.i32(addr) == v:
            self._date_addr = None
            try:
                a0 = self._scan_date(force=True)
                if a0:
                    return self.p.i32(a0)
            except (OSError, struct.error, KeyError, AttributeError, TypeError, ValueError, RuntimeError):
                return v
        return v

    def _classify_date_source(self, out, h, logd, age, gs_clock, rejected, gated, verified, pick):
        """填充 date() 的 source / suspect / lower_bound / reloaded_save_detected 字段。"""
        if rejected is not None:
            out.update(source="log floor (midnight bookmark %d d ahead rejected)" % ((rejected - int(logd)) // 24), suspect=True, rejected_raw=rejected, lower_bound=logd)
        elif gated:
            out.update(source="log floor (rejected %d d ahead)" % ((int(gated) - int(logd)) // 24 if logd else 0), suspect=True, rejected_raw=int(gated), lower_bound=logd)
        elif logd and (not gs_clock) and int(h) < int(logd) - 3:
            bh = int(logd) - int(h)
            out.update(source="stale (BEHIND game.log by %s)" % ("%d d" % (bh // 24) if bh >= 24 else "%d h" % bh), suspect=True, lower_bound=logd)
        elif logd and (not gs_clock) and ((age is not None and age <= 7200 and int(h) - int(logd) > 72) or (pick and int(h) - int(logd) > 24 * 45)):
            out.update(source="suspect (AHEAD of game.log by %d d%s)" % ((int(h) - int(logd)) // 24, ", log %d s old" % int(age) if age is not None else ""), suspect=True, lower_bound=logd)
        elif gs_clock:
            if logd and int(h) < int(logd) - 3:
                bh = int(logd) - int(h)
                out["source"] = "clock (CGameState+0x468, exact; save behind older game.log by %s)" % ("%d d" % (bh // 24) if bh >= 24 else "%d h" % bh)
                out["reloaded_save_detected"] = True
            else:
                out["source"] = "clock (CGameState+0x468, exact)"
        elif verified:
            out["source"] = ("clock (game.log lags %d d)" % ((int(h) - int(logd)) // 24)) if (logd and int(h) - int(logd) > 72) else "clock"
        else:
            out["source"] = ("clock (scan, unverified: %s)" % pick) if pick else "fallback"

    def _build_date_report(self) -> dict:
        logd, age, h = self._safe_log_date(), self._log_age_s(), self.date_raw()
        dbg = getattr(self, "_date_debug", None) or {}
        gs_clock, rejected = bool(dbg.get("gs_clock")), None
        if (not gs_clock) and logd and date_bookmark_shape(h, logd):
            rejected, h = int(h), int(logd)
        y, m, d, hh = date_to_parts(h)
        out = {
            "year": y, "month": m, "day": d, "hour": hh, "raw": h,
            "text": "%04d.%02d.%02d.%02d" % (y, m, d, hh),
            "log_raw": logd, "log_age_s": None if age is None else round(age, 1), "suspect": False,
        }
        if logd is not None:
            dh = int(h) - int(logd)
            out["log_delta_hours"], out["log_delta_days"] = dh, _sdiv(dh, 24)
        pick = dbg.get("pick_reason")
        verified = bool(getattr(self, "_date_verified", False)) and not pick
        self._classify_date_source(out, h, logd, age, gs_clock, rejected, dbg.get("gated_midnight_bookmark"), verified, pick)
        out["pick"] = pick
        return out

    def pause_in_hours(self, hours: int):
        return self.console("pause_in_hours %d" % hours)

    @property
    def hours_until_pause(self) -> Optional[int]:
        return None if O.GS_PAUSE_HOURS is None else self.p.i32(self.gamestate + O.GS_PAUSE_HOURS)
