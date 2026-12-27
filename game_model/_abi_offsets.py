# -*- coding: utf-8 -*-
"""L1 共享辅助：从声明式 ABI 真源读取偏移、构造 `CommandSpec` 与定位游戏目录。"""
from __future__ import annotations

import json
import os
import struct
from typing import Any, Dict, Optional

from engine_abi.command import BASE_INIT, CommandSpec

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DEFAULTS_JSON = os.path.join(_ROOT, "engine_abi", "spec", "defaults_1.19.5.0.json")
_DEFAULT_GAME_DIRS = (
    r"D:\SteamLibrary\steamapps\common\Hearts of Iron IV",
    r"C:\Program Files (x86)\Steam\steamapps\common\Hearts of Iron IV",
)

_CACHED_SCALARS: Optional[Dict[str, int]] = None


def build_base_init_bytes(size: int = 0x28) -> bytes:
    """将 `engine_abi.command.BASE_INIT` 编码为 `CCommand` 基类头字节串。"""
    buf = bytearray(max(size, 0x28))
    for off, fmt, val in BASE_INIT:
        packed = struct.pack(fmt, val)
        buf[off : off + len(packed)] = packed
    return bytes(buf)


def load_scalars(game: Any = None) -> Dict[str, int]:
    """返回当前生效的 ABI 标量偏移表（优先读取 game 绑定的 abi/profile，否则回退 defaults JSON）。"""
    global _CACHED_SCALARS
    abi = getattr(game, "abi", None)
    resolved = getattr(abi, "resolved", None) if abi is not None else None
    if _CACHED_SCALARS is None:
        with open(_DEFAULTS_JSON, encoding="utf-8") as fh:
            data = json.load(fh)
        _CACHED_SCALARS = {
            k: int(v) for k, v in (data.get("scalars") or {}).items()
            if isinstance(v, (int, float)) and not isinstance(v, bool)
        }
    merged = dict(_CACHED_SCALARS)
    if isinstance(resolved, dict):
        for k, v in resolved.items():
            if isinstance(v, int):
                merged[k] = v
    return merged


def resolve_command_spec(
    game: Any,
    cmd_class: str,
    prefix: str,
    scalars: Optional[Dict[str, int]] = None,
) -> CommandSpec:
    """优先从 `game.abi.profile` 解析 `CommandSpec`，缺失时回退至声明式 defaults 标量。"""
    abi = getattr(game, "abi", None)
    prof = getattr(abi, "profile", None) if abi is not None else None
    spec = CommandSpec.from_profile(prof, cmd_class)
    if spec is not None:
        return spec
    sc = scalars if scalars is not None else load_scalars(game)
    grp, act = prefix.split("_", 1)
    vt = sc[f"{grp}_VT_{act}"]
    size = sc[f"{grp}_SIZE_{act}"]
    ctor = sc.get(f"{grp}_CTOR_{act}") or None
    can_exec = sc.get(f"{grp}_CANEXEC_{act}") or None
    exec_rva = sc.get(f"{grp}_EXEC_{act}") or None
    return CommandSpec(cls=cmd_class, vt=vt, size=size, ctor=ctor, can_execute=can_exec, execute=exec_rva)


def find_game_dir(game: Any = None) -> Optional[str]:
    """定位《钢铁雄心 IV》安装目录（支持环境变量 `HOI4_GAME_DIR` 与 `game.game_dir`）。"""
    env_dir = os.environ.get("HOI4_GAME_DIR")
    candidates = [env_dir, getattr(game, "game_dir", None), *_DEFAULT_GAME_DIRS]
    for path in candidates:
        if path and os.path.isdir(os.path.join(path, "common")):
            return path
    return None


def resolve_country(game: Any, tag: Optional[str] = None):
    """解析目标国家对象与规范大写 TAG（默认为当前玩家国）。"""
    eff_tag = (str(tag).upper() if tag else None) or (
        game.player_tag() if hasattr(game, "player_tag") else None
    )
    if not eff_tag:
        raise ValueError("无法确定目标国家 TAG")
    country = game._c(eff_tag)
    return country, eff_tag


def is_live_cpp_ptr(proc: Any, val: int) -> bool:
    """判断 64 位整数是否为活体 C++ 对象指针，避免把 64 位打包句柄（如 0x100000045）误作指针解引用。"""
    if proc is None or val <= 0x10000 or (val & 7) != 0:
        return False
    # 打包句柄低 32 位为小整数 type_id（HOI4 已知对象 type_id 均 < 0x200），高 32 位为对象 id
    if (val >> 32) > 0 and (val & 0xFFFFFFFF) < 0x200:
        return False
    base = int(getattr(proc, "base", 0) or 0)
    try:
        vt = int(proc.u64(val))
    except (OSError, ValueError, TypeError, OverflowError):
        return False
    if base > 0 and vt != 0:
        return base <= vt < base + 0x10000000
    # 离线 FakeProc（未写入虚表，vt==0）按高位阈值兼容既有单测
    return (val >> 32) < 0x10000


def read_stdstring_safe(proc: Any, addr: int) -> str:
    """安全读取 MSVC `std::string`，读取失败时返回空串。"""
    try:
        val = proc.stdstring(addr)
        return val if isinstance(val, str) else ""
    except (OSError, ValueError, TypeError, OverflowError):
        return ""


def read_array_ptrs(proc: Any, obj_ptr: int, arr_off: int, *, limit: int = 2048) -> list:
    """按声明式 `PDXARRAY_DATA` / `PDXARRAY_SIZE` 安全读取 `CPdxArray<T*>` 指针数组。"""
    if not obj_ptr or proc is None:
        return []
    sc = load_scalars()
    data_off = int(sc.get("PDXARRAY_DATA", 0x00))
    size_off = int(sc.get("PDXARRAY_SIZE", 0x0C))
    try:
        cnt = int(proc.i32(int(obj_ptr) + int(arr_off) + size_off))
        data_ptr = int(proc.u64(int(obj_ptr) + int(arr_off) + data_off))
        if cnt <= 0 or cnt > limit or data_ptr < 0x10000:
            return []
        raw = proc.read(data_ptr, 8 * cnt)
        return list(struct.unpack(f"<{cnt}Q", raw))
    except (OSError, ValueError, TypeError, OverflowError, struct.error):
        return []
