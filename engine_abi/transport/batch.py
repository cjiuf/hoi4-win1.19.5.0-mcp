# -*- coding: utf-8 -*-
"""H1 单帧原子微批构造器（纯逻辑，零 Win32 依赖，完全可离线单测）。

将 Python L0/L1 的 `CCommand` 构造知识（308 条命令单一真源）编译为 DLL `vm.rs`
的极简微指令列表，使整条命令在同一个 `CSession::Update` 主线程帧边界内原子完成：
  `OP_NEW` 分配 -> 写字段 -> `CanExecute(cmd, NULL)` -> `FN_POST(session, cmd, 0)` ->
  成功标记 `MarkEngineOwned`（严禁释放防 UAF），失败自动释放全部未入队堆内存。
"""
from __future__ import annotations

import struct
from typing import Any, Dict, List, Optional, Sequence, Tuple

from engine_abi.command import BASE_INIT, CommandSpec

SESSION_SLOT = 15
_MAX_USER_SLOT = 14


def arg_imm(value: int) -> Dict[str, Any]:
    """立即数参数（u64）。"""
    return {"kind": "imm", "value": int(value) & 0xFFFFFFFFFFFFFFFF}


def arg_slot(slot: int) -> Dict[str, Any]:
    """槽位值参数（`slots[slot]`）。"""
    return {"kind": "slot", "slot": int(slot)}


def arg_slot_offset(slot: int, offset: int) -> Dict[str, Any]:
    """槽位指针偏移参数（`slots[slot] + offset`）。"""
    return {"kind": "slot_offset", "slot": int(slot), "offset": int(offset)}


class FrameBatchBuilder:
    """H1 单帧微批指令流增量构造器。"""

    def __init__(self) -> None:
        self._ops: List[Dict[str, Any]] = []
        self._next_slot: int = 0

    def alloc_slot(self) -> int:
        if self._next_slot > _MAX_USER_SLOT:
            raise ValueError(f"单帧微批槽位超限（最多 {_MAX_USER_SLOT + 1} 个用户槽）")
        s = self._next_slot
        self._next_slot += 1
        return s

    def alloc(self, size: int, slot: Optional[int] = None) -> int:
        s = self.alloc_slot() if slot is None else int(slot)
        self._ops.append({"op": "alloc", "slot": s, "size": int(size)})
        return s

    def write_bytes(self, slot: int, offset: int, data: bytes) -> None:
        self._ops.append({
            "op": "write_bytes",
            "slot": int(slot),
            "offset": int(offset),
            "hex": bytes(data).hex(),
        })

    def write_slot_ptr(self, dst_slot: int, offset: int, src_slot: int) -> None:
        self._ops.append({
            "op": "write_slot_ptr",
            "dst_slot": int(dst_slot),
            "offset": int(offset),
            "src_slot": int(src_slot),
        })

    def read_u64(self, src_slot: int, offset: int, out_slot: Optional[int] = None) -> int:
        out = self.alloc_slot() if out_slot is None else int(out_slot)
        self._ops.append({
            "op": "read_u64",
            "out_slot": out,
            "src_slot": int(src_slot),
            "offset": int(offset),
        })
        return out

    def call(
        self,
        fn_va: int,
        args: Sequence[Dict[str, Any]],
        out_slot: Optional[int] = None,
    ) -> int:
        if len(args) > 8:
            raise ValueError(f"主线程调用最多支持 8 个参数，收到 {len(args)}")
        out = self.alloc_slot() if out_slot is None else int(out_slot)
        self._ops.append({
            "op": "call",
            "out_slot": out,
            "fn_va": int(fn_va) & 0xFFFFFFFFFFFFFFFF,
            "args": list(args),
        })
        return out

    def mark_engine_owned(self, slot: int) -> None:
        self._ops.append({"op": "mark_engine_owned", "slot": int(slot)})

    def free_slot(self, slot: int) -> None:
        self._ops.append({"op": "free_slot", "slot": int(slot)})

    def abort_if_zero(self, check_slot: int, reason: str, *, low_byte_only: bool = False) -> None:
        op: Dict[str, Any] = {
            "op": "abort_if_zero",
            "check_slot": int(check_slot),
            "reason": str(reason),
        }
        if low_byte_only:
            op["low_byte_only"] = True
        self._ops.append(op)

    def build(self) -> List[Dict[str, Any]]:
        return list(self._ops)


