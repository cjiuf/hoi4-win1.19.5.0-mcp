# -*- coding: utf-8 -*-
"""Windows x64 注入器纯字节层：shellcode 汇编、栈帧对齐、双页布局与控制台参数打包。

本模块严格零 Win32/ctypes 依赖，仅使用 Python 标准库 `struct`，
支持完全离线、跨平台可重复测试。
"""
import struct

# 阶段 3 W^X 双页分离内存布局（全程零 RWX 页）：
# - Page 0 [0x0000..0x0FFF]：纯代码页，仅存放 stub；写前切 RW，写完切 RX + 刷新 I-Cache。
# - Page 1+ [0x1000..SCRATCH_SIZE)：纯数据/栈/载荷页，全程保持 PAGE_READWRITE（不可执行）。
PAGE_SIZE = 0x1000
CODE_PAGE_SIZE = PAGE_SIZE                        # 0x1000 (4 KiB)
STUB_OFF = 0x00                                   # Page 0 独占，绝不与 res/flag 共页
DATA_OFF = CODE_PAGE_SIZE                         # 0x1000 数据区起点
RES_OFF = DATA_OFF + 0x00                         # 0x1000 返回值槽（u64）
FLAG_OFF = DATA_OFF + 0x10                        # 0x1010 完成标志槽（u32）
STACK_OFF = 0x2000
STACK_SIZE = 0x8000                               # 32 KiB 栈（与 Page 0 隔一整页数据）
# 每次调用前清零的控制区大小；调用方载荷必须位于该偏移及以上
CONTROL_SIZE = STACK_OFF + STACK_SIZE + 0x200     # 0xA200
# 供调用方存放 ABI 载荷的起始偏移
PAYLOAD_OFF = CONTROL_SIZE                        # 0xA200
SCRATCH_SIZE = 0x20000

# 栈顶预留偏移：使初始 RSP 满足 RSP % 16 == 8（与被调用函数入口栈对齐约定一致）
STACK_TOP_RESERVE = 0x108
# 末尾自旋停泊指令 `jmp $` (0xEB 0xFE) 的字节长度
JMP_SELF_OPCODE = b"\xeb\xfe"
JMP_SELF_LEN = len(JMP_SELF_OPCODE)
_U64_MASK = 0xFFFFFFFFFFFFFFFF


def _u64(value):
    """将任意整数规整为 64 位无符号整数。"""
    return int(value) & _U64_MASK


def scratch_layout(scratch_base):
    """根据远程 scratch 基址计算双页分离各槽位绝对地址并校验初始栈对齐。"""
    base = int(scratch_base)
    rsp = base + STACK_OFF + STACK_SIZE - STACK_TOP_RESERVE
    if rsp % 16 != 8:
        raise ValueError("初始 RSP 必须满足 rsp %% 16 == 8，实际为 %#x" % rsp)
    return {
        "base": base,
        "stub": base + STUB_OFF,
        "data": base + DATA_OFF,
        "res": base + RES_OFF,
        "flag": base + FLAG_OFF,
        "rsp": rsp,
        "payload": base + PAYLOAD_OFF,
    }


def compute_frame_size(arg_count):
    """计算 Win64 调用栈帧大小，确保执行 `call rax` 时 RSP 16 字节对齐。

    入口 RSP 满足 `RSP % 16 == 8`；减去满足 `frame % 16 == 8` 的栈帧后，
    `call rax` 前 RSP 恰好 16 字节对齐，且至少包含 0x20 字节 shadow space
    与 8 字节对齐槽以及全部第 5 个及以后的栈参数槽。
    """
    extra = max(0, int(arg_count) - 4)
    frame = 0x28 + 8 * extra
    if frame % 16 != 8:
        frame += 8
    return frame


def pack_register_args(args):
    """提取 Win64 前 4 个寄存器参数 `(rcx, rdx, r8, r9)`，不足位补 0。"""
    seq = tuple(args)
    return tuple(_u64(seq[i]) if i < len(seq) else 0 for i in range(4))


def encode_stack_args(args):
    """编码 Win64 第 5 个及以后的栈参数写入序列。

    在 call site 处，第 5 个参数必须位于 `[rsp+0x20]`，第 6 个位于 `[rsp+0x28]`，以此类推；
    全部通过 64 位立即数 `mov rax, imm64` 再写入栈槽，避免 64 位指针被 imm32 截断。
    """
    seq = tuple(args)
    extra = max(0, len(seq) - 4)
    chunks = []
    for i in range(extra):
        disp = 0x20 + 8 * i
        if disp < 0x80:
            store = b"\x48\x89\x44\x24" + bytes([disp])
        else:
            store = b"\x48\x89\x84\x24" + struct.pack("<I", disp)
        chunks.append(b"\x48\xb8" + struct.pack("<Q", _u64(seq[4 + i])) + store)
    return b"".join(chunks)


