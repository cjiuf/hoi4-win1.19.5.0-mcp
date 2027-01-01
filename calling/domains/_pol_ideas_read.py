# -*- coding: utf-8 -*-
"""内政理念只读、脚本变量、角色顾问槽位与引擎拒签记忆子 Mixin（拆分自 calling/domains/politics.py）。"""
from __future__ import annotations

import re
import struct
import sys

from ._shared import (
    CO_POLITICS,
    IDEA_NAME,
    PL_ACTIVE_IDEAS,
    PL_ALL_IDEAS,
    PL_PARTIES,
    _arr,
    _count,
    item_name as _shared_item_name,
)

# 德国 1.19 核心圈角色默认 token 集合（不占用常规 3/3 political_advisor 槽位）
_GER_INNER_CIRCLE_DEFAULTS = frozenset({
    "martin_bormann",
    "ger_hermann_goring",
    "todt",
    "fritz_todt",
    "joseph_goebbels",
    "heinrich_himmler",
    "albert_speer",
    "rudolf_hess",
})


def _item_name(p, addr):
    """动态透传门面模块上的 item_name，兼容测试 mock.patch('domains.politics.item_name')。"""
    for mod_name in ("domains.politics", "calling.domains.politics"):
        mod = sys.modules.get(mod_name)
        if mod is not None:
            fn = getattr(mod, "item_name", None)
            if fn is not None and fn is not _shared_item_name:
                return fn(p, addr)
    return _shared_item_name(p, addr)


def _decode_cvar_entry(p, raw, base_o, key_off, val_off, fixed):
    """解码 CVariables 哈希表单个槽位，无效桶返回 None，有效桶返回 (key_lower, float_val)。"""
    # +0x08..+0x27 为 MSVC std::string (len @ +0x10, cap @ +0x18)
    sz = struct.unpack_from("<Q", raw, base_o + key_off + 0x10)[0]
    scap = struct.unpack_from("<Q", raw, base_o + key_off + 0x18)[0]
    if not (1 <= sz <= scap <= 128):
        return None
    if scap < 16:
        s_bytes = raw[base_o + key_off : base_o + key_off + sz]
    else:
        s_ptr = struct.unpack_from("<Q", raw, base_o + key_off)[0]
        if not (0x10000 < s_ptr < 0x7F0000000000):
            return None
        s_bytes = p.try_read(s_ptr, sz)
        if not s_bytes or len(s_bytes) != sz:
            return None
    try:
        name = s_bytes.decode("ascii")
    except Exception:
        return None
    if not name or not all(32 < ord(ch) < 127 for ch in name):
        return None
    val_raw = struct.unpack_from("<q", raw, base_o + val_off)[0]
    return name.lower(), round(val_raw / fixed, 5)


