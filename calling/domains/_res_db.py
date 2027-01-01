# -*- coding: utf-8 -*-
"""科技库缓存加载、DLC 启用状态推断与科技基础属性读取 Mixin。"""
from __future__ import annotations

import os
import struct
import sys

import offsets as O
import session_state as _SS

from ._shared import (
    CALLING_DIR,
    CO_TECH_STATUS,
    TE_ID,
    TE_PROGRESS,
    TE_TEMPLATE,
    TT_RESEARCH_COST,
    _arr,
    item_name,
)

# 2026-12-06: Gotterdammerung (GTD) DLC 专属德国国策标识集
_GTD_FOCUSES = frozenset({
    "GER_fuhrerprinzip",
    "GER_prioritize_economic_growth",
    "GER_form_organization_todt",
    "GER_remilitarize_the_rhineland",
    "GER_oppose_hitler_ww",
    "GER_revive_the_kaiserreich_ww",
})

# 抽查全局 DLC 状态时使用的常见大国标签
_MAJOR_DLC_PROBE_TAGS = ("GER", "ENG", "FRA", "SOV", "USA", "ITA", "JAP")
_MAJOR_FOLDER_PROBE_TAGS = ("GER", "ENG", "USA", "FRA", "SOV", "ITA", "JAP")


def _probe_intel_agency_ptrs(g, tag):
    """零注入检查本国或大国 CCountry+CO_INTELLIGENCE_AGENCY 是否存在有效情报机构指针。"""
    p = getattr(g, "p", None)
    ag_off = getattr(O, "CO_INTELLIGENCE_AGENCY", None)
    if p is None or ag_off is None or not hasattr(p, "u64"):
        return False
    check_tags = []
    try:
        check_tags.append(g._c(tag).tag)
    except (OSError, KeyError, AttributeError, TypeError, ValueError, RuntimeError):
        check_tags = []
    for mt in _MAJOR_DLC_PROBE_TAGS:
        if mt not in check_tags:
            check_tags.append(mt)
    for ct in check_tags:
        try:
            co = g._c(ct)
            ag_ptr = p.u64(co.ptr + ag_off)
            if ag_ptr and ag_ptr > 0x10000:
                return True
        except Exception:
            continue
    return False


def _count_folder_pair(defs, left_fs, right_fs, tech_set):
    """统计已研科技集合命中一对互斥科技树左右两侧 folder 的数量。"""
    lc = sum(1 for tk in tech_set if (defs.get(tk) or {}).get("folder") in left_fs)
    rc = sum(1 for tk in tech_set if (defs.get(tk) or {}).get("folder") in right_fs)
    return lc, rc


def _resolve_mutex_pairs(defs, pairs, tech_set, inactive):
    """根据已研科技样本判定未激活侧并写入 inactive，返回仍待决的互斥组列表。"""
    still = []
    for left_fs, right_fs in pairs:
        lc, rc = _count_folder_pair(defs, left_fs, right_fs, tech_set)
        if lc > 0 and rc == 0:
            inactive.update(right_fs)
        elif rc > 0 and lc == 0:
            inactive.update(left_fs)
        else:
            still.append((left_fs, right_fs))
    return still


def _wait_tech_template_scan(g, wait_s):
    """阻塞等待后台 CTechnologyTemplate 虚表扫描落地，冷扫意外退出时主动间隔重扫。"""
    import time as _time

    deadline = _time.time() + float(wait_s)
    pid = getattr(getattr(g, "p", None), "pid", None)
    run_key = (pid, "CTechnologyTemplate")
    last_retry = 0.0
    while _time.time() < deadline and g._win_vt_cache("CTechnologyTemplate") is None:
        running = getattr(type(g), "_VT_SCAN_RUNNING", set())
        # 2026-11-23 (C-2): 若后台冷扫因刚重启/加载中扫出空表已退出，
        # 主动间隔重扫，绝不傻等到超时或永久死锁在空科技库！
        if run_key not in running and (_time.time() - last_retry) >= 2.5:
            last_retry = _time.time()
            try:
                g.win_scan_class("CTechnologyTemplate", use_cache=False)
            except (OSError, RuntimeError, AttributeError, TypeError, ValueError) as _se:
                import diag as _diag
                _diag.warn("res_db.wait_tech_scan", _se)
            if g._win_vt_cache("CTechnologyTemplate") is not None:
                break
        _time.sleep(0.5)


