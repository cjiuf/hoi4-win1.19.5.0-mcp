# -*- coding: utf-8 -*-
"""全仓离线单元测试共享假对象（Fake）工厂。

统一替代各按日期命名的旧测试文件里重复编写的假进程/假内存/假 Game 桩，
支撑零 Win32、零活进程的高速纯逻辑回归测试。
"""
from __future__ import annotations

import struct
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple


class FakeProcess:
    """基于地址段稀疏映射的内存读写假进程，支持结构体/数组/MSVC std::string 构造。"""

    def __init__(self, base: int = 0x140000000, pid: int = 42424):
        self.base = int(base)
        self.pid = int(pid)
        self._mem: Dict[int, bytearray] = {}
        self.writes: List[Tuple[int, bytes]] = []
        self._alloc_cursor = 0x20000000

    def alloc(self, size: int, fill: int = 0) -> int:
        addr = self._alloc_cursor
        aligned = (int(size) + 0xF) & ~0xF
        self._mem[addr] = bytearray([fill & 0xFF] * max(aligned, 16))
        self._alloc_cursor += max(aligned, 16) + 0x10
        return addr

    def map_bytes(self, addr: int, data: bytes) -> int:
        self._mem[int(addr)] = bytearray(data)
        return int(addr)

    def _locate(self, addr: int, n: int) -> Optional[Tuple[bytearray, int]]:
        addr = int(addr)
        for seg_base, buf in self._mem.items():
            if seg_base <= addr and addr + n <= seg_base + len(buf):
                return buf, addr - seg_base
        return None

    def read(self, addr: int, n: int) -> bytes:
        hit = self._locate(addr, n)
        if hit is None:
            raise OSError(f"FakeProcess 未映射地址读: {addr:#x}+{n}")
        buf, off = hit
        return bytes(buf[off : off + n])

    def write(self, addr: int, data: bytes) -> None:
        self.writes.append((int(addr), bytes(data)))
        hit = self._locate(addr, len(data))
        if hit is not None:
            buf, off = hit
            buf[off : off + len(data)] = data
        else:
            self._mem[int(addr)] = bytearray(data)

    def u8(self, addr: int) -> int:
        return self.read(addr, 1)[0]

    def i16(self, addr: int) -> int:
        return struct.unpack("<h", self.read(addr, 2))[0]

    def u32(self, addr: int) -> int:
        return struct.unpack("<I", self.read(addr, 4))[0]

    def i32(self, addr: int) -> int:
        return struct.unpack("<i", self.read(addr, 4))[0]

    def u64(self, addr: int) -> int:
        return struct.unpack("<Q", self.read(addr, 8))[0]

    def i64(self, addr: int) -> int:
        return struct.unpack("<q", self.read(addr, 8))[0]

    def put_u8(self, addr: int, v: int) -> None:
        self.write(addr, struct.pack("<B", int(v) & 0xFF))

    def put_i32(self, addr: int, v: int) -> None:
        self.write(addr, struct.pack("<i", int(v)))

    def put_u32(self, addr: int, v: int) -> None:
        self.write(addr, struct.pack("<I", int(v) & 0xFFFFFFFF))

    def put_i64(self, addr: int, v: int) -> None:
        self.write(addr, struct.pack("<q", int(v)))

    def put_u64(self, addr: int, v: int) -> None:
        self.write(addr, struct.pack("<Q", int(v) & 0xFFFFFFFFFFFFFFFF))

    def put_ptr_array(self, header_addr: int, ptrs: Iterable[int]) -> int:
        """在 header_addr 写入标准 CPdxArray<T*>（+0x00 data, +0x08 cap, +0x0C size）。"""
        items = [int(x) for x in ptrs]
        arr_addr = self.alloc(max(len(items) * 8, 8))
        for idx, val in enumerate(items):
            self.put_u64(arr_addr + idx * 8, val)
        self.put_u64(header_addr + 0x00, arr_addr)
        self.put_i32(header_addr + 0x08, len(items))
        self.put_i32(header_addr + 0x0C, len(items))
        return arr_addr

    def put_msvc_string(self, addr: int, text: str) -> None:
        """在 addr 写入 MSVC x64 std::string（SSO 阈值 15 字节，总长 0x20）。"""
        raw = text.encode("utf-8")
        self.write(addr, b"\x00" * 0x20)
        if len(raw) < 16:
            self.write(addr, raw + b"\x00")
            self.put_u64(addr + 0x10, len(raw))
            self.put_u64(addr + 0x18, 15)
        else:
            heap_ptr = self.alloc(len(raw) + 1)
            self.write(heap_ptr, raw + b"\x00")
            self.put_u64(addr + 0x00, heap_ptr)
            self.put_u64(addr + 0x10, len(raw))
            self.put_u64(addr + 0x18, max(31, len(raw)))

    def stdstring(self, addr: int) -> str:
        """按 MSVC x64 std::string 布局读取字符串。"""
        length = self.u64(addr + 0x10)
        cap = self.u64(addr + 0x18)
        if length > 4096 or cap > 65536:
            return ""
        src = addr if cap < 16 else self.u64(addr)
        return self.read(src, length).decode("utf-8", errors="replace")