def _pack_field_blob(fmt: str, value: Any) -> bytes:
    return bytes(value) if fmt == "raw" else struct.pack(fmt, value)


def _emit_stdstring_fields(
    b: FrameBatchBuilder,
    cmd_slot: int,
    string_fields: Sequence[Tuple[int, str]],
) -> List[int]:
    """按 MSVC x64 `std::string` 布局写入字符串；>15B 堆缓冲纳入已入队所有权列表。"""
    owned_slots: List[int] = []
    for off, text in string_fields:
        raw = str(text).encode("utf-8")
        n = len(raw)
        if n <= 15:
            buf = bytearray(32)
            buf[:n] = raw
            struct.pack_into("<QQ", buf, 16, n, 15)
            b.write_bytes(cmd_slot, off, bytes(buf))
            continue
        cap = (n + 16) & ~15
        s_slot = b.alloc(cap)
        b.write_bytes(s_slot, 0, raw + b"\x00")
        b.write_slot_ptr(cmd_slot, off, s_slot)
        b.write_bytes(cmd_slot, off + 8, struct.pack("<QQQ", 0, n, cap - 1))
        owned_slots.append(s_slot)
    return owned_slots


def _emit_handle_array_fields(
    b: FrameBatchBuilder,
    cmd_slot: int,
    handle_array_fields: Sequence[Tuple[int, Sequence[Any], int]],
) -> List[int]:
    """按 `CPdxArray<Handle>`（24B：`ptr/cap/count/alloc_va`）写入句柄数组，兼容 64 位整数与 `(type, id)`。"""
    owned_slots: List[int] = []
    for off, handles, alloc_va in handle_array_fields:
        items = list(handles)
        count = len(items)
        raw = b"".join(
            struct.pack("<Q", int(h) & 0xFFFFFFFFFFFFFFFF)
            if isinstance(h, int)
            else struct.pack("<ii", int(h[0]), int(h[1]))
            for h in items
        )
        arr_slot = b.alloc(max(8, len(raw)))
        if raw:
            b.write_bytes(arr_slot, 0, raw)
        b.write_slot_ptr(cmd_slot, off, arr_slot)
        b.write_bytes(cmd_slot, off + 8, struct.pack("<iiQ", count, count, int(alloc_va)))
        owned_slots.append(arr_slot)
    return owned_slots


def _emit_i32_array_fields(
    b: FrameBatchBuilder,
    cmd_slot: int,
    i32_array_fields: Sequence[Tuple[int, Sequence[int], int]],
) -> List[int]:
    """按 `CPdxArray<int32>`（24B：`ptr/cap/count/alloc_va`）写入整型数组。"""
    owned_slots: List[int] = []
    for off, values, alloc_va in i32_array_fields:
        items = [int(v) for v in values]
        count = len(items)
        raw = b"".join(struct.pack("<i", v) for v in items)
        arr_slot = b.alloc(max(8, len(raw)))
        if raw:
            b.write_bytes(arr_slot, 0, raw)
        b.write_slot_ptr(cmd_slot, off, arr_slot)
        b.write_bytes(cmd_slot, off + 8, struct.pack("<iiQ", count, count, int(alloc_va)))
        owned_slots.append(arr_slot)
    return owned_slots


