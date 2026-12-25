# -*- coding: utf-8 -*-
"""calling/api_clock.py 与 calling/api_clock_scan.py 时钟编解码、扫描与护栏离线单元测试。"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
import json
import os
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
for _p in (ROOT, CALLING):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import api_clock as ac  # noqa: E402
import api_clock_scan as acs  # noqa: E402
import offsets as O  # noqa: E402
from tests.fakes import FakeProcess  # noqa: E402


class _ScanFakeProcess(FakeProcess):
    """在共享 FakeProcess 基础上补充 regions() 与可选 try_read_into() 能力。"""

    def __init__(self, base: int = 0x140000000, pid: int = 42424, default_zero: bool = False,
                 support_read_into: bool = True):
        super().__init__(base=base, pid=pid, default_zero=default_zero)
        self._support_read_into = support_read_into
        self._extra_regions: list[dict] = []

    def add_region(self, start: int, size: int) -> None:
        self._extra_regions.append({"start": int(start), "end": int(start) + int(size)})

    def regions(self, writable: bool = True, min_size: int = 0):
        out = []
        for seg_base, buf in self._mem.items():
            if len(buf) >= min_size:
                out.append({"start": seg_base, "end": seg_base + len(buf)})
        for reg in self._extra_regions:
            if reg["end"] - reg["start"] >= min_size:
                out.append(dict(reg))
        return out

    def try_read_into(self, addr: int, buf: bytearray, n: int) -> int:
        if not self._support_read_into:
            raise AttributeError("try_read_into disabled")
        data = self.try_read(addr, n)
        if not data:
            return 0
        got = len(data)
        buf[:got] = data
        return got


class _ClockGame(ac.ClockMixin):
    """基于 FakeProcess 组装的离线 ClockMixin 宿主（行为对齐 calling/api.py::HOI4）。"""

    def __init__(self, proc: _ScanFakeProcess | None = None):
        self.p = proc or _ScanFakeProcess(default_zero=True)
        self._dead_date_addrs: set[int] = set()
        self._date_debug: dict = {}
        self.console_cmds: list[str] = []

    def va(self, rva: int) -> int:
        return self.p.base + int(rva)

    @property
    def gamestate(self) -> int:
        return self.p.u64(self.p.base + O.G_GAMESTATE)

    def date(self) -> dict:
        return self._build_date_report()

    def console(self, cmd: str):
        self.console_cmds.append(cmd)
        return {"ok": True, "cmd": cmd}


def _put_cdate(proc: FakeProcess, addr: int, hours: int, *,
               h_override: int | None = None,
               f_override: float | None = None,
               z_override: int = 0) -> None:
    """在 addr 处写入合法（或刻意破坏的）16 字节 CDate 四元组。"""
    h = (hours % 24) if h_override is None else h_override
    f = (h / 24.0) if f_override is None else f_override
    blob = struct.pack("<fiii", float(f), int(h), int(hours), int(z_override))
    proc.write(addr - 8, blob)


def _setup_gs_clock(proc: FakeProcess, gs: int, hours: int, *,
                    year_override: int | None = None,
                    doy_override: int | None = None,
                    month0_override: int | None = None) -> None:
    """在 FakeProcess 中布置 G_GAMESTATE 指针与 CCurrentGameState+0x468 三重校验字段。"""
    proc.put_u64(proc.base + O.G_GAMESTATE, gs)
    y, m, d, _hh = acs.date_to_parts(hours)
    doy = sum(O.MONTH_LENGTHS[: m - 1]) + (d - 1)
    proc.put_i32(gs + O.GS_CLOCK, int(hours) + int(O.GS_CLOCK_OFF))
    proc.put_i32(gs + 0x478, y if year_override is None else year_override)
    proc.put_i32(gs + 0x484, doy if doy_override is None else doy_override)
    proc.put_i32(gs + 0x488, (m - 1) if month0_override is None else month0_override)


@contextmanager
def _isolated_disk_cache(cache_path: str):
    """隔离 api_clock_scan 与可能已加载的 api 模块上的 DATE_ADDR_CACHE 路径。"""
    with ExitStack() as stack:
        stack.enter_context(patch.object(acs, "DATE_ADDR_CACHE", cache_path))
        for mod_name in ("api", "calling.api"):
            mod = sys.modules.get(mod_name)
            if mod is not None and hasattr(mod, "DATE_ADDR_CACHE"):
                stack.enter_context(patch.object(mod, "DATE_ADDR_CACHE", cache_path))
        yield cache_path


class TestDateCodec(unittest.TestCase):
    """验证 Clausewitz 365 天无闰年日历编解码精确往返与块读取辅助。"""

    def test_start_date_and_hour_boundaries_roundtrip(self) -> None:
        # 开局标准时刻 1936.01.01.12
        start = acs.parts_to_date(1936, 1, 1, 12)
        self.assertEqual(start, (1936 * 365) * 24 + 12)
        self.assertEqual(acs.date_to_parts(start), (1936, 1, 1, 12))

        # 午夜 00 与 23 时边界连续性
        midnight = acs.parts_to_date(1936, 1, 1, 0)
        end_of_day = acs.parts_to_date(1936, 1, 1, 23)
        next_day = acs.parts_to_date(1936, 1, 2, 0)
        self.assertEqual(acs.date_to_parts(midnight), (1936, 1, 1, 0))
        self.assertEqual(acs.date_to_parts(end_of_day), (1936, 1, 1, 23))
        self.assertEqual(end_of_day + 1, next_day)
        self.assertEqual(acs.date_to_parts(next_day), (1936, 1, 2, 0))

    def test_no_leap_year_365_day_calendar_and_month_transitions(self) -> None:
        # 1936 与 1940 在公历为闰年，但在 HOI4 均只有 365 天（2 月固定 28 天）
        for year in (1936, 1937, 1940, 1944):
            feb28_23 = acs.parts_to_date(year, 2, 28, 23)
            mar01_00 = acs.parts_to_date(year, 3, 1, 0)
            self.assertEqual(feb28_23 + 1, mar01_00)
            self.assertEqual(acs.date_to_parts(feb28_23 + 1), (year, 3, 1, 0))

            # 全年恰好 365 * 24 小时
            jan01 = acs.parts_to_date(year, 1, 1, 0)
            next_jan01 = acs.parts_to_date(year + 1, 1, 1, 0)
            self.assertEqual(next_jan01 - jan01, 365 * 24)
            dec31_23 = acs.parts_to_date(year, 12, 31, 23)
            self.assertEqual(dec31_23 + 1, next_jan01)
            self.assertEqual(acs.date_to_parts(dec31_23), (year, 12, 31, 23))

        # 大月/小月/2 月全部跨月边界往返校验
        for m_idx, length in enumerate(O.MONTH_LENGTHS, start=1):
            end_m = acs.parts_to_date(1939, m_idx, length, 23)
            self.assertEqual(acs.date_to_parts(end_m), (1939, m_idx, length, 23))
            ny, nm = (1940, 1) if m_idx == 12 else (1939, m_idx + 1)
            self.assertEqual(acs.date_to_parts(end_m + 1), (ny, nm, 1, 0))

        # 全年 365 天关键时刻完整往返
        y = 1938
        base = acs.parts_to_date(y, 1, 1, 0)
        for doy in range(365):
            for hh in (0, 12, 23):
                raw = base + doy * 24 + hh
                parts = acs.date_to_parts(raw)
                self.assertEqual(acs.parts_to_date(*parts), raw)

    def test_read_chunk_supports_try_read_into_and_try_read_fallback(self) -> None:
        # 1) 仅提供 try_read 的标准 FakeProcess
        proc_std = FakeProcess()
        addr = proc_std.alloc(32)
        proc_std.write(addr, b"HOI4CLOCKTEST123")
        buf = bytearray(32)
        got = acs._read_chunk(proc_std, addr, buf, 16)
        self.assertEqual(got, 16)
        self.assertEqual(bytes(buf[:16]), b"HOI4CLOCKTEST123")
        # 读取未映射地址返回 0
        self.assertEqual(acs._read_chunk(proc_std, 0x99999990, buf, 16), 0)

        # 2) 提供 try_read_into 的零拷贝路径
        proc_fast = _ScanFakeProcess(support_read_into=True)
        addr2 = proc_fast.alloc(32)
        proc_fast.write(addr2, b"ZEROCOPY_PAYLOAD")
        buf2 = bytearray(32)
        got2 = acs._read_chunk(proc_fast, addr2, buf2, 16)
        self.assertEqual(got2, 16)
        self.assertEqual(bytes(buf2[:16]), b"ZEROCOPY_PAYLOAD")


class TestClockPurePredicates(unittest.TestCase):
    """验证 date_bookmark_shape、date_plausible 与 pick_live_date 全部分支。"""

    def test_date_bookmark_shape(self) -> None:
        logd = acs.parts_to_date(1936, 1, 1, 12)
        # 00:00 且超前超过 30 天 -> 命中书签形状
        ahead_31d_mid = acs.parts_to_date(1936, 2, 2, 0)
        self.assertTrue(acs.date_bookmark_shape(ahead_31d_mid, logd))
        # 恰好 30 天（30*24 小时，但 00:00 实际少 12 小时）或 30*24 边界不触发
        log_mid = acs.parts_to_date(1936, 1, 1, 0)
        self.assertFalse(acs.date_bookmark_shape(log_mid + 24 * 30, log_mid))
        self.assertTrue(acs.date_bookmark_shape(log_mid + 24 * 31, log_mid))
        # 非午夜时刻不视为书签
        self.assertFalse(acs.date_bookmark_shape(log_mid + 24 * 60 + 12, log_mid))
        # 无日志或非法值返回 False
        self.assertFalse(acs.date_bookmark_shape(ahead_31d_mid, None))
        self.assertFalse(acs.date_bookmark_shape(ahead_31d_mid, 0))
        self.assertFalse(acs.date_bookmark_shape("not-an-int", logd))
        self.assertFalse(acs.date_bookmark_shape(None, logd))

    def test_date_plausible_boundaries(self) -> None:
        logd = acs.parts_to_date(1938, 6, 1, 12)
        # 无日志时合法整数一律放行，非法类型一律拒绝
        self.assertTrue(acs.date_plausible(logd, None))
        self.assertFalse(acs.date_plausible("bad", None))
        self.assertFalse(acs.date_plausible(None, logd))

        # 落后日志边界：-3h 允许，-4h 拒绝
        self.assertTrue(acs.date_plausible(logd - 3, logd))
        self.assertFalse(acs.date_plausible(logd - 4, logd))

        # 正常前进与 45 天硬上限边界
        self.assertTrue(acs.date_plausible(logd + 12, logd))
        self.assertTrue(acs.date_plausible(logd + 24 * 45, logd))
        self.assertFalse(acs.date_plausible(logd + 24 * 45 + 1, logd))

        # 新鲜日志（<= 7200s）限制超前不超过 3 天（72h）
        self.assertTrue(acs.date_plausible(logd + 72, logd, log_age_s=60.0))
        self.assertFalse(acs.date_plausible(logd + 73, logd, log_age_s=7200.0))
        # 日志陈旧（> 7200s）放宽至 45 天内
        self.assertTrue(acs.date_plausible(logd + 24 * 10, logd, log_age_s=7201.0))

    def test_pick_live_date_all_branches(self) -> None:
        base = acs.parts_to_date(1937, 5, 1, 12)

        # 1) 空候选
        self.assertEqual(acs.pick_live_date([]), (None, "no-candidates"))

        # 2) 暂停且 known 命中
        self.assertEqual(
            acs.pick_live_date([base - 24, base, base + 48], log_date=base - 100, known=base, paused=True),
            (base, "value==date_high (paused)"),
        )

        # 3) 无日志无 known -> 取最大值
        self.assertEqual(
            acs.pick_live_date([base - 10, base + 5, base]),
            (base + 5, "largest(no-log)"),
        )

        # 4) 暂停且日志戳正好在候选中
        self.assertEqual(
            acs.pick_live_date([base - 12, base, base + 24 * 50], log_date=base, paused=True),
            (base, "log stamp is the clock (paused, nothing ticked)"),
        )

        # 5) 暂停且 known - 48 抬高 floor
        known = base + 24 * 10
        self.assertEqual(
            acs.pick_live_date([base + 10, known - 20, known + 10], log_date=base, known=known, paused=True),
            (known - 20, "first>log"),
        )

        # 6) 正常运行多候选：优先选出首个严格大于 log_date 且 <= 400 天的候选
        self.assertEqual(
            acs.pick_live_date([base + 24 * 100, base - 24, base + 5, base + 5, base + 24], log_date=base, paused=False),
            (base + 5, "first>log"),
        )

        # 7) 候选仅含 floor 与超前 > 400 天的远期书签 -> 回退到 floor
        self.assertEqual(
            acs.pick_live_date([base, base + 24 * 500], log_date=base, paused=False),
            (base, "log stamp is the clock"),
        )

        # 8) 候选仅含低于 floor 与超前 > 400 天 -> 选低于 floor 的最大值
        self.assertEqual(
            acs.pick_live_date([base - 48, base - 12, base + 24 * 500], log_date=base, paused=False),
            (base - 12, "largest(below floor) (far)"),
        )

        # 9) 所有候选都超前 > 400 天 -> 拒绝
        self.assertEqual(
            acs.pick_live_date([base + 24 * 401, base + 24 * 900], log_date=base, paused=False),
            (None, "no candidate within 400 days of the log"),
        )

        # 10) 所有候选均低于 floor -> 取最大值
        self.assertEqual(
            acs.pick_live_date([base - 100, base - 5], log_date=base, paused=False),
            (base - 5, "largest(all below floor)"),
        )


class TestLogDateExtraction(unittest.TestCase):
    """使用临时目录测试 _log_date、_log_age_s、_date_from_log 与 _scan_logs_date。"""

    def test_log_date_and_age_across_formats_and_corrupted_bytes(self) -> None:
        g = _ClockGame()
        with tempfile.TemporaryDirectory() as td:
            glog = os.path.join(td, "game.log")
            elog = os.path.join(td, "error.log")
            # 1) 两文件均缺失 -> None
            with patch.dict(os.environ, {"HOI4_GAME_LOG": glog, "HOI4_ERROR_LOG": elog}):
                self.assertIsNone(g._log_date())
                self.assertIsNone(g._log_age_s())

            # 2) game.log 含损坏字节与多条日志，error.log 更新更晚 -> 取两者最大值，age 取较新文件
            with open(glog, "wb") as fh:
                fh.write(b"[1936.01.01.12] init\n\xff\xfe\xfd corrupted\n[1937.04.15.08] event\n")
            with open(elog, "w", encoding="utf-8") as fh:
                fh.write("[1937.05.02.19] warning line\n")
            now_ts = acs.time.time()
            os.utime(glog, (now_ts - 20.0, now_ts - 20.0))
            os.utime(elog, (now_ts - 3.0, now_ts - 3.0))
            with patch.dict(os.environ, {"HOI4_GAME_LOG": glog, "HOI4_ERROR_LOG": elog}):
                self.assertEqual(g._log_date(), acs.parts_to_date(1937, 5, 2, 19))
                age = g._log_age_s()
                self.assertIsNotNone(age)
                self.assertGreaterEqual(age, 2.0)
                self.assertLess(age, 15.0)

            # 3) 超大日志（> 200KB）只读取尾部 200KB 仍能正确命中末尾时间戳
            with open(glog, "w", encoding="utf-8") as fh:
                fh.write("[1936.01.01.01] old\n" + ("X" * 250_000) + "\n[1939.09.01.04] war\n")
            with open(elog, "w", encoding="utf-8") as fh:
                fh.write("no timestamp here\n")
            with patch.dict(os.environ, {"HOI4_GAME_LOG": glog, "HOI4_ERROR_LOG": elog}):
                self.assertEqual(g._log_date(), acs.parts_to_date(1939, 9, 1, 4))

    def test_date_from_log_picks_latest_mtime_and_handles_missing_or_corrupt(self) -> None:
        g = _ClockGame()
        with tempfile.TemporaryDirectory() as td:
            old_log = os.path.join(td, "old_game.log")
            new_log = os.path.join(td, "new_game.log")
            bad_log = os.path.join(td, "bad_game.log")

            with open(old_log, "w", encoding="utf-8") as fh:
                fh.write("[1938.10.10.10] older file\n")
            with open(new_log, "wb") as fh:
                fh.write(b"[1936.02.01.05] first\n\x80\x81junk\n[1939.03.15.22] latest\n")
            with open(bad_log, "wb") as fh:
                fh.write(b"\x00\xff\xfe no dates at all")

            os.utime(old_log, (1_700_000_000, 1_700_000_000))
            os.utime(new_log, (1_700_005_000, 1_700_005_000))

            # 多候选日志按 mtime 选最新文件并取最后一个时间戳
            with patch.object(acs._glob, "glob", side_effect=[[old_log, new_log], []]):
                self.assertEqual(g._date_from_log(), acs.parts_to_date(1939, 3, 15, 22))

            # 无匹配日志文件 -> None
            with patch.object(acs._glob, "glob", return_value=[]):
                self.assertIsNone(g._date_from_log())

            # 损坏/无时间戳日志 -> None
            with patch.object(acs._glob, "glob", side_effect=[[bad_log], []]):
                self.assertIsNone(g._date_from_log())

            # 不存在路径（os.stat 失败） -> None
            with patch.object(acs._glob, "glob", side_effect=[[os.path.join(td, "ghost.log")], []]):
                self.assertIsNone(g._date_from_log())

    def test_scan_logs_date_reads_isolated_dir(self) -> None:
        g = _ClockGame()
        with tempfile.TemporaryDirectory() as td:
            with open(os.path.join(td, "game.log"), "w", encoding="utf-8") as fh:
                fh.write("[1938.01.02.03] a\n[1938.06.07.08] b\n")
            with open(os.path.join(td, "error.log"), "w", encoding="utf-8") as fh:
                fh.write("[1938.06.07.15] c\n")
            with patch.object(os.path, "expanduser", return_value=td):
                self.assertEqual(g._scan_logs_date(), acs.parts_to_date(1938, 6, 7, 15))

            missing_dir = os.path.join(td, "missing")
            with patch.object(os.path, "expanduser", return_value=missing_dir):
                self.assertIsNone(g._scan_logs_date())


class TestClockScanMixin(unittest.TestCase):
    """覆盖 CDate 签名校验、内存扫描、磁盘缓存、跳表探测与地址定位链路。"""

    def test_date_sig_ok_valid_and_invalid_cases(self) -> None:
        proc = _ScanFakeProcess(default_zero=False)
        g = _ClockGame(proc)
        seg = proc.alloc(0x100)
        addr = seg + 0x20
        ts = acs.parts_to_date(1937, 8, 15, 14)

        _put_cdate(proc, addr, ts)
        self.assertTrue(g._date_sig_ok(addr))

        # z != 0 -> False
        _put_cdate(proc, addr, ts, z_override=1)
        self.assertFalse(g._date_sig_ok(addr))

        # h 越界 (>23 或 <0) -> False
        _put_cdate(proc, addr, ts, h_override=24)
        self.assertFalse(g._date_sig_ok(addr))
        _put_cdate(proc, addr, ts, h_override=-1)
        self.assertFalse(g._date_sig_ok(addr))

        # v % 24 != h -> False
        _put_cdate(proc, addr, ts, h_override=10)
        self.assertFalse(g._date_sig_ok(addr))

        # float 与 h/24 偏差过大 -> False
        _put_cdate(proc, addr, ts, f_override=0.95)
        self.assertFalse(g._date_sig_ok(addr))

        # 年份超出 [1930, 1948] -> False
        _put_cdate(proc, addr, acs.parts_to_date(1925, 1, 1, 12))
        self.assertFalse(g._date_sig_ok(addr))
        _put_cdate(proc, addr, acs.parts_to_date(1955, 1, 1, 12))
        self.assertFalse(g._date_sig_ok(addr))

        # 未映射地址读异常 -> False
        self.assertFalse(g._date_sig_ok(0x99990000))

    def test_scan_i32_mem_numpy_and_fastmem_paths(self) -> None:
        proc = _ScanFakeProcess(default_zero=False)
        seg = proc.alloc(0x100)
        lo, hi = acs.parts_to_date(1936, 1, 1, 0), acs.parts_to_date(1940, 1, 1, 0)
        hit1 = acs.parts_to_date(1936, 6, 1, 12)
        hit2 = acs.parts_to_date(1939, 9, 1, 0)
        proc.put_i32(seg + 0x10, hit1)
        proc.put_i32(seg + 0x34, hit2)
        proc.put_i32(seg + 0x50, lo - 100)
        proc.put_i32(seg + 0x60, hi + 100)

        regs = proc.regions(writable=True)
        # 1) 强制走 numpy 扫描路径（先预加载 numpy 防止 patch.dict 退出时卸载 C 扩展引发二次导入异常）
        import numpy as _np_pre
        _ = _np_pre
        with patch.dict(sys.modules, {"fastmem": None}):
            found = acs._scan_i32_mem(proc, regs, lo, hi, chunk_mb=1, trim=True)
        self.assertEqual(sorted(found), [seg + 0x10, seg + 0x34])

        # 2) fastmem 可用时优先委托 fastmem.scan_i32_range
        fake_fm = SimpleNamespace(scan_i32_range=lambda *a, **kw: [seg + 0x10])
        with patch.dict(sys.modules, {"fastmem": fake_fm}):
            self.assertEqual(acs._scan_i32_mem(proc, regs, lo, hi), [seg + 0x10])

    def test_win_date_gs_and_disk_cache_resolution(self) -> None:
        proc = _ScanFakeProcess(default_zero=True, pid=5555)
        g = _ClockGame(proc)
        gs = proc.alloc(0x2000)
        proc.put_u64(proc.base + O.G_GAMESTATE, gs)
        ts = acs.parts_to_date(1937, 3, 10, 15)
        gs_cdate = gs + 0x468
        _put_cdate(proc, gs_cdate, ts)

        with tempfile.TemporaryDirectory() as td:
            glog = os.path.join(td, "game.log")
            elog = os.path.join(td, "error.log")
            cache_file = os.path.join(td, "date_addr.json")
            with open(glog, "w", encoding="utf-8") as fh:
                fh.write("[1937.03.10.12] log\n")

            with patch.dict(os.environ, {"HOI4_GAME_LOG": glog, "HOI4_ERROR_LOG": elog}), \
                 _isolated_disk_cache(cache_file):
                # GameState 单候选直接命中并认证
                self.assertEqual(g._win_date_gs(), [gs_cdate])
                addr = g.find_date_address()
                self.assertEqual(addr, gs_cdate)
                self.assertTrue(g._date_verified)
                self.assertEqual(g._date_addr, gs_cdate)
                self.assertEqual(g._date_debug.get("gs_single"), hex(ts))

                # 清空 GameState 指针后测试磁盘缓存（十六进制与整数地址 + PID 校验）
                proc.put_u64(proc.base + O.G_GAMESTATE, 0)
                cached_addr = proc.alloc(0x40) + 0x10
                _put_cdate(proc, cached_addr, ts)

                # PID 不匹配 -> 拒绝
                with open(cache_file, "w", encoding="utf-8") as fh:
                    json.dump({"pid": 9999, "addr": hex(cached_addr)}, fh)
                lo, hi = acs.parts_to_date(1935, 1, 1), acs.parts_to_date(1965, 1, 1)
                self.assertIsNone(g._read_disk_date_cache(lo, hi, check_plausible=True))

                # PID 匹配且日期合理 -> 命中并写入 debug
                with open(cache_file, "w", encoding="utf-8") as fh:
                    json.dump({"pid": 5555, "addr": hex(cached_addr)}, fh)
                hit = g._try_gs_or_disk_date_cache(False, lo, hi)
                self.assertEqual(hit, cached_addr)
                self.assertEqual(g._date_debug.get("disk_cache"), hex(ts))

                # 磁盘缓存日期超前日志 60 天 -> check_plausible=True 拒绝，False 允许
                _put_cdate(proc, cached_addr, ts + 24 * 60)
                self.assertIsNone(g._read_disk_date_cache(lo, hi, check_plausible=True))
                self.assertEqual(g._read_disk_date_cache(lo, hi, check_plausible=False), cached_addr)

    def test_find_date_exact_filters_dead_addrs_and_detects_ticking_clock(self) -> None:
        proc = _ScanFakeProcess(default_zero=True, pid=6666)
        g = _ClockGame(proc)
        g._depth = 0
        seg = proc.alloc(0x2000)
        dead_addr = seg + 0x100
        static_addr = seg + 0x200
        live_addr = seg + 0x300
        ts = acs.parts_to_date(1938, 4, 1, 12)
        _put_cdate(proc, dead_addr, ts + 10)
        _put_cdate(proc, static_addr, ts + 2)
        _put_cdate(proc, live_addr, ts + 5)
        g._dead_date_addrs.add(dead_addr)

        # 在 sleep 回调中仅推进 live_addr 模拟活时钟走时
        def _advance_clock(_sec):
            _put_cdate(proc, live_addr, ts + 6)

        with tempfile.TemporaryDirectory() as td:
            glog = os.path.join(td, "game.log")
            elog = os.path.join(td, "error.log")
            with open(glog, "w", encoding="utf-8") as fh:
                fh.write("[1938.04.01.10] tick\n")
            import numpy as _np_pre2
            _ = _np_pre2
            with patch.dict(os.environ, {"HOI4_GAME_LOG": glog, "HOI4_ERROR_LOG": elog}), \
                 patch.dict(sys.modules, {"fastmem": None}), \
                 patch.object(acs.time, "sleep", side_effect=_advance_clock):
                picked = g._find_date_exact(force=True)
                self.assertEqual(picked, live_addr)
                self.assertEqual(g._date_exact_cache[2], live_addr)
                self.assertFalse(g._date_debug["paused"])

                # 再次非强制调用直接命中 _date_exact_cache（不重扫）
                with patch.object(acs, "_scan_i32_mem", side_effect=AssertionError("不应触发全堆扫描")):
                    self.assertEqual(g._find_date_exact(force=False), live_addr)

                # 若缓存值超前日志 > 400 天，缓存自动失效并触发重扫
                _put_cdate(proc, live_addr, ts + 24 * 450)
                with patch.object(acs, "_scan_i32_mem", return_value=[]):
                    self.assertIsNone(g._find_date_exact(force=False))
                    self.assertIsNone(g._date_exact_cache)

    def test_check_existing_win_date_and_rank_fallback_hits(self) -> None:
        proc = _ScanFakeProcess(default_zero=True, pid=7777)
        g = _ClockGame(proc)
        seg = proc.alloc(0x200)
        a1, a2, a3 = seg + 0x20, seg + 0x40, seg + 0x60
        lo, hi = acs.parts_to_date(1935, 1, 1), acs.parts_to_date(1965, 1, 1)
        base = acs.parts_to_date(1937, 6, 1, 12)
        proc.put_i32(a1, base)
        g._bind_win_date(a1, base)

        with tempfile.TemporaryDirectory() as td:
            glog = os.path.join(td, "game.log")
            elog = os.path.join(td, "error.log")
            with open(glog, "w", encoding="utf-8") as fh:
                fh.write("[1937.06.01.10] log\n")
            with patch.dict(os.environ, {"HOI4_GAME_LOG": glog, "HOI4_ERROR_LOG": elog}):
                # 正常前进 -> 复用 _win_date 并刷新 _win_date_last
                proc.put_i32(a1, base + 12)
                self.assertEqual(g._check_existing_win_date(lo, hi), a1)
                self.assertEqual(g._win_date_last, base + 12)

                # 先推进至 +300d 再暴跳至 +600d（单步 300d <= 400d 但超前日志 > 550 天 -> 作废缓存）
                g._win_date_last = base + 24 * 300
                proc.put_i32(a1, base + 24 * 600)
                self.assertIsNone(g._check_existing_win_date(lo, hi))
                self.assertIsNone(g._win_date)

                # _rank_fallback_date_hits：有日志无 last 时选 >= log - 24 的最小者
                proc.put_i32(a1, base - 48)
                proc.put_i32(a2, base + 5)
                proc.put_i32(a3, base + 50)
                with patch.object(acs.time, "sleep"):
                    self.assertEqual(g._rank_fallback_date_hits([a1, a2, a3], None, lo, hi), a2)

                # 有 last 时按距离 last 最近排序
                with patch.object(acs.time, "sleep"):
                    self.assertEqual(g._rank_fallback_date_hits([a1, a2, a3], base + 48, lo, hi), a3)

            # 无日志无 last 时优先选择非午夜值（避开 00:00 书签）
            with patch.dict(os.environ, {"HOI4_GAME_LOG": os.path.join(td, "none.log"),
                                          "HOI4_ERROR_LOG": os.path.join(td, "none2.log")}):
                proc.put_i32(a1, acs.parts_to_date(1939, 1, 1, 0))
                proc.put_i32(a2, acs.parts_to_date(1937, 6, 1, 14))
                with patch.object(acs.time, "sleep"):
                    self.assertEqual(g._rank_fallback_date_hits([a1, a2], None, lo, hi), a2)


class TestClockMixin(unittest.TestCase):
    """覆盖 ClockMixin 的精确时钟、读档倒跳检测、拉黑重扫、单调护栏与日志回落。"""

    def test_gs_clock_exact_path_and_triple_validation_reject(self) -> None:
        proc = _ScanFakeProcess(default_zero=True)
        g = _ClockGame(proc)
        gs = proc.alloc(0x1000)
        ts = acs.parts_to_date(1936, 1, 1, 12)
        _setup_gs_clock(proc, gs, ts)

        with tempfile.TemporaryDirectory() as td:
            glog = os.path.join(td, "game.log")
            elog = os.path.join(td, "error.log")
            with open(glog, "w", encoding="utf-8") as fh:
                fh.write("[1936.01.01.12] game start\n")
            with patch.dict(os.environ, {"HOI4_GAME_LOG": glog, "HOI4_ERROR_LOG": elog}):
                raw = g.date_raw()
                self.assertEqual(raw, ts)
                self.assertTrue(g._gs_clock_ok)
                self.assertTrue(g._date_verified)
                self.assertIsNone(g._gs_clock_reject)

                rep = g.date()
                self.assertEqual(rep["year"], 1936)
                self.assertEqual(rep["month"], 1)
                self.assertEqual(rep["day"], 1)
                self.assertEqual(rep["hour"], 12)
                self.assertEqual(rep["text"], "1936.01.01.12")
                self.assertFalse(rep["suspect"])
                self.assertEqual(rep["source"], "clock (CGameState+0x468, exact)")
                self.assertEqual(rep["log_delta_hours"], 0)
                self.assertEqual(rep["log_delta_days"], 0)
                self.assertNotIn("reloaded_save_detected", rep)

                # 破坏三重自洽校验（月份 month0 = 12 越界） -> _gs_clock_raw 拒绝并记录原因
                _setup_gs_clock(proc, gs, ts, month0_override=12)
                self.assertIsNone(g._gs_clock_raw())
                self.assertIsNotNone(g._gs_clock_reject)
                self.assertEqual(g._gs_clock_reject["month0"], 12)

                # 破坏年份自洽（year 偏离） -> 拒绝
                _setup_gs_clock(proc, gs, ts, year_override=1945)
                self.assertIsNone(g._gs_clock_raw())

    def test_gs_clock_reloaded_save_behind_older_game_log(self) -> None:
        proc = _ScanFakeProcess(default_zero=True)
        g = _ClockGame(proc)
        gs = proc.alloc(0x1000)
        # 日志停留在 1939.09.01.12，玩家读档回到 1936.01.05.12（日期倒跳）
        save_ts = acs.parts_to_date(1936, 1, 5, 12)
        _setup_gs_clock(proc, gs, save_ts)

        with tempfile.TemporaryDirectory() as td:
            glog = os.path.join(td, "game.log")
            elog = os.path.join(td, "error.log")
            with open(glog, "w", encoding="utf-8") as fh:
                fh.write("[1939.09.01.12] prior session\n")
            with patch.dict(os.environ, {"HOI4_GAME_LOG": glog, "HOI4_ERROR_LOG": elog}):
                rep = g.date()
                self.assertEqual(rep["text"], "1936.01.05.12")
                self.assertFalse(rep["suspect"])
                self.assertTrue(rep["reloaded_save_detected"])
                self.assertIn("save behind older game.log by", rep["source"])
                self.assertIn("d)", rep["source"])
                self.assertLess(rep["log_delta_hours"], 0)
                self.assertLess(rep["log_delta_days"], 0)

                # 若仅落后 10 小时 -> 以小时格式报告读档倒跳
                ten_h_ago = acs.parts_to_date(1939, 9, 1, 2)
                _setup_gs_clock(proc, gs, ten_h_ago)
                rep_h = g.date()
                self.assertTrue(rep_h["reloaded_save_detected"])
                self.assertIn("10 h)", rep_h["source"])

    def test_verified_fastpath_blacklist_and_pid_change_reset(self) -> None:
        proc = _ScanFakeProcess(default_zero=True, pid=1001)
        g = _ClockGame(proc)
        addr = proc.alloc(0x40) + 0x10
        lo, hi = acs.parts_to_date(1935, 1, 1), acs.parts_to_date(1965, 1, 1)
        base = acs.parts_to_date(1937, 2, 1, 12)

        with tempfile.TemporaryDirectory() as td:
            glog = os.path.join(td, "game.log")
            elog = os.path.join(td, "error.log")
            with open(glog, "w", encoding="utf-8") as fh:
                fh.write("[1937.02.01.12] log\n")
            with patch.dict(os.environ, {"HOI4_GAME_LOG": glog, "HOI4_ERROR_LOG": elog}):
                g._date_pid = 1001
                g._date_addr = addr
                g._date_verified = True

                # 1) 正常值走快路径更新 _date_last / _date_high
                proc.put_i32(addr, base + 6)
                v, kept = g._try_verified_addr_fastpath(addr, lo, hi)
                self.assertEqual(v, base + 6)
                self.assertEqual(kept, addr)
                self.assertEqual(g._date_high, base + 6)

                # 2) 超前日志 > 60 天 -> 加入 _dead_date_addrs 并清除 _date_addr
                proc.put_i32(addr, base + 24 * 65)
                v2, kept2 = g._try_verified_addr_fastpath(addr, lo, hi)
                self.assertIsNone(v2)
                self.assertIsNone(kept2)
                self.assertIn(addr, g._dead_date_addrs)
                self.assertIsNone(g._date_addr)
                self.assertFalse(g._date_verified)

                # 3) 落后日志 > 48 小时 -> 同样加入 _dead_date_addrs
                addr2 = proc.alloc(0x40) + 0x10
                g._date_addr = addr2
                g._date_verified = True
                proc.put_i32(addr2, base - 72)
                v3, kept3 = g._try_verified_addr_fastpath(addr2, lo, hi)
                self.assertIsNone(v3)
                self.assertIsNone(kept3)
                self.assertIn(addr2, g._dead_date_addrs)

                # 4) PID 变化触发状态全量重置（含清空 _dead_date_addrs）
                proc.pid = 2002
                g._reset_date_state_if_pid_changed()
                self.assertEqual(g._date_pid, 2002)
                self.assertEqual(g._dead_date_addrs, set())
                self.assertIsNone(g._date_high)
                self.assertIsNone(g._date_last)

    def test_monotonic_guards_and_static_clock_rescan_blacklist(self) -> None:
        proc = _ScanFakeProcess(default_zero=True, pid=3003)
        g = _ClockGame(proc)
        lo, hi = acs.parts_to_date(1935, 1, 1), acs.parts_to_date(1965, 1, 1)
        log_ts = acs.parts_to_date(1938, 5, 10, 12)
        old_addr = proc.alloc(0x40) + 0x10
        new_addr = proc.alloc(0x40) + 0x10
        proc.put_i32(old_addr, log_ts)
        proc.put_i32(new_addr, log_ts + 4)

        with tempfile.TemporaryDirectory() as td:
            glog = os.path.join(td, "game.log")
            elog = os.path.join(td, "error.log")
            with open(glog, "w", encoding="utf-8") as fh:
                fh.write("[1938.05.10.12] log\n")
            with patch.dict(os.environ, {"HOI4_GAME_LOG": glog, "HOI4_ERROR_LOG": elog}):
                # 1) 值远落后日志 -> 尝试重扫并钳制到不低于 log_ref
                with patch.object(g, "_scan_date", return_value=None):
                    guarded = g._apply_date_monotonic_guards(log_ts - 24 * 5, lo, hi)
                self.assertEqual(guarded, log_ts)

                # 2) 单步正向暴跳超过 30 天且无日志印证 -> 拒绝暴跳回退至 _date_last
                g._date_last = log_ts
                g._date_high = log_ts
                guarded_jump = g._apply_date_monotonic_guards(log_ts + 24 * 40, lo, hi)
                self.assertEqual(guarded_jump, log_ts)

                # 3) _date_high 曾被污染超前日志 > 550 天 -> 重置为日志值
                g._date_last = None
                g._date_high = log_ts + 24 * 600
                guarded_reset = g._apply_date_monotonic_guards(log_ts + 2, lo, hi)
                self.assertEqual(guarded_reset, log_ts + 2)
                self.assertEqual(g._date_high, log_ts + 2)

                # 4) 停滞时钟检测：未暂停且停滞超过 3 秒 -> 旧地址入黑名单并重扫新地址
                g._date_addr = old_addr
                g._date_static = (log_ts, 100.0)
                fake_sess_running = SimpleNamespace(is_paused=lambda _g: False)
                with patch.dict(sys.modules, {"session": fake_sess_running}), \
                     patch.object(g, "_scan_date", return_value=new_addr) as m_scan:
                    res = g._check_static_clock_rescan(log_ts, 105.0, lo, hi)
                self.assertEqual(res, log_ts + 4)
                self.assertIn(old_addr, g._dead_date_addrs)
                m_scan.assert_called_once_with(force=True)

                # 5) 暂停状态下不拉黑不重扫
                g._date_addr = new_addr
                g._date_static = (log_ts + 4, 100.0)
                fake_sess_paused = SimpleNamespace(is_paused=lambda _g: True)
                with patch.dict(sys.modules, {"session": fake_sess_paused}), \
                     patch.object(g, "_scan_date", side_effect=AssertionError("暂停不应重扫")):
                    res_p = g._check_static_clock_rescan(log_ts + 4, 200.0, lo, hi)
                self.assertEqual(res_p, log_ts + 4)
                self.assertNotIn(new_addr, g._dead_date_addrs)

    def test_implausible_date_gating_and_log_fallback_report(self) -> None:
        proc = _ScanFakeProcess(default_zero=True, pid=4004)
        g = _ClockGame(proc)
        bad_win = 0x20001234
        g._win_date = bad_win
        g._gate_rescan_at = 0.0
        log_ts = acs.parts_to_date(1938, 7, 1, 12)
        bad_ts = log_ts + 24 * 60  # 超前 60 天，触发 date_plausible 拒绝
        g._date_high = bad_ts

        with tempfile.TemporaryDirectory() as td:
            glog = os.path.join(td, "game.log")
            elog = os.path.join(td, "error.log")
            with open(glog, "w", encoding="utf-8") as fh:
                fh.write("[1938.07.01.12] log\n")
            fake_sess_running = SimpleNamespace(is_paused=lambda _g: False)

            with patch.dict(os.environ, {"HOI4_GAME_LOG": glog, "HOI4_ERROR_LOG": elog}), \
                 patch.dict(sys.modules, {"session": fake_sess_running}), \
                 patch.object(g, "_date_raw_inner", return_value=bad_ts):
                rep = g.date()
                # 硬门禁拦截后回落日志，标记 suspect 且把 bad_win 拉黑
                self.assertEqual(rep["raw"], log_ts)
                self.assertTrue(rep["suspect"])
                self.assertIn("log floor (rejected 60 d ahead)", rep["source"])
                self.assertEqual(rep["rejected_raw"], bad_ts)
                self.assertEqual(rep["lower_bound"], log_ts)
                self.assertIn(bad_win, g._dead_date_addrs)
                self.assertEqual(g._date_high, log_ts)

            # 无可用内存地址时完全回落到 game.log（source="fallback"）
            g2 = _ClockGame(_ScanFakeProcess(default_zero=True, pid=4005))
            with patch.dict(os.environ, {"HOI4_GAME_LOG": glog, "HOI4_ERROR_LOG": elog}), \
                 patch.object(g2, "find_date_address", return_value=None), \
                 patch.object(g2, "_scan_logs_date", return_value=None):
                rep_fb = g2.date()
                self.assertEqual(rep_fb["raw"], log_ts)
                self.assertEqual(rep_fb["text"], "1938.07.01.12")
                self.assertEqual(rep_fb["source"], "fallback")
                self.assertFalse(rep_fb["suspect"])

    def test_bookmark_shape_rejection_and_all_classify_branches(self) -> None:
        g = _ClockGame()
        log_ts = acs.parts_to_date(1938, 1, 1, 12)
        # 00:00 且超前 35 天（小于 45 天硬上限，在日志陈旧时能通过 date_plausible 但在 date() 二次拦截）
        bm_ts = acs.parts_to_date(1938, 2, 6, 0)
        with tempfile.TemporaryDirectory() as td:
            glog = os.path.join(td, "game.log")
            elog = os.path.join(td, "error.log")
            with open(glog, "w", encoding="utf-8") as fh:
                fh.write("[1938.01.01.12] old log\n")
            old_t = 1_700_000_000
            os.utime(glog, (old_t, old_t))

            with patch.dict(os.environ, {"HOI4_GAME_LOG": glog, "HOI4_ERROR_LOG": elog}), \
                 patch.object(g, "_date_raw_inner", return_value=bm_ts):
                rep = g.date()
                self.assertEqual(rep["raw"], log_ts)
                self.assertTrue(rep["suspect"])
                self.assertIn("log floor (midnight bookmark", rep["source"])
                self.assertEqual(rep["rejected_raw"], bm_ts)

        # 直接覆盖 _classify_date_source 剩余分支
        out_stale = {}
        g._classify_date_source(out_stale, log_ts - 48, log_ts, 10.0, False, None, None, False, None)
        self.assertTrue(out_stale["suspect"])
        self.assertIn("stale (BEHIND game.log by 2 d)", out_stale["source"])

        out_ahead = {}
        g._classify_date_source(out_ahead, log_ts + 24 * 10, log_ts, 120.0, False, None, None, False, None)
        self.assertTrue(out_ahead["suspect"])
        self.assertIn("suspect (AHEAD of game.log by 10 d", out_ahead["source"])

        out_verified = {}
        g._classify_date_source(out_verified, log_ts + 24 * 5, log_ts, 9000.0, False, None, None, True, None)
        self.assertEqual(out_verified["source"], "clock (game.log lags 5 d)")

        out_verified_sync = {}
        g._classify_date_source(out_verified_sync, log_ts + 12, log_ts, 9000.0, False, None, None, True, None)
        self.assertEqual(out_verified_sync["source"], "clock")

        out_pick = {}
        g._classify_date_source(out_pick, log_ts + 12, log_ts, 9000.0, False, None, None, False, "first>log")
        self.assertEqual(out_pick["source"], "clock (scan, unverified: first>log)")

    def test_verify_first_read_ticks_and_unpause_and_pause_helpers(self) -> None:
        proc = _ScanFakeProcess(default_zero=True)
        g = _ClockGame(proc)
        addr1 = proc.alloc(0x40) + 0x10
        addr2 = proc.alloc(0x40) + 0x10
        ts = acs.parts_to_date(1936, 3, 1, 12)
        proc.put_i32(addr1, ts)
        proc.put_i32(addr2, ts + 3)

        # 1) _verify_first_read_ticks：非暂停且读数未动 -> 强制重扫返回新地址值
        fake_sess = SimpleNamespace(is_paused=lambda _g: False, G_IDLER=0x5000, IDLER_PAUSED=0x18)
        with patch.dict(sys.modules, {"session": fake_sess}), \
             patch.object(ac.time, "sleep"), \
             patch.object(g, "_scan_date", return_value=addr2) as m_rescan:
            self.assertEqual(g._verify_first_read_ticks(addr1, ts), ts + 3)
            m_rescan.assert_called_once_with(force=True)

        # 2) dismiss_popups_and_unpause：暂停字节为 1 时清零，为 0 时不写
        idler = proc.alloc(0x80)
        proc.put_u64(g.va(fake_sess.G_IDLER), idler)
        proc.put_u8(idler + fake_sess.IDLER_PAUSED, 1)
        fake_wp = SimpleNamespace(ensure_live_version=lambda _g, only_if_live=True: None)
        with patch.dict(sys.modules, {"session": fake_sess, "win_pipeline": fake_wp}):
            proc.writes.clear()
            self.assertTrue(g.dismiss_popups_and_unpause())
            self.assertEqual(proc.u8(idler + fake_sess.IDLER_PAUSED), 0)
            self.assertEqual(proc.writes, [(idler + fake_sess.IDLER_PAUSED, b"\x00")])

            # 再次调用时已经非暂停，不再写内存
            proc.writes.clear()
            self.assertTrue(g.dismiss_popups_and_unpause())
            self.assertEqual(proc.writes, [])

        # 3) pause_in_hours & hours_until_pause
        res = g.pause_in_hours(48)
        self.assertEqual(res["cmd"], "pause_in_hours 48")
        self.assertEqual(g.console_cmds, ["pause_in_hours 48"])

        import offsets_win as _ow
        with patch.object(_ow, "GS_PAUSE_HOURS", None):
            self.assertIsNone(g.hours_until_pause)

        gs = proc.alloc(0x200)
        proc.put_u64(proc.base + O.G_GAMESTATE, gs)
        proc.put_i32(gs + 0x120, 72)
        with patch.object(_ow, "GS_PAUSE_HOURS", 0x120):
            self.assertEqual(g.hours_until_pause, 72)


if __name__ == "__main__":
    unittest.main()
