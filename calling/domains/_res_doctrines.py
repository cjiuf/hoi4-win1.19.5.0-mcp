# -*- coding: utf-8 -*-
"""陆海空大宗派（Grand Doctrine）零注入读与解锁、科学家、特别工程与科技分页 Mixin。"""
from __future__ import annotations

import sys

import offsets as O

from ._shared import _arr, item_name


def _empty_doctrine_services():
    """返回四军种大宗派空映射。"""
    return {"army": None, "navy": None, "air": None, "special_forces": None}


def _sync_doctrine_locks(g, pid, tag_u, by_service):
    """将已激活大宗派同步到 _doctrine_service_locked 供 reddots/overview 共享。"""
    dlock = getattr(g, "_doctrine_service_locked", None)
    if dlock is None:
        dlock = g._doctrine_service_locked = set()
    for svc, val in by_service.items():
        if val:
            dlock.add((pid, tag_u, svc))


def _read_memory_grand_doctrines(g, c):
    """Windows PE 1.19.5.0 零注入读取当前国家已激活的各军种大宗派。"""
    by_service, by_loc = _empty_doctrine_services(), {}
    p = getattr(g, "p", None)
    if not (sys.platform == "win32" and p is not None and hasattr(p, "u64")):
        return by_service, by_loc, "unavailable"
    try:
        gs = getattr(g, "gamestate", None)
        doc_mgr = p.u64(gs + O.GS_DOCTRINE_MGR) if gs else 0
        if not doc_mgr or doc_mgr <= 0x10000:
            return by_service, by_loc, "unavailable"
        base = p.u64(doc_mgr + O.DOC_MGR_BASE)
        cnt = int(p.i32(doc_mgr + O.DOC_MGR_COUNT) or 0)
        if hasattr(g, "_load_tags"):
            g._load_tags()
        t2i = getattr(g, "_tag2idx", None)
        tid = int(getattr(c, "tag_id", 0) or 0)
        idx = int(t2i[tid]) if (t2i is not None and 0 <= tid < len(t2i)) else (tid if 0 <= tid < cnt else None)
        if not (base and base > 0x10000 and idx is not None and 0 <= idx < cnt):
            return by_service, by_loc, "unavailable"
        entry = base + idx * O.DOC_ENTRY_STRIDE
        arr_data = p.u64(entry + O.DOC_ACTIVE_ARR)
        arr_cnt = int(p.i32(entry + O.DOC_ACTIVE_COUNT) or 0)
        if not (arr_data and arr_data > 0x10000 and 0 < arr_cnt <= 16):
            return by_service, by_loc, "unavailable"
        slot_svcs = g._DOCTRINE_SLOT_SERVICES
        for i in range(arr_cnt):
            tpl = p.u64(arr_data + i * O.DOC_ACTIVE_STRIDE + O.DOC_ACTIVE_TPL)
            if not tpl or tpl < 0x10000:
                continue
            loc_nm = p.stdstring(tpl + O.DOC_TPL_KEY)
            if not loc_nm:
                continue
            dkey = g._DOCTRINE_LOC_TO_KEY.get(loc_nm, loc_nm.lower())
            svc = slot_svcs[i] if i < len(slot_svcs) else g._doctrine_service_of(loc_nm)
            by_service[svc], by_loc[svc] = dkey, loc_nm
        return by_service, by_loc, "memory_zero_inject"
    except Exception:
        return by_service, by_loc, "unavailable"


def _merge_cached_grand_doctrines(cache, cache_key, by_service, by_loc):
    """无实时 PE 内存时，融合此前会话缓存中的已激活大宗派状态。"""
    prev = cache[cache_key]
    for svc, val in (prev.get("by_service") or {}).items():
        if val and not by_service.get(svc):
            by_service[svc] = val
    for svc, val in (prev.get("by_loc") or {}).items():
        if val and not by_loc.get(svc):
            by_loc[svc] = val
    return prev.get("source") or "session_cache"


def _read_country_service_xp(c_obj, svc):
    """从国家对象或其 summary 字典读取指定军种（army/navy/air/special_forces）当前经验。"""
    try:
        xp_m = getattr(c_obj, "experience", None)
        if not isinstance(xp_m, dict) and hasattr(c_obj, "summary"):
            xp_m = (c_obj.summary() or {}).get("experience")
        if isinstance(xp_m, dict) and xp_m.get(svc) is not None:
            return float(xp_m[svc])
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('domains._res_doctrines._read_country_service_xp', _diag_e)
    return None


