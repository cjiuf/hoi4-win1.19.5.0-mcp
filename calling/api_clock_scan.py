# -*- coding: utf-8 -*-
"""游戏日期编解码、候选筛选纯函数与 CDate 内存扫描 Mixin（拆解自 calling/api.py）。"""
from __future__ import annotations

import glob as _glob
import json as _json
import os
import re
import struct
import sys
import time

import offsets as O
import session_state as _SS

DATE_ADDR_CACHE = _SS.state_path(_SS.DATE_ADDR_NAME)
DATE_MIDNIGHT_AHEAD_DAYS = 30
DATE_AHEAD_REJECT_DAYS = 45
DATE_AHEAD_FRESH_DAYS = 3


def _read_chunk(proc, addr, buf, n):
    """优先使用 try_read_into 零拷贝读入缓冲；兼容仅提供 try_read 的测试替身。"""
    fn = getattr(proc, "try_read_into", None)
    if fn is not None:
        return fn(addr, buf, n)
    data = proc.try_read(addr, n)
    if not data:
        return 0
    got = len(data)
    buf[:got] = data
    return got


def _malloc_trim():
    """Windows 下为空操作（保留符号供历史调用方兼容）。"""
    return


def date_to_parts(hours: int):
    """Clausewitz hour counter -> (year, month, day, hour)."""
    year, rem = divmod(hours, O.DAYS_PER_YEAR * 24)
    doy, hour = divmod(rem, 24)
    month, day = 1, doy
    for length in O.MONTH_LENGTHS:
        if day < length:
            break
        day -= length
        month += 1
    return year, month, day + 1, hour


def parts_to_date(year, month, day, hour=0) -> int:
    doy = sum(O.MONTH_LENGTHS[: month - 1]) + (day - 1)
    return (year * O.DAYS_PER_YEAR + doy) * 24 + hour


def pick_live_date(values, log_date=None, known=None, paused=None):
    """纯函数：从通过签名校验的 CDate 候选值中选出最可靠的实时时钟值。"""
    vals = sorted({int(v) for v in values})
    if not vals:
        return None, "no-candidates"
    if known:
        known = int(known)
        if paused and known in vals:
            return known, "value==date_high (paused)"
    floor = int(log_date) if log_date else None
    if known and paused and (floor is None or known - 48 > floor):
        floor = known - 48
    if floor is None:
        return vals[-1], "largest(no-log)"
    if paused and floor in vals:
        return int(floor), "log stamp is the clock (paused, nothing ticked)"
    strict = [v for v in vals if v > floor]
    if strict and strict[0] - floor <= 24 * 400:
        return strict[0], "first>log"
    if floor in vals:
        return floor, "log stamp is the clock"
    if strict:
        below = [v for v in vals if v <= floor]
        return (below[-1], "largest(below floor) (far)") if below else (None, "no candidate within 400 days of the log")
    return vals[-1], "largest(all below floor)"


def date_bookmark_shape(v, logd) -> bool:
    """判断值是否为典型书签/排期事件常量（00:00 且超前日志 30 天以上）。"""
    try:
        v = int(v)
    except (TypeError, ValueError):
        return False
    return bool(logd and v % 24 == 0 and v > int(logd) + 24 * DATE_MIDNIGHT_AHEAD_DAYS)


def date_plausible(v, logd, log_age_s=None) -> bool:
    """date_raw 的硬门禁：拒绝明显落后日志、或远超日志/新鲜日志的伪日期。"""
    try:
        v = int(v)
    except (TypeError, ValueError):
        return False
    if not logd:
        return True
    ahead = v - int(logd)
    if ahead < -3 or ahead > 24 * DATE_AHEAD_REJECT_DAYS:
        return False
    if log_age_s is not None and log_age_s <= 7200 and ahead > 24 * DATE_AHEAD_FRESH_DAYS:
        return False
    return True


def _scan_i32_mem(proc, regs, lo, hi, chunk_mb=4, trim=False):
    """在可写内存区段中扫描 [lo, hi] 范围内的全部 int32 地址（优先走 fastmem）。"""
    try:
        import fastmem as _fm
        res = _fm.scan_i32_range(proc, regs, lo, hi, max_hits=500_000, chunk_mb=chunk_mb)
        if res is not None:
            return res
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('api_clock_scan._scan_i32_mem', _diag_e)
    import numpy as np
    cands, ch = [], chunk_mb << 20
    buf = bytearray(ch)
    mv = memoryview(buf)
    for m in regs:
        a = m["start"] + ((4 - m["start"] % 4) % 4)
        while a < m["end"]:
            n = min(ch, m["end"] - a)
            n -= n % 4
            if n <= 0:
                break
            got = _read_chunk(proc, a, buf, n)
            got -= got % 4
            if got >= 16:
                arr = np.frombuffer(mv[:got], dtype=np.int32)
                idx = np.nonzero((arr >= lo) & (arr <= hi))[0]
                if idx.size:
                    cands.extend((a + idx.astype(np.int64) * 4).tolist())
                del arr
            a += n
        if trim:
            _malloc_trim()
    return cands