def build_call_stub(func_addr, args, res_addr, flag_addr):
    """构建 Windows x64 线程劫持调用 stub 机器码字节序列。

    stub 自行装载全部寄存器与栈参数，避免 SetThreadContext 恢复执行时
    被系统 clobber 寄存器；调用返回后将 RAX 写入 `[res_addr]`，置位
    `dword ptr [flag_addr] = 1`，最终停泊在 `jmp $` 等待注入器恢复完整上下文。
    """
    seq = tuple(args)
    reg_args = pack_register_args(seq)
    frame = compute_frame_size(len(seq))
    stack_args = encode_stack_args(seq)
    code = b"".join((
        b"\x48\x81\xec", struct.pack("<I", frame),            # sub  rsp, frame
        b"\x48\xb9", struct.pack("<Q", reg_args[0]),          # mov  rcx, a0
        b"\x48\xba", struct.pack("<Q", reg_args[1]),          # mov  rdx, a1
        b"\x49\xb8", struct.pack("<Q", reg_args[2]),          # mov  r8,  a2
        b"\x49\xb9", struct.pack("<Q", reg_args[3]),          # mov  r9,  a3
        stack_args,
        b"\x48\xb8", struct.pack("<Q", _u64(func_addr)),      # mov  rax, fn
        b"\xff\xd0",                                          # call rax
        b"\x48\xa3", struct.pack("<Q", _u64(res_addr)),       # mov  [res], rax
        b"\x48\xb8", struct.pack("<Q", _u64(flag_addr)),      # mov  rax, flag
        b"\xc7\x00\x01\x00\x00\x00",                          # mov  dword[rax], 1
        JMP_SELF_OPCODE,                                      # jmp  $
    ))
    if len(code) > CODE_PAGE_SIZE:
        raise ValueError("stub (%d bytes) 超过单代码页上限 %d" % (len(code), CODE_PAGE_SIZE))
    return code


def build_code_page(stub_code):
    """将 stub 填充到整页（4 KiB）零初始化缓冲区，写入 Page 0 代码页。"""
    if len(stub_code) > CODE_PAGE_SIZE:
        raise ValueError("stub (%d bytes) 超过单代码页上限 %d" % (len(stub_code), CODE_PAGE_SIZE))
    page = bytearray(CODE_PAGE_SIZE)
    page[:len(stub_code)] = stub_code
    return page


def build_data_control_buffer(scratch_base, rsp):
    """构造 Page 1+ 清零控制区缓冲区（res/flag/stack），绝不触碰载荷区与代码页。"""
    buf = bytearray(CONTROL_SIZE - DATA_OFF)
    rsp_off = int(rsp) - (int(scratch_base) + DATA_OFF)
    if not (0 <= rsp_off <= len(buf) - 8):
        raise ValueError("RSP 偏移越界: off=%#x, buf_len=%#x" % (rsp_off, len(buf)))
    struct.pack_into("<Q", buf, rsp_off, 0)
    return buf


def is_rip_in_stub(rip, stub_addr, stub_len):
    """判断线程当前 RIP 是否仍落在 stub 指令区间内。"""
    return int(stub_addr) <= int(rip) < int(stub_addr) + int(stub_len)


def is_rip_at_park(rip, stub_addr, stub_len):
    """判断线程是否已停稳在 stub 末尾的 `jmp $` 停泊点。"""
    return int(rip) == int(stub_addr) + int(stub_len) - JMP_SELF_LEN


def u64_to_i64(value):
    """将 64 位无符号返回值转换为 64 位有符号整数。"""
    v = int(value)
    return v - (1 << 64) if v >= (1 << 63) else v


def pack_console_args_buffer(scratch_base, strings, alloc, off=PAYLOAD_OFF):
    """将 `SResult` + `CPdxArray<CString>` + 字符串载荷打包为连续字节缓冲区。

    遵循 HOI4 1.19.5.0 MSVC x64 ABI：
    - `SResult` (0x28 字节) 位于 `off + 0x00`，`msg` 初始为空串（cap=15）；
    - `CPdxArray<CString>` 位于 `off + 0x40`；
    - `CString` 数组位于 `off + 0x80`，每项 0x20 字节（<=15 字节走 SSO，>15 字节追加到尾部）。
    返回 `(sres_addr, arr_addr, bytearray)`。
    """
    sc = int(scratch_base)
    sres = sc + off
    arr = sc + off + 0x40
    strs = sc + off + 0x80
    n = len(strings)
    tail = (0x80 + 0x20 * max(1, n) + 0xF) & ~0xF
    buf = bytearray(tail)
    struct.pack_into("<QQ", buf, 0x18, 0, 0xF)
    struct.pack_into("<QIIQ", buf, 0x40, strs, max(1, n), n, _u64(alloc))
    for i, text in enumerate(strings):
        raw = text.encode("utf-8")
        slot = 0x80 + i * 0x20
        if len(raw) <= 15:
            buf[slot:slot + len(raw)] = raw
            struct.pack_into("<QQ", buf, slot + 0x10, len(raw), 15)
        else:
            heap_ptr = sc + off + len(buf)
            struct.pack_into("<Q", buf, slot, heap_ptr)
            struct.pack_into("<QQ", buf, slot + 0x10, len(raw), len(raw))
            buf.extend(raw + b"\0")
    return sres, arr, buf


def parse_msvc_string_header(head_bytes):
    """解析 MSVC x64 `std::string` 的 0x20 字节头部，返回 `(length, capacity, heap_ptr)`。"""
    if len(head_bytes) < 0x20:
        raise ValueError("MSVC std::string 头部不足 0x20 字节: %d" % len(head_bytes))
    heap_ptr = struct.unpack_from("<Q", head_bytes, 0x00)[0]
    length, capacity = struct.unpack_from("<QQ", head_bytes, 0x10)
    return length, capacity, heap_ptr
