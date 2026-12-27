# -*- coding: utf-8 -*-
"""建筑类型缓存加载与州建筑/占领详情只读查询子 Mixin（拆分自 economy_build.py）。"""
from __future__ import annotations

import os
import struct
import sys

import offsets as O

from ._shared import (
    BG_LEVEL,
    BG_TYPE_ID,
    BT_ID,
    BT_KEY,
    BT_NAME,
    CO_STATES,
    REPO_ROOT,
    ST_BUILDINGS,
    ST_COMPLIANCE,
    ST_ID,
    ST_PROVINCES,
    ST_RESISTANCE,
    ST_RESISTANCE_ACTIVE,
    ST_RESISTANCE_TARGET,
    _arr,
    _count,
    item_name,
)

# 工业槽位加成科技前缀与对应 1~5 级科技名后缀
_INDUSTRY_TECH_PREFIXES = ("concentrated_industry", "dispersed_industry")
_INDUSTRY_TECH_SUFFIXES = ("", "2", "3", "4", "5")


def _merge_extra_building_types(bykey, byid):
    """补齐数据库未收录的扩展建筑类型 ID（如 Windows 上的 infrastructure）。"""
    for bid, key in getattr(O, "BT_EXTRA", {}).items():
        bykey.setdefault(key, {"id": bid, "name": key, "ptr": 0, "province_level": True})
        byid[bid] = key


def _decode_cached_buildings(cached):
    """将磁盘缓存的建筑类型字典解码为 (bykey, byid) 双索引。"""
    bykey, byid = {}, {}
    for bid, val in cached.items():
        key, plev = val if isinstance(val, tuple) else (val, False)
        bykey[key] = {"id": int(bid), "name": key, "ptr": 0, "province_level": bool(plev)}
        byid[int(bid)] = key
    _merge_extra_building_types(bykey, byid)
    return bykey, byid


def _scan_win_building_templates(game, p):
    """Windows PE 1.19.5.0 无 RTTI 单例时，通过虚表扫描全部 CBuildingTemplate 实例。"""
    # PE 1.19.5.0: CBuildingDatabase 无 RTTI 可见单例；55 个 CBuildingTemplate
    # 对象按虚表扫描，id 位于 +0x08，脚本键（MSVC std::string）位于 +0x270。
    bykey, byid = {}, {}
    for t in game.win_scan_class("CBuildingTemplate"):
        key = item_name(p, t + BT_KEY)
        if not key:
            continue
        bid = p.i32(t + BT_ID)
        bykey[key] = {
            "id": bid,
            "name": key,
            "ptr": t,
            "province_level": p.i32(t + 0x294) > 0,
        }
        byid[bid] = key
    _merge_extra_building_types(bykey, byid)
    return bykey, byid


def _read_db_building_templates(p, db):
    """从 CBuildingDatabase 单例数组读取建筑模板表。"""
    bykey, byid = {}, {}
    for t in _arr(p, db, O.BLD_DB_ITEMS):
        key = item_name(p, t + BT_KEY)
        if not key:
            continue
        bid = p.i32(t + BT_ID)
        name = item_name(p, t + BT_NAME) if BT_NAME else None
        bykey[key] = {
            "id": bid,
            "name": name or key,
            "ptr": t,
            "province_level": p.i32(t + 0x294) > 0,
        }
        byid[bid] = key
    _merge_extra_building_types(bykey, byid)
    return bykey, byid


def _find_state_in_country(p, country_obj, state_id):
    """在指定国家的 CO_STATES 数组中查找 state_id 对应的 CState 指针。"""
    for s in _arr(p, country_obj.ptr, CO_STATES):
        if p.i32(s + ST_ID) == state_id:
            return s
    return None


def _resolve_state_owner(game, p, state_id, req_tag):
    """按目标国家优先、全局国家回退的顺序定位 CState 指针与真实所属 tag。"""
    # 2026-11-23 (复测 6 P2-1): 传了 tag 时先查该国 CO_STATES；找不到时自动回退全局
    # 遍历所有国家，避免查傀儡/占领/他国州（如 state 9 归属 RKH）直接抛裸 KeyError。
    if req_tag:
        try:
            co = game._c(req_tag)
            found = _find_state_in_country(p, co, state_id)
            if found is not None:
                return found, co.tag
        except Exception:
            found = None
    try:
        for c in game.countries():
            found = _find_state_in_country(p, c, state_id)
            if found is not None:
                return found, c.tag
    except Exception:
        return None, None
    return None, None


def _read_state_buildings(p, state_ptr, bld_by_id):
    """读取单个州的建筑等级映射表 {building_key: level}。"""
    blds = {}
    for b in _arr(p, state_ptr, ST_BUILDINGS):
        nm = bld_by_id.get(p.i32(b + BG_TYPE_ID))
        if nm:
            blds[nm] = struct.unpack("<h", p.read(b + BG_LEVEL, 2))[0]
    return blds