class ClockScanMixin:
    """CDate 内存签名验证、日志时间戳提取与实时时钟地址扫描 Mixin。"""

    LOG_PATH = os.environ.get(
        "HOI4_GAME_LOG",
        os.path.expanduser("~/Documents/Paradox Interactive/Hearts of Iron IV/logs/game.log"),
    )
    ERROR_LOG_PATH = os.environ.get(
        "HOI4_ERROR_LOG",
        os.path.expanduser("~/Documents/Paradox Interactive/Hearts of Iron IV/logs/error.log"),
    )

    def _log_paths(self):
        env_g, env_e = os.environ.get("HOI4_GAME_LOG"), os.environ.get("HOI4_ERROR_LOG")
        if env_g and env_e:
            return env_g, env_e
        try:
            import config as _cfg
            d = os.path.join(_cfg.user_dir(), "logs")
        except Exception:
            d = os.path.expanduser("~/Documents/Paradox Interactive/Hearts of Iron IV/logs")
        return env_g or os.path.join(d, "game.log"), env_e or os.path.join(d, "error.log")

    def _log_date(self):
        best = None
        for path in self._log_paths():
            try:
                with open(path, "r", errors="replace") as f:
                    f.seek(0, os.SEEK_END)
                    f.seek(max(0, f.tell() - 200000))
                    txt = f.read()
            except OSError:
                continue
            ms = re.findall(r"\[(\d{4})\.(\d{2})\.(\d{2})\.(\d{2})\]", txt)
            if ms:
                v = parts_to_date(*(int(x) for x in ms[-1]))
                if best is None or v > best:
                    best = v
        return best

    def _log_age_s(self):
        ages = []
        for path in self._log_paths():
            try:
                ages.append(time.time() - os.path.getmtime(path))
            except OSError:
                continue
        return min(ages) if ages else None

    def _scan_logs_date(self):
        best = None
        root = os.path.expanduser("~/.local/share/Paradox Interactive/Hearts of Iron IV/logs")
        for pat in ("game.log", "error.log"):
            try:
                with open(os.path.join(root, pat), "r", errors="ignore") as fh:
                    fh.seek(0, os.SEEK_END)
                    fh.seek(max(0, fh.tell() - 200000))
                    txt = fh.read()
            except Exception:
                continue
            for m in re.finditer(r"\[(\d{4})\.(\d{2})\.(\d{2})\.(\d{2})\]", txt):
                v = parts_to_date(*map(int, m.groups()))
                if best is None or v > best:
                    best = v
        return best

    def _date_sig_ok(self, addr):
        """校验 addr 处是否满足真实 CDate 四元组 (-8 float h/24, -4 i32 h, 0 counter, +4 0)。"""
        try:
            f, h, v, z = struct.unpack("<fiii", self.p.read(addr - 8, 16))
        except Exception:
            return False
        tol = 2e-2 if sys.platform == "win32" else 1e-4
        return (
            0 <= h <= 23 and z == 0 and (v % 24) == h and abs(f - h / 24.0) < tol
            and parts_to_date(1930, 1, 1) <= v <= parts_to_date(1948, 1, 1)
        )

    def _date_from_log(self):
        best = None
        for pat in (
            os.path.expanduser("~/hoi4-*/logs/game.log"),
            "/mnt/c/Users/*/Documents/Paradox Interactive/Hearts of Iron IV/logs/game.log",
        ):
            for f in _glob.glob(pat):
                try:
                    mt = os.stat(f).st_mtime
                except Exception:
                    continue
                if best is None or mt > best[0]:
                    best = (mt, f)
        if not best:
            return None
        try:
            with open(best[1], "rb") as fh:
                fh.seek(max(0, os.path.getsize(best[1]) - 200000))
                txt = fh.read().decode("utf-8", "replace")
        except Exception:
            return None
        for y, m, d, h in reversed(re.findall(r"\[(\d{4})\.(\d{2})\.(\d{2})\.(\d{2})\]", txt)):
            try:
                return parts_to_date(int(y), int(m), int(d), int(h))
            except Exception:
                continue
        return None

    def _safe_log_date(self):
        try:
            return self._log_date()
        except Exception:
            return None

    def _find_date_exact(self, force=False):
        """全堆精确扫描 CDate 签名并结合跳表探测与 pick_live_date 锁定活时钟地址。"""
        cache = getattr(self, "_date_exact_cache", None)
        if not force and cache and cache[0] == self.p.pid and self._date_sig_ok(cache[2]):
            cv, cl = self.p.i32(cache[2]), self._safe_log_date()
            if not cl or (cl - 24 * 400) <= cv <= (cl + 24 * 400):
                return cache[2]
            self._date_exact_cache = None

        lo, hi = parts_to_date(1930, 1, 1), parts_to_date(1948, 1, 1)
        cands = _scan_i32_mem(self.p, self.p.regions(writable=True), lo, hi, chunk_mb=4, trim=True)
        dead = getattr(self, "_dead_date_addrs", None) or ()
        good = [a for a in cands if a not in dead and self._date_sig_ok(a)]
        self._date_debug = {
            "n_cands": len(cands), "n_good": len(good),
            "good": [(hex(a), self.p.i32(a)) for a in good[:12]],
            "log_date": self._log_date(), "date_from_log": self._date_from_log(),
            "depth": getattr(self, "_depth", None),
        }
        if not good:
            return None
        good, tick_empty = self._probe_ticking_candidates(good, sleep_s=2.5)
        return self._pick_exact_candidate(good, tick_empty)

    def _probe_ticking_candidates(self, good, sleep_s=2.5):
        if len(good) <= 1 or getattr(self, "_depth", 0) != 0:
            return good, None
        first = {a: self.p.i32(a) for a in good}
        time.sleep(sleep_s)
        ticked = [a for a in good if self.p.try_read(a, 4) and self.p.i32(a) != first[a]]
        return (ticked if ticked else good), (not ticked)

    def _pick_exact_candidate(self, good, tick_empty):
        logd = self._safe_log_date()
        self._date_debug["log_for_pick"] = hex(logd) if logd else None
        if tick_empty is not None:
            paused = bool(tick_empty)
        else:
            try:
                import session as _sess_p
                paused = bool(_sess_p.is_paused(self))
            except Exception:
                paused = None
        self._date_debug["paused"] = paused
        pick, why = pick_live_date([self.p.i32(a) for a in good], logd, getattr(self, "_date_high", None), paused)
        self._date_debug.update(pick_reason=why, pick_value=pick)
        if pick is None:
            return None
        prev = getattr(self, "_win_date", None)
        if prev is not None and self.p.try_read(prev, 4) and self.p.i32(prev) == pick:
            best = prev
        else:
            best = next((a for a in good if self.p.i32(a) == pick), None)
        if best is not None:
            self._date_exact_cache = (self.p.pid, time.time(), best)
        return best

    def _win_date_gs(self):
        out = []
        try:
            gs = self.gamestate
        except Exception:
            return out
        if not gs:
            return out
        lo, hi = parts_to_date(1930, 1, 1), parts_to_date(1970, 1, 1)
        for off in range(0, 0x2000, 4):
            a = gs + off
            try:
                if self._date_sig_ok(a) and lo <= self.p.i32(a) <= hi:
                    out.append(a)
            except Exception:
                break
        return out

    def _win_date_scan(self):
        lo, hi = parts_to_date(1930, 1, 1), parts_to_date(1970, 1, 1)
        regs = self.p.regions(writable=True, min_size=4096)
        return [ad for ad in _scan_i32_mem(self.p, regs, lo, hi, chunk_mb=4) if self._date_sig_ok(ad)]

    def _try_gs_or_disk_date_cache(self, force, lo, hi):
        try:
            gs_hits = self._win_date_gs()
        except Exception:
            gs_hits = []
        if len(gs_hits) == 1:
            try:
                gv = self.p.i32(gs_hits[0])
                if lo <= gv <= hi and date_plausible(gv, self._log_date()):
                    self._bind_win_date(gs_hits[0], gv, verified=True)
                    self._date_debug["gs_single"] = hex(gv)
                    return gs_hits[0]
            except Exception as _diag_e:
                import diag as _diag; _diag.warn('api_clock_scan._try_gs_or_disk_date_cache', _diag_e)
        if not force:
            ad = self._read_disk_date_cache(lo, hi, check_plausible=True)
            if ad:
                return ad
        return None

    def _read_disk_date_cache(self, lo, hi, check_plausible=False):
        api_mod = sys.modules.get("api") or sys.modules.get("calling.api")
        cache_path = getattr(api_mod, "DATE_ADDR_CACHE", DATE_ADDR_CACHE) if api_mod is not None else DATE_ADDR_CACHE
        try:
            with open(cache_path) as fh:
                c = _json.load(fh)
            if int(c.get("pid") or 0) == self.p.pid and c.get("addr"):
                ad = int(c["addr"], 16) if isinstance(c["addr"], str) else int(c["addr"])
                v = self.p.i32(ad)
                if lo <= v <= hi and (not check_plausible or date_plausible(v, self._log_date())):
                    self._bind_win_date(ad, v, verified=check_plausible)
                    if check_plausible:
                        self._date_debug["disk_cache"] = hex(v)
                    return ad
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('api_clock_scan._read_disk_date_cache', _diag_e)
        return None

    def _bind_win_date(self, addr, val, verified=False):
        self._win_date = addr
        self._win_date_pid = self.p.pid
        self._win_date_last = val
        if verified:
            self._date_verified = True

    def _check_existing_win_date(self, lo, hi):
        cur = getattr(self, "_win_date", None)
        if not cur or getattr(self, "_win_date_pid", None) != self.p.pid:
            return None
        try:
            v, last = self.p.i32(cur), getattr(self, "_win_date_last", None)
            if last is not None and lo <= v <= hi and 0 <= v - last <= 24 * 400:
                lrv = self._safe_log_date()
                if lrv and (v > lrv + 24 * 550 or lrv - v > 24 * 550):
                    self._win_date = self._win_date_pid = None
                    return None
                self._win_date_last = v
                return cur
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('api_clock_scan._check_existing_win_date', _diag_e)
        return None

    def _rank_fallback_date_hits(self, hits, last, lo, hi):
        if len(hits) > 1:
            first = {a: self.p.i32(a) for a in hits}
            time.sleep(1.2)
            ticked = [a for a in hits if self.p.try_read(a, 4) and self.p.i32(a) != first[a]]
            if ticked:
                hits, last = ticked, None
        plausible = [a for a in hits if lo <= self.p.i32(a) <= hi]
        hits = plausible or hits
        if last:
            hits.sort(key=lambda a: abs(self.p.i32(a) - last))
        elif len(hits) > 1:
            lrv = self._safe_log_date()
            if lrv:
                above = [a for a in hits if self.p.i32(a) >= lrv - 24]
                if above:
                    hits = above
                    hits.sort(key=lambda a: self.p.i32(a))
                else:
                    hits.sort(key=lambda a: -self.p.i32(a))
            else:
                midday = [a for a in hits if self.p.i32(a) % 24]
                if midday:
                    hits = midday
                hits.sort(key=lambda a: -self.p.i32(a))
        return hits[0]

    def _win_date_addr(self, force=False):
        """依次通过 GameState 单候选、磁盘缓存、精确扫描与兜底扫描定位 Windows CDate 地址。"""
        if getattr(self, "_date_debug", None) is None:
            self._date_debug = {}
        self._date_debug.pop("pick_reason", None)
        self._date_debug.pop("pick_value", None)
        if force:
            self._date_exact_cache = self._win_date = self._win_date_pid = None

        lo, hi = parts_to_date(1935, 1, 1), parts_to_date(1965, 1, 1)
        fast = self._try_gs_or_disk_date_cache(force, lo, hi)
        if fast:
            return fast
        try:
            exact = self._find_date_exact(force=force)
            if exact and lo <= self.p.i32(exact) <= hi:
                self._bind_win_date(exact, self.p.i32(exact), verified=True)
                return exact
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('api_clock_scan._win_date_addr', _diag_e)
        existing = self._check_existing_win_date(lo, hi)
        if existing:
            return existing
        if getattr(self, "_win_date", None) is None:
            gs_hits = self._win_date_gs()
            if len(gs_hits) == 1:
                self._bind_win_date(gs_hits[0], self.p.i32(gs_hits[0]))
                return gs_hits[0]
            ad = self._read_disk_date_cache(lo, hi, check_plausible=False)
            if ad:
                return ad
        if (getattr(self, "_date_debug", None) or {}).get("n_good") is not None:
            return None
        hits = self._win_date_gs() or self._win_date_scan()
        if not hits:
            self._win_date = None
            return None
        picked = self._rank_fallback_date_hits(hits, getattr(self, "_win_date_last", None), lo, hi)
        self._bind_win_date(picked, self.p.i32(picked))
        return picked

    def find_date_address(self, force=False) -> int:
        a = self._win_date_addr(force=force)
        if a:
            self._date_addr = a
        return a
