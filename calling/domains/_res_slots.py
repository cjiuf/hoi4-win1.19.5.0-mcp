# -*- coding: utf-8 -*-
"""科研槽位状态读取、已研科技清单与可选科技筛选 Mixin。"""
from __future__ import annotations

import re

import offsets as O

from ._shared import (
    RS_CURRENT,
    RS_SPEED,
    TS_RESEARCHED,
    TS_SLOTS,
    _arr,
    read_scoped,
)

# 可选科技分类排序白名单
_CATEGORY_ORDER = {
    "infantry": 0,
    "industry": 1,
    "computing": 2,
    "armor": 3,
    "air": 4,
    "artillery": 5,
    "support": 6,
    "naval": 7,
}

# 外邦专属科技前缀匹配（如 GER_xxx 仅本国可研，其余大写前缀为他国内容）
_FOREIGN_PREFIX_RE = re.compile(r"^([A-Z][A-Za-z0-9]{1,})_")


def _build_slot_record(g, p, idx, slot_ptr, researched_ptrs):
    """读取单个 CResearchSlot 槽位状态并组装标准字典。"""
    cur = p.u64(slot_ptr + RS_CURRENT)
    nm = g.tech_name(cur) if cur else None
    speed = p.i64(slot_ptr + RS_SPEED) / float(O.FIXED) or 1.0
    prog_days = g.tech_progress(cur) if cur else 0.0
    cost_days = g.tech_cost_days(nm, tech_obj=cur) if (nm or cur) else None
    is_done = bool(cur and cur in researched_ptrs)
    # 2026-11-26 (P0-2): 未真正进入 TS_RESEARCHED 时（slot_done=False），
    # percent 封顶 99.9 且 days_remaining 不输出误导性的 0.0，避免误判卡槽覆盖取消。
    pct = round(100.0 * prog_days / cost_days, 2) if cost_days else None
    if pct is not None:
        pct = 100.0 if is_done else min(pct, 99.9)
    rec = {
        "slot": idx,
        "researching": nm,
        # slot_busy 是权威占用标志：基于原始指针读取，不依赖科技名表是否已预热
        "slot_busy": bool(cur),
        # 仅当槽内科技指针已真正进入 TS_RESEARCHED 才标记 slot_done=True（引擎尚未清槽的瞬态）
        "slot_done": is_done,
        "tech_ptr": ("0x%x" % cur) if cur else None,
        "progress": round(prog_days, 3),
        "required": round(cost_days, 3) if cost_days else None,
        "required_known": bool(cost_days),
        "percent": pct,
        "speed": speed,
        "base_days": cost_days,
    }
    if cur and nm is None:
        rec["name_unknown"] = (
            "technology database not warm yet -- the slot IS occupied, retry in ~90 s"
        )
    if cost_days:
        if is_done:
            rec["days_remaining"] = 0.0
        else:
            rem = round(max(cost_days - prog_days, 0.0) / speed, 1)
            rec["days_remaining"] = rem if rem > 0.0 else 0.1
    # 2026-11-21 (P3-4): speed < 1.0 表示超前年份惩罚，并非科研变慢异常
    if speed < 0.999:
        rec["speed_note"] = (
            "below 1.0 = ahead-of-time penalty: this tech's historical year has not "
            "arrived yet; days_remaining already accounts for it"
        )
    return rec


def _attach_obsolete_line_alerts(g, tag, out):
    """槽位刚完成科研（slot_done=True）时，即时比对并挂载过时产线告警。"""
    done_techs = [r["researching"] for r in out if r.get("slot_done") and r.get("researching")]
    if not done_techs:
        return
    try:
        import equipmeta as _em

        lines = g.production_lines(tag, include_obsolete=False)
        avail = g._active_variant_names(tag)
        hits = _em.check_tech_unlocks_obsolete(done_techs, lines, avail)
        if not hits:
            return
        by_tech = {}
        for tk in done_techs:
            unlocked = set(_em.tech_unlocks(tk))
            matched = [h for h in hits if h.get("upgrade_to") in unlocked]
            if matched:
                by_tech[tk] = matched
        for r in out:
            if r.get("slot_done") and r.get("researching") in by_tech:
                r["unlocks_obsolete_lines"] = by_tech[r["researching"]]
                r["obsolete_alerts"] = [
                    _em.format_obsolete_alert(h) for h in by_tech[r["researching"]]
                ]
    except Exception as _diag_e:
        import diag as _diag; _diag.warn('domains._res_slots._attach_obsolete_line_alerts', _diag_e)