def build_command_batch(
    spec: CommandSpec,
    *,
    image_base: int,
    fn_post_rva: int,
    field_writes: Sequence[Tuple[int, str, Any]] = (),
    string_fields: Sequence[Tuple[int, str]] = (),
    handle_array_fields: Sequence[Tuple[int, Sequence[Any], int]] = (),
    i32_array_fields: Sequence[Tuple[int, Sequence[int], int]] = (),
    base_init: Optional[bytes] = None,
    check_can_execute: bool = True,
    # 实证 0x22C4275 `test r8b, r8b; jne 0x22c4367`：r8b=1 允许单机旁观者模式(+0x725==0)正常入队
    force_post: int = 1,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """将字段装配型 `CCommand` 编译为单帧原子微批指令流。"""
    if dry_run:
        return {
            "dry_run": True,
            "cmd_class": spec.cls,
            "cmd_size": spec.size,
            "ops": [],
            "cmd_slot": None,
            "post_slot": None,
        }

    b = FrameBatchBuilder()
    cmd_slot = b.alloc(spec.size)
    if base_init is not None:
        # 与 engine_abi.command._build_header_blob 严格对齐：base_init 从 +0x00 起算，截断至 spec.size 后再写 +0x00 虚表
        chunk = bytes(base_init)[: spec.size]
        if chunk:
            b.write_bytes(cmd_slot, 0x00, chunk)
    else:
        for off, fmt, val in BASE_INIT:
            if off + struct.calcsize(fmt) <= spec.size:
                b.write_bytes(cmd_slot, off, struct.pack(fmt, val))
    b.write_bytes(cmd_slot, 0, struct.pack("<Q", int(image_base) + int(spec.vt)))

    for off, fmt, val in field_writes:
        b.write_bytes(cmd_slot, int(off), _pack_field_blob(fmt, val))

    owned_slots = [cmd_slot]
    owned_slots.extend(_emit_stdstring_fields(b, cmd_slot, string_fields))
    owned_slots.extend(_emit_handle_array_fields(b, cmd_slot, handle_array_fields))
    owned_slots.extend(_emit_i32_array_fields(b, cmd_slot, i32_array_fields))

    can_slot = None
    if check_can_execute and spec.can_execute:
        # 严守红线：CanExecute 第二参数必须传 NULL (0)，绝不传 CSession*；
        # Win64 MSVC bool 返回仅保证 AL 有效，高 56 位可能残留堆指针，必须 low_byte_only=True
        can_slot = b.call(int(image_base) + int(spec.can_execute), [arg_slot(cmd_slot), arg_imm(0)])
        b.abort_if_zero(can_slot, "can_execute_false", low_byte_only=True)

    # 机器码实证：FN_POST 一经调用即无条件接管 cmd 及其子缓冲所有权（3 条拒绝路径均当场调 vt[0](cmd, 1) 析构释放），
    # 必须在 FN_POST 之前标记归属引擎，严禁在 fn_post_rejected 分支二次释放造成 Double-Free 堆损坏。
    for s in owned_slots:
        b.mark_engine_owned(s)

    post_slot = b.call(
        int(image_base) + int(fn_post_rva),
        [arg_slot(SESSION_SLOT), arg_slot(cmd_slot), arg_imm(force_post)],
    )
    b.abort_if_zero(post_slot, "fn_post_rejected", low_byte_only=True)

    return {
        "dry_run": False,
        "cmd_class": spec.cls,
        "cmd_size": spec.size,
        "ops": b.build(),
        "cmd_slot": cmd_slot,
        "can_exec_slot": can_slot,
        "post_slot": post_slot,
    }


def build_ctor_command_batch(
    spec: CommandSpec,
    *,
    image_base: int,
    fn_post_rva: int,
    ctor_args: Sequence[Tuple[str, Any]] = (),
    # 同上：单机旁观者模式(+0x725==0)下允许合规命令正常入队排空
    force_post: int = 1,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """将原生构造函数型 `CCommand` 编译为单帧原子微批（含临时参数缓冲自动释放）。

    `ctor_args` 每项为 `(kind, value)`，支持：
      - `("imm", int)`：直接整数/指针实参
      - `("i32_ptr", int)`：分配 8B 临时缓冲写入 i32（供 `CCountryTag*` 等实参使用），ctor 后立即释放
      - `("handle_ptr", int)`：分配 16B 缓冲（`+0x08` 写 u64 句柄），ctor 后立即释放
      - `("raw_ptr", bytes)`：分配临时字节缓冲，ctor 后立即释放
    """
    if not spec.ctor:
        raise ValueError(f"{spec.cls} 缺少 ctor RVA，无法构造 ctor 微批")
    if dry_run:
        return {"dry_run": True, "cmd_class": spec.cls, "cmd_size": spec.size, "ops": []}

    b = FrameBatchBuilder()
    cmd_slot = b.alloc(spec.size)
    call_args: List[Dict[str, Any]] = [arg_slot(cmd_slot)]
    temp_slots: List[int] = []

    for kind, val in ctor_args:
        if kind == "imm":
            call_args.append(arg_imm(int(val)))
        elif kind == "i32_ptr":
            ts = b.alloc(8)
            b.write_bytes(ts, 0, struct.pack("<i", int(val)))
            call_args.append(arg_slot(ts))
            temp_slots.append(ts)
        elif kind == "handle_ptr":
            ts = b.alloc(16)
            b.write_bytes(ts, 0, struct.pack("<QQ", 0, int(val) & 0xFFFFFFFFFFFFFFFF))
            call_args.append(arg_slot(ts))
            temp_slots.append(ts)
        elif kind == "raw_ptr":
            blob = bytes(val)
            ts = b.alloc(max(8, len(blob)))
            if blob:
                b.write_bytes(ts, 0, blob)
            call_args.append(arg_slot(ts))
            temp_slots.append(ts)
        else:
            raise ValueError(f"未知 ctor_arg kind={kind!r}")

    b.call(int(image_base) + int(spec.ctor), call_args)
    for ts in temp_slots:
        b.free_slot(ts)

    can_slot = None
    if spec.can_execute:
        can_slot = b.call(int(image_base) + int(spec.can_execute), [arg_slot(cmd_slot), arg_imm(0)])
        b.abort_if_zero(can_slot, "can_execute_false", low_byte_only=True)

    # 同上：FN_POST 无论成败均接管 cmd 所有权，先标记归属引擎杜绝 Double-Free
    b.mark_engine_owned(cmd_slot)

    post_slot = b.call(
        int(image_base) + int(fn_post_rva),
        [arg_slot(SESSION_SLOT), arg_slot(cmd_slot), arg_imm(force_post)],
    )
    b.abort_if_zero(post_slot, "fn_post_rejected", low_byte_only=True)

    return {
        "dry_run": False,
        "cmd_class": spec.cls,
        "cmd_size": spec.size,
        "ops": b.build(),
        "cmd_slot": cmd_slot,
        "can_exec_slot": can_slot,
        "post_slot": post_slot,
    }


def build_raw_call_batch(fn_va: int, args: Sequence[int]) -> List[Dict[str, Any]]:
    """将单次主线程原生函数调用封装为 1 指令微批（返回值落在 `slots[0]`）。"""
    b = FrameBatchBuilder()
    b.call(fn_va, [arg_imm(a) for a in args], out_slot=0)
    return b.build()


def build_alloc_batch(size: int) -> List[Dict[str, Any]]:
    """在主线程调用 `OP_NEW(size)` 分配持久化引擎堆块（标记为外部/引擎持有，不在微批退出时回收）。"""
    b = FrameBatchBuilder()
    s = b.alloc(max(8, int(size)), slot=0)
    b.mark_engine_owned(s)
    return b.build()


def build_post_batch(fn_post_va: int, cmd_ptr: int, *, force_post: int = 1) -> List[Dict[str, Any]]:
    """在主线程帧边界安全点将外部已构造好的 `CCommand*` 经 `FN_POST(session, cmd, force)` 原子投递。"""
    b = FrameBatchBuilder()
    out_slot = b.call(
        int(fn_post_va),
        [arg_slot(SESSION_SLOT), arg_imm(int(cmd_ptr)), arg_imm(int(force_post))],
        out_slot=0,
    )
    b.abort_if_zero(out_slot, "fn_post_rejected", low_byte_only=True)
    return b.build()
