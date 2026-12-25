# -*- coding: utf-8 -*-
"""复测 7~11 离线回归测试共享夹具。"""
import json
import os
import struct
import sys
import tempfile
import time
import types
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_CALLING = os.path.join(ROOT, "calling")
_MCP = os.path.join(ROOT, "mcp")
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if _CALLING not in sys.path:
    sys.path.insert(0, _CALLING)
if _MCP not in sys.path:
    sys.path.insert(0, _MCP)

import armyops_win as AW
import cmdwin
import diplomacy as DIP
import game as game_mod
import housekeep as HK
import macros as MC
import peacewin as PW
from autopilot.reddots import engine as RD
import server as MCP
import staff_supply as SS
from mcp_server.compact import runner as TE
from autopilot.turnloop import loop as TL
from tests.fakes import FakeProcess

__all__ = [
    "AW",
    "DIP",
    "FAIL",
    "FAILURES",
    "HK",
    "MC",
    "MCP",
    "PASS",
    "PW",
    "RD",
    "ROOT",
    "SS",
    "TE",
    "TL",
    "_MemProc",
    "check",
    "cmdwin",
    "counts",
    "game_mod",
    "json",
    "mock",
    "reset_counts",
    "struct",
    "tempfile",
    "time",
    "types",
]

PASS = 0
FAIL = 0
FAILURES = []


def reset_counts():
    global PASS, FAIL
    PASS = 0
    FAIL = 0
    FAILURES.clear()


def counts():
    return PASS, FAIL


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  [PASS] %s" % name)
    else:
        FAIL += 1
        msg = "%s%s" % (name, (" -- " + str(detail)) if detail else "")
        FAILURES.append(msg)
        print("  [FAIL] %s" % msg)


class _MemProc(FakeProcess):
    """复测 7~11 离线内存假进程，直接复用 `tests.fakes.FakeProcess` 读写能力。"""

    def __init__(self, base: int = 0x7FF600000000, pid: int = 77701):
        super().__init__(base=base, pid=pid, default_zero=True)
        self.mem = self._mem

    def stdstring(self, addr: int):
        """保留长度非 (0, 256) 返回 None 的细微差异，其余委托给 FakeProcess。"""
        n = self.u64(addr + 0x10)
        if not (0 < n < 256):
            return None
        return super().stdstring(addr)