def _index_tech_templates(g, p, tmpl):
    """从 CTechnologyTemplate 指针集合构建 (name -> tmpl_ptr, live_id -> name) 映射。"""
    byname, byid, id2name = {}, {}, {}
    for h in tmpl:
        try:
            nm = item_name(p, h + 0x10)
        except Exception:
            continue
        if not nm or not (1 < len(nm) < 60) or nm in byname:
            continue
        if not all(32 < ord(ch) < 127 for ch in nm):
            continue
        i38 = p.i32(h + 0x38)
        if not (1 <= i38 <= 4096):
            continue  # 非真实科技模板对象
        byname[nm] = h
        id2name.setdefault(p.i32(h + 0x3C), nm)
    # _tech_by_id 以活 CTechnology+0x08 (== template +0x3C) 为键，供 research_slots 命名槽内科技
    # 兼容 observe 旁观者模式（无人类玩家国时回退到首个存活国家，所有国家共用同一套科技 ID 映射）
    sample_co = None
    try:
        sample_co = g._c(None)
    except (RuntimeError, ValueError, KeyError):
        for fallback_tag in ("GER", "SOV", "USA", "ENG", "FRA", "ITA", "JAP"):
            try:
                sample_co = g._c(fallback_tag)
                if sample_co and getattr(sample_co, "ptr", 0):
                    break
            except (RuntimeError, ValueError, KeyError):
                continue
    ts = p.u64(sample_co.ptr + CO_TECH_STATUS) if (sample_co and getattr(sample_co, "ptr", 0)) else 0
    for t in (_arr(p, ts, 0x88) if ts else []):
        k = p.i32(t + 0x08)
        nm = id2name.get(k)
        if nm:
            byid[k] = nm
    return byname, byid


def _read_template_cost_days(g, tech_name, tech_obj, base_cost):
    """从科技模板指针（或冷启动回落 tech_obj + TE_TEMPLATE）读取基础科研天数。"""
    t = (g._tech_by_name or {}).get(tech_name) if tech_name else None
    if not t and tech_obj and TE_TEMPLATE is not None:
        try:
            p = getattr(g, "p", None)
            if p is not None and hasattr(p, "u64"):
                cand_t = int(p.u64(int(tech_obj) + TE_TEMPLATE) or 0)
                if 0x10000 < cand_t < 0x7F0000000000:
                    t = cand_t
        except Exception:
            t = None
    if not t:
        return None
    try:
        raw = g.p.i32(t + TT_RESEARCH_COST)
        if 0 < raw < 100000 * 1000:
            return round((raw / 100000.0) * base_cost, 1)
    except (OSError, struct.error, KeyError, AttributeError, TypeError, ValueError, RuntimeError):
        return None
    return None


def _static_tech_cost_days(td_mod, tech_name, base_cost):
    """冷启动兜底：从静态 techdata.load() 读取预解析的基础科研天数。"""
    if not tech_name or td_mod is None:
        return None
    try:
        defs = td_mod.load() or {}
        meta = defs.get(tech_name)
        if not isinstance(meta, dict):
            return None
        bcd = meta.get("base_cost_days")
        if bcd is not None and float(bcd) > 0:
            return round(float(bcd), 1)
        rc = meta.get("research_cost")
        if rc is not None and float(rc) > 0:
            return round(float(rc) * base_cost, 1)
    except (OSError, KeyError, AttributeError, TypeError, ValueError):
        return None
    return None