def _check_existing_doctrine_guard(cur_docs, cur_svc_doc, doctrine, canon_key, loc, svc, force_switch):
    """同军种已有激活大宗派时的幂等放行或覆盖拒绝守卫。"""
    if not cur_svc_doc:
        return None
    if cur_svc_doc == canon_key:
        return {
            "ok": True, "doctrine": doctrine, "canonical": canon_key,
            "localization": loc, "xp_service": svc, "already_active": True,
            "assigned": False, "current_doctrine": cur_svc_doc,
            "note": "%s 已处于当前 %s 大宗派激活状态，无需重复解锁" % (cur_svc_doc, svc),
        }
    if not force_switch:
        return {
            "ok": False, "blocked_by": "grand_doctrine_already_assigned",
            "doctrine": doctrine, "canonical": canon_key, "localization": loc,
            "xp_service": svc, "current_doctrine": cur_svc_doc,
            "active_doctrines": (cur_docs or {}).get("by_service"),
            "error": (
                "拒绝覆盖切换 %s 大宗派：当前已激活 %r，HOI4 1.19 中调用 unlock_doctrine(%r) "
                "会覆盖洗掉原主宗派而非叠加第二门大宗派！"
                "如确需洗宗派请显式传入 force_switch=True；若只需消耗溢出经验，请改用师编制/装备设计。"
                % (svc, cur_svc_doc, doctrine)
            ),
        }
    return None


def _probe_existing_grand_doctrine(g, cmdwin, templates, c_obj, tag_id, tag_u, pid, svc, loc, doctrine, canon_key):
    """零注入读失败时的兜底：对同军种其余宗派做一次只读 CanExecute 探测并缓存。"""
    probe_key = (pid, tag_u, svc)
    probed = getattr(g, "_doctrine_probed_services", None)
    if probed is None:
        probed = g._doctrine_probed_services = set()
    if probe_key in probed:
        return None
    probed.add(probe_key)
    try:
        xp_val = _read_country_service_xp(c_obj, svc)
        if xp_val is None or xp_val < 100.0:
            return None
        for loc_k, dk in g._DOCTRINE_LOC_TO_KEY.items():
            if g._doctrine_service_of(loc_k) != svc or loc_k == loc:
                continue
            tp_other = templates.get(loc_k)
            if not (tp_other and cmdwin.can_unlock_doctrine(g, tp_other, tag_id) is False):
                continue
            ac = getattr(g, "_doctrine_active_cache", None)
            if ac is None:
                ac = g._doctrine_active_cache = {}
            ent = ac.setdefault((pid, tag_u), {
                "ok": True, "tag": tag_u, "source": "can_execute_probe",
                "by_service": _empty_doctrine_services(), "by_loc": {}, "active": [],
            })
            ent["by_service"][svc], ent["by_loc"][svc] = dk, loc_k
            ent["active"] = [v for v in ent["by_service"].values() if v]
            _sync_doctrine_locks(g, pid, tag_u, {svc: dk})
            return {
                "ok": False, "blocked_by": "grand_doctrine_already_assigned",
                "doctrine": doctrine, "canonical": canon_key, "localization": loc,
                "xp_service": svc, "current_doctrine": dk,
                "error": (
                    "拒绝覆盖切换 %s 大宗派：探测到当前已激活 %r，"
                    "HOI4 1.19 调用 unlock_doctrine 会洗掉原主宗派！"
                    "如确需洗宗派请显式传 force_switch=True。" % (svc, dk)
                ),
            }
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('domains._res_doctrines._probe_existing_grand_doctrine', _diag_e)
    return None


def _build_doctrine_refusal(g, c_obj, pid, tag_u, svc, doctrine, loc, tpl):
    """构造 CUnlockGrandDoctrineCommand::CanExecute 拒绝时的详细 XP 诊断返回。"""
    xp_raw = _read_country_service_xp(c_obj, svc)
    cur_xp = round(xp_raw, 1) if xp_raw is not None else None
    if cur_xp is not None and cur_xp >= 100.0:
        # XP 充足但引擎 CanExecute 拒绝 -> 记录该军种大方向学说已解锁/锁定，供 reddots 避开重复建议
        _sync_doctrine_locks(g, pid, tag_u, {svc: True})
    if cur_xp is not None and cur_xp < 100.0:
        likely = "insufficient %s XP (have %.1f; grand doctrines typically require 100 %s XP)" % (svc, cur_xp, svc)
    elif cur_xp is not None:
        likely = "a %s grand doctrine may already be assigned or prerequisite is unmet (%s XP=%.1f)" % (svc, svc, cur_xp)
    else:
        likely = None
    return {
        "ok": False, "doctrine": doctrine, "localization": loc,
        "template": hex(tpl), "can_execute": 0, "xp_service": svc,
        "current_xp": cur_xp, "likely_reason": likely,
        "error": (
            "the game's own CUnlockGrandDoctrineCommand::CanExecute refuses %s%s: "
            "its prerequisite is not met, a %s doctrine is already assigned, or "
            "there is not enough %s XP."
            % (loc, (" (%s)" % likely) if likely else "", svc, svc)
        ),
    }


