# -*- coding: utf-8 -*-
"""calling/savereader.py Clausewitz 二进制存档解析与工业对比离线单元测试。"""
from __future__ import annotations

import os
import struct
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALLING = os.path.join(ROOT, "calling")
for _p in (ROOT, CALLING):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import savereader as SR  # noqa: E402

# 构造离线测试用二进制 Token 词表（模拟 Clausewitz u16 token stream）
_TOKENS = {
    0x1000: "player",
    0x1001: "date",
    0x1002: "states",
    0x1003: "owner",
    0x1004: "buildings",
    0x1005: "industrial_complex",
    0x1006: "arms_factory",
    0x1007: "dockyard",
    0x1008: "infrastructure",
    0x1009: "air_base",
    0x100A: "level",
    0x100B: "manpower_pool",
    0x100C: "total",
    0x100D: "available",
    0x100E: "resistance",
    0x100F: "occupied_country_tag",
    0x1010: "compliance",
    0x1011: "flag",
    0x1012: "items",
    0x1013: "f64_val",
    0x1014: "i64_val",
    0x1015: "dup",
}
_REV = {v: k for k, v in _TOKENS.items()}


def _tok(name: str) -> bytes:
    return struct.pack("<H", _REV[name])


def _str(text: str) -> bytes:
    raw = text.encode("utf-8")
    return struct.pack("<HH", SR.T_STR, len(raw)) + raw


def _i32(v: int) -> bytes:
    return struct.pack("<Hi", SR.T_INT, int(v))


def _u32(v: int) -> bytes:
    return struct.pack("<HI", SR.T_UINT, int(v))


def _flt(v: float) -> bytes:
    return struct.pack("<Hi", SR.T_FLOAT, int(round(v * 1000)))


def _f64(v: float) -> bytes:
    return struct.pack("<Hq", SR.T_F64, int(round(v * 65536)))


def _i64(v: int) -> bytes:
    return struct.pack("<Hq", SR.T_I64, int(v))


def _bool(v: bool) -> bytes:
    return struct.pack("<HB", SR.T_BOOL, 1 if v else 0)


def _kv(name: str, val_bytes: bytes) -> bytes:
    return _tok(name) + struct.pack("<H", SR.EQ) + val_bytes


def _block(body: bytes) -> bytes:
    return struct.pack("<H", SR.OPEN) + body + struct.pack("<H", SR.CLOSE)


def _bld(name: str, level: int) -> bytes:
    return _kv(name, _block(_kv("level", _i32(level))))


def _make_state_blob(state_id: int, owner: str, blds: dict, mp_total: int, mp_avail: int,
                     occupied_from: str | None = None, compliance: float = 0.0) -> bytes:
    b_inner = b"".join(_bld(k, v) for k, v in blds.items())
    parts = [
        _kv("owner", _str(owner)),
        _kv("buildings", _block(b_inner)),
        _kv("manpower_pool", _block(_kv("total", _i32(mp_total)) + _kv("available", _i32(mp_avail)))),
    ]
    if occupied_from is not None:
        parts.append(_kv("resistance", _block(
            _kv("occupied_country_tag", _str(occupied_from))
            + _kv("compliance", _flt(compliance))
        )))
    return _i32(state_id) + struct.pack("<H", SR.EQ) + _block(b"".join(parts))