class ResearchDbMixin:
    """科技库缓存加载、DLC 启用状态推断与科技基础属性读取 Mixin。"""

    TECH_IDS_CACHE = _SS.state_path(_SS.TECH_IDS_NAME)
    _LEGACY_TECH_IDS_CACHE = os.path.join(CALLING_DIR, "techids.pkl")

    # 2026-11-26 (B6 根治): common/technology_tags/00_technology.txt 定义的 DLC 互斥科技树组。
    # 未启用对应 DLC（BBA/NSB/MTG）时，另一侧科技模板虽仍驻留在内存中，但引擎 CanExecute 会
    # 拒绝研发（如未开 BBA 时 bba_early_transport_plane 不可研，实际使用的是 early_transport_plane）。
    DLC_MUTEX_FOLDERS = (
        (("air_techs_folder",), ("bba_air_techs_folder",)),
        (("armour_folder",), ("nsb_armour_folder",)),
        (("naval_folder",), ("mtgnavalfolder", "mtgnavalsupportfolder")),
    )

    # 2026-12-06 (#11a 根治): 开启 La Resistance 情报机构 DLC 后，引擎禁用旧版 6 项加解密科技
    _LAR_DISABLED_TECHS = frozenset({
        "basic_encryption",
        "improved_encryption",
        "advanced_encryption",
        "basic_decryption",
        "improved_decryption",
        "advanced_decryption",
    })

    def _has_la_resistance_dlc(self, tag=None):
        """零注入检测当前对局是否启用了 La Resistance 情报机构 DLC。"""
        # 1) 检查本国或大国 CCountry+CO_INTELLIGENCE_AGENCY (0xFC0) 是否存在真实情报机构指针
        if _probe_intel_agency_ptrs(self, tag):
            return True
        # 2) 检查已知 LaR 专属国策是否存在（如 GER_reorganize_secret_services）
        try:
            comp = set(self.completed_focuses(tag) or ()) if hasattr(self, "completed_focuses") else set()
            if "GER_reorganize_secret_services" in comp or "ENG_mi6" in comp:
                return True
        except (OSError, struct.error, KeyError, AttributeError, TypeError, ValueError, RuntimeError) as _e:
            import diag as _diag
            _diag.warn("res_db.has_lar.focuses", _e)
        try:
            if hasattr(self, "intelligence_agency"):
                ia = self.intelligence_agency(tag)
                if isinstance(ia, dict) and (ia.get("has_agency") or ia.get("agency_ptr") or ia.get("upgrades")):
                    return True
        except (OSError, struct.error, KeyError, AttributeError, TypeError, ValueError, RuntimeError) as _e:
            import diag as _diag
            _diag.warn("res_db.has_lar.agency", _e)
        return False

    def _has_gotterdammerung_dlc(self, tag=None):
        """零注入检测当前对局是否启用了 Gotterdammerung (GTD) DLC。"""
        # 1) 检查德国核心圈变量（如 ger_ascended_advisor_1 / ger_ascending_advisor）
        try:
            if hasattr(self, "country_variables"):
                for ct in (tag, "GER"):
                    if not ct:
                        continue
                    vmap = self.country_variables(ct) or {}
                    if any(
                        str(k).startswith("ger_ascended_advisor")
                        or str(k) == "ger_ascending_advisor"
                        for k in vmap
                    ):
                        return True
        except (OSError, struct.error, KeyError, AttributeError, TypeError, ValueError, RuntimeError) as _e:
            import diag as _diag
            _diag.warn("res_db.has_gtd.vars", _e)
        # 2) 检查 GTD 专属德国国策或国策树节点
        try:
            if hasattr(self, "completed_focuses"):
                if set(self.completed_focuses(tag) or ()) & _GTD_FOCUSES:
                    return True
        except (OSError, struct.error, KeyError, AttributeError, TypeError, ValueError, RuntimeError) as _e:
            import diag as _diag
            _diag.warn("res_db.has_gtd.focuses", _e)
        try:
            if hasattr(self, "focus_tree"):
                for item in (self.focus_tree("GER") or []):
                    fk = item.get("key") if isinstance(item, dict) else item
                    if fk in _GTD_FOCUSES:
                        return True
        except (OSError, struct.error, KeyError, AttributeError, TypeError, ValueError, RuntimeError) as _e:
            import diag as _diag
            _diag.warn("res_db.has_gtd.tree", _e)
        return False

    def _active_dlcs(self, tag=None):
        """返回纯只读推断的已启用 DLC 名称集合（支持 La Resistance / Gotterdammerung）。"""
        dlcs = set()
        if self._has_la_resistance_dlc(tag=tag):
            dlcs.add("La Resistance")
        if self._has_gotterdammerung_dlc(tag=tag):
            dlcs.add("Gotterdammerung")
        return dlcs

    def _inactive_dlc_folders(self, defs, researched=None, tag=None):
        """纯只读推断当前档未激活的 DLC 互斥科技树 folder 集合（0 注入）。"""
        if not defs:
            return set()
        sample = set(researched or ())
        if not sample:
            try:
                sample = set(self.researched(tag) or ())
            except Exception:
                sample = set()
        # 统计每对互斥组中左右两侧已研科技计数；若本国某组双侧皆为 0（如内陆小国 0 海军科技），
        # 兜底抽查常见大国（GER/ENG/USA/FRA/SOV/ITA/JAP）的已研科技，因 DLC 状态全局一致。
        inactive = set()
        need_majors = _resolve_mutex_pairs(defs, self.DLC_MUTEX_FOLDERS, sample, inactive)
        if need_majors and hasattr(self, "researched"):
            major_sample = set(sample)
            for mtag in _MAJOR_FOLDER_PROBE_TAGS:
                try:
                    major_sample.update(self.researched(mtag) or ())
                except Exception:
                    continue
                need_majors = _resolve_mutex_pairs(defs, need_majors, major_sample, inactive)
                if not need_majors:
                    break
        return inactive

    def _tech_ids_from_disk(self):
        """从运行态磁盘缓存读取临时科技 id -> 名称映射（跨进程稳定）。"""
        try:
            import safe_cache

            if safe_cache.exists(self.TECH_IDS_CACHE):
                d = safe_cache.load(self.TECH_IDS_CACHE)
                ids = (d or {}).get("ids") or {}
                return {int(k): v for k, v in ids.items()} if ids else None
            # 兼容迁移：旧版落在 calling/techids.{pkl,json} 的缓存平滑迁入状态目录
            if safe_cache.exists(self._LEGACY_TECH_IDS_CACHE):
                d = safe_cache.load(self._LEGACY_TECH_IDS_CACHE)
                ids = (d or {}).get("ids") or {}
                if ids:
                    res = {int(k): v for k, v in ids.items()}
                    self._save_tech_ids(res)
                    return res
            return None
        except Exception:
            return None

    def _save_tech_ids(self, byid):
        """将已解析的活科技 id -> 名称映射持久化到运行态目录。"""
        try:
            import safe_cache

            safe_cache.save(self.TECH_IDS_CACHE, {"schema": 1, "ids": dict(byid)}, fmt="json")
        except (OSError, TypeError, ValueError) as _se:
            import diag as _diag
            _diag.warn("res_db.save_tech_ids", _se)

    def _load_tech_db(self, wait_s=0.0):
        """构建科技名称/ID 映射表，支持 wait_s 阻塞等待后台 CTechnologyTemplate 虚表扫描。"""
        # 2026-11-17: _selfheal_check() 在游戏 PID 切换时会删除缓存属性，此处防御性补齐默认值
        if getattr(self, "_tech_by_name", None) is not None:
            return
        if not hasattr(self, "_tech_by_name"):
            self._tech_by_name = None
        if not hasattr(self, "_tech_by_id"):
            self._tech_by_id = None
        if self._tech_by_id is None and sys.platform == "win32":
            provisional = self._tech_ids_from_disk()
            if provisional:
                self._tech_by_id = provisional
                self._tech_ids_provisional = True
        if sys.platform != "win32":
            raise NotImplementedError("_load_tech_db requires Windows PE 1.19.5.0")

        # PE 1.19.5.0: CSetResearchCommand 需要 CTechnologyTemplate* (+0x38 = 1..N, +0x10 = 脚本名)
        self._kick_tech_scan()
        if wait_s:
            _wait_tech_template_scan(self, wait_s)
        tmpl = self._win_vt_cache("CTechnologyTemplate")
        byname, byid = _index_tech_templates(self, self.p, tmpl) if tmpl else ({}, {})
        self._tech_by_name = byname
        if byid:
            self._tech_by_id = byid
            self._save_tech_ids(byid)
        elif getattr(self, "_tech_by_id", None):
            # Cold scan: keep the provisional id -> name table loaded from disk
            # 避免冷扫未完成时用空表覆盖磁盘临时映射导致槽位显示 researching: null
            pass
        else:
            self._tech_by_id = byid
        self._tech_scan_pending = not byname
        if not byname:
            # 尚未扫出模板时保持未加载态，确保后续调用可继续重试
            self._tech_by_name = None

    def tech_name(self, tech_obj):
        """由国家活科技对象指针 CTechnology* 解析科技脚本名。"""
        self._load_tech_db()
        return (self._tech_by_id or {}).get(self.p.i32(tech_obj + TE_ID))

    def tech_status(self, tag=None):
        """返回指定国家的 CTechnologyStatus 对象指针。"""
        return self.p.u64(self._c(tag).ptr + CO_TECH_STATUS)

    def tech_cost_days(self, tech_name, tech_obj=None):
        """返回科技基础科研天数（含 BASE_TECH_COST=110 换算与冷启动静态兜底）。

        2026-11-26 (P0-2): CTechnologyTemplate+0x3E0 存的是 research_cost * 100000，
        HOI4 1.19 NTechnology.BASE_TECH_COST = 110。
        2026-12-06: 冷启动预热期依次回落 tech_obj+TE_TEMPLATE 与 techdata.load()，消除 `?%`。
        """
        self._load_tech_db()
        try:
            import techdata as _td_cost

            base_cost = float(getattr(_td_cost, "BASE_TECH_COST", 110.0) or 110.0)
        except Exception:
            _td_cost = None
            base_cost = 110.0

        days = _read_template_cost_days(self, tech_name, tech_obj, base_cost)
        if days is not None:
            return days
        return _static_tech_cost_days(_td_cost, tech_name, base_cost)

    def tech_progress(self, tech_obj):
        """返回 CTechnology 已投入的加权科研进度天数。"""
        if not tech_obj:
            return 0.0
        return self.p.i64(tech_obj + TE_PROGRESS) / float(O.FIXED)
