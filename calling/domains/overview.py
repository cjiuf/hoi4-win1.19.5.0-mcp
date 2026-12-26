# -*- coding: utf-8 -*-
"""全局态势总览、轻量告警、资源阈值提示、完整报告与游戏速度控制领域 Mixin（门面）。

底层按职责拆解为 2 个无环子模块：
  - `_ov_alerts.py`：按告警领域拆分的轻量红灯检查与调度入口；
  - `_ov_sections.py`：统一工厂口径校准、轻量候选块、师数原子同步与总览子块拼装。
"""
from __future__ import annotations

import sys
import time

import offsets as O

from ._ov_alerts import collect_light_alerts
from ._ov_sections import (
    build_factories_block,
    build_focus_block,
    build_light_candidates,
    compute_factory_counts,
    record_overview_hb,
    sync_army_summary,
)
from ._shared import (
    CO_ARMIES,
    CO_COMMAND_POWER,
    CO_DIPLOMACY,
    DP_RELATIONS,
    _AIR_SNAP,
    _arr,
    _count,
    enter_read_scope,
)


class OverviewMixin:
    """全局态势总览、轻量告警、资源阈值提示、完整报告与游戏速度控制领域 Mixin。"""

    THRESHOLDS = {"political_power": 1000, "army": 100, "navy": 100, "air": 100}
    SPEND_HINT = {
        "political_power": "切法案 / 雇佣军官团顾问 / 点决议 / 装备设计",
        "army": "改师编制 / 设计坦克变体（仅在尚未选定陆军大宗派时再解锁 Grand Doctrine）",
        "navy": "改舰船设计（仅在尚未选定海军大宗派时再解锁海军学说）",
        "air": "改飞机设计（仅在尚未选定空军大宗派时再解锁空军学说）",
    }

    def relation_count(self, tag=None):
        """读取国家外交通讯关系表条数。"""
        return _count(self.p, self.p.u64(self._c(tag).ptr + CO_DIPLOMACY), DP_RELATIONS)

    def game_speed(self):
        """纯只读获取当前游戏速度（0..4，对应 UI 1~5 格）。"""
        import cmdwin
        sp = cmdwin.get_game_speed(self)
        tbl = cmdwin.game_speed_seconds(self)
        sph = tbl[sp] if (sp is not None and 0 <= sp < len(tbl)) else None
        return {
            "speed": sp,
            "ui_speed": (sp + 1) if (sp is not None and 0 <= sp <= 4) else None,
            "seconds_per_hour": sph,
        }

    def set_game_speed(
        self, speed: int, measure_seconds=None, use_command: bool = False, allow_max_speed=None,
    ):
        """设置游戏速度（默认支持 0..4 / UI 1..5 速，allow_max_speed=False 钳位至 UI 4 速），并返回回读/速率验证结果。"""
        speed = int(speed)
        if not 0 <= speed <= 5:
            raise ValueError("speed must be between 0 and 5")
        import cmdwin
        return cmdwin.set_game_speed(
            self, speed, measure_seconds=measure_seconds, use_command=use_command,
            allow_max_speed=allow_max_speed,
        )

    def _air_snapshot(self, max_age=25.0):
        """按游戏进程 PID 与静态时钟延寿缓存玩家空军联队快照，降低 CAirWing RTTI 扫描开销。"""
        pid = getattr(getattr(self, "p", None), "pid", None)
        date_raw = None
        try:
            d = self.date()
            if isinstance(d, dict):
                date_raw = d.get("raw")
        except Exception:
            date_raw = None
        eff_age = max(float(max_age), 120.0) if (
            date_raw is not None and _AIR_SNAP.get("date_raw") == date_raw
        ) else float(max_age)
        if (
            _AIR_SNAP.get("pid") == pid
            and _AIR_SNAP.get("rows") is not None
            and (time.time() - float(_AIR_SNAP.get("ts") or 0)) < eff_age
        ):
            return _AIR_SNAP["rows"]
        rows = []
        try:
            import airops_win as AW
            rows = AW.german_wings(self).get("wings") or []
        except Exception:
            rows = []
        _AIR_SNAP.update(pid=pid, date_raw=date_raw, ts=time.time(), rows=rows)
        return rows

    def _navy_snapshot(self):
        """读取玩家舰队与特遣舰队任务快照（纯指针遍历，不触发 RTTI 扫描）。"""
        try:
            import navalops_win as NW
            fleets = NW.naval_fleets(self)
        except Exception:
            return []
        return fleets or []

    def _factory_counts(self, tag, summary, lines):
        """统一权威工厂口径（N1 根治）：优先使用引擎 CProductionStatus 校准后的可用/空闲数，
        避免占领区合规折算与 reddots 口径打架；离线/mock 平滑降级。"""
        return compute_factory_counts(self, tag, summary, lines)

    def _light_alerts(
        self,
        tag,
        summary,
        lines,
        cur,
        _cons=None,
        _slots=None,
        _fcounts=None,
        _hb_out=None,
    ):
        """生成 hoi4_overview 使用的轻量红灯告警，仅消费已读数据以免触发耗时候选排行。"""
        return collect_light_alerts(
            self,
            tag,
            summary,
            lines,
            cur,
            _cons=_cons,
            _slots=_slots,
            _fcounts=_fcounts,
            _hb_out=_hb_out,
        )

    def _light_candidates(self, tag, lines, dec_rows=None, _slots=None):
        """生成轻量候选块：不含耗时的国策排行与完整科技树扫描。"""
        return build_light_candidates(self, tag, lines, dec_rows=dec_rows, _slots=_slots)

    def overview(self, tag=None):
        """在统一读作用域内获取国家全局态势总览。"""
        with enter_read_scope(self):
            return self._overview_body(tag)

    def _overview_body(self, tag=None):
        """组装全局态势总览主体：同步工厂、告警、师数快照、决议与国策等核心区块。"""
        c = self._c(tag)
        cur = self.current_focus(c.tag)
        summary = c.summary()
        lines = self.production_lines(c.tag)
        cons = self.construction_queue(c.tag)
        research = self.research_slots(c.tag)
        fcounts = self._factory_counts(c.tag, summary, lines)
        hb_box = {}
        alerts = self._light_alerts(
            c.tag, summary, lines, cur,
            _cons=cons, _slots=research, _fcounts=fcounts, _hb_out=hb_box,
        )
        record_overview_hb(self, c.tag, hb_box)
        army_summary = sync_army_summary(self, c)
        dec = self.decisions(c.tag, "visible", rich=True)
        # 同时上报全局可见决议数与本国可见决议数，避免与 candidates 口径冲突。
        dec_mine = [d for d in dec if d.get("mine", True)]
        cand = self._light_candidates(c.tag, lines, dec_rows=dec, _slots=research)
        tree = self.focus_tree(c.tag)
        politics = self.politics(c.tag)
        states = self.states(c.tag)
        return {
            "date": self.date()["text"],
            "alerts": alerts,
            "factories": build_factories_block(fcounts, summary, cons),
            "army_summary": army_summary,
            "candidates": cand,
            "country": summary,
            "focus": build_focus_block(cur, tree),
            "research": research,
            "politics": politics,
            "decisions_visible": len(dec_mine),
            "decisions_visible_all": len(dec),
            "decisions_visible_mine": len(dec_mine),
            "production": lines,
            "obsolete_lines_count": sum(1 for row in lines if row.get("obsolete")),
            "construction": cons,
            "states": len(states),
        }

    def thresholds(self, tag=None):
        """纯只读查询政治点数与三军经验是否达到消费阈值（PP>=1000 或经验>=100）。"""
        c = self._c(tag)
        s = c.summary()
        pp = s.get("political_power") or 0
        xp = s.get("experience") or {}
        reached = []
        if pp >= self.THRESHOLDS["political_power"]:
            reached.append("political_power>=1000")
        for k in ("army", "navy", "air"):
            v = xp.get(k)
            if v is not None and v >= self.THRESHOLDS[k]:
                reached.append("%s_xp>=100" % k)
        return {
            "date": self.date()["text"],
            "tag": c.tag,
            "political_power": pp,
            "political_power_cap": 2000,
            "experience": xp,
            "thresholds": dict(self.THRESHOLDS),
            "reached": reached,
            "spend_hint": dict(self.SPEND_HINT),
            "warn": bool(reached),
        }

    def full_report(self, tag=None):
        """回合起始完整态势报告：在 overview 基础上补充资源、统计、编队与库存。"""
        c = self._c(tag)
        base = self.overview(c.tag)
        base["resources"] = self.resources(c.tag)
        # 1.19.2 stats 表在当前构建会被 _scope_call 拒绝，捕获后返回不可用诊断而非崩溃。
        try:
            base["stats"] = self.country_stats(c.tag)
        except Exception as e:
            base["stats"] = {}
            base["stats_unavailable"] = str(e)
        base["armies"] = self.armies(c.tag)["count"]
        base["division_templates"] = [t["name"] for t in self.division_templates(c.tag)]
        base["fleets"] = [f["name"] for f in self.fleets(c.tag)]
        if sys.platform == "win32" and getattr(O, "PO_COMMAND_POWER", None) is not None and c.politics:
            base["command_power"] = self.p.i64(c.politics + O.PO_COMMAND_POWER) / O.FIXED
        else:
            base["command_power"] = self.p.i64(c.ptr + CO_COMMAND_POWER) / O.FIXED
        # selectable_focuses 返回 dict，先取 selectable 列表再提取 key，兼容纯列表返回。
        sf = self.selectable_focuses(c.tag)
        sel = sf.get("selectable", []) if isinstance(sf, dict) else (sf or [])
        base["selectable_focuses"] = [
            (f["key"] if isinstance(f, dict) else str(f)) for f in sel
        ]
        base["completed_focuses"] = [f for f in self.completed_focuses(c.tag) if f]
        base["faction"] = self.faction(c.tag)
        base["stockpile"] = self.equipment_stockpile(c.tag)["stockpile"]
        return base


__all__ = [
    "OverviewMixin",
    "CO_ARMIES",
    "CO_COMMAND_POWER",
    "CO_DIPLOMACY",
    "DP_RELATIONS",
    "enter_read_scope",
]

# 私有重导出（保留 `from domains.overview import _name` 兼容并让静态检查识别为已使用）
_PRIVATE_EXPORTS = (
    _AIR_SNAP,
    _arr,
    _count,
)