def _read_state_cores(game, p, state_ptr):
    """在 Windows 上读取 CState + 0xB0 的真实核心国家 tag 列表。"""
    if sys.platform != "win32":
        return None
    try:
        cd = p.u64(state_ptr + 0xB0)
        cn = p.i32(state_ptr + 0xBC)
        if cd and 0 < cn <= 128:
            import combat as _cb_sd
            id2tag = _cb_sd._country_id_map(game)
            vals = struct.unpack("<%di" % cn, p.read(cd, 4 * cn))
            return [id2tag.get(v, str(v)) for v in vals]
        if cn == 0:
            return []
    except Exception:
        return None
    return None


def _read_state_occupation(p, state_ptr, is_core):
    """读取内联 CResistance（CState+0x268）中的抵抗度、顺从度、抵抗目标与激活状态。"""
    active = None
    if ST_RESISTANCE_ACTIVE:
        try:
            active = bool(p.read(state_ptr + ST_RESISTANCE_ACTIVE, 1)[0])
        except OSError:
            active = None
    if is_core is True and active is False:
        return None, None, None, active
    res_val = round(p.i64(state_ptr + ST_RESISTANCE) / O.FIXED, 3) if ST_RESISTANCE else None
    comp_val = round(p.i64(state_ptr + ST_COMPLIANCE) / O.FIXED, 3) if ST_COMPLIANCE else None
    tgt_val = round(p.i64(state_ptr + ST_RESISTANCE_TARGET) / O.FIXED, 3) if ST_RESISTANCE_TARGET else None
    return res_val, comp_val, tgt_val, active


def _format_occupation_note(is_core, owner_tag, cores):
    """按 is_core_of_owner 精确生成占领/核心说明，绝不把非核心占领州误报为核心州。"""
    if is_core is True:
        return (
            "null = no occupation data: this is a CORE state of the country "
            "that owns it. resistance/compliance only exist for non-core "
            "occupied territory."
        )
    if is_core is False:
        return (
            "null = resistance/compliance memory offsets are not available on this build; "
            "this is a NON-CORE occupied state (owner=%s, cores=%s), NOT a core state."
            % (owner_tag, cores)
        )
    return (
        "null = occupation data unavailable (resistance/compliance offsets are not "
        "available on this build or core list could not be read)."
    )


def _max_industry_tech_level(researched_set):
    """根据已研集中/分散工业科技（1~5 级）计算最高工业槽位科技等级。"""
    ind_lv = 0
    for pref in _INDUSTRY_TECH_PREFIXES:
        lv = 0
        for idx, suf in enumerate(_INDUSTRY_TECH_SUFFIXES, 1):
            if (pref + suf) in researched_set:
                lv = idx
        ind_lv = max(ind_lv, lv)
    return ind_lv


def _resolve_slot_bonus(game, target_tag):
    """读取国家建筑槽位倍率加成；Windows modifiers 缺失时按已研工业科技零注入估算。"""
    bonus = None
    try:
        bonus = (game._c(target_tag).modifiers() or {}).get("global_building_slots_factor")
    except Exception:
        bonus = None
    if bonus is not None or not hasattr(game, "researched"):
        return bonus
    # 2026-12-06: Windows 上 modifiers() 无 global_building_slots_factor 时，
    # 零注入按已研集中/分散工业科技（1~5 级，每级 +20% 州建筑槽）估算加成，
    # 避免如 Hannover 等高工业州误报 slots_free 为负。
    try:
        res_techs = set(game.researched(target_tag) or ())
        ind_lv = _max_industry_tech_level(res_techs)
        return round(ind_lv * 0.20, 2) if ind_lv > 0 else None
    except Exception:
        return None


def _attach_state_meta(game, state_id, blds, target_tag, res):
    """从游戏静态数据文件补充州名、分类与可用建筑槽信息。"""
    # 2026-11-21 (P1-6): 结合 history/states、common/state_category、common/buildings
    # 补全州名与可建造空槽（参见 calling/statemeta.py）。
    try:
        import statemeta
        bonus = _resolve_slot_bonus(game, target_tag)
        res.update(statemeta.state_meta(state_id, blds, bonus))
    except Exception as exc:
        res["state_meta_error"] = repr(exc)