def _is_candidate_tech(nm, d, ctx):
    """判断单条科技定义是否通过静态可研资格过滤（年份/前置/DLC/国别/在研排除）。"""
    if not d or d.get("category") not in _CATEGORY_ORDER:
        return False
    if nm in ctx["researched"] or nm in ctx["active"]:
        return False
    if d.get("always_no") or d.get("special_project_gated"):
        return False
    # 2026-12-06 (#11a): 过滤被已启用 DLC 禁用的分支科技（如 LaR 下旧加解密 6 项）
    dis_dlcs = set(d.get("disabled_by_dlcs") or ())
    if (dis_dlcs & ctx["active_dlcs"]) or (ctx["has_lar"] and nm in ctx["lar_disabled"]):
        return False
    # 无 folder 的国策授予修正科技不在常规科技树中
    folder = d.get("folder")
    if not folder or folder in ctx["inactive_folders"]:
        return False
    allow_tags = d.get("allow_tags") or []
    if allow_tags and ctx["my_tag"] not in allow_tags:
        return False
    m = _FOREIGN_PREFIX_RE.match(nm)
    if m and m.group(1) != ctx["my_tag"]:
        return False
    if int(d.get("year") or 1936) > ctx["max_year"]:
        return False
    parents = d.get("parents") or []
    if parents and not any(par in ctx["researched"] for par in parents):
        return False
    return True


def _current_year_fraction(g):
    """安全读取游戏当前年份及精确小数年份，用于计算超前惩罚年限。"""
    try:
        d_now = g.date() or {}
    except Exception:
        d_now = {}
    yr_now = int(d_now.get("year") or 1936)
    mo_now = int(d_now.get("month") or 1)
    day_now = int(d_now.get("day") or 1)
    cur_year_frac = yr_now + (max(1, mo_now) - 1) / 12.0 + (max(1, day_now) - 1) / 365.0
    return yr_now, cur_year_frac