def _record_doctrine_applied(g, pid, tag_u, svc, tag):
    """大宗派成功解锁后同步军种锁定集并强制刷新内存观测缓存。"""
    _sync_doctrine_locks(g, pid, tag_u, {svc: True})
    try:
        g.active_grand_doctrines(tag=tag, force_refresh=True)
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('domains._res_doctrines._record_doctrine_applied', _diag_e)


class ResearchDoctrinesMixin:
    """陆海空大宗派零注入读与解锁、科学家、特别工程与科技分页 Mixin。"""

    DOCTRINE_LOC = {
        "new_mobile_warfare": "GRAND_DOCTRINE_MOBILE_WARFARE",
        "mobile_warfare": "GRAND_DOCTRINE_MOBILE_WARFARE",
        "superior_firepower": "GRAND_DOCTRINE_SUPERIOR_FIREPOWER",
        "grand_battleplan": "GRAND_DOCTRINE_GRAND_BATTLEPLAN",
        "mass_assault": "GRAND_DOCTRINE_MASS_ASSAULT",
        "fleet_in_being": "GRAND_DOCTRINE_FLEET_IN_BEING",
        "convoy_raiding": "GRAND_DOCTRINE_CONVOY_RAIDING",
        "base_strike": "GRAND_DOCTRINE_BASE_STRIKE",
        "battlefield_support": "GRAND_DOCTRINE_BATTLEFIELD_SUPPORT",
        "operational_integrity": "GRAND_DOCTRINE_OPERATIONAL_INTEGRITY",
        "strategic_destruction": "GRAND_DOCTRINE_STRATEGIC_DESTRUCTION",
        "special_forces_quantity": "GRAND_DOCTRINE_SPECIAL_FORCES_QUANTITY",
        "special_forces_quality": "GRAND_DOCTRINE_SPECIAL_FORCES_QUALITY",
    }

    _DOCTRINE_LOC_TO_KEY = {
        "GRAND_DOCTRINE_MOBILE_WARFARE": "mobile_warfare",
        "GRAND_DOCTRINE_SUPERIOR_FIREPOWER": "superior_firepower",
        "GRAND_DOCTRINE_GRAND_BATTLEPLAN": "grand_battleplan",
        "GRAND_DOCTRINE_MASS_ASSAULT": "mass_assault",
        "GRAND_DOCTRINE_FLEET_IN_BEING": "fleet_in_being",
        "GRAND_DOCTRINE_CONVOY_RAIDING": "convoy_raiding",
        "GRAND_DOCTRINE_BASE_STRIKE": "base_strike",
        "GRAND_DOCTRINE_BATTLEFIELD_SUPPORT": "battlefield_support",
        "GRAND_DOCTRINE_OPERATIONAL_INTEGRITY": "operational_integrity",
        "GRAND_DOCTRINE_STRATEGIC_DESTRUCTION": "strategic_destruction",
        "GRAND_DOCTRINE_SPECIAL_FORCES_QUANTITY": "special_forces_quantity",
        "GRAND_DOCTRINE_SPECIAL_FORCES_QUALITY": "special_forces_quality",
    }

    _DOCTRINE_SLOT_SERVICES = ("army", "navy", "air", "special_forces")

    @classmethod
    def _doctrine_service_of(cls, doctrine_or_loc):
        """将大宗派键或本地化键归类为军种（army/navy/air/special_forces）。"""
        s = str(doctrine_or_loc or "").lower()
        if "special_forces" in s:
            return "special_forces"
        if any(k in s for k in ("fleet", "base_strike", "convoy", "trade_interdiction", "naval")):
            return "navy"
        if any(k in s for k in ("battlefield_support", "operational_integrity", "strategic_destruction", "air")):
            return "air"
        return "army"

    def active_grand_doctrines(self, tag=None, force_refresh=False):
        """零注入读取当前国家已激活的各军种大宗派（army/navy/air/special_forces）。

        PE 1.19.5.0 实证结构（0xDE6340 / 0x14677A4）：
          `doc_mgr = *(CGameState + 0x400)`
          `entry   = *(doc_mgr + 0x08) + tag_idx * 0xA0`
          `arr     = *(entry + 0x10)`（count `*(entry + 0x1C)`，步长 `0x50`）
          `tpl     = *(arr + i * 0x50 + 0x10)` -> `std::string` 位于 `tpl + 0x28`
        """
        c = self._c(tag)
        tag_u = str(getattr(c, "tag", None) or tag or "?").upper()
        pid = getattr(getattr(self, "p", None), "pid", None)
        cache_key = (pid, tag_u)
        cache = getattr(self, "_doctrine_active_cache", None)
        if cache is None:
            cache = self._doctrine_active_cache = {}
        if not force_refresh and cache_key in cache and sys.platform != "win32":
            return dict(cache[cache_key])

        by_service, by_loc, source = _read_memory_grand_doctrines(self, c)
        # 若当前环境无 PE 内存（如离线单测桩），融合此前缓存/已记录状态
        if source != "memory_zero_inject" and cache_key in cache:
            source = _merge_cached_grand_doctrines(cache, cache_key, by_service, by_loc)
        _sync_doctrine_locks(self, pid, tag_u, by_service)

        out = {
            "ok": source != "unavailable", "tag": tag_u, "source": source,
            "by_service": by_service, "by_loc": by_loc,
            "active": [v for v in by_service.values() if v],
        }
        if source != "unavailable":
            cache[cache_key] = out
        return out

    def _doctrine_templates(self):
        """定位并按 (pid, base) 进程级缓存 12 个静态 CGrandDoctrineTemplate 模板对象。"""
        key = (self.p.pid, self.p.base)
        cached = getattr(self, "_doc_cache", None)
        if getattr(self, "_doc_cache_key", None) == key and cached:
            return cached
        found = {}
        if sys.platform != "win32":
            return found
        # 2026-11-23 (C-6): 冷启动/换档瞬间 oi.instances() 可能返回空；
        # 若为空立刻回退单类虚表直扫，且严禁将空 dict 写入 _doc_cache 锁死后续调用。
        objs = []
        try:
            objs = list(self.oi.instances("CGrandDoctrineTemplate") or [])
        except Exception:
            objs = []
        if not objs:
            try:
                objs = list(self.win_scan_class("CGrandDoctrineTemplate", use_cache=False) or [])
            except Exception:
                objs = []
        for obj in objs:
            try:
                nm = self.p.stdstring(obj + 0x28)
            except Exception:
                nm = None
            if nm:
                found[nm] = obj
        if found:
            self._doc_cache_key, self._doc_cache = key, found
        return found

    def unlock_doctrine(self, doctrine, tag=None, force_switch=False):
        """解锁或切换大宗派（默认防误洗同军种已有主宗派，仅 force_switch=True 放行覆写）。"""
        raw_doc = str(doctrine or "").lower()
        loc = self.DOCTRINE_LOC.get(raw_doc)
        if not loc:
            return {"ok": False, "error": "unknown doctrine: %s" % doctrine, "available": sorted(self.DOCTRINE_LOC)}
        canon_key = self._DOCTRINE_LOC_TO_KEY.get(loc, raw_doc)
        svc = self._doctrine_service_of(loc)
        c_obj = self._c(tag)
        tag_u = str(getattr(c_obj, "tag", None) or tag or "?").upper()
        pid = getattr(getattr(self, "p", None), "pid", None)

        # 2026-12-06 (#1 高危根治): 先零注入查明当前已激活大宗派，同军种已有宗派时禁默洗
        try:
            cur_docs = self.active_grand_doctrines(tag=tag)
        except Exception:
            cur_docs = None
        cur_svc_doc = (cur_docs or {}).get("by_service", {}).get(svc) if isinstance(cur_docs, dict) else None
        guard_res = _check_existing_doctrine_guard(cur_docs, cur_svc_doc, doctrine, canon_key, loc, svc, force_switch)
        if guard_res is not None:
            return guard_res

        templates = self._doctrine_templates()
        tpl = templates.get(loc)
        if not tpl:
            return {"ok": False, "error": "template not found: %s" % loc, "templates": sorted(templates)}
        if sys.platform != "win32":
            raise NotImplementedError("unlock_doctrine requires Windows PE 1.19.5.0")

        import cmdwin

        tag_id = int(c_obj.tag_id)
        if not cur_svc_doc and not force_switch and (not cur_docs or not cur_docs.get("ok")):
            probe_err = _probe_existing_grand_doctrine(
                self, cmdwin, templates, c_obj, tag_id, tag_u, pid, svc, loc, doctrine, canon_key
            )
            if probe_err is not None:
                return probe_err

        can0 = cmdwin.can_unlock_doctrine(self, tpl, tag_id)
        if can0 is False:
            return _build_doctrine_refusal(self, c_obj, pid, tag_u, svc, doctrine, loc, tpl)
        cmd = cmdwin.make_unlock_doctrine(self, tpl, tag_id)
        # 暂停态队列不会排空，通过 post_drained 短暂放行时钟并恢复暂停
        res = cmdwin.post_drained(self, cmd)
        res.update(cmd=hex(cmd), verified=True)
        rv = int(res.get("posted") or 0)
        can1 = cmdwin.can_unlock_doctrine(self, tpl, tag_id)
        applied, accepted = bool(can0 is True and can1 is False), bool(rv & 0xFF)
        if applied:
            _record_doctrine_applied(self, pid, tag_u, svc, tag)
        return {
            "ok": applied or accepted, "doctrine": doctrine, "canonical": canon_key,
            "localization": loc, "template": hex(tpl), "xp_service": svc,
            "switched_from": cur_svc_doc if (applied and force_switch and cur_svc_doc) else None,
            "can_execute_before": can0, "can_execute_after": can1,
            "assigned": applied, "accepted": accepted, "command": res,
            "note": (
                None if applied else
                "command posted but CanExecute did not flip; the doctrine may already "
                "be assigned or a popup held the clock (drained=%s)" % res.get("drained")
            ),
        }

    def scientists(self, tag=None, limit=60):
        """读取国家角色库中的科学家列表（CCountryCharacters+0xA0 / +0xE8）。"""
        p, c = self.p, self._c(tag)
        pref, out = (c.tag + "_").lower(), []
        cc = p.u64(c.ptr + 0xFF0)
        pool = list(_arr(p, cc, 0xA0)) + list(_arr(p, cc, 0xE8)) if cc else []
        for s in pool:
            nm = None
            for off in range(0, 0x120, 8):
                v = item_name(p, s + off)
                if v and v.isprintable() and 2 < len(v) < 48:
                    nm = v
                    break
            if nm and (not pref or nm.lower().startswith(pref) or True):
                out.append({"name": nm, "ptr": hex(s)})
            if len(out) >= limit:
                break
        return out

    def special_projects(self, tag=None):
        """读取特别工程设施项目（CProgramStatus）及全局 CProjectPool 实例计数。"""
        p, c = self.p, self._c(tag)
        # PE 1.19.5.0: CCountry+0xFA8 为 CProgramStatus（阵营设施项目），CProjectPool 需虚表扫描
        pools = self.win_scan_class("CProjectPool")
        prog = p.u64(c.ptr + 0xFA8)
        res = {
            "ok": True, "available": True, "source": "pe-rtti vtable scan",
            "pool": None, "pool_instances": len(pools),
            "program_status": hex(prog) if prog else None,
            "program_status_class": self.oi.class_of(prog) if prog else None,
            "programs": [],
        }
        for pr in (_arr(p, prog, 0x20) if prog else []):
            res["programs"].append({"program": item_name(p, pr + 0x20), "ptr": hex(pr)})
        if pools:
            res["note"] = (
                "CProjectPool resolves by vtable (%d live instances, one per country) "
                "but no field inside it points back at a CCountry, so a pool cannot be "
                "attributed to a tag yet. `programs` is the verified part: "
                "CCountry+0xFA8 CProgramStatus -> CPdxArray<CProgram*> at +0x20, "
                "program key at +0x20." % len(pools)
            )
        return res

    def tech_folders(self):
        """读取科技与学说分页目录（CTechnologyDatabase+0xA8）。"""
        p = self.p
        db = self.oi.singleton("CTechnologyDatabase")
        out = []
        for f in _arr(p, db, 0xA8):
            nm = None
            for off in range(0, 0x200, 8):
                v = item_name(p, f + off)
                if v and v.isprintable() and 2 < len(v) < 48:
                    nm = v
                    break
            out.append({"name": nm, "ptr": hex(f)})
        return out