class EconomyBuildStatesMixin:
    """建筑类型表加载、州列表与州建筑/占领详情只读查询子 Mixin。"""

    def _bld_cache_path(self):
        root = REPO_ROOT
        return os.path.join(root, "research", "windows", "blddb_win.pkl")

    def _bld_cache_load(self):
        """从磁盘缓存读取 {id: (key, province_level)}，未命中或损坏时返回 None。

        2026-11-21 (P1-3): 55 条建筑模板不可变，但实时扫描 `CBuildingTemplate`
        或构建完整 ObjectIndex 耗时极高，因此与 `eqtypes_win.pkl` 一致落盘缓存。
        """
        import safe_cache
        try:
            path = self._bld_cache_path()
            if safe_cache.exists(path):
                d = safe_cache.load(path)
                if isinstance(d, dict) and len(d) > 10:
                    return d
        except (safe_cache.UnsafePickleError, safe_cache.CacheIntegrityError):
            raise
        except Exception:
            return None
        return None

    def _bld_cache_save(self, byid, bykey):
        """将建筑类型 ID/键与省级标记持久化写入磁盘缓存。"""
        import safe_cache
        try:
            d = {
                int(bid): (key, bool(bykey.get(key, {}).get("province_level")))
                for bid, key in byid.items()
            }
            safe_cache.save(self._bld_cache_path(), d, fmt="json")
        except Exception:
            return None

    def _load_buildings(self):
        """懒加载建筑模板索引 `_bld_by_key` 与 `_bld_by_id`。"""
        if getattr(self, "_bld_by_key", None) is not None:
            return
        p = self.p
        if sys.platform == "win32":
            cached = self._bld_cache_load()
            if cached:
                self._bld_by_key, self._bld_by_id = _decode_cached_buildings(cached)
                return
        db = self.oi.singleton("CBuildingDatabase")
        if not db:
            self._oi = None
            db = self.oi.singleton("CBuildingDatabase")
        if not db and sys.platform == "win32":
            bykey, byid = _scan_win_building_templates(self, p)
            if len(byid) > 10:
                self._bld_cache_save(byid, bykey)
            self._bld_by_key, self._bld_by_id = bykey, byid
            return
        if not db:
            self._bld_by_key = None
            self._bld_by_id = {}
            self._oi = None
            return
        self._bld_by_key, self._bld_by_id = _read_db_building_templates(p, db)

    def building_types(self):
        """返回按脚本键排序的建筑类型字典。"""
        self._load_buildings()
        return {
            k: {"id": v["id"], "name": v["name"], "province_level": v["province_level"]}
            for k, v in sorted(self._bld_by_key.items())
        }

    def states(self, tag=None):
        """列出指定国家当前拥有的州 ID 与 CState 指针列表。"""
        p = self.p
        return [
            {"id": p.i32(s + ST_ID), "ptr": s}
            for s in _arr(p, self._c(tag).ptr, CO_STATES)
        ]

    def state_detail(self, state_id: int, tag=None):
        """读取单个州的建筑等级、核心/占领状态与可用建筑槽详情。"""
        p = self.p
        self._load_buildings()
        req_tag = str(tag).upper() if tag else None
        s, owner_tag = _resolve_state_owner(self, p, state_id, req_tag)
        if s is None:
            return {
                "ok": False,
                "error": "state not found: %s" % state_id,
                "state": int(state_id),
                "requested_tag": req_tag,
            }
        blds = _read_state_buildings(p, s, self._bld_by_id)
        cores = _read_state_cores(self, p, s)
        is_core = bool(owner_tag in cores) if (cores is not None and owner_tag) else None
        resistance, compliance, resistance_target, resistance_active = _read_state_occupation(
            p, s, is_core
        )
        res = {
            "ok": True,
            "id": state_id,
            "owner": owner_tag,
            "ptr": hex(s),
            "buildings": blds,
            "provinces": _count(p, s, ST_PROVINCES),
            "cores": cores,
            "is_core_of_owner": is_core,
            "resistance": resistance,
            "compliance": compliance,
            "resistance_target": resistance_target,
            "resistance_active": resistance_active,
            "building_status_ptr": hex(s + 0x120),
        }
        if req_tag and owner_tag and req_tag != str(owner_tag).upper():
            res["requested_tag"] = req_tag
            res["owner_note"] = (
                "state %s is owned/controlled by %s, not %s (resolved via global fallback)"
                % (state_id, owner_tag, req_tag)
            )
        if res.get("resistance") is None and res.get("compliance") is None:
            res["occupation_note"] = _format_occupation_note(is_core, owner_tag, cores)
        elif is_core is False:
            res["occupation_note"] = (
                "NON-CORE occupied state (owner=%s, cores=%s); "
                "resistance/compliance read from inline CResistance (CState+0x268)."
                % (owner_tag, cores)
            )
        _attach_state_meta(self, state_id, blds, owner_tag or tag, res)
        return res

    def states_detail(self, tag=None, limit=40):
        """批量读取指定国家前 limit 个州的详情列表，跳过异常州。"""
        out = []
        for s in self.states(tag)[:limit]:
            try:
                detail = self.state_detail(s["id"], tag)
            except Exception:
                continue
            out.append(detail)
        return out