class ResearchSlotsMixin:
    """科研槽位状态读取、已研科技清单与可选科技筛选 Mixin。"""

    @read_scoped("research_slots", key_fn=lambda self, tag=None: (self._rs_tag_key(tag),))
    def research_slots(self, tag=None):
        """读取全部科研槽位实时状态（进度、速度、剩余天数与过时产线即时提醒）。

        进度挂在科技对象而非槽位：
          progress_days = CTechnology+0x198 / 1e5
          cost_days     = CTechnologyTemplate+0x3E0 / 100000 * BASE_TECH_COST
          speed         = CResearchSlot+0x38 / 1e5
        """
        p = self.p
        # 2026-11-17: 先加载科技库映射，避免读档后首次查询将已占槽位误报为 researching=None
        self._load_tech_db()
        ts = self.tech_status(tag)
        # 2026-11-26 (长跑 §4): 只有真正进入引擎 TS_RESEARCHED 列表的科技才算 slot_done
        try:
            researched_ptrs = set(_arr(p, ts, TS_RESEARCHED))
        except Exception:
            researched_ptrs = set()
        out = [
            _build_slot_record(self, p, i, s, researched_ptrs)
            for i, s in enumerate(_arr(p, ts, TS_SLOTS))
        ]
        # 2026-11-22 (复测 5 §8.4): 槽位刚完成科研时，零延迟提示过时产线
        _attach_obsolete_line_alerts(self, tag, out)
        return out

    def researched(self, tag=None):
        """返回指定国家已研究完成的科技脚本名排序列表。"""
        return sorted(filter(None, (
            self.tech_name(t) for t in _arr(self.p, self.tech_status(tag), TS_RESEARCHED)
        )))

    def available_research(self, tag=None, wait_s=60):
        """纯零注入筛选当前可研发科技列表（按静态评分与年份排序）。

        2026-12-07: 支持 wait_s=0（冷启动零阻塞模式），此时以 techdata.load()
        全集为候选池，不阻塞等待后台 CTechnologyTemplate 虚表扫描完成。
        """
        import techdata

        self._load_tech_db(wait_s=wait_s)
        defs = techdata.load()
        if self._tech_by_name is not None:
            tech_pool = self._tech_by_name
        elif wait_s == 0 and (getattr(self, "_tech_by_id", None) or defs):
            tech_pool = defs
        else:
            raise RuntimeError(
                "technology database still not ready after waiting 30 s: the "
                "CTechnologyTemplate vtable scan has not finished (it is ~20-40 s "
                "on this build, longer on a cold ObjectIndex). Call "
                "hoi4_status once, wait a few seconds and retry."
            )
        current_year = self.date()["year"]
        researched = set(self.researched(tag))
        active = {s["researching"] for s in self.research_slots(tag) if s.get("researching")}
        my_tag = self._c(tag).tag
        active_dlcs = self._active_dlcs(tag=tag)
        ctx = {
            "researched": researched,
            "active": active,
            "my_tag": my_tag,
            "max_year": current_year + 1,
            "inactive_folders": self._inactive_dlc_folders(defs, researched=researched, tag=tag),
            "active_dlcs": active_dlcs,
            "has_lar": "La Resistance" in active_dlcs,
            "lar_disabled": self._LAR_DISABLED_TECHS,
        }
        rows = []
        for nm in tech_pool:
            d = defs.get(nm)
            if not _is_candidate_tech(nm, d, ctx):
                continue
            year = int(d.get("year") or 1936)
            score = techdata.score_tech(
                nm, d.get("folder", ""), d.get("categories", []),
                year, current_year, tag=my_tag,
            )
            rows.append((score, year, nm))
        rows.sort(key=lambda r: (-r[0], r[1], r[2]))
        return [nm for _, _, nm in rows]

    def available_research_detailed(self, tag=None, max_ahead_years=None):
        """带年份、超前年限、估算天数与互斥信息的纯只读可选科技目录（0 注入）。

        显式暴露 start_year、ahead_years（按当前日期小数年份精确计算）、cost_days、
        category、xor，供 Standing Orders 编译器与 hoi4_inspect 精确评估超前惩罚。
        """
        import techdata

        names = list(self.available_research(tag) or [])
        defs = techdata.load() or {}
        yr_now, cur_year_frac = _current_year_fraction(self)
        try:
            my_tag = self._c(tag).tag
        except Exception:
            my_tag = tag
        out = []
        for nm in names:
            info = techdata.tech_info(nm, defs=defs) or {}
            sy = int(info.get("start_year") or 1936)
            ahead = round(max(0.0, float(sy) - cur_year_frac), 2)
            if max_ahead_years is not None and ahead > float(max_ahead_years) + 1e-6:
                continue
            try:
                cost_days = self.tech_cost_days(nm)
            except Exception:
                cost_days = None
            if cost_days is None:
                cost_days = info.get("base_cost_days")
            score = techdata.score_tech(
                nm, info.get("folder") or "", info.get("categories") or [],
                sy, yr_now, tag=my_tag,
            )
            out.append({
                "key": nm,
                "start_year": sy,
                "ahead_years": ahead,
                "cost_days": cost_days,
                "category": info.get("category") or "other",
                "folder": info.get("folder") or "",
                "categories": info.get("categories") or [],
                "xor": info.get("xor") or [],
                "score": score,
            })
        return out