class TestSaveReaderBinary(unittest.TestCase):
    """覆盖 Reader 原语、decode_date、meta、parse_block、industry_by_country 与 compare。"""

    def test_decode_date_live_and_save_epoch(self):
        # 1940.03.10 与 1940.06.01 实测基准（365 天无闰年日历）
        self.assertEqual(SR.decode_date(16996045), "1940.3.10")
        self.assertEqual(SR.decode_date(16998025), "1940.6.1")
        self.assertEqual(SR.decode_date(60798024, epoch_offset=43800000), "1940.6.1")
        self.assertIsNone(SR.decode_date(0))
        self.assertIsNone(SR.decode_date("not_int"))
        self.assertIsNone(SR.decode_date(43800000, epoch_offset=43800000))

    def test_reader_values_skip_block_and_scan(self):
        stream = (
            SR.MAGIC
            + _kv("player", _str("GER"))
            + _kv("flag", _bool(True))
            + _kv("f64_val", _f64(2.5))
            + _kv("i64_val", _i64(-9000000000))
            + _kv("items", _block(_i32(1) + _u32(2) + _flt(1.25) + _block(_str("nested"))))
            + _kv("states", _block(_kv("owner", _str("SOV"))))
        )
        r = SR.Reader(stream, _TOKENS)
        self.assertEqual(r.i, len(SR.MAGIC))
        self.assertEqual(r.name(0x1000), "player")
        self.assertEqual(r.name(0x9999), "tok_9999")
        self.assertTrue(r.scan("states", max_depth=0))
        # 跳过 '=' 与 '{' 读取块内字段
        self.assertEqual(struct.unpack_from("<H", stream, r.i)[0], SR.EQ)
        r.i += 2
        self.assertEqual(r.read_value(), ("block", None))
        r.skip_block()
        self.assertEqual(r.i, len(stream))

        # 无 MAGIC 前缀也能从偏移 0 读取全部标量类型
        raw_vals = _i32(-7) + _u32(9) + _flt(3.5) + _f64(1.5) + _i64(123456789012) + _bool(False) + _str("ok")
        r2 = SR.Reader(raw_vals, _TOKENS)
        self.assertEqual(r2.read_value(), ("int", -7))
        self.assertEqual(r2.read_value(), ("int", 9))
        self.assertAlmostEqual(r2.read_value()[1], 3.5, places=3)
        self.assertAlmostEqual(r2.read_value()[1], 1.5, places=4)
        self.assertEqual(r2.read_value(), ("int", 123456789012))
        self.assertEqual(r2.read_value(), ("bool", False))
        self.assertEqual(r2.read_value(), ("str", "ok"))

    def test_parse_block_nested_dicts_arrays_and_duplicate_keys(self):
        # 测试：嵌套字典、纯数组、重复子块键聚合与未知 0x0000 填充跳过
        body = (
            struct.pack("<H", 0x0000)
            + _kv("player", _str("GER"))
            + _kv("items", _block(_i32(10) + _i32(20) + _i32(30)))
            + _kv("dup", _block(_kv("level", _i32(1))))
            + _kv("dup", _block(_kv("level", _i32(2))))
            + struct.pack("<H", SR.CLOSE)
        )
        parsed, end_pos = SR.parse_block(body, 0, _TOKENS)
        self.assertEqual(end_pos, len(body))
        self.assertEqual(parsed["player"], "GER")
        self.assertEqual(parsed["items"], [10, 20, 30])
        self.assertEqual(parsed["dup"], [{"level": 1}, {"level": 2}])

    def test_meta_industry_by_country_and_compare_on_binary_save(self):
        # 构造包含 1 个小型干扰 states 块 + 1 个真实主 states 块（含核心州与占领合规州）的二进制存档
        decoy_states = _kv("states", _block(_i32(1) + struct.pack("<H", SR.EQ) + _block(_kv("owner", _str("LUX")))))
        real_states = _kv("states", _block(
            _make_state_blob(64, "GER", {
                "industrial_complex": 8, "arms_factory": 6, "dockyard": 2,
                "infrastructure": 5, "air_base": 4,
            }, mp_total=4000000, mp_avail=100000)
            + _make_state_blob(10, "GER", {
                "industrial_complex": 4, "arms_factory": 6, "dockyard": 0,
                "infrastructure": 3, "air_base": 2,
            }, mp_total=2000000, mp_avail=50000, occupied_from="POL", compliance=5000.0)
            + _make_state_blob(219, "SOV", {
                "industrial_complex": 10, "arms_factory": 10, "dockyard": 1,
                "infrastructure": 4, "air_base": 3,
            }, mp_total=5000000, mp_avail=200000)
        ))
        save_bytes = (
            SR.MAGIC
            + _kv("player", _str("GER"))
            + _kv("date", _i32(60798024))
            + real_states
            + decoy_states
        )
        with tempfile.TemporaryDirectory() as td:
            save_path = os.path.join(td, "campaign.hoi4")
            with open(save_path, "wb") as fh:
                fh.write(save_bytes)

            # 1) meta 读取前部标量头并在遇到首个块时停止
            m = SR.meta(save_path, _TOKENS)
            self.assertEqual(m["player"], "GER")
            self.assertEqual(m["date"], 60798024)
            self.assertEqual(SR.decode_date(m["date"], 43800000), "1940.6.1")

            # 2) industry_by_country 自动选中州数最多的 states 块并汇总全指标
            ind = SR.industry_by_country(save_path, tokens=_TOKENS)
            self.assertEqual(ind["GER"]["states"], 2)
            self.assertEqual(ind["GER"]["civilian_factories"], 12)
            self.assertEqual(ind["GER"]["military_factories"], 12)
            self.assertEqual(ind["GER"]["dockyards"], 2)
            self.assertEqual(ind["GER"]["infrastructure"], 8)
            self.assertEqual(ind["GER"]["air_base"], 6)
            self.assertEqual(ind["GER"]["manpower_total"], 6000000)
            self.assertEqual(ind["SOV"]["military_factories"], 10)

            # 3) compare 区分核心州与占领州，按合规度 50% 折算有效工厂（14 核心 + 10 占领 * 50% = 19）
            cmp_res = SR.compare(save_path, tags=["GER", "SOV"], tokens=_TOKENS)
            self.assertEqual(set(cmp_res.keys()), {"GER", "SOV"})
            ger = cmp_res["GER"]
            self.assertEqual(ger["core_factories"], 14)
            self.assertEqual(ger["raw_factories"], 24)
            self.assertEqual(ger["occupied"]["avg_compliance"], 50.0)
            self.assertEqual(ger["effective_factories_estimate"], 19)
            self.assertEqual(ger["dockyards"], 2)

            # 4) 无 states 块的文件返回空字典
            empty_path = os.path.join(td, "empty.hoi4")
            with open(empty_path, "wb") as fh:
                fh.write(SR.MAGIC + _kv("player", _str("GER")))
            self.assertEqual(SR.industry_by_country(empty_path, tokens=_TOKENS), {})

    def test_load_tokens_missing_file_returns_empty(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(SR.load_tokens(os.path.join(td, "missing.pkl")), {})


if __name__ == "__main__":
    unittest.main()