class FakeGame:
    """轻量可编程假 Game 门面，支持按需覆盖返回数据并记录全部调用。"""

    def __init__(
        self,
        proc: Optional[FakeProcess] = None,
        tag: str = "GER",
        date_str: str = "1936.01.01.12",
        date_raw: int = 60759371,
        **overrides: Any,
    ):
        self.p = proc or FakeProcess()
        self.read_only = False
        self._tag = tag
        self._date = {"date": date_str, "raw": date_raw}
        self.calls: List[Tuple[str, tuple, dict]] = []
        self._overrides: Dict[str, Any] = dict(overrides)

    def date(self) -> Dict[str, Any]:
        return dict(self._date)

    def player_tag(self) -> str:
        return self._tag

    def call(self, addr: int, args: tuple = (), **kwargs: Any) -> int:
        self.calls.append(("call", (addr, args), kwargs))
        fn = self._overrides.get("call_handler")
        if callable(fn):
            return int(fn(addr, args, **kwargs))
        return 1

    def __getattr__(self, name: str) -> Any:
        if name in self._overrides:
            val = self._overrides[name]
            if callable(val):
                def _wrapped(*a: Any, **kw: Any) -> Any:
                    self.calls.append((name, a, kw))
                    return val(*a, **kw)
                return _wrapped
            return lambda *a, **kw: val
        raise AttributeError(f"FakeGame 未定义属性或方法: {name}")


def make_minimal_profile(
    anchors: Optional[Dict[str, Any]] = None,
    commands: Optional[Dict[str, Any]] = None,
    rtti: Optional[Dict[str, List[int]]] = None,
    fieldmaps: Optional[Dict[str, Any]] = None,
    version: str = "1.19.5.0",
) -> Dict[str, Any]:
    """构造最小合法 PE Profile 字典，供 ABI/能力熔断单测使用。"""
    return {
        "schema_version": 2,
        "tool": "hoi4_recalc/test",
        "pe": {
            "path": "hoi4.exe",
            "build_id": f"Test Build v{version}",
            "image_base": 0x140000000,
            "size_of_image": 0x38A3000,
            "timestamp": 0x6AEC984B,
            "sha256": "0" * 64,
            "pdata_functions": 1000,
        },
        "rtti_stats": {"classes": len(rtti or {}), "vtables": sum(len(v) for v in (rtti or {}).values())},
        "anchors": dict(anchors or {}),
        "commands_count": len(commands or {}),
        "commands": dict(commands or {}),
        "rtti": dict(rtti or {}),
        "fieldmaps": dict(fieldmaps or {}),
    }
