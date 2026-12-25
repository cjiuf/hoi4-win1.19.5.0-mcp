# -*- coding: utf-8 -*-
"""国家基础统计、世界紧张度与原生/动态脚本变量读取领域 Mixin。"""
from __future__ import annotations

import struct
import sys

import offsets as O

from ._shared import (
    BG_LEVEL,
    BG_TYPE_ID,
    CO_ARMIES,
    CO_COMMAND_POWER,
    CO_OWNED_STATES,
    CO_STATES,
    ST_BUILDINGS,
    _arr,
)
from ._sv_native import read_native_var
from ._sv_script import (
    build_country_stats_fallback,
    build_missing_var_result,
    build_native_var_result,
    collect_trigger_stats,
    lookup_pe_label,
    try_console_variable,
    walk_pe_var_registry,
)

__all__ = [
    "StatsVarsMixin",
    "BG_LEVEL",
    "BG_TYPE_ID",
    "CO_ARMIES",
    "CO_COMMAND_POWER",
    "CO_OWNED_STATES",
    "CO_STATES",
    "ST_BUILDINGS",
]


class StatsVarsMixin:
    """国家基础统计、世界紧张度与原生/动态脚本变量读取领域 Mixin。"""

    PE_VAR_LABEL = O.PE_VAR_LABEL
    PE_VAR_REGISTRY = O.PE_VAR_REGISTRY

    #: 严禁通过控制台 `get_var` 求值的变量名：在对应子系统外求值会触发引擎断言退出
    #: （如无活跃和会时调用 pc_total_score 会导致 hoi4.exe 崩溃，见 KNOWN_ISSUES #6）。
    CONSOLE_DENY = ("pc_total_score", "pc_current_score")

    # 注册表中具备国家作用域原生内存读取器的小写变量名列表
    NATIVE_VARS = (
        "political_power", "manpower", "manpower_k", "fuel", "fuel_k",
        "stability", "num_owned_states", "num_controlled_states",
        "num_core_states", "num_divisions",
        "num_of_civilian_factories", "num_of_military_factories",
        "num_of_naval_factories", "num_of_factories", "num_of_nukes",
        "num_armies", "num_researched_technologies", "amount_research_slots",
        "max_manpower", "max_available_manpower", "num_faction_members",
        "num_of_available_civilian_factories",
        "num_of_civilian_factories_available_for_projects",
        "num_of_available_military_factories",
        "num_of_available_naval_factories",
        "num_deployed_planes", "num_ships", "num_equipment",
        "num_of_owned_factories", "num_of_controlled_factories",
        "num_battalions",
        "fuel_ratio", "max_fuel_k", "original_research_slots",
        "highest_party_popularity",
        "political_power_daily", "command_power_daily",
        "command_power", "army_experience", "navy_experience",
        "air_experience", "num_subjects", "num_equipment_in_armies",
        "num_equipment_in_armies_k", "num_occupied_states",
        "num_of_civilian_factories_in_cores",
        "num_of_military_factories_in_cores",
        "num_of_naval_factories_in_cores",
    )

    def _scope_call(self, fn, tag=None, extra_this=True, signed=True):
        """调用游戏国家作用域 getter：f(this, scope) -> int64。"""
        c = self._c(tag)
        p = self.p

        def w(scr):
            p.write(scr, b"\0" * 0x400)
            p.write(scr + 0x208, struct.pack("<i", c.tag_id))  # scope = scr+0x200
            return (scr, scr + 0x200)

        import api
        # 仅放行在当前二进制版本上已重新验证并加入 api.SCOPE_CALL_ALLOW 的地址，
        # 避免误调用 1.19.2 过期地址越界触发游戏崩溃。
        if fn not in api.SCOPE_CALL_ALLOW:
            raise api.CallError(
                "Refusing unverified 1.19.2 country-scope address %#x in 1.19.4.1" % fn
            )
        return self.call(fn, scratch_writer=w, signed=signed)

    def country_stats(self, tag=None, raw=False):
        """读取国家统计信息：优先走白名单触发器，禁用或为空时回退纯内存路径。"""
        import api
        allow = getattr(api, "SCOPE_CALL_ALLOW", None) or ()
        # 当 api.SCOPE_CALL_ALLOW 为空（如 Windows 1.19.5.0 PE 禁用 1.19.2 触发器地址）时，
        # 直接短路跳过 stats.build()、`with self:` 锁附着与无效循环。
        out = collect_trigger_stats(self, tag, raw, allow) if allow else {}
        if not out:
            return build_country_stats_fallback(self, tag, arr_fn=_arr)
        return out

    def _pe_var_buf(self):
        """惰性申请并缓存供 PE 本地化标签查询复用的临时缓冲区。"""
        buf = getattr(self, "_var_buf", None)
        if buf:
            return buf
        buf = self.malloc(0x400)
        self.p.write(buf, b"\0" * 0x400)
        self._var_buf = buf
        return buf

    def _pe_dynamic_label(self, name):
        """查询 `name` 对应的本地化文本（本地化查表，并非权威变量注册表）。"""
        buf = self._pe_var_buf()
        # 每次清零头部以维持 std::string SSO 布局，写入 UTF-8 键名后调用查表函数
        self.p.write(buf, b"\0" * 0x40)
        self.p.write(buf + 0x100, name.encode("utf-8") + b"\0")
        self.call(
            self.p.base + self.PE_VAR_LABEL,
            (buf, buf + 0x100, 0, 0),
            absolute=True,
            force=True,
        )
        return self.p.stdstring(buf)

    def _msvc_string(self, addr, maxlen=64):
        """从给定地址读取 MSVC std::string；布局异常或超长时返回 None。"""
        p = self.p
        raw = p.try_read(addr, 0x20)
        if not raw:
            return None
        size = struct.unpack_from("<Q", raw, 0x10)[0]
        cap = struct.unpack_from("<Q", raw, 0x18)[0]
        if size > maxlen or cap < size:
            return None
        ptr = addr if cap <= 0xF else struct.unpack_from("<Q", raw, 0)[0]
        data = p.try_read(ptr, size)
        if not data:
            return None
        return data.decode("utf-8", "replace")

    def _pe_var_names(self):
        """从 PE_VAR_REGISTRY 遍历权威动态变量名列表，并按进程 PID 缓存。"""
        pid = getattr(self.p, "pid", None)
        hit = getattr(self, "_var_names_cache", None)
        if hit and hit[0] == pid:
            return hit[1]
        try:
            names = walk_pe_var_registry(self)
        except Exception:
            names = []
        self._var_names_cache = (pid, names)
        return names

    def world_tension(self):
        """零注入读取实时世界紧张度（0.0..1.0），无活内存时返回 None。

        2026-12-07 PE 1.19.5.0 静态反汇编实证（`CGameState::GetWorldTension` @ `0x1F1FB0`）：
          `wt = *(CGameState + 0x6B0)`（`CWorldThreat*`，经 `0x1DD900` 解引用）
          `tension = i64(wt + 0x08) / 100000.0`（`int64 fixed(1e5)`，非 float！）。
        配合 `WAR_SUPPORT_TENSION_IMPACT = 0.4`（`0x74201B`），根除战争支持度 `-1% ~ -2%` 漂移。
        """
        p = getattr(self, "p", None)
        gs = getattr(self, "gamestate", None)
        wt_off = getattr(O, "GS_WORLD_THREAT", None)
        val_off = getattr(O, "WT_TENSION", None)
        if p is None or not gs or wt_off is None or val_off is None or not hasattr(p, "u64"):
            return None
        try:
            wt = p.u64(int(gs) + int(wt_off))
            if not wt or wt < 0x10000:
                return None
            raw = p.i64(int(wt) + int(val_off))
            val = raw / float(O.FIXED)
            if 0.0 <= val <= 1.05:
                return round(max(0.0, min(1.0, val)), 6)
        except Exception:
            return None
        return None

    def _native_var(self, name, c):
        """原生读取已映射的国家作用域动态变量；大小写不敏感。"""
        return read_native_var(self, name, c, arr_fn=_arr)

    def dynamic_variables(self):
        """列出引擎静态注册表中的全部动态变量名（仅支持 Windows PE 构建）。"""
        if sys.platform != "win32":
            return {
                "ok": False,
                "error": "the registry walk is implemented for the PE build only",
            }
        names = self._pe_var_names()
        if not names:
            return {
                "ok": False,
                "error": "registry at %#x unreadable" % self.PE_VAR_REGISTRY,
            }
        return {
            "ok": True,
            "count": len(names),
            "names": sorted(names),
            "native": sorted(self.NATIVE_VARS),
            "source": "static registry RVA %#x" % self.PE_VAR_REGISTRY,
            "note": (
                "authoritative: this is the same list the game writes into "
                "documentation/dynamic_variables_documentation.md"
            ),
        }

    def _console_var(self, name):
        """经开发者控制台 `get_var` 求值动态变量（显式 opt-in 路径）。"""
        try:
            msg = (self.console("get_var " + name).to_dict() or {}).get("message") or ""
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": repr(e)}
        text = msg.strip()
        eq = text.split("=", 1)
        if len(eq) != 2:
            return {"ok": False, "raw": text, "error": "unexpected get_var output"}
        payload = eq[1].strip()
        if payload.endswith(")") and "(" in payload:
            return {
                "ok": False,
                "raw": text,
                "error": (
                    "get_var could not resolve this name and echoed the "
                    "current UI scope instead of a value"
                ),
            }
        try:
            return {
                "ok": True,
                "value": float(payload),
                "raw": text,
                "source": "console-get_var",
            }
        except ValueError:
            return {"ok": False, "raw": text, "error": "non-numeric get_var output"}

    def script_variable(self, name: str, tag=None, via="native"):
        """读取国家作用域动态变量（如 'ARMY_EXPERIENCE'），支持原生内存与控制台路径。"""
        if sys.platform != "win32":
            raise NotImplementedError("script_variable requires Windows PE 1.19.5.0")
        c = self._c(tag)
        key = (name or "").strip()
        low = key.lower()
        names = self._pe_var_names()
        # 形如 `num_equipment_in_armies@infantry_equipment` 的参数化变量需取 @ 之前的基础名校验注册表
        base_low = low.split("@", 1)[0]
        known = base_low in names if names else None
        label, label_error = lookup_pe_label(self, key)
        v = self._native_var(key, c)
        console_try = None
        if via == "console":
            console_res, console_try = try_console_variable(
                self, key, low, known, label, names, v,
            )
            if console_res is not None:
                return console_res
        if v is not None:
            return build_native_var_result(key, v, known, label, names)
        return build_missing_var_result(
            self, key, low, known, label, label_error, names, console_try,
        )