class PoliticsIdeasReadMixin:
    """政治理念只读、脚本变量、角色型内阁顾问读取及引擎拒签会话缓存 Mixin。"""

    # 常见内阁角色槽位上限（HOI4 1.19 标准内阁布局）
    _ADVISOR_SLOT_MAX = {
        "political_advisor": 3,
        "high_command": 3,
        "army_chief": 1,
        "navy_chief": 1,
        "air_chief": 1,
        "theorist": 1,
    }

    def _idea_entries(self, tag=None, which="all"):
        """读取本国 CIdea 实例列表（含 key、实例指针与 +0xAA0 所属法案类别指针）。"""
        p = self.p
        c = self._c(tag)
        pol = p.u64(c.ptr + CO_POLITICS)
        off = PL_ALL_IDEAS if which == "all" else PL_ACTIVE_IDEAS
        out = []
        for i in _arr(p, pol, off):
            nm = _item_name(p, i + IDEA_NAME)
            if nm:
                out.append({"key": nm, "ptr": i, "category": p.u64(i + 0xAA0)})
        return out

    def country_variables(self, tag=None):
        """零注入读取本国 CVariables 脚本变量哈希表（返回 {var_lower: float_value}）。

        PE 1.19.5.0 实证（2026-12-06）：
          `cvar = *(CCountry + 0x218)`，哈希桶 `tbl = *(cvar + 0x18)`，容量 `mask + 1`，
          单桶步长 `0x30`：`+0x08` 为小写变量名 `std::string`，`+0x28` 为 `int64 fixed(1e5)`。
        """
        import offsets as _O

        p = getattr(self, "p", None)
        if p is None or not hasattr(p, "u64"):
            return {}
        try:
            c = self._c(tag)
            cvar = p.u64(c.ptr + getattr(_O, "CO_VARIABLES", 0x218))
            if not cvar or cvar < 0x10000:
                return {}
            tbl = p.u64(cvar + getattr(_O, "CVAR_TABLE", 0x18))
            mask = int(p.i32(cvar + getattr(_O, "CVAR_MASK", 0x24)) or 0)
            if not tbl or tbl < 0x10000 or not (0 < mask <= 65535):
                return {}
            stride = int(getattr(_O, "CVAR_STRIDE", 0x30))
            key_off = int(getattr(_O, "CVAR_KEY_OFF", 0x08))
            val_off = int(getattr(_O, "CVAR_VAL_OFF", 0x28))
            fixed = float(getattr(_O, "FIXED", 100000) or 100000)
            cap = mask + 1
            raw = p.read(tbl, cap * stride)
            out = {}
            for idx in range(cap):
                entry = _decode_cvar_entry(p, raw, idx * stride, key_off, val_off, fixed)
                if entry is not None:
                    out[entry[0]] = entry[1]
            return out
        except Exception:
            return {}

    def _read_raw_character_advisors(self, p, cc, offsets_mod):
        """从 CCountryCharacters+0x58 读取全部在职 CAdvisor* 原始行与按槽分组映射。"""
        arr_off = getattr(offsets_mod, "CC_ACTIVE_ADVISORS", 0x58)
        tok_off = getattr(offsets_mod, "ADV_TOKEN", 0x30)
        slot_off = getattr(offsets_mod, "ADV_SLOT", 0x80)
        char_off = getattr(offsets_mod, "ADV_CHARACTER", 0x10)
        rows = []
        by_slot = {}
        for adv in _arr(p, cc, arr_off):
            if not adv or adv < 0x10000:
                continue
            tok = _item_name(p, adv + tok_off) or ""
            sl = _item_name(p, adv + slot_off) or ""
            try:
                ch_ptr = int(p.u64(adv + char_off) or 0)
            except Exception:
                ch_ptr = 0
            if not tok and not sl:
                continue
            rows.append({
                "idea_token": tok,
                "slot": sl,
                "character_ptr": hex(ch_ptr) if ch_ptr else None,
                "ptr": hex(adv),
            })
            if sl:
                by_slot.setdefault(sl, []).append(tok)
        return rows, by_slot

    @staticmethod
    def _inner_circle_tokens(tag):
        """汇总德国 1.19 核心圈顾问 token/character 集合（不占用常规 3/3 政治顾问槽）。"""
        if str(tag or "").upper() != "GER":
            return set()
        tokens = set(_GER_INNER_CIRCLE_DEFAULTS)
        try:
            import advisors as _adv_ic
            for ar_ic in (_adv_ic.load_advisors("GER") or ()):
                if ar_ic.get("slot") != "political_advisor":
                    continue
                vb_ic = str(ar_ic.get("visible_block") or "").lower()
                if not re.search(r"\balways\s*=\s*no\b", vb_ic):
                    continue
                for fld in ("idea_token", "character"):
                    val = str(ar_ic.get(fld) or "").lower()
                    if val:
                        tokens.add(val)
        except Exception as _diag_e:
            import diag as _diag; _diag.warn('domains._pol_ideas_read._inner_circle_tokens', _diag_e)
        return tokens

    def _summarize_advisor_slots(self, by_slot, inner_circle_tokens):
        """按标准内阁槽位上限统计占用并隔离德国核心圈三人组。"""
        slots_summary = {}
        for sl_name, cap in self._ADVISOR_SLOT_MAX.items():
            members = list(by_slot.get(sl_name, []))
            ic_members = []
            if sl_name == "political_advisor" and inner_circle_tokens:
                reg_members = []
                for m_tok in members:
                    if str(m_tok).lower() in inner_circle_tokens:
                        ic_members.append(m_tok)
                    else:
                        reg_members.append(m_tok)
                members = reg_members
            entry_sl = {
                "used": len(members),
                "max": cap,
                "full": len(members) >= cap,
                "active": members,
            }
            if ic_members:
                entry_sl["inner_circle_active"] = ic_members
                entry_sl["inner_circle_isolated"] = True
            slots_summary[sl_name] = entry_sl
        for sl_name, members in by_slot.items():
            if sl_name not in slots_summary:
                slots_summary[sl_name] = {
                    "used": len(members),
                    "max": None,
                    "full": False,
                    "active": members,
                }
        return slots_summary

    def active_character_advisors(self, tag=None):
        """零注入读取当前已雇佣的角色型内阁顾问（CCountryCharacters + 0x58）。

        2026-12-06 (#6 根治): HOI4 1.19 中角色型顾问并不进入 CPoliticalStatus.active_ideas，
        而是保存在 CCountryCharacters + 0x58；2026-12-07 (P2 根治): 德国核心圈顾问隔离计槽。
        """
        import offsets as _O

        p = getattr(self, "p", None)
        if p is None or not hasattr(p, "u64"):
            return {"active": [], "slots": {}, "source": "unavailable"}
        try:
            c = self._c(tag)
            cc = p.u64(c.ptr + getattr(_O, "CO_CHARACTERS", 0xFF0))
            if not cc or cc < 0x10000:
                return {"active": [], "slots": {}, "source": "unavailable"}
            rows, by_slot = self._read_raw_character_advisors(p, cc, _O)
            inner_circle = self._inner_circle_tokens(c.tag)
            slots_summary = self._summarize_advisor_slots(by_slot, inner_circle)
            return {"active": rows, "slots": slots_summary, "source": "memory_zero_inject"}
        except Exception:
            return {"active": [], "slots": {}, "source": "unavailable"}

    def politics(self, tag=None):
        """读取国家政治点数、执政党支持率、执政意识形态与当前生效理念摘要。"""
        p = self.p
        c = self._c(tag)
        pol = p.u64(c.ptr + CO_POLITICS)
        active = self._idea_entries(tag, "active")
        ruling_ideo = None
        try:
            import legality as _leg
            ruling_ideo = _leg.ruling_ideology(self, c.tag)
        except Exception:
            ruling_ideo = None
        return {
            "political_power": c.political_power,
            "ruling_party_popularity": c.ruling_party_popularity,
            "ruling_ideology": ruling_ideo,
            "active_ideas": [a["key"] for a in active],
            "active_idea_ptrs": active,
            "available_idea_count": _count(p, pol, PL_ALL_IDEAS),
            "party_count": _count(p, pol, PL_PARTIES),
        }

    def available_ideas(self, tag=None, filter_text=""):
        """按关键字过滤本国全部 CIdea 实例列表。"""
        out = []
        for e in self._idea_entries(tag, "all"):
            if not filter_text or filter_text.lower() in e["key"].lower():
                out.append(e)
        return out

    def _rejected_session_key(self, tag=None):
        """生成 `(pid, TAG)` 会话键与当前游戏日号，用于会话级记忆已被 CanExecute 拒绝的法案/顾问与满槽。"""
        pid = getattr(getattr(self, "p", None), "pid", None)
        my_tag = str(tag or "").upper()
        day_b = None
        try:
            d = self.date()
            if isinstance(d, dict) and d.get("raw") is not None:
                day_b = int(d["raw"]) // 24
        except Exception:
            day_b = None
        return (pid, my_tag), day_b

    def _record_engine_rejected_idea(self, key, tag=None, *, ttl_days=30, ws=None, at_war=None, slot=None):
        """记录被引擎 CanExecute 明确拒绝的法案/顾问键（会话级 30 天内有效，状态改善自动失效）。"""
        if not key:
            return
        skey, day_b = self._rejected_session_key(tag)
        cache = getattr(self, "_engine_rejected_ideas", None)
        if cache is None:
            cache = self._engine_rejected_ideas = {}
        if len(cache) > 16:
            for old_k in list(cache.keys())[:-8]:
                cache.pop(old_k, None)
        bucket = cache.setdefault(skey, {})
        bucket[str(key).lower()] = {
            "day": day_b,
            "ttl": int(ttl_days),
            "ws": round(float(ws), 2) if ws is not None else None,
            "at_war": bool(at_war) if at_war is not None else None,
            "slot": str(slot).lower() if slot else None,
        }

    def _record_engine_slot_full(self, slot, tag=None, *, active_fp=None, ttl_days=30):
        """当无额外未核验门控且 PP 足够的顾问被 CanExecute 拒绝时，标记该槽位在当前内阁指纹下已实质满槽。"""
        if not slot:
            return
        skey, day_b = self._rejected_session_key(tag)
        scache = getattr(self, "_engine_full_slots", None)
        if scache is None:
            scache = self._engine_full_slots = {}
        scache.setdefault(skey, {})[str(slot).lower()] = {
            "day": day_b,
            "ttl": int(ttl_days),
            "active_fp": tuple(sorted(active_fp)) if active_fp is not None else None,
        }

    def _is_engine_slot_full(self, slot, tag=None, *, active_fp=None):
        """判断指定顾问槽位是否在当前会话及当前内阁指纹下已被引擎判满。"""
        if not slot:
            return False
        scache = getattr(self, "_engine_full_slots", None)
        if not scache:
            return False
        skey, day_b = self._rejected_session_key(tag)
        rec = (scache.get(skey) or {}).get(str(slot).lower())
        if not rec:
            return False
        if day_b is not None and rec.get("day") is not None:
            if day_b < rec["day"] or (day_b - rec["day"]) > int(rec.get("ttl") or 30):
                return False
        saved_fp = rec.get("active_fp")
        if saved_fp is not None and active_fp is not None:
            if tuple(sorted(active_fp)) != saved_fp:
                return False
        return True

    def _is_engine_rejected_today(self, *keys, tag=None, ws=None, at_war=None):
        """判断给定法案/顾问键是否处于会话级引擎拒签有效期内（战支显著提升或转入战争时自动失效）。"""
        cache = getattr(self, "_engine_rejected_ideas", None)
        if not cache:
            return False
        skey, day_b = self._rejected_session_key(tag)
        bucket = cache.get(skey)
        if not bucket:
            return False
        for k in keys:
            if not k:
                continue
            rec = bucket.get(str(k).lower())
            if not rec:
                continue
            if day_b is not None and rec.get("day") is not None:
                if day_b < rec["day"] or (day_b - rec["day"]) > int(rec.get("ttl") or 30):
                    continue
            # 若战支显著上升（>= +0.05）或从未开战转为开战，自动失效允许重评
            if ws is not None and rec.get("ws") is not None and float(ws) >= float(rec["ws"]) + 0.05:
                continue
            if at_war is not None and rec.get("at_war") is False and bool(at_war) is True:
                continue
            return True
        return False


__all__ = ["PoliticsIdeasReadMixin"]
