# -*- coding: utf-8 -*-
"""全仓离线单元测试共享假对象（Fake）工厂。

统一替代各按日期命名的旧测试文件里重复编写的假进程/假内存/假 Game 桩，
支撑零 Win32、零活进程的高速纯逻辑回归测试。
"""
from __future__ import annotations

import struct
from typing import Any, Dict, Iterable, List, Optional, Tuple


class FakeProcess:
    """基于地址段稀疏映射的内存读写假进程，支持结构体/数组/MSVC std::string 构造。"""

    def __init__(self, base: int = 0x140000000, pid: int = 42424, default_zero: bool = False):
        self.base = int(base)
        self.pid = int(pid)
        self.default_zero = bool(default_zero)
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
        addr = int(addr)
        n = int(n)
        hit = self._locate(addr, n)
        if hit is not None:
            buf, off = hit
            return bytes(buf[off : off + n])
        if not self.default_zero:
            raise OSError(f"FakeProcess 未映射地址读: {addr:#x}+{n}")
        # default_zero 模式：逐字节聚合跨稀疏段读取，未映射区域补零
        out = bytearray(n)
        for seg_base, buf in self._mem.items():
            seg_end = seg_base + len(buf)
            lo = max(addr, seg_base)
            hi = min(addr + n, seg_end)
            if lo < hi:
                out[lo - addr : hi - addr] = buf[lo - seg_base : hi - seg_base]
        return bytes(out)

    def try_read(self, addr: int, n: int) -> Optional[bytes]:
        try:
            return self.read(addr, n)
        except OSError:
            return None

    def put_bytes(self, addr: int, data: bytes) -> None:
        """与 `write` 等价的语义化写入别名（兼容旧版 `_MemProc.put_bytes`）。"""
        self.write(addr, data)

    def write(self, addr: int, data: bytes) -> None:
        addr = int(addr)
        blob = bytes(data)
        self.writes.append((addr, blob))
        end = addr + len(blob)
        hit = self._locate(addr, len(blob))
        if hit is not None:
            buf, off = hit
            buf[off : off + len(blob)] = blob
            if self.default_zero:
                # 同步刷新其他与 [addr, end) 重叠的段，避免跨段读取回落到旧字节
                for seg_base, other in list(self._mem.items()):
                    if other is buf:
                        continue
                    lo = max(addr, seg_base)
                    hi = min(end, seg_base + len(other))
                    if lo < hi:
                        other[lo - seg_base : hi - seg_base] = blob[lo - addr : hi - addr]
            return
        # 若新写入与已有段重叠，直接逐字节覆盖到重叠段并补齐未覆盖部分
        if self.default_zero:
            self._mem[addr] = bytearray(blob)
            # 覆盖已被现有段包含的子范围，防止后续 _locate 读到旧值
            for seg_base, buf in list(self._mem.items()):
                if seg_base == addr:
                    continue
                seg_end = seg_base + len(buf)
                lo = max(addr, seg_base)
                hi = min(end, seg_end)
                if lo < hi:
                    buf[lo - seg_base : hi - seg_base] = blob[lo - addr : hi - addr]
        else:
            self._mem[addr] = bytearray(blob)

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


class FakeCountry:
    """共享轻量国家句柄模型，统一替代各测试中重复手搓的 `_FakeCountry`。"""

    def __init__(
        self,
        tag: str = "GER",
        tag_id: int = 1,
        ptr: int = 0x100000,
        *,
        pp: float = 100.0,
        pp_daily: float = 2.0,
        stability: float = 0.75,
        war_support: float = 0.55,
        civ: int = 32,
        mil: int = 28,
        dock: int = 10,
        manpower: float = 500000.0,
        fuel: float = 50000.0,
        xp: Optional[Dict[str, float]] = None,
    ):
        self.tag = str(tag).upper()
        self.tag_id = int(tag_id)
        self.ptr = int(ptr)
        self.pp = float(pp)
        self.pp_daily = float(pp_daily)
        self.stability = float(stability)
        self.war_support = float(war_support)
        self.civ = int(civ)
        self.mil = int(mil)
        self.dock = int(dock)
        self.manpower_val = float(manpower)
        self.fuel = float(fuel)
        self.xp = dict(xp or {"army": 20.0, "navy": 10.0, "air": 10.0})

    @property
    def political_power(self) -> float:
        return self.pp

    @property
    def civilian_factories(self) -> int:
        return self.civ

    @property
    def military_factories(self) -> int:
        return self.mil

    @property
    def naval_dockyards(self) -> int:
        return self.dock

    def manpower(self) -> float:
        return self.manpower_val

    @property
    def experience(self) -> Dict[str, float]:
        return dict(self.xp)

    def summary(self) -> Dict[str, Any]:
        return {
            "tag": self.tag,
            "political_power": self.pp,
            "political_power_daily": self.pp_daily,
            "stability": self.stability,
            "war_support": self.war_support,
            "civilian_factories": self.civ,
            "military_factories": self.mil,
            "naval_dockyards": self.dock,
            "manpower": self.manpower_val,
            "fuel": self.fuel,
            "experience": dict(self.xp),
        }


class FakeInjector:
    """共享离线注入器桩，记录远程调用与内存分配并支持自定义返回值分派。"""

    def __init__(self, handler: Optional[Any] = None):
        self.calls: List[Tuple[int, tuple]] = []
        self.attached = True
        self._handler = handler

    def call(self, addr: int, args: tuple = (), **_kwargs: Any) -> int:
        self.calls.append((int(addr), tuple(args)))
        if callable(self._handler):
            return int(self._handler(int(addr), tuple(args)))
        return 1

    def close(self) -> None:
        self.attached = False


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
